"""Run or inspect a source-bound academic presentation and its revision history."""

import argparse
import json
from pathlib import Path
import re
import shutil
import sys
import zipfile
from xml.etree import ElementTree

from planning import (
    allocate_timing, deck_source, fingerprint, inventory, issue, locate_text, mode_of, prepare_plan, read_json, write_json,
)


VERSION = "p03-3.0"
ARTIFACT = "presentation.pptx"
DIFF = "slide_diff.json"
AUDIT = "audit.json"


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version=VERSION)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in {
        "run": "inspect, plan, build or edit, render, and verify",
        "inspect": "inventory source files and editable slide/shape IDs",
        "locate": "search source text without writing artifacts",
        "plan": "prepare an evidence-bound execution plan",
        "build": "generate an editable presentation from a slide plan",
        "edit": "apply localized edits and save exact rollback snapshot",
        "diff": "print the saved structured snapshot and slide diff",
        "render": "render the produced PPTX and update final status",
        "verify": "check final result and actual PPTX without editing either",
        "rollback": "restore the byte-exact starting deck from the preceding revision",
    }.items():
        command = commands.add_parser(name, help=help_text)
        command.add_argument("--input-dir", type=Path, default=Path("/input"))
        command.add_argument("--work-dir", type=Path, default=Path("/app/work"))
        command.add_argument("--output-dir", "--out", type=Path, default=Path("/app/output"))
        command.add_argument("--case", type=Path, help="override case.json; relative attachments use its parent")
        command.add_argument("--task", type=Path, help="override the task.md beside case.json")
        command.add_argument("--plan-file", "--plan", type=Path, help="reviewed JSON plan")
        command.add_argument("--starter", help="explicit starting PPTX path inside the case directory")
        command.add_argument("--template", help="explicit template PPTX or POTX path inside the case directory")
        command.add_argument("--result-fields", type=Path, help="case-specific fields backed by actual artifacts")
        if name == "locate":
            command.add_argument("--query", required=True)
            command.add_argument("--source")
            command.add_argument("--limit", type=int, default=8)
        if name in {"diff", "rollback"}:
            command.add_argument("--diff-file", type=Path)
        if name == "rollback":
            command.add_argument("--destination", type=Path)
    return parser.parse_args()


def paths(args):
    args.case = (args.case or args.input_dir / "case.json").resolve()
    args.task = (args.task or args.case.with_name("task.md")).resolve()
    args.work_dir = args.work_dir.resolve()
    args.output_dir = args.output_dir.resolve()


def read_case(args):
    case = read_json(args.case)
    if not isinstance(case, dict):
        raise ValueError("case.json must contain an object")
    if not isinstance(case.get("case_id", case.get("id")), str) or not case.get("case_id", case.get("id")):
        raise ValueError("case.json requires a nonempty string case_id")
    return case


def input_plan(args, case):
    path = args.plan_file
    saved = args.work_dir / "plan.json"
    if path is None and args.command in {"build", "edit"} and saved.is_file():
        path = saved
    provided = read_json(path) if path else case.get("plan", {})
    if not isinstance(provided, dict):
        raise ValueError("plan should be a JSON object")
    if args.command in {"build", "edit"}:
        provided = {**provided, "mode": "generate" if args.command == "build" else "edit"}
    if args.starter or args.template:
        provided = dict(provided)
        if args.starter:
            provided["starter"] = args.starter
        if args.template:
            provided["template"] = args.template
    return provided


def inspect(args, case, provided):
    from editor import inspect_deck

    info = inventory(case, args.case, args.task,
                     {key: provided.get(key) for key in ("starter", "template")})
    plan_mode = mode_of(case, provided, info)
    decks = {}
    for kind in ("starter", "template"):
        path = deck_source(info, kind, provided.get(kind), args.case.parent, info["uncertainty"])
        if kind == "starter" and not path and plan_mode == "edit":
            possible = [item["path"] for item in info["sources"] if item["kind"] == "deck"]
            if len(possible) == 1:
                path = possible[0]
        if not path:
            continue
        try:
            decks[kind] = inspect_deck(Path(path))
        except (OSError, ValueError, KeyError, ElementTree.ParseError, zipfile.BadZipFile) as exc:
            info["uncertainty"].append(issue(f"{kind}_invalid", str(exc)))
    info["decks"] = decks
    info["tools"] = {name: shutil.which(name) for name in
                     ("soffice", "libreoffice", "pdfinfo", "pdftoppm", "pdftotext", "pdftohtml", "fc-match")}
    write_json(args.work_dir / "inventory.json", info)
    return info


