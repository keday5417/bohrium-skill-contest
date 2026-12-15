#!/usr/bin/env python3
"""Illustrative Example. Generate all inputs, exports and fault fixtures under /tmp."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import re
import tempfile
import zipfile
import subprocess
import sys
from xml.etree import ElementTree as ET
from xml.parsers import expat


ROOT = None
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


def workbook(path):
    base = "http://schemas.openxmlformats.org/"
    ns = base + "spreadsheetml/2006/main"
    rel = base + "officeDocument/2006/relationships"
    rn = base + "package/2006/relationships"
    mime = "application/vnd.openxmlformats-officedocument.spreadsheetml."
    parts = {"workbook.xml": "sheet.main", "sharedStrings.xml": "sharedStrings",
             "worksheets/sheet1.xml": "worksheet", "worksheets/sheet2.xml": "worksheet"}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as book:
        book.writestr("[Content_Types].xml", f'<Types xmlns="{base}package/2006/content-types">'
                      '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                      '<Default Extension="xml" ContentType="application/xml"/>' +
                      "".join(f'<Override PartName="/xl/{k}" ContentType="{mime}{v}+xml"/>'
                              for k, v in parts.items()) + '</Types>')
        book.writestr("_rels/.rels", f'<Relationships xmlns="{rn}"><Relationship Id="rId1" '
                      f'Type="{rel}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        book.writestr("xl/workbook.xml", f'<workbook xmlns="{ns}" xmlns:r="{rel}"><sheets>'
                      '<sheet name="Intro" sheetId="1" r:id="a"/><sheet name="Results" sheetId="2" r:id="b"/>'
                      '</sheets></workbook>')
        book.writestr("xl/_rels/workbook.xml.rels", f'<Relationships xmlns="{rn}">'
                      f'<Relationship Id="a" Type="{rel}/worksheet" Target="worksheets/sheet2.xml"/>'
                      f'<Relationship Id="b" Type="{rel}/worksheet" Target="worksheets/sheet1.xml"/>'
                      f'<Relationship Id="c" Type="{rel}/sharedStrings" Target="sharedStrings.xml"/></Relationships>')
        book.writestr("xl/sharedStrings.xml", f'<sst xmlns="{ns}"><si><t>gene</t></si>'
                      '<si><r><t>IL</t></r><r><t>6</t></r></si></sst>')
        for index, header in [(1, "value"), (2, "other")]:
            book.writestr(f"xl/worksheets/sheet{index}.xml", f'<worksheet xmlns="{ns}"><sheetData>'
                          '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="inlineStr"><is><t>note</t></is></c>'
                          f'<c r="C1" t="inlineStr"><is><t>{header}</t></is></c></row>'
                          '<row r="2"><c r="A2" t="s"><v>1</v></c><c r="C2"><v>1.250</v></c></row>'
                          '</sheetData></worksheet>')


def paper(path):
    sys.path.insert(0, str(SCRIPT.parent))
    from exporter import Pdf
    pdf = Pdf()
    pdf.add("<< /Type /Catalog /Pages 2 0 R >>")
    pdf.add("<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>")
    for ref in (6, 7):
        pdf.add("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] "
                f"/Resources << /Font << /F1 5 0 R >> >> /Contents {ref} 0 R >>")
    pdf.add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for content in ("(Illustrative Example) Tj", "[(IL) 0 (6 n=5)] TJ"):
        pdf.stream(f"BT /F1 12 Tf 20 150 Td {content} ET")
    path.write_bytes(pdf.bytes(1))


def v2_checks(folder):
    folder.mkdir(parents=True)
    book = folder / "data.xlsx"
    workbook(book)
    paper(folder / "paper.pdf")
    case, spec = folder / "case.json", folder / "spec.json"
    data = case_for(case, [{"panel_id": "A", "type": "bar", "source_id": "values",
                            "x": axis("gene", "Gene"), "y": axis("value", "Signal", "AU")}],
                    [dict(table("values", book.name), sheet="Results")],
                    documents=[table("paper", "paper.pdf")],
                    entities=[{"canonical": "IL6", "mentions": [{"source_id": "paper", "value": "IL6"}]}])
    put_json(spec, data["chart_spec"])
    assert cli("extract", "--file", book)["tables"][0]["columns"][-1] == "other"
    row = cli("extract", "--file", book, "--sheet", "Results")["tables"][0]["rows"][0]
    assert row["cells"] == {"gene": "IL6", "note": "", "value": "1.250"}
    assert cli("inspect", "--case", case)["tables"][0]["columns"][-1] == "value"
    assert cli("plan", "--case", case)["expected_elements"] == 1
    for pathless in (True, False):
        hits = cli("locate", "--case", case, "--query", "il6", no_path=pathless)["hits"]
        assert any(h["locator"] == "row 1, col gene" and h["source_id"] == "values" for h in hits)
        assert any(h["locator"].startswith("p. 2, line ") and "IL6 n=5" in h["excerpt"] for h in hits), hits
    out = ROOT / "pathless"
    for command in (["render", "--spec", spec], ["verify"]):
        cp = subprocess.run([sys.executable, "-S", "-B", str(SCRIPT), *command, "--case", case, "--out", out],
                            env={"PATH": ""}, capture_output=True, text=True)
        assert cp.returncode == 0, (cp.stdout, cp.stderr)
        assert json.loads(cp.stdout)["status"] == "passed"
    result = read(out / "result.json")
    report = result["render_report"]
    assert report["status"] == "passed" and report["tool_notes"] and not any(report["tool_availability"].values())
    assert result["status"] == "success" and result["uncertainty"] == [], result["uncertainty"]
    assert (out / "figure.pdf").read_bytes().startswith(b"%PDF") and report["checks"]["pdf_structure"]["vector_marks"]
    assert (out / "figure.png").read_bytes().startswith(b"\x89PNG") and report["dimensions_px"][0] > 0
    cli("run", "--case", case, "--out", ROOT / "workbook", "--no-native")
    independent(ROOT / "workbook", case)
    disabled = read(ROOT / "workbook" / "result.json")
    assert disabled["status"] == "success" and disabled["render_report"]["tool_notes"]
    # Simulate an installed inspector that exits unsuccessfully, with all others absent.
    probe = folder / "pdfinfo"
    put(probe, f"#!{sys.executable} -S\nraise SystemExit(7)\n")
    probe.chmod(0o700)
    failed = ROOT / "failed-inspector"
    subprocess.run([sys.executable, "-S", str(SCRIPT), "run", "--case", case, "--out", failed],
                   env={**ENV, "PATH": str(folder)}, check=True, capture_output=True)
    flagged = read(failed / "result.json")
    assert flagged["status"] == "partial" and flagged["render_report"]["status"] == "partial"
    assert any("pdfinfo" in item.get("message", "") for item in flagged["uncertainty"])
    independent(failed, case)
    revise(out, ROOT / "workbook-edit", folder, "cell",
           [{"op": "update_row", "source_id": "values", "row_index": 1, "values": {"value": "1.50"}}])

    skill = (SCRIPT.parents[1] / "SKILL.md").read_text(encoding="utf-8")
    template, edit, external = map(json.loads, re.findall(r"```json\n(.*?)\n```", skill, re.S))
    prepare_combo(folder)
    prepare_other(folder)
    bar = folder / "bar.csv"
    put(bar, "\n".join(line + (",gene" if i == 0 else ",IL6")
                        for i, line in enumerate(bar.read_text().splitlines())) + "\n")
    put(folder / "statistics.txt", "Illustrative Example IL6\nHigh dose Reference vs Adjusted: p < 0.05\n")
    put_json(case, {"case_id": "template", "output_contract": contract()})
    put_json(spec, template)
    patch = folder / "patch.json"
    put_json(patch, edit)
    base, revised = ROOT / "template", ROOT / "template-edited"
    cli("render", "--case", case, "--spec", spec, "--out", base, "--no-native")
    independent(base, case)
    cli("edit", "--base", base, "--patch", patch, "--out", revised, "--no-native")
    independent(revised, case)

    put_json(case, {"case_id": "external", "output_contract": ["editable_source", "exports", "change_records"]})
    svg = folder / "starter.svg"
    preserved = "<rect id='keep' x='1' y='2' width='25' height='5'/>"
    original = ('<svg xmlns="http://www.w3.org/2000/svg" width="180" height="90">'
                '<text id="caption" x="10" y="30">Time</text>'
                '<path id="trace" stroke="black" d="M10 50 L120 60"/>'
                '<circle id="old" cx="20" cy="40" r="4"/>'
                '<circle id="new" visibility="hidden" cx="25" cy="45" r="4"/>' + preserved + '</svg>')
    put(svg, original)
    put_json(patch, external)
    assert "starter.svg" in cli("inspect", "--case", case)["starter_svgs"]
    dest = ROOT / "external"
    cli("patch-svg", "--case", case, "--svg", svg, "--patch", patch, "--out", dest, "--no-native")
    assert cli("verify", "--case", case, "--out", dest)["status"] == "passed"
    updated = (dest / "figure.svg").read_text()
    assert preserved in updated and svg.read_text() == original and "Time (h)" in updated
    assert 'stroke="#0072B2"' in updated and 'r="4" visibility="hidden"' in updated and 'visibility="visible"' in updated
    result = read(dest / "result.json")
    assert result["change_records"][0]["touched_ids"] == ["caption", "trace", "old", "new"]
    snapshot = next(e["snapshot"] for e in result["sources"] if e["source_id"] == "starter-svg")
    for index, rel in enumerate(("figure.png", snapshot)):
        damaged = ROOT / f"tamper-{index}"
        shutil.copytree(dest, damaged)
        (damaged / rel).write_bytes((damaged / rel).read_bytes() + b"!")
        assert cli("verify", "--out", damaged, expected=1)["errors"]
    altered = ROOT / "altered-history"
    shutil.copytree(dest, altered)
    result["change_records"][0]["preserved_count"] += 1
    put_json(altered / "result.json", result)
    assert cli("verify", "--out", altered, expected=1)["errors"]
    for bad in ('<script/>', '<g onclick="foo()"/>', '<g href="https://example.org"/>', '<!ENTITY x "foo">'):
        put(svg, original.replace(preserved, bad))
        cli("patch-svg", "--svg", svg, "--patch", patch, "--out", ROOT / "unsafe", expected=1)


def v3_checks(folder):
    folder.mkdir(parents=True)
    case = folder / "case.json"
    put_json(case, {"case_id": "illustrative-v3"})
    put(folder / "a.md", "Signal\n" * 5)
    put(folder / "notes.md", "Signal only\nＳｉｇｎａｌ concen-\ntration μg/mL\nFootnote: sam\u00adples n=6\n")
    paper(folder / "paper.pdf")
    columns = ["group", "Signal", "unit", "n", "sd", "arm"]
    rows = [["A", "1.200", "AU", "4", "0.1", "Ref"], ["B", "1.250", "AU", "6", "0.2", "Ref"]]
    for ext, sep in (("csv", ","), ("tsv", "\t"), ("json", None)):
        path = folder / ("data." + ext)
        if sep:
            put(path, "".join(sep.join(row) + "\n" for row in [columns, *rows]))
        else:
            put_json(path, [dict(zip(columns, row)) for row in rows])
        hit = cli("locate", "--case", case, "--file", path, "--query", "Signal AU n 6 1.250",
                  "--limit", 1)["hits"][0]
        assert hit["locator"] == "row 2, col Signal" and hit["excerpt"] == "1.250", hit
        assert hit["row_context"]["n"] == "6"
        header = cli("locate", "--case", case, "--file", path, "--query", "Signal unit n")["hits"][0]
        assert header["locator"].startswith("header, col ") and header["columns"] == columns
    hit = cli("locate", "--case", case, "--query", "Signal concentration μg/mL samples n=6",
              "--limit", 1)["hits"][0]
    assert hit["file"] == "notes.md" and hit["locator"] == "line 2-4" and "concen-\n" in hit["excerpt"], hit
    pdf = cli("locate", "--case", case, "--query", "n=5 IL6", "--limit", 1, no_path=True)["hits"][0]
    assert pdf["locator"] == "p. 2, line 1", pdf

    spec = {"sources": [{"source": "data", "file": "data.csv"}],
            "documents": [{"source": "notes", "file": "notes.md"}, table("paper", "paper.pdf")],
            "subplots": [{"type": "bar", "source": "data", "xlabel": "Group", "x": "group",
                          "y_label": "Response", "y": {"column": "Signal", "unit": "AU"},
                          "traces": {"column": "arm"}, "error_bars": {"type": "SD", "column": "sd", "n_column": "n"}}],
            "evidence": [{"evidence_id": "note", "source": "notes", "locator": hit["locator"],
                          "quote": "Signal concentration μg/mL Footnote: samples n=6", "status": "verified"},
                         {"id": "cell", "source_id": "data", "locator": "row 2, col Signal",
                          "excerpt": "1.250", "status": "fact"},
                         {"id": "page", "source": "paper", "locator": pdf["locator"],
                          "quote": pdf["excerpt"], "status": "observed"}]}
    spec["evidence"].extend({"id": status, "status": status}
                            for status in ("derived", "inferred", "missing", "unverified"))
    original, saved, out = folder / "spec.json", folder / "saved.json", ROOT / "v3"
    put_json(original, spec)
    cli("plan", "--spec", original, "--save", saved, no_path=True)
    normalized = read(saved)
    panel = normalized["panels"][0]
    assert panel["x"]["label"] == "Group" and panel["y"]["label"] == "Response"
    assert panel["series"]["column"] == "arm" and panel["error"]["column"] == "sd"
    assert [e["status"] for e in normalized["evidence"]] == (
        ["observed_fact"] * 3 + ["inference"] * 2 + ["unverified_or_missing"] * 2)
    config = spec["subplots"][0]
    config["ci"] = config.pop("error_bars")
    config["x_label"], config["ylabel"] = config.pop("xlabel"), config.pop("y_label")
    put_json(original, spec)
    cli("render", "--spec", original, "--out", out, no_path=True)
    cli("verify", "--out", out, no_path=True)
    bindings = read(out / "data_binding_map.json")
    assert [b["raw_value_str"] for b in bindings["elements"]] == ["1.200", "1.250"]
    bindings["elements"][1]["raw_value_str"] = "1.251"
    put_json(out / "data_binding_map.json", bindings)
    errors = cli("verify", "--out", out, expected=1, no_path=True)["errors"]
    assert any("BINDINGS" in e and "raw_value_str" in e for e in errors), errors
    for index, field, wrong in ((1, "excerpt", "1.25"), (1, "excerpt", "1.251"),
                                (0, "locator", "line 2-3"), (2, "locator", "p. 1, line 1")):
        entry = spec["evidence"][index]
        old, entry[field] = entry[field], wrong
        put_json(original, spec)
        cli("plan", "--spec", original, expected=1, no_path=True)
        entry[field] = old
    config["source_id"] = "different"
    put_json(original, spec)
    cli("plan", "--spec", original, expected=1, no_path=True)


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

    v3_checks(source / "v3")
    v2_checks(source / "v2")
    faults = negative(base, ROOT / "04-sentinels")
    summary = {"label": "Illustrative Example", "python": sys.version.split()[0], "no_site": bool(sys.flags.no_site),
               "output": str(ROOT), "combination": first, "scatter_boxplot": other_report,
               "style": style_report, "local_edit": local_report, "unchanged_panels": ["C"],
               "missing_data": partial_report, "missing_issue_codes": sorted(codes), "negative_sentinels": faults,
               "native_tool_report": main_result["render_report"].get("tool_availability", {})}
    put_json(ROOT / ("summary_python_S.json" if sys.flags.no_site else "summary.json"), summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="f04_example_test-", dir="/tmp") as directory:
        ROOT = Path(directory)
        main()
