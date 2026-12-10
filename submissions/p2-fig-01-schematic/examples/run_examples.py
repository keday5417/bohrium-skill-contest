#!/usr/bin/env python3
"""Illustrative Example. Generate all fixtures and all artifacts below /tmp/f01_example_test."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
from xml.parsers import expat

ROOT = Path("/tmp/f01_example_test")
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
    command = [sys.executable, "-S", str(CLI), action, "--input", str(inputs),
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
    for name, mutate, expected in cases:
        output = mutations / name
        shutil.copytree(baseline, output)
        mutate(output)
        message = cli("verify", inputs, output, want=1)
        expect(any(word in message.lower() for word in expected), f"{name} needs a pertinent gate diagnostic: {message}")
        first = message.strip().splitlines()[0]
        print(f"  {name}: exit 1 · {first}")


def no_optional_tools(inputs):
    empty_path = ROOT / "05-no-tools-bin"
    empty_path.mkdir()
    output = ROOT / "05-no-tools-output"
    environment = {"PATH": str(empty_path)}
    cli("run", inputs, output, env=environment)
    report = read(output / "render_report.json")
    expect(report["previews"] == [] and report["uncertainty"], "missing tools are disclosed")
    expect((output / "schematic.pdf").read_bytes().startswith(b"%PDF-"), "standard-library PDF still ships")
    result = read(output / "result.json")
    expect(result["status"] == "partial" and result["uncertainty"], "no-tools result identifies skipped checks")
    expect("PASS" in cli("verify", inputs, output, env=environment), "no-tools mode verifies")
    print("  No-tools run: PDF present, PNG unavailable, independent verify exit 0")


def main():
    ROOT.mkdir(parents=True, exist_ok=True)
    if ROOT.is_symlink() or ROOT.resolve() != ROOT.parent.resolve() / ROOT.name:
        raise ValueError("The examples root must resolve to the dedicated /tmp directory")
    owned = [name for name in (
        "01-input", "01-output", "02-revision", "02-output", "03-input", "03-output",
        "04-negative", "05-no-tools-bin", "05-no-tools-output",
    )]
    for name in owned:
        path = ROOT / name
        if path.is_symlink():
            raise ValueError(f"Example path unexpectedly links elsewhere: {name}")
        if path.is_dir():
            shutil.rmtree(path)
    print(f"{EXAMPLE} · F01 · {ROOT}")
    first = scenario_one()
    scenario_two(*first)
    scenario_three()
    scenario_four(*first)
    no_optional_tools(first[0])
    print("All four illustrative scenarios and the no-tools run passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
