#!/usr/bin/env python3
"""Illustrative Example: build, edit, roll back and test actual P03 artifacts."""

import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
from xml.etree import ElementTree as ET
import zipfile
import zlib


CLI = Path(__file__).resolve().parents[1] / "scripts" / "p03.py"
BASE = Path("/tmp/p03v3_example_test")
EXAMPLE = "Illustrative Example"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
TASK = """# Illustrative Example

Prepare an academic briefing about the calibration control. Keep the exact reported precision.
Explain why the comparison is informative and where the result applies.
"""
SECTIONS = (
    ("problem", "Reference drift complicates comparison across benches.",
     "Compare the calibrated and uncalibrated measurement paths.",
     "Open with why a stable reference matters to the measurement. Explain the paired comparison before showing the setup."),
    ("method", "The same reference drives both measurement paths.",
     "The fixture is held constant.", "Walk through the signal path first, then point out how the fixture acts as a control.",
     ),
    ("discussion", "The fixture limits interpretation across instruments.",
     "The ambient regime was held fixed.", "Explain which condition was controlled and what a transfer study would need to change."),
    ("result", "Calibrated reference variation is 0.00740 V.",
     "The comparison value is 0.01230 V.", "Read the comparison categories left to right. Separate the observed variation from drift attribution."),
    ("conclusion", "The observed reduction is specific to the tested fixture.",
     "The supplied material does not establish cross-instrument transfer.", "Close by returning to the matched comparison. Discuss the boundary before any transfer claim."),
)
RESULT_CONTRACT = {
    "type": "object",
    "required": ["case_id", "status", "sources", "uncertainty", "change_records", "presentation_path",
                 "slide_plan", "evidence_map", "render_report", "workflow_label"],
    "properties": {
        "case_id": {"type": "string", "minLength": 1},
        "status": {"enum": ["success", "partial", "failed"]},
        "sources": {"type": "array", "minItems": 1},
        "uncertainty": {"type": "array"},
        "change_records": {"type": "array", "minItems": 1},
        "presentation_path": {"type": "string", "minLength": 1},
        "slide_plan": {"type": "array", "minItems": 1},
        "evidence_map": {"type": "array", "minItems": 1},
        "render_report": {"type": "object", "required": ["status", "uncertainty"]},
        "workflow_label": {"const": EXAMPLE},
    },
}


def require(condition, reason):
    if not condition:
        raise AssertionError(reason)


