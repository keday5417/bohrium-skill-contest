#!/usr/bin/env python3
"""Harbor and offline entry point for evidence-linked academic presentations."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

from ooxml_engine import build_pptx, inspect_template
from p01_ingest import atomic_json, fingerprint, inventory_inputs, issue, locate_sources, read_case, read_json, resolve_input
from p01_planner import make_plan, normalize_plan, validate_quotes
from p01_render_verify import (
    contract_allows_field,
    contract_artifacts,
    contract_errors,
    contract_fields,
    contract_required_fields,
    render_deck,
    verify_run,
)

VERSION = "3.0.0"
DECK = "presentation.pptx"
RESULT = "result.json"
PLAN = "slide_plan.json"
EVIDENCE = "evidence_map.json"
BUILD = "build_report.json"
RENDER = "render_report.json"
NOTES = "speaker_notes.md"
INVENTORY = "inventory.json"
CURATED = "result_fields.json"
COMMON = {"case_id", "status", "sources", "uncertainty", "change_records"}


def parse_arguments(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("run", "inspect", "plan", "build", "render", "verify", "locate"))
    parser.add_argument("--input-dir", type=Path, default=Path("/input"))
    parser.add_argument("--work-dir", type=Path, default=Path("/app/work"))
    parser.add_argument("--output-dir", type=Path, default=Path("/app/output"))
    parser.add_argument("--plan-file", "--plan", type=Path, help="Reviewed JSON plan for run or build")
    parser.add_argument("--result-fields", type=Path, help="JSON object of additional contract values for run, build or render")
    parser.add_argument("--query", help="Search terms to locate in the material")
    parser.add_argument("--source", help="Restrict locate to one source ID")
    parser.add_argument("--limit", type=int, default=8)
    args = parser.parse_args(argv)
    if args.command == "locate" and (not (args.query or "").strip() or args.limit <= 0):
        parser.error("locate requires --query and a positive --limit")
    if args.plan_file and args.command not in {"run", "build"}:
        parser.error("--plan-file is for run or build")
    if args.result_fields and args.command not in {"run", "build", "render"}:
        parser.error("--result-fields is for run, build or render")
    args.input_dir = args.input_dir.resolve()
    args.work_dir = args.work_dir.resolve()
    args.output_dir = args.output_dir.resolve()
    overlaps = (args.input_dir in args.output_dir.parents or args.input_dir in args.work_dir.parents
                or args.input_dir in (args.output_dir, args.work_dir))
    if overlaps:
        parser.error("work and output directories must be outside input-dir")
    return args


def source_receipts(sources):
    return [{key: value for key, value in source.items() if key not in {"text", "rows", "raw_rows", "data"}}
            for source in sources]


def unique_issues(*groups):
    entries = {}
    for group in groups:
        for item in group or ():
            if isinstance(item, str):
                item = issue("stage_limitation", item)
            entries.setdefault(json.dumps(item, ensure_ascii=False, sort_keys=True), item)
    return list(entries.values())


def contract_key(name):
    return re.sub(r"[^a-z0-9]+", "_", re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name).lower()).strip("_")


def accepted_type(value, kind):
    checks = {"array": list, "object": dict, "string": str, "boolean": bool,
              "integer": int, "number": (int, float), "null": type(None)}
    expected = checks.get(kind)
    if expected == (int, float):
        return type(value) in expected
    return expected is None or type(value) is expected


def project(value, rule):
    """Project known, real values to a schema's declared object properties."""
    if not isinstance(rule, dict):
        return value
    if isinstance(value, list) and isinstance(rule.get("items"), dict):
        return [project(item, rule["items"]) for item in value]
    if not isinstance(value, dict) or not isinstance(rule.get("properties"), dict):
        return value
    properties = rule["properties"]
    aliases = {
        "file": ("path",), "file_path": ("path",), "relative_path": ("path",), "filename": ("path",),
        "source": ("source_id",), "id": ("source_id", "evidence_id", "slide_id"),
        "size": ("bytes",), "size_bytes": ("bytes",),
        "reason": ("message",), "detail": ("message",), "type": ("kind", "code"),
    }
    projected = {} if rule.get("additionalProperties") is False else dict(value)
    for key, child in properties.items():
        for candidate in (key, contract_key(key), *aliases.get(contract_key(key), ())):
            if candidate in value:
                projected[key] = project(value[candidate], child)
                break
    return projected


