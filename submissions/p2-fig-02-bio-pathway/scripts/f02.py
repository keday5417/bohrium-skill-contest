#!/usr/bin/env python3
"""Create, locally revise, export, and independently check a biological pathway."""

from __future__ import annotations

import argparse
import json
from itertools import islice
from drawing import _xml_svg, _numeric_list
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

from contract import (CORE, artifact_errors, artifact_rules, as_schema, fingerprint, local_path,
                      normalize_rule, read_json, schema_errors, svg_xml, write_bytes, write_json, writing)
from drawing import export_pdf, pdf_font_report, preview_png, render_drawio, render_svg
from editing import external_patch, edit_diff, edit_spec, patch_svg
from gate import svg_errors, verify, verify_model
from layout import plan
from model import locate, _source, extract_model, inspect_case


VERSION = "2.0.0"
BASE_ARTIFACTS = ("spec.json", "pathway.svg", "pathway.drawio", "pathway.pdf",
                  "preview.png", "render_report.json", "edit_diff.json", "edit_base.svg", "edit_base.json")
FORMATS = {".svg": "pathway.svg", ".drawio": "pathway.drawio", ".pdf": "pathway.pdf", ".png": "preview.png"}
PATH_NAMES = {
    "svg": "pathway.svg", "svg_path": "pathway.svg", "svg_file": "pathway.svg", "pathway_svg": "pathway.svg",
    "source_svg": "pathway.svg", "editable_svg": "pathway.svg", "editable_source": "pathway.svg",
    "editable_source_path": "pathway.svg", "drawio": "pathway.drawio", "drawio_path": "pathway.drawio",
    "drawio_file": "pathway.drawio", "pdf": "pathway.pdf", "pdf_path": "pathway.pdf", "pdf_file": "pathway.pdf",
    "vector_pdf": "pathway.pdf", "export_pdf": "pathway.pdf", "png": "preview.png", "png_path": "preview.png",
    "preview": "preview.png", "preview_png": "preview.png", "preview_path": "preview.png",
    "spec_path": "spec.json", "render_report_path": "render_report.json", "edit_diff_path": "edit_diff.json",
}


def uncertainty(code, message):
    return {"code": code, "message": str(message)}


def seed_result(spec):
    return {
        "case_id": spec["case_id"], "status": "partial", "skill_version": VERSION,
        "sources": spec.get("sources", []), "uncertainty": list(spec.get("uncertainty", [])),
        "change_records": spec.get("change_records", []), "entities": spec.get("entities", []),
        "edges": spec.get("edges", []), "compartments": spec.get("compartments", []),
        "evidence_map": spec.get("evidence", []), "data_mapping": spec.get("data_mapping", []),
    }


def status_for(result):
    result["status"] = "partial" if result["uncertainty"] else "success"


def stage_result(out, spec, message):
    result = seed_result(spec)
    result["uncertainty"].append(uncertainty("IN_PROGRESS", message))
    write_json(out / "result.json", result)


def named_artifacts(out, spec):
    """Materialize explicit contract filenames using existing compatible exports."""
    declared_paths, aliases = {}, []
    for rule in artifact_rules(spec.get("output_contract", {})):
        desired = rule.get("path") or rule.get("file") or rule.get("filename")
        field = rule.get("field")
        if not desired:
            continue
        path = local_path(out, desired)
        source = FORMATS.get(path.suffix.casefold())
        if source is None or not (out / source).is_file():
            continue
        if path != (out / source).resolve():
            if path.name in {*BASE_ARTIFACTS, "result.json"} and path.parent == out.resolve():
                raise ValueError(f"Contract artifact would overwrite a reserved output: {desired}")
            write_bytes(path, (out / source).read_bytes())
        aliases.append(str(path.relative_to(out.resolve())))
        if field and "." not in field.strip("$."):
            declared_paths[field.strip("$.")] = desired
    return declared_paths, aliases