def put(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def get(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def settings(scene, files, *, mode, count):
    source, output, work = (scene / name for name in ("input", "output", "work"))
    for folder in (source, output, work):
        folder.mkdir(parents=True)
    (source / "task.md").write_text(TASK, encoding="utf-8")
    (source / "paper.md").write_text(
        "# Illustrative Example\n\n" + "\n\n".join(f"## {role.title()}\n{title}\n{body}"
            for role, title, body, _ in SECTIONS)
        + "\n\n## Reviewer note\nThe comparison fixture is held constant. Matched fixture evidence supports the reported variation.\n",
        encoding="utf-8")
    put(source / "case.json", {
        "case_id": f"illustrative-{scene.name}", "mode": mode,
        "constraints": {"slide_count": count, "duration_seconds": 300, "language": "en-US",
                        "audience": "Academic committee"},
        "materials": [{"source_id": "paper", "path": "paper.md", "role": "paper",
                       "publication_type": "illustrative_manuscript", "version": "1"}, *files],
        "output_contract": RESULT_CONTRACT, "result_fields": {"workflow_label": EXAMPLE},
    })
    return source, output, work


def call(scene, command, *params, status=0, offline=False):
    source, work, output = (scene / name for name in ("input", "work", "output"))
    args = [sys.executable, *(["-S"] if sys.flags.no_site else []), str(CLI), command, "--input-dir", str(source),
            "--work-dir", str(work), "--output-dir", str(output), *map(str, params)]
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    if offline:
        env["PATH"] = ""
    result = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", env=env, timeout=160)
    with (scene / "commands.log").open("a", encoding="utf-8") as log:
        log.write(('PATH="" ' if offline else "") + f"$ {' '.join(args)}\nexit={result.returncode}\n{result.stdout}{result.stderr}\n")
    require(result.returncode == status,
            f"{scene.name} {command}: expected {status}, got {result.returncode}\n{result.stdout}{result.stderr}")
    return result


def part_contents(path):
    with zipfile.ZipFile(path) as archive:
        require(archive.testzip() is None, f"ZIP integrity failed for {path}")
        return {name: archive.read(name) for name in archive.namelist()}


def visual(kind, name, source_id, label, caption, units):
    return {"element_id": name, "kind": kind, "source": {"source_id": source_id, "locator": "entire source exhibit"},
            "label": label, "caption": caption, "unit": units}


def proof(role, text):
    return {"evidence_id": f"paper-{role}", "source_id": "paper", "locator": f"{role.title()} section",
            "status": "observed_fact", "quote": text}


def authored_slides():
    return [{"slide_id": "p-" + role, "role": role, "title": title, "bullets": [body],
             "notes": notes, "evidence": [proof(role, f"{title} {body}")], "visuals": []}
            for role, title, body, notes in SECTIONS]


def verify_report(scene):
    report = get(scene / "work" / "verify_report.json")
    return report


def check_output(scene, status="success"):
    out = scene / "output"
    result = get(out / "result.json")
    report = get(out / "render_report.json")
    require(verify_report(scene)["passed"] and result["status"] == status, str(result["uncertainty"]))
    require(report == result["render_report"] and report["status"] == "complete", str(report))
    require(report["page_count"] == len(report["pngs"]) == result["slide_count"], "preview count")
    require((out / report["pdf"]).read_bytes().startswith(b"%PDF-"), "missing PDF")
    for page in report["pngs"]:
        data = (out / page).read_bytes()
        require(data.startswith(b"\x89PNG") and min(struct.unpack(">II", data[16:24])) >= 540, "invalid preview")
    require(all(row["evidence"] for row in result["evidence_map"]), "empty evidence mapping")
    if result["mode"] == "edit":
        diff = get(out / "slide_diff.json")
        original, final = part_contents(scene / "input/starter.pptx"), part_contents(out / "presentation.pptx")
        require(diff["change_records"] == result["change_records"], "missing edit")
        require({r["part"] for r in diff["slides"]} == set(diff["original_order"] + diff["final_order"]), "page coverage")
        require(all(original[k] == final[k] for k in diff["protected_part_sha256"]), "protected XML changed")
        require(any(row["element_changes"] for row in diff["slides"]), "missing element diff")
    print(f"   {scene.name} {status}, verify=0, {report['backend']}, {report['page_count']} PDF pages + PNGs")
    return result


def run_generation(scene):
    data_files = [
        {"source_id": "calibration", "path": "calibration.csv", "role": "data"},
        {"source_id": "controls", "path": "controls.tsv", "role": "data"},
    ]
    source, out, work = settings(scene, data_files, mode="generate", count=5)
    (source / "calibration.csv").write_text("Condition,Variation\nUncalibrated,0.01230\nCalibrated,0.00740\n",
                                             encoding="utf-8")
    (source / "controls.tsv").write_text("Path\tVariation (V)\nControl\t0.01230\n", encoding="utf-8")
    slides = authored_slides()
    slides[1]["visuals"] = [visual("table", "controls-data", "controls", "Table A", "Control measurements", "V")]
    slides[3]["visuals"] = [visual("chart", "reference-chart", "calibration", "Figure A", "Measured reference variation", "V")]
    plan = work / "reviewed-plan.json"
    put(plan, {"illustrative": EXAMPLE, "mode": "generate", "slides": slides})
    call(scene, "inspect")
    call(scene, "plan", "--plan-file", plan)
    call(scene, "run", "--plan-file", plan)
    call(scene, "verify")
    result = check_output(scene)
    require(result["slide_count"] == 5, "generation lost pages")
    require(sum(page["duration_seconds"] for page in result["slide_plan"]) == 300, "per-slide pacing lost the case total")
    parts = part_contents(out / "presentation.pptx")
    require(any(b"<a:tbl>" in data for name, data in parts.items() if "/slides/" in name), "native table missing")
    charts = [data for name, data in parts.items() if name.startswith("ppt/charts/") and name.endswith(".xml") and "/_rels/" not in name]
    books = [data for name, data in parts.items() if name.endswith(".xlsx")]
    require(len(charts) == len(books) == 1 and b"0.00740" in charts[0] and b"0.01230" in charts[0],
            "chart precision or native workbook missing")
    require(len([n for n in parts if n.startswith("ppt/notesSlides/") and n.endswith(".xml")]) == 5,
            "speaker notes incomplete")
    require(all(record["text"] for record in result["speaker_notes"]), "speaker notes text is missing")
    print(f"1. Generated {result['slide_count']} editable pages, 1 native table, 1 native chart, 1 XLSX, 5 notes; render {result['render_report']['status']}.")
    return out / "presentation.pptx"


def run_edit(scene, start):
    files = [{"source_id": "starting-file", "path": "starter.pptx", "role": "starting_deck"},
             {"source_id": "updated-data", "path": "update.csv", "role": "data"}]
    source, out, work = settings(scene, files, mode="edit", count=6)
    shutil.copyfile(start, source / "starter.pptx")
    (source / "update.csv").write_text("Condition,Variation\nUncalibrated,0.01231\nCalibrated,0.00742\n",
                                       encoding="utf-8")
    call(scene, "inspect")
    deck = get(work / "inventory.json")["decks"]["starter"]
    chart = next(shape for shape in deck["slides"][3]["elements"] if shape["kind"] == "chart")
    inserted = {"slide_id": "p-review-question", "role": "discussion",
                "title": "Transfer remains an open question",
                "bullets": ["The fixture limits interpretation across instruments."],
                "notes": "Use this page to discuss what a transfer study would need to change.",
                "evidence": [proof("discussion", "The fixture limits interpretation across instruments.")]}
    operations = [
        {"edit_id": "compress-02", "op": "compress", "slide_number": 2, "bullets": ["Fixture held constant."],
         "reason": "Compress procedural detail for oral delivery", "source": "paper.md, Method section"},
        {"edit_id": "insert-review", "op": "insert", "position": 5, "slide": inserted,
         "reason": "Give applicability a dedicated page", "source": "paper.md, Discussion section"},
        {"edit_id": "reviewer-04", "op": "rewrite", "slide_number": 4, "audience": "Review panel",
         "title": "Matched fixture evidence supports the reported variation.",
         "bullets": ["The revised values are 0.01231 V and 0.00742 V."],
         "evidence": [{"source_id": "updated-data", "locator": "CSV rows 2–3",
                       "quote": "Uncalibrated,0.01231 Calibrated,0.00742"}],
         "reason": "Lead with evidence relevant to the review panel",
         "source": "paper.md, Reviewer note"},
        {"edit_id": "chart-04", "op": "update_chart", "slide_number": 4, "selector": {"shape_id": chart["shape_id"]},
         "visual": visual("chart", "reference-chart", "updated-data", "Figure A", "Matched fixture reference variation", "V"),
         "reason": "Update the chart from the released source table", "source": "update.csv, all rows"},
    ]
    metadata = [{"slide_number": i, "role": slide["role"], "evidence": slide["evidence"]}
                for i, slide in enumerate(authored_slides(), 1)]
    plan = work / "reviewed-plan.json"
    put(plan, {"illustrative": EXAMPLE, "mode": "edit", "edits": operations, "slide_metadata": metadata})
    call(scene, "run", "--plan-file", plan)
    call(scene, "diff")
    call(scene, "verify")
    result, diff = check_output(scene), get(out / "slide_diff.json")
    require(result["slide_count"] == 6, "requested extra slide was not added")
    require(result["change_records"] == diff["change_records"] and len(result["change_records"]) == 4,
            "operation-level Diff diverges from change records")
    require(all(item.get("source") and item.get("reason") for item in result["change_records"]), "change provenance missing")
    original, revised = part_contents(source / "starter.pptx"), part_contents(out / "presentation.pptx")
    protected = [deck["slides"][i - 1]["part"] for i in (1, 3, 5)]
    protected.extend(name for name in original if name.startswith(("ppt/slideMasters/", "ppt/slideLayouts/", "ppt/theme/")))
    require(all(original[name] == revised[name] for name in protected), "protected authored slides or design were changed")
    for i in (2, 4):
        name = deck["slides"][i - 1]["part"]
        require(original[name] != revised[name], f"selected original slide {i} was not changed")
    active = next(page for page in result["slides"] if page["slide_id"] == deck["slides"][3]["slide_id"])
    active_chart = next(shape for shape in active["elements"] if shape["kind"] == "chart")
    chart_part = next(rel["part"] for rel in active_chart["relationships"] if rel["kind"] == "chart")
    require(b"0.01231" in revised[chart_part] and b"0.00742" in revised[chart_part], "active chart values were not updated")
    restore = call(scene, "rollback")
    restored = Path(json.loads(restore.stdout)["restored_path"])
    require(restored.read_bytes() == (source / "starter.pptx").read_bytes(), "restored ZIP is not byte-identical")
    print(f"2. Scoped edit 5→6 pages, 4 changes, {len(protected)} protected parts; active chart 0.01231/0.00742; rollback {sha(restored.read_bytes())[:16]}.")
    return out / "presentation.pptx", deck


def run_second_round(scene, prior):
    source, out, work = settings(scene, [
        {"source_id": "starting-file", "path": "starter.pptx", "role": "starting_deck"},
        {"source_id": "second-table", "path": "second.tsv", "role": "data"},
    ], mode="edit", count=5)
    shutil.copyfile(prior, source / "starter.pptx")
    (source / "second.tsv").write_text("Path\tVariation (V)\nControl\t0.01231\n", encoding="utf-8")
    call(scene, "inspect")
    original = get(work / "inventory.json")["decks"]["starter"]
    table = next(shape for shape in original["slides"][1]["elements"] if shape["kind"] == "table")
    operations = [
        {"edit_id": "move-review", "op": "move", "slide_id": "p-review-question", "position": 1,
         "reason": "Move the open question to the requested position", "source": "task.md, committee revision"},
        {"edit_id": "delete-conclusion", "op": "delete", "slide_number": 6,
         "reason": "Hold the second round to the requested slide count", "source": "case.json, slide_count"},
        {"edit_id": "translate-method", "op": "translate", "slide_id": "p-method", "language": "zh-CN",
         "title": "两个测量通道采用相同参考", "bullets": ["两个工况使用同一夹具。"],
         "reason": "Translate for the briefing audience", "source": "paper.md, Method section",
         "evidence": [proof("method", "The same reference drives both measurement paths. The fixture is held constant.")]},
        {"edit_id": "table-method", "op": "update_table", "slide_id": "p-method",
         "selector": {"shape_id": table["shape_id"]},
         "visual": visual("table", "controls-data", "second-table", "Table A", "New control measurement", "V"),
         "reason": "Apply the latest released control table", "source": "second.tsv, all rows"},
    ]
    edited = work / "round-two.json"
    put(edited, {"illustrative": EXAMPLE, "mode": "edit", "edits": operations})
    call(scene, "edit", "--plan-file", edited)
    require(get(out / "result.json")["render_report"]["status"] == "pending", "staged edit should await rendering")
    call(scene, "render")
    call(scene, "verify")
    result = check_output(scene)
    require(result["slide_count"] == 5 and result["slides"][0]["slide_id"] == "p-review-question",
            "move + baseline-index deletion did not preserve revision order")
    method = next(page for page in result["slides"] if page["slide_id"] == "p-method")
    require(method["title"] == "两个测量通道采用相同参考" and any(
        shape.get("rows", [])[-1:] == [["Control", "0.01231"]] for shape in method["elements"]),
        "translated title or exact native table update missing")
    restore = out / "round-one-restored.pptx"
    call(scene, "rollback", "--destination", restore)
    require(restore.read_bytes() == prior.read_bytes(), "second round rollback did not recover round one")
    print(f"   Round two moved/deleted by baseline identity, translated a page and updated a table; restored round one {sha(restore.read_bytes())[:16]}.")


def png(path, width, height):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))
    # An illustrative raster exhibit with no source numeric table or inferred curve.
    pixels = bytes((16, 84, 94)) * width
    rows = b"".join(b"\x00" + (pixels if y % 13 < 10 else bytes((233, 237, 239)) * width) for y in range(height))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def run_bitmaps(scene):
    files = [{"source_id": "raster", "path": "drawing.png", "role": "figure"},
             {"source_id": "missing", "path": "missing.png", "role": "figure"}]
    source, out, work = settings(scene, files, mode="generate", count=1)
    png(source / "drawing.png", 160, 73)
    slide = authored_slides()[0]
    slide["visuals"] = [visual("image", "figure-a", "raster", "Figure A", "Original raster exhibit", "not applicable"),
                        {**visual("image", "figure-b", "missing", "Figure B", "Caption recovered for the missing fixture picture",
                                  "not applicable"), "path": "missing.png"}]
    plan = work / "reviewed-plan.json"
    put(plan, {"illustrative": EXAMPLE, "slides": [slide]})
    call(scene, "run", "--plan-file", plan)
    call(scene, "verify")
    result = check_output(scene, "partial")
    require(result["status"] == "partial", "missing image must keep run partial")
    outcomes = result["slides"][0]["visuals"]
    image = next(v for v in outcomes if v.get("shape_id"))
    missing = next(v for v in outcomes if v["element_id"] == "figure-b")
    original = (source / "drawing.png").read_bytes()
    parts = part_contents(out / "presentation.pptx")
    require(sha(original) == image["source_sha256"] and original in parts.values(), "embedded raster differs from source")
    x, y, width, height = image["container_emu"]
    scale = min(width / 160, height / 73)
    fitted = (round(160 * scale), round(73 * scale))
    require(tuple(image["bbox_emu"][2:]) == fitted, "bitmap exact contain ratio failed")
    require(missing["status"] == "unverified_or_missing" and not missing.get("shape_id"), "missing image drew a placeholder")
    require("Caption recovered" in result["speaker_notes"][0]["text"], "full original missing-asset caption was lost")
    require(not any(name.startswith("ppt/charts/") for name in parts), "raster-only evidence generated an invented chart")
    print(f"3. Raster 160×73 → {fitted[0]}×{fitted[1]} EMU, exact original bytes; one missing figure, partial, zero chart parts.")


    path = out / "presentation.pptx"
    original = path.read_bytes()
    def stretch(data):
        root = ET.fromstring(data)
        ext = root.find(".//{*}pic/{*}spPr/{*}xfrm/{*}ext")
        ext.set("cx", str(int(ext.get("cx")) // 2))
        return ET.tostring(root)
    try:
        change_part(path, result["slides"][0]["part"], stretch)
        call(scene, "verify", status=1)
        errors = verify_report(scene)["errors"]
        require(any("not fitted proportionally" in error for error in errors), str(errors))
        put(work / "sentinel-stretch.json", errors)
    finally:
        path.write_bytes(original)
    call(scene, "verify")


def run_offline(scene, generated):
    files = [{"source_id": "calibration", "path": "calibration.csv", "role": "data",
              "chart_type": "column", "unit": "V", "label": "Figure A", "caption": "Reference variation"},
             {"source_id": "controls", "path": "controls.tsv", "role": "data",
              "unit": "V", "label": "Table A", "caption": "Control measurements"}]
    source, out, work = settings(scene, files, mode="generate", count=5)
    for item in files:
        shutil.copyfile(generated.parent.parent / "input" / item["path"], source / item["path"])
    paper = source / "paper.md"
    text = paper.read_text(encoding="utf-8").replace("fixture is held constant.", "fixture is held constant (Table A).")
    paper.write_text(text.replace("0.01230 V.", "0.01230 V (Figure A)."), encoding="utf-8")
    call(scene, "run", offline=True)
    call(scene, "verify", offline=True)
    result = check_output(scene)
    report = result["render_report"]
    require(report["backend"] == "stdlib_pptx_pdf+stdlib_png" and not any(report["tools"].values()), "external dependency")
    require([page["role"] for page in result["slides"]] == ["problem", "method", "result", "discussion", "conclusion"],
            "automatic sequencing")
    require([v["kind"] for page in result["slides"] for v in page["visuals"]] == ["table", "chart"], "automatic exhibits")
    pages = (out / report["text"]).read_text(encoding="utf-8").split("\f")
    require("0.01230" in pages[1] and pages[2].count("0.00740") >= 2 and "Uncalibrated" in pages[2],
            "rendered table or chart labels lost precision")
    require(len({sha((out / path).read_bytes()) for path in report["pngs"]}) == 5, "duplicate previews")


def change_part(path, target, mutate):
    parts = part_contents(path)
    parts[target] = mutate(parts[target])
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in sorted(parts.items()):
            archive.writestr(name, data)


def run_sentinels(positive, edited, deck):
    edited_scene = edited.parent.parent
    master = next(name for name in part_contents(edited) if name.startswith("ppt/slideMasters/") and name.endswith(".xml"))
    original = edited.read_bytes()
    try:
        change_part(edited, master, lambda data: data + b"\n<!-- changed protected XML -->")
        call(edited_scene, "verify", status=1)
        master_errors = verify_report(edited_scene)["errors"]
        require(any("master" in error.lower() and ("protect" in error.lower() or "design" in error.lower())
                    for error in master_errors), f"master sentinel failed on unrelated gate: {master_errors}")
        put(edited_scene / "work" / "sentinel-master.json", master_errors)
    finally:
        edited.write_bytes(original)
    scene = positive.parent.parent
    original = positive.read_bytes()
    part = deck["slides"][3]["part"]
    try:
        def rounded(data):
            require(b"0.00740 V" in data, "rounding sentinel could not locate its source digit")
            return data.replace(b"0.00740 V", b"0.0074 V")
        change_part(positive, part, rounded)
        call(scene, "verify", status=1)
        errors = verify_report(scene)["errors"]
        require(any("numeric lexemes" in error for error in errors), f"numeric gate did not catch rounded layout text: {errors}")
        put(scene / "work" / "sentinel-numeric.json", errors)
    finally:
        positive.write_bytes(original)
    try:
        def overflow(data):
            root = ET.fromstring(data)
            element = root.find(".//{" + A + "}t")
            require(element is not None, "overflow sentinel found no text shape")
            element.text = "Intentionally oversized text inside the original shape. " * 100
            return ET.tostring(root, encoding="utf-8", xml_declaration=True)
        change_part(positive, part, overflow)
        call(scene, "verify", status=1)
        errors = verify_report(scene)["errors"]
        require(any("overflow" in error.lower() for error in errors), f"EMU capacity gate did not fire: {errors}")
        put(scene / "work" / "sentinel-overflow.json", errors)
    finally:
        positive.write_bytes(original)
    result_path = positive.parent / "result.json"
    honest = result_path.read_bytes()
    try:
        incomplete = get(result_path)
        incomplete.pop("workflow_label")
        put(result_path, incomplete)
        call(scene, "verify", status=1)
        errors = verify_report(scene)["errors"]
        require(any("workflow_label" in error for error in errors), f"contract gate did not report its missing field: {errors}")
        put(scene / "work" / "sentinel-contract.json", errors)
    finally:
        result_path.write_bytes(honest)
    call(scene, "verify")
    call(edited_scene, "verify")
    print("4. Five independent sentinels returned 1 for protected master, precision, image stretch, overflow and missing required contract field.")


def run_group(scene, generated):
    source, out, work = settings(scene, [
        {"path": "starter.pptx", "source_id": "prior", "role": "starting_deck"}], mode="edit", count=5)
    starter = source / "starter.pptx"
    shutil.copyfile(generated, starter)
    part = get(generated.parent / "result.json")["slides"][0]["part"]
    p = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
    a = "{" + A + "}"

    def grouped(data):
        root = ET.fromstring(data)
        tree = root.find(".//" + p + "spTree")
        shape = next(item for item in tree.findall(p + "sp") if "Compare the" in "".join(item.itertext()))
        tree.remove(shape)
        para = shape.find(p + "txBody/" + a + "p")
        run = para.find(a + "r")
        text = run.find(a + "t")
        rest = text.text[5:]
        text.text = text.text[:5]
        second = ET.fromstring(ET.tostring(run))
        second.find(a + "t").text = rest
        second.find(a + "rPr").set("i", "1")
        para.insert(list(para).index(run)+1, second)
        group = ET.SubElement(tree, p + "grpSp")
        nv = ET.SubElement(group, p + "nvGrpSpPr")
        ET.SubElement(nv, p + "cNvPr", id="900", name="Briefing")
        ET.SubElement(nv, p + "cNvGrpSpPr")
        ET.SubElement(nv, p + "nvPr")
        xf = ET.SubElement(ET.SubElement(group, p + "grpSpPr"), a + "xfrm")
        for key in ("off", "ext", "chOff", "chExt"):
            tag = "off" if key.lower().endswith("off") else "ext"
            ET.SubElement(xf, a + key, shape.find(p + "spPr/" + a + "xfrm/" + a + tag).attrib)
        group.append(shape)
        return ET.tostring(root, encoding="utf-8", xml_declaration=True)

    change_part(starter, part, grouped)
    call(scene, "inspect")
    elements = get(work / "inventory.json")["decks"]["starter"]["slides"][0]["elements"]
    target = next(el for el in elements if any("Compare the" in t for t in el["paragraphs"]))
    plan = work / "edit-plan.json"
    put(plan, {"mode": "edit", "edits": [{"edit_id": "group", "op": "replace_text", "slide_number": 1,
        "selector": {"shape_id": target["shape_id"]}, "old_text": "Compare the", "new_text": "Contrast the",
        "reason": "Clarify the oral cue", "source": "paper.md, Problem section"}]})
    call(scene, "run", "--plan-file", plan)
    call(scene, "verify")
    result = check_output(scene)
    require("Contrast the" in " ".join(result["slides"][0]["bullets"]), "grouped run replacement")
    require(b'i="1"' in part_contents(out / "presentation.pptx")[part], "second run lost style")


def run_raster_only(scene):
    source, out, work = settings(scene, [{"source_id": "raw", "path": "drawing.png", "role": "figure",
        "visual_kind": "chart", "caption": "Original comparison", "unit": "V", "label": "Figure A"}],
        mode="generate", count=1)
    png(source / "drawing.png", 160, 73)
    (source / "paper.md").write_text("## Results\nFigure A compares the two paths.", encoding="utf-8")
    call(scene, "run", offline=True)
    call(scene, "verify", offline=True)
    result = check_output(scene, "partial")
    require(any(item["code"] == "raster_only" for item in result["uncertainty"]), "raster-only gap missing")
    parts = part_contents(out / "presentation.pptx")
    require((source / "drawing.png").read_bytes() in parts.values() and not any(
        name.startswith("ppt/charts/") for name in parts), "reconstructed unavailable data")


def run_locate(scene, generated):
    sys.path.insert(0, str(CLI.parent))
    from planning import prepared_evidence
    files = ["rows.csv", "values.json", "notes.docx"]
    if shutil.which("pdftotext"):
        files.append("slides.pdf")
    source, out, work = settings(scene, files, mode="generate", count=1)
    (source / "rows.csv").write_text("Sample,Reading\nControl,0.00740\n", encoding="utf-8")
    put(source / "values.json", {"list": ["Ｃｏｎｔｒｏｌ", "other"]})
    with zipfile.ZipFile(source / "notes.docx", "w") as archive:
        archive.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                         '<w:body><w:p/><w:p><w:r><w:t>con</w:t><w:t>trol</w:t></w:r></w:p></w:body></w:document>')
    with (source / "paper.md").open("a", encoding="utf-8") as handle:
        handle.write("Cali-\nbration： benchmark\n" + "context " * 90 + "late phrase\n")
    saved = out / "result.json"
    put(saved, {"example": EXAMPLE})
    before = saved.read_bytes(), saved.stat().st_mtime_ns
    if "slides.pdf" in files:
        shutil.copyfile(generated.with_suffix(".pdf"), source / "slides.pdf")
        pdf = json.loads(call(scene, "locate", "--source", "slides", "--query", "drift").stdout)
        require(pdf["hits"][0]["locator"] == "PDF p. 1", "physical PDF page")
    result = json.loads(call(scene, "locate", "--query", "Control", "--limit", 1, offline=True).stdout)
    require(result["case_id"] == "illustrative-05-locate" and result["query"] == "Control"
            and result["hit_count"] >= 3 and len(result["hits"]) == 1
            and result["hits"][0]["locator"] == "CSV row 2", "locate ranking or limit")
    for query in ("calibration: benchmark", "late phrase"):
        match = json.loads(call(scene, "locate", "--query", query, "--source", "paper", offline=True).stdout)
        require(match["hit_count"] == 1 and query.split()[-1] in match["hits"][0]["excerpt"], "normalized locate")
    hits = []
    for name, query, location in (("notes", "CONTROL", "DOCX paragraph 2"), ("values", "control", "JSON #/list/0"),
                                  ("paper", "DRIFT", "line 4"), ("rows", "0.00740", "CSV row 2")):
        data = json.loads(call(scene, "locate", "--source", name, "--query", query, offline=True).stdout)
        hit = data["hits"][0]
        require(hit["source_id"] == name and hit["locator"] == location
                and hit["excerpt"] and Path(hit["path"]).is_file(), name)
        hits.append(hit)
    require((saved.read_bytes(), saved.stat().st_mtime_ns) == before, "locate changed result")
    plan = work / "aliases.json"
    slide = {"slide_id": "  trial  ", "role": "result", "title": "Control", "duration_seconds": "45s",
             "evidence": [*hits, {"source": "paper", "id": "trial-e1", "location": "line 4",
                                  "text": SECTIONS[0][1], "status": "verified"}]}
    put(plan, {"slides": [slide], "constraints": {"duration_seconds": 45.0}})
    call(scene, "plan", "--plan-file", plan, offline=True)
    planned = get(work / "plan.json")
    page = planned["slides"][0]
    require(page["slide_id"] == "trial" and page["duration_seconds"] == 45
            and type(planned["constraints"]["duration_seconds"]) is int
            and all(item["status"] == "observed_fact" for item in page["evidence"])
            and len({item["evidence_id"] for item in page["evidence"]}) == 5, "alias plan or hit reuse")
    for hit in hits:
        hit["locator"] = {"notes": "DOCX paragraph 1", "values": "JSON #/list/1",
                          "paper": "line 5", "rows": "CSV row 1"}[hit["source_id"]]
    put(plan, {"slides": [slide]})
    call(scene, "plan", "--plan-file", plan, offline=True)
    require(all(item["status"] == "unverified_or_missing" for item in
                get(work / "plan.json")["slides"][0]["evidence"][:4]), "wrong evidence position accepted")

    # Extracted PDF text fixture keeps page breaks even without a PDF utility.
    doc = "First page only\f“Cali-\nbration”： con\u00adtrol — 0.00740 V．\fLast page only"
    pdf = {"source_id": "study", "path": "study.pdf", "kind": "research"}
    proof_data = {"id": "measurement", "source": "study", "page": 2, "status": "observed",
                  "text": '"Calibration": control - 0.00740 V.'}
    def check(**changes):
        return prepared_evidence([{**proof_data, **changes}], "trial", {"study": pdf}, {"study": doc}, [])[0]
    require(check()["status"] == "observed_fact" and check()["locator"] == "PDF p. 2", "normalized same page")
    require(check(source_locator=2, status="derived", reasoning="Control is explicitly named.")["status"]
            == "inference", "inference alias")
    for change in ({"page": 1}, {"page": 3}, {"page": 0}, {"text": "0.00741 V"}, {"text": "0.0074"},
                   {"text": "0.00740 V. Last page only"}, {"status": "inferred"}, {"status": "missing"},
                   {"status": "unverified"}):
        require(check(**change)["status"] == "unverified_or_missing", f"invalid evidence accepted {change}")
    edits = [{key: "notes", "slide_id": " trial ", "notes": "Reviewed", "duration_seconds": 45.0}
             for key in ("operation", "action", "type")]
    put(plan, {"mode": "edit", "edits": edits})
    call(scene, "plan", "--plan-file", plan, offline=True)
    ops = get(work / "plan.json")["edits"]
    require(len(ops) == 3 and all(op["op"] == "notes" and op["slide_id"] == "trial"
                                  and type(op["duration_seconds"]) is int for op in ops), "operation aliases")
    put(plan, {"mode": "edit", "edits": [{"op": "notes", "action": "delete"}]})
    call(scene, "plan", "--plan-file", plan, status=1, offline=True)
    print("5. Read-only locate, evidence boundaries, numeric precision, inference and plan aliases passed.")


def main():
    BASE.mkdir(exist_ok=True)
    run = Path(tempfile.mkdtemp(prefix="run-", dir=BASE))
    print(f"{EXAMPLE} · {run}")
    generated = run_generation(run / "01-generate")
    revised, original = run_edit(run / "02-edit", generated)
    run_second_round(run / "02b-edit-again", revised)
    run_group(run / "02c-group", generated)
    run_raster_only(run / "03-raster-only")
    run_offline(run / "03-offline", generated)
    run_bitmaps(run / "03-bitmaps")
    run_sentinels(generated, revised, original)
    run_locate(run / "05-locate", generated)
    print(f"PASS · {run}")


if __name__ == "__main__":
    main()
