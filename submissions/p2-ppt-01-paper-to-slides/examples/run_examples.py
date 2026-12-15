#!/usr/bin/env python3
"""Illustrative Example. Generate local fixtures and exercise the real CLI."""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from preview_pdf import PDF, inspect_pdf
from raster import png_pixels
from ooxml_engine import create_template  # noqa: E402

BASE = Path("/tmp/p01_example_test")
NS = {"p": "http://schemas.openxmlformats.org/presentationml/2006/main",
      "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
      "pr": "http://schemas.openxmlformats.org/package/2006/relationships"}
RESULT_FIELDS = {
    "case_id": {"type": "string"}, "status": {"enum": ["success", "partial"]},
    "sources": {"type": "array", "minItems": 4},
    "uncertainty": {"type": "array"},
    "change_records": {"type": "array", "minItems": 1},
    "editable_pptx": {"type": "string"},
    "slide_plan": {"type": "string"},
    "evidence_map": {"type": "array", "minItems": 6},
    "render_report": {"type": "object", "required": ["status"]},
}
PAPER = """# Windowed smoothing for noisy temperature sensors

Illustrative Example research material for exercising a presentation pipeline.

## Introduction
Single-sample spikes disrupt temperature monitoring in the laboratory.
The research question is whether local smoothing can improve spike classification.

## Methods
The proposed method applies a three-sample median to consecutive readings.
Figure 1 is a schematic of the windowed smoothing workflow.
![Figure 1. Windowed smoothing workflow schematic](figure1.png)

## Results
Table 1 reports an accuracy of {accuracy}% for the proposed method on the laboratory replay.
The replay used the same classification threshold for the proposed method and the baseline.
The baseline is an unsmoothed comparison within this experiment.

## Limitations
The replay used only one bench sensor; field performance remains unverified.
Sensor drift and missing observations were outside the evaluation.

## Conclusion
Windowed smoothing improves spike classification in this laboratory replay.
Field trials are needed to test transfer across different sensor models.
"""


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_png(path):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xffffffff)

    w, h = 160, 96
    rows = bytearray()
    for y in range(h):
        rows.append(0)
        for x in range(w):
            band = 24 <= y < 72 and any(left <= x < left + 32 for left in (12, 64, 116))
            arrow = 44 <= y < 50 and (44 <= x < 64 or 96 <= x < 116)
            rows.extend((28, 113, 130) if band or arrow else (241, 246, 249))
    path.write_bytes(b"\x89PNG\r\n\x1a\n"
                     + chunk(b"IHDR", struct.pack(">2I5B", w, h, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def make_case(folder, *, template=False, conflicting=False):
    input_dir = folder / "input"
    input_dir.mkdir(parents=True)
    materials = [{"path": "paper.md", "role": "paper", "source_id": "paper"},
                 {"path": "table1.csv", "role": "data", "label": "Table 1", "source_id": "table-1"},
                 {"path": "figure1.png", "role": "figure", "label": "Figure 1", "source_id": "figure-1"}]
    if template:
        create_template(input_dir / "lab-template.pptx", accent="A64C28", footer="Illustrative Lab · Sensor Series", font="Arial")
        materials.append({"path": "lab-template.pptx", "role": "template", "source_id": "lab-template"})
    schema = {"type": "object", "properties": RESULT_FIELDS, "required": list(RESULT_FIELDS),
              "additionalProperties": not template}
    write_json(input_dir / "case.json", {
        "case_id": folder.name, "kind": "Illustrative Example",
        "constraints": {"slide_count": 6, "duration_seconds": 300, "audience": "Graduate lab group", "language": "en"},
        "materials": materials, "output_contract": schema,
    })
    tasks = ["# Illustrative Example", "", "Deliver exactly 6 slides in five minutes for a graduate lab group.",
             "Use English. Preserve original figure and table numbering and identify limitations."]
    if template:
        tasks.append("Use the provided template lab-template.pptx.")
    (input_dir / "task.md").write_text("\n".join(tasks) + "\n", encoding="utf-8")
    (input_dir / "paper.md").write_text(PAPER.format(accuracy=82 if conflicting else 85), encoding="utf-8")
    (input_dir / "table1.csv").write_text("Method,Accuracy (%)\nProposed,85\nUnsmoothed baseline,78\n", encoding="utf-8")
    if not conflicting:
        write_png(input_dir / "figure1.png")


def cli(folder, command, expected=0, *, retain=None, extra=(), empty=False):
    arguments = [sys.executable, "-S", str(SCRIPTS / "p01.py"), command,
                 "--input-dir", str(folder / "input"), "--work-dir", str(folder / "work"),
                 "--output-dir", str(folder / "output"), *extra]
    start = time.monotonic()
    cp = subprocess.run(arguments, capture_output=True, text=True, timeout=150,
                        env={"PATH": "", "PYTHONDONTWRITEBYTECODE": "1"} if empty else dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    elapsed = time.monotonic() - start
    name = retain or command
    (folder / f"{name}.log").write_text(
        f"command={arguments!r}\nexit={cp.returncode} elapsed={elapsed:.3f}s\n" + cp.stdout + cp.stderr,
        encoding="utf-8")
    if cp.returncode != expected:
        raise AssertionError(f"{folder.name} / {name} returned {cp.returncode}, expected {expected}\n{cp.stdout}{cp.stderr}")
    return cp.stdout + cp.stderr, elapsed


def deck_facts(path, fixture=None):
    with zipfile.ZipFile(path) as package:
        names = package.namelist()
        assert package.testzip() is None
        pages = sorted(name for name in names if re.fullmatch(r"ppt/slides/slide\d+\.xml", name))
        notes = sorted(name for name in names if re.fullmatch(r"ppt/notesSlides/notesSlide\d+\.xml", name))
        tables = 0
        pictures = 0
        for page in pages:
            slide = ET.fromstring(package.read(page))
            tables += len(slide.findall(".//a:tbl", NS))
            pictures += len(slide.findall(".//p:pic", NS))
            relationship = f"ppt/slides/_rels/{Path(page).name}.rels"
            links = ET.fromstring(package.read(relationship))
            assert sum(link.attrib["Type"].endswith("/slideLayout") for link in links) == 1
            assert sum(link.attrib["Type"].endswith("/notesSlide") for link in links) == 1
        assert len(pages) == len(notes) == 6
        assert tables >= 1 and pictures >= 1
        if fixture:
            with zipfile.ZipFile(fixture) as template:
                inherited = [name for name in template.namelist()
                             if re.match(r"ppt/(?:slideMasters|slideLayouts|theme)/", name)]
                assert inherited
                assert all(package.read(name) == template.read(name) for name in inherited)
                layer = b"".join(package.read(name) for name in inherited)
                assert b"A64C28" in layer and b"Illustrative Lab" in layer
        return len(pages), len(notes), tables, pictures


def check_clean(folder, template=False):
    _, total = cli(folder, "run")
    _, check = cli(folder, "verify")
    out = folder / "output"
    result = read_json(out / "result.json")
    plan = read_json(out / "slide_plan.json")
    report = read_json(folder / "work" / "verify_report.json")
    assert not report["errors"]
    assert sum(slide["seconds"] for slide in plan["slides"]) == 300
    assert len(plan["slides"]) == 6 and len({slide["title"] for slide in plan["slides"]}) == 6
    assert all(slide["evidence_ids"] for slide in plan["slides"])
    assert result["evidence_map"] and not any(
        item["status"] == "unverified_or_missing" for item in result["evidence_map"])
    render = result["render_report"]
    if render["status"] == "success":
        assert result["status"] == "success", result["uncertainty"]
        assert (out / render["pdf"]).read_bytes().startswith(b"%PDF-")
        assert len(render["previews"]) == 6
        assert all((out / png).read_bytes().startswith(b"\x89PNG\r\n\x1a\n") for png in render["previews"])
    else:
        assert result["status"] == "partial" and result["uncertainty"]
        assert not (out / "presentation.pdf").exists() or render.get("pdf")
    facts = deck_facts(out / "presentation.pptx", folder / "input" / "lab-template.pptx" if template else None)
    print(f"PASS {folder.name} status={result['status']} render={render['status']} "
          f"slides={facts[0]} notes={facts[1]} native_tables={facts[2]} pictures={facts[3]} "
          f"evidence={len(result['evidence_map'])} run={total:.3f}s verify={check:.3f}s")
    return result


def check_conflict(folder):
    cli(folder, "run")
    cli(folder, "verify")
    out = folder / "output"
    result = read_json(out / "result.json")
    missing = [item for item in result["evidence_map"] if item["status"] == "unverified_or_missing"]
    assert result["status"] == "partial" and missing
    uncertainty = json.dumps(result["uncertainty"], ensure_ascii=False).lower()
    assert re.search(r"conflict|differ|冲突|不一致", uncertainty), uncertainty
    assert re.search(r"figure\s*1|figure1\.png", uncertainty), uncertainty
    with zipfile.ZipFile(out / "presentation.pptx") as package:
        rendered_claims = b"".join(package.read(name) for name in package.namelist()
                                  if re.fullmatch(r"ppt/slides/slide\d+\.xml", name))
    assert not re.search(rb"\b(?:82|85)\s*%", rendered_claims)
    print(f"PASS {folder.name} status=partial unresolved_evidence={len(missing)} conflicts=reported")


def check_negative(folder, clean):
    shutil.copytree(clean / "input", folder / "input")
    shutil.copytree(clean / "output", folder / "output")
    folder.joinpath("work").mkdir()
    out = folder / "output"
    original = read_json(out / "result.json")
    broken = copy.deepcopy(original)
    del broken["change_records"]
    write_json(out / "result.json", broken)
    message, _ = cli(folder, "verify", expected=1, retain="missing-field")
    assert "change_records" in message
    write_json(out / "result.json", original)

    broken = copy.deepcopy(original)
    fact = next(row for row in broken["evidence_map"] if "85%" in row.get("excerpt", ""))
    fact["excerpt"] = fact["excerpt"].replace("85%", "95%")
    write_json(out / "result.json", broken)
    message, _ = cli(folder, "verify", expected=1, retain="changed-excerpt")
    assert "Exported excerpt" in message
    write_json(out / "result.json", original)

    deck = out / "presentation.pptx"
    altered = out / "mutated.pptx"
    with zipfile.ZipFile(deck) as source, zipfile.ZipFile(altered, "w", zipfile.ZIP_DEFLATED) as target:
        modified = False
        for name in source.namelist():
            data = source.read(name)
            if name == "ppt/slides/slide1.xml":
                xml = ET.fromstring(data)
                for shape in xml.findall(".//p:sp", NS):
                    text = shape.find(".//a:t", NS)
                    if text is not None:
                        text.text = "One academic title " * 350
                        modified = True
                        break
                data = ET.tostring(xml, encoding="utf-8", xml_declaration=True)
            target.writestr(name, data)
    assert modified
    altered.replace(deck)
    digest = hashlib.sha256(deck.read_bytes()).hexdigest()
    receipt = read_json(out / "build_report.json")
    receipt.update(sha256=digest, bytes=deck.stat().st_size)
    write_json(out / "build_report.json", receipt)
    if isinstance(original.get("presentation"), dict):
        original["presentation"].update(sha256=digest, bytes=deck.stat().st_size)
    render = read_json(out / "render_report.json")
    if render.get("status") == "unavailable":
        # There is no derived preview in this fixture. Isolate text capacity from receipt revision checks.
        render.update(pptx_sha256=digest, presentation_sha256=digest)
        write_json(out / "render_report.json", render)
        original["render_report"] = render
    write_json(out / "result.json", original)
    message, _ = cli(folder, "verify", expected=1, retain="overflow")
    assert re.search(r"overflow|capacity|bounds|overflowing", message, re.I), message
    print(f"PASS {folder.name} missing-field=exit1 overflow=exit1")


def check_offline(folder):
    make_case(folder, template=True)
    cli(folder, "run", empty=True)
    cli(folder, "verify", empty=True)
    out = folder / "output"
    render = read_json(out / "render_report.json")
    assert render["engine"] == "stdlib_ooxml_pdf+stdlib_png"
    assert render["status"] == read_json(out / "result.json")["status"] == "success", render
    assert render["engine_notes"] and not render["uncertainty"]
    pdf = out / "presentation.pdf"
    assert len(inspect_pdf(pdf)) == 6
    images = sorted((out / "previews").glob("slide-*.png"))
    assert [p.name for p in images] == [f"slide-{i:03}.png" for i in range(1, 7)]
    for path in images:
        data = path.read_bytes()
        assert data.startswith(b"\x89PNG\r\n\x1a\n")
        w, h, pixels = png_pixels(data)
        assert w > 0 and h > 0 and pixels != pixels[:4]*(w*h)
    # Keep the header valid and replace one PNG with another valid page.
    for path, replacement in ((pdf, pdf.read_bytes().replace(b"%PDF-1.4", b"%PDF-1.5")),
                              (images[0], images[1].read_bytes())):
        original = path.read_bytes()
        path.write_bytes(replacement)
        message, _ = cli(folder, "verify", expected=1, empty=True, retain=path.name)
        assert "checksum" in message, message
        path.write_bytes(original)
    print("PASS empty PATH success PDF=6 PNG=6 PDF/PNG checksum tampering=exit1")


def check_review(folder):
    root = folder / "input"
    root.mkdir(parents=True)
    write_json(root / "case.json", {
        "case_id": "illustrative-review", "constraints": {"slide_count": 1, "duration_seconds": 30},
        "materials": [{"source_id": "paper", "path": "paper.md"}, {"source_id": "appendix", "path": "sample.pdf"}],
        "output_contract": {"audience": "string"}})
    (root / "task.md").write_text("Illustrative Example for a Graduate lab group.", encoding="utf-8")
    (root / "paper.md").write_text(PAPER.format(accuracy=85), encoding="utf-8")
    (root / "data.csv").write_text('Group,Condition\n"Lab, A",replay\n', encoding="utf-8")
    (root / "data.tsv").write_text("Mode\tSetting\nLab\tMedian filter\n", encoding="utf-8")
    (root / "readings.txt").write_text("  Calibration  \n", encoding="utf-8")
    write_json(root / "details.json", {"sensor": "thermometer"})
    pdf = PDF()
    font = pdf.add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for drawing in (b"(Illustrative Example) Tj", b"(Results) Tj 0 -15 Td [(Figure ) -20 <32> ( replay)] TJ"):
        stream = pdf.stream(zlib.compress(b"BT /F 12 Tf 50 200 Td " + drawing + b" ET"), "/Filter /FlateDecode")
        pdf.pages.append(pdf.add(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 320 240] "
                                 f"/Resources << /Font << /F {font} 0 R >> >> /Contents {stream} 0 R >>"))
    pdf.save(root / "sample.pdf")
    skill = (SCRIPTS.parent / "SKILL.md").read_text(encoding="utf-8")
    plan, fields = map(json.loads, re.findall(r"```json\n(.*?)\n```", skill, re.S))
    for query, source, locator, quote in (
            ("median", "paper", "line 10", plan["evidence_map"][0]["quote"]),
            ("figure", "appendix", "p. 2, line 2", "Figure 2 replay"),
            ("Illustrative", "appendix", "p. 1, line 1", "Illustrative Example"),
            ("Median filter", None, "row 2", "Lab\tMedian filter"),
            ("calibration", None, "line 1", "  Calibration  "),
            ("thermometer", None, "line 2", '  "sensor": "thermometer"'),
            ("Lab, A", None, "row 2", '"Lab, A",replay')):
        args = ["--query", query, "--limit", "1"]
        if source:
            args.extend(["--source", source])
        value, _ = cli(folder, "locate", extra=args, empty=True)
        hit, = json.loads(value)
        assert hit["locator"] == locator and hit["quote"] == quote, hit
        if source:
            assert hit["source_id"] == source
            assert hit["path"] == ("paper.md" if source == "paper" else "sample.pdf")
    assert not (folder / "output").exists() and not (folder / "work").exists()
    reviewed, custom = folder / "reviewed_plan.json", folder / "result_fields.json"
    write_json(reviewed, plan)
    write_json(custom, fields)
    cli(folder, "build", extra=["--plan-file", str(reviewed), "--result-fields", str(custom)], empty=True)
    cli(folder, "render", empty=True)
    cli(folder, "verify", empty=True)
    result = read_json(folder / "output/result.json")
    assert result["audience"] == fields["audience"]
    assert len(inspect_pdf(folder / "output/presentation.pdf")) == 1
    assert (folder / "output/previews/slide-001.png").is_file()
    print("PASS locate MD/PDF/CSV/TSV/TXT/JSON and SKILL.md JSON build/render/verify", result["status"])


def check_v3(folder, clean):
    from p01_ingest import inventory_inputs
    from p01_planner import normalize_plan

    automatic = read_json(clean / "output/slide_plan.json")
    assert normalize_plan(copy.deepcopy(automatic), inventory_inputs(clean / "input")) == automatic
    output = folder / "output"
    plan = read_json(output / "slide_plan.json")
    slide, row = plan["slides"][0], plan["evidence_map"][0]
    paper = folder / "input/paper.md"
    with paper.open("a", encoding="utf-8") as handle:
        handle.write("\nAccuracy is discussed here.\n\nThe base-\nline accu\u00adracy was ８５％.\n")
    result = output / "result.json"
    before = result.read_bytes(), result.stat().st_mtime_ns
    value, _ = cli(folder, "locate", extra=["--query", "accuracy baseline 85%", "--limit", "1"], empty=True)
    hit, = json.loads(value)
    assert hit["excerpt"] == "The base-\nline accu\u00adracy was ８５％." and hit["source_id"] == "paper", hit
    assert (result.read_bytes(), result.stat().st_mtime_ns) == before
    slide["slide_id"] = row["slide_id"] = "slide 1"
    slide.update(title="基线准确率为 85%", claim="基线准确率为 85%", bullets=["比较时需核对实验条件"],
                 notes="先说明基线的含义，再请听众注意实验条件。追问时回到原文核对比较口径。")
    slide["points"] = [slide["title"]] + slide.pop("bullets")
    slide["duration_seconds"] = str(slide.pop("seconds")) + "s"
    slide["speaker_notes"] = slide.pop("notes")
    row.clear()
    row.update(slide_id="slide 1", id="e1", source="paper", location=hit["locator"],
               text="The baseline accuracy was 85%.", status="verified")
    reviewed = folder / "v3.json"
    args = ["--plan", str(reviewed)]
    write_json(reviewed, plan)
    cli(folder, "run", extra=args, empty=True)
    cli(folder, "verify", empty=True)
    saved = read_json(output / "slide_plan.json")
    page, evidence = saved["slides"][0], saved["evidence_map"][0]
    assert page["slide_id"] == evidence["slide_id"] == "slide-1"
    assert page["seconds"] == 30 and page["notes"] == slide["speaker_notes"]
    assert page["bullets"] == slide["points"][1:] and evidence["status"] == "observed_fact"
    assert evidence["excerpt"] == row["text"] and evidence["source_id"] == "paper"
    inv = inventory_inputs(folder / "input")
    direct = copy.deepcopy(plan)
    direct["evidence_map"][0].update(hit)
    normalize_plan(direct, inv)
    assert direct["evidence_map"][0]["excerpt"] == hit["excerpt"]
    for state, expected in (("observed", "observed_fact"), ("fact", "observed_fact"),
                            ("inferred", "inference"), ("derived", "inference"),
                            ("missing", "unverified_or_missing"), ("unverified", "unverified_or_missing")):
        edited = copy.deepcopy(plan)
        item, ref = edited["slides"][0], edited["evidence_map"][0]
        item["body"] = "\n".join(item.pop("points"))
        item["duration_seconds"] = 30.0
        ref["source_locator"] = ref.pop("location")
        ref["status"] = state
        normalize_plan(edited, inv)
        assert item["seconds"] == 30 and item["bullets"] == page["bullets"] and ref["status"] == expected
    row["text"] = row["text"].replace("85%", "95%")
    write_json(reviewed, plan)
    assert "excerpt does not match" in cli(folder, "build", expected=1, extra=args, empty=True)[0]
    row.pop("location")
    row.update(source="appendix", page=2, text="Figure 2 replay")
    write_json(reviewed, plan)
    cli(folder, "build", extra=args, empty=True)
    for location in (1, "p. 2, line 1", "p. 2, lines 1–99"):
        row["page"] = location
        write_json(reviewed, plan)
        assert "excerpt does not match" in cli(folder, "build", expected=1, extra=args, empty=True)[0]
    print("PASS aliases, title deduplication, ranked locate, immutable result, wrong page/line and changed value")


def check_priority(folder):
    make_case(folder)
    paper = folder / "input/paper.md"
    comparison = "Accuracy rose from 70% to 85% versus the baseline."
    boundary = "We tested only one sensor type."
    paper.write_text(PAPER.format(accuracy=85).replace("## Results", "## Results\n" + comparison)
                     .replace("## Limitations", "## Limitations\nA broader evaluation is desirable.\n" + boundary),
                     encoding="utf-8")
    cli(folder, "plan", empty=True)
    slides = read_json(folder / "output/slide_plan.json")["slides"]
    claims = {page["role"]: page["claim"] for page in slides}
    assert claims["results"] == comparison and claims["limits"] == boundary, claims
    assert all(page["title"] not in page["bullets"] for page in slides)
    print("PASS automatic baseline comparison, scope and title checks")


def main():
    BASE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="run-", dir=BASE) as temporary:
        run_examples(Path(temporary))


def run_examples(folder):
    print(f"Illustrative Example · {folder}", flush=True)
    clean = folder / "01-from-scratch"
    template = folder / "02-template"
    conflict = folder / "03-missing-conflict"
    for path, options in ((clean, {}), (template, {"template": True}), (conflict, {"conflicting": True})):
        make_case(path, **options)
    check_clean(clean)
    check_clean(template, template=True)
    check_conflict(conflict)
    check_negative(folder / "04-negative-gates", clean)
    print("PASS all four Illustrative Example scenarios")
    check_offline(folder / "05-offline")
    check_review(folder / "06-review")
    check_v3(folder / "06-review", clean)
    check_priority(folder / "07-priority")


if __name__ == "__main__":
    main()
