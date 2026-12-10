"""Generate and check four Illustrative Example scenarios under /tmp only."""

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from xml.parsers import expat


SKILL = Path(__file__).resolve().parents[1]
ROOT = Path("/tmp/f05_example_test")
TASK = "Illustrative Example. Summarize the provided bench calibration study in four panels.\n"
STUDY = """# Problem
Bench voltage sensor readings drift.
The comparison is limited to a room-temperature bench setup.

# Method
Measure offset -> Apply correction
The reference sweep precedes offset correction.

# Results
Endpoint error decreased in the bench comparison.
Endpoint errors are taken from the supplied comparison measurements.

# Takeaway
Lower endpoint error in bench checks.
Lower endpoint error at room temperature.
The evidence is limited to this bench setup.
"""
INCOMPLETE_STUDY = """# Problem
Bench sensor readings drift.
The probe head identity is unresolved.

# Method
Probe head identity ambiguous.
The notebook refers to a probe head and a station head without identifying which was used.

# Results
Comparative endpoint readings were not supplied.

# Takeaway
Bench effectiveness remains unverified.
"""
REQUIRED = ["panel_point_map", "editable_svg", "editable_drawio", "render_report"]
CSV_HEADER = "label,value,unit,condition\n"
REVISED_TAKEAWAY = "Lower endpoint error at room temperature."
PANEL_IDS = ("p1", "p2", "p3", "p4")
TOOLS = ("pdftoppm", "pdfinfo", "pdftotext", "rsvg-convert")


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def chart_config(source_id="data"):
    return {
        "source_id": source_id,
        "kind": "bar",
        "metric": "Endpoint error",
        "label_column": "label",
        "value_column": "value",
        "unit_column": "unit",
        "condition_column": "condition",
    }


def write_fixture(folder, incomplete=False):
    folder.mkdir()
    task, case_path = folder / "task.md", folder / "case.json"
    task.write_text(TASK, encoding="utf-8")
    study = INCOMPLETE_STUDY if incomplete else STUDY
    (folder / "study.md").write_text(study, encoding="utf-8")
    if not incomplete:
        (folder / "results.csv").write_text(
            CSV_HEADER + "Baseline,18.250,mV,Room temperature\nCorrected,9.375,mV,Room temperature\n",
            encoding="utf-8",
        )
    write_json(case_path, {
        "case_id": "illustrative-incomplete" if incomplete else "illustrative-bench-calibration",
        "title": "Bench sensor offset correction",
        "badge": "Illustrative Example",
        "preset": "elsevier_wide",
        "sources": [{"source_id": "study", "path": "study.md"},
                    {"source_id": "data", "path": "results.csv"}],
        "chart": chart_config(),
        "output_contract": {"required": REQUIRED},
    })
    return case_path, task


def cli(*args, env=None, expected=0):
    interpreter = [sys.executable]
    if sys.flags.no_site:
        interpreter.append("-S")
    environment = {**os.environ, **(env or {}), "PYTHONDONTWRITEBYTECODE": "1"}
    command = [*interpreter, str(SKILL / "scripts" / "f05.py"), *map(str, args)]
    completed = subprocess.run(command, env=environment, capture_output=True, text=True, check=False)
    output = (completed.stdout + completed.stderr).strip()
    require(completed.returncode == expected,
            f"{' '.join(command)} returned {completed.returncode}, expected {expected}\n{output}")
    return output


def panel_groups(path):
    """Index original XML bytes by top-level panel ID without reserialization."""
    raw = path.read_bytes()
    parser = expat.ParserCreate(namespace_separator=" ")
    stack, groups = [], {}

    def begin(tag, attributes):
        panel_id = attributes.get("data-panel-id") if len(stack) == 1 and tag.endswith("g") else None
        stack.append((panel_id, parser.CurrentByteIndex))

    def end(_tag):
        panel_id, start = stack.pop()
        if panel_id:
            index = parser.CurrentByteIndex
            close = raw.index(b">", index) + 1
            groups[panel_id] = raw[start:close]

    parser.StartElementHandler = begin
    parser.EndElementHandler = end
    parser.Parse(raw, True)
    require(tuple(groups) == PANEL_IDS, "Expected four top-level panel groups in reading order")
    return groups


