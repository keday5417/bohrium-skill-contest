#!/usr/bin/env python3
"""Illustrative Example. Generate all inputs, exports and fault fixtures under /tmp."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from xml.etree import ElementTree as ET
from xml.parsers import expat


ROOT = Path("/tmp/f04_example_test")
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "f04.py"
SVG = "{http://www.w3.org/2000/svg}"
ENV = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
PYTHON = [sys.executable] + (["-S"] if sys.flags.no_site else [])


def put(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf-8")


def put_json(path, value):
    put(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def cli(*args, expected=0, no_path=False):
    command = [*PYTHON, str(SCRIPT), *map(str, args)]
    env = {**ENV, "PATH": str(ROOT / "no-tools")} if no_path else ENV
    cp = subprocess.run(command, env=env, check=False, capture_output=True, text=True)
    if cp.returncode != expected:
        raise AssertionError(f"{' '.join(command)} returned {cp.returncode}, expected {expected}\n"
                             f"{cp.stdout}\n{cp.stderr}")
    return json.loads(cp.stdout) if cp.stdout else {}


def axis(column, label, unit=None, **extra):
    return {"column": column, "label": label, **({"unit": unit} if unit is not None else {}), **extra}


def table(source_id, filename):
    return {"source_id": source_id, "file": filename}


def contract():
    required = ["case_id", "status", "sources", "uncertainty", "change_records", "editable_svg", "pdf", "png",
                "data_binding_map", "render_report", "panels", "measurement_scope"]
    return {"type": "object", "required": required,
            "properties": {"case_id": {"type": "string", "minLength": 1},
                           "status": {"enum": ["success", "partial"]},
                           "sources": {"type": "array", "minItems": 2},
                           "panels": {"type": "array", "minItems": 1},
                           "render_report": {"type": "object", "required": ["status", "uncertainty"]},
                           "measurement_scope": {"type": "string", "minLength": 1}}}


def case_for(path, panels, sources, **extra):
    data = {"case_id": path.parent.name, "workorder": "source_value_chart",
            "output_contract": contract(), "chart_spec": {"style": "double_col", "dpi": 140,
                "panels": panels, "sources": sources,
                "result_fields": {"measurement_scope": "Illustrative Example source cells only."}, **extra}}
    put_json(path, data)
    put(path.with_name("task.md"), "# Illustrative Example\n\nRender the supplied source tables as specified.\n")
    return data


def prepare_combo(folder):
    put(folder / "bar.csv", """condition,series,value,error,n,unit
Untreated,Reference,1.20,0.16,6,ng/mL
Untreated,Adjusted,1.85,0.22,7,ng/mL
Low dose,Reference,2.10,0.34,6,ng/mL
Low dose,Adjusted,2.68,0.25,7,ng/mL
High dose,Reference,2.95,0.31,6,ng/mL
High dose,Adjusted,3.71,0.28,7,ng/mL
""")
    put(folder / "line.tsv", "hour\tseries\tvalue\tlower\tupper\tn\n"
        "0\tReference\t0.92\t0.81\t1.05\t6\n3\tReference\t1.31\t1.13\t1.49\t6\n"
        "6\tReference\t1.80\t1.62\t2.03\t6\n0\tAdjusted\t0.96\t0.85\t1.08\t7\n"
        "3\tAdjusted\t1.65\t1.53\t1.84\t7\n6\tAdjusted\t2.22\t1.98\t2.47\t7\n")
    # Retain trailing zeros and exponent notation through the JSON input path.
    put(folder / "heat.json", '{"records":['
        '{"column":"T1","row":"R1","ratio":0.25},{"column":"T2","row":"R1","ratio":0.500},'
        '{"column":"T3","row":"R1","ratio":9.6e-1},{"column":"T1","row":"R2","ratio":0.80},'
        '{"column":"T2","row":"R2","ratio":1.20},{"column":"T3","row":"R2","ratio":1.75}]}\n')
    panels = [
        {"panel_id": "A", "type": "bar", "source_id": "bar", "title": "Concentration",
         "x": axis("condition", "Treatment"), "y": axis("value", "Concentration", "ng/mL"),
         "series": {"column": "series"}, "error": {"type": "SD", "column": "error", "n_column": "n"},
         "significance": [{"category": "High dose", "left": "Reference", "right": "Adjusted",
                           "label": "*", "meaning": "p < 0.05", "evidence": "statistics.txt line 2"}]},
        {"panel_id": "B", "type": "line", "source_id": "trend", "title": "Time course",
         "x": axis("hour", "Time", "h"), "y": axis("value", "Signal", "AU"),
         "series": {"column": "series"}, "error": {"type": "95% CI", "lower": "lower", "upper": "upper",
                                                   "n_column": "n", "display": "band"}},
        {"panel_id": "C", "type": "heatmap", "source_id": "map", "title": "Relative signal",
         "x": axis("column", "Time point"), "y": axis("row", "Region"),
         "value": axis("ratio", "Relative signal", "ratio")},
    ]
    put(folder / "statistics.txt", "Illustrative Example\nHigh dose Reference vs Adjusted: p < 0.05\n")
    case = folder / "case.json"
    case_for(case, panels, [table("bar", "bar.csv"), table("trend", "line.tsv"), table("map", "heat.json")],
             columns=3, documents=[table("stats-note", "statistics.txt")])
    return case


def prepare_other(folder):
    put(folder / "scatter.csv", """x,y,group
