#!/usr/bin/env python3
"""Illustrative Example. Generate all fixtures and all artifacts below /tmp/f01v3_example_test."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import re
import zlib
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
from xml.parsers import expat

ROOT = Path("/tmp/f01v3_example_test")
SKILL = Path(__file__).resolve().parents[1]
CLI = SKILL / "scripts" / "f01.py"
SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)
EXAMPLE = "Illustrative Example"
CORE = {
    "case_id": "string", "status": {"enum": ["success", "partial", "failed"]},
    "sources": {"type": "array", "minItems": 2}, "uncertainty": "array", "change_records": "array",
}


def expect(condition, message):
    if not condition:
        raise AssertionError(message)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def write_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def cli(action, inputs, outputs, *more, want=0, env=None):
    command = [sys.executable, *(["-S"] if sys.flags.no_site else []), str(CLI), action, "--input", str(inputs),
               "--output", str(outputs), *(str(item) for item in more)]
    environment = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", **(env or {})}
    process = subprocess.run(command, capture_output=True, text=True, env=environment, timeout=75)
    expect(process.returncode == want, f"{command!r}: got exit {process.returncode}, expected {want}\n"
                                      f"{process.stdout}{process.stderr}")
    return process.stdout + process.stderr


def workorder(inputs, descriptors, name):
    write(inputs / "case.json", {
        "case_id": name, "title": f"{EXAMPLE} · {name.replace('illustrative-', '').replace('-', ' ').title()}",
        "example_notice": EXAMPLE, "materials": descriptors,
        "output_contract": {
            "direct_fields": {
                **CORE, "schematic_svg": "string", "drawio_path": "string", "pdf_path": "string",
                "schematic_spec_path": "string", "evidence_map": {"type": "array", "minItems": 2},
            },
            "artifacts": [{"field": "schematic_svg"}, {"field": "drawio_path"}, {"field": "pdf_path"}],
        },
    })
    write_text(inputs / "task.md", f"# {EXAMPLE}\n\n"
               "Draw a source-grounded instrument diagram with an editable vector source and a print preview.\n")


def xml_element(root, element_id):
    return next(item for item in root.iter() if item.get("id") == element_id)


def byte_ranges(data, identities):
    parser = expat.ParserCreate()
    stack, ranges = [], {}
    identities = set(identities)

    def start(_name, attrs):
        stack.append((attrs.get("id"), parser.CurrentByteIndex))

    def end(_name):
        identity, begin = stack.pop()
        if identity in identities:
            close = parser.CurrentByteIndex
            if data[close:close + 2] == b"</":
                close = data.index(b">", close) + 1
            ranges[identity] = data[begin:close]

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.Parse(data, True)
    return ranges


def inspect_exports(output):
    report = read(output / "render_report.json")
    pdf = output / "schematic.pdf"
    data = pdf.read_bytes()
    expect(data.startswith(b"%PDF-") and b"/ToUnicode" in data and b"/Type /Page" in data,
           "PDF has retained searchable font maps and pages")
    expect(report["checks"]["font_metrics"]["status"] == "passed", "PDF font metrics check")
    if shutil.which("pdftotext"):
        p = subprocess.run([shutil.which("pdftotext"), "-enc", "UTF-8", str(pdf), "-"],
                           capture_output=True, text=True, check=True, timeout=15)
        expect(EXAMPLE in p.stdout and "\ufffd" not in p.stdout, "PDF can be searched for the actual title")
    if any(shutil.which(tool) for tool in ("pdftoppm", "rsvg-convert", "inkscape", "cairosvg")):
        expect(report["previews"], "a renderer is available for a real PNG")
    for name in report["previews"]:
        raw = (output / name).read_bytes()
        expect(raw[:8] == b"\x89PNG\r\n\x1a\n", "real PNG signature")
        dimensions = struct.unpack(">II", raw[16:24])
        expect(min(dimensions) > 0 and list(dimensions) in report["checks"]["png"]["dimensions_px"],
               "actual raster dimensions agree with report")
    return report


def scenario_one():
    inputs, output = ROOT / "01-input", ROOT / "01-output"
    workorder(inputs, ["instrument.json", "settings.csv", "notes.md", "review.txt"], "illustrative-filter-loop")
    write(inputs / "instrument.json", {
        "example_notice": EXAMPLE,
        "publication": {"publication_type": "engineering_document", "version": "1.0"},
        "groups": [
            {"group_id": "feed", "label": "Feed stage", "color": "#4F7588"},
            {"group_id": "readout", "label": "Readout stage", "color": "#657B59"},
        ],
        "nodes": [
            {"node_id": "reservoir", "label": "Reservoir", "type": "container", "group_id": "feed"},
            {"node_id": "pump", "label": "Metering pump", "type": "component", "group_id": "feed"},
            {"node_id": "filter", "label": "Particle filter", "type": "component", "group_id": "readout"},
            {"node_id": "detector", "label": "Optical detector", "type": "sensor", "group_id": "readout"},
        ],
        "edges": [
            {"edge_id": "feed-pump", "source": "reservoir", "target": "pump", "kind": "sequence"},
            {"edge_id": "pump-filter", "source": "pump", "target": "filter", "kind": "directed"},
            {"edge_id": "filter-detector", "source": "filter", "target": "detector", "kind": "directed"},
        ],
    })
    rows = ("node_id,category,value,unit,color,linestyle,quantity\n"
            "reservoir,Baseline,5,mL,#246C80,solid,volume\n"
            "pump,Baseline,8,mL,#246C80,solid,volume\n"
            "filter,Review,12,mL,#A14D25,dashed,volume\n"
            "detector,Review,15,mL,#A14D25,dashed,volume\n")
    write_text(inputs / "settings.csv", rows)
    write_text(inputs / "notes.md", f"# {EXAMPLE}\n\nVolume values describe the supplied instrument settings.\n")
    write_text(inputs / "review.txt", f"{EXAMPLE}\nThe diagram compares two instrument stages.\n")
    run = cli("run", inputs, output)
    print(run.strip())
    expect("PASS" in cli("verify", inputs, output), "independent stage-1 gate")
    spec = read(output / "schematic_spec.json")
    legend = {item["label"]: (item["color"].lower(), item["linestyle"], set(item["values"]))
              for item in spec["categories"]}
    expect(legend == {
        "Baseline": ("#246c80", "solid", {"5 mL", "8 mL"}),
        "Review": ("#a14d25", "dashed", {"12 mL", "15 mL"}),
    }, f"legend must use the four sourced table values and assignments: {legend}")
    expect({item["node_id"] for item in spec["data_rows"]} == {"reservoir", "pump", "filter", "detector"},
           "all table rows mapped")
    dx = ET.parse(output / "schematic.drawio").getroot()
    cells = {cell.get("id"): cell for cell in dx.iter("mxCell")}
    for edge in spec["edges"]:
        cell = cells["edge-" + edge["edge_id"]]
        expect(cell.get("source") in cells and cell.get("target") in cells, "draw.io attached connectors")
    report = inspect_exports(output)
    expect(read(output / "result.json")["status"] == "success", "normal export")
    png = report["checks"]["png"]
    print(f"  PDF {report['pages'][0]['width_pt']} × {report['pages'][0]['height_pt']} pt;"
          f" PNG {png.get('dimensions_px', [])} at {report['dpi']} DPI")
    return inputs, output


def scenario_two(inputs, baseline):
    revision = ROOT / "02-revision"
    output = ROOT / "02-output"
    observed = revision / "revised_observation.txt"
    quote = "The revised signal trace runs from Optical detector to Particle filter during the readout check."
    write_text(observed, f"{EXAMPLE}\n{quote}\n")
    cli("inspect", inputs, revision, "--material", observed)
    observation_source = next(item["source_id"] for item in read(revision / "input_index.json")["sources"]
                              if item["path"] == str(observed.resolve()))
    write(revision / "edits.json", {"example_notice": EXAMPLE, "edits": [
        {"op": "rename_node", "node_id": "pump", "label": "Volume pump"},
        {"op": "reverse_edge", "edge_id": "filter-detector", "source_id": observation_source,
         "anchor": {"locator": {"line_start": 2, "line_end": 2}, "quote": quote},
         "evidence_status": "observed_fact"},
    ]})
    write_text(revision / "settings-v2.tsv",
               "node_id\tcategory\tvalue\tunit\tcolor\tlinestyle\tquantity\n"
               "reservoir\tBaseline\t5\tmL\t#246C80\tsolid\tvolume\n"
               "pump\tBaseline\t8\tmL\t#246C80\tsolid\tvolume\n"
               "filter\tBaseline\t12\tmL\t#246C80\tsolid\tvolume\n"
               "detector\tReview\t15\tmL\t#A14D25\tdashed\tvolume\n")
    old = (baseline / "schematic.svg").read_bytes()
    original = old.replace(b'id="layer-groups"', b'id="layer-groups" data-review-note="custom SVG attribute"')
    original = original.replace(b'id="node-reservoir"', b'id="node-reservoir" data-lock-note="manual metadata"')
    expect(original != old, "start from an annotated source file")
    (revision / "annotated.svg").write_bytes(original)
    print(cli("edit", inputs, output, "--base", baseline, "--base-svg", revision / "annotated.svg",
              "--edits", revision / "edits.json", "--data", revision / "settings-v2.tsv", "--material", observed).strip())
    expect("PASS" in cli("verify", inputs, output), "independent stage-2 gate")
    diff = read(output / "edit_diff.json")
    original_boxes = read(baseline / "layout.json")["nodes"]
    edited_boxes = read(output / "layout.json")["nodes"]
    for identity in original_boxes:
        expect(all(original_boxes[identity][key] == edited_boxes[identity][key] for key in ("x", "y", "w", "h")),
               f"unchanged node coordinates for {identity}")
    protected = {"layer-background", "layer-groups", "node-reservoir", "edge-feed-pump", "edge-pump-filter"}
    actual = (output / "schematic.svg").read_bytes()
    expect(byte_ranges(original, protected) == byte_ranges(actual, protected), "protected source bytes")
    expect(protected <= set(diff["xml_integrity"]["svg"]["preserved_ids"]), "protected IDs recorded")
    expect(hashlib.sha256(original).hexdigest() == diff["xml_integrity"]["svg"]["baseline_sha256"], "baseline fingerprint")
    current = read(output / "schematic_spec.json")
    first = next(item for item in current["nodes"] if item["node_id"] == "pump")
    arrow = next(item for item in current["edges"] if item["edge_id"] == "filter-detector")
    expect(first["label"] == "Volume pump" and first["source_label"] == "Metering pump", "label revision")
    expect((arrow["source"], arrow["target"]) == ("detector", "filter"), "real directed revision")
    values = {item["label"]: set(item["values"]) for item in current["categories"]}
    expect(values == {"Baseline": {"5 mL", "8 mL", "12 mL"}, "Review": {"15 mL"}}, "changed group-state mapping")
    expect({"rename_node", "reverse_edge", "update_data_row"} <=
           {item["operation"] for item in diff["changes"]}, "structured change records cover all requests")
    print(f"  {len(diff['changes'])} records; {len(diff['retained_node_boxes'])} node boxes retained;"
          f" {len(diff['xml_integrity']['svg']['preserved_ids'])} byte-identical SVG elements")


def scenario_three():
    inputs, output = ROOT / "03-input", ROOT / "03-output"
    workorder(inputs, ["observations.md", "unreported.tsv", "absent-notebook.txt"], "illustrative-unresolved")
    write_text(inputs / "observations.md",
               f"# {EXAMPLE}\n\nValve activates Relay.\nValve inhibits Relay.\n")
    write_text(inputs / "unreported.tsv",
               "label\tquantity\tvalue\tunit\nValve\tconcentration\t5\t\n")
    print(cli("run", inputs, output).strip())
    expect("PASS" in cli("verify", inputs, output), "honest partial passes the contract")
    spec, result = read(output / "schematic_spec.json"), read(output / "result.json")
    expect(result["status"] == "partial", "missing source and contradictions require partial")
    expect(len(spec["edges"]) == 1 and spec["edges"][0]["kind"] == "uncertain"
           and spec["edges"][0]["evidence_status"] == "unverified_or_missing", "no invented causal polarity")
    expect(len({e["anchor"]["quote"] for e in spec["edges"][0]["evidence"]}) == 2, "both conflict anchors")
    row = spec["data_rows"][0]
    expect(str(row.get("value")) == "5" and not row.get("unit"), "no fabricated concentration unit")
    codes = {item.get("code") for item in result["uncertainty"] if isinstance(item, dict)}
    expect("source_file_missing" in codes and "missing_measurement_unit" in codes, f"missing evidence listed: {codes}")
    svg = ET.parse(output / "schematic.svg").getroot()
    uncertain = next(item for item in svg.iter() if item.get("data-kind") == "uncertain")
    expect(not any(item.get("marker-end") for item in uncertain.iter()), "uncertain edge has no directional arrow")


def scenario_four(inputs, baseline):
    mutations = ROOT / "04-negative"

    def change_xml(output, filename, modify):
        path = output / filename
        root = ET.parse(path).getroot()
        modify(root)
        path.write_bytes(ET.tostring(root, encoding="utf-8", xml_declaration=True))

    def node_rect(root, identity):
        return next(item for item in xml_element(root, "node-" + identity) if item.tag.endswith("}rect"))

    def overlap_nodes(root):
        a, b = [node_rect(root, identity) for identity in ("reservoir", "pump")]
        for field in ("x", "y", "width", "height"):
            b.set(field, a.get(field))

    def overlap_text(root):
        node = xml_element(root, "node-pump")
        text = [item for item in node if item.tag.endswith("}text")]
        expect(len(text) >= 2, "test node has editable heading and measurement text")
        for field in ("x", "y"):
            text[1].set(field, text[0].get(field))

    def bad_legend(root):
        entry = next(item for item in root.iter() if item.get("id", "").startswith("legend-category-"))
        next(item for item in entry if item.tag.endswith("}rect")).set("stroke", "#101010")

    def reverse_drawio(root):
        edge = xml_element(root, "edge-filter-detector")
        edge.set("source", edge.get("target"))
        edge.set("target", "node-filter")

    def missing_fields(output, fields):
        result = read(output / "result.json")
        for field in fields:
            del result[field]
        write(output / "result.json", result)

    def bad_result(output, key, value):
        result = read(output / "result.json")
        result[key] = value
        write(output / "result.json", result)

    def bad_values(output):
        path = output / "schematic_spec.json"
        spec = read(path)
        spec["categories"][0]["values"] = []
        write(path, spec)

    cases = [
        ("overlap-nodes", lambda path: change_xml(path, "schematic.svg", overlap_nodes), ("node", "overlap")),
        ("overlap-text", lambda path: change_xml(path, "schematic.svg", overlap_text), ("text", "overlap")),
        ("bad-legend", lambda path: change_xml(path, "schematic.svg", bad_legend), ("legend",)),
        ("wrong-direction", lambda path: change_xml(path, "schematic.drawio", reverse_drawio), ("direction", "source", "endpoint")),
        ("dangling-edge", lambda path: change_xml(path, "schematic.drawio",
                                                 lambda root: xml_element(root, "edge-feed-pump").set("target", "missing")),
         ("dangling", "endpoint")),
        ("missing-case", lambda path: missing_fields(path, ["case_id"]), ("case_id",)),
        ("missing-field", lambda path: missing_fields(path, ["evidence_map"]), ("evidence_map",)),
        ("too-few-items", lambda path: bad_result(path, "evidence_map", []), ("minitems",)),
        ("prohibited-field", lambda path: bad_result(path, "unit" + "_id", "accidental"), ("prohibited field",)),
        ("legend-value-drift", bad_values, ("legend categories or values",)),
    ]
    for name in ("preview.png", "schematic.pdf"):
        def corrupt(output, name=name):
            with (output / name).open("ab") as stream:
                stream.write(b"tampered")
        cases.append(("alter-" + name, corrupt, ("fingerprint",)))
    moved = mutations / "moved"
    shutil.copytree(ROOT / "02-output", moved)
    layout = read(moved / "layout.json")
    layout["nodes"]["pump"]["x"] += 3
    write(moved / "layout.json", layout)
    expect("protected node coordinates" in cli("verify", inputs, moved, want=1), "locked position")
    print("  moved protected node: exit 1")
    for name, mutate, expected in cases:
        output = mutations / name
        shutil.copytree(baseline, output)
        mutate(output)
        message = cli("verify", inputs, output, want=1)
        expect(any(word in message.lower() for word in expected), f"{name} needs a pertinent gate diagnostic: {message}")
        first = message.strip().splitlines()[0]
        print(f"  {name}: exit 1 · {first}")


def no_optional_tools(inputs):
    output = ROOT / "05-no-tools-output"
    env = {"PATH": ""}
    print(cli("run", inputs, output, env=env).strip())
    report = inspect_exports(output)
    png = report["checks"]["png"]
    expect(png["tool"] == "stdlib_svg_png" and png["status"] == "passed", "internal preview")
    for name in ("pdfinfo", "pdftotext"):
        for key in ("checks", "tool_availability"):
            expect(report[key][name]["status"] == "unavailable", "missing checker disclosed")
    for item in (report, read(output / "result.json")):
        expect(item["status"] == "success" and not item["uncertainty"], "honest internal success")
    for name, fp in report["artifacts"].items():
        data = (output / name).read_bytes()
        expect(fp == {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}, "artifact fingerprint")
    pixels(output)
    cli("verify", inputs, output, env=env)
    print("  empty PATH verified", png)
    broken = ROOT / "05-broken-bin"
    broken.mkdir(exist_ok=True)
    for method in ("pdftoppm", "rsvg-convert", "inkscape", "cairosvg"):
        tool = broken / method
        write_text(tool, "#!/bin/sh\nexit 3\n")
        tool.chmod(0o700)
    retry = ROOT / "05-retry"
    cli("run", inputs, retry, env={"PATH": str(broken)})
    check = read(retry / "render_report.json")["checks"]["png"]
    expect(check["tool"] == "stdlib_svg_png" and len(check["attempt_failures"]) == 4,
           "failed tools fall through in order")
    expect((retry / "preview.png").read_bytes() == (output / "preview.png").read_bytes(),
           "identical stdlib rerender")
    print("  four failed renderers fell through to the identical RGB image")


def pixels(output):
    raw = (output / "preview.png").read_bytes()
    expect(raw[24:26] == bytes([8, 2]), "24-bit RGB")
    w, h = struct.unpack(">II", raw[16:24])
    pos, compressed = 8, bytearray()
    while pos < len(raw):
        length, kind = struct.unpack_from(">I4s", raw, pos)
        end = pos+8+length
        expect(zlib.crc32(raw[pos+4:end]) == struct.unpack_from(">I", raw, end)[0], "chunk checksum")
        if kind == b"IDAT":
            compressed.extend(raw[pos+8:end])
        pos = end+4
    rows = zlib.decompress(compressed)
    expect(kind == b"IEND" and len(rows) == h*(w*3+1) and len(set(rows)) > 10, "colored scanlines")
    return rows


def evidence_tests():
    inputs, output = ROOT / "06-input", ROOT / "06-output"
    workorder(inputs, ["paper.txt", "measure.csv"], "illustrative-curation")
    write_text(inputs / "paper.txt", "Valve    activates    Relay！\n" +
               ("Noise may activate Relay. During the calibration the source activates Valve.\n" * 300))
    write_text(inputs / "measure.csv", "node_id,category,value,unit,quantity\nValve,Test,35,mL,volume\n")
    def locate(query):
        match = json.loads(cli("locate", inputs, output, "--query", query))["matches"][0]
        return dict(source_id=match["source_id"], anchor=match["anchor"], evidence_status="observed_fact")
    proof = locate("Valve activates Relay!")
    proof["anchor"]["quote"] = "Valve activates Relay!"
    model = dict(mode="replace", nodes=[dict(node_id=n, label=n, **proof) for n in ("Valve", "Relay")],
                 edges=[dict(edge_id="link", source="Valve", target="Relay", kind="activation", **proof)],
                 data_rows=[dict(node_id="Valve", category="Test", value=35, unit="mL", quantity="volume",
                                 **locate("Valve,Test"))])
    path = ROOT / "06-output" / "review.json"
    write(path, model)
    print(cli("run", inputs, output, "--curated", path).strip())
    result = read(output / "result.json")
    expect(result["status"] == "success" and len(result["nodes"]) == 2 and
           result["legend"][0]["values"] == ["35 mL"], "replace avoids noisy prose")
    good = read(path)
    conflicting = dict(good, edges=good["edges"] + [
        dict(edge_id="counter", source="Valve", target="Relay", kind="inhibition", **proof)])
    conflict_source = ROOT / "06-invalid" / "counter.txt"
    write_text(conflict_source, "Valve inhibits Relay.\nValve,Test,35,,volume\n")
    match = json.loads(cli("locate", inputs, output, "--query", "inhibits", "--material", conflict_source))["matches"][0]
    conflicting["edges"][1].update(source_id=match["source_id"], anchor=match["anchor"])
    conflicting["data_rows"][0].pop("unit")
    conflicting["data_rows"][0].update(source_id=match["source_id"], anchor={
        "locator": {"line_start": 2, "line_end": 2}, "quote": "Valve,Test,35,,volume"})
    write(path, conflicting)
    partial = ROOT / "06-partial"
    cli("run", inputs, partial, "--curated", path, "--material", conflict_source)
    unresolved = read(partial / "result.json")
    expect(unresolved["status"] == "partial" and unresolved["edges"][0]["kind"] == "uncertain"
           and len(unresolved["edges"][0]["evidence"]) == 2
           and any(x["code"] == "missing_measurement_unit" for x in unresolved["uncertainty"]),
           "replace retains conflicts and missing unit")
    del model["mode"]
    write(path, model)
    cli("run", inputs, output, "--curated", path, "--curated-only")
    expect(read(output / "result.json")["status"] == "success", "CLI replacement")
    if shutil.which("pdftotext"):
        hit = json.loads(cli("locate", inputs, output, "--material", output / "schematic.pdf",
                             "--query", "Illustrative Example"))["matches"]
        page_hit = next(m for m in hit if m["page"])
        expect(page_hit["page"] == 1, "real PDF page anchor")
        pdf = output / "schematic.pdf"
        for page in (1, 2, None):
            anchor = page_hit["anchor"]
            if page:
                anchor["locator"]["page"] = page
            else:
                anchor["locator"].pop("page")
            write(path, dict(mode="replace", nodes=[dict(node_id="X", label="Illustrative Example",
                  source_id=page_hit["source_id"], anchor=anchor, evidence_status="observed_fact")]))
            cli("extract", inputs, ROOT / "06-invalid", "--material", pdf, "--curated", path)
            expect(bool(read(ROOT / "06-invalid/schematic_spec.json")["nodes"]) == (page == 1), "strict page")
    model["nodes"][0]["anchor"]["locator"].update(line_start=2, line_end=2)
    model["data_rows"][0].update(value=5, unit="kg")
    model["data_rows"][0]["anchor"]["excerpt"] = "5 kg"
    write(path, model)
    cli("extract", inputs, ROOT / "06-invalid", "--curated", path, "--curated-only")
    codes = {x["code"] for x in read(ROOT / "06-invalid/schematic_spec.json")["uncertainty"]}
    expect({"curated_anchor_unverified", "curated_value_unverified"} <= codes, "wrong line and forged value")
    model["data_rows"][0]["value"] = 35
    write(path, model)
    cli("extract", inputs, ROOT / "06-invalid", "--curated", path, "--curated-only")
    expect("curated_unit_unverified" in str(read(ROOT / "06-invalid/schematic_spec.json")), "forged unit")
    write_text(inputs / "paper.txt", "changed\n")
    expect("fingerprint mismatch" in cli("verify", inputs, output, want=1), "source tampering")
    write_text(inputs / "paper.txt", "Valve    activates    Relay！\n" +
               ("Noise may activate Relay. During the calibration the source activates Valve.\n" * 300))


def templates():
    guide = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    model, ops = map(json.loads, re.findall(r"```json\n(.*?)\n```", guide, re.S))
    sample = guide.split("```text\n")[1].split("```")[0]
    inputs, baseline, edited = ROOT / "07-input", ROOT / "07-output", ROOT / "07-edit"
    workorder(inputs, ["sample.txt"], "illustrative-template")
    write_text(inputs / "sample.txt", sample)
    curated, edits = ROOT / "07-model.json", ROOT / "07-ops.json"
    write(curated, model)
    write(edits, ops)
    print(cli("run", inputs, baseline, "--curated", curated, env={"PATH": ""}).strip())
    base = read(baseline / "schematic_spec.json")
    expect(len(base["edges"]) == 8 and base["edges"][0]["kind"] == "activation", "eight anchored kinds")
    expect({x["code"] for x in base["uncertainty"]} == {"unverified_graph_evidence"}, "only stated doubt")
    table = ROOT / "07-update.tsv"
    write_text(table, "node_id\tcategory\tvalue\tunit\tquantity\nA\tBaseline\t7\tmL\tvolume\n")
    print(cli("edit", inputs, edited, "--base", baseline, "--edits", edits, "--data", table).strip())
    spec = read(edited / "schematic_spec.json")
    expect(spec["edges"][0]["kind"] == "inhibition" and spec["nodes"][1]["label"] == "B (review)"
           and spec["categories"][0]["values"] == ["7 mL"], "linked model and table edits")
    edge = xml_element(ET.parse(edited / "schematic.svg").getroot(), "edge-e1")
    expect("marker-bar" in edge[0].get("marker-end", ""), "real T-bar")
    old, new = [read(path / "layout.json")["nodes"] for path in (baseline, edited)]
    expect(len(new) == len(old)+1 and all(new[n][k] == old[n][k] for n in old for k in "xywh"), "locked geometry")
    protected = {"node-C", "node-D", "edge-e3"}
    a, b = [byte_ranges((path / "schematic.svg").read_bytes(), protected) for path in (baseline, edited)]
    expect(set(a) == protected and a == b, "unmodified XML")
    extra = ROOT / "07-more.json"
    write(extra, {"edits": [
        dict(op="update_node", node_id="A", value=9, unit="mL"),
        dict(op="rename_group", group_id="mod", label="Reviewed"),
        dict(op="recolor_group", group_id="mod", color="#123456"),
        dict(op="update_category", category_id="Baseline", label="Initial", color="#AABBCC", linestyle="dotted"),
        dict(op="add_edge", edge_id="temp", source="A", target="J"),
        dict(op="remove_edge", edge_id="temp"), dict(op="remove_node", node_id="J")]})
    print(cli("edit", inputs, ROOT / "07-more", "--base", edited, "--edits", extra).strip())
    expect(read(ROOT / "07-more/result.json")["legend"][0]["values"] == ["9 mL"], "updated mapping")
    return edits


def starter(edits):
    inputs, output = ROOT / "08-input", ROOT / "08-output"
    write(inputs / "case.json", {"case_id": "illustrative-starter", "output_contract":
          {"direct_fields": {**CORE, "svg_path": "string", "pdf_path": "string", "preview_png": "string"}}})
    write_text(inputs / "task.md", EXAMPLE)
    svg = inputs / "starter.svg"
    write_text(svg, """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 360 180">
