"""Case resolution, verified artifact publication, and byte-preserving revisions."""

from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
import xml.etree.ElementTree as ET
from xml.parsers import expat

import chart
import exporter
from svg_patch import apply_patch
from documents import document_pages
from inputs import (TABLE_FORMATS, artifact, cell, check_entities, check_text, contract_errors,
                    identifier, load_snapshots, normalize_spec, check_quotes, read_json, read_table, resolve_input, sha,
                    snapshot_tables, source_entry, table_bytes, table_inputs, write_json)
from verify import source_index, verify_chart


CORE = ("case_id", "status", "sources", "uncertainty", "change_records")
FILES = {"svg": "figure.svg", "pdf": "figure.pdf", "png": "figure.png",
         "bindings": "data_binding_map.json", "spec": "chart_spec.json",
         "render_report": "render_report.json", "input_context": "input_context.json"}
ERRORS = (ValueError, OSError, UnicodeError, KeyError, TypeError, IndexError, ArithmeticError,
          ET.ParseError, expat.ExpatError, AttributeError)


def issue(code, message, **details):
    return {"code": code, "classification": "unverified_or_missing", "message": message, **details}


def discover(case_path):
    root = Path(case_path).resolve().parent
    found = []
    if root.is_dir():
        for path in sorted(root.rglob("*")):
            if path.is_file() and path.suffix.lower() in TABLE_FORMATS | {".md", ".txt", ".pdf", ".svg"}:
                found.append({"path": path.relative_to(root).as_posix(), "bytes": path.stat().st_size,
                              "extension": path.suffix.lower()})
    return found


def explicit_spec(case):
    for key in ("chart_spec", "spec"):
        if isinstance(case.get(key), (dict, str)):
            return case[key]
    if "panels" in case or "subplots" in case:
        return {key: value for key, value in case.items()
                if key not in ("output_contract", "chart_spec", "spec", "result_fields")}
    for key in ("source_value_chart", "workorder", "drawing_workorder", "request", "input"):
        section = case.get(key)
        if isinstance(section, dict):
            found = explicit_spec(section)
            if found is not None:
                return found
    return None


def context(case_path=None, spec_path=None, task_path=None):
    case_path = Path(case_path).resolve() if case_path else None
    case = read_json(case_path) if case_path else {}
    if not isinstance(case, dict):
        raise ValueError("Case JSON must be an object")
    spec = None
    origin = Path(spec_path).resolve() if spec_path else case_path
    if origin is None:
        raise ValueError("A case or spec path is required")
    if spec_path:
        spec = read_json(origin)
    else:
        spec = explicit_spec(case)
        if isinstance(spec, str):
            origin = resolve_input(spec, case_path.parent)
            spec = read_json(origin)
    if spec is not None and not isinstance(spec, dict):
        raise ValueError("Chart spec must be an object")
    case_id = case.get("case_id", (spec or {}).get("case_id", origin.stem))
    if not isinstance(case_id, str) or not case_id.strip():
        raise ValueError("case_id must be a nonempty string")
    documents = []
    if case_path:
        documents.append(("case-input", str(case_path), case_path.read_bytes(), "case"))
        candidate = Path(task_path).resolve() if task_path else case_path.with_name("task.md")
        if candidate.is_file() or task_path:
            raw = candidate.read_bytes()
            check_text(raw.decode("utf-8-sig"), str(candidate))
            documents.append(("task-input", str(candidate), raw, "task"))
    elif task_path:
        candidate = Path(task_path).resolve()
        raw = candidate.read_bytes()
        check_text(raw.decode("utf-8-sig"), str(candidate))
        documents.append(("task-input", str(candidate), raw, "task"))
    if spec is not None and origin != case_path:
        documents.append(("spec-input", str(origin), origin.read_bytes(), "spec"))
    return case, spec, origin, case_id, documents