1.0,2.2,Field
2.0,3.9,Field
3.0,6.1,Field
1.2,2.5,Control
2.8,5.6,Control
""")
    put(folder / "box.tsv", "group\tlo\tfirst\tmid\tthird\thi\n"
        "Reference baseline specimen\t-.40\t0.00\t.35\t.62\t.95\n"
        "Second conditioned specimen\t.12\t.28\t.56\t.76\t1.08\n")
    put(folder / "regression.txt", "Illustrative Example\nSlope 2 and intercept 0 for the supplied reference fit.\n")
    panels = [
        {"panel_id": "A", "type": "scatter", "source_id": "points", "title": "Signal vs. distance",
         "x": axis("x", "Distance", "mm"), "y": axis("y", "Signal", "AU"), "series": {"column": "group"},
         "regression": {"slope": 2, "intercept": 0, "evidence": "regression.txt line 2"}},
        {"panel_id": "B", "type": "boxplot", "source_id": "boxes", "title": "Distribution",
         "x": axis("group", "Specimen"), "y": {"label": "Response", "unit": "mV"},
         "statistics": {"min": "lo", "q1": "first", "median": "mid", "q3": "third", "max": "hi"}}]
    case = folder / "case.json"
    data = case_for(case, panels, [table("points", "scatter.csv"), table("boxes", "box.tsv")],
                    columns=2, documents=[table("fit-note", "regression.txt")], style="nature_single_col")
    spec = folder / "agent_spec.json"
    put_json(spec, data["chart_spec"])
    return case, spec


def prepare_partial(folder):
    put(folder / "missing.csv", """hour,value,series,unit,entity
