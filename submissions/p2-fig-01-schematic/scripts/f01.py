#!/usr/bin/env python3
"""Build, edit, export and verify source-grounded scientific schematics."""

from __future__ import annotations

import argparse
from copy import deepcopy
import heapq
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

# Running from an installed Skill must not leave bytecode in the Skill directory.
sys.dont_write_bytecode = True

import contract
import diagram
import editing
import exporter
import material


ARTIFACTS = {
    "svg": "schematic.svg", "drawio": "schematic.drawio", "pdf": "schematic.pdf",
    "spec": "schematic_spec.json", "layout": "layout.json", "render_report": "render_report.json",
}
ARTIFACT_FIELDS = {
    "svg": "svg", "svg_path": "svg", "editable_svg": "svg", "editable_svg_path": "svg",
    "schematic_svg": "svg", "source_svg": "svg", "source_svg_path": "svg", "editable_source": "svg",
    "drawio": "drawio", "drawio_path": "drawio", "editable_drawio": "drawio",
    "schematic_drawio": "drawio", "drawio_xml_path": "drawio",
    "pdf": "pdf", "pdf_path": "pdf", "export_pdf": "pdf", "vector_pdf_path": "pdf",
    "rendered_pdf": "pdf", "rendered_pdf_path": "pdf",
    "schematic_spec_path": "spec", "spec_path": "spec", "layout_path": "layout",
    "render_report_path": "render_report", "edit_diff_path": "edit_diff",
    "png": "png", "png_path": "png", "preview_path": "png", "preview_png": "png",
    "png_preview_path": "png", "rendered_png_path": "png",
}
MODEL_ARRAYS = ("nodes", "groups", "edges", "categories", "sources", "change_records", "uncertainty")
EDIT_FILES = {
    "edit_diff": "edit_diff.json", "baseline_svg": "edit_base.svg", "baseline_drawio": "edit_base.drawio",
}
STATUS_UNKNOWN = "unverified_or_missing"


def fail_on(issues):
    if issues:
        raise ValueError("; ".join(str(item) for item in issues))


def verify_model(spec):
    if not isinstance(spec, dict):
        return ["schematic_spec.json must be an object"]
    errors = contract.json_errors(spec)
    for key in MODEL_ARRAYS:
        if not isinstance(spec.get(key), list):
            errors.append(f"schematic_spec.json: {key} must be an array")
    if errors:
        return errors
    indexes = {}
    for key, identity in (
        ("nodes", "node_id"), ("groups", "group_id"), ("edges", "edge_id"), ("categories", "category_id"),
    ):
        records = {}
        for item in spec[key]:
            if not isinstance(item, dict) or not isinstance(item.get(identity), str) or not item[identity]:
                errors.append(f"{key}: invalid {identity}")
                continue
            item_id = item[identity]
            if item_id in records:
                errors.append(f"{key}: duplicate {identity} {item_id!r}")
            records[item_id] = item
        indexes[key] = records
    for node_id, node in indexes["nodes"].items():
        if node.get("group_id") and node["group_id"] not in indexes["groups"]:
            errors.append(f"{node_id}: unknown group")
        if node.get("category") and node["category"] not in indexes["categories"]:
            errors.append(f"{node_id}: unknown category")
    for row in spec.get("data_rows", []):
        node = indexes["nodes"].get(row.get("node_id"))
        if not node or any(row[k] != node.get(k) for k in ("value", "unit", "category") if k in row):
            errors.append("Table row differs from its node mapping")
    for edge_id, edge in indexes["edges"].items():
        if edge.get("source") not in indexes["nodes"] or edge.get("target") not in indexes["nodes"]:
            errors.append(f"{edge_id}: edge has a dangling source or target")
        if edge.get("kind") not in diagram.EDGE_STYLES:
            errors.append(f"{edge_id}: unsupported relationship kind")
        if edge.get("category") and edge["category"] not in indexes["categories"]:
            errors.append(f"{edge_id}: unknown category")
    for group_id, group in indexes["groups"].items():
        lineage = {group_id}
        parent = group.get("parent_id")
        while parent:
            if parent in lineage or parent not in indexes["groups"]:
                errors.append(f"{group_id}: group ancestry contains a cycle or missing group")
                break
            lineage.add(parent)
            parent = indexes["groups"][parent].get("parent_id")
    for category_id, category in indexes["categories"].items():
        if category.get("linestyle") not in diagram.DASHES:
            errors.append(f"{category_id}: unsupported category line style")
    if not errors:
        recomputed = material.normalize_categories(dict(spec))
        if recomputed["categories"] != spec["categories"]:
            errors.append("Legend categories or values differ from their live node, edge or table mappings")
    return errors