def prepare(case, spec, origin, case_path, case_id, documents):
    spec = deepcopy(spec)
    spec.setdefault("style", spec.get("preset", "double_col"))
    spec["case_id"] = case_id
    if "sources" not in spec and "sources" in case:
        spec["sources"] = deepcopy(case["sources"])
    if "sources" not in spec and isinstance(spec.get("file"), str):
        spec["sources"] = [{"source_id": "data", "file": spec["file"]}]
    normalize_spec(spec)
    fallback = Path(case_path).resolve().parent if case_path else None
    tables, raw = table_inputs(spec, origin.parent, fallback)
    if not tables:
        raise ValueError("Chart spec requires at least one readable source table")
    panels = spec.get("panels")
    if not isinstance(panels, list) or not panels:
        raise ValueError("Chart spec requires a nonempty panels list")
    seen = set()
    for index, panel in enumerate(panels):
        if not isinstance(panel, dict):
            raise ValueError("Panel configuration must be an object")
        pid = identifier(panel.setdefault("panel_id", chr(65 + index) if index < 26 else f"P{index + 1}"),
                         "panel_id")
        if pid in seen:
            raise ValueError(f"Repeated panel_id {pid}")
        seen.add(pid)
        if len(tables) == 1:
            panel.setdefault("source_id", next(iter(tables)))
        if panel.get("source_id") not in tables:
            raise ValueError(f"Panel {pid} has no matching source_id")
    for document in spec.get("documents", []):
        sid = identifier(document["source_id"], "source_id")
        file = document["file"]
        path = resolve_input(file, origin.parent, fallback)
        if path.suffix.lower() not in (".md", ".txt", ".pdf"):
            raise ValueError("Declared entity documents must be UTF-8 .txt/.md or PDF files")
        value = path.read_bytes()
        if path.suffix.lower() != ".pdf":
            check_text(value.decode("utf-8-sig"), file)
        documents.append((sid, file, value, "document"))
    ids = list(tables) + [doc[0] for doc in documents]
    if len(set(ids)) != len(ids):
        raise ValueError("Source and document identifiers must be unique")
    if spec.get("evidence"):
        texts = {sid: "\n\f".join(document_pages(data, file))
                 for sid, file, data, role in documents if role in ("task", "document")}
        check_quotes(spec, tables, texts)
    return spec, tables, raw


def source_texts(entries, data):
    texts = {entry["source_id"]: "\n\f".join(document_pages(data[entry["source_id"]], entry["file"])) for entry in entries
             if entry["role"] in ("task", "document")}
    return texts


def bindings_for(case_id, records):
    return {"case_id": case_id, "row_index_base": 1, "elements": records, "by_source": source_index(records)}


def panel_spans(raw):
    """Map each top-level panel to its original complete group bytes."""
    if re.search(rb"<!\s*(DOCTYPE|ENTITY)\b", raw, re.I):
        raise ValueError("SVG declarations are unsupported")
    parser = expat.ParserCreate(namespace_separator=" ")
    stack, spans = [], {}

    def start(tag, attributes):
        local = tag.rsplit(" ", 1)[-1]
        pid = attributes.get("data-panel-id") if local == "g" and len(stack) == 1 else None
        stack.append((pid, parser.CurrentByteIndex))

    def end(tag):
        pid, start_at = stack.pop()
        if pid:
            closing_at = parser.CurrentByteIndex
            match = re.match(rb"</(?:[^:< >]+:)?g\s*>", raw[closing_at:])
            if pid in spans or not match:
                raise ValueError(f"Invalid panel group span {pid}")
            spans[pid] = (start_at, closing_at + match.end())

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.Parse(raw, True)
    if not spans:
        raise ValueError("SVG contains no editable top-level panel groups")
    return spans


def groups(raw):
    return {pid: raw[begin:end] for pid, (begin, end) in panel_spans(raw).items()}


def panel_shell(raw, spans):
    outside, end = [], 0
    for start, stop in sorted(spans.values()):
        outside.append(raw[end:start])
        end = stop
    return b"".join(outside) + raw[end:]


def scoped_svg(original, baseline, candidate, touched, global_edit):
    left, expected, right = map(panel_spans, (original, baseline, candidate))
    if left.keys() != expected.keys() or expected.keys() != right.keys():
        raise ValueError("An edit must retain the original panel inventory")
    if global_edit:
        return candidate
    if panel_shell(baseline, expected) != panel_shell(candidate, right):
        raise ValueError("Scoped edit changes the SVG canvas or other non-panel content")
    replacements = []
    for pid, (start, stop) in right.items():
        before, after = baseline[expected[pid][0]:expected[pid][1]], candidate[start:stop]
        if before != after:
            if pid not in touched:
                raise ValueError(f"Scoped edit would change unselected panel {pid}")
            replacements.append((left[pid], after))
    result = original
    for (start, stop), replacement in sorted(replacements, reverse=True):
        result = result[:start] + replacement + result[stop:]
    return result