def pick(values, definition):
    choices = definition.get("type") if isinstance(definition, dict) else None
    if isinstance(choices, str):
        choices = [choices]
    if isinstance(choices, list):
        for value in values:
            if any(accepted_type(value, kind) for kind in choices):
                return project(value, definition)
        return None
    return project(values[0], definition) if values else None


def result_candidates(plan, build, render, changes):
    deck_path = build.get("path")
    pdf, previews = render.get("pdf"), render.get("previews") or []
    evidence = plan.get("evidence_map", [])
    slides = plan.get("slides", [])
    assets = [
        {"kind": kind, "path": path}
        for kind, path in (("editable_presentation", deck_path), ("slide_plan", PLAN if plan else None),
                           ("evidence_map", EVIDENCE if plan else None), ("speaker_notes", NOTES if plan else None),
                           ("build_report", BUILD if build else None), ("render_report", RENDER if render else None),
                           ("pdf_preview", pdf), *(("png_preview", png) for png in previews))
        if isinstance(path, str) and path
    ]
    assets_by_kind = {asset["kind"]: asset["path"] for asset in assets}
    if previews:
        assets_by_kind["png_previews"] = previews
    output = {}

    def add(names, *variants):
        for name in names.split():
            output[name] = [value for value in variants if value is not None]

    add("presentation deck editable_presentation editable_deck output_presentation pptx presentation_file "
        "pptx_file pptx_path presentation_path output_pptx editable_file editable_pptx editable_presentation_file "
        "deck_path editable_artifact editable_source source_file deliverable", build or None, deck_path)
    add("title presentation_title", slides[0]["title"] if slides and "title" in slides[0] else None)
    add("slides slide_pages pages slide_claims slide_summaries slide_level_structure",
        slides if plan else None)
    add("slide_count page_count", len(slides) if plan else None)
    add("slide_plan slide_plan_path outline slide_outline page_plan", PLAN if plan else None, plan or None, slides if plan else None)
    add("evidence_map evidence_mapping slide_evidence evidence_trace evidence evidence_records traceability "
        "slide_evidence_map claim_evidence_map page_evidence_map", evidence if plan else None,
        EVIDENCE if plan else None, {"entries": evidence} if plan else None)
    add("evidence_map_path evidence_file evidence_mapping_file", EVIDENCE if plan else None)
    add("render_report render_record render_check render_checks rendering export_checks preview_report "
        "rendering_report render_validation preview_validation", render or None, RENDER if render else None)
    add("build_report version_record template_application template_report template_usage template_record",
        build or None, BUILD if build else None)
    add("template_info template_inheritance layout_record", build.get("template"), build or None)
    add("template status_of_template", build.get("template"), build.get("mode"))
    add("pdf pdf_path preview_pdf rendered_pdf rendered_pdf_path pdf_preview export_pdf",
        pdf, {"path": pdf, "kind": "pdf_preview"} if pdf else None)
    add("previews png_previews rendered_pngs png_preview_paths rendered_pages page_previews rendered_previews",
        previews, {"pdf": pdf, "png": previews})
    add("speaker_notes notes narration talk_track speaker_script notes_file notes_path speaker_notes_file",
        NOTES if plan else None, [{"slide_id": slide["slide_id"], "notes": slide["notes"],
                                  "seconds": slide["seconds"]} for slide in slides] if plan else None)
    add("change_log revision_log revisions", changes)
    add("artifacts files outputs deliverables output_files artifact_paths", assets, assets_by_kind)
    add("main_result result presentation_result", build or None, deck_path)
    add("duration_seconds total_seconds", sum(slide.get("seconds", 0) for slide in slides) if plan else None)
    return output


