#!/usr/bin/env python3
"""Harbor and local entry points for academic presentation template adaptation."""

import argparse
import json
from pathlib import Path
import re
import sys
import tempfile
import traceback
from xml.etree import ElementTree as ET
import zipfile

from assets import resolve_input
from audit import verify
from casework import BANNED_CHARS, Case, fingerprint, issue, locate_text, prepare, read_json, write_json
from contract import REPORT_NAME, project, public_result, required_name
from content import notes_content
from layout import choose_layout, placeholders
from opc import Deck, Package, digest, theme_info
from rendering import font_report, probe, render
from writer import build


VERSION = "p02-3.0"
NOT_RENDERED = {"status": "not_run", "pdf": None, "previews": [], "pdf_pages": None, "checks": [], "tools": {}}
RENDER_ISSUES = {"render_not_run", "render_unavailable", "render_check_incomplete", "render_failed",
                 "font_substitution_possible", "static_gate_issue"}
CLI_FAILURE = (ValueError, OSError, KeyError, AttributeError, TypeError, ET.ParseError,
               zipfile.BadZipFile, RecursionError, OverflowError, re.error)


def summary(template):
    result = {"slide_size_emu": list(template.size), "masters": [], "layouts": [], "themes": []}
    for master in template.masters:
        result["masters"].append({"part": master, "sha256": digest(template.package.parts[master]),
                                  "theme": template.themes[master]})
    for part in dict.fromkeys(template.themes.values()):
        result["themes"].append({"part": part, "sha256": digest(template.package.parts[part]),
                                 **theme_info(template.package.root(part))})
    for part, layout in template.layouts.items():
        result["layouts"].append({"layout_id": part, "name": layout["name"], "type": layout["type"],
                                  "sha256": digest(template.package.parts[part]), "master": layout["master"],
                                  "theme": layout["theme"], "color_mapping": layout["color_mapping"],
                                  "placeholders": [{"attrs": ph["attrs"], "type": ph["kind"], "bbox_emu": ph["box"],
                                                    "style": {key: value for key, value in ph["style"].items() if key != "fill"}}
                                                   for ph in placeholders(layout)]})
    return result


def inspect_case(ctx, work):
    template = Deck(Package.read(ctx.template)) if ctx.template else None
    starter = Deck(Package.read(ctx.starting)) if ctx.starting else None
    extracted = ctx.texts()
    extraction = work / "source_text.json"
    write_json(extraction, extracted)
    receipt = ctx.view()
    receipt["source_text"] = str(extraction)
    receipt["tools"] = probe()
    if template:
        receipt["template_report"] = summary(template)
    if starter:
        receipt["starting_slide_count"] = len(starter.ordered)
        receipt["starting_slide_size_emu"] = list(starter.size)
        receipt["starting_slide_parts"] = starter.ordered
    write_json(work / "inspection.json", receipt)
    return receipt


def map_case(ctx, work, template, slides):
    rows = []
    for slide in slides:
        layout, reason = choose_layout(template, slide)
        rows.append({"slide_id": slide["slide_id"], "source_index": slide.get("source_index"),
                     "source_layout_id": slide.get("old_layout_id"), "layout_id": layout["layout_id"],
                     "layout_name": layout["name"], "master": layout["master"], "theme": layout["theme"],
                     "reason": reason, "requested_layout": slide.get("layout"),
                     "placeholder_boxes": [{"placeholder": item["attrs"], "bbox_emu": item["box"]}
                                           for item in placeholders(layout)]})
    preview = {**ctx.view(), "layout_mapping_records": rows}
    write_json(work / "template_mapping.json", preview)
    return preview


def draft(ctx):
    return {
        "case_id": ctx.case_id, "engine_version": VERSION, "status": "partial",
        "mode": "migration" if ctx.starting else "materials",
        "sources": ctx.sources, "uncertainty": [*ctx.issues, issue("adaptation_pending", "Adaptation has not completed")],
        "change_records": [{"action": "case_loaded", "engine_version": VERSION}],
        "pptx_path": None, "pdf_path": None, "preview_paths": [], "artifacts": {},
        "render_report": NOT_RENDERED.copy(), "static_report": {"status": "pending", "errors": []},
        "slide_count": 0, "slide_records": [], "layout_mapping_records": [], "layout_fallback_records": [],
        "page_deviation_records": [], "evidence_map": [], "page_evidence_map": [], "speaker_notes": [],
        "figure_records": [], "template_report": {}, "font_report": {}, "constraints": ctx.constraints.copy(),
    }