def verify_change_records(folder, records, active_svg, active_sources, active_spec):
    errors = []
    previous = None
    for record in records:
        if record.get("operation") != "edit":
            continue
        first = artifact(folder, record["before_svg"]).read_bytes()
        last = artifact(folder, record["after_svg"]).read_bytes()
        if sha(first) != record["before_sha256"] or sha(last) != record["after_sha256"]:
            errors.append("EDIT: SVG revision fingerprint differs")
        if previous is not None and (first != previous[0] or record["before_sources"] != previous[1]
                                     or record["before_spec"]["sha256"] != previous[2]["sha256"]):
            errors.append("EDIT: revision history is discontinuous")
        before_sources, after_sources = {}, {}
        for label, target in (("before_sources", before_sources), ("after_sources", after_sources)):
            for sid, version in record[label].items():
                raw = artifact(folder, version["snapshot"]).read_bytes()
                if sha(raw) != version["sha256"]:
                    errors.append(f"EDIT: source revision fingerprint differs for {sid}")
                target[sid] = version["sha256"]
        if before_sources.keys() != after_sources.keys():
            errors.append("EDIT: source inventory differs between revisions")
        for label in ("before_spec", "after_spec"):
            version = record[label]
            if sha(artifact(folder, version["file"]).read_bytes()) != version["sha256"]:
                errors.append("EDIT: spec revision fingerprint differs")
        before, after = groups(first), groups(last)
        unchanged = record["preserved_panels"]
        changed = record["changed_panels"]
        if set(before) != set(after) or set(before) != set(unchanged) | set(changed) or set(unchanged) & set(changed):
            errors.append("EDIT: tracked panel inventory differs")
        for pid, digest in unchanged.items():
            if pid not in before or before[pid] != after.get(pid) or sha(before[pid]) != digest:
                errors.append(f"EDIT: preserved panel {pid} differs byte-for-byte")
        for pid, fingerprints in changed.items():
            if (pid not in before or pid not in after or before[pid] == after[pid]
                    or sha(before[pid]) != fingerprints["before_sha256"]
                    or sha(after[pid]) != fingerprints["after_sha256"]):
                errors.append(f"EDIT: changed panel {pid} differs from its revision record")
        previous = last, record["after_sources"], record["after_spec"]
    if previous is not None and (previous[0] != active_svg or previous[1] != active_sources
                                 or previous[2]["sha256"] != sha(active_spec)):
        errors.append("EDIT: active figure, source, or spec differs from the last revision")
    return errors


def versions(entries):
    return {row["source_id"]: {"snapshot": row["snapshot"], "sha256": row["sha256"]}
            for row in entries if row["role"] == "table"}


def digest_path(path):
    data = path.read_bytes()
    return {"sha256": sha(data), "bytes": len(data)}


def geometry(folder, result):
    source_entries = result["sources"]
    tables, copied = load_snapshots(folder, source_entries)
    spec = read_json(artifact(folder, result["chart_spec"]))
    binding_map = read_json(artifact(folder, result["data_binding_map"]))
    raw = artifact(folder, result["editable_svg"]).read_bytes()
    report = verify_chart(raw.decode("utf-8"), binding_map, spec, tables)
    report["errors"].extend(verify_change_records(folder, result["change_records"], raw,
                                                  versions(source_entries),
                                                  artifact(folder, result["chart_spec"]).read_bytes()))
    if spec.get("case_id") != result["case_id"] or binding_map.get("case_id") != result["case_id"]:
        report["errors"].append("CASE: case_id differs across result, spec, and bindings")
    if binding_map.get("row_index_base") != 1:
        report["errors"].append("BINDING: row_index_base must be 1")
    model = chart.render(spec, tables)
    if result.get("panels") != model["panels"]:
        report["errors"].append("SVG: panel summaries differ from the source-bound spec")
    report["errors"].extend(check_uncertainty(model, spec, tables, source_texts(source_entries, copied), result))
    return report


def evidence_issues(spec, tables, texts):
    check_quotes(spec, tables, texts)
    issues = check_entities(spec, tables, texts)
    issues.extend(issue("pdf_text_missing", "No extractable PDF text", source_id=doc["source_id"])
                  for doc in spec.get("documents", []) if doc["file"].lower().endswith(".pdf")
                  and not texts[doc["source_id"]].strip())
    return issues


def check_uncertainty(model, spec, tables, texts, result):
    expected = model["uncertainty"] + evidence_issues(spec, tables, texts)
    if any(item not in result["uncertainty"] for item in expected):
        return ["UNCERTAINTY: missing a source-derived issue or unresolved label"]
    return []