def read_case(args, spec=None):
    location = args.case or args.input / "case.json"
    if not location.is_file() and args.case is None and spec is not None:
        original = next((item.get("path") for item in reversed(spec.get("sources", []))
                         if isinstance(item, dict) and item.get("role") == "case"), None)
        if original:
            location = Path(original)
    case = contract.read_json(location)
    if not isinstance(case, dict):
        raise ValueError("case.json must be an object")
    fail_on(contract.json_errors(case.get("output_contract", {})))
    return case


def inspect(args):
    case, documents, uncertainty = material.inspect_inputs(args.input, args.case, args.task, args.material)
    if not isinstance(case, dict):
        raise ValueError("case.json must be an object")
    index = {
        "case_id": case.get("case_id"), "output_contract": case.get("output_contract", {}),
        "sources": material.source_records(documents), "uncertainty": uncertainty,
    }
    contract.write_json(args.output / "input_index.json", index)
    return case, documents, uncertainty, index


def ranked_lines(documents, query):
    terms = set(query.split())
    for doc in documents:
        if not doc.readable:
            continue
        for page, chunk in enumerate(doc.pages or [doc.text], 1):
            lines = chunk.splitlines()
            previous = 0
            for number, line in enumerate(lines, 1):
                text = material.evidence_text(line).casefold()
                hits = sum(term in text for term in terms)
                if hits:
                    yield (hits, query in text, 1), doc, page, number, number, line
                if number > 1 and line.strip() and lines[number - 2].strip():
                    pair = lines[number - 2] + "\n" + line
                    joined = material.evidence_text(pair).casefold()
                    joint = sum(term in joined for term in terms)
                    if joint > max(previous, hits):
                        yield (joint, query in joined, 0), doc, page, number - 1, number, pair
                previous = hits


def locate(args):
    query = material.evidence_text(args.query).casefold()
    if not query:
        raise ValueError("locate requires a nonempty --query")
    _, documents, warnings = material.inspect_inputs(args.input, args.case, args.task, args.material)
    matches = []
    best = heapq.nlargest(100, ranked_lines(documents, query), key=lambda item: item[0])
    for _, doc, page, start, end, excerpt in best:
        page = page if doc.pages else None
        anchor = material.line_anchor(excerpt, start, end, page)
        matches.append({"source_id": doc.source_id, "page": page, "line_start": start, "line_end": end,
                        "locator": anchor["locator"], "excerpt": excerpt, "quote": excerpt, "anchor": anchor})
    print(json.dumps({"matches": matches, "limit": 100, "uncertainty": warnings}, ensure_ascii=False))


def spec_at(output):
    return contract.read_json(output / ARTIFACTS["spec"])


def layout_at(output):
    return contract.read_json(output / ARTIFACTS["layout"])


def default_result(spec, paths, report, edit_diff, stage):
    nodes, edges = spec["nodes"], spec["edges"]
    uncertainty = list(spec["uncertainty"])
    if not nodes and not spec.get("external_svg"):
        uncertainty.append(material.issue("no_grounded_entities", "No entities could be grounded in the provided materials."))
    if any(item.get("evidence_status") == STATUS_UNKNOWN for item in [*nodes, *edges]) and not uncertainty:
        uncertainty.append(material.issue("unverified_elements", "Some entities or relations remain unverified."))
    if report is not None:
        uncertainty.extend({"code": "render_check", "message": item} if isinstance(item, str) else item
                           for item in report.get("uncertainty", []))
        uncertainty.extend({"code": "render_failure", "message": item} if isinstance(item, str) else item
                           for item in report.get("errors", []))
    if stage:
        uncertainty.append(material.issue("pipeline_in_progress", stage))
    elif report is None or report.get("status") != "success":
        if not uncertainty:
            uncertainty.append(material.issue("render_partial", "One or more export checks remain unavailable."))
    return {
        "case_id": spec["case_id"], "status": "partial" if uncertainty else "success",
        "sources": spec["sources"], "uncertainty": uncertainty, "change_records": spec["change_records"],
        "artifacts": paths, "title": spec["title"], "nodes": nodes, "edges": edges,
        "groups": spec["groups"], "legend": spec["categories"],
        "data_mapping": spec.get("data_rows", []),
        **({"render_report": report} if report is not None else {}),
        **({"edit_diff": edit_diff} if edit_diff is not None else {}),
    }