def contract_extras(plan):
    extras = plan.get("contract_fields", {})
    if not isinstance(extras, dict):
        raise ValueError("plan.contract_fields must contain a JSON object")
    return extras


def receipt_with_notes(result, deck):
    for row in result["slide_records"]:
        notes, _ = notes_content(deck, row["slide_part"])
        result["speaker_notes"].append({"slide_id": row["slide_id"], "notes_part": row["notes_part"],
                                         "notes": notes, "duration_seconds": row["duration_seconds"]})
        result["page_evidence_map"].append({"slide_id": row["slide_id"], "evidence_ids": row["evidence_ids"]})
        for asset in row["elements"]:
            if asset["role"] in {"image", "table", "chart", "native"}:
                result["figure_records"].append({"slide_id": row["slide_id"], **asset})


def adapt_case(ctx, output, work, template, starter, prepared):
    slides, evidence, constraints, lang, split, basis, _ = prepared
    result = draft(ctx)
    name = required_name(ctx.contract, "pptx") or "deck.pptx"
    dest = output / name
    if dest.resolve() in {ctx.template, ctx.starting} or dest.is_symlink():
        raise ValueError("Output PPTX must differ from starting and template files")
    limit = constraints.get("slide_count", constraints.get("max_slides"))
    rows, fallback, issues = build(template, slides, dest, lang=lang, allow_split=split, slide_limit=limit)
    deck = Deck(Package.read(dest))
    indexed = {slide["slide_id"]: slide for slide in slides}
    for row in rows:
        logical = indexed[row["source_slide_id"]]
        row["duration_seconds"] = logical["duration_seconds"] if row["changes"]["continuation"] == 1 else None
    fonts, font_issues = font_report(template, [{**row, "text": indexed[row["source_slide_id"]]["paragraphs"]}
                                                for row in rows], lang, work)
    templ = summary(template)
    templ.update({"source_id": ctx.inputs[ctx.template]["source_id"], "slide_size_emu": list(template.size),
                  "starting_slide_size_emu": list(starter.size) if starter else None,
                  "starting_slide_count": len(starter.ordered) if starter else 0,
                  "target_bound_slides": len(rows)})
    result.update({
        "mode": "migration" if starter else "materials", "plan_basis": basis, "language": lang,
        "constraints": constraints, "pptx_path": name, "slide_count": len(rows), "slide_records": rows,
        "layout_fallback_records": fallback, "evidence_map": list(evidence.values()), "template_report": templ,
        "font_report": fonts, "artifacts": {"pptx": {"path": name, **fingerprint(dest)}},
        "uncertainty": [*ctx.issues, *issues, issue("render_not_run", "Preview export is pending")],
        "layout_mapping_records": [{key: row[key] for key in ("slide_id", "source_slide", "source_index", "slide_part",
                                                             "layout_id", "layout_name", "master", "theme",
                                                             "layout_selection", "template_inheritance")} for row in rows],
        "page_deviation_records": [{"slide_id": row["slide_id"], **row["changes"], "target_layout_id": row["layout_id"],
                                    "target_boxes_emu": [{"element_id": elem["element_id"], "role": elem["role"],
                                                          "bbox_emu": elem["bbox_emu"]} for elem in row["elements"]]}
                                   for row in rows],
        "change_records": [
            {"action": "built_from_target_template", "mode": "migration" if starter else "materials",
             "target_template": ctx.inputs[ctx.template]["source_id"], "pages": len(rows), "engine_version": VERSION},
            {"action": "layout_and_readability", "mapping_records": len(rows), "fallback_records": len(fallback),
             "notes_parts": len(rows), "plan_basis": basis},
        ],
    })
    fonts["diagnostics"] = font_issues
    receipt_with_notes(result, deck)
    return result