def compose(inventory, stage, plan=None, build=None, render=None, curated=None, extra=()):
    plan, build, render, curated = plan or {}, build or {}, render or {}, curated or {}
    contract = inventory["output_contract"]
    definitions = contract_fields(contract)
    uncertainty = unique_issues(inventory.get("uncertainty"), plan.get("uncertainty"),
                                build.get("uncertainty"), render.get("uncertainty"), extra)
    completed = {
        "inspect": ["Fingerprinted the input material and normalized the case constraints"],
        "plan": ["Fingerprinted the input material and normalized the case constraints",
                 "Saved the page plan, source anchors, and distinct talk track"],
        "build": ["Fingerprinted the input material and normalized the case constraints",
                  "Saved the page plan, source anchors, and distinct talk track",
                  "Wrote the editable OOXML presentation and build receipt"],
        "render": ["Fingerprinted the input material and normalized the case constraints",
                   "Saved the page plan, source anchors, and distinct talk track",
                   "Wrote the editable OOXML presentation and build receipt",
                   "Probed the renderer and recorded the actual preview and text-check results"],
        "initial": ["Read the case identifier and output definition"],
    }[stage]
    if any(item.get("status") == "unverified_or_missing" for item in plan.get("evidence_map", [])) and not uncertainty:
        uncertainty.append(issue("unresolved_evidence", "The plan has unresolved evidence"))
    if stage != "render":
        uncertainty.append(issue("stage_incomplete", f"Run checkpoint: {stage}"))
    elif render.get("status") != "success" and not render.get("uncertainty"):
        uncertainty.append(issue("preview_unverified", "The required real previews could not be fully verified"))
    result = {"case_id": inventory["case_id"], "status": "partial" if uncertainty else "success",
              "sources": source_receipts(inventory.get("sources", [])), "uncertainty": uncertainty,
              "change_records": [{"description": message, "skill_version": VERSION} for message in completed]}
    candidates = result_candidates(plan, build, render, result["change_records"])
    defaults = {
        "presentation": build or None,
        "slide_plan": PLAN if plan else None,
        "evidence_map": plan.get("evidence_map") if plan else None,
        "render_report": render or None,
        "build_report": BUILD if build else None,
        "artifacts": candidates["artifacts"][0],
        "constraints": inventory.get("constraints", {}),
    }
    candidates["status"] = [result["status"]]
    available = COMMON | defaults.keys() | definitions.keys() | contract_required_fields(contract) | curated.keys()
    reserved = COMMON | defaults.keys()
    for key in sorted(available):
        if key not in COMMON and not contract_allows_field(contract, key):
            continue
        definition = definitions.get(key, {})
        if key in COMMON:
            result[key] = project(result[key], definition)
            continue
        if key in curated and key not in reserved and key in definitions.keys() | contract_required_fields(contract):
            result[key] = curated[key]
            continue
        variants = candidates.get(contract_key(key)) if key in definitions else None
        value = pick(variants, definition) if variants is not None else defaults.get(key)
        if value is not None:
            result[key] = value
    errors = contract_errors(result, contract)
    if errors and stage == "render":
        result["status"] = "partial"
        result["uncertainty"] = project(unique_issues(result["uncertainty"],
                                                     [issue("output_contract_unmet", error) for error in errors]),
                                        definitions.get("uncertainty", {}))
    return result


def publish_artifact_names(output, contract, result, build, render, plan):
    """Materialize declared path aliases only for unambiguously available artifacts."""
    available_by_type = {".pptx": build.get("path"), ".pdf": render.get("pdf")}
    previews = render.get("previews") or []
    canonical = {RESULT, BUILD, RENDER, PLAN, EVIDENCE, NOTES, DECK, "presentation.pdf", *previews}
    for name, _field in contract_artifacts(contract, result):
        if not isinstance(name, str) or "\0" in name:
            continue
        requested = Path(name)
        if requested.is_absolute() and requested.is_relative_to("/app/output"):
            requested = requested.relative_to("/app/output")
        if requested.is_absolute() or ".." in requested.parts or requested.as_posix() in canonical:
            continue
        suffix = requested.suffix.lower()
        original = available_by_type.get(suffix)
        if suffix == ".png" and previews:
            page = re.search(r"(\d+)$", requested.stem)
            if page and 1 <= int(page[1]) <= len(previews):
                original = previews[int(page[1]) - 1]
            elif len(previews) == 1:
                original = previews[0]
        if original is None and plan:
            field = contract_key(requested.stem)
            original = {
                "evidence_map": EVIDENCE, "evidence_mapping": EVIDENCE, "slide_evidence": EVIDENCE,
                "slide_plan": PLAN, "slide_outline": PLAN, "speaker_notes": NOTES, "talk_track": NOTES,
                "render_report": RENDER if render else None, "build_report": BUILD if build else None,
            }.get(field)
            if original and Path(original).suffix != suffix:
                original = None
        target = (output / requested).resolve()
        if original and output in target.parents and (output / original).is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as handle:
                temporary = Path(handle.name)
            try:
                shutil.copyfile(output / original, temporary)
                os.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)