def references(slides):
    evidence_map = []
    for index, slide in enumerate(slides, 1):
        evidence = list(slide.get("evidence") or [])
        for visual in slide.get("visuals") or []:
            source = visual.get("source")
            if isinstance(source, dict):
                evidence.append({
                    **source, "evidence_id": visual.get("element_id"),
                    "status": visual.get("status", "unverified_or_missing"),
                    "element_id": visual.get("element_id"), "label": visual.get("label"),
                })
        evidence_map.append({"slide_id": slide["slide_id"], "slide_number": index,
                             "role": slide.get("role"), "title": slide.get("title"), "evidence": evidence})
    return evidence_map


def per_slide(plan, slides):
    if plan["mode"] == "generate":
        specs = {item["slide_id"]: item for item in plan["slides"]}
        result = []
        for page in slides:
            spec = specs.get(page["slide_id"], {})
            result.append({**spec, **page, "evidence": spec.get("evidence", []),
                           "language": spec.get("language"), "role": spec.get("role")})
        return result
    return slides


def expected_contents(plan, slides, baseline):
    by_id = {slide["slide_id"]: slide for slide in slides}
    specs = {slide["slide_id"]: slide for slide in plan["slides"]}
    for edit in plan["edits"]:
        if edit.get("op") == "insert":
            specs[edit["slide"]["slide_id"]] = edit["slide"]
    expected = {}
    for slide in slides:
        slide_id = slide["slide_id"]
        part = slide.get("part") or slide.get("slide_part")
        item = {"part": part, "slide_id": slide_id, "text_boxes": [], "visuals": []}
        spec = specs.get(slide_id, {})
        for box in slide.get("text_boxes", []):
            role = box.get("role")
            texts = box.get("lines") or box.get("texts")
            if role == "title" and spec.get("title") == (texts or [None])[0]:
                texts = [spec["title"]]
            elif role == "body" and spec.get("bullets") and texts == spec["bullets"]:
                texts = spec["bullets"]
            if texts:
                item["text_boxes"].append({"shape_id": box["shape_id"], "texts": texts})
        if spec.get("notes"):
            item["notes"] = [line for line in spec["notes"].splitlines() if line.strip()]
        for visual in slide.get("visuals", []):
            if not visual.get("shape_id") or visual.get("status") == "unverified_or_missing":
                continue
            payload = next((v for v in spec.get("visuals", []) if v["element_id"] == visual.get("element_id")), {})
            if not payload:
                payload = next((edit.get("visual", {}) for edit in reversed(plan["edits"])
                                if edit.get("visual", {}).get("element_id") == visual.get("element_id")), {})
            payload_fields = ("rows", "series", "categories", "path", "data_path", "data_sha256")
            item["visuals"].append({**visual, **{name: payload[name] for name in payload_fields if name in payload}})
        expected[slide_id] = item
    identities = {page["slide_number"]: page for page in baseline.get("slides", [])}
    allowed = set()
    for edit in plan["edits"]:
        source = identities.get(edit.get("slide_number")) or next(
            (page for page in identities.values() if page["slide_id"] == edit.get("slide_id")), {})
        slide_id = source.get("slide_id") or edit.get("slide_id")
        if not slide_id or edit.get("op") == "insert":
            continue
        page = by_id.get(slide_id, {})
        source_part = source.get("part") or source.get("slide_part")
        if source_part:
            allowed.add(source_part)
        if not page or edit.get("op") in {"move", "delete"}:
            continue
        item = expected[slide_id]
        for field in ("title", "bullets", "text", "texts", "new_text", "new_paragraphs"):
            value = edit.get(field)
            if not value:
                continue
            lines = [value] if isinstance(value, str) else value
            # Final paragraph receipts identify exact targets even when an edit used a name or placeholder.
            for box in page.get("text_boxes", []):
                content = box.get("lines") or box.get("texts") or []
                if all(line in content for line in lines):
                    item["text_boxes"] = [record for record in item["text_boxes"]
                                          if record["shape_id"] != box["shape_id"]]
                    item["text_boxes"].append({"shape_id": box["shape_id"], "texts": content})
        if edit.get("notes"):
            notes = edit["notes"]
            item["notes"] = notes.splitlines() if isinstance(notes, str) else notes
    facts = {"slides": list(expected.values())}
    if plan["mode"] == "edit":
        facts["allowed_changed_parts"] = sorted(allowed)
        facts["starter_path"] = plan["starter"]
    elif plan.get("template"):
        facts["template_path"] = plan["template"]
    return facts


