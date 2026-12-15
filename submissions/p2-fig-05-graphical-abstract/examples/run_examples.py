"""Generate and check Illustrative Example scenarios under /tmp only."""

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
ROOT = Path("/tmp/f05v3_example_test")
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
        "output_contract": {"required": REQUIRED + ["reading_order"],
                            "properties": {"reading_order": {"type": "array", "minItems": 4}}},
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


def validate_previews(out, size=(1328, 531), minimum=20):
    pdf, png = (out / "abstract.pdf").read_bytes(), (out / "abstract.png").read_bytes()
    require(pdf.startswith(b"%PDF-") and pdf.rstrip().endswith(b"%%EOF"), "Invalid PDF envelope")
    require(b"/Subtype /Image" not in pdf, "PDF preview should contain vector marks")
    require(png.startswith(b"\x89PNG\r\n\x1a\n") and png[12:16] == b"IHDR", "Invalid PNG envelope")
    dimensions = struct.unpack(">II", png[16:24])
    require(dimensions == size, f"PNG dimensions differ from its 96 dpi canvas {dimensions}")
    report = read_json(out / "render_report.json")
    require(report["checks"]["pdf_structure"]["vector_marks"] > minimum, "PDF contains too few vector marks")
    require(png[24:26] == bytes([8, 6]) and report["png_supersampling"] == 2, "Expected 2x RGBA")
    require(report["checks"]["png_structure"]["color_space"] == "sRGB", "Missing sRGB")
    for ext in ("pdf", "png", "svg"):
        digest = hashlib.sha256((out / ("abstract." + ext)).read_bytes()).hexdigest()
        require(report["artifacts_sha256"][ext] == digest, "Invalid preview fingerprint")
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
        require(any(x["code"] == "takeaway_review" for x in result["uncertainty"]) ==
                (name == "revised-p3"), "Unexpected conclusion review state")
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
    later = work / "reviewed-later"
    write_json(patch_dir / "review.json", {"operations": [change_takeaway]})
    cli("edit", "--base", work / "revised-p3", "--patch", patch_dir / "review.json", "--out", later)
    cli("verify", "--out", later)
    require(read_json(later / "result.json")["uncertainty"] == [], "Stale p4 review warning")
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
    require(all(report["tool_availability"][name] == "unavailable" for name in TOOLS),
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


def update(out, filename, change):
    path = out / filename
    data = read_json(path)
    change(data)
    write_json(path, data)


def corrupt(out, name):
    path = out / name
    path.write_bytes(path.read_bytes() + b"!")


def unit_change(out, value):
    update(out, "model.json", lambda model: model["panels"][2]["chart"].update(unit=value))


def nonselected(out):
    path = out / "abstract.svg"
    path.write_bytes(path.read_bytes().replace(b'id="panel-p1"', b'id= "panel-p1"', 1))


def sentinel_scene(work, base, case):
    for name, code, mutation in (
        ("unit-missing", "LEGEND", lambda out: unit_change(out, "")),
        ("unit-mismatch", "EVIDENCE", lambda out: unit_change(out, "V")),
        ("unselected-panel", "EDIT", nonselected),
        ("png-fingerprint", "EXPORT", lambda out: corrupt(out, "abstract.png")),
        ("pdf-fingerprint", "EXPORT", lambda out: corrupt(out, "abstract.pdf")),
        ("min-items", "minItems", lambda out: update(out, "result.json", lambda r: r["reading_order"].pop())),
        ("reserved-field", "reserved", lambda out: update(out, "result.json",
             lambda r: r.update({"_".join(("unit", "id")): "invalid"}))),
        ("source-tamper", "SOURCE", lambda out: corrupt(out, read_json(out / "result.json")["sources"][2]["snapshot"])),
        ("missing-panel", "PANEL", lambda out: mutate_svg(out, remove_panel)),
        ("unsupported-number", "EVIDENCE", lambda out: mutate_svg(out, forge_value)),
        ("text-overflow", "OVERFLOW", lambda out: mutate_svg(out, overflow_text)),
        ("legend-mismatch", "LEGEND", lambda out: mutate_svg(out, mismatch_legend)),
        ("dangling-edge", "DRAWIO", dangling_edge),
        ("missing-contract-field", "CONTRACT", missing_field),
    ):
        out = work / name
        shutil.copytree(work / "revised-p3" if name == "unselected-panel" else base, out)
        mutation(out)
        output = cli("verify", "--out", out, "--case", case, expected=1)
        require(re.search(rf"\b{code}\b", output, re.IGNORECASE),
                f"{name} did not report its expected {code} gate\n{output}")
        print(f"  {name} rejected by {code}")
    print("4 PASS · 14 independent negative sentinels exited 1")


def presets(work):
    for preset, size in (("elsevier_wide", (1328, 531)), ("widescreen_16_9", (1280, 720)),
                         ("journal_square", (900, 900))):
        folder = work / (preset + "-input")
        case, task = write_fixture(folder)
        update(folder, "case.json", lambda c: c.update(preset=preset))
        for empty in (False, True):
            env = {"PATH": ""} if empty else {}
            out = work / (preset + ("-empty" if empty else "-normal"))
            cli("run", "--case", case, "--task", task, "--out", out, env=env)
            cli("verify", "--out", out, "--case", case, env=env)
            result = read_json(out / "result.json")
            report = validate_previews(out, size)
            require(result["status"] == "success" and result["uncertainty"] == [] and
                    report["uncertainty"] == [], str(result["uncertainty"]))
            if empty:
                require(all(report["tool_availability"][t] == report["external_checks"][t]["status"]
                            == "unavailable" for t in TOOLS), "Incorrect tool availability")
        print("  PASS", preset, size, "normal + empty PATH")
    (folder / "results.csv").write_text(CSV_HEADER + "Baseline,18.250,,Room temperature\n", encoding="utf-8")
    out = work / "no-unit"
    cli("run", "--case", case, "--task", task, "--out", out)
    cli("verify", "--out", out)
    result = read_json(out / "result.json")
    require(result["status"] == "partial" and any("unit" in i["detail"].lower() for i in result["uncertainty"])
            and not chart_values(ET.parse(out / "abstract.svg").getroot()), "Missing unit produced a chart")


STARTER = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">
<svg xmlns="http://www.w3.org/2000/svg" width="360" height="120" viewBox="0 0 360 120">
  <defs><marker id="tip" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="7" markerHeight="7" orient="auto">
    <path d="M0,0 L10,5 L0,10 Z" fill="#222"/></marker></defs>
  <!-- Illustrative Example · 保留字节 -->
  <circle id='sample' cx="44" cy="64" r="22" fill="#333"/>
  <line id="link" x1="72" y1="64" x2="170" y2="64" stroke="#222" marker-end="url(#tip)"/>
  <text id="label" x="186" y="70">Before</text>
  <rect id="obsolete" x="300" y="10" width="9" height="9"/>
  <text  id='fixed' x="8" y="16" font-size="12">Illustrative Example</text>
</svg>
"""


def external(work, folder, patch):
    starter = folder / "starter.svg"
    starter.write_text(STARTER, encoding="utf-8")
    expected = STARTER.replace('fill="#333"', 'fill="#0072B2"').replace("Before", "Corrected")
    expected = expected.replace('marker-end="url(#tip)"/>', 'marker-end="url(#tip)" stroke-width="2"/>')
    expected = re.sub(r'<rect id="obsolete"[^>]+>', '', expected)
    for command in ("patch-svg", "edit"):
        out = work / ("external-" + command)
        cli(command, "--starter", starter, "--patch", patch, "--out", out)
        cli("verify", "--out", out)
        result = read_json(out / "result.json")
        require(result["status"] == "success" and set(result["preserved_ids"]) == {"fixed", "tip"}
                and set(result["changed_ids"]) == {"link", "sample", "label", "obsolete"}, "SVG ID audit")
        require((out / "abstract.svg").read_bytes() == expected.encode(), "Unexpected external SVG bytes")
        report = validate_previews(out, (360, 120), 2)
        require(report["checks"]["pdf_structure"]["vector_marks"] == 3, "Missing marker geometry")
        for text in (STARTER, expected):
            name = hashlib.sha256(text.encode()).hexdigest() + ".svg"
            require((out / "revisions" / name).read_bytes() == text.encode(), "Bad revision")
    bad = folder / "unsafe.svg"
    bad.write_text(STARTER.replace("<!DOCTYPE svg PUBLIC",
                   '<!DOCTYPE svg [<!ENTITY fake "unsafe">]><!--').replace('svg11.dtd">', 'svg11.dtd">-->'),
                   encoding="utf-8")
    diagnostic = cli("patch-svg", "--starter", bad, "--patch", patch, "--out", work / "unsafe", expected=1)
    require("entities" in diagnostic, "Unsafe declaration accepted")
    print("  PASS standalone SVG, marker geometry, exact byte replay and edit alias")


def curated(work, base):
    folder = work / "review-input"
    case, task = write_fixture(folder)
    spec, patch = folder / "spec.json", folder / "patch.json"
    blocks = re.findall(r"\x60{3}json\n(.*?)\n\x60{3}", (SKILL / "SKILL.md").read_text(encoding="utf-8"), re.S)
    require(len(blocks) == 2, "Expected two inline JSON examples")
    for path, block in zip((spec, patch), blocks):
        write_json(path, json.loads(block))
    write_json(folder / "scope.json", {"setup": "Room-temperature bench setup", "limit": "Limited to this setup"})
    shutil.copyfile(work / "patch-input" / "revised.csv", folder / "revised.csv")
    out = work / "template-a"
    cli("render", "--case", case, "--spec", spec, "--out", out)
    cli("verify", "--out", out)
    revised = work / "template-b"
    cli("edit", "--base", out, "--patch", patch, "--out", revised)
    cli("verify", "--out", revised)
    for directory in (out, revised):
        require(read_json(directory / "result.json")["status"] == "success", "Template incomplete")
    external(work, work, patch)
    shutil.copyfile(base / "abstract.pdf", folder / "paper.pdf")
    shutil.copyfile(work / "starter.svg", folder / "starter.svg")
    update(folder, "case.json", lambda c: c["sources"].append({"source_id": "paper", "path": "paper.pdf"}))
    with (folder / "study.md").open("a", encoding="utf-8") as stream:
        stream.write("\n# Method\nAmbiguous unknown\nWide：    spacing\n")
    common = ("--case", case, "--task", task, "--out", work / "index")
    index = json.loads(cli("inspect", *common))
    require(any(s["role"] == "starter_svg" for s in index["sources"]), "Undeclared SVG was not indexed")
    folded = json.loads(cli("locate", *common, "--query", "Wide: spacing"))["matches"]
    require(folded and folded[0]["quote"] == "Wide：    spacing", "Normalized quote lost original bytes")
    for wrong in ({"line": 1}, {"source_id": "scope"}, {"quote": "not supplied anywhere"}):
        plan = json.loads(blocks[0])
        plan["panels"][0]["items"][0]["evidence"][0].update(wrong)
        write_json(folder / "invalid.json", plan)
        failure = cli("render", "--spec", folder / "invalid.json", "--case", case,
                      "--out", work / "invalid", expected=1)
        require("quote not found" in failure, "Wrong source or line accepted")
    for empty in (False, True):
        env = {"PATH": ""} if empty else {}
        hit = json.loads(cli("locate", *common, "--source-id", "paper", "--query",
                             "Endpoint error （mV）", env=env))["matches"][0]
        require(hit["page"] == 1 and hit["line"] > 0 and hit["quote"] == "Endpoint error (mV)", str(hit))
        plan = json.loads(blocks[0])
        plan["panels"][2]["chart"]["evidence"] = [{"source_id": "paper", "line": hit["line"],
                                                   "quote": "Endpoint error （mV）"}]
        write_json(folder / "pdf-spec.json", plan)
        target = work / ("pdf-empty" if empty else "pdf")
        cli("render", "--spec", folder / "pdf-spec.json", "--case", case, "--out", target, env=env)
        cli("verify", "--out", target, "--case", case, env=env)
        evidence = read_json(target / "model.json")["evidence"]
        require(any(e["source_id"] == "paper" and e["text_source_id"] == "paper-text" and
                    e["quote"] == hit["quote"] and e["page"] == 1 for e in evidence), "Lost PDF provenance")
        require(read_json(target / "result.json")["uncertainty"] == [], "Automatic extraction leaked")
        print("  PASS PDF original ID, replace, page", hit["page"], "line", hit["line"], "empty PATH", empty)
    return out


def granular(work, base):
    patch = work / "fine.json"
    write_json(work / "route.json", {"route": "Apply correction -> Measure offset"})
    evidence = [{"source_id": "study", "quote": "Bench voltage sensor readings drift."}]
    reverse = [{"source_id": "route", "pointer": "/route"}]
    edits = [{"op": "add_item", "panel_id": "p1", "item": {"item_id": "bench", "text": "Voltage sensor",
                                                              "evidence": evidence}},
             {"op": "set_caption", "panel_id": "p1", "caption": [{"text": "Bench readings", "evidence": evidence}]},
             {"op": "reverse_edge", "panel_id": "p2", "edge_id": "sequence", "evidence": reverse}]
    write_json(patch, {"sources": [{"source_id": "route", "path": "route.json"}], "operations": edits})
    out = work / "fine"
    cli("edit", "--base", base, "--patch", patch, "--out", out)
    cli("verify", "--out", out)
    before, after = (panel_groups(d / "abstract.svg") for d in (base, out))
    require([k for k in before if before[k] != after[k]] == ["p1", "p2"], "Local edits leaked")
    require("Bench readings" in (out / "caption.md").read_text(encoding="utf-8") and
            read_json(out / "model.json")["panels"][1]["edges"][0]["target"] == "offset", "Bad reversal")
    write_json(patch, {"operations": [
        {"op": "remove_item", "panel_id": "p1", "item_id": "bench"},
        {"op": "remove_edge", "panel_id": "p2", "edge_id": "sequence"},
        {"op": "add_edge", "panel_id": "p2", "edge": {"edge_id": "back", "source": "offset",
         "target": "correct", "evidence": [{"source_id": "study", "quote": "Measure offset -> Apply correction"}]}},
        {"op": "set_title", "panel_id": "p1", "title": "Bench drift", "evidence": evidence},
        {"op": "set_panel", "panel_id": "p1", "panel": {"caption": []}},
        {"op": "set_preset", "preset": "journal_square"}]})
    cli("edit", "--base", out, "--patch", patch, "--out", work / "reflow")
    cli("verify", "--out", work / "reflow")
    validate_previews(work / "reflow", (900, 900))
    print("  PASS granular operations and whole-page reflow")


def evidence_scene(work):
    folder = work / "ranking-input"
    case, task = write_fixture(folder)
    raw = "Calibra-\ntion showed co\u00adherence： １２.５ mV"
    (folder / "notes.txt").write_text("Calibration only\n\n" + raw + "\n", encoding="utf-8")
    update(folder, "case.json", lambda c: c["sources"].append({"source_id": "notes", "path": "notes.txt"}))
    args = ("--case", case, "--task", task, "--out", work / "ranking")
    hits = json.loads(cli("locate", *args, "--query", "mV coherence calibration"))["matches"]
    hit = hits[0]
    require(len(hits) > 1 and hit["source_id"] == "notes" and hit["matched_terms"] == 3
            and hit["excerpt"] == raw and hit["locator"] == {"line": 3, "end_line": 4}, str(hits))
    citation = {k: hit[k] for k in ("source_id", "locator", "excerpt")}
    spec = folder / "spec.json"
    plan = {"sections": [{"panel_id": "p1", "headline": "Calibration", "evidence_id": "obs",
                          "status": "verified"}], "evidence": [{"id": "obs", **citation}],
            "highlights": [{"key_finding": "Coherence 12.5 mV", "evidence": [citation], "status": "fact"}],
            "takeaway": {"text": "Calibration observed", "status": "observed", "evidence_ids": ["obs"]}}
    write_json(spec, plan)
    cli("render", *args, "--spec", spec)
    cli("verify", "--case", case, "--out", work / "ranking")
    panels = read_json(work / "ranking" / "model.json")["panels"]
    require([panels[i]["items"][0]["text"] for i in (0, 2, 3)] ==
            ["Calibration", "Coherence 12.5 mV", "Calibration observed"], "Alias content missing")
    query = "Calibration showed coherence: 12.5 mV"
    record = {"source": "notes", "locator": hit["locator"], "excerpt": query}
    for state, missing in (("inferred", "missing"), ("derived", "unverified")):
        plan = {"stages": [{"panel_id": "p1", "metrics": [{"takeaway": "Calibration",
                 "status": state, "reason": "Check scope", "evidence": record}],
                 "caption": [{"text": "Unknown scope", "status": missing}]}]}
        write_json(spec, plan)
        model = json.loads(cli("extract", *args, "--spec", spec))
        panel = model["panels"][0]
        require(panel["items"][0]["status"] == "inference" and
                panel["caption"][0]["status"] == "unverified_or_missing" and
                any(e.get("quote") == raw for e in model["evidence"]), "Wrong classification or excerpt")
    for change in ({"excerpt": query.replace("12.5", "12.6")}, {"excerpt": "Calibration showed coherence: 12"},
                   {"locator": {"line": 3, "end_line": 3}}, {"locator": {"line": 1}},
                   {"source_id": "study"}, {"page": 2}):
        plan["stages"][0]["metrics"][0]["evidence"] = {**record, **change}
        write_json(spec, plan)
        cli("extract", *args, "--spec", spec, expected=1)

    plan = {"sections": [{"panel_id": "p1", "caption": [{"text": "Calibration", "evidence_id": "x"}]}],
            "evidence": [{"evidence_id": "x", "status": "missing", **record}]}
    write_json(spec, plan)
    model = json.loads(cli("extract", *args, "--spec", spec))
    require(model["panels"][0]["caption"][0]["status"] == "unverified_or_missing", "Lost evidence status")
    plan["sections"][0]["caption"][0]["status"] = "verified"
    write_json(spec, plan)
    require("Conflicting evidence" in cli("extract", *args, "--spec", spec, expected=1), "Promoted missing source")

    # Exercise the extracted layer directly so page tests need no PDF utility.
    sys.path.insert(0, str(SKILL / "scripts"))
    from model import Sources, PAGE_BREAK
    store = Sources(work / "pages")
    pages = folder / "pages.txt"
    pages.write_text(f"Calibration\nFirst only 10²\n{PAGE_BREAK}\n{raw}\n", encoding="utf-8")
    store.add("view", pages, "pdf_text", parent_source_id="paper")
    binding = {"source_id": "view", "page": 2, "quote": "Calibration"}
    require(store.locate(binding)["line"] == 4, "Repeated quote selected wrong page")
    for invalid in ({"page": 1, "quote": query}, {"quote": "First only"}, {"page": 1, "quote": "First only 102"}, {"line": 1},
                    {"page": 1, "quote": "First only Calibration"}, {"quote": "Calibration showed coherence: 12.6"}):
        try:
            store.locate({**binding, **invalid})
        except ValueError:
            continue
        raise AssertionError(f"Accepted invalid page or quote {invalid}")
    print("  PASS ranked retrieval, original excerpts, physical windows and Agent aliases")


def main():
    ROOT.mkdir(parents=True, exist_ok=True)
    mode = "stdlib" if sys.flags.no_site else "plain"
    work = Path(tempfile.mkdtemp(prefix=f"{mode}-", dir=ROOT))
    print(f"Illustrative Example · {work}", flush=True)
    base, case = deterministic_scene(work)
    editing_scene(work, base)
    fallback_scene(work)
    granular(work, curated(work, base))
    evidence_scene(work)
    presets(work)
    sentinel_scene(work, base, case)
    print("PASS · all Illustrative Example scenarios")


if __name__ == "__main__":
    main()