def role_node(svg_root, role):
    return next(node for node in svg_root.iter() if node.get("data-role") == role)


def visible_text(svg_root):
    return " ".join(node.text or "" for node in svg_root.iter() if node.tag.endswith("}text"))


def chart_values(svg_root):
    return [node.text for node in svg_root.iter() if node.get("data-role") == "value-label"]


def luminance(color):
    def linear(channel):
        amplitude = channel / 255
        if amplitude <= 0.04045:
            return amplitude / 12.92
        return ((amplitude + 0.055) / 1.055) ** 2.4

    red, green, blue = map(linear, bytes.fromhex(color[1:]))
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def check_comparison(svg, *, colors=("#0072B2", "#E69F00"), corrected="9.375"):
    nodes = {node.get("id"): node for node in svg.iter() if node.get("id")}
    swatches = [node for node in nodes.values() if node.get("data-role") == "legend-swatch"]
    marks = {node.get("data-datum-id"): node for node in nodes.values() if node.get("data-role") == "data-mark"}
    require(len(swatches) == len(marks) == 2, "Expected two comparison marks and swatches")
    require(tuple(swatch.get("fill") for swatch in swatches) == colors, "Unexpected Okabe–Ito palette")
    low, high = sorted(luminance(color) for color in colors)
    ratio = (high + 0.05) / (low + 0.05)
    require(ratio >= 1.5, "Comparison fills are too similar in grayscale")
    require(len({swatch.get("data-pattern") for swatch in swatches}) == 2, "Missing redundant patterns")
    for swatch in swatches:
        mark = marks[swatch.get("data-datum-id")]
        for attribute in ("fill", "data-pattern", "data-value", "data-unit"):
            require(swatch.get(attribute) == mark.get(attribute), f"Mark and legend disagree on {attribute}")
    for node in (swatches[1], marks[swatches[1].get("data-datum-id")]):
        require(any(key.startswith(node.get("id") + "-cue-") for key in nodes), "Expected visible hatch geometry")
    widths = {node.get("data-value"): float(node.get("width")) for node in marks.values()}
    require(abs(widths[corrected] / widths["18.250"] - float(corrected) / 18.250) < 0.00001,
            "Comparison geometry is inconsistent with the source values")
    return ratio


def require_text(svg_root, value):
    require(value in visible_text(svg_root), f"SVG text is missing {value!r}")


def drawio_edges(path):
    cells = {cell.get("id"): cell for cell in ET.parse(path).iter("mxCell")}
    edges = [cell for cell in cells.values() if cell.get("edge") == "1"]
    require(bool(edges), "Expected editable draw.io edges")
    for edge in edges:
        for endpoint in ("source", "target"):
            vertex = cells.get(edge.get(endpoint))
            require(vertex is not None and vertex.get("vertex") == "1",
                    f"Draw.io edge {edge.get('id')} lacks a vertex {endpoint}")
    return len(edges)


def validate_previews(out):
    pdf, png = (out / "abstract.pdf").read_bytes(), (out / "abstract.png").read_bytes()
    require(pdf.startswith(b"%PDF-") and pdf.rstrip().endswith(b"%%EOF"), "Invalid PDF envelope")
    require(b"/Subtype /Image" not in pdf, "PDF preview should contain vector marks")
    require(png.startswith(b"\x89PNG\r\n\x1a\n") and png[12:16] == b"IHDR", "Invalid PNG envelope")
    dimensions = struct.unpack(">II", png[16:24])
    require(dimensions == (1328, 531), f"PNG dimensions differ from its 96 dpi canvas {dimensions}")
    report = read_json(out / "render_report.json")
    require(report["checks"]["pdf_structure"]["vector_marks"] > 20, "PDF contains too few vector marks")
    return report