def result_object(case, plan):
    return {
        "case_id": case.get("case_id", case.get("id")),
        "mode": plan["mode"], "status": "partial", "sources": plan["sources"],
        "uncertainty": list(plan["uncertainty"]), "change_records": [], "slides": [],
        "slide_count": 0, "slide_plan": [], "evidence_map": [], "speaker_notes": [],
        "presentation_path": None, "slide_diff_path": None, "audit_path": None,
        "render_report": {"status": "pending", "pdf": None, "pngs": [], "uncertainty": []},
        "constraints": plan["constraints"],
    }


def artifact_map(result):
    render_report = result.get("render_report") or {}
    return {key: value for key, value in {
        "presentation": result.get("presentation_path"), "pdf": render_report.get("pdf"),
        "previews": render_report.get("pngs"), "slide_plan": "slide_plan.json",
        "evidence_map": "evidence_map.json", "speaker_notes": "speaker_notes.json",
        "render_report": "render_report.json", "diff": result.get("slide_diff_path"),
        "audit": result.get("audit_path"),
    }.items() if value}


def project(case, core, extra):
    from contract import normalize

    schema = normalize(case.get("output_contract"))
    fields = schema.get("properties", {}) if isinstance(schema, dict) else {}
    mapped = artifact_map(core)
    aliases = {
        "pptx": "presentation", "editable_pptx": "presentation", "pptx_path": "presentation",
        "pptx_file": "presentation", "deck_path": "presentation", "presentation_file": "presentation",
        "editable_presentation": "presentation", "output_pptx": "presentation", "presentation": "presentation",
        "pdf": "pdf", "pdf_path": "pdf", "rendered_pdf": "pdf", "preview_pdf": "pdf",
        "previews": "previews", "preview_images": "previews", "page_previews": "previews",
        "evidence_mapping": "evidence_map", "notes_path": "speaker_notes", "slide_diff": "diff",
    }
    result = {**extra, **core}
    result["artifacts"] = mapped
    for key, spec in fields.items():
        expected = spec.get("type") if isinstance(spec, dict) else None
        location = mapped.get(key, mapped.get(aliases.get(key)))
        if expected == "string" and isinstance(location, str) and not isinstance(result.get(key), str):
            result[key] = location
        elif key in aliases and aliases[key] in mapped and key not in result:
            alias = aliases[key]
            if alias == "evidence_map" and expected == "array":
                result[key] = core["evidence_map"]
            elif alias == "diff" and expected == "object" and core.get("slide_diff"):
                result[key] = core["slide_diff"]
            elif expected != "object":
                result[key] = mapped[alias]
    if isinstance(schema, dict) and schema.get("additionalProperties") is False:
        compulsory = {"case_id", "status", "sources", "uncertainty", "change_records"}
        included = compulsory | set(fields) | set(schema.get("required", []))
        patterns = [re.compile(pattern) for pattern in schema.get("patternProperties", {})]
        result = {key: value for key, value in result.items()
                  if key in included or any(pattern.search(key) for pattern in patterns)}
    return result