def result_values(result, spec, paths, report, edit_diff, rules):
    previews = paths.get("previews", [])
    values = {field: paths[key] for field, key in ARTIFACT_FIELDS.items() if key in paths}
    values.update({
        "schematic_spec": spec, "spec": spec, "editable_files": [paths[k] for k in ("svg", "drawio") if k in paths],
        "preview_paths": previews, "png_previews": previews, "previews": previews,
        "exported_files": [*([paths["pdf"]] if "pdf" in paths else []), *previews],
        "entities": spec["nodes"], "relationships": spec["edges"],
        "relations": spec["edges"], "categories": spec["categories"],
        "evidence_map": [*spec["nodes"], *spec["edges"]], "source_map": [*spec["nodes"], *spec["edges"]],
        "editable_artifacts": {key: paths[key] for key in ("svg", "drawio") if key in paths},
        "exports": {key: paths[key] for key in ("pdf", "png", "previews") if key in paths},
        "figure": {key: paths[key] for key in ("svg", "drawio", "pdf", "previews") if key in paths},
        "layout": paths.get("layout"), "export_report": report, "render_checks": (report or {}).get("checks"),
        "documented_changes": spec["change_records"], "edit_diff": edit_diff,
    })
    for field in ("main_result", "result", "diagram", "schematic"):
        values[field] = {k: result[k] for k in ("title", "nodes", "edges", "groups", "legend", "artifacts")}
    for field in ("artifacts", "render_report", "edit_diff", "layout", "schematic_spec", "legend", "data_mapping"):
        field_rule = contract.normalized_schema(rules.get(field))
        kind = field_rule.get("type") if isinstance(field_rule, dict) else None
        if kind == "string":
            path_key = {"schematic_spec": "spec"}.get(field, field)
            if path_key in paths:
                values[field] = paths[path_key]
                result.pop(field, None)
        elif field == "artifacts" and kind == "array":
            result[field] = [{"kind": key, "path": item} for key, value in paths.items()
                             for item in (value if isinstance(value, list) else [value])
                             if key != "png" or item not in previews]
    return values


def save_result(args, case, spec, paths, report=None, edit_diff=None, stage=None):
    rules = contract.contract_schema(case.get("output_contract", {}))
    result = default_result(spec, paths, report, edit_diff, stage)
    values = result_values(result, spec, paths, report, edit_diff, rules["properties"])
    if "output_contract" in case:
        values["output_contract"] = case["output_contract"]
    supplied = contract.read_json(args.fields) if args.fields else {}
    if not isinstance(supplied, dict) or supplied.keys() & contract.CORE_FIELDS:
        raise ValueError("--fields must be a JSON object and cannot replace case identity, status or evidence records")
    for field in rules["required"] + list(rules["properties"]):
        if field not in result and values.get(field) is not None:
            result[field] = values[field]
        elif field not in result:
            rule = rules["properties"].get(field)
            if isinstance(rule, dict) and "const" in rule and field not in ARTIFACT_FIELDS:
                result[field] = rule["const"]
    for field, value in supplied.items():
        if field in result and result[field] != value:
            raise ValueError(f"--fields cannot replace generated field {field!r}")
        result[field] = value
    if rules.get("additionalProperties") is False:
        result = {key: value for key, value in result.items()
                  if key in rules["properties"] or key in contract.CORE_FIELDS}
    if stage is None:
        missing = contract.result_errors(result, case, args.output)
        if missing:
            result["status"] = "partial"
            result["uncertainty"].append(material.issue("output_contract_unmet", "The output contract has unresolved requirements.",
                                                        problems=missing))
    contract.write_json(args.output / "result.json", result)
    return result


def extract(args):
    case, documents, uncertainty, _index = inspect(args)
    curated = contract.read_json(args.curated) if args.curated else None
    if args.curated_only:
        if not isinstance(curated, dict):
            raise ValueError("--curated-only requires --curated FILE")
        curated["mode"] = "replace"
    spec = material.extract(case, documents, uncertainty, curated)
    for key in MODEL_ARRAYS:
        spec.setdefault(key, [])
    fail_on(verify_model(spec))
    fail_on(material.validate_evidence(spec, documents))
    contract.write_json(args.output / ARTIFACTS["spec"], spec)
    save_result(args, case, spec, {"spec": ARTIFACTS["spec"]}, stage="Materials were read and the editable diagram is in preparation.")
    return spec


def plan(args):
    spec = spec_at(args.output)
    fail_on(verify_model(spec))
    layout = diagram.plan(spec)
    contract.write_json(args.output / ARTIFACTS["layout"], layout)
    return layout