def deterministic_scene(work):
    case, task = write_fixture(work / "complete-input")
    out, replay = work / "complete", work / "repeat"
    for target in (out, replay):
        cli("run", "--case", case, "--task", task, "--out", target)
        cli("verify", "--out", target)
    for file_name in ("abstract.svg", "abstract.drawio"):
        first, second = (out / file_name).read_bytes(), (replay / file_name).read_bytes()
        require(first == second, f"{file_name} differs across identical runs")
        print(f"  {file_name} sha256 {hashlib.sha256(first).hexdigest()}")
    svg = ET.parse(out / "abstract.svg").getroot()
    require(set(chart_values(svg)) == {"18.250", "9.375"}, "CSV precision was lost in the chart labels")
    gray_ratio = check_comparison(svg)
    for text in ("Illustrative Example", "Room temperature", "mV", "Baseline", "Corrected"):
        require_text(svg, text)
    require(read_json(out / "result.json")["status"] == "success", "Expected a complete result")
    panel_groups(out / "abstract.svg")
    edges = drawio_edges(out / "abstract.drawio")
    validate_previews(out)
    print(f"1 PASS · four panels, two deterministic sources, exact CSV labels, "
          f"{gray_ratio:.3f}:1 gray contrast with hatches, {edges} attached edges and PDF/PNG")
    return out, case


def editing_scene(work, base):
    patch_dir = work / "patch-input"
    patch_dir.mkdir()
    (patch_dir / "revised.csv").write_text(
        CSV_HEADER + "Baseline,18.250,mV,Room temperature\nCorrected,8.625,mV,Room temperature\n",
        encoding="utf-8",
    )
    change_data = {
        "op": "set_chart", "panel_id": "p3", "chart": chart_config("revised"),
        "sources": [{"source_id": "revised", "path": "revised.csv"}],
    }
    change_takeaway = {
        "op": "set_label", "panel_id": "p4", "text": REVISED_TAKEAWAY,
        "evidence": [{"source_id": "study", "quote": REVISED_TAKEAWAY}],
    }
    change_theme = {"op": "set_theme", "panel_id": "p3", "theme": "okabe_ito_alt"}
    original = panel_groups(base / "abstract.svg")
    for name, edits, touched, corrected in (
        ("revised-p3", [change_data], {"p3"}, "8.625"),
        ("revised-p3-p4", [change_data, change_takeaway], {"p3", "p4"}, "8.625"),
        ("revised-theme", [change_theme], {"p3"}, "9.375"),
    ):
        patch, out = patch_dir / f"{name}.json", work / name
        write_json(patch, {"operations": edits})
        cli("edit", "--base", base, "--patch", patch, "--out", out)
        cli("verify", "--out", out)
        revised = panel_groups(out / "abstract.svg")
        result = read_json(out / "result.json")
        records = json.dumps(result["change_records"], ensure_ascii=False)
        for panel in PANEL_IDS:
            require((original[panel] != revised[panel]) == (panel in touched),
                    f"Unexpected byte-level change for {panel} in {name}")
            for snapshot in {original[panel], revised[panel]}:
                require(hashlib.sha256(snapshot).hexdigest() in records, f"Missing {panel} SHA-256 in change records")
        svg = ET.parse(out / "abstract.svg").getroot()
        require(set(chart_values(svg)) == {"18.250", corrected}, "Revised chart labels disagree with the source CSV")
        colors = ("#000000", "#56B4E9") if name == "revised-theme" else ("#0072B2", "#E69F00")
        check_comparison(svg, colors=colors, corrected=corrected)
        if "p4" in touched:
            require_text(svg, REVISED_TAKEAWAY)
        drawio_edges(out / "abstract.drawio")
        validate_previews(out)
    require(panel_groups(base / "abstract.svg") == original, "The original SVG changed during edit")
    print("2 PASS · p3-only, p3/p4 and theme edits, preserved group bytes, exact SHA-256 and refreshed previews")