def save(args, case, result, extra):
    for field in ("slide_plan", "evidence_map", "speaker_notes", "render_report"):
        write_json(args.output_dir / (field + ".json"), result[field])
    write_json(args.work_dir / "result_state.json", {"core": result, "result_fields": extra})
    output = project(case, result, extra)
    write_json(args.output_dir / "result.json", output)
    return output


def actual_notes(path, slides):
    from opc import NS, Package

    package = Package.read(path)
    result = []
    for page in slides:
        part = page.get("notes_part")
        if part and part in package.parts:
            root = package.root(part)
            lines = []
            for shape in root.findall(".//p:sp", NS):
                ph = shape.find("p:nvSpPr/p:nvPr/p:ph", NS)
                if ph is None or ph.get("type") != "body":
                    continue
                for paragraph in shape.findall("p:txBody/a:p", NS):
                    lines.append("".join(text.text or "" for text in paragraph.findall(".//a:t", NS)))
            note = "\n".join(lines).strip()
        else:
            note = ""
        result.append({"slide_id": page["slide_id"], "notes_part": part, "text": note})
    return result


def validate_saved(args, case):
    from verify import verify

    try:
        output = read_json(args.output_dir / "result.json", source_decimals=False)
        report = verify(case, output, args.output_dir, case_root=args.case.parent)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, ElementTree.ParseError) as exc:
        report = {"passed": False, "errors": [str(exc)], "checks": {}}
    write_json(args.work_dir / "verify_report.json", report)
    for error in report.get("errors", []):
        print(error, file=sys.stderr)
    return report


def finish(args, case, result, extra, *, do_render):
    if do_render and result.get("presentation_path"):
        from render import render

        previous = result.get("render_report", {}).get("uncertainty", [])
        result["uncertainty"] = [item for item in result["uncertainty"] if item not in previous]
        result["status"] = "partial"
        result["render_report"] = {"status": "pending", "pdf": None, "pngs": [], "uncertainty": []}
        pending = issue("render_pending", "PPTX saved. Preview export in progress.")
        result["uncertainty"].append(pending)
        result["render_report"]["uncertainty"].append(pending)
        save(args, case, result, extra)
        result["uncertainty"].remove(pending)
        report = render(args.output_dir / result["presentation_path"], args.output_dir,
                        slide_count=result["slide_count"])
        result["render_report"] = report
        result["uncertainty"].extend(report.get("uncertainty", []))
    elif result.get("presentation_path") and result["render_report"]["status"] == "pending":
        pending = issue("render_pending", "PPTX is saved; PDF and PNG have not been requested in this stage")
        result["render_report"]["uncertainty"] = [pending]
        if pending not in result["uncertainty"]:
            result["uncertainty"].append(pending)
    if not result.get("presentation_path"):
        result["status"] = "partial"
    elif result["uncertainty"] or result["render_report"]["status"] != "complete":
        result["status"] = "partial"
    else:
        result["status"] = "success"
    save(args, case, result, extra)
    # A split build can precede contract-required exports. Verify the full saved result after rendering.
    if result["render_report"]["status"] == "pending" and result.get("presentation_path"):
        return 0
    report = validate_saved(args, case)
    if not report["passed"]:
        result["status"] = "failed"
        result["uncertainty"].append(issue("static_gate_failed", "Static verification found errors",
                                           errors=report.get("errors", [])))
        save(args, case, result, extra)
        validate_saved(args, case)
        return 1
    return 0