def write_checkpoint(args, inventory, stage, **artifacts):
    result = compose(inventory, stage, **artifacts)
    atomic_json(args.output_dir / RESULT, result)
    if stage in {"build", "render"}:
        publish_artifact_names(args.output_dir, inventory["output_contract"], result,
                               artifacts.get("build") or {}, artifacts.get("render") or {},
                               artifacts.get("plan") or {})
    return result


def load_curated(args):
    if args.result_fields:
        data = read_json(args.result_fields)
        if not isinstance(data, dict):
            raise ValueError("--result-fields must contain an object")
        atomic_json(args.work_dir / CURATED, data)
        return data
    existing = args.work_dir / CURATED
    return read_json(existing) if existing.is_file() else {}


def inspect_inputs(args):
    inventory = inventory_inputs(args.input_dir)
    for field, output in (("template_path", "template_info"), ("starter_path", "starter_info")):
        if not inventory[field]:
            continue
        try:
            inventory[output] = inspect_template(resolve_input(args.input_dir, inventory[field]))
        except Exception as exc:
            inventory["uncertainty"].append(issue("presentation_inspect_failed", str(exc), path=inventory[field]))
    atomic_json(args.work_dir / INVENTORY, inventory)
    return inventory


def load_inventory(args):
    saved = args.work_dir / INVENTORY
    if saved.is_file():
        inventory = read_json(saved)
        current, case_id = read_case(args.input_dir)
        if inventory.get("input_dir") == str(args.input_dir) and inventory.get("case_id") == case_id and inventory.get("case") == current:
            for source in inventory.get("sources", []):
                path = resolve_input(args.input_dir, source["path"])
                if not path.is_file() or fingerprint(path) != (source["sha256"], source["bytes"]):
                    break
            else:
                return inventory
    return inspect_inputs(args)


def markdown_notes(plan):
    lines = ["# Speaker notes", ""]
    for slide in plan["slides"]:
        lines.extend([f"## {slide['slide_id']} · {slide['title']}", "",
                      f"{slide['seconds']} s", "", slide["notes"], ""])
    return "\n".join(lines)


def save_plan(args, inventory, plan):
    if not isinstance(plan, dict) or plan.get("case_id") != inventory["case_id"]:
        raise ValueError("Plan case_id does not match case.json")
    if not isinstance(plan.get("slides"), list) or not isinstance(plan.get("evidence_map"), list):
        raise ValueError("Plan must contain slides and evidence_map lists")
    if not plan["slides"]:
        raise ValueError("No verifiable presentation pages were planned")
    atomic_json(args.work_dir / PLAN, plan)
    atomic_json(args.output_dir / PLAN, plan)
    atomic_json(args.output_dir / EVIDENCE, plan["evidence_map"])
    (args.output_dir / NOTES).write_text(markdown_notes(plan), encoding="utf-8")


def build_deck(args, inventory, plan):
    template = inventory.get("template_path")
    starter = inventory.get("starter_path")
    report = build_pptx(plan, args.output_dir / DECK, args.input_dir,
                        template_path=resolve_input(args.input_dir, template) if template else None,
                        starter_path=resolve_input(args.input_dir, starter) if starter else None)
    digest, size = fingerprint(args.output_dir / DECK)
    build = dict(report, path=DECK, sha256=digest, bytes=size, skill_version=VERSION,
                 plan_sha256=fingerprint(args.output_dir / PLAN)[0])
    atomic_json(args.output_dir / BUILD, build)
    return build