def protect_inputs(out, spec, names):
    declared = []
    for rule in artifact_rules(spec.get("output_contract", {})):
        value = rule.get("path") or rule.get("file") or rule.get("filename")
        if isinstance(value, str) and Path(value).suffix.casefold() in FORMATS:
            declared.append(value)
    targets = {local_path(out, name) for name in (*names, *declared)}
    for source in spec["sources"]:
        if isinstance(source.get("path"), str) and Path(source["path"]).resolve() in targets:
            raise ValueError(f"Output overlaps a protected source file: {source['path']}")


def add_known_fields(result, spec, out, names, overrides):
    # Populate a declared field from a produced artifact or an exact named inventory.
    # Case-specific judgement and unfamiliar field shapes are supplied with --fields.
    schema = as_schema(spec.get("output_contract", {}))
    for field, path in PATH_NAMES.items():
        if (out / path).is_file() and (field in schema["properties"] or field in schema["required"]):
            rule = normalize_rule(schema["properties"].get(field, {}))
            value = names.get(field, path)
            if not schema_errors(value, rule):
                result[field] = value
    for field, path in names.items():
        result.setdefault(field, path)

    result.setdefault("pathway_svg", "pathway.svg")
    if not spec.get("external_svg"):
        result.setdefault("drawio_path", "pathway.drawio")
    result.setdefault("pdf_path", "pathway.pdf")
    if (out / "preview.png").is_file():
        result.setdefault("preview_png", "preview.png")
    if (out / "edit_diff.json").is_file():
        result.setdefault("edit_diff_path", "edit_diff.json")
        if "edit_diff" in schema["properties"] or "edit_diff" in schema["required"]:
            rule = normalize_rule(schema["properties"].get("edit_diff", {}))
            result["edit_diff"] = "edit_diff.json" if isinstance(rule, dict) and rule.get("type") == "string" else read_json(out / "edit_diff.json")

    artifacts = [{"path": item, **info} for item, info in result["artifact_manifest"].items()]
    for key, values in {
        "editable_sources": ["pathway.svg"] if spec.get("external_svg") else ["pathway.svg", "pathway.drawio"],
        "exports": [item for item in ("pathway.pdf", "preview.png") if (out / item).is_file()],
        "artifacts": artifacts, "evidence": result["evidence_map"],
    }.items():
        if key in schema["properties"] or key in schema["required"]:
            rule = normalize_rule(schema["properties"].get(key, {}))
            candidates = [values]
            if key in {"editable_sources", "exports"}:
                candidates.append([{"path": value} for value in values])
            for candidate in candidates:
                if not schema_errors(candidate, rule):
                    result[key] = candidate
                    break
    evidence_rule = normalize_rule(schema["properties"].get("evidence_map", {}))
    if isinstance(evidence_rule, dict) and evidence_rule.get("type") == "object":
        result["evidence_map"] = {row["evidence_id"]: row for row in spec.get("evidence", [])}
    for key, value in overrides.items():
        if key in result and (key not in schema["properties"] or key in {
            "case_id", "status", "sources", "uncertainty", "change_records", "entities", "edges",
            "compartments", "evidence_map", "data_mapping", "artifact_manifest", "render_report",
        }):
            raise ValueError(f"Reviewed fields may not overwrite protected result field {key}")
        result[key] = value


def check_paths(args):
    home = Path(__file__).resolve().parents[1]
    for location in (getattr(args, "out", None), getattr(args, "work", None)):
        if location is not None and (location.resolve() == home or home in location.resolve().parents):
            raise ValueError("The submission folder is read-only at runtime. Use /app/work, /app/output or /tmp.")


def source_stage(out, spec, svg=None):
    spec_errors = verify_model(spec)
    if spec_errors:
        raise ValueError("; ".join(spec_errors))
    write_json(out / "spec.json", spec)
    if svg is None:
        svg = render_svg(spec).encode("utf-8")
    write_bytes(out / "pathway.svg", svg)
    write_bytes(out / "pathway.drawio", render_drawio(spec).encode("utf-8"))