def build_or_edit(args, case, plan, info, extra):
    from editor import build_deck, edit_deck

    path = args.output_dir / ARTIFACT
    result = result_object(case, plan)
    save(args, case, result, extra)
    baseline = info["decks"].get("starter", {})
    if plan["mode"] == "edit" and plan.get("starter"):
        metadata = edit_deck(Path(plan["starter"]), path, plan["edits"],
                             snapshot_dir=args.output_dir / "snapshots", slide_metadata=plan["slide_metadata"])
        diff = metadata["slide_diff"]
        write_json(args.output_dir / DIFF, diff)
        result.update({"slide_diff_path": DIFF, "slide_diff": diff, "change_records": metadata["change_records"]})
    elif plan["mode"] == "generate" and plan["slides"]:
        metadata = build_deck(path, plan["slides"], template=Path(plan["template"]) if plan.get("template") else None)
        result["change_records"] = metadata.get("change_records") or [
            {"edit_id": "generate-" + spec["slide_id"], "slide_id": spec["slide_id"], "op": "insert",
             "reason": "Build the approved evidence-bound slide plan", "source": spec["evidence"]}
            for spec in plan["slides"]
        ]
    else:
        result["uncertainty"].append(issue("content_pending", "No evidence-supported deck could be built from the supplied inputs"))
        return finish(args, case, result, extra, do_render=False)
    result["presentation_path"] = ARTIFACT
    available = per_slide(plan, metadata["slides"])
    allocate_timing(available, plan["constraints"])
    result["slides"] = available
    result["slide_count"] = len(available)
    result["slide_plan"] = [
        {key: slide[key] for key in ("slide_id", "role", "title", "claim", "language", "slide_number",
                                    "part", "layout_part", "notes_part", "duration_seconds") if key in slide}
        for slide in available
    ]
    result["speaker_notes"] = actual_notes(path, available)
    result["evidence_map"] = references(available)
    result["uncertainty"].extend(metadata.get("uncertainty", []))
    result["audit_path"] = AUDIT
    write_json(args.output_dir / AUDIT, {
        "presentation": {**fingerprint(path), "path": ARTIFACT},
        "slides": available, "expected": expected_contents(plan, available, baseline),
    })
    return finish(args, case, result, extra, do_render=args.command == "run")


def protect_dirs(args):
    source = args.case.parent
    if any(directory == source or source in directory.parents for directory in (args.output_dir, args.work_dir)):
        raise ValueError("work and output directories must be outside the case input directory")


def main():
    args = arguments()
    paths(args)
    if args.command == "diff":
        path = (args.diff_file or args.output_dir / DIFF).resolve()
        print(path.read_text(encoding="utf-8"), end="")
        return 0
    if args.command == "rollback":
        from editor import rollback

        diff = (args.diff_file or args.output_dir / DIFF).resolve()
        restored = rollback(diff, args.destination)
        print(json.dumps(restored, ensure_ascii=False))
        return 0
    case = read_case(args)
    if args.command == "locate":
        info = inventory(case, args.case, args.task)
        result = locate_text(case, info["sources"], args.query, args.source, args.limit)
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
        return 0
    protect_dirs(args)
    if args.command == "verify":
        return 0 if validate_saved(args, case)["passed"] else 1
    if args.command == "render":
        state = read_json(args.work_dir / "result_state.json")
        extra = read_json(args.result_fields) if args.result_fields else state["result_fields"]
        return finish(args, case, state["core"], extra, do_render=True)
    provided = input_plan(args, case)
    info = inspect(args, case, provided)
    if args.command == "inspect":
        print(args.work_dir / "inventory.json")
        return 0
    plan = prepare_plan(case, provided, info, args.case.parent, info["decks"].get("starter"))
    write_json(args.work_dir / "plan.json", plan)
    if args.command == "plan":
        print(args.work_dir / "plan.json")
        return 0
    extra = read_json(args.result_fields) if args.result_fields else plan["result_fields"]
    if not isinstance(extra, dict):
        raise ValueError("result_fields must be a JSON object")
    try:
        return build_or_edit(args, case, plan, info, extra)
    except (OSError, ValueError, KeyError, ElementTree.ParseError, zipfile.BadZipFile) as exc:
        result = result_object(case, plan)
        result["status"] = "failed"
        result["uncertainty"].append(issue("build_failed", str(exc)))
        save(args, case, result, extra)
        validate_saved(args, case)
        print(f"p03: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, ElementTree.ParseError, zipfile.BadZipFile) as exc:
        print(f"p03: {exc}", file=sys.stderr)
        sys.exit(1)