def run_gate(args, inventory, plan):
    report = verify_run(args.output_dir / RESULT, inventory, plan)
    errors = report["errors"]
    if not errors and plan:
        try:
            validate_quotes(plan, inventory)
            expected = {row["evidence_id"]: row.get("excerpt") for row in plan["evidence_map"]}
            exported = read_json(args.output_dir / RESULT).get("evidence_map")
            if isinstance(exported, list):
                for row in exported:
                    if isinstance(row, dict) and "excerpt" in row and row.get("evidence_id") in expected:
                        if row["excerpt"] != expected[row["evidence_id"]]:
                            errors.append("Exported excerpt differs from slide plan")
        except ValueError as exc:
            errors.append(str(exc))
        report["ok"] = not errors
    atomic_json(args.work_dir / "verify_report.json", report)
    print(f"verify: {'FAIL' if errors else 'PASS'}")
    for error in errors:
        print(f"  {error}", file=sys.stderr)
    return errors


def execute(args):
    stage, plan, build, render, curated = "initial", None, None, None, {}
    inventory = None
    try:
        if args.command == "locate":
            hits = locate_sources(inventory_inputs(args.input_dir), args.query, args.source, args.limit)
            print(json.dumps(hits, ensure_ascii=False, separators=(",", ":")))
            return 0
        if args.command in {"run", "inspect"}:
            case, case_id = read_case(args.input_dir)
            inventory = {"case_id": case_id, "output_contract": case.get("output_contract", {}), "sources": []}
            write_checkpoint(args, inventory, stage)
            inventory = inspect_inputs(args)
            stage = "inspect"
            write_checkpoint(args, inventory, stage)
        else:
            inventory = load_inventory(args)
        if args.command == "inspect":
            print(f"inspect: {len(inventory['sources'])} sources → {args.work_dir / INVENTORY}")
            return 0
        if args.command == "verify":
            stored = args.output_dir / PLAN
            return int(bool(run_gate(args, inventory, read_json(stored) if stored.is_file() else None)))
        if args.command in {"run", "build", "render"}:
            curated = load_curated(args)
        if args.command == "render":
            plan = read_json(args.output_dir / PLAN)
            build = read_json(args.output_dir / BUILD)
        elif args.command in {"run", "plan"} or args.plan_file:
            plan = normalize_plan(read_json(args.plan_file), inventory) if args.plan_file else make_plan(inventory)
        else:
            plan = read_json(args.work_dir / PLAN)
        if args.command != "render":
            save_plan(args, inventory, plan)
            stage = "plan"
            write_checkpoint(args, inventory, stage, plan=plan, curated=curated)
        if args.command == "plan":
            print(f"plan: {len(plan['slides'])} slides → {args.output_dir / PLAN}")
            return 0
        if args.command != "render":
            build = build_deck(args, inventory, plan)
        stage = "build"
        write_checkpoint(args, inventory, stage, plan=plan, build=build, curated=curated)
        if args.command == "build":
            print(f"build: {args.output_dir / DECK}")
            return 0
        render = render_deck(args.output_dir / DECK, args.output_dir, args.work_dir)
        render["presentation_sha256"] = build["sha256"]
        atomic_json(args.output_dir / RENDER, render)
        stage = "render"
        result = write_checkpoint(args, inventory, stage, plan=plan, build=build, render=render, curated=curated)
        errors = run_gate(args, inventory, plan)
        if errors and result["status"] == "success":
            failure = [issue("verification_failed", str(error)) for error in errors]
            result = write_checkpoint(args, inventory, stage, plan=plan, build=build, render=render,
                                      curated=curated, extra=failure)
            errors = run_gate(args, inventory, plan)
        print(f"{args.command}: {result['status']} → {args.output_dir / RESULT}")
        return int(bool(errors))
    except Exception as exc:
        print(f"{args.command}: {type(exc).__name__}: {exc}", file=sys.stderr)
        if inventory is not None and args.command != "verify":
            try:
                write_checkpoint(args, inventory, stage, plan=plan, build=build, render=render, curated=curated,
                                 extra=[issue("stage_failed", str(exc), stage=args.command)])
            except Exception as checkpoint_error:
                print(f"checkpoint: {checkpoint_error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    arguments = parse_arguments(sys.argv[1:])
    if arguments.command == "locate":
        raise SystemExit(execute(arguments))
    arguments.output_dir.mkdir(parents=True, exist_ok=True)
    directory_fd = os.open(arguments.output_dir, os.O_RDONLY)
    try:
        fcntl.flock(directory_fd, fcntl.LOCK_EX)
        exit_code = execute(arguments)
    finally:
        os.close(directory_fd)
    raise SystemExit(exit_code)