def verify_bundle(folder, *, expected_case=None):
    folder = Path(folder)
    report = {"errors": [], "checked_elements": 0, "checked_values": 0,
              "max_absolute_error": 0.0, "max_relative_error": 0.0}
    try:
        result = read_json(folder / "result.json")
        if not isinstance(result, dict):
            raise ValueError("result.json must be an object")
        missing = set(CORE) - result.keys()
        if missing:
            report["errors"].extend(f"CONTRACT: required field {key} missing" for key in sorted(missing))
        required_lists = ("sources", "uncertainty", "change_records")
        if any(key in result and not isinstance(result[key], list) for key in required_lists):
            report["errors"].append("CONTRACT: sources, uncertainty and change_records must be lists")
        if result.get("status") not in ("success", "partial"):
            report["errors"].append("CONTRACT: result requires a usable success or partial figure")
        if (not isinstance(result.get("case_id"), str) or not result["case_id"].strip()
                or (expected_case and result["case_id"] != expected_case.get("case_id", result["case_id"]))):
            report["errors"].append("CASE: absent or mismatched case_id")
        if result.get("status") == "partial" and not result.get("uncertainty"):
            report["errors"].append("UNCERTAINTY: partial status requires a documented reason")
        if result.get("status") == "success" and result.get("uncertainty"):
            report["errors"].append("UNCERTAINTY: unresolved issues require partial status")
        if any(not isinstance(row, dict) or row.get("classification") != "unverified_or_missing"
               or not row.get("code") for row in result.get("uncertainty", [])):
            report["errors"].append("UNCERTAINTY: issue code or evidence classification is missing")
        ctx = read_json(artifact(folder, result["input_context"]))
        source_entries = result.get("sources", [])
        case_source = next((entry for entry in source_entries if entry["role"] == "case"), None)
        original_case = read_json(artifact(folder, case_source["snapshot"])) if case_source else None
        case_spec = expected_case if expected_case is not None else original_case
        contract = case_spec.get("output_contract") if case_spec is not None else ctx["output_contract"]
        if case_spec is not None and (case_spec.get("output_contract") != ctx["output_contract"]
                                      or case_spec.get("case_id", result.get("case_id")) != result.get("case_id")):
            report["errors"].append("CONTRACT: saved context differs from the input case")
        report["errors"].extend("CONTRACT: " + message for message in contract_errors(result, contract))

        external = result.get("bundle_type") == "patch_svg"
        if external:
            verify_external(folder, result, original_case, expected_case, ctx)
        elif all(key in result for key in CORE):
            try:
                scientific = geometry(folder, result)
                report.update({key: value for key, value in scientific.items() if key != "errors"})
                report["errors"].extend(scientific["errors"])
            except ERRORS as exc:
                report["errors"].append(f"SVG: {exc}")

        rendering = result["render_report"]
        if rendering != read_json(artifact(folder, result["render_report_file"])):
            report["errors"].append("EXPORT: render report differs from the on-disk report")
        if rendering.get("status") not in ("passed", "partial"):
            report["errors"].append("EXPORT: rendering did not produce usable artifacts")
        for reason in rendering.get("uncertainty", []):
            if issue("render_limit", reason) not in result.get("uncertainty", []):
                report["errors"].append("EXPORT: missing renderer limitation in uncertainty")
        measured = exporter.inspect_exports(artifact(folder, result["editable_svg"]),
                                             artifact(folder, result["pdf"]), artifact(folder, result["png"]),
                                             rendering.get("requested_dpi", rendering.get("dpi")))
        if "errors" in measured:
            report["errors"].extend(measured["errors"])
        report["exports"] = measured
        if measured.get("pdf"):
            actual = measured["pdf"]["page_dimensions_pt"]
            declared = rendering["page_dimensions_pt"]
            if len(actual) != len(declared) or any(abs(a - b) > 1e-6 for a, b in zip(actual, declared)):
                report["errors"].append("EXPORT: reported page dimensions differ from the measured PDF")
        if measured.get("png") and measured["png"]["dimensions_px"] != rendering["dimensions_px"]:
            report["errors"].append("EXPORT: reported pixel dimensions differ from the measured PNG")
        manifest = result["artifact_manifest"]
        active = {"svg": result["editable_svg"], "pdf": result["pdf"], "png": result["png"],
                  "render_report": result["render_report_file"], "input_context": result["input_context"]}
        if not external:
            active.update(bindings=result["data_binding_map"], spec=result["chart_spec"])
        for name, rel in active.items():
            if rel != FILES[name] or rel not in manifest:
                report["errors"].append(f"ARTIFACT: incorrect link for {name}")
        for name in ("svg", "pdf", "png"):
            rel = active[name]
            if rendering.get("artifacts_sha256", {}).get(name) != manifest.get(rel, {}).get("sha256"):
                report["errors"].append(f"EXPORT: render fingerprint differs for {name}")
        for rel, fingerprint in manifest.items():
            if digest_path(artifact(folder, rel)) != fingerprint:
                report["errors"].append(f"ARTIFACT: fingerprint differs for {rel}")
    except ERRORS as exc:
        report["errors"].append(f"BUNDLE: {exc}")
    report["status"] = "failed" if report["errors"] else "passed"
    return report


