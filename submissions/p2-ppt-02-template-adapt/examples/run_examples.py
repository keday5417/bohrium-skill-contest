#!/usr/bin/env python3
"""Illustrative Example. Generate every fixture and artifact under /tmp/p02v3_example_test."""

from copy import deepcopy
import json
import os
from pathlib import Path
import re
from shutil import copyfile, which
import struct
import subprocess
import sys
import time
from unittest.mock import patch
import zlib

SKILL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL / "scripts"))
sys.dont_write_bytecode = True

from assets import from_blob
from casework import Case, extract_text, fingerprint, normalized_evidence, pdf_content, prepare, read_json, write_json
from content import notes_content, read_starter
from opc import NS, PPT_TYPE, RID, Deck, Package, add, bounds, node, paragraphs, placeholder, xml
from rendering import REQUIRED_CHECKS, preview_size
from writer import (attach_notes, insets, notes_master, picture, scheme, table_frame, textbox,
                    transform, tree_for)


ROOT = Path("/tmp/p02v3_example_test") / ("python-S" if sys.flags.no_site else "python")
LOG = ROOT / "commands.jsonl"
EMPTY_PATH = ROOT / "empty-path"
BASE = "ppt/presentation.xml"
MASTER = "ppt/slideMasters/slideMaster1.xml"
THEME = "ppt/theme/theme1.xml"
LABEL = "Illustrative Example"
STARTER_TEXT = (
    ("Recovery under two treatments", "Illustrative Example · 24 samples"),
    ("Estimation design", "Random assignment, n = 12 per arm.\nSignal preserved at 16.25 units."),
    ("Figure 2. Recovery profile", "Recovery rises from 18.4% to 21.7%."),
    ("Table 1. Batch recovery", "Keep the baseline 0.00 and factor 1.25."),
    ("Figure S2. Interpretation", "Three-point difference, interval [1.1, 5.5]."),
)


def png(width=640, height=320):
    def chunk(tag, payload):
        return (struct.pack(">I", len(payload)) + tag + payload
                + struct.pack(">I", zlib.crc32(tag + payload)))
    lines = []
    for y in range(height):
        row = bytearray(b"\x00")
        for x in range(width):
            bar = (width // 5 < x < width // 3 and height * 3 // 5 < y < height * 4 // 5
                   or width * 2 // 5 < x < width * 8 // 15 and height * 2 // 5 < y < height * 4 // 5
                   or width * 3 // 5 < x < width * 11 // 15 and height // 4 < y < height * 4 // 5)
            rgb = (28, 104, 121) if bar else (41, 53, 68) if (
                y == height * 4 // 5 or x == width // 8
            ) else (245, 249, 251)
            row.extend(rgb)
        lines.append(row)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(lines))) + chunk(b"IEND", b""))


def theme(mark, accent, face, east):
    root = node("a:theme", name=mark)
    elem = add(root, "a:themeElements")
    colors = dict(dk1="14242F", lt1="FFFFFF", dk2="304756", lt2="EEF5F6", accent1=accent, accent2="244F88",
                  accent3="925B2F", accent4="426D61", accent5="6E5376", accent6="377986", hlink="274B7C", folHlink="795383")
    palette = add(elem, "a:clrScheme", name=mark)
    for key, value in colors.items():
        add(add(palette, f"a:{key}"), "a:srgbClr", val=value)
    fonts = add(elem, "a:fontScheme", name=mark)
    for name in ("majorFont", "minorFont"):
        item = add(fonts, f"a:{name}")
        add(item, "a:latin", typeface=face)
        add(item, "a:ea", typeface="")
        add(item, "a:cs", typeface="")
        add(item, "a:font", script="Hans", typeface=east)
        add(item, "a:font", script="Hant", typeface=east)
    styles = add(elem, "a:fmtScheme", name=mark)
    fill, lines = add(styles, "a:fillStyleLst"), add(styles, "a:lnStyleLst")
    effects, backgrounds = add(styles, "a:effectStyleLst"), add(styles, "a:bgFillStyleLst")
    for weight in (6350, 12700, 19050):
        scheme(fill, "phClr")
        line = add(lines, "a:ln", w=weight, cap="flat", cmpd="sng", algn="ctr")
        scheme(line, "phClr")
        add(line, "a:prstDash", val="solid")
        add(add(effects, "a:effectStyle"), "a:effectLst")
        scheme(backgrounds, "phClr")
    return xml(root)


def ph_shape(tree, ident, kind, idx, box, sample, nominal, role, *, color="tx1"):
    attrs = {"type": kind, "idx": str(idx)} if idx is not None else {"type": kind}
    ph = {"attrs": attrs, "box": None}
    return textbox(tree, ident, kind, box, ph, [sample], nominal, role, {},
                   (91440, 45720, 91440, 45720), "en-US", color=color)