def exports(out, spec, dpi, fields=None):
    protect_inputs(out, spec, ("result.json", "pathway.pdf", "preview.png", "render_report.json",
                               "artifact_manifest.json"))
    svg = (out / "pathway.svg").read_bytes()
    pdf = export_pdf(spec, svg)
    write_bytes(out / "pathway.pdf", pdf)
    png_path = out / "preview.png"
    png_path.unlink(missing_ok=True)
    preview = preview_png(out / "pathway.pdf", out / "pathway.svg", png_path, dpi)
    fonts = pdf_font_report(svg)
    report = {
        "version": VERSION, "canvas": spec["canvas"], "vector_pdf": True, "page_count": 1,
        "pdf_color_space": "DeviceRGB", "target_dpi": dpi, "font_report": fonts, "preview": preview,
        "uncertainty": list(dict.fromkeys(fonts.get("uncertainty", []) + preview.get("uncertainty", []))),
    }
    write_json(out / "render_report.json", report)
    result = seed_result(spec)
    result["render_report"] = report
    result["uncertainty"].extend(uncertainty("RENDER_LIMIT", message) for message in report["uncertainty"])
    if not png_path.is_file():
        result["uncertainty"].append(uncertainty("PNG_UNAVAILABLE", "A real PNG preview could not be generated."))
    names, aliases = named_artifacts(out, spec)
    result["artifact_manifest"] = {
        name: fingerprint(local_path(out, name))
        for name in dict.fromkeys([*BASE_ARTIFACTS, *aliases]) if local_path(out, name).is_file()
    }
    overrides = read_json(fields) if fields else {}
    if not isinstance(overrides, dict):
        raise ValueError("--fields must provide a JSON object")
    add_known_fields(result, spec, out, names, overrides)
    status_for(result)
    contract = spec.get("output_contract", {})
    schema = as_schema(contract)
    if schema.get("additionalProperties") is False:
        kept = CORE | set(schema["properties"]) | set(schema["required"])
        if "artifact_manifest" not in kept:
            write_json(out / "artifact_manifest.json", result["artifact_manifest"])
        result = {key: value for key, value in result.items() if key in kept}
    issues = schema_errors(result, schema) + artifact_errors(contract, result, out)
    if issues:
        result["uncertainty"].extend(uncertainty("CONTRACT_INCOMPLETE", message) for message in issues)
        status_for(result)
    write_json(out / "result.json", result)


def finish(out, case=None):
    issues = verify(out, case)
    if issues:
        for issue in issues:
            print(issue, file=sys.stderr)
        print(f"verify FAIL ({len(issues)} issues)", file=sys.stderr)
        return 1
    result = read_json(out / "result.json")
    spec = read_json(out / "spec.json")
    print(f"verify PASS [{result['status']}] {result['case_id']} | "
          f"{len(spec['entities'])} entities, {len(spec['edges'])} attached edges | {out}")
    return 0


def inspect_inputs(args):
    return dict(inspect_case(args.case, args.task, args.material, args.csv, args.model,
                        excluded_paths=[work_dir(args), args.out]),
                model_only=args.model_only, requested_model=bool(args.model))


def work_dir(args):
    if args.work:
        return args.work
    if args.out == Path("/app/output"):
        return Path("/app/work")
    return args.out.parent / (args.out.name + ".work")


def clean_edit(out):
    for name in ("edit_diff.json","edit_base.svg","edit_base.json"):
        (out / name).unlink(missing_ok=True)


def save_failure(out, spec, error):
    result = seed_result(spec)
    result["status"] = "failed"
    result["uncertainty"].append(uncertainty("RUN_FAILED", error))
    write_json(out / "result.json", result)


def run(args):
    if args.case.resolve().parent == args.out.resolve():
        raise ValueError("Use a separate output directory to protect the original case materials.")
    inspection = inspect_inputs(args)
    protect_inputs(args.out, inspection, (*BASE_ARTIFACTS, "result.json", "artifact_manifest.json"))
    work = work_dir(args)
    with writing(args.out):
        seed = {key: inspection[key] for key in ("case_id", "sources", "uncertainty", "output_contract")}
        clean_edit(args.out)
        stage_result(args.out, seed, "Inputs fingerprinted, pathway model pending.")
        try:
            write_json(work / "inspection.json", inspection)
            seed = extract_model(inspection)
            write_json(work / "pathway_model.json", seed)
            stage_result(args.out, seed, "Model extracted, editable sources and render pending.")
            spec = plan(seed)
            source_stage(args.out, spec)
            exports(args.out, spec, args.dpi, args.fields)
        except (ValueError, TypeError, OSError, KeyError, ET.ParseError) as error:
            save_failure(args.out, seed, error)
            raise
        return finish(args.out, inspection["case"])