def render(args):
    spec, layout = spec_at(args.output), layout_at(args.output)
    fail_on(verify_model(spec))
    svg, drawio = diagram.svg(spec, layout), diagram.drawio(spec, layout)
    contract.write_bytes(args.output / ARTIFACTS["svg"], contract.xml_bytes(svg))
    contract.write_bytes(args.output / ARTIFACTS["drawio"], contract.xml_bytes(drawio))


def export_settings(case, args):
    settings = {}
    for name in ("constraints", "export", "export_settings"):
        values = case.get(name)
        if isinstance(values, dict):
            settings.update(values)
            if isinstance(values.get("export"), dict):
                settings.update(values["export"])
    if args.dpi is not None:
        settings["dpi"] = args.dpi
    return settings


def check_export_settings(report, settings):
    """Compare journal constraints that have an explicit, measurable unit."""
    required_rgb = settings.get("color_space")
    if isinstance(required_rgb, str) and required_rgb.casefold() not in {"rgb", "devicergb"}:
        report["uncertainty"].append(f"Requested color space {required_rgb!r} differs from the exported DeviceRGB.")
    embedded = settings.get("require_embedded_fonts") is True or settings.get("font_embedding") == "required"
    if embedded and any(not font.get("embedded") for font in report.get("fonts", [])):
        report["uncertainty"].append("The requested font embedding could not be met by all PDF fonts.")
    minimum_stroke = settings.get("minimum_stroke_width_pt", settings.get("min_stroke_width_pt"))
    actual_stroke = report.get("vector_geometry", {}).get("min_stroke_width_pt")
    if isinstance(minimum_stroke, (float, int)) and actual_stroke is not None and actual_stroke < minimum_stroke:
        report["uncertainty"].append(f"Minimum vector stroke is {actual_stroke} pt. The case requests {minimum_stroke} pt.")
    for key in ("width_pt", "height_pt"):
        expected = settings.get(f"page_{key}", settings.get(key))
        if isinstance(expected, (float, int)) and any(abs(page[key] - expected) > 0.25 for page in report["pages"]):
            report["uncertainty"].append(f"Requested page {key}={expected} differs from the exported page size.")
    if report["uncertainty"]:
        report["status"] = "partial"


def final_artifact_paths(output, report, edit_diff):
    paths = {key: filename for key, filename in ARTIFACTS.items() if (output / filename).is_file()}
    if report.get("pdf") != paths.get("pdf"):
        paths.pop("pdf", None)
    previews = report.get("previews", [])
    if previews:
        paths.update(previews=previews, png=previews[0])
    if edit_diff is not None:
        paths.update({key: filename for key, filename in EDIT_FILES.items() if (output / filename).is_file()})
    return paths


def export(args, edit_diff=None):
    spec = spec_at(args.output)
    case = read_case(args, spec)
    if edit_diff is None and (args.output / EDIT_FILES["edit_diff"]).is_file():
        candidate = contract.read_json(args.output / EDIT_FILES["edit_diff"])
        if candidate.get("case_id") == spec.get("case_id"):
            edit_diff = candidate
    svg_path = args.output / ARTIFACTS["svg"]
    settings = export_settings(case, args)
    report = exporter.export(svg_path, args.output, settings)
    check_export_settings(report, settings)
    drawio_path = args.output / ARTIFACTS["drawio"]
    geometry_issues = diagram.verify_geometry(
        spec, layout_at(args.output), contract.parse_xml(svg_path), contract.parse_xml(drawio_path)
    )
    if geometry_issues:
        report["status"] = "partial"
        report.setdefault("errors", []).extend(geometry_issues)
    report["svg_input"] = contract.fingerprint(svg_path)
    for key in ("drawio", "spec", "layout"):
        report.setdefault("inputs", {})[key] = contract.fingerprint(args.output / ARTIFACTS[key])
    contract.write_json(args.output / ARTIFACTS["render_report"], report)
    return save_result(args, case, spec, final_artifact_paths(args.output, report, edit_diff), report, edit_diff)


def expected_files(output, report, diff):
    paths = final_artifact_paths(output, report, diff)
    files = {path for value in paths.values() for path in (value if isinstance(value, list) else [value])}
    return paths, files