<!-- Illustrative Example -->
<rect id="frame" x="4" y="4" width="352" height="172" rx="8" stroke="#246C80" fill="#fff"/>
<text id="caption" x="25" y="30">Original</text>
<circle id="sample" cx="55" cy="85" r="28" fill="#111"/>
<g id='keep'   data-note="α &amp; β">
 <ellipse cx="200" cy="82" rx="40" ry="20" fill="#38a"/>
 <path d="M20 125 Q80 80 140 125 C170 145 220 150 320 105" stroke="#952" stroke-width="3" fill="none"/>
 <polygon points="265,45 300,45 285,85" fill="#924"/>
</g>
<line id="obsolete" x1="30" y1="40" x2="120" y2="40" stroke="#444"/>
</svg>""")
    index = json.loads(cli("inspect", inputs, output))
    expect(any(s["role"] == "starter_svg" for s in index["sources"]), "starter indexed")
    for command in ("patch-svg", "edit"):
        print(cli(command, inputs, output, "--base-svg", svg, "--edits", edits, env={"PATH": ""}).strip())
        cli("verify", inputs, output)
        diff = read(output / "edit_diff.json")
        expect("keep" in diff["preserved_ids"] and set(diff["changed_ids"]) == {"caption", "frame", "sample"}
               and diff["removed_ids"] == ["obsolete"], "external source byte ranges")
        expect((output / "edit_base.svg").read_bytes() == svg.read_bytes(), "external original")
        expect(b"Updated sample" in (output / "schematic.svg").read_bytes(), "real text replacement")
        rgb = pixels(output)
        for color in ("246C80", "3388AA", "995522", "992244"):
            expect(bytes.fromhex(color) in rgb, "actual shape colors")
    subprocess.run([sys.executable, "-S", str(CLI), "patch-svg", "--base-svg", str(svg),
                    "--edits", str(edits), "--output", str(ROOT / "08-alone")], check=True, env={**os.environ, "PATH": ""})


def ranked_evidence_tests():
    sys.path.insert(0, str(CLI.parent))
    import material
    inputs, output = ROOT / "09-input", ROOT / "09-output"
    workorder(inputs, ["study.txt"], "illustrative-ranking")
    fragment = "Ｒｅｌａｙ inhibits trans-\nporter at ３５ mL under cal\u00adibration"
    write_text(inputs / "study.txt", "Relay alone\n" * 120 + fragment + "\n")
    hits = json.loads(cli("locate", inputs, output, "--query", "calibration Relay transporter"))["matches"]
    best = hits[0]
    expect(len(hits) == 100 and best["excerpt"] == fragment and
           best["locator"] == {"line_start": 121, "line_end": 122}, "global joint ranking and raw span")
    doc = material.Document(inputs / "study.txt", "test", "", 0, "material", pages=["Relay", fragment])
    quote = "Relay inhibits transporter at 35 mL under calibration"
    def matches(text, start=1, end=2, page=2):
        return material.anchor_matches(doc, material.line_anchor(text, start, end, page))
    expect(matches(quote), "NFKC and discretionary hyphens")
    expect(not any((matches(quote, page=1, end=1), matches(quote, end=1), matches(quote, start=2),
                    matches(quote.replace("35", "36")), matches("5 mL"), matches("\u00ad"))), "strict page and line scope")
    write_text(inputs / "values.json", '{"a":"３５ mL","b":"36 mL"}')
    doc = material.read_document(inputs / "values.json")
    anchor = {"locator": {"json_pointer": "/a"}, "quote": '"35 mL"'}
    expect(material.anchor_matches(doc, anchor), "whole normalized JSON span")
    expect(not material.anchor_matches(doc, dict(anchor, locator={"json_pointer": "/b"})) and
           not material.anchor_matches(doc, dict(anchor, quote="35")), "wrong or partial JSON span")

    path = ROOT / "09-model.json"
    ref = dict(id="p", source=best["source_id"], locator=best["locator"], excerpt=best["excerpt"], status="verified")
    model = dict(mode="replace", evidence=[ref], clusters=[dict(id="g", label="Calibration", evidence_id="p")],
                 blocks=[dict(id="R", label="Relay", group_id="g", evidence_id="p")],
                 modules=[dict(id="T", label="Transporter", group_id="g", evidence_id="p")],
                 arrows=[dict(id="rt", source="R", target="T", kind="inhibition", evidence_id="p")],
                 annotations=[dict(id="a", text="35 mL", evidence_id="p")],
                 callouts=[dict(id="b", text="Calibration note", evidence=dict(
                     source=best["source_id"], anchor=dict(locator=best["locator"], excerpt=quote),
                     status="derived", reasoning="Condition in study"))])
    write(path, model)
    cli("run", inputs, output, "--curated", path, env={"PATH": ""})
    cli("verify", inputs, output, env={"PATH": ""})
    spec = read(output / "schematic_spec.json")
    nodes = {n["node_id"]: n for n in spec["nodes"]}
    expect(set(nodes) == {"R", "T", "a", "b"} and nodes["a"]["label"] == "35 mL"
           and nodes["b"]["evidence_status"] == "inference" and nodes["R"]["group_id"] == "g"
           and not spec["categories"], "curated aliases and status isolation")
    edge = spec["edges"][0]
    expect((edge["source"], edge["target"], edge["source_id"]) == ("R", "T", best["source_id"]),
           "edge endpoints distinct from provenance")
    flat = {key: best[key] for key in ("source_id", "locator", "excerpt")}
    write(path, dict(mode="replace", nodes=[dict(id=n, **flat) for n in ("R", "T")],
                     links=[dict(id="rt", source="R", target="T", kind="inhibition", **flat)]))
    cli("extract", inputs, ROOT / "09-more", "--curated", path)
    linked = read(ROOT / "09-more/schematic_spec.json")["edges"][0]
    expect(linked["anchor"] == best["anchor"] and linked["source"] == "R", "flat locate round trip")
    for state, expected in (("observed", "observed_fact"), ("fact", "observed_fact"),
                            ("inferred", "inference"), ("missing", "unverified_or_missing"),
                            ("unverified", "unverified_or_missing")):
        expect(material.curated_proof({"status": state})["evidence_status"] == expected, state)
    for state in ("inferred", "invalid"):
        ref["status"] = state
        write(path, model)
        cli("extract", inputs, ROOT / "09-invalid", "--curated", path, want=1)
    print("PASS ranked locate, scoped anchors and curated aliases")


def main():
    ROOT.mkdir(parents=True, exist_ok=True)
    if ROOT.is_symlink() or ROOT.resolve() != ROOT.parent.resolve() / ROOT.name:
        raise ValueError("Expected dedicated example directory")
    for path in ROOT.iterdir():
        if re.fullmatch(r"0[1-9]-(input|output|revision|negative|no-tools-output|broken-bin|retry|partial|invalid|edit|more|alone)", path.name):
            if path.is_symlink():
                raise ValueError("Unexpected link")
            if path.is_dir():
                shutil.rmtree(path)
    print(f"{EXAMPLE} · F01 v3.0 · {ROOT}")
    first = scenario_one()
    scenario_two(*first)
    scenario_three()
    scenario_four(*first)
    no_optional_tools(first[0])
    evidence_tests()
    starter(templates())
    ranked_evidence_tests()
    print("All illustrative checks passed.")


if __name__ == "__main__":
    main()