def add_render(ctx, result, output, work):
    if not result.get("pptx_path"):
        raise ValueError("No editable PPTX is recorded; run adapt first")
    path = resolve_input(output, result["pptx_path"])
    pdf_name = required_name(ctx.contract, "pdf") or "deck.pdf"
    report, issues = render(path, output, work, result["slide_records"],
                            result["template_report"]["slide_size_emu"], pdf_name, result["font_report"])
    result["render_report"] = report
    result["pdf_path"] = report["pdf"]["path"] if report["pdf"] else None
    result["preview_paths"] = [entry["path"] for entry in report["previews"]]
    if report["pdf"]:
        result["artifacts"]["pdf"] = report["pdf"]
    else:
        result["artifacts"].pop("pdf", None)
    result["artifacts"]["previews"] = report["previews"]
    result["uncertainty"] = [item for item in result["uncertainty"] if item.get("kind") not in RENDER_ISSUES]
    report["diagnostics"] = issues
    if report["status"] != "verified":
        result["uncertainty"].extend(issues or [issue("render_check_incomplete", "Preview checks did not complete")])
    result["change_records"] = [entry for entry in result["change_records"] if entry["action"] != "render_attempt"]
    result["change_records"].append({"action": "render_attempt", "status": report["status"], "backend": report.get("backend"),
                                      "pdf_pages": report.get("pdf_pages"), "png_previews": len(report["previews"])})
    result["status"] = "success" if report["status"] == "verified" and not result["uncertainty"] else "partial"
    return result


def store(ctx, result, output, extras):
    target = output / "result.json"
    projected = project(result, ctx.contract, extras)
    public = public_result(projected, ctx.contract)
    if public is not projected:
        write_json(output / REPORT_NAME, projected)
    write_json(target, public)
    return target


def save_failure(ctx, result, output, extras, message):
    if result is None:
        result = draft(ctx) if ctx else {"case_id": None, "sources": [], "change_records": [], "uncertainty": []}
    result["status"] = "partial" if result.get("pptx_path") else "failed"
    result["uncertainty"] = [item for item in result.get("uncertainty", []) if item.get("kind") != "adaptation_pending"]
    if ctx:
        result["uncertainty"].extend(item for item in ctx.issues if item not in result["uncertainty"])
    result["uncertainty"].append(issue("execution_error", message))
    if ctx:
        try:
            store(ctx, result, output, extras)
            return
        except CLI_FAILURE as exc:
            result["uncertainty"].append(issue("contract_projection_error", BANNED_CHARS.sub("[invalid character]", str(exc))))
    write_json(output / "result.json", result)


def final_gate(ctx, result, output, work, extras):
    path = store(ctx, result, output, extras)
    preliminary = verify(ctx, read_json(path), output)
    result["static_report"] = preliminary
    current = store(ctx, result, output, extras)
    report = verify(ctx, read_json(current), output)
    if report["errors"] or report["warnings"]:
        result["status"] = "partial" if result.get("pptx_path") else "failed"
        result["uncertainty"] = [item for item in result["uncertainty"] if item.get("kind") != "static_gate_issue"]
        for message in [*report["errors"], *report["warnings"]]:
            result["uncertainty"].append(issue("static_gate_issue", message))
        result["static_report"] = report
        current = store(ctx, result, output, extras)
        report = verify(ctx, read_json(current), output)
    write_json(work / "verify_report.json", report)
    print(f"{result['status']} | static={report['status']} | slides={report['slides']} | "
          f"render={result['render_report']['status']} | {current}")
    for text in report["errors"][:12]:
        print(f"ERROR {text}", file=sys.stderr)
    return 1 if report["errors"] else 0


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("run", "inspect", "locate", "map-template", "adapt", "render", "verify"))
    parser.add_argument("--input-dir", type=Path, help="Case directory, containing case.json and task.md")
    parser.add_argument("--case", type=Path, help="Override path to case.json")
    parser.add_argument("--task", type=Path, help="Override path to task.md")
    parser.add_argument("--plan", type=Path, help="Reviewed JSON slide plan or migration annotations")
    parser.add_argument("--template", help="Explicit template path within the case input directory")
    parser.add_argument("--starting", help="Explicit starting PPTX path within the case input directory")
    parser.add_argument("--output-dir", type=Path, help="Final result and artifacts directory")
    parser.add_argument("--work-dir", type=Path, help="Working reports and isolated renderer profile")
    parser.add_argument("--debug", action="store_true", help="Show exception trace for local diagnostics")
    parser.add_argument("--query", help="Keyword or phrase for locate")
    parser.add_argument("--source", help="Restrict locate to this source_id")
    parser.add_argument("--limit", type=int, default=8, help="Maximum hits for locate")
    args = parser.parse_args()
    if args.command == "locate" and (not (args.query or "").strip() or args.limit < 1):
        parser.error("locate requires --query and a positive --limit")
    return args


