#!/usr/bin/env python3
"""P04 command line for local and Harbor academic presentation runs."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
sys.dont_write_bytecode = True
from pathlib import Path
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from deck import audit_deck, build_deck, inspect_template
from gates import (COMMON_FIELDS, artifact_path, audit_artifacts, audit_model, contract_schema,
                   required_artifacts, schema_errors)
from inputs import fingerprint, issue, load_context, search, read_json, write_json
from planning import make_plan, make_profile
from rendering import probe_renderers, render_deck, verify_render


FILES = {
    "inventory": "input_inventory.json", "audience": "audience_brief.json", "plan": "slide_plan.json",
    "evidence": "evidence_map.json", "tradeoffs": "editorial_tradeoffs.json", "qa": "qa_prep.json",
    "notes": "speaker_notes.md", "deck": "presentation.pptx", "build": "build_report.json", "render": "render_report.json",
    "manifest": "run_manifest.json", "result": "result.json", "verify": "verify_report.json",
}
RESULT_NAMES = {
    "presentation": ("editable_presentation", "editable_deck", "presentation_artifact", "deck_path",
                     "presentation_file", "pptx", "pptx_path", "pptx_file", "slide_deck", "editable_pptx"),
    "slide_plan": ("page_plan", "slide_outline", "narrative_plan", "presentation_plan", "outline"),
    "slides": ("pages", "page_structure", "slide_structure", "slide_manifest", "page_manifest"),
    "evidence_map": ("page_evidence", "page_evidence_map", "claim_evidence_map", "slide_evidence",
                     "slide_evidence_map", "evidence_mapping", "source_mapping"),
    "audience_brief": ("audience_profile", "audience", "report_goal_and_audience"),
    "editorial_tradeoffs": ("tradeoffs", "content_tradeoffs", "editorial_decisions", "content_selection"),
    "qa_prep": ("qa", "q_and_a", "qa_defense", "anticipated_questions", "questions", "backup_qa"),
    "speaker_notes": ("notes", "speaker_script", "talk_script", "transcript"),
    "timing": ("time_budget", "page_budget", "timing_plan", "timing_summary"),
    "template_result": ("template", "template_compliance", "template_checks", "template_report"),
    "render_report": ("render_check", "render", "render_checks", "export_checks", "render_review", "rendering"),
    "rendered_pdf": ("preview_pdf", "pdf_preview", "pdf", "pdf_path", "export_pdf"),
    "rendered_pngs": ("preview_pngs", "png_previews", "png_paths", "slide_previews"),
    "artifact_manifest": ("outputs", "output_files", "deliverables", "files"),
    "version_records": ("version_history", "render_and_version_records", "version_record", "revision_records"),
}


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--case", "--case-json", dest="case", type=Path)
    shared.add_argument("--task", "--task-md", dest="task", type=Path)
    shared.add_argument("--output", "--output-dir", dest="output", type=Path, default=Path("/app/output"))
    shared.add_argument("--evidence", type=Path, help="Verified curation JSON override")
    shared.add_argument("--template", type=Path, help="PPTX or POTX template override")
    shared.add_argument("--contract-values", type=Path, help="Additional verified fields required by the instance contract")
    shared.add_argument("--renderer", choices=("auto", "native", "stdlib", "off"), default="auto")
    shared.add_argument("--render-timeout", type=int, default=100)
    steps = parser.add_subparsers(dest="step", required=True)
    for step in ("inspect", "profile", "plan", "build", "render", "verify", "run"):
        steps.add_parser(step, parents=[shared])
    lookup = steps.add_parser("locate", parents=[shared])
    lookup.add_argument("--query", required=True)
    lookup.add_argument("--source")
    lookup.add_argument("--limit", type=int, default=8)
    return parser.parse_args()


def save(output, field, value):
    write_json(output / FILES[field], value)


def get(output, field, default=None):
    path = output / FILES[field]
    return read_json(path) if path.is_file() else default


def _issue_list(*lists):
    observed = set()
    values = []
    for group in lists:
        for item in group:
            item = item if isinstance(item, dict) else issue("stage_notice", str(item))
            key = json.dumps(item, ensure_ascii=False, sort_keys=True)
            if key not in observed:
                values.append(item)
                observed.add(key)
    return values


def _context(args):
    old = get(args.output, "manifest", {}) if args.step not in {"run", "inspect", "locate"} else {}
    case = args.case or Path(old.get("case", "/input/case.json"))
    task = args.task or Path(old.get("task", str(case.parent / "task.md")))
    if old and Path(old.get("case", "")).resolve() != case.resolve():
        old = {}
        if not args.task:
            task = case.parent / "task.md"
    template = args.template or old.get("template")
    evidence = args.evidence or old.get("evidence")
    extra = args.contract_values or old.get("contract_values")
    context = load_context(case, task, evidence, template)
    context["extra_path"] = Path(extra).resolve() if extra else None
    context["extra"] = read_json(extra) if extra else {}
    if not isinstance(context["extra"], dict):
        raise ValueError("Additional contract values must be a JSON object")
    if extra:
        context["sources"].append({"source_id": "input-contract-values", "path": str(context["extra_path"]),
                                   "status": "read", "role": "contract_values", "version": "unspecified",
                                   "publication_type": "task_input", **fingerprint(context["extra_path"])})
    return context


def _record_manifest(context, output):
    manifest = {"extraction_mode": context["mode"], "normalization_notes": context["normalization_notes"], "case": str(context["case_path"]), "task": str(context["task_path"])}
    for key, field in (("template", "template"), ("evidence", "evidence_path"), ("contract_values", "extra_path")):
        if context[field]:
            manifest[key] = str(context[field])
    save(output, "manifest", manifest)


def do_inspect(context, output):
    template = context["template"]
    template_report = None
    if template and template.is_file():
        try:
            template_report = inspect_template(template)
        except (ValueError, OSError, ParseError, BadZipFile, KeyError) as error:
            template_report = {"status": "invalid", "path": str(template), "message": str(error)}
    inventory = {"case_id": context["case"]["case_id"], "sources": context["sources"],
                 "output_contract": context["case"].get("output_contract"),
                 "extraction_mode": context["mode"], "evidence_items": len(context["items"]),
                 "source_text": [{"source_id": key, "pages": [{"page": i, "excerpt": text[:7500]}
                                                             for i, text in enumerate(pages[:3], 1)]}
                                 for key, pages in context["pages"].items() if pages],
                 "template": template_report, "renderers": probe_renderers(), "uncertainty": context["uncertainty"]}
    save(output, "inventory", inventory)
    return inventory


def _evidence_map(context, plan):
    index = {item["evidence_id"]: item for item in context["items"]}
    return [{"slide_id": slide["slide_id"], "single_claim": slide["single_claim"], "role": slide["role"],
             "evidence_strength": slide["evidence_strength"],
             "sources": [{key: index[identifier][key] for key in ("evidence_id", "source_id", "locator", "quote",
                                                                 "anchor", "strength", "missing_reason")}
                         for identifier in slide["evidence_ids"]],
             "visuals": [{"element_id": visual["element_id"], "kind": visual["kind"], "evidence_id": visual["evidence_id"]}
                         for visual in slide["visuals"]]}
            for slide in plan["slides"]]


def do_plan(context, profile, output):
    plan, questions, decisions = make_plan(context, profile)
    save(output, "plan", plan)
    save(output, "qa", {"case_id": context["case"]["case_id"], "questions": questions})
    save(output, "tradeoffs", {"case_id": context["case"]["case_id"], "decisions": decisions})
    save(output, "evidence", {"extraction_mode": context["mode"], "case_id": context["case"]["case_id"], "slides": _evidence_map(context, plan)})
    notes = ["# " + plan["presentation_title"], ""]
    for slide in plan["slides"]:
        notes.extend(["## " + slide["slide_id"], "", *[line + "\n" for line in slide["notes"]]])
    notes.append("## Q&A\n")
    for row in questions:
        notes.extend([f"### {row['qa_id']} {row['question']}", "", row["defense_boundary"], "",
                      *[f"- {point['text']}" for point in row["answer_points"]], ""])
        for citation in row["sources"]:
            notes.append(f"- {citation['source_id']} · {citation['locator']} · {citation['observed_anchor']}")
        notes.append("")
    (output / FILES["notes"]).write_text("\n".join(notes) + "\n", encoding="utf-8")
    return plan


def do_build(context, output, plan):
    template = context["template"]
    warnings = []
    if template and not template.is_file():
        warnings.append(issue("template_missing", "The requested template is absent; the fallback master was used.",
                              source_path=str(template)))
        template = None
    if template:
        try:
            metadata = build_deck(plan, output / FILES["deck"], template)
        except (BadZipFile, ParseError, OSError, KeyError, ValueError) as error:
            warnings.append(issue("template_build_failed", str(error), source_path=str(template)))
            metadata = build_deck(plan, output / FILES["deck"])
    else:
        metadata = build_deck(plan, output / FILES["deck"])
    metadata["path"] = FILES["deck"]
    metadata["file"] = fingerprint(output / FILES["deck"])
    metadata["uncertainty"] = _issue_list(metadata.get("uncertainty", []), warnings)
    save(output, "build", metadata)
    return metadata


def _list_artifacts(output, stage, render):
    keys = ["inventory", "manifest"]
    if stage in {"profile", "plan", "build", "render"}:
        keys.append("audience")
    if stage in {"plan", "build", "render"}:
        keys.extend(("plan", "qa", "tradeoffs", "evidence", "notes"))
    if stage in {"build", "render"}:
        keys.extend(("deck", "build"))
    if stage == "render":
        keys.append("render")
    paths = [(key, FILES[key]) for key in keys]
    if render.get("pdf"):
        paths.append(("preview_pdf", render["pdf"]))
    paths.extend(("preview_png", name) for name in render.get("pngs", []))
    return [{"kind": kind, "path": name, **fingerprint(path)} for kind, name in paths
            if (path := artifact_path(output, name)) is not None and path.is_file()]


def _kind_suitable(value, schema):
    return not schema_errors(value, schema)


def _published_result(context, output, stage, profile=None, plan=None, build=None, render=None, extra_issues=()):
    profile, plan, build, render = profile or {}, plan or {}, build or {}, render or {}
    questions = get(output, "qa", {}).get("questions", []) if plan else []
    decisions = get(output, "tradeoffs", {}).get("decisions", []) if plan else []
    mapping = get(output, "evidence", {}).get("slides", []) if plan else []
    notices = _issue_list(context["uncertainty"], profile.get("uncertainty", []), plan.get("uncertainty", []),
                          build.get("uncertainty", []), render.get("uncertainty", []), extra_issues)
    if stage == "render" and render.get("status") != "complete" and not render.get("uncertainty"):
        notices.append(issue("render_incomplete", f"Render status: {render.get('status', 'missing')}"))
    artifacts = _list_artifacts(output, stage, render)
    steps = [("inspect", "Fingerprint actual source files and resolve declared evidence."),
             ("profile", "Translate the intended audience and goal into editorial and timing constraints."),
             ("plan", "Allocate the narrative beats, source citations and question coverage."),
             ("build", "Write an editable Office package with page-by-page layout and notes."),
             ("render", "Export and inspect the actual Office package using the recorded renderer.")]
    changed = [record for name, record in steps[:[name for name, _ in steps].index(stage) + 1]]
    result = {"case_id": context["case"]["case_id"], "status": "partial" if notices or stage != "render" else "success",
              "sources": context["sources"], "uncertainty": notices,
              "change_records": [{"step": name, "change": line}
                                 for (name, _), line in zip(steps, changed)]}
    notes = [{"slide_id": slide["slide_id"], "notes": slide["notes"]} for slide in plan.get("slides", [])]
    backups = [slide for slide in plan.get("slides", []) if slide["is_backup"]]
    versions = {"deck_sha256": build.get("file", {}).get("sha256"), "template": build.get("template"),
                "renderer": render.get("engine"), "artifact_fingerprints": artifacts}
    canonical = {
        "presentation": [build.get("path"), build],
        "slide_plan": [plan, plan.get("slides", []), FILES["plan"]] if plan else [],
        "slides": [plan.get("slides", []), plan, FILES["plan"]] if plan else [],
        "evidence_map": [mapping, {"slides": mapping}, FILES["evidence"]] if plan else [],
        "audience_brief": [profile, FILES["audience"]] if profile else [],
        "editorial_tradeoffs": [decisions, {"decisions": decisions}, FILES["tradeoffs"]] if plan else [],
        "qa_prep": [questions, {"questions": questions}, FILES["qa"]] if plan else [],
        "speaker_notes": [notes, {"slides": notes}, FILES["notes"]] if plan else [],
        "timing": [plan.get("metrics"), plan.get("budget")],
        "template_result": [build, build.get("template")] if build else [],
        "render_report": [render, FILES["render"]] if render else [],
        "rendered_pdf": [render.get("pdf")],
        "rendered_pngs": [render.get("pngs", [])] if render else [],
        "artifact_manifest": [artifacts, {item["path"]: item for item in artifacts}],
        "artifacts": [artifacts, {item["path"]: item for item in artifacts}],
        "version_records": [versions, [versions]],
        "backup_slides": [backups],
        "presentation_title": [plan.get("presentation_title")],
        "goal": [profile.get("goal")],
        "audience": [profile.get("stated_audience"), profile],
        "duration_seconds": [profile.get("budget", {}).get("duration_seconds")],
        "slide_count": [len(plan.get("slides", []))] if plan else [],
    }
    aliases = {alias: canonical[key] for key, names in RESULT_NAMES.items() for alias in names}
    schema = contract_schema(context["case"].get("output_contract"))
    definitions = schema.get("properties", {})
    requested = set(schema.get("required", ())) | definitions.keys()
    fields = (set(canonical) | requested if schema.get("additionalProperties") is not False else requested) - COMMON_FIELDS
    supplement = context["extra"]
    for key in sorted(fields):
        if key in supplement and key in requested:
            result[key] = supplement[key]
            continue
        candidates = [candidate for candidate in canonical.get(key, aliases.get(key, [])) if candidate is not None]
        if candidates:
            result[key] = next((candidate for candidate in candidates if _kind_suitable(candidate, definitions.get(key, {}))),
                               candidates[0])
    if stage == "render":
        # Contract-declared output names can alias real sidecars, previews and the actual deck.
        for name in required_artifacts(context["case"].get("output_contract"), result):
            target = artifact_path(output, name)
            if target is None or target.exists() or target.name == "result.json":
                continue
            stem = target.stem.lower()
            source_name = {".pptx": build.get("path"), ".pdf": render.get("pdf")}.get(target.suffix)
            if target.suffix == ".json":
                source_name = next((FILE for key, FILE in FILES.items()
                                    if key in {"audience", "plan", "qa", "evidence", "tradeoffs", "build", "render"}
                                    and FILE.removesuffix(".json") in stem), None)
            if target.suffix == ".md" and any(word in stem for word in ("notes", "script", "talk")):
                source_name = FILES["notes"]
            source = artifact_path(output, source_name)
            if source is not None and source.is_file():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
        errors = schema_errors(result, schema)
        if errors:
            result["status"] = "partial"
            result["uncertainty"] = _issue_list(result["uncertainty"], [issue("output_contract", error) for error in errors])
    save(output, "result", result)
    return result


def _audit_consistency(result, output, profile, plan, questions, decisions, render, build, context):
    errors = []
    for key, expected in (
        ("audience_brief", (profile, FILES["audience"])),
        ("slide_plan", (plan, plan["slides"], FILES["plan"])),
        ("slides", (plan["slides"], plan, FILES["plan"])),
        ("qa_prep", (questions, {"questions": questions}, FILES["qa"])),
        ("editorial_tradeoffs", (decisions, {"decisions": decisions}, FILES["tradeoffs"])),
        ("render_report", (render, FILES["render"])),
        ("template_result", (build, build.get("template"))),
    ):
        if key in result and result[key] not in expected and key not in context["extra"]:
            errors.append(f"result.{key} disagrees with its saved sidecar")
    mapping = get(output, "evidence", {}).get("slides")
    if mapping != _evidence_map(context, plan):
        errors.append("evidence map differs from the source anchors or saved slide plan")
    if render.get("status") != "complete" and result.get("status") == "success":
        errors.append("success requires a complete truthful render receipt")
    if not (output / FILES["notes"]).is_file():
        errors.append("speaker notes sidecar is missing")
    elif (output / FILES["notes"]).read_text(encoding="utf-8").count("```") % 2:
        errors.append("speaker notes contain an unclosed Markdown fence")
    return errors


def do_verify(context, output):
    errors = []
    try:
        profile, plan, build, render, result = [get(output, key) for key in ("audience", "plan", "build", "render", "result")]
        questions = get(output, "qa", {}).get("questions")
        decisions = get(output, "tradeoffs", {}).get("decisions")
        if not all(isinstance(value, dict) for value in (profile, plan, build, render, result)):
            raise ValueError("required plan, build, render, audience or result sidecar is missing")
        if not isinstance(questions, list) or not isinstance(decisions, list):
            raise ValueError("required Q&A mapping or editorial decisions are missing")
        expected_profile = {"case_id": context["case"]["case_id"], **make_profile(context)}
        if profile != expected_profile:
            errors.append("audience brief or timing constraints differ from the actual input")
        errors.extend(audit_model(context, expected_profile, plan, questions, decisions, result, output))
        deck = output / FILES["deck"]
        use_template = context["template"] if build.get("mode") == "template" else None
        if context["template"] and use_template is None:
            if not any(item.get("kind") in {"template_missing", "template_build_failed"} for item in build.get("uncertainty", [])):
                errors.append("requested template was not inherited and no failure was recorded")
        errors.extend(audit_deck(deck, plan, use_template))
        errors.extend(verify_render(deck, output, render))
        errors.extend(_audit_consistency(result, output, profile, plan, questions, decisions, render, build, context))
        artifacts = result.get("artifact_manifest", result.get("artifacts"))
        if isinstance(artifacts, dict):
            artifacts = list(artifacts.values())
        if artifacts is None and contract_schema(context["case"].get("output_contract")).get("additionalProperties") is False:
            artifacts = _list_artifacts(output, "render", render)
        errors.extend(audit_artifacts(output, artifacts))
    except (TypeError, AttributeError, KeyError, ValueError, OSError, BadZipFile, ParseError) as error:
        errors.append(f"malformed or missing required verification input: {error}")
    save(output, "verify", {"case_id": context["case"]["case_id"], "passed": not errors, "errors": errors})
    if errors:
        for error in errors:
            print(f"FAIL {error}", file=sys.stderr)
    else:
        print(f"PASS {context['case']['case_id']}: {len(plan['slides'])} slides; {plan['metrics']['scheduled_seconds']} s")
    return errors


def main():
    args = cli()
    args.output = args.output.resolve()
    try:
        context = _context(args)
        if args.step == "locate":
            print(json.dumps(search(context,args.query,args.source,args.limit),ensure_ascii=False,indent=2))
            return 0
        args.output.mkdir(parents=True, exist_ok=True)
        if args.step == "verify":
            return int(bool(do_verify(context, args.output)))
        _record_manifest(context, args.output)
        output = args.output
        if args.step in {"inspect", "run"}:
            do_inspect(context, output)
            _published_result(context, output, "inspect")
            if args.step == "inspect":
                return 0
        if args.step in {"profile", "run"}:
            profile = {"case_id": context["case"]["case_id"], **make_profile(context)}
            save(output, "audience", profile)
            _published_result(context, output, "profile", profile=profile)
            if args.step == "profile":
                return 0
        else:
            profile = get(output, "audience")
            if profile is None:
                profile = {"case_id": context["case"]["case_id"], **make_profile(context)}
                save(output, "audience", profile)
        if args.step in {"plan", "run"}:
            plan = do_plan(context, profile, output)
            _published_result(context, output, "plan", profile=profile, plan=plan)
            if args.step == "plan":
                return 0
        else:
            plan = get(output, "plan")
            if plan is None:
                raise ValueError("Run plan before build/render or use run")
        if args.step in {"build", "run"}:
            build = do_build(context, output, plan)
            _published_result(context, output, "build", profile=profile, plan=plan, build=build)
            if args.step == "build":
                return 0
        else:
            build = get(output, "build")
            if build is None:
                raise ValueError("Run build before render or use run")
        render = render_deck(output / FILES["deck"], output, mode=args.renderer, timeout=args.render_timeout)
        save(output, "render", render)
        _published_result(context, output, "render", profile=profile, plan=plan, build=build, render=render)
        if args.step == "render":
            return 0
        errors = do_verify(context, output)
        if errors:
            _published_result(context, output, "render", profile=profile, plan=plan, build=build, render=render,
                              extra_issues=[issue("verification_failed", error) for error in errors])
            do_verify(context, output)
        return int(bool(errors))
    except (AttributeError, TypeError, ValueError, KeyError, OSError, BadZipFile, ParseError) as error:
        print(f"FAIL {args.step}: {error}", file=sys.stderr)
        if args.step not in {"verify","locate"}:
            failed = get(args.output, "result", {})
            if failed:
                failed["status"] = "partial"
                failed["uncertainty"] = _issue_list(failed.get("uncertainty", []), [issue("stage_failed", str(error), stage=args.step)])
                save(args.output, "result", failed)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