def patch_svg(args):
    if not args.base_svg or not args.edits or args.data:
        raise ValueError("patch-svg needs --base-svg and --edits without table updates")
    output = args.output
    if any((output / ARTIFACTS[k]).exists() for k in ("spec", "layout", "drawio")):
        raise ValueError("Use a separate output directory for external artwork")
    if args.base_svg.resolve() in {(output / name).resolve() for name in ("schematic.svg", "edit_base.svg")}:
        raise ValueError("Keep the starter SVG outside the revision directory")
    original = args.base_svg.read_bytes()
    changed, ops = editing.patch_svg(original, contract.read_json(args.edits))
    integrity = editing.edit_integrity(original, changed)
    case_file = args.case or args.input / "case.json"
    if case_file.is_file():
        case, docs, issues = material.inspect_inputs(args.input, args.case, args.task, args.material)
        read_case(args)
    elif args.case:
        raise ValueError("Missing explicit case file")
    else:
        case = {"case_id": args.base_svg.stem}
        docs, issues = [], []
    for path, role in ((args.base_svg, "starter_svg"), (args.edits, "edit_request")):
        if all(doc.path != path.resolve() for doc in docs):
            docs.append(material.read_document(path, role))
    spec = dict(external_svg=True, case_id=case["case_id"], title=case.get("title", args.base_svg.stem),
                sources=material.source_records(docs), uncertainty=issues, change_records=ops,
                nodes=[], edges=[], groups=[], categories=[], data_rows=[])
    diff = dict(case_id=case["case_id"], mode="patch-svg", changes=ops, **integrity,
                original_path=str(args.base_svg.resolve()), request_path=str(args.edits.resolve()),
                xml_integrity={"svg": integrity})
    contract.write_bytes(output / "edit_base.svg", original)
    contract.write_bytes(output / "schematic.svg", changed)
    contract.write_json(output / "edit_diff.json", diff)
    settings = export_settings(case, args)
    report = exporter.export(output / "schematic.svg", output, settings)
    check_export_settings(report, settings)
    report["svg_input"] = contract.fingerprint(output / "schematic.svg")
    report["mode"] = "patch-svg"
    contract.write_json(output / "render_report.json", report)
    save_result(args, case, spec, final_artifact_paths(output, report, diff), report, diff)
    return verify_patch(args)


def verify_patch(args):
    output = args.output
    result = contract.read_json(output / "result.json")
    diff = contract.read_json(output / "edit_diff.json")
    report = contract.read_json(output / "render_report.json")
    documents, errors = material.verify_sources(result)
    fail_on(errors)
    by_path = {str(d.path): d for d in documents.values()}
    original, request = by_path[diff["original_path"]], by_path[diff["request_path"]]
    if args.case or (args.input / "case.json").is_file() or any(d.role == "case" for d in by_path.values()):
        case = read_case(args, result)
    else:
        case = {"case_id": original.path.stem}
    errors.extend(contract.result_errors(result, case, output))
    errors.extend(exporter.check_export(output, report))
    old = (output / "edit_base.svg").read_bytes()
    svg = output / "schematic.svg"
    new = svg.read_bytes()
    replay, ops = editing.patch_svg(old, contract.read_json(request.path))
    integrity = editing.edit_integrity(old, new)
    if (old != original.path.read_bytes() or new != replay or diff["changes"] != ops
            or result["change_records"] != ops or diff["case_id"] != case["case_id"]
            or diff["xml_integrity"]["svg"] != integrity or any(diff.get(k) != v for k, v in integrity.items())):
        errors.append("SVG patch replay or baseline fingerprint differs")
    if report.get("svg_input") != contract.fingerprint(svg) or report["pages"][0]["source_sha256"] != integrity["edited_sha256"]:
        errors.append("Exported SVG fingerprint mismatch")
    for k, v in (("render_report", report), ("edit_diff", diff),
                 ("artifacts", final_artifact_paths(output, report, diff))):
        if isinstance(result.get(k), dict) and result[k] != v:
            errors.append(f"Patch {k} differs from result")
    if result["status"] == "success" and (report["status"] != "success" or result["uncertainty"]):
        errors.append("Inconsistent patch status")
    fail_on(errors)
    print(f"PASS {case['case_id']} | {result['status']} | {len(ops)} SVG operations")
    return 0