def make_template(path, *, legacy=False, sparse=False, latin="Helvetica", east="Hiragino Sans GB"):
    mark = "Legacy Lab Brand" if legacy else "P02 Research Symposium"
    width, height = (9144000, 6858000) if legacy else (12192000, 6858000)
    accent = "993544" if legacy else "146D78"
    package = Package()
    package.connect("", "officeDocument", BASE)
    pres = node("p:presentation")
    master_ids = add(pres, "p:sldMasterIdLst")
    add(master_ids, "p:sldMasterId", id=2147483648).set(RID, package.connect(BASE, "slideMaster", MASTER))
    add(pres, "p:sldSz", cx=width, cy=height)
    add(pres, "p:notesSz", cx=6858000, cy=9144000)
    add(pres, "p:defaultTextStyle")
    package.put(BASE, xml(pres), PPT_TYPE + "presentation.main+xml")
    package.put(THEME, theme(mark, accent, latin, east), "application/vnd.openxmlformats-officedocument.theme+xml")
    master = node("p:sldMaster")
    tree = tree_for(master, mark)
    background = node("p:bg")
    scheme(add(background, "p:bgPr"), "bg2")
    add(background.find("p:bgPr", NS), "a:effectLst")
    master.find("p:cSld", NS).insert(0, background)
    title = (width * (8 if legacy else 7) // 100, 650000, width * 85 // 100, 960000)
    body = (width * 7 // 100, 1930000, width * 86 // 100, 3960000)
    footer = (width * 7 // 100, 6300000, width * 61 // 100, 390000)
    number = (width * 88 // 100, 6300000, width * 5 // 100, 390000)
    rule = add(tree, "p:sp")
    nv = add(rule, "p:nvSpPr")
    add(nv, "p:cNvPr", id=2, name=f"{mark} Divider")
    add(nv, "p:cNvSpPr")
    add(nv, "p:nvPr")
    props = add(rule, "p:spPr")
    transform(props, (width * 7 // 100, 6190000, width * 86 // 100, 16000))
    add(add(props, "a:prstGeom", prst="rect"), "a:avLst")
    scheme(props, "accent1")
    if not sparse:
        ph_shape(tree, 3, "title", None, title, "", 32, "title", color="accent1")
        ph_shape(tree, 4, "body", 1, body, "", 21, "body")
        ph_shape(tree, 5, "ftr", 12, footer, mark, 11, "footer", color="tx2")
        ph_shape(tree, 6, "sldNum", 13, number, "", 11, "number", color="tx2")
    mapping = dict(bg1="lt1", tx1="dk1", bg2="lt2", tx2="dk2")
    mapping.update({key: key for key in ("accent1", "accent2", "accent3", "accent4", "accent5",
                                        "accent6", "hlink", "folHlink")})
    add(master, "p:clrMap", **mapping)
    layout_ids = add(master, "p:sldLayoutIdLst")
    add(master, "p:hf", dt=0, ftr=1, sldNum=1)
    styles = add(master, "p:txStyles")
    for role, size in (("titleStyle", 32), ("bodyStyle", 21), ("otherStyle", 12)):
        add(add(add(styles, f"p:{role}"), "a:lvl1pPr"), "a:defRPr", sz=size * 100)
    for index, layout_kind in enumerate(("blank",) if sparse else ("title", "obj", "picTx"), 1):
        path_layout = f"ppt/slideLayouts/slideLayout{index}.xml"
        ident = package.connect(MASTER, "slideLayout", path_layout)
        add(layout_ids, "p:sldLayoutId", id=2147483648 + index).set(RID, ident)
        layout = node("p:sldLayout", type=layout_kind, preserve=1)
        lt = tree_for(layout, f"{mark} {layout_kind}")
        if not sparse:
            if layout_kind == "title":
                ph_shape(lt, 2, "ctrTitle", None, (title[0], 1750000, title[2], 1680000), "", 40, "title", color="accent1")
                ph_shape(lt, 3, "subTitle", 1, (body[0], 3720000, body[2], 1700000), "", 23, "body")
            elif layout_kind == "picTx":
                ph_shape(lt, 2, "title", None, None, "", 32, "title", color="accent1")
                ph_shape(lt, 3, "body", 1, (body[0], body[1], body[2] * 36 // 100, body[3]), "", 19, "body")
                ph_shape(lt, 6, "pic", 2, (body[0] + body[2] * 40 // 100, body[1], body[2] * 60 // 100, body[3]),
                         "", 18, "body")
            else:
                ph_shape(lt, 2, "title", None, None, "", 32, "title", color="accent1")
                ph_shape(lt, 3, "obj", 1, None, "", 21, "body")
            ph_shape(lt, 4, "ftr", 12, None, "", 11, "footer", color="tx2")
            ph_shape(lt, 5, "sldNum", 13, None, "", 11, "number", color="tx2")
        add(add(layout, "p:clrMapOvr"), "a:masterClrMapping")
        package.put(path_layout, xml(layout), PPT_TYPE + "slideLayout+xml")
        package.connect(path_layout, "slideMaster", MASTER)
    package.put(MASTER, xml(master), PPT_TYPE + "slideMaster+xml")
    package.connect(MASTER, "theme", THEME)
    package.write(path)


def chart_workbook(path):
    package = Package()
    main, sheet = "xl/workbook.xml", "xl/worksheets/sheet1.xml"
    xmlns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    rel = package.connect(main, "worksheet", sheet)
    book_xml = (f'<workbook xmlns="{xmlns}" xmlns:r="{NS["r"]}"><sheets>'
                f'<sheet name="Sheet1" sheetId="1" r:id="{rel}"/></sheets></workbook>')
    sheet_xml = (f'<worksheet xmlns="{xmlns}"><sheetData>'
                 '<row r="1"><c r="A1" t="inlineStr"><is><t>Arm</t></is></c>'
                 '<c r="B1" t="inlineStr"><is><t>Recovery</t></is></c></row>'
                 '<row r="2"><c r="A2" t="inlineStr"><is><t>Control</t></is></c><c r="B2"><v>18.4</v></c></row>'
                 '<row r="3"><c r="A3" t="inlineStr"><is><t>Treatment</t></is></c><c r="B3"><v>21.7</v></c></row>'
                 '</sheetData></worksheet>')
    prefix = "application/vnd.openxmlformats-officedocument.spreadsheetml."
    package.connect("", "officeDocument", main)
    package.put(main, book_xml.encode("utf-8"), prefix + "sheet.main+xml")
    package.put(sheet, sheet_xml.encode("utf-8"), prefix + "worksheet+xml")
    package.write(path)
    return path.read_bytes()


def add_chart(pack, slide, tree, box, workbook=None):
    part = "ppt/charts/chart1.xml"
    root = node("c:chartSpace")
    chart = add(root, "c:chart")
    plot = add(chart, "c:plotArea")
    bars = add(plot, "c:barChart")
    add(bars, "c:barDir", val="col")
    add(bars, "c:grouping", val="clustered")
    series = add(bars, "c:ser")
    add(series, "c:idx", val=0)
    add(series, "c:order", val=0)
    add(add(series, "c:tx"), "c:v").text = "Recovery"
    fill = add(add(series, "c:spPr"), "a:solidFill")
    add(fill, "a:srgbClr", val="993544")
    for field, value_type, column, values in (("cat", "str", "A", ("Control", "Treatment")),
                                              ("val", "num", "B", ("18.4", "21.7"))):
        data = add(series, f"c:{field}")
        if workbook:
            reference = add(data, f"c:{value_type}Ref")
            add(reference, "c:f").text = f"Sheet1!${column}$2:${column}$3"
            target = add(reference, f"c:{value_type}Cache")
        else:
            target = add(data, f"c:{value_type}Lit")
        if value_type == "num":
            add(target, "c:formatCode").text = "0.0"
        add(target, "c:ptCount", val=len(values))
        for i, value in enumerate(values):
            add(add(target, "c:pt", idx=i), "c:v").text = value
    for i in (113, 114):
        add(bars, "c:axId", val=i)
    for kind, mine, other, position in (("catAx", 113, 114, "b"), ("valAx", 114, 113, "l")):
        axis = add(plot, f"c:{kind}")
        add(axis, "c:axId", val=mine)
        add(add(axis, "c:scaling"), "c:orientation", val="minMax")
        add(axis, "c:axPos", val=position)
        add(axis, "c:crossAx", val=other)
        add(axis, "c:crosses", val="autoZero")
    add(chart, "c:plotVisOnly", val=1)
    if workbook:
        data_part = "ppt/embeddings/recovery.xlsx"
        pack.put(data_part, workbook, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        external = add(root, "c:externalData")
        external.set(RID, pack.connect(part, "package", data_part))
        add(external, "c:autoUpdate", val=0)
    pack.put(part, xml(root), "application/vnd.openxmlformats-officedocument.drawingml.chart+xml")
    frame = add(tree, "p:graphicFrame")
    nv = add(frame, "p:nvGraphicFramePr")
    add(nv, "p:cNvPr", id=4, name="Recovery chart", descr="Figure S2")
    add(nv, "p:cNvGraphicFramePr")
    add(nv, "p:nvPr")
    transform(frame, box, "p")
    data = add(add(frame, "a:graphic"), "a:graphicData", uri=NS["c"])
    add(data, "c:chart").set(RID, pack.connect(slide, "chart", part))


def make_starting(path, png_data, workbook=None):
    make_template(path, legacy=True, latin="Times New Roman", east="Songti SC")
    original = Deck(Package.read(path))
    package, pres = original.package, original.root
    lst = node("p:sldIdLst")
    pres.insert(1, lst)
    note_master, attrs = notes_master(original, package, pres)
    for index, (title, body) in enumerate(STARTER_TEXT, 1):
        part = f"ppt/slides/illustrative{index}.xml"
        root = node("p:sld")
        tree = tree_for(root, f"Old {index}")
        background = node("p:bg")
        scheme(add(background, "p:bgPr"), "bg1")
        root.find("p:cSld", NS).insert(0, background)
        name = {"attrs": {"type": "ctrTitle" if index == 1 else "title"}, "box": None}
        textbox(tree, 2, "Old text", (700000, 700000, 7650000, 920000), name, [title], 30,
                "title", {}, insets({}), "en-US")
        body_ph = {"attrs": {"type": "subTitle" if index == 1 else "obj", "idx": "1"}, "box": None}
        textbox(tree, 3, "Old body", (700000, 1750000, 7550000, 920000), body_ph, [body], 18,
                "body", {}, insets({}), "en-US")
        if index == 3:
            picture(package, part, tree, 4, "Scratch image", {"blob": from_blob(png_data, "png"), "label": "Figure 2"},
                    (2200000, 2950000, 5600000, 2650000), None)
        if index == 4:
            table_frame(tree, 4, "Data table", {"label": "Table 1", "rows": [
                ["Batch", "Control", "Treatment"], ["A", "0.00", "1.25"], ["B", "18.4%", "21.7%"],
            ]}, (1200000, 3000000, 6500000, 2400000), None, "en-US", "bg1")
        if index == 5:
            add_chart(package, part, tree, (1900000, 2700000, 5300000, 2850000), workbook)
        ph_shape(tree, 5, "ftr", 12, (700000, 6300000, 5550000, 390000), "Legacy Lab Brand", 11, "footer")
        package.put(part, xml(root), PPT_TYPE + "slide+xml")
        package.connect(part, "slideLayout", f"ppt/slideLayouts/slideLayout{1 if index == 1 else 2}.xml")
        add(lst, "p:sldId", id=255 + index).set(RID, package.connect(BASE, "slide", part))
        attach_notes(package, part, index, note_master, attrs,
                     [f"Source notes {index} · retain 0.00 / 1.25 ×", "", f"Full reason for slide {index}."], "en-US")
    package.put(BASE, xml(pres), PPT_TYPE + "presentation.main+xml")
    package.write(path)


def example_contract(minimum):
    return {"type": "object", "required": ["case_id", "status", "pptx_path", "layout_mapping_records",
                                            "layout_fallback_records", "render_report", "evidence_map",
                                            "uncertainty", "sources", "change_records", "comparison_note"],
            "properties": {"case_id": {"type": "string", "minLength": 1},
                           "status": {"enum": ["success", "partial", "failed"]},
                           "pptx_path": {"type": "string", "const": "presentation.pptx"},
                           "layout_mapping_records": {"type": "array", "minItems": minimum,
                                                      "items": {"type": "object",
                                                                "required": ["slide_id", "layout_id", "master", "theme"]}},
                           "layout_fallback_records": {"type": "array"},
                           "render_report": {"type": "object", "required": ["status", "tools", "pdf", "previews"]},
                           "evidence_map": {"type": "array", "minItems": minimum},
                           "change_records": {"type": "array", "minItems": 1},
                           "comparison_note": {"type": "string", "minLength": 8}}}


def folders(scenario):
    case = ROOT / scenario / "input"
    case.mkdir(parents=True, exist_ok=True)
    return case, ROOT / scenario / "output", ROOT / scenario / "work"


def run(stage, case, output, work, *args, expected=0, reason=None, without_tools=False):
    python_flags = ["-S"] if sys.flags.no_site else []
    command = [sys.executable, *python_flags, str(SKILL / "scripts" / "p02.py"), stage,
               "--input-dir", str(case), "--output-dir", str(output), "--work-dir", str(work), *args]
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    if without_tools:
        EMPTY_PATH.mkdir(exist_ok=True)
        assert not any(EMPTY_PATH.iterdir())
        env["PATH"] = "" if without_tools == "empty" else str(EMPTY_PATH)
    start = time.monotonic()
    proc = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", env=env, check=False, timeout=300)
    seconds = time.monotonic() - start
    with LOG.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"command": command, "path_override": env["PATH"] if without_tools else None,
                                 "exit": proc.returncode, "seconds": round(seconds, 3),
                                 "stdout": proc.stdout, "stderr": proc.stderr}, ensure_ascii=False) + "\n")
    if proc.returncode != expected:
        raise AssertionError(f"{stage} returned {proc.returncode}, expected {expected}\n{proc.stdout}{proc.stderr}")
    if reason:
        report = read_json(work / "verify_report.json")
        if not any(reason.casefold() in text.casefold() for text in report["errors"]):
            raise AssertionError(f"Expected {reason!r}, actual gate errors {report['errors']}")
    return proc


def evidence_plan(rows):
    return [{"evidence_id": f"e{index}", "source_id": "paper", "locator": locator,
             "status": "observed_fact", "excerpt": excerpt} for index, (locator, excerpt) in enumerate(rows, 1)]


def check_render(result, output, *, status="success", backend=None, text=()):
    assert result["status"] == status, result["uncertainty"]
    report = result["render_report"]
    if backend:
        assert report["backend"] == backend, report
    assert report["status"] == "verified" and REQUIRED_CHECKS <= set(report["checks"]), report
    count = result["slide_count"]
    pdf = output / report["pdf"]["path"]
    assert pdf.read_bytes().startswith(b"%PDF-")
    assert report["pdf_pages"] == len(report["previews"]) == count
    dimensions = [preview_size(output / item["path"]) for item in report["previews"]]
    assert len({item["sha256"] for item in report["previews"]}) == count
    assert all(min(size) >= 160 for size in dimensions)
    if which("pdfinfo"):
        info = subprocess.check_output([which("pdfinfo"), "-f", "1", "-l", str(count), str(pdf)], text=True)
        assert int(re.search(r"^Pages:\s+(\d+)", info, re.M)[1]) == count
        expected = result["template_report"]["slide_size_emu"]
        measured = re.findall(r"^Page\s+\d+\s+size:\s*([\d.]+)\s+x\s+([\d.]+) pts", info, re.M)
        assert len(measured) == count and all(abs(float(w) - expected[0] / 12700) <= 1
                                              and abs(float(h) - expected[1] / 12700) <= 1 for w, h in measured)
    if which("pdftotext"):
        extracted = subprocess.check_output([which("pdftotext"), "-enc", "UTF-8", "-layout", str(pdf), "-"],
                                            encoding="utf-8")
        assert "\ufffd" not in extracted
        flattened = " ".join(extracted.split())
        assert all(anchor in flattened for anchor in text), flattened
    return {"status": result["status"], "backend": report["backend"], "pdf_pages": count, "png_pages": count,
            "png_size": dimensions[0], "verify": 0}


def material_example(png_data):
    case, output, work = folders("materials")
    make_template(case / "template.pptx")
    (case / "trend.png").write_bytes(png_data)
    comparison_image = png(420, 315)
    (case / "comparison.png").write_bytes(comparison_image)
    (case / "trend.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 320">'
        '<rect width="640" height="320" fill="#f5f9fb"/><path d="M80 256H570M80 60V256" stroke="#293544"/>'
        '<path d="M135 254V192H210V254 M265 254V128H340V254 M390 254V80H465V254" fill="#1c6879"/>'
        '</svg>\n', encoding="utf-8")
    rows = [
        ("paper.md line 1", "Signal Recovery in a Controlled Pilot"),
        ("paper.md line 4", "Question: Does treatment alter recovery in a controlled pilot?"),
        ("paper.md line 7", "Two groups of 12 samples received randomly assigned conditions."),
        ("paper.md line 10; Figure 1", "Figure 1. Recovery changed from 18.4% to 21.7%."),
        ("paper.md line 13; Table 1", "Table 1. Control, 18.4%, and treatment, 21.7%."),
        ("paper.md line 16", "A single batch limits generalization to other conditions."),
    ]
    sections = ["", "Question", "Methods", "Results", "Table", "Limitations"]
    control_caption = "Figure 2. Control readout."
    paper = "# " + rows[0][1] + "\n" + "".join(f"\n## {title}\n{text}\n"
                                                   for title, (_, text) in zip(sections[1:], rows[1:]))
    paper = paper.replace(rows[3][1], f"{rows[3][1]} {control_caption}")
    (case / "paper.md").write_text(paper, encoding="utf-8")
    (case / "task.md").write_text(f"# {LABEL}\nAudience: Methods seminar\nExactly 6 slides. 6 minutes.\n", encoding="utf-8")
    slides = []
    talk = ["Introduce the control condition before discussing recovery.", "Ask which comparison could answer the question.",
            "Explain that group size refers to samples per arm.", "Point to the control readout first, then compare the bars.",
            "Read across each treatment row before interpreting the difference.", "Separate batch repeatability from transfer to new settings."]
    long_title = "Recovery increased in the randomized pilot under matching acquisition conditions for both groups"
    for i, title in enumerate(("Signal Recovery in a Controlled Pilot", "Research question", "Randomized allocation",
                                long_title, "Arm-level measurements", "Single-batch limitation"), 1):
        slides.append({"slide_id": f"page-{i}", "role": "cover" if i == 1 else sections[i - 1].casefold(),
                       "title": title, "claim": rows[i - 1][1], "evidence_ids": [f"e{i}"],
                       "notes": [talk[i - 1]]})
    slides[3]["figures"] = [{"label": "Figure 1", "caption": "Figure 1. Group recovery in the pilot",
                              "path": "trend.svg", "fallback_path": "trend.png"},
                             {"label": "Figure 2", "caption": "Figure 2. Control readout",
                              "path": "comparison.png"}]
    slides[3]["evidence_ids"].append("e7")
    slides[4]["tables"] = [{"label": "Table 1", "rows": [["Arm", "Recovery"],
                                                         ["Control", "18.4%"], ["Treatment", "21.7%"]]}]
    contract = example_contract(6)
    manifest = {"case_id": "illustrative-materials", "target_template": "template.pptx",
                "sources": [{"path": "paper.md", "source_id": "paper", "publication_type": "illustrative_research_note"}],
                "constraints": {"slide_count": 6, "duration_minutes": 6, "language": "zh-CN"},
                "output_contract": contract}
    evidence = evidence_plan([*rows, ("paper.md line 10; Figure 2", control_caption)])
    plan = {"slides": slides, "evidence_map": evidence,
            "contract_fields": {"comparison_note": f"{LABEL}: same template supplied to all pages."}}
    write_json(case / "case.json", manifest)
    plan_path = work / "plan.json"
    write_json(plan_path, plan)
    flags = ("--plan", str(plan_path))
    for stage in ("inspect", "map-template", "adapt", "render", "verify"):
        run(stage, case, output, work, *flags)
    result = read_json(output / "result.json")
    assert result["slide_count"] == 6 and sum(row["duration_seconds"] for row in result["slide_records"]) == 360
    assert result["static_report"]["target_layout_slides"] == 6 and len(result["evidence_map"]) == len(evidence)
    assert {item["asset_type"] for item in result["figure_records"]} == {"vector", "raster", "native_table"}
    assert not any(item["kind"] == "figure_reference_unresolved" for item in result["uncertainty"])
    assert all(row["notes_part"] for row in result["slide_records"])
    expected = {row["evidence_id"]: row for row in evidence}
    for record in result["evidence_map"]:
        assert all(record[key] == expected[record["evidence_id"]][key]
                   for key in ("source_id", "locator", "excerpt", "status"))
    assert [row["evidence_ids"] for row in result["page_evidence_map"]] == [slide["evidence_ids"] for slide in slides]
    actual = read_starter(Deck(Package.read(output / result["pptx_path"])))
    vector, raster = actual[3]["visuals"]
    assert vector["label"] == "Figure 1" and vector["blob"]["data"] == (case / "trend.svg").read_bytes()
    assert vector["blob"]["fallback"]["data"] == png_data
    assert raster["label"] == "Figure 2" and raster["blob"]["data"] == comparison_image
    vx, _, vw, vh = vector["old_box"]
    rx, _, rw, rh = raster["old_box"]
    assert vx + vw < rx and abs(vw - 2 * vh) <= 1 and abs(3 * rw - 4 * rh) <= 3
    assert " ".join(actual[3]["title"].split()) == long_title
    assert actual[4]["visuals"][0]["rows"] == slides[4]["tables"][0]["rows"]
    preview = check_render(result, output, text=("18.4%", "21.7%", "Figure 2", "Treatment"))
    # Exercise the actual continuation path independently of the fixed-count sample above.
    dense_output, dense_work = output.parent / "output-density", work.parent / "work-density"
    del manifest["constraints"]["slide_count"]
    manifest["case_id"] = "illustrative-capacity"
    (case / "task.md").write_text(f"# {LABEL}\nAudience: Methods seminar\n6 minutes.\n", encoding="utf-8")
    write_json(case / "case.json", manifest)
    dense = deepcopy(plan)
    dense["slides"][2]["bullets"] = [
        f"Illustrative preservation marker {index:02d}. Repeatability remains bounded by the laboratory batch."
        for index in range(55)
    ]
    dense_plan = dense_work / "plan.json"
    write_json(dense_plan, dense)
    run("adapt", case, dense_output, dense_work, "--plan", str(dense_plan))
    dense_result = read_json(dense_output / "result.json")
    assert dense_result["slide_count"] > 6
    assert any(row["reason"] == "continuation_at_readability_floor" for row in dense_result["layout_fallback_records"])
    dense_deck = Deck(Package.read(dense_output / dense_result["pptx_path"]))
    rendered_text = " ".join(text for part in dense_deck.ordered
                             for text in dense_deck.package.root(part).itertext())
    assert all(f"Illustrative preservation marker {index:02d}." in rendered_text for index in range(55))
    write_json(case / "case.json", {**manifest, "case_id": "illustrative-materials",
                                    "constraints": {**manifest["constraints"], "slide_count": 6}})
    (case / "task.md").write_text(f"# {LABEL}\nAudience: Methods seminar\nExactly 6 slides. 6 minutes.\n", encoding="utf-8")
    return {"slides": result["slide_count"], "density_test_slides": dense_result["slide_count"],
            "evidence": len(result["evidence_map"]), "parallel_figure_ratios": ["2:1", "4:3"], **preview}


def migration_example(png_data):
    case, output, work = folders("migration")
    source = case / "starting.pptx"
    target = case / "template.pptx"
    workbook_path = work / "chart-source.xlsx"
    make_starting(source, png_data, chart_workbook(workbook_path))
    make_template(target)
    (case / "task.md").write_text(f"# {LABEL}\nMigrate the starting deck. Exactly 5 slides.\n", encoding="utf-8")
    write_json(case / "case.json", {
        "case_id": "illustrative-migration", "starting_pptx": "starting.pptx", "target_template": "template.pptx",
        "constraints": {"slide_count": 5}, "output_contract": example_contract(5),
        "plan": {"contract_fields": {"comparison_note": "Compare all five source slide paths with the target graph."}},
    })
    start_hash, template_hash = fingerprint(source), fingerprint(target)
    run("run", case, output, work)
    result = read_json(output / "result.json")
    prior, wanted, actual = [Deck(Package.read(path)) for path in (source, target, output / result["pptx_path"])]
    assert result["static_report"]["target_layout_slides"] == 5
    assert result["static_report"]["source_slides"] == 5 and result["slide_count"] == 5
    assert prior.size != actual.size and actual.size == wanted.size
    assert len(result["layout_mapping_records"]) == len(result["page_deviation_records"]) == 5
    for index, (old, new, mapping) in enumerate(zip(prior.ordered, actual.ordered, result["layout_mapping_records"]), 1):
        layout = actual.slide_layout(new)
        assert mapping["template_inheritance"] and mapping["source_slide"] == old and mapping["slide_part"] == new
        assert mapping["source_index"] == index
        assert (mapping["layout_id"], mapping["master"], mapping["theme"]) == (
            layout["layout_id"], layout["master"], layout["theme"])
        assert all(actual.package.parts[part] == wanted.package.parts[part]
                   for part in (layout["layout_id"], layout["master"], layout["theme"]))
        old_notes, _ = notes_content(prior, old)
        new_notes, _ = notes_content(actual, new)
        assert old_notes == new_notes[:3] == [f"Source notes {index} · retain 0.00 / 1.25 ×", "",
                                            f"Full reason for slide {index}."]
        slide = actual.package.root(new)
        inherited = [shape for shape in slide.findall("p:cSld/p:spTree/p:sp", NS)
                     if placeholder(shape) and placeholder(shape).get("type") in {"title", "ctrTitle"}]
        assert len(inherited) == 1 and bounds(inherited[0]) is None
        title, body = STARTER_TEXT[index - 1]
        assert paragraphs(inherited[0].find("p:txBody", NS)) == [title]
        visible = " ".join(" ".join(slide.itertext()).split())
        assert " ".join(body.split()) in visible
    assert not any(b"Legacy Lab Brand" in data for data in actual.package.parts.values())
    assert not any(b"993544" in data for name, data in actual.package.parts.items() if name.endswith(".xml"))
    old_content, new_content = read_starter(prior), read_starter(actual)
    asset = new_content[2]["visuals"][0]
    assert asset["label"] == "Figure 2" and asset["blob"]["data"] == png_data
    image_width, image_height = asset["old_box"][2:]
    assert abs(image_width - 2 * image_height) <= 1
    assert old_content[3]["visuals"][0]["rows"] == new_content[3]["visuals"][0]["rows"]
    old_chart = old_content[4]["visuals"][0]["values"]
    new_chart = new_content[4]["visuals"][0]["values"]
    assert old_chart == new_chart and "21.7" in new_chart[0]
    assert new_chart[1] == [fingerprint(workbook_path)["sha256"]]
    preview = check_render(result, output, text=("Treatment", "0.00", "1.25", "21.7", "Recovery"))
    assert start_hash == fingerprint(source) and template_hash == fingerprint(target)
    adapted_hash = fingerprint(output / result["pptx_path"])
    previews_before = result["artifacts"]["previews"]
    run("run", case, output, work)
    assert adapted_hash == fingerprint(output / result["pptx_path"])
    rerun = read_json(output / "result.json")
    if preview["backend"].startswith("stdlib_pptx_pdf+"):
        assert rerun["artifacts"]["pdf"] == result["artifacts"]["pdf"]
        assert rerun["artifacts"]["previews"] == previews_before
    run("verify", case, output, work)
    return {"slides": result["slide_count"], "target_bound": result["static_report"]["target_layout_slides"],
            "preserved_notes": 5, "preserved_text_pages": 5, "legacy_residue": 0,
            "aspect_ratio": "2:1", "native_table": True, "native_chart": True, "embedded_workbook": True,
            "source_emu": list(prior.size), "target_emu": list(actual.size), "byte_stable_rerun": True,
            **preview}


def automatic_example():
    case, output, work = folders("automatic-paper")
    make_template(case / "template.pptx")
    paper = """# Stabilizing an optical recovery assay

## Introduction

The pilot asks whether gain correction reduces drift during repeated optical measurements.
The baseline uses a single calibration at the start of each run.

## Methods

We compared adaptive gain correction with fixed calibration in two randomized arms of 12 samples each.
Both arms used the same 2.5 ms integration window and were evaluated after 10 minutes.

## Results

Recovery increased from 18.4% with fixed calibration to 21.7% with adaptive correction.
Table 1. Endpoint recovery for both arms after 10 minutes.
| Arm | Recovery (%) |
| --- | --- |
| Fixed calibration | 18.4 |
| Adaptive correction | 21.7 |

## Ablation

Disabling gain correction reduced endpoint recovery to 19.1% in the same pilot setup.

## Limitations

Measurements came from a single instrument and batch, which limits transfer to other devices.

## Conclusion

Adaptive correction improved endpoint recovery in this pilot under a 2.5 ms integration window.
"""
    (case / "paper.md").write_text(paper, encoding="utf-8")
    (case / "task.md").write_text(f"# {LABEL}\nAudience: Optics methods seminar\nExactly 7 slides. 5 minutes.\n",
                                 encoding="utf-8")
    contract = {"type": "object", "additionalProperties": False, "properties": {
        "case_id": {"type": "string"}, "status": {"const": "success"},
        "sources": {"type": "array", "minItems": 4}, "uncertainty": {"type": "array", "maxItems": 0},
        "change_records": {"type": "array", "minItems": 2},
        "editable_pptx_path": {"const": "automatic.pptx"},
        "rendered_pdf_path": {"const": "automatic.pdf"},
        "slide_outline": {"type": "array", "minItems": 7},
        "slide_evidence_map": {"type": "object", "minProperties": 7},
        "evidence_mapping": {"type": "array", "minItems": 7},
        "preview_images": {"type": "array", "minItems": 7},
    }}
    contract["required"] = list(contract["properties"])
    write_json(case / "case.json", {"case_id": "illustrative-automatic", "target_template": "template.pptx",
                                    "sources": [{"path": "paper.md", "source_id": "paper"}],
                                    "output_contract": contract})
    run("run", case, output, work)
    run("verify", case, output, work)
    public = read_json(output / "result.json")
    result = read_json(output / "adaptation_report.json")
    assert set(public) == set(contract["required"])
    assert result["slide_count"] == len(public["slide_evidence_map"]) == 7
    assert len({tuple(row["notes"][:1]) for row in result["speaker_notes"]}) == 7
    assert all(row["evidence_ids"] for row in result["slide_records"])
    assert sum(row["duration_seconds"] for row in result["slide_records"]) == 300
    observed = [row for row in result["evidence_map"] if row.get("source_id") == "paper"]
    assert len(observed) >= 7 and all(row["status"] == "observed_fact" and re.search(r"line \d+", row["locator"])
                                     and ("excerpt" not in row or row["excerpt"] in paper) for row in observed)
    assert {row["role"] for row in result["slide_records"]} == {
        "cover", "problem", "methods", "results", "ablation", "limitations", "conclusion",
    }
    assert any(asset["label"] == "Table 1" and asset["asset_type"] == "native_table" for asset in result["figure_records"])
    preview = check_render(result, output, text=("2.5 ms", "18.4%", "21.7%", "19.1%", "Table 1"))
    return {"slides": result["slide_count"], "evidence": len(result["evidence_map"]), "notes": 7,
            "duration_seconds": 300, "roles": [row["role"] for row in result["slide_records"]], **preview}


def fallbacks_example():
    migration_case, _, _ = folders("migration")
    _, output, work = folders("stdlib-only")
    run("run", migration_case, output, work, without_tools=True)
    run("verify", migration_case, output, work, without_tools=True)
    complete = read_json(output / "result.json")
    assert not any(complete["render_report"]["tools"].values())
    portable = check_render(complete, output, backend="stdlib_pptx_pdf+stdlib_png",
                            text=("Figure 2", "Table 1", "Treatment", "0.00", "1.25", "21.7"))
    case, output, work = folders("fallbacks")
    make_template(case / "template.pptx", sparse=True, latin="P02IllustrativeMissingFamily8753",
                  east="P02IllustrativeMissingCJK8753")
    (case / "paper.md").write_text("# Pilot\nEvidence: 20% in the tested batch.\n", encoding="utf-8")
    (case / "task.md").write_text(f"# {LABEL}\nExactly 1 slide.\n", encoding="utf-8")
    write_json(case / "case.json", {
        "case_id": "illustrative-fallback", "target_template": "template.pptx",
        "sources": [{"path": "paper.md", "source_id": "paper"}], "output_contract": example_contract(1),
        "constraints": {"language": "zh-CN"},
        "plan": {"slides": [{"slide_id": "fallback", "title": "试验摘要", "claim": "Figure 9. Recovery was 20%.",
                             "notes": "缺图时保留原文定位。", "layout_name": "Absent organizer layout",
                             "figures": [{"label": "Figure 9", "path": "absent-figure.png"}],
                             "evidence_ids": ["e1"]}],
                 "evidence_map": evidence_plan([("paper.md line 2", "20% in the tested batch")]),
                 "contract_fields": {"comparison_note": "Missing layout and image are reported."}},
    })
    run("run", case, output, work, without_tools=True)
    run("verify", case, output, work, without_tools=True)
    result = read_json(output / "result.json")
    kinds = {item["kind"] for item in result["uncertainty"]}
    assert result["status"] == "partial"
    assert {"layout_fallback", "placeholder_fallback", "figure_unavailable"} <= kinds
    assert any(entry["kind"] == "font_probe_unavailable" for entry in result["font_report"]["diagnostics"])
    assert result["layout_fallback_records"] and result["static_report"]["status"] == "passed"
    degraded = check_render(result, output, status="partial", backend="stdlib_pptx_pdf+stdlib_png",
                            text=("试验摘要", "20%"))
    return {"available_inputs": portable, "missing_inputs": {"issues": sorted(kinds),
            "fallback_records": len(result["layout_fallback_records"]), **degraded}}


def rebind_last_to_legacy(deck, old):
    pack, source, last = deck.package, old.package, deck.ordered[-1]
    old_layout = old.slide_layout(old.ordered[-1])
    legacy_master = "ppt/slideMasters/legacyMaster.xml"
    legacy_layout = "ppt/slideLayouts/legacyLayout.xml"
    legacy_theme = "ppt/theme/legacyTheme.xml"
    pack.put(legacy_theme, source.parts[old_layout["theme"]], source.types[old_layout["theme"]])
    pack.put(legacy_layout, source.parts[old_layout["layout_id"]], source.types[old_layout["layout_id"]])
    pack.connect(legacy_layout, "slideMaster", legacy_master)
    master = source.root(old_layout["master"])
    layouts = master.find("p:sldLayoutIdLst", NS)
    layouts.clear()
    add(layouts, "p:sldLayoutId", id=2147483748).set(RID, pack.connect(legacy_master, "slideLayout", legacy_layout))
    pack.put(legacy_master, xml(master), source.types[old_layout["master"]])
    pack.connect(legacy_master, "theme", legacy_theme)
    masters = deck.root.find("p:sldMasterIdLst", NS)
    add(masters, "p:sldMasterId", id=2147483649).set(RID, pack.connect(deck.part, "slideMaster", legacy_master))
    pack.put(deck.part, xml(deck.root), pack.types[deck.part])
    retained = {rid: rel for rid, rel in pack.rels(last).items() if rel.kind != "slideLayout"}
    pack.write_rels(last, retained)
    pack.connect(last, "slideLayout", legacy_layout)


def sentinel_examples():
    case, baseline, _ = folders("migration")
    source = baseline / "result.json"
    initial = read_json(source)
    reasons = {"old-template": "old-template residue", "image-stretch": "image aspect ratio distorted",
               "text-overflow": "text overflow", "element-overlap": "overlap with title",
               "required-field": "missing required field comparison_note"}
    found = {}
    for kind, reason in reasons.items():
        out = ROOT / "sentinels" / kind / "output"
        work = out.parent / "work"
        out.mkdir(parents=True, exist_ok=True)
        result = deepcopy(initial)
        dest = out / result["pptx_path"]
        if kind == "required-field":
            paths = [result["pptx_path"], result["pdf_path"], *result["preview_paths"]]
            for path in filter(None, paths):
                (out / path).parent.mkdir(parents=True, exist_ok=True)
                copyfile(baseline / path, out / path)
            result.pop("comparison_note")
            write_json(out / "result.json", result)
            run("verify", case, out, work, expected=1, reason=reason)
            errors = read_json(work / "verify_report.json")["errors"]
            assert len(errors) == 1, errors
            found[kind] = {"exit": 1, "matched": reason}
            continue
        deck = Deck(Package.read(baseline / result["pptx_path"]))
        pack = deck.package
        if kind == "old-template":
            old = Deck(Package.read(case / "starting.pptx"))
            rebind_last_to_legacy(deck, old)
            mutated = Deck(pack)
            assert sum(mutated.slide_layout(part)["master"] == MASTER for part in mutated.ordered) == 4
        elif kind == "image-stretch":
            part = deck.ordered[2]
            tree = pack.root(part)
            ext = tree.find(".//p:pic/p:spPr/a:xfrm/a:ext", NS)
            ext.set("cx", str(int(ext.get("cx")) // 2))
            pack.parts[part] = xml(tree)
        elif kind == "text-overflow":
            part = deck.ordered[-1]
            tree = pack.root(part)
            body = next(shape for shape in tree.findall("p:cSld/p:spTree/p:sp", NS)
                        if "|body|" in shape.find("./*/p:cNvPr", NS).get("name"))
            body.find(".//a:t", NS).text = "REPEATED DEGRADED TEXT 001 " * 900
            pack.parts[part] = xml(tree)
        elif kind == "element-overlap":
            part = deck.ordered[2]
            tree = pack.root(part)
            off = tree.find(".//p:pic/p:spPr/a:xfrm/a:off", NS)
            img = next(item for item in result["slide_records"][2]["elements"] if item["role"] == "image")
            title = next(item for item in result["slide_records"][2]["elements"] if item["role"] == "title")
            off.set("y", str(title["bbox_emu"][1]))
            img["bbox_emu"][1] = title["bbox_emu"][1]
            img["container_emu"] = img["bbox_emu"].copy()
            pack.parts[part] = xml(tree)
        pack.write(dest)
        result["artifacts"]["pptx"].update(fingerprint(dest))
        # Detach render previews from this intentionally mutated specimen.
        result["render_report"] = {"status": "not_run", "previews": [], "pdf": None, "tools": {}}
        result["artifacts"].pop("pdf", None)
        result["artifacts"]["previews"] = []
        result.update(pdf_path=None, preview_paths=[])
        result["status"] = "partial"
        write_json(out / "result.json", result)
        run("verify", case, out, work, expected=1, reason=reason)
        found[kind] = {"exit": 1, "matched": reason}
    return found


def pdf_fixture(path):
    def stream(raw):
        data = zlib.compress(raw)
        return b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(data) + data + b"\nendstream"

    objects = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Kids [4 0 R 3 0 R]/Count 2/MediaBox [0 0 612 792]/Resources <</Font <</F1 7 0 R/F2 8 0 R>>>>>>",
        b"<</Type/Page/Parent 2 0 R/Contents [6 0 R]>>",
        b"<</Type/Page/Parent 2 0 R/Contents 5 0 R>>",
        stream(br"BT /F1 14 Tf 72 700 Td (Pilot \(A\)\040baseline) Tj 18 TL (Caf\351) ' 0 0 (Methods) " + b'" ET'),
        stream(b"BT /F1 14 Tf 72 700 Td 18 TL [(opti) (-)] TJ T* (mization) Tj "
               b"/F2 14 Tf <01> Tj /F1 14 Tf ( 21.7%) Tj ET"),
        b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica/Encoding/WinAnsiEncoding>>",
        b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica/ToUnicode 9 0 R>>",
        stream(b"begincmap\n1 begincodespacerange <00> <ff> endcodespacerange\n"
               b"1 beginbfchar <01> <FF0C> endbfchar\nendcmap"),
    ]
    data = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(data))
        data.extend(b"%d 0 obj\n" % i + obj + b"\nendobj\n")
    start = len(data)
    data.extend(b"xref\n0 10\n0000000000 65535 f \n")
    for offset in offsets:
        data.extend(b"%010d 00000 n \n" % offset)
    data.extend(b"trailer\n<</Root 1 0 R/Size 10>>\nstartxref\n%d\n%%%%EOF\n" % start)
    path.write_bytes(data)


def extraction_boundaries(case):
    paper = case / "paper.pdf"
    for code, stdout in ((1, b"discard"), (0, b" \n\f")):
        with patch("casework.shutil.which", return_value="pdftotext"), patch(
                "casework.subprocess.run", return_value=subprocess.CompletedProcess([], code, stdout)):
            assert extract_text(paper)[1][1] == (2, "opti-\nmization， 21.7%")
    assert pdf_content(b"BT <FEFF4E2D6587> Tj <00210032> Tj ET", {}) == "中文!2"
    blank, _, _ = folders("no-text")
    write_json(blank / "case.json", {"case_id": "illustrative-no-text",
                                     "sources": [{"source_id": "scan", "path": "scan.pdf"}]})
    (blank / "task.md").write_text(LABEL, encoding="utf-8")
    (blank / "scan.pdf").write_bytes(paper.read_bytes().replace(b"/Contents", b"/Disabled"))
    with patch("casework.shutil.which", return_value=None):
        ctx = Case(blank / "case.json")
        assert not ctx.texts()
        assert any(item["kind"] == "source_text_unavailable" and item["message"] == "No usable text was extracted"
                   for item in ctx.issues)
        entry = {"source": "scan", "page": 1, "status": "fact", "text": "Unsupported"}
        assert normalized_evidence({"evidence": [entry]}, ctx)["ev-001"]["status"] == "unverified_or_missing"
    for invalid in (True, 0, -2, 1.5, "45ms"):
        ctx = Case(case / "case.json")
        ctx.case["plan"] = {"slides": [{"title": LABEL, "duration_seconds": invalid}]}
        try:
            prepare(ctx, None)
        except ValueError as exc:
            assert "duration_seconds" in str(exc)
        else:
            raise AssertionError(f"Unexpected duration accepted: {invalid!r}")


def pdf_example():
    case, output, work = folders("pdf")
    pdf_fixture(case / "paper.pdf")
    make_template(case / "template.pptx")
    (case / "task.md").write_text(f"{LABEL}\nExactly 2 slides.", encoding="utf-8")
    write_json(case / "case.json", {"case_id": "illustrative-pdf", "target_template": "template.pptx",
                                    "sources": [{"source_id": "paper", "path": "paper.pdf"}]})

    def offline(stage, *args):
        return run(stage, case, output, work, *args, without_tools="empty")

    extraction_boundaries(case)
    offline("inspect")
    pages = read_json(work / "source_text.json")["paper"]["locations"]
    assert pages == [[1, "Pilot (A) baseline\nCafé\nMethods"], [2, "opti-\nmization， 21.7%"]], pages
    saved = output / "result.json"
    write_json(saved, {"prior": True})
    before = fingerprint(saved)
    query = "optimization, 21.7%"
    lookup = json.loads(offline("locate", "--query", query, "--source", "paper", "--limit", "1").stdout)
    assert fingerprint(saved) == before and lookup["hit_count"] == 1
    hit = lookup["hits"][0]
    assert hit["locator"] == "PDF p. 2" and hit["excerpt"] == "opti- mization， 21.7%"
    assert hit["source_id"] == "paper" and hit["path"] == "paper.pdf"
    first = {"id": "ref", "source": "paper", "page": 1, "quote": "Pilot (A)", "status": "verified"}
    second = dict(first, page=2, quote=query)
    plan = {"evidence_map": [first, first, second, dict(hit, status="supported")],
            "slides": [{"slide_id": "Slide 1", "title": "Pilot (A)", "duration_seconds": "45s",
                        "notes": "Introduce the baseline.", "evidence_ids": ["ref"]},
                       {"slide_id": "Slide 1", "title": "Optimization", "duration_seconds": 45.0,
                        "bullets": ["21.7%"], "notes": "Read the reported value.",
                        "evidence_ids": ["ref-2", "ev-004"]}]}
    path = work / "plan.json"
    write_json(path, plan)
    offline("run", "--plan", str(path))
    offline("verify", "--plan", str(path))
    result = read_json(saved)
    assert not any(result["render_report"]["tools"].values())
    preview = check_render(result, output, backend="stdlib_pptx_pdf+stdlib_png")
    assert [r["slide_id"] for r in result["slide_records"]] == ["Slide-1", "Slide-1-2"]
    assert [r["duration_seconds"] for r in result["slide_records"]] == [45, 45]
    assert [r["evidence_id"] for r in result["evidence_map"]] == ["ref", "ref-2", "ev-004"]
    assert all(r["status"] == "observed_fact" for r in result["evidence_map"])
    _, rejected, scratch = folders("rejected-quotes")
    plan["evidence_map"].extend([dict(second, id="wrong-page", page=1),
                                 dict(second, id="changed-number", quote="optimization, 27.1%")])
    write_json(scratch / "plan.json", plan)
    run("run", case, rejected, scratch, "--plan", str(scratch / "plan.json"), without_tools="empty")
    invalid = read_json(rejected / "result.json")
    assert invalid["status"] == "partial"
    assert all(r["status"] == "unverified_or_missing" for r in invalid["evidence_map"][-2:])
    assert {r["evidence_id"] for r in invalid["uncertainty"] if r["kind"] == "evidence_unverified"} == {
        "wrong-page", "changed-number"}
    return {**preview, "locator": hit["locator"], "rejected_quotes": 2}


def notes_example():
    case, _, _ = folders("migration")
    _, output, work = folders("notes-alias")
    plan = read_json(case / "case.json")["plan"]
    plan["slides"] = [{"source_index": 1, "notes": "Added after original.", "duration_seconds": "45 sec"},
                      {"source_index": 2, "speaker_notes": ["Second addition."], "duration_seconds": "45"}]
    write_json(work / "plan.json", plan)
    for stage in ("run", "verify"):
        run(stage, case, output, work, "--plan", str(work / "plan.json"), without_tools="empty")
    result = read_json(output / "result.json")
    assert result["status"] == "success", result["uncertainty"]
    for index, addition in enumerate(("Added after original.", "Second addition."), 1):
        row = result["speaker_notes"][index-1]
        assert row["duration_seconds"] == 45
        assert row["notes"][2:4] == [f"Full reason for slide {index}.", addition], row
    return {"appended": 2, "verify": 0}


def main():
    ROOT.mkdir(parents=True, exist_ok=True)
    LOG.write_text("", encoding="utf-8")
    image = png()
    results = {"label": LABEL, "materials": material_example(image), "migration": migration_example(image),
               "automatic": automatic_example(), "fallbacks": fallbacks_example(),
               "negative_sentinels": sentinel_examples(), "pdf": pdf_example(), "notes": notes_example()}
    write_json(ROOT / "summary.json", results)
    print(json.dumps(results, ensure_ascii=False, indent=2))
    print(f"{LABEL} | 7 scenarios passed | {ROOT / 'summary.json'}")


if __name__ == "__main__":
    main()