def main():
    args = arguments()
    input_dir = args.input_dir or (Path("/input") if Path("/input/case.json").is_file() else Path.cwd())
    case_path = (args.case or input_dir / "case.json").resolve()
    if args.command == "locate":
        try:
            ctx = Case(case_path, args.task, args.plan, args.template, args.starting)
            hits = locate_text(ctx, args.query, args.source, args.limit)
            print(json.dumps({"case_id": ctx.case_id, "query": args.query, "hit_count": len(hits), "hits": hits},
                             ensure_ascii=False, separators=(",", ":")))
            return 0
        except CLI_FAILURE as exc:
            print(f"ERROR {exc}", file=sys.stderr)
            return 1
    harbor = case_path.parent == Path("/input").resolve()
    work = (args.work_dir or (Path("/app/work") if harbor else Path(tempfile.mkdtemp(prefix="p02-work-", dir="/tmp")))).resolve()
    output = (args.output_dir or (Path("/app/output") if harbor else work / "output")).resolve()
    work.mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    result_path = output / "result.json"
    ctx, result = None, None
    extras = {}
    try:
        ctx = Case(case_path, args.task, args.plan, args.template, args.starting)
        if args.command == "verify":
            report = verify(ctx, read_json(result_path, validate=False), output)
            write_json(work / "verify_report.json", report)
            print(f"verify={report['status']} | slides={report['slides']} | target={report['target_layout_slides']} | "
                  f"report={work / 'verify_report.json'}")
            for message in report["errors"]:
                print(f"ERROR {message}", file=sys.stderr)
            return 1 if report["errors"] else 0
        if args.command == "render":
            result = read_json(result_path)
            if public_result(result, ctx.contract) is not result and (output / REPORT_NAME).is_file():
                detail = read_json(output / REPORT_NAME)
                if public_result(detail, ctx.contract) != result:
                    raise ValueError("Current result does not match its adaptation report")
                result = detail
            result = add_render(ctx, result, output, work)
            return final_gate(ctx, result, output, work, {})
        if args.command == "inspect":
            receipt = inspect_case(ctx, work)
            print(f"{work / 'inspection.json'} | sources={len(receipt['sources'])} | mode={receipt['mode']}")
            return 0
        if args.command in {"adapt", "run"}:
            result = draft(ctx)
            store(ctx, result, output, extras)
        if not ctx.template:
            raise ValueError("No target template identified in the actual case input")
        template = Deck(Package.read(ctx.template))
        starter = Deck(Package.read(ctx.starting)) if ctx.starting else None
        if args.command == "run":
            inspect_case(ctx, work)
        prepared = prepare(ctx, starter)
        mapping = map_case(ctx, work, template, prepared[0])
        if args.command == "map-template":
            print(f"{work / 'template_mapping.json'} | planned pages={len(mapping['layout_mapping_records'])}")
            return 0
        extras = contract_extras(prepared[-1])
        result = adapt_case(ctx, output, work, template, starter, prepared)
        store(ctx, result, output, extras)
        if args.command == "run":
            result = add_render(ctx, result, output, work)
        return final_gate(ctx, result, output, work, extras)
    except CLI_FAILURE as exc:
        message = BANNED_CHARS.sub("[invalid character]", str(exc))
        if args.command in {"run", "adapt", "render"} and (ctx or not result_path.exists()):
            save_failure(ctx, result, output, extras, message)
        if args.debug:
            traceback.print_exc()
        print(f"ERROR {message}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