def verify(args):
    output = args.output
    if not (output / ARTIFACTS["spec"]).exists() and (output / "edit_diff.json").is_file():
        return verify_patch(args)
    spec, layout = spec_at(output), layout_at(output)
    result = contract.read_json(output / "result.json")
    report = contract.read_json(output / ARTIFACTS["render_report"])
    case = read_case(args, spec)
    errors = verify_model(spec)
    errors.extend(contract.json_errors(layout))
    errors.extend(contract.json_errors(report))
    errors.extend(contract.result_errors(result, case, output))
    if spec.get("case_id") != case.get("case_id"):
        errors.append("schematic_spec.json: case_id does not match case.json")
    for key in ("sources", "change_records"):
        if result.get(key) != spec.get(key):
            errors.append(f"result.json: {key} differs from schematic_spec.json")
    for key, source in (("nodes", "nodes"), ("edges", "edges"), ("groups", "groups"),
                        ("legend", "categories"), ("data_mapping", "data_rows")):
        if key in result and isinstance(result[key], list) and result[key] != spec.get(source, []):
            errors.append(f"result.json: {key} differs from schematic_spec.json")
    if isinstance(result.get("render_report"), dict) and result["render_report"] != report:
        errors.append("result.json: render_report differs from render_report.json")
    if result.get("status") == "success" and (
        spec.get("uncertainty") or report.get("status") != "success" or not spec.get("nodes")
        or any(item.get("evidence_status") == STATUS_UNKNOWN for field in ("nodes", "edges") for item in spec[field])
    ):
        errors.append("result.json: success is inconsistent with unresolved evidence or exports")
    documents, problems = material.verify_sources(spec)
    errors.extend(problems)
    errors.extend(material.validate_evidence(spec, documents))
    svg_path, drawio_path = (output / ARTIFACTS[key] for key in ("svg", "drawio"))
    svg, drawio = contract.parse_xml(svg_path), contract.parse_xml(drawio_path)
    if not verify_model(spec):
        errors.extend(diagram.verify_geometry(spec, layout, svg, drawio))
    if report.get("svg_input") != contract.fingerprint(svg_path):
        errors.append("render_report.json: SVG changed after export")
    for key in ("drawio", "spec", "layout"):
        if report.get("inputs", {}).get(key) != contract.fingerprint(output / ARTIFACTS[key]):
            errors.append(f"render_report.json: {key} changed after export")
    errors.extend(exporter.check_export(output, report))
    diff_path = output / EDIT_FILES["edit_diff"]
    diff = contract.read_json(diff_path) if diff_path.exists() else None
    if diff is not None:
        errors.extend(contract.json_errors(diff))
        changes = diff.get("changes")
        if (diff.get("case_id") != spec.get("case_id") or not isinstance(changes, list)
                or (changes and changes != spec["change_records"][-len(changes):])):
            errors.append("edit_diff.json: changes or case do not match the current specification")
        for key, new_file in (("svg", svg_path), ("drawio", drawio_path)):
            if key not in diff.get("xml_integrity", {}):
                if key == "svg":
                    errors.append("edit_diff.json: missing SVG version comparison")
                continue
            baseline_file = output / EDIT_FILES[f"baseline_{key}"]
            observed = editing.edit_integrity(baseline_file.read_bytes(), new_file.read_bytes())
            if diff["xml_integrity"][key] != observed:
                errors.append(f"edit_diff.json: {key} source preservation record differs")
        for identity, coordinates in diff.get("retained_node_boxes", {}).items():
            node = layout.get("nodes", {}).get(identity, {})
            if {key: node.get(key) for key in ("x", "y", "w", "h")} != coordinates:
                errors.append(f"edit_diff.json: changed protected node coordinates for {identity}")
        if isinstance(result.get("edit_diff"), dict) and result["edit_diff"] != diff:
            errors.append("result.json: edit_diff differs from edit_diff.json")
    paths, files = expected_files(output, report, diff)
    declared = result.get("artifacts")
    if isinstance(declared, dict) and declared != paths:
        errors.append("result.json: artifact map differs from files produced")
    elif isinstance(declared, list):
        seen = {item.get("path") for item in declared if isinstance(item, dict)}
        if seen != files:
            errors.append("result.json: artifact list differs from files produced")
    for field in ARTIFACT_FIELDS:
        if field in result:
            try:
                declared_path = contract.artifact_path(output, result[field])
                if declared_path.relative_to(output).as_posix() not in files:
                    errors.append(f"result.json: {field} does not refer to a verified artifact")
            except (TypeError, ValueError):
                errors.append(f"result.json: {field} has an invalid artifact path")
    errors = list(dict.fromkeys(errors))
    for issue in errors:
        print(f"FAIL {issue}", file=sys.stderr)
    if not errors:
        print(f"PASS {spec['case_id']} | {result['status']} | {len(spec['nodes'])} nodes | {len(spec['edges'])} edges"
              f" | {len(report.get('previews', []))} PNG previews")
    return 1 if errors else 0