def copy_bundle(old, stage, result):
    for rel in result["artifact_manifest"]:
        path = artifact(stage, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(artifact(old, rel), path)


def publish(stage, output, manifest):
    for rel in (*manifest, "result.json"):
        original = artifact(stage, rel)
        final = artifact(output, rel)
        final.parent.mkdir(parents=True, exist_ok=True)
        os.replace(original, final)


def save_partial(output, case_id, case, documents, reason):
    result_path = Path(output) / "result.json"
    if result_path.exists():
        return
    result_path.parent.mkdir(parents=True, exist_ok=True)
    sources = [source_entry(output, sid, name, raw, role) for sid, name, raw, role in documents]
    result = {"case_id": case_id, "status": "partial", "sources": sources,
              "uncertainty": [issue("figure_pending", reason)], "change_records": []}
    gaps = contract_errors(result, case.get("output_contract"))
    if gaps:
        result["uncertainty"].append(issue("contract_pending", "Required fields await source-bound results", fields=gaps))
    write_json(result_path, result)


def report_aliases(result, data, binding_map):
    aliases = {
        "workorder": "source_value_chart",
        "editable_source": result["editable_svg"], "svg": result["editable_svg"],
        "editable_svg_path": result["editable_svg"], "pdf_path": result["pdf"], "png_path": result["png"],
        "data_binding_map_path": result["data_binding_map"], "panels": data["panels"],
        "element_bindings": binding_map["elements"], "data_bindings": binding_map["elements"],
        "exports": {"pdf": result["pdf"], "png": result["png"]},
        "artifacts": {"svg": result["editable_svg"], "pdf": result["pdf"], "png": result["png"],
                      "data_binding_map": result["data_binding_map"]},
    }
    return aliases


def finalize(stage, data, spec, entries, ctx, history, dpi, native, extra_files=()):
    case_id = spec["case_id"]
    paths = {key: artifact(stage, name) for key, name in FILES.items()}
    binding_map = bindings_for(case_id, data["bindings"])
    write_json(paths["bindings"], binding_map)
    write_json(paths["spec"], spec)
    write_json(paths["input_context"], ctx)
    paths["svg"].write_bytes(data["svg"].encode("utf-8"))
    rendering = exporter.export_artifacts(paths["svg"], paths["pdf"], paths["png"], dpi, native=native)
    write_json(paths["render_report"], rendering)
    uncertainty = data["uncertainty"] + [issue("render_limit", reason) for reason in rendering["uncertainty"]]
    manifest = {rel: digest_path(artifact(stage, rel))
                for rel in sorted(set(FILES.values()) | {row["snapshot"] for row in entries} | set(extra_files))}
    result = {"case_id": case_id, "status": "partial" if uncertainty else "success",
              "sources": entries, "uncertainty": uncertainty, "change_records": history,
              "editable_svg": FILES["svg"], "pdf": FILES["pdf"], "png": FILES["png"],
              "data_binding_map": FILES["bindings"], "chart_spec": FILES["spec"], "panels": data["panels"],
              "render_report": rendering, "render_report_file": FILES["render_report"],
              "artifact_manifest": manifest, "input_context": FILES["input_context"]}
    add_fields(result, ctx, report_aliases(result, data, binding_map))
    write_json(stage / "result.json", result)
    report = verify_bundle(stage)
    return result, report


def stage_in(output):
    output = Path(output).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    return TemporaryDirectory(prefix=".f04-", dir=output.parent)


def run_case(args):
    case, spec, origin, case_id, documents = context(args.case, getattr(args, "spec", None), args.task)
    if spec is None:
        message = "No structured chart spec in the case. Inspect actual tables and task, then use render --spec."
        save_partial(args.out, case_id, case, documents, message)
        return None, {"status": "failed", "errors": [message]}

    try:
        spec, tables, raw = prepare(case, spec, origin, args.case, case_id, documents)
        if any(Path(name).resolve() == Path(args.out).resolve() / "result.json" for _, name, _, _ in documents):
            raise ValueError("Input case or spec would be overwritten by the output")
        data = chart.render(spec, tables)
        with stage_in(args.out) as temporary:
            stage = Path(temporary)
            entries = snapshot_tables(stage, tables, raw)
            entries.extend(source_entry(stage, sid, name, value, role) for sid, name, value, role in documents)
            data["uncertainty"] += evidence_issues(spec, tables,
                                                 source_texts(entries, {sid: value for sid, _, value, _ in documents}))
            ctx = {"case_id": case_id, "output_contract": case.get("output_contract"),
                   "result_fields": {**case.get("result_fields", {}), **spec.get("result_fields", {})}}
            history = [{"operation": "render", "style": spec["style"],
                        "panel_ids": [panel["panel_id"] for panel in spec["panels"]], "source_versions": versions(entries)}]
            dpi = args.dpi or spec.get("dpi", 144)
            result, report = finalize(stage, data, spec, entries, ctx, history, dpi, not args.no_native)
            if report["errors"]:
                save_partial(args.out, case_id, case, documents, " | ".join(report["errors"]))
            else:
                publish(stage, args.out, result["artifact_manifest"])
            return result, report
    except ERRORS as exc:
        save_partial(args.out, case_id, case, documents, str(exc))
        raise


def patch_spec(spec, tables, patch):
    operations = patch.get("operations") if isinstance(patch, dict) else patch
    if not isinstance(operations, list) or not operations:
        raise ValueError("Patch requires a nonempty operations list")
    panels = {panel["panel_id"]: panel for panel in spec["panels"]}
    touched, changed_sources, records = set(), set(), []
    global_edit = False
    for op in operations:
        name = op["op"]
        if name == "set_style":
            before, after = spec["style"], op["style"]
            spec["style"] = after
            touched.update(panels)
            global_edit = True
        elif name == "update_row":
            sid, row_index = op["source_id"], op["row_index"]
            table = tables[sid]
            if type(row_index) is not int or not 1 <= row_index <= len(table["rows"]):
                raise ValueError(f"Invalid source row_index {sid}/{row_index}")
            row, values = table["rows"][row_index - 1], op["values"]
            if not isinstance(values, dict) or not values or not values.keys() <= set(table["columns"]):
                raise ValueError("update_row needs nonempty values for existing source columns")
            before = {column: row.get(column) for column in values}
            after = {column: cell(value) for column, value in values.items()}
            for value in after.values():
                check_text(value, f"{sid}/{row_index}")
            for column, value in after.items():
                if row.get(column) != value:
                    row[column] = value
                    changed_sources.add(sid)
            touched.update(pid for pid, panel in panels.items() if panel["source_id"] == sid)
        else:
            pid = op["panel_id"]
            panel = panels[pid]
            touched.add(pid)
            if name == "set_axis":
                axis = op["axis"]
                if axis not in ("x", "y", "value"):
                    raise ValueError(f"Unknown axis {axis}")
                changes = {key: op[key] for key in ("label", "unit") if key in op}
                if not changes or any(not isinstance(value, str) for value in changes.values()):
                    raise ValueError("set_axis needs a text label or unit")
                if "unit" in changes and not changes["unit"].strip():
                    raise ValueError("An existing axis unit may only be replaced by a supplied nonempty unit")
                before = {key: panel[axis].get(key) for key in changes}
                after = changes
                panel[axis].update(changes)
            elif name == "set_title":
                before, after = panel.get("title"), op["title"]
                if not isinstance(after, str):
                    raise ValueError("Title must be a string")
                panel["title"] = after
            elif name in ("hide_series", "show_series"):
                kept = set(panel.get("hidden_series", []))
                before, value = sorted(kept), op.get("series", op.get("series_id"))
                series = panel.get("series") or {}
                series_column = series if isinstance(series, str) else series.get("column")
                table = tables[panel["source_id"]]
                if not isinstance(value, str) or (series_column and not any(
                        row.get(series_column) == value for row in table["rows"])):
                    raise ValueError(f"Unknown series {value!r} in panel {pid}")
                if name == "hide_series":
                    kept.add(value)
                else:
                    kept.discard(value)
                after = panel["hidden_series"] = sorted(kept)
            else:
                raise ValueError(f"Unsupported edit operation {name!r}")
        records.append({"operation": name, "request": op, "before": before, "after": after})
    return touched, changed_sources, records, global_edit


def edit_bundle(args):
    base, out = Path(args.base).resolve(), Path(args.out).resolve()
    assessment = verify_bundle(base)
    if assessment["errors"]:
        return None, assessment
    original = read_json(base / "result.json")
    entries = deepcopy(original["sources"])
    tables, copied = load_snapshots(base, entries)
    spec = read_json(artifact(base, original["chart_spec"]))
    ctx = read_json(artifact(base, original["input_context"]))
    baseline = chart.render(spec, tables)["svg"].encode("utf-8")
    touched, changed_sources, operations, global_edit = patch_spec(spec, tables, read_json(args.patch))
    data = chart.render(spec, tables)
    prior = artifact(base, original["editable_svg"]).read_bytes()
    revised = scoped_svg(prior, baseline, data["svg"].encode("utf-8"), touched, global_edit)
    data["svg"] = revised.decode("utf-8")
    data["uncertainty"] += evidence_issues(spec, tables, source_texts(entries, copied))
    before_groups, after_groups = groups(prior), groups(revised)
    changed = {pid: {"before_sha256": sha(old), "after_sha256": sha(after_groups[pid])}
               for pid, old in before_groups.items() if old != after_groups[pid]}
    preserved = {pid: sha(old) for pid, old in before_groups.items() if pid not in changed}

    with stage_in(out) as temporary:
        stage = Path(temporary)
        copy_bundle(base, stage, original)
        before_sources = versions(entries)
        for index, entry in enumerate(entries):
            sid = entry["source_id"]
            if sid in changed_sources:
                if entry["format"] == ".xlsx":
                    # Keep the original workbook in history. Version the selected data as CSV.
                    entry = {**entry, "format": ".csv"}
                raw = table_bytes(tables[sid], entry["format"], entry.get("row_key"))
                entries[index] = source_entry(stage, sid, entry["file"], raw, "table",
                                              format=entry["format"], row_key=entry.get("row_key"),
                                              data_rows=entry["data_rows"], columns=entry["columns"],
                                              **({"sheet": entry["sheet"]} if "sheet" in entry else {}))
        history = deepcopy(original["change_records"])
        root = f"revisions/{sum(row['operation'] == 'edit' for row in history) + 1:03d}"
        before_svg, after_svg = f"{root}/before.svg", f"{root}/after.svg"
        before_spec, after_spec = f"{root}/before_spec.json", f"{root}/after_spec.json"
        artifact(stage, before_svg).parent.mkdir(parents=True, exist_ok=True)
        artifact(stage, before_svg).write_bytes(prior)
        artifact(stage, after_svg).write_bytes(revised)
        shutil.copyfile(artifact(base, original["chart_spec"]), artifact(stage, before_spec))
        write_json(artifact(stage, after_spec), spec)
        record = {"operation": "edit", "operations": operations, "requested_panel_ids": sorted(touched),
                  "changed_panels": changed, "preserved_panels": preserved,
                  "before_sources": before_sources, "after_sources": versions(entries),
                  "before_svg": before_svg, "after_svg": after_svg,
                  "before_sha256": sha(prior), "after_sha256": sha(revised),
                  "before_spec": {"file": before_spec, **digest_path(artifact(stage, before_spec))},
                  "after_spec": {"file": after_spec, **digest_path(artifact(stage, after_spec))}}
        history.append(record)
        dpi = args.dpi or original["render_report"].get("requested_dpi", 144)
        extra = set(original["artifact_manifest"]) | {before_svg, after_svg, before_spec, after_spec}
        result, report = finalize(stage, data, spec, entries, ctx, history, dpi, not args.no_native, extra)
        if not report["errors"]:
            publish(stage, out, result["artifact_manifest"])
        return result, report


def reexport(args):
    out = Path(args.out).resolve()
    original = read_json(out / "result.json")
    assessment = geometry(out, original)
    if assessment["errors"]:
        return None, assessment
    with stage_in(out) as temporary:
        stage = Path(temporary)
        for rel in original["artifact_manifest"]:
            if rel not in (FILES["pdf"], FILES["png"], FILES["render_report"]):
                target = artifact(stage, rel)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(artifact(out, rel), target)
        spec = read_json(stage / FILES["spec"])
        tables, copied = load_snapshots(stage, original["sources"])
        data = chart.render(spec, tables)
        data["svg"] = (stage / FILES["svg"]).read_text(encoding="utf-8")
        data["uncertainty"] += evidence_issues(spec, tables, source_texts(original["sources"], copied))
        dpi = args.dpi or original["render_report"].get("requested_dpi", 144)
        ctx = read_json(stage / FILES["input_context"])
        history = [*original["change_records"], {"operation": "export", "requested_dpi": dpi}]
        result, report = finalize(stage, data, spec, original["sources"], ctx, history, dpi,
                                  not args.no_native, original["artifact_manifest"])
        if not report["errors"]:
            publish(stage, out, result["artifact_manifest"])
        return result, report


def add_fields(result, ctx, aliases):
    from inputs import schema_for
    schema = schema_for(ctx["output_contract"])
    needed = set(schema.get("required", [])) | set(schema.get("properties", {}))
    supplemental = ctx.get("result_fields", {})
    if not isinstance(supplemental, dict):
        raise ValueError("result_fields requires an object of evidence-backed additional fields")
    result.update({key: value for key, value in {**aliases, **supplemental}.items()
                   if key in needed and key not in result})


def verify_external(folder, result, original_case, expected_case, ctx):
    if original_case != expected_case and expected_case is not None:
        raise ValueError("SVG patch case snapshot differs from supplied case")
    if ctx["case_id"] != result["case_id"] or "chart_spec" in result or "data_binding_map" in result:
        raise ValueError("Incorrect SVG patch context")
    sources = {}
    roles = {"starter-svg": "svg", "patch-input": "patch", "case-input": "case", "task-input": "task"}
    for entry in result["sources"]:
        sid, rel = entry["source_id"], entry["snapshot"]
        if (entry["classification"] != "observed_fact" or sid in sources
                or sid not in roles or entry["role"] != roles[sid]
                or rel not in result["artifact_manifest"] or not rel.startswith("sources/")):
            raise ValueError("Invalid SVG patch source inventory")
        path = artifact(folder, rel)
        if digest_path(path) != {"sha256": entry["sha256"], "bytes": entry["bytes"]}:
            raise ValueError(f"SVG patch source fingerprint differs for {sid}")
        sources[sid] = path
    if set(result["artifact_manifest"]) != ({FILES[k] for k in ("svg", "pdf", "png", "input_context", "render_report")}
                                           | {entry["snapshot"] for entry in result["sources"]}):
        raise ValueError("SVG patch manifest differs from the artifact inventory")
    before = sources["starter-svg"].read_bytes()
    after, record = apply_patch(before, read_json(sources["patch-input"]))
    if after != artifact(folder, result["editable_svg"]).read_bytes() or result["change_records"] != [record]:
        raise ValueError("SVG patch replay or edit fingerprint differs")


def patch_external(args):
    path = Path(args.svg).resolve()
    patch_path = Path(args.patch).resolve()
    case, docs = {}, []
    if args.case:
        case_path = Path(args.case).resolve()
        case = read_json(case_path)
        docs.append(("case-input", case_path, "case"))
        if not args.task and case_path.with_name("task.md").is_file():
            args.task = case_path.with_name("task.md")
    if args.task:
        docs.append(("task-input", Path(args.task).resolve(), "task"))
    docs.extend([("starter-svg", path, "svg"), ("patch-input", patch_path, "patch")])
    output = Path(args.out).resolve()
    if any(item.parent == output and item.name in {*FILES.values(), "result.json"} for _, item, _ in docs):
        raise ValueError("Output would overwrite an SVG patch input")
    patch = read_json(patch_path)
    revised, record = apply_patch(path.read_bytes(), patch)
    ctx = {"case_id": case.get("case_id", path.stem), "output_contract": case.get("output_contract"),
           "result_fields": {**case.get("result_fields", {}),
                             **(patch.get("result_fields", {}) if isinstance(patch, dict) else {})}}
    with stage_in(output) as temp:
        stage = Path(temp)
        entries = [source_entry(stage, sid, str(item), item.read_bytes(), role) for sid, item, role in docs]
        paths = {key: stage / name for key, name in FILES.items() if key not in ("bindings", "spec")}
        paths["svg"].write_bytes(revised)
        write_json(paths["input_context"], ctx)
        rendering = exporter.export_artifacts(paths["svg"], paths["pdf"], paths["png"],
                                              args.dpi, native=not args.no_native)
        write_json(paths["render_report"], rendering)
        issues = [issue("render_limit", reason) for reason in rendering["uncertainty"]]
        manifest = {rel: digest_path(stage / rel) for rel in
                    [*(p.name for p in paths.values()), *(e["snapshot"] for e in entries)]}
        result = {"case_id": ctx["case_id"], "bundle_type": "patch_svg", "sources": entries,
                  "status": "partial" if issues else "success", "uncertainty": issues,
                  "change_records": [record], "artifact_manifest": manifest, "input_context": FILES["input_context"],
                  "render_report": rendering, "render_report_file": FILES["render_report"],
                  "editable_svg": FILES["svg"], "pdf": FILES["pdf"], "png": FILES["png"]}
        artifacts = {key: FILES[key] for key in ("svg", "pdf", "png")}
        add_fields(result, ctx, {"editable_source": FILES["svg"], "svg": FILES["svg"],
                                "editable_svg_path": FILES["svg"], "artifacts": artifacts,
                                "pdf_path": FILES["pdf"], "png_path": FILES["png"],
                                "exports": {"pdf": FILES["pdf"], "png": FILES["png"]}})
        write_json(stage / "result.json", result)
        report = verify_bundle(stage, expected_case=case if args.case else None)
        if report["errors"]:
            save_partial(output, ctx["case_id"], case, [], " | ".join(report["errors"]))
        else:
            publish(stage, output, manifest)
        return result, report