0,0.54,Reference,,IL6
1,NA,Reference,,IL6
2,NaN,Reference,,IL6
3,,Reference,,IL6
4,1.21,Reference,,IL6
""")
    put(folder / "note.md", "Illustrative Example. The reported gene in this sentence is spelled ILL6.\n")
    case = folder / "case.json"
    panels = [{"panel_id": "A", "type": "line", "source_id": "signal", "title": "IL6 response",
               "x": axis("hour", "Time", "h"), "y": axis("value", "Response"),
               "series": {"column": "series"}}]
    case_for(case, panels, [table("signal", "missing.csv")], documents=[table("body", "note.md")],
             entities=[{"type": "gene", "canonical": "IL6",
                        "sources": [{"source_id": "signal", "column": "entity"}],
                        "mentions": [{"source_id": "body", "value": "ILL6"}]}])
    return case


def svg_groups(path):
    raw = path.read_bytes()
    parser = expat.ParserCreate(namespace_separator=" ")
    groups, stack = {}, []

    def start(tag, attrs):
        stack.append((attrs.get("data-panel-id") if len(stack) == 1 else None, parser.CurrentByteIndex))

    def end(tag):
        panel_id, start_at = stack.pop()
        if panel_id:
            end_at = raw.index(b">", parser.CurrentByteIndex) + 1
            groups[panel_id] = raw[start_at:end_at]

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.Parse(raw, True)
    return groups


def independent(base, case=None, pathless=False):
    args = ["verify", "--out", base]
    if case:
        args.extend(("--case", case))
    report = cli(*args, no_path=pathless)
    assert report["status"] == "passed" and report["checked_values"] > 0, report
    assert report["max_absolute_error"] < 1e-4, report
    return report


def revise(base, dest, folder, name, operations):
    patch = folder / f"{name}.json"
    put_json(patch, {"operations": operations})
    cli("edit", "--base", base, "--out", dest, "--patch", patch, "--no-native")
    return independent(dest)


def leaf_text(root, predicate):
    return next(node for node in root.iter(SVG + "text") if predicate(node, "".join(node.itertext())))


def mutate_svg(path, fault):
    tree = ET.parse(path)
    root = tree.getroot()
    if fault == "bar-height":
        bar = next(node for node in root.iter(SVG + "rect") if node.get("data-element-id"))
        bar.set("height", str(float(bar.get("height")) + 7))
    elif fault == "legend-color":
        legend = next(node for node in root.iter() if "legend" in node.get("data-role", "")
                      and node.get("data-series-id"))
        mark = next(node for node in legend.iter() if node.get("fill", "none") != "none"
                    or node.get("stroke", "none") != "none")
        attribute = "fill" if mark.get("fill", "none") != "none" else "stroke"
        mark.set(attribute, "#ff00ff")
    elif fault == "axis-unit":
        label = leaf_text(root, lambda node, content: "Concentration" in content and "ng/mL" in content)
        label.text = label.text.replace(" (ng/mL)", "").replace("[ng/mL]", "").replace("ng/mL", "")
    elif fault == "sample-size":
        label = leaf_text(root, lambda node, content: "n=" in content.replace(" ", ""))
        label.attrib.pop("data-sample-size-n")
        label.text = label.text.split("; n", 1)[0]
    elif fault == "error-definition":
        label = leaf_text(root, lambda node, content: "standard deviation" in content.lower() or
                          "SD" in content.split())
        label.text = "Error definition removed"
    elif fault == "text-overflow":
        leaf_text(root, lambda node, content: node.get("data-role") == "panel-title").set("x", "-600")
    elif fault == "text-overlap":
        texts = [node for node in root.iter(SVG + "text") if node.get("data-role") == "panel-title"]
        for attribute in ("x", "y", "text-anchor"):
            texts[1].set(attribute, texts[0].get(attribute, "start"))
    else:
        raise AssertionError(fault)
    ET.register_namespace("", SVG[1:-1])
    tree.write(path, encoding="utf-8", xml_declaration=True)


def rehash_svg(bundle):
    """Exercise scientific gates even if file integrity metadata is refreshed."""
    result_path = bundle / "result.json"
    report_path = bundle / "render_report.json"
    result = read(result_path)
    raw = (bundle / "figure.svg").read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    result["artifact_manifest"]["figure.svg"] = {"sha256": digest, "bytes": len(raw)}
    result["render_report"]["artifacts_sha256"]["svg"] = digest
    put_json(report_path, result["render_report"])
    report_bytes = report_path.read_bytes()
    result["artifact_manifest"]["render_report.json"] = {
        "sha256": hashlib.sha256(report_bytes).hexdigest(), "bytes": len(report_bytes)}
    put_json(result_path, result)


def negative(base, faults_root):
    checks = {}
    for fault in ("bar-height", "legend-color", "axis-unit", "sample-size", "error-definition",
                  "text-overflow", "text-overlap", "contract-field", "contract-minItems"):
        corrupted = faults_root / fault
        shutil.copytree(base, corrupted, dirs_exist_ok=True)
        if fault.startswith("contract-"):
            result_file = corrupted / "result.json"
            result = read(result_file)
            if fault == "contract-field":
                del result["measurement_scope"]
            else:
                result["panels"] = []
            put_json(result_file, result)
        else:
            mutate_svg(corrupted / "figure.svg", fault)
            rehash_svg(corrupted)
        report = cli("verify", "--out", corrupted, expected=1)
        semantic = [error for error in report["errors"] if not error.startswith("ARTIFACT:")]
        prefixes = {
            "bar-height": ("GEOMETRY",), "legend-color": ("LEGEND",),
            "axis-unit": ("AXIS", "UNIT", "ANNOTATION"), "sample-size": ("SAMPLE", "ANNOTATION", "ERROR"),
            "error-definition": ("ERROR", "ANNOTATION"), "text-overflow": ("TEXT OVERFLOW",),
            "text-overlap": ("TEXT OVERLAP",), "contract-field": ("CONTRACT",), "contract-minItems": ("CONTRACT",)}
        wanted = [error for error in semantic if error.upper().startswith(prefixes[fault])]
        assert wanted, (fault, semantic)
        checks[fault] = {"exit": 1, "diagnostics": wanted[:4]}
    return checks


def main():
    source = ROOT / "inputs"
    case = prepare_combo(source / "combination")
    base = ROOT / "01-combination"
    cli("run", "--case", case, "--out", base)
    main_result = read(base / "result.json")
    first = independent(base, case)
    lookup = cli("extract", "--out", base, "--source-id", "bar", "--row-index", 1, "--column", "error")
    hit = cli("extract", "--out", base, "--element-id", lookup["matches"][0])
    assert hit["raw_value_str"] == "1.20" and hit["sample_size_n"] == 6 and hit["error_bar_type"] == "SD"
    assert cli("inspect", "--case", case)["spec_available"]
    assert cli("extract", "--case", case, "--source-id", "map", "--row-index", 2,
               "--column", "ratio")["tables"][0]["rows"][0]["cells"]["ratio"] == "0.500"
    assert cli("plan", "--case", case, "--save", ROOT / "planned_spec.json")["expected_elements"] == 18

    other_case, spec = prepare_other(source / "other-types")
    other = ROOT / "01-scatter-boxplot"
    cli("render", "--case", other_case, "--spec", spec, "--out", other, "--no-native", no_path=True)
    other_report = independent(other, other_case, pathless=True)
    cli("export", "--out", other, "--no-native", "--dpi", 160, no_path=True)
    independent(other, other_case, pathless=True)

    slide, edited = ROOT / "02-style", ROOT / "02-edited"
    style_report = revise(base, slide, source, "style", [{"op": "set_style", "style": "presentation_slide"}])
    original_table = (case.parent / "bar.csv").read_bytes()
    local_report = revise(slide, edited, source, "local", [
        {"op": "set_axis", "panel_id": "A", "axis": "y", "label": "Analyte concentration"},
        {"op": "update_row", "source_id": "bar", "row_index": 1, "values": {"value": "1.35"}},
        {"op": "hide_series", "panel_id": "B", "series": "Adjusted"}])
    before = svg_groups(slide / "figure.svg")
    after = svg_groups(edited / "figure.svg")
    assert before["C"] == after["C"] and before["A"] != after["A"] and before["B"] != after["B"]
    assert (case.parent / "bar.csv").read_bytes() == original_table
    assert read(edited / "result.json")["change_records"][-1]["preserved_panels"].keys() == {"C"}

    partial_case = prepare_partial(source / "partial")
    partial = ROOT / "03-partial"
    cli("run", "--case", partial_case, "--out", partial, "--no-native", no_path=True)
    partial_report = independent(partial, partial_case, pathless=True)
    missing = read(partial / "result.json")
    codes = {entry["code"] for entry in missing["uncertainty"]}
    assert missing["status"] == "partial" and "entity_spelling_conflict" in codes and "source_unit_missing" in codes
    assert all(entry["classification"] == "unverified_or_missing" for entry in missing["uncertainty"])
    assert {entry["row_index"] for entry in read(partial / "data_binding_map.json")["elements"]} == {1, 5}

    faults = negative(base, ROOT / "04-sentinels")
    summary = {"label": "Illustrative Example", "python": sys.version.split()[0], "no_site": bool(sys.flags.no_site),
               "output": str(ROOT), "combination": first, "scatter_boxplot": other_report,
               "style": style_report, "local_edit": local_report, "unchanged_panels": ["C"],
               "missing_data": partial_report, "missing_issue_codes": sorted(codes), "negative_sentinels": faults,
               "native_tool_report": main_result["render_report"].get("tool_availability", {})}
    put_json(ROOT / ("summary_python_S.json" if sys.flags.no_site else "summary.json"), summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