def require_baseline(args):
    base = args.base or (args.base_svg.parent if args.base_svg else None)
    if base is None:
        raise ValueError("edit requires --base or --base-svg")
    if not args.edits and not args.data:
        raise ValueError("edit requires --edits or --data")
    return base


def table_changes(before, after):
    changes = []
    for collection, key, operation in (
        ("data_rows", "node_id", "update_data_row"),
        ("nodes", "node_id", "update_node_mapping"),
        ("edges", "edge_id", "update_edge_mapping"),
        ("categories", "category_id", "update_category"),
    ):
        old = {item[key]: item for item in before.get(collection, [])}
        new = {item[key]: item for item in after.get(collection, [])}
        for identity in sorted(old.keys() | new.keys()):
            if old.get(identity) != new.get(identity):
                changes.append({"operation": operation, "element_id": identity,
                                "before": old.get(identity), "after": new.get(identity)})
    return changes


def edit(args):
    baseline = require_baseline(args)
    if args.base_svg and not args.base_spec and not (baseline / ARTIFACTS["spec"]).is_file():
        return patch_svg(args)
    base_spec = contract.read_json(args.base_spec) if args.base_spec else spec_at(baseline)
    base_layout = contract.read_json(args.base_layout) if args.base_layout else layout_at(baseline)
    case = read_case(args, base_spec)
    output = args.output
    source_svg = args.base_svg or baseline / ARTIFACTS["svg"]
    source_drawio = args.base_drawio or baseline / ARTIFACTS["drawio"]
    old_svg = source_svg.read_bytes()
    old_drawio = source_drawio.read_bytes() if source_drawio.is_file() else None
    fail_on(verify_model(base_spec))
    documents, problems = material.verify_sources(base_spec)
    fail_on(problems + material.validate_evidence(base_spec, documents))
    spec = deepcopy(base_spec)
    if case.get("case_id") != spec.get("case_id"):
        spec["previous_case_id"] = spec.get("case_id")
        spec["case_id"] = case.get("case_id")
    starting_changes = len(spec["change_records"])
    explicit_case = args.case or args.input / "case.json"
    if explicit_case.is_file():
        _, new_sources, notices = material.inspect_inputs(args.input, args.case, args.task, args.material)
        desired = {Path(path).resolve() for path in args.material}
        for source in new_sources:
            if source.role in {"case", "workorder"} or source.path in desired:
                if all(item.get("path") != str(source.path) for item in spec["sources"]):
                    spec["sources"].extend(material.source_records([source]))
                    spec["uncertainty"].extend(source.issues)
                    documents[source.source_id] = source
        known_paths = {Path(item["path"]) for item in spec["sources"]}
        spec["uncertainty"].extend(item for item in notices
                                   if item.get("path") and Path(item["path"]) in desired - known_paths)
    elif args.material:
        for path in args.material:
            source = material.read_document(path)
            if source.source_id not in documents:
                spec["sources"].extend(material.source_records([source]))
                spec["uncertainty"].extend(source.issues)
                documents[source.source_id] = source
    if args.data:
        table = material.read_document(args.data, "table_update")
        before_table = spec
        spec = material.update_from_table(spec, table)
        spec["change_records"].extend(table_changes(before_table, spec))
        documents[table.source_id] = table
    if args.edits:
        request = material.read_document(args.edits, "edit_request")
        if request.source_id not in documents:
            spec["sources"].extend(material.source_records([request]))
            documents[request.source_id] = request
        spec, _ = editing.edit_operations(spec, request, documents)
        material.normalize_categories(spec)
    fail_on(verify_model(spec) + material.validate_evidence(spec, documents))
    layout = diagram.plan(spec, base_layout)
    before_svg, after_svg = diagram.svg(base_spec, base_layout), diagram.svg(spec, layout)
    svg = editing.patch_xml(old_svg, before_svg, after_svg)
    drawio_tree = diagram.drawio(spec, layout)
    if old_drawio is not None:
        drawio = editing.patch_xml(old_drawio, diagram.drawio(base_spec, base_layout), drawio_tree)
    else:
        drawio = contract.xml_bytes(drawio_tree)
    new_svg = contract.parse_xml_bytes(svg)
    new_drawio = contract.parse_xml_bytes(drawio)
    fail_on(diagram.verify_geometry(spec, layout, new_svg, new_drawio))
    coordinates = {}
    for identity, previous in base_layout["nodes"].items():
        if identity not in layout["nodes"]:
            continue
        box = {key: previous.get(key) for key in ("x", "y", "w", "h")}
        if box != {key: layout["nodes"][identity].get(key) for key in box}:
            raise ValueError(f"Source-preserving edit would move or resize node {identity}")
        coordinates[identity] = box
    diff = {
        "case_id": spec["case_id"], "baseline_case_id": base_spec["case_id"],
        "changes": spec["change_records"][starting_changes:],
        "retained_node_boxes": coordinates,
        "xml_integrity": {"svg": editing.edit_integrity(old_svg, svg)},
    }
    if old_drawio is not None:
        diff["xml_integrity"]["drawio"] = editing.edit_integrity(old_drawio, drawio)
    contract.write_json(output / ARTIFACTS["spec"], spec)
    save_result(args, case, spec, {"spec": ARTIFACTS["spec"]}, stage="Edits were applied and are being exported.")
    contract.write_json(output / ARTIFACTS["layout"], layout)
    contract.write_bytes(output / ARTIFACTS["svg"], svg)
    contract.write_bytes(output / ARTIFACTS["drawio"], drawio)
    contract.write_bytes(output / EDIT_FILES["baseline_svg"], old_svg)
    if old_drawio is not None:
        contract.write_bytes(output / EDIT_FILES["baseline_drawio"], old_drawio)
    else:
        (output / EDIT_FILES["baseline_drawio"]).unlink(missing_ok=True)
    contract.write_json(output / EDIT_FILES["edit_diff"], diff)
    export(args, diff)
    return verify(args)