def patch_external(args):
    if not args.patch or args.csv:
        raise ValueError("External edits need --patch and cannot bind model CSV")
    source = args.svg.read_bytes()
    request = read_json(args.patch)
    svg, diff = external_patch(source, request)
    root = _xml_svg(svg)
    _, _, width, height = _numeric_list(root.get("viewBox"))
    sources = []
    case = args.case or (Path("/input/case.json") if Path("/input/case.json").is_file() else None)
    if case:
        inputs = inspect_case(case, excluded_paths=[args.out])
        sources = inputs["sources"]
    else:
        inputs = {"case_id":args.svg.stem,"output_contract":{},"uncertainty":[]}
    for path,role in ((args.svg,"starter_svg"),(args.patch,"edit_request")):
        path = path.resolve()
        record = next((r for r in sources if r["path"]==str(path)),None)
        if record:
            record["role"] = role
        else:
            sources.append(_source(path,role))
    spec = dict(external_svg=True, case_id=inputs["case_id"], output_contract=inputs["output_contract"],
                sources=sources, uncertainty=inputs["uncertainty"], change_records=diff["changes"],
                entities=[], edges=[], compartments=[], evidence=[], data_mapping=[],
                canvas={"width":width,"height":height},
                edit_request=str(args.patch.resolve()), original_svg=str(args.svg.resolve()))
    protect_inputs(args.out,spec,(*BASE_ARTIFACTS,"result.json","artifact_manifest.json"))
    if (args.out/"pathway.drawio").exists() or (args.out/"edit_base.json").exists():
        raise ValueError("Use a separate directory for external SVG edits")
    with writing(args.out):
        write_json(args.out/"spec.json",spec)
        write_bytes(args.out/"edit_base.svg",source)
        write_bytes(args.out/"pathway.svg",svg)
        write_json(args.out/"edit_diff.json",diff)
        exports(args.out,spec,args.dpi,args.fields)
        return finish(args.out)