def fallback_scene(work):
    case, task = write_fixture(work / "incomplete-input", incomplete=True)
    out = work / "without-tools"
    cli("run", "--case", case, "--task", task, "--out", out, env={"PATH": ""})
    cli("verify", "--out", out, env={"PATH": ""})
    result, report = read_json(out / "result.json"), validate_previews(out)
    require(result.get("status") == "partial", "Missing measurements must produce a partial result")
    uncertainty = result.get("uncertainty", [])
    missing_codes = {item.get("code") for item in uncertainty
                     if isinstance(item, dict) and item.get("status") == "unverified_or_missing"}
    require({"entity_ambiguity", "quantitative_evidence_missing"} <= missing_codes,
            "Expected explicit evidence states for the ambiguous entity and missing numeric data")
    require(not any(report["tool_availability"][name] for name in TOOLS),
            "PATH-cleared run unexpectedly reported external tools")
    require(not chart_values(ET.parse(out / "abstract.svg").getroot()),
            "Missing input measurements produced a fabricated chart label")
    print("3 PASS · partial with missing data and ambiguous entity, PATH empty, real standard-library PDF/PNG")


def mutate_svg(out, change):
    path = out / "abstract.svg"
    tree = ET.parse(path)
    change(tree.getroot())
    ET.register_namespace("", "http://www.w3.org/2000/svg")
    tree.write(path, encoding="utf-8", xml_declaration=True)


def remove_panel(root):
    panel = next(child for child in root if child.get("data-panel-id") == "p4")
    root.remove(panel)


def forge_value(root):
    role_node(root, "value-label").text = "987.654"


def overflow_text(root):
    title = role_node(root, "panel-title")
    title.set("x", str(float(title.get("x")) + 2000))


def mismatch_legend(root):
    role_node(root, "legend-swatch").set("fill", "#CC79A7")


def dangling_edge(out):
    path = out / "abstract.drawio"
    tree = ET.parse(path)
    edge = next(cell for cell in tree.iter("mxCell") if cell.get("edge") == "1")
    edge.set("target", "absent-sentinel-vertex")
    tree.write(path, encoding="utf-8", xml_declaration=True)


def missing_field(out):
    path = out / "result.json"
    data = read_json(path)
    del data["render_report"]
    write_json(path, data)


def sentinel_scene(work, base, case):
    for name, code, mutation in (
        ("missing-panel", "PANEL", lambda out: mutate_svg(out, remove_panel)),
        ("unsupported-number", "EVIDENCE", lambda out: mutate_svg(out, forge_value)),
        ("text-overflow", "OVERFLOW", lambda out: mutate_svg(out, overflow_text)),
        ("legend-mismatch", "LEGEND", lambda out: mutate_svg(out, mismatch_legend)),
        ("dangling-edge", "DRAWIO", dangling_edge),
        ("missing-contract-field", "CONTRACT", missing_field),
    ):
        out = work / name
        shutil.copytree(base, out)
        mutation(out)
        output = cli("verify", "--out", out, "--case", case, expected=1)
        require(re.search(rf"\b{code}\b", output, re.IGNORECASE),
                f"{name} did not report its expected {code} gate\n{output}")
        print(f"  {name} rejected by {code}")
    print("4 PASS · six independent negative sentinels exited 1")


def main():
    ROOT.mkdir(parents=True, exist_ok=True)
    mode = "stdlib" if sys.flags.no_site else "plain"
    work = Path(tempfile.mkdtemp(prefix=f"{mode}-", dir=ROOT))
    print(f"Illustrative Example · {work}", flush=True)
    base, case = deterministic_scene(work)
    editing_scene(work, base)
    fallback_scene(work)
    sentinel_scene(work, base, case)
    print("PASS · all four Illustrative Example scenarios")


if __name__ == "__main__":
    main()