def run(args):
    if args.base or args.base_svg:
        return edit(args)
    if args.edits or args.data or args.base_spec or args.base_layout or args.base_drawio:
        raise ValueError("run requires --base or --base-svg when editing a supplied source")
    extract(args)
    for key in EDIT_FILES:
        (args.output / EDIT_FILES[key]).unlink(missing_ok=True)
    plan(args)
    render(args)
    export(args)
    return verify(args)


def parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--input", "--input-dir", dest="input", type=Path, default=Path("/input"))
    common.add_argument("--output", "--output-dir", dest="output", type=Path, default=Path("/app/output"))
    common.add_argument("--case", type=Path, help="override the input case.json path")
    common.add_argument("--task", type=Path, help="override the input task.md path")
    common.add_argument("--material", type=Path, action="append", default=[], help="additional actual input file")
    common.add_argument("--curated", type=Path, help="optional grounded model supplement")
    common.add_argument("--curated-only", action="store_true")
    common.add_argument("--fields", type=Path, help="reviewed values for additional output contract fields")
    common.add_argument("--dpi", type=int, help="PNG resolution, overriding the case's export setting")
    common.add_argument("--base", type=Path, help="directory containing the original editable bundle")
    common.add_argument("--base-svg", type=Path, help="override the original SVG to patch")
    common.add_argument("--base-drawio", type=Path, help="override the original draw.io XML to patch")
    common.add_argument("--base-spec", type=Path, help="override the original schematic specification")
    common.add_argument("--base-layout", type=Path, help="override the original layout")
    common.add_argument("--edits", type=Path, help="JSON edit operations")
    common.add_argument("--data", type=Path, help="updated categorical data table")
    root = argparse.ArgumentParser(description=__doc__)
    actions = root.add_subparsers(dest="action", required=True)
    finder = actions.add_parser("locate", parents=[common], help="find source lines for an anchor")
    finder.add_argument("--query", required=True)
    for name, purpose in (
        ("run", "read inputs, generate or edit, export and verify"),
        ("inspect", "index input files and report source fingerprints"),
        ("extract", "extract or supplement a grounded schematic model"),
        ("plan", "compute fixed node geometry and edge routes"),
        ("render", "write editable layered SVG and draw.io XML"),
        ("patch-svg", "apply byte-preserving operations to an external SVG"),
        ("edit", "modify a baseline bundle locally, export and verify"),
        ("export", "export the existing SVG and write result.json"),
        ("verify", "independently validate the saved result and actual files"),
    ):
        actions.add_parser(name, parents=[common], help=purpose)
    return root


def main():
    args = parser().parse_args()
    handlers = {"patch-svg": patch_svg, "locate": locate, "run": run, "inspect": inspect, "extract": extract, "plan": plan,
                "render": render, "edit": edit, "export": export, "verify": verify}
    try:
        result = handlers[args.action](args)
        if args.action == "inspect":
            print(json.dumps(result[3], indent=2, ensure_ascii=False))
        return result if type(result) is int else 0
    except (OSError, ValueError, KeyError, TypeError, IndexError, OverflowError, RecursionError, ET.ParseError) as exc:
        print(f"FAIL {args.action}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