def edit(args):
    if args.action=="patch-svg" or not args.spec:
        return patch_external(args)
    if not args.patch and not args.csv:
        raise ValueError("An edit requires --patch or --csv.")
    if any(path.resolve().parent == args.out.resolve() for path in
           (args.spec, args.svg, *([args.patch] if args.patch else []), *args.csv)):
        raise ValueError("Use a separate output directory to protect the original sources.")
    base = read_json(args.spec)
    source = args.svg.read_bytes()
    expected = svg_xml(render_svg(base).encode())
    source_issues = verify_model(base) + svg_errors(svg_xml(source), expected)
    if source_issues:
        raise ValueError("Baseline validation failed: " + "; ".join(source_issues))
    if args.case:
        case = read_json(args.case)
        if base["case_id"] != case["case_id"] or base.get("output_contract",{}) != case.get("output_contract",{}):
            raise ValueError("Baseline does not match the requested case")
    spec, records = edit_spec(base, args.patch, args.csv)
    spec["edit_inputs"] = {"patch":str(args.patch.resolve()) if args.patch else None,
                           "csv":[str(p.resolve()) for p in args.csv]}
    protect_inputs(args.out, spec, (*BASE_ARTIFACTS, "result.json", "artifact_manifest.json"))
    svg = patch_svg(source, base, spec)
    diff = edit_diff(base, spec, source, svg, records)
    with writing(args.out):
        stage_result(args.out, spec, "Requested local changes reviewed, render pending.")
        try:
            write_bytes(args.out/"edit_base.svg",source)
            write_bytes(args.out/"edit_base.json",args.spec.read_bytes())
            source_stage(args.out, spec, svg)
            write_json(args.out / "edit_diff.json", diff)
            exports(args.out, spec, args.dpi, args.fields)
        except (ValueError, TypeError, OSError, KeyError, ET.ParseError) as error:
            save_failure(args.out, spec, error)
            raise
        return finish(args.out)


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("run", "inspect", "extract", "plan", "render", "edit", "export", "verify", "locate", "patch-svg"):
        sub = commands.add_parser(action)
        sub.add_argument("--out", "--output", type=Path, default=Path("/app/output"))
        if action in {"run", "inspect", "extract", "plan", "render", "locate"}:
            sub.add_argument("--work", type=Path)
        if action in {"run", "inspect", "extract", "verify", "locate", "edit", "patch-svg"}:
            sub.add_argument("--case", type=Path, default=None if action in ("verify","edit","patch-svg") else Path("/input/case.json"))
        if action in {"run", "inspect", "extract", "locate"}:
            sub.add_argument("--model-only", action="store_true")
            sub.add_argument("--task", type=Path)
            sub.add_argument("--material", action="append", type=Path, default=[])
            sub.add_argument("--model", "--curated", type=Path, help="Source-anchored graph supplement")
        if action in {"run", "inspect", "extract", "edit", "locate", "patch-svg"}:
            sub.add_argument("--csv", action="append", type=Path, default=[])
        if action == "locate":
            sub.add_argument("--query",required=True)
        if action in ("extract","locate"):
            sub.add_argument("--inspection", type=Path)
        if action in {"plan", "render", "edit"}:
            sub.add_argument("--spec", type=Path)
        if action in ("edit","patch-svg"):
            sub.add_argument("--svg", type=Path, required=True)
            sub.add_argument("--patch", type=Path)
        if action in {"run", "edit", "export", "patch-svg"}:
            sub.add_argument("--fields", type=Path, help="Reviewed additional output_contract values")
            sub.add_argument("--dpi", type=int, default=120)
    return parser


def main():
    args = cli().parse_args()
    try:
        check_paths(args)
        if hasattr(args, "dpi") and not 36 <= args.dpi <= 300:
            raise ValueError("Preview DPI must be between 36 and 300.")
        if args.action == "run":
            return run(args)
        if args.action in ("edit","patch-svg"):
            return edit(args)
        if args.action == "verify":
            case_path = args.case
            if case_path is None and args.out == Path("/app/output") and Path("/input/case.json").is_file():
                case_path = Path("/input/case.json")
            return finish(args.out, read_json(case_path) if case_path else None)
        if args.action == "export":
            spec = read_json(args.out / "spec.json")
            with writing(args.out):
                exports(args.out, spec, args.dpi, args.fields)
                return finish(args.out)

        work = work_dir(args)
        if args.action == "locate":
            path = args.inspection or work/"inspection.json"
            inspection = read_json(path) if args.inspection or (path.exists() and args.work and args.case==Path("/input/case.json")) else inspect_inputs(args)
            print(json.dumps(list(islice(locate(inspection,args.query),100)),ensure_ascii=False,indent=2))
            return 0
        if args.action == "inspect":
            path = work / "inspection.json"
            write_json(path, inspect_inputs(args))
        elif args.action == "extract":
            path = work / "pathway_model.json"
            inspection = read_json(args.inspection) if args.inspection else inspect_inputs(args)
            if args.model_only:
                inspection["model_only"] = True
            write_json(path, extract_model(inspection))
        elif args.action == "plan":
            path = work / "spec.json"
            write_json(path, plan(read_json(args.spec or work / "pathway_model.json")))
        else:
            path = args.out / "pathway.svg"
            spec = read_json(args.spec or work / "spec.json")
            protect_inputs(args.out, spec, ("result.json", "spec.json", "pathway.svg", "pathway.drawio",
                                           "edit_diff.json"))
            with writing(args.out):
                clean_edit(args.out)
                stage_result(args.out, spec, "Editable sources rendered, export pending.")
                source_stage(args.out, spec)
        print(path)
        return 0
    except (ValueError, OSError, TypeError, AttributeError, KeyError, IndexError, ET.ParseError, re.error) as error:
        print(f"{args.action.upper()}_ERROR: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
