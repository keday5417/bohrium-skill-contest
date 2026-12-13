#!/usr/bin/env python3
"""Run the local P04 Illustrative Example suite with a Python standard library."""

from __future__ import annotations

import io
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
OUTPUT_ROOT = Path("/tmp")
EXAMPLE = "Illustrative Example"
P = "http://schemas.openxmlformats.org/presentationml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
C = "http://schemas.openxmlformats.org/drawingml/2006/chart"
S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS = {"p": P, "a": A, "c": C, "s": S}
REQUIRED_RESULT = [
    "case_id", "status", "sources", "uncertainty", "change_records", "slides",
    "qa_prep", "editorial_tradeoffs", "audience_brief", "render_report", "artifacts",
]


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def source_item(number, role, claim, quote, **extra):
    return {"evidence_id": f"e{number:02d}", "source_id": "paper", "role": role,
            "claim": claim, "quote": quote, "strength": "supporting_analysis", **extra}


def make_material(directory, missing_ablation=False):
    directory.mkdir()
    chart = {"kind": "chart", "title": "图1　两组误差", "unit": "°C",
             "categories": ["未修正", "修正"],
             "series": [{"name": "平均绝对误差", "values": [0.48, 0.31]}],
             "evidence_id": "e04"}
    table = {"kind": "table", "title": "表1　对照口径",
             "rows": [["条件", "对照组", "修正组"],
                      ["窗数", 12, 12], ["采样间隔（分钟）", 2, 2], ["窗长（分钟）", 20, 20]],
             "evidence_id": "e08"}
    items = [
        source_item(1, "problem", "慢漂移使夜间河岸水温读数偏离参考值",
                    "河岸观测中，慢漂移使夜间河岸水温读数偏离参考值，影响异常升温事件复核。",
                    plain_claim="慢漂移会让夜间水温读数逐渐偏离参考值",
                    detail="先区分读数漂移与河水真实变化。", priority=100),
        source_item(2, "insight", "同步参考探头给出了慢漂移的比较基准",
                    "同步参考探头给出了慢漂移的比较基准，实际校准以同期记录为准。",
                    plain_claim="用同一时刻的参考水温定位读数漂移", priority=100),
        source_item(3, "method", "滑动窗口的中位数估计缓慢漂移",
                    "在连续相邻的记录窗口中以中位数估计缓慢漂移。中位数是排序后居中的读数。",
                    plain_claim="用附近时段的居中读数估计传感器偏差",
                    detail="读图时关注估计基线的慢变化。", qa_topics=["mechanism"], priority=100),
        source_item(4, "evidence", "修正后平均绝对误差为0.31°C，未修正时为0.48°C",
                    "图1记录12个夜间窗口的平均绝对误差：未修正0.48°C，修正0.31°C。误差是读数与参考值差的绝对值取平均。",
                    plain_claim="在同一批夜间记录中，平均误差由0.48°C降至0.31°C",
                    strength="direct_experiment", visuals=[chart], qa_topics=["data"], priority=120),
        source_item(5, "limitations", "当前验证范围为单站点夜间观测",
                    "当前验证范围为单站点夜间观测，尚未覆盖其他站点及白天。",
                    plain_claim="现有证据只覆盖一个站点的夜间记录",
                    qa_topics=["limitations"], priority=110),
        source_item(6, "conclusion", "当前对照支持开展第二站点验证",
                    "当前对照支持开展第二站点验证。须采集第二站点的同步参考数据再判断适用范围。",
                    plain_claim="下一步可在第二站点验证精度改善是否可重复",
                    strength="bounded_inference", priority=100),
        source_item(7, "method", "同时间戳配对是修正方法的必要条件",
                    "同时间戳配对是修正方法的必要条件；未对齐的两段记录不能用于估计漂移。",
                    plain_claim="待测探头和参考探头须在同一时刻记录",
                    qa_topics=["assumptions"], priority=65),
        source_item(8, "evidence", "两组对照使用相同窗口和采样条件",
                    "表1列出对照口径：两组各含12窗，采样间隔均为2分钟，窗长均为20分钟。",
                    plain_claim="两组使用相同的观测窗口与采样条件",
                    strength="direct_experiment", visuals=[table], qa_topics=["baselines"], priority=104),
        source_item(9, "limitations", "现有验证的温度覆盖为12–17°C",
                    "夜间对照记录的温度覆盖为12–17°C，区间外未做验证。",
                    qa_topics=["limitations", "data"], priority=50),
        source_item(10, "evidence", "窗口内的短时升温脉冲在修正后仍可观察",
                    "一次同步复核中，短时升温脉冲在修正后的窗口时间序列中仍可观察。",
                    strength="direct_experiment", qa_topics=["mechanism"], priority=62),
        source_item(11, "method", "漂移基线每移入一条新记录就更新",
                    "漂移基线在移入一条新记录后更新，每次保持窗口长度不变。",
                    qa_topics=["mechanism"], priority=30),
        source_item(12, "evidence", "固定基线对照的平均绝对误差为0.42°C",
                    "图3的同窗消融对照中，固定基线的平均绝对误差为0.42°C。",
                    strength="direct_experiment", qa_topics=["mechanism", "baselines"], priority=54),
        source_item(13, "limitations", "跨季节漂移尚待验证",
                    "记录未覆盖跨季节漂移；其影响仍需追加观测。", priority=25),
    ]
    if missing_ablation:
        items[11] = source_item(
            12, "evidence", "固定基线的消融效果尚待核验",
            "交付材料列出图3，但图3源图及图中数值未提供。",
            strength="unverified_or_missing", qa_topics=["mechanism", "baselines"],
            missing_reason="图3消融原图及数值均未提供", priority=35,
            visuals=[{"kind": "image", "title": "图3　消融对照",
                      "path": str(directory / "figure-3-ablation.png"), "evidence_id": "e12"}],
        )

    title = f"夜间河岸水温探头漂移修正（{EXAMPLE}）"
    lines = [f"# {title}", "", "自编虚构研究记录，仅用于复现实例。", ""]
    for item in items:
        lines.extend([f"## 记录 {item['evidence_id']}", item["quote"], ""])
        line_number = len(lines) - 1
        item["locator"] = f"lines {line_number}-{line_number}"
    source = directory / "paper.md"
    source.write_text("\n".join(lines), encoding="utf-8")
    evidence = directory / "evidence.json"
    write_json(evidence, {
        "title": title,
        "terms": [
            {"term": "慢漂移", "definition": "读数随时间缓慢产生的偏差。", "evidence_id": "e01"},
            {"term": "中位数", "definition": "排序后居中的读数。", "evidence_id": "e03"},
            {"term": "平均绝对误差", "definition": "先求每次误差的绝对值，再求平均。", "evidence_id": "e04"},
        ],
        "items": items,
    })
    return source, evidence


def make_template(directory):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(SCRIPTS))
    from deck import build_deck, create_template

    seed = directory / "seed.pptx"
    donor = directory / "template.pptx"
    create_template(seed, name=f"River Lab | {EXAMPLE}", accent="127B73")
    master_part = "ppt/slideMasters/slideMaster1.xml"

    def add_example_label(root):
        tree = root.find("p:cSld/p:spTree", NS)
        shape = ET.SubElement(tree, f"{{{P}}}sp")
        nonvisual = ET.SubElement(shape, f"{{{P}}}nvSpPr")
        ET.SubElement(nonvisual, f"{{{P}}}cNvPr", id="90", name="Illustrative example marker")
        ET.SubElement(nonvisual, f"{{{P}}}cNvSpPr", txBox="1")
        ET.SubElement(nonvisual, f"{{{P}}}nvPr")
        geometry = ET.SubElement(ET.SubElement(shape, f"{{{P}}}spPr"), f"{{{A}}}xfrm")
        ET.SubElement(geometry, f"{{{A}}}off", x="9200000", y="220000")
        ET.SubElement(geometry, f"{{{A}}}ext", cx="2230000", cy="410000")
        body = ET.SubElement(shape, f"{{{P}}}txBody")
        ET.SubElement(body, f"{{{A}}}bodyPr")
        ET.SubElement(body, f"{{{A}}}lstStyle")
        paragraph = ET.SubElement(body, f"{{{A}}}p")
        ET.SubElement(paragraph, f"{{{A}}}pPr", algn="r")
        run = ET.SubElement(paragraph, f"{{{A}}}r")
        ET.SubElement(run, f"{{{A}}}rPr", lang="en-US", sz="1100")
        ET.SubElement(run, f"{{{A}}}t").text = EXAMPLE

    rewrite_xml(seed, master_part, add_example_label)
    build_deck({"language": "en-US", "slides": [{
        "slide_id": "donor", "single_claim": f"{EXAMPLE} donor slide", "role": "problem",
        "seconds": 40, "body": ["Donor placeholder only"],
        "notes": ["Transition for template demonstrator."], "evidence_ids": ["donor-example"],
    }]}, donor, seed)
    return donor


def make_case(directory, source, evidence, template, *, goal, audience, seconds, slides, backups, exact=None,
              max_slide_seconds=175):
    directory.mkdir()
    case = directory / "case.json"
    task = directory / "task.md"
    write_json(case, {
        "case_id": f"illustrative-{directory.name}", "language": "zh-CN",
        "target": {"goal": goal, "audience": audience, "duration_seconds": seconds,
                   "max_slides": slides, "exact_slide_count": exact, "backup_slides": backups,
                   "min_slide_seconds": 25, "max_slide_seconds": max_slide_seconds},
        "sources": [{"source_id": "paper", "path": str(source), "version": "Illustrative Example v1"}],
        "template": str(template), "evidence_file": str(evidence),
        "output_contract": {"type": "object", "required": REQUIRED_RESULT,
                            "properties": {"slides": {"type": "array", "minItems": 1}}},
    })
    task.write_text(
        f"# {EXAMPLE}\n\n报告目标：{goal}\n听众：{audience}\n"
        f"总讲时：{seconds} 秒\n总页数上限：{slides} 页（包含备用页）\n单页讲时上限：{max_slide_seconds} 秒\n"
        "按提供的材料编排汇报，保留图表口径、逐页来源和答问索引。\n",
        encoding="utf-8",
    )
    return case, task


def call(directory, command, case, task, expected=0, extra=(), empty=False):
    args = [sys.executable, "-S", str(SCRIPTS / "p04.py"), command, "--case", str(case),
            "--task", str(task), "--output", str(directory), *map(str,extra)]
    proc = subprocess.run(args, text=True, capture_output=True, timeout=120,
                          env={"PATH":""} if empty else {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    log = directory.parent / f"{directory.name}-{command}.log"
    log.write_text(f"{EXAMPLE}\n{args!r}\nexit={proc.returncode}\n{proc.stdout}{proc.stderr}", encoding="utf-8")
    require(proc.returncode == expected,
            f"{directory.name} {command}: expected {expected}, got {proc.returncode}; see {log}\n"
            f"{proc.stdout}{proc.stderr}")
    return proc.stdout + proc.stderr


def related(zip_file, owner, relationship_type):
    dirname, filename = posixpath.split(owner)
    rels_path = posixpath.join(dirname, "_rels", filename + ".rels")
    root = ET.fromstring(zip_file.read(rels_path))
    return [posixpath.normpath(posixpath.join(dirname, rel.get("Target")))
            if not rel.get("Target").startswith("/") else rel.get("Target").lstrip("/")
            for rel in root if rel.get("Type", "").endswith("/" + relationship_type)]


def only_deck(directory):
    decks = list(directory.glob("*.pptx"))
    require(len(decks) == 1, f"Expected one actual editable deck in {directory}, got {decks}")
    return decks[0]


def inspect_deck(directory, template, planned_slides, require_visuals=False):
    deck_path = only_deck(directory)
    with zipfile.ZipFile(deck_path) as deck, zipfile.ZipFile(template) as donor:
        slides = related(deck, "ppt/presentation.xml", "slide")
        require(len(slides) == len(planned_slides), "Presentation slide relationship count differs from the plan")
        donor_slides = related(donor, "ppt/presentation.xml", "slide")
        require(len(donor_slides) == 1 and b"Donor placeholder only" in donor.read(donor_slides[0]),
                "The template fixture must contain a distinguishable donor slide")
        layouts, masters, themes = set(), set(), set()
        all_notes, all_charts, all_tables = [], [], []
        for slide, planned in zip(slides, planned_slides):
            [layout] = related(deck, slide, "slideLayout")
            [master] = related(deck, layout, "slideMaster")
            [theme] = related(deck, master, "theme")
            layouts.add(layout)
            masters.add(master)
            themes.add(theme)
            for part in (layout, master, theme):
                require(deck.read(part) == donor.read(part), f"Template bytes changed in {part}")
            require(b"Donor placeholder only" not in deck.read(slide), "Template donor slide content leaked into output")
            [notes_part] = related(deck, slide, "notesSlide")
            notes = [n.text for n in ET.fromstring(deck.read(notes_part)).findall(".//a:t", NS) if n.text]
            require(bool(notes), f"Missing editable notes text on {slide}")
            require(any(str(qa_id) in "\n".join(notes) for qa_id in planned["qa_ids"]),
                    f"The actual speaker notes have no Q&A index on {slide}")
            require(planned["single_claim"] not in notes,
                    f"Speaker notes repeat the whole headline on {slide}")
            all_notes.append(notes)
            slide_tree = ET.fromstring(deck.read(slide))
            all_tables.extend(slide_tree.findall(".//a:tbl", NS))
            if slide_tree.find(".//c:chart", NS) is not None:
                all_charts.extend(related(deck, slide, "chart"))
        require(len(masters) == 1 and len(themes) == 1, "Unexpected master/theme chain")
        require(any(b"127B73" in deck.read(theme) for theme in themes), "Fixture's distinctive theme accent was lost")
        require(any(EXAMPLE.encode() in deck.read(master) for master in masters), "Template's illustrative marker was lost")
        facts = {"deck": str(deck_path), "layouts": len(layouts), "masters": len(masters),
                 "themes": len(themes), "note_pages": len(all_notes), "native_charts": len(all_charts),
                 "native_tables": len(all_tables)}
        if require_visuals:
            require(all_tables and all_charts, "Chinese case must have a native chart and native table")
            cell_texts = {t.text for table in all_tables for t in table.findall(".//a:t", NS)}
            require({"采样间隔（分钟）", "12", "2", "20"} <= cell_texts,
                    "Chinese table does not preserve source units and values")
            for chart in all_charts:
                tree = ET.fromstring(deck.read(chart))
                cached = {t.text for t in tree.findall(".//c:numCache/c:pt/c:v", NS)}
                if {"0.48", "0.31"} <= cached:
                    [datafile] = related(deck, chart, "package")
                    with zipfile.ZipFile(io.BytesIO(deck.read(datafile))) as workbook:
                        worksheet = ET.fromstring(workbook.read("xl/worksheets/sheet1.xml"))
                        values = {node.text for node in worksheet.findall(".//s:c/s:v", NS)}
                    require({"0.48", "0.31"} <= values, "Editable workbook disagrees with cached chart values")
                    break
            else:
                raise AssertionError("Chart cache does not preserve the source experiment values")
        return facts


def inspect_render(directory, expected_pages):
    report = read_json(directory / "render_report.json")
    require(report.get("pdf") and report.get("page_count") == expected_pages,
            "The actual preview PDF must contain all presentation pages")
    pdf_path = directory / report["pdf"]
    with pdf_path.open("rb") as stream:
        require(stream.read(5) == b"%PDF-", "Declared preview is not a PDF")
    tools = report.get("tools", {})
    require(len(report["pngs"]) == expected_pages, "Every slide needs a PNG")
    if tools.get("pdftotext"):
        recovered = subprocess.run([tools["pdftotext"], "-f", "1", "-l", "1", str(pdf_path), "-"],
                                   text=True, capture_output=True, check=True, timeout=20).stdout
        require(EXAMPLE in recovered and "慢漂移" in recovered and "\ufffd" not in recovered,
                "Rendered first page lost the inherited example marker or Chinese content")
    for png in report.get("pngs", []):
        with (directory / png).open("rb") as stream:
            require(stream.read(8) == b"\x89PNG\r\n\x1a\n", "Declared preview is not a PNG")
    return {"render_status": report.get("status"), "render_engine": report.get("engine"),
            "rendered_pages": report.get("page_count"), "pngs": len(report.get("pngs", []))}


def slide_budget(plan, total, maximum, exact=None):
    slides = plan["slides"]
    main = [slide for slide in slides if slide["seconds"] > 0]
    backup = [slide for slide in slides if slide["seconds"] == 0]
    require(0 < len(slides) <= maximum, "Total slide count exceeds the requested cap")
    if exact is not None:
        require(len(slides) == exact, f"Expected {exact} slides, got {len(slides)}")
    require(sum(slide["seconds"] for slide in slides) == total, "Slide seconds do not sum to the requested duration")
    budget = plan["budget"]
    require(all(budget["min_slide_seconds"] <= slide["seconds"] <= budget["max_slide_seconds"] for slide in main),
            "A slide escapes the requested per-slide bounds")
    require(all(slide["single_claim"] and slide["evidence_ids"] and slide["qa_ids"] for slide in slides),
            "A slide is missing its claim, evidence or linked questions")
    require(len({slide["single_claim"] for slide in main}) == len(main), "Main slides contain repeated claims")
    require(all(slide["role"] == "backup" and slide["is_backup"] for slide in backup),
            "Backup pages are indistinguishable from timed presentation pages")
    ordered_arc = [role for slide in main for role in slide["arc_roles"]]
    require(list(dict.fromkeys(ordered_arc)) == ["problem", "insight", "method", "evidence", "limitations", "conclusion"],
            "The presentation lost or reordered its research narrative")
    return main, backup


def rewrite_xml(path, part, update):
    rewritten = path.with_suffix(".new")
    with zipfile.ZipFile(path) as original, zipfile.ZipFile(rewritten, "w", zipfile.ZIP_DEFLATED) as changed:
        root = ET.fromstring(original.read(part))
        update(root)
        for member in original.namelist():
            changed.writestr(member, ET.tostring(root, encoding="utf-8", xml_declaration=True)
                             if member == part else original.read(member))
    rewritten.replace(path)


def squeeze_title(path):
    with zipfile.ZipFile(path) as original:
        [slide, *_] = related(original, "ppt/presentation.xml", "slide")

    def shrink(root):
        for shape in root.findall(".//p:sp", NS):
            if not shape.findall(".//a:t", NS):
                continue
            extent = shape.find("p:spPr/a:xfrm/a:ext", NS)
            if extent is not None:
                extent.set("cy", "1000")
                break
        else:
            raise AssertionError("No editable text box available for the overflow sentinel")

    rewrite_xml(path, slide, shrink)


def check_differences(results):
    short, long = results["reviewer"], results["defense"]
    chinese, limited = results["chinese"], results["limited"]
    require(len(short["main"]) == 6 and not short["backup"], "Reviewer case must use its six timed pages")
    require(len(long["main"]) == 8 and len(long["backup"]) == 2, "Defense case needs eight timed and two backup pages")
    require(len(chinese["backup"]) >= 1, "Chinese deck must carry editable Q&A backup pages")
    require(len(limited["main"]) == 4 and not limited["backup"], "Four-page boundary must preserve its hard cap")
    require(limited["result"]["status"] == "partial", "Unverified ablation must keep an honest partial status")
    constrained = results["limited-time"]
    require(constrained["result"]["status"] == "partial" and constrained["plan"]["metrics"]["unscheduled_seconds"] == 20,
            "An infeasible 300s request must show the planned 280s and the explicit 20s gap")
    require(any(issue.get("kind") == "timing_infeasible" and issue.get("gap_seconds") == 20
                for issue in constrained["plan"]["uncertainty"]), "Missing timing infeasibility explanation")

    def paper_fingerprint(case):
        [source] = [source for source in case["result"]["sources"] if source.get("source_id") == "paper"]
        return source["sha256"]

    require(paper_fingerprint(short) == paper_fingerprint(long), "Audience comparison must use identical source bytes")
    require(paper_fingerprint(short) != paper_fingerprint(limited), "The missing-figure case must actually alter the source packet")

    def background(case):
        main = case["main"]
        return sum(slide["seconds"] for slide in main if slide["role"] in {"problem", "insight"}) / sum(
            slide["seconds"] for slide in main)

    short_background, long_background = background(short), background(long)
    require(short_background > long_background, "Cross-field reviewers need a higher timed background share")
    profiles = {name: read_json(result["destination"] / "audience_brief.json")["content_policy"]
                for name, result in results.items()}
    require(profiles["reviewer"]["target_background_share"] > profiles["defense"]["target_background_share"],
            "Audience policies must assign different background weight")
    require(profiles["reviewer"]["term_density"] == "plain" and profiles["defense"]["term_density"] == "selective",
            "Term policy does not distinguish reviews from specialist talks")
    short_terms = short["plan"]["metrics"]["term_explanations"]
    long_terms = long["plan"]["metrics"]["term_explanations"]
    require(short_terms > long_terms, "Reviewer deck must receive more actual term explanations")
    short_claims = {slide["single_claim"] for slide in short["main"]}
    long_claims = {slide["single_claim"] for slide in long["main"]}
    require(len(short_claims - long_claims) >= 2 and len(long_claims - short_claims) >= 2,
            "The paired decks do not materially differ in page claims")
    require(any("中位数" in claim for claim in long_claims), "Specialist main claims lost their mechanism detail")
    require(any("居中读数" in claim for claim in short_claims), "Cross-field main claims need accessible wording")
    tradeoffs = {name: read_json(result["destination"] / "editorial_tradeoffs.json")["decisions"]
                 for name, result in results.items()}
    by_case = {name: {decision["evidence_id"]: decision["action"] for decision in decisions
                      if not decision.get("element_id")} for name, decisions in tradeoffs.items()}
    require(by_case["reviewer"]["e08"] == "move_to_qa" and by_case["defense"]["e08"] == "retain",
            "The specialist talk needs the baseline comparison on stage and the short talk needs it in Q&A")
    require({"retain", "move_to_qa", "compress_or_omit"} <= set(by_case["reviewer"].values()),
            "The reviewer tradeoffs lack one of the requested editorial decisions")
    require(by_case["limited"]["e12"] == "defer_unverified", "Missing ablation lost its documented decision")
    require(all(decision["source"].get("observed_anchor") and decision["source"]["source_id"] == "paper"
                for decisions in tradeoffs.values() for decision in decisions),
            "Editorial decisions lost their verified source locations")
    limited_text = json.dumps(limited["result"]["uncertainty"], ensure_ascii=False)
    require("消融" in limited_text and "fig" in limited_text,
            "Partial output must record both missing ablation evidence and the absent figure")
    source_phrasings = json.dumps(limited["plan"], ensure_ascii=False)
    require("0.42" not in source_phrasings, "Missing ablation number was smuggled into the plan")
    return {"reviewer_background_share": round(short_background, 3),
            "defense_background_share": round(long_background, 3),
            "reviewer_term_explanations": short_terms, "defense_term_explanations": long_terms,
            "reviewer_baseline_action": by_case["reviewer"]["e08"],
            "defense_baseline_action": by_case["defense"]["e08"],
            "reviewer_distinct_claims": len(short_claims - long_claims),
            "defense_distinct_claims": len(long_claims - short_claims),
            "reviewer_claim_example": next(claim for claim in sorted(short_claims) if "居中读数" in claim),
            "defense_claim_example": next(claim for claim in sorted(long_claims) if "中位数" in claim)}


def check_qa(directory, plan):
    questions = read_json(directory / "qa_prep.json")["questions"]
    require({question["topic"] for question in questions} ==
            {"assumptions", "mechanism", "baselines", "data", "limitations"},
            "Q&A is missing a major defense topic")
    slide_lookup = {slide["slide_id"]: slide for slide in plan["slides"]}
    for question in questions:
        require(question["main_slide_ids"] and question["sources"], "Q&A lost its source or main-page anchor")
        linked = [slide_lookup[key] for key in question["main_slide_ids"] + question["backup_slide_ids"]]
        require(all(question["qa_id"] in slide["qa_ids"] for slide in linked), "Q&A links lost their return mappings")
        for answer in question["answer_points"]:
            for slide in linked:
                identifiers = slide["evidence_ids"]
                if not slide["is_backup"] and identifiers[0] in answer["evidence_ids"]:
                    require(answer["text"] == slide["single_claim"], "Q&A changed its source-matched main slide wording")


def run_sentinels(run_root, results, cases):
    directory = run_root / "negative"
    directory.mkdir()
    base = results["reviewer"]["destination"]
    inputs = cases["reviewer"][0]

    def mutate_plan(output, change):
        path = output / "slide_plan.json"
        plan = read_json(path)
        change(plan["slides"][0])
        write_json(path, plan)

    def timing(output):
        path = output / "slide_plan.json"
        plan = read_json(path)
        plan["slides"][0]["seconds"] += 1
        offset = 0
        for slide in plan["slides"]:
            slide["starts_at_seconds"] = offset
            offset += slide["seconds"]
            slide["ends_at_seconds"] = offset
        write_json(path, plan)

    def language(output):
        def change(slide):
            slide["evidence_strength"] = "unverified_or_missing"
            slide["single_claim"] = "证明了全面优越"
        mutate_plan(output, change)

    def qa_mapping(output):
        def change(slide):
            slide["qa_ids"] = []
        mutate_plan(output, change)

    def overflow(output):
        squeeze_title(only_deck(output))

    def required(output):
        path = output / "result.json"
        result = read_json(path)
        del result["render_report"]
        write_json(path, result)

    def question(change):
        def mutate(output):
            path = output / "qa_prep.json"
            payload = read_json(path)
            change(payload["questions"])
            write_json(path,payload)
        return mutate

    def reserved(output):
        path = output / "result.json"
        write_json(path,{**read_json(path),"unit"+"_id":"reserved"})

    def opc(output):
        rewrite_xml(only_deck(output),"ppt/slideMasters/_rels/slideMaster1.xml.rels",
                    lambda root: root[0].set("Target","absent.xml"))

    def slide(change):
        return lambda out: mutate_plan(out,change)

    def damage(name):
        def corrupt(output):
            with (output/name).open("ab") as handle:
                handle.write(b"tampered")
        return corrupt

    checks = [
        ("per-page",slide(lambda s:s.update(seconds=1)),"per-slide"),
        ("arc",slide(lambda s:s.update(role="method",arc_roles=["method"])),"narrative arc"),
        ("body-number",slide(lambda s:s["body"].append("91234")),"body contains numeric"),
        ("claim-number",slide(lambda s:s.update(single_claim="样本数为91234")),"numeric scope"),
        ("bounded",slide(lambda s:s.update(single_claim="完全证明",evidence_strength="bounded_inference")),"universal"),
        ("repeat",slide(lambda s:s["notes"].append(s["body"][0])),"repeat"),
        ("missing-duration",slide(lambda s:s["notes"].pop(0)),"missing timing"),
        ("missing-index",slide(lambda s:s["notes"].pop()),"mapping in plan"),
        ("missing-topic",question(lambda q:q.pop()),"five question"),
        ("missing-backup",question(lambda q:q[0].update(backup_slide_ids=["absent"])),"invalid Q&A"),
        ("pdf",damage("presentation.pdf"),"fingerprint differs"),
        ("png",damage("previews/slide-001.png"),"fingerprint differs"),
        ("reserved",reserved,"reserved identifier"),
        ("opc",opc,"invalid PPTX|relationship"),

        ("time-over-budget", timing, r"total timing 301s.*budget 300s"),
        ("unverified-overclaim", language, r"overclaim|strength|wording|措辞|证据"),
        ("qa-mapping-missing", qa_mapping, r"q\s*&\s*a|qa[_ -]|questions?|问答"),
        ("editable-text-overflow", overflow, r"overflow|溢出"),
        ("contract-field-missing", required, r"required|contract|必填"),
    ]
    summary = {}
    for name, corrupt, pattern in checks:
        output = directory / name
        shutil.copytree(base, output)
        corrupt(output)
        diagnostic = call(output, "verify", *inputs, expected=1)
        require(re.search(pattern, diagnostic, re.IGNORECASE),
                f"Verify failed for {name} but did not identify the fault:\n{diagnostic}")
        summary[name] = {"exit": 1, "diagnostic": diagnostic.strip()}
        print(f"  {name}: verify exit 1", flush=True)
    return summary


def additional_cases(root, template):
    from rendering import PDF, pdf_pages
    from raster import Raster, IDENTITY, check_preview
    from inputs import numbers, locate, load_context
    from pdf_text import extract_pdf
    require(numbers("1,200 −0.50％") == numbers("1200 -0.5%"),"numeric variants")
    require(numbers("1.2%") != numbers("1.2"),"percent lost")
    require(locate(["a","A micro-\nscope， measurement."],"microscope,measurement。","p. 2, lines 1-2",".pdf"),
            "hyphenated quote lost")
    require(not locate(["rate 12%"],"2%","line 1",".txt"),"number substring accepted")
    doc = (SCRIPTS.parent/"SKILL.md").read_text(encoding="utf-8")
    evidence, values = map(json.loads,re.findall(chr(96)*3+r"json\n(.*?)\n"+chr(96)*3,doc,re.S))
    lines = [item["quote"] for item in evidence["items"]]
    def fixture(name,source,english=True):
        folder = root/name
        folder.mkdir()
        case,task = folder/"case.json",folder/"task.md"
        task.write_text(EXAMPLE,encoding="utf-8")
        write_json(case,{"case_id":"illustrative-"+name,"language":"en-US" if english else "zh-CN",
                         "target":{"goal":"conference oral" if english else "组会进度",
                                   "audience":"specialists" if english else "导师组会",
                                   "max_slides":7 if english else 6,"duration_seconds":300,
                                   "backup_slides":int(english)},
                         "sources":[{"source_id":"paper","path":source}],
                         "starting_deck":str(template),"output_contract":{"required":REQUIRED_RESULT}})
        picture = Raster(360,180)
        for x in (95,245):
            picture.stroke([(x,140),(x,48)],(.08,.45,.5),10,IDENTITY)
            picture.stroke([(x-25,150),(x+25,150)],(.12,.22,.35),23,IDENTITY)
        picture.stroke([(10,65),(350,65)],(.1,.4,.75),3,IDENTITY)
        picture.write(folder/"probe.png")
        return folder, case, task

    def execute(inputs, label, extra=(), empty=False):
        folder,case,task = inputs
        dest = folder/label
        call(dest,"run",case,task,extra=extra,empty=empty)
        call(dest,"verify",case,task,empty=empty)
        result = read_json(dest/"result.json")
        report = read_json(dest/"render_report.json")
        require(result["status"]=="success" and report["status"]=="complete",result["uncertainty"])
        count = len(result["slides"])
        require(pdf_pages(dest/"presentation.pdf")==count==len(report["pngs"]), "preview count")
        require((dest/"presentation.pdf").read_bytes().startswith(b"%PDF-"),"PDF magic")
        for i,name in enumerate(report["pngs"],1):
            require(name==f"previews/slide-{i:03}.png" and check_preview(dest/name),"invalid PNG")
        if empty:
            require(report["engine"]=="stdlib-ooxml-pdf+stdlib_png",report["engine"])
        with zipfile.ZipFile(only_deck(dest)) as archive:
            parts = related(archive,"ppt/presentation.xml","slide")
            pages = [archive.read(part) for part in parts]
            require(any(b"<p:pic>" in page for page in pages),"no native picture")
            require(any(b"<a:tbl>" in page for page in pages),"no native table")
            for page,slide in zip(pages,result["slides"]):
                if slide["is_backup"]:
                    require(b"[Backup]" in page and slide["qa_ids"][0].encode() in page and
                            slide["seconds"]==0,"backup marker")
        print(f"  {label}: {count} slides, {report['engine']}, success",flush=True)
        return result

    inline = fixture("guide","paper.txt")
    folder,case,task = inline
    (folder/"paper.txt").write_text("\n".join(lines),encoding="utf-8")
    payload = read_json(case)
    payload["output_contract"]["required"].extend(values)
    write_json(case,payload)
    write_json(folder/"values.json",values)
    write_json(folder/"evidence.json",evidence)
    extra = ("--evidence",folder/"evidence.json","--contract-values",folder/"values.json")
    result = execute(inline,"inline",extra)
    require(result["rehearsal_file"]=="speaker_notes.md","contract supplement")
    require({v["kind"] for slide in result["slides"] for v in slide["visuals"]}==
            {"image","chart","table","equation"},"inline visuals")
    evidence["items"][3]["visuals"][0]["chart_type"]="line"
    write_json(folder/"evidence.json",evidence)
    execute(inline,"offline-inline",extra,True)

    oral = fixture("oral","paper.pdf")
    folder,case,task = oral
    import zlib
    pdf = PDF()
    for group in [lines[:3],lines[3:]]:
        content = ["BT /F1 11 Tf 50 750 Td"]
        for text in group:
            text = text.replace("−","-")
            content.append(("("+text+") Tj" if text!=lines[3] else "[(Mean ) 0 ("+text[5:]+")] TJ")+" 0 -25 Td")
        stream = pdf.stream(zlib.compress(("\n".join(content)+"\nET").encode()),"/Filter /FlateDecode")
        pdf.pages.append(pdf.add("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 600 800] "
                                 "/Resources << /Font << /F1 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >> >> "
                                 f"/Contents {stream} 0 R >>"))
    pdf.save(folder/"paper.pdf")
    require(extract_pdf(folder/"paper.pdf")[1].splitlines()==lines[3:],"PDF TJ fallback")
    for offline in [False,True]:
        hits = json.loads(call(folder/"lookup","locate",case,task,extra=("--query","paired trials","--source","paper"),empty=offline))
        require(hits[0]["locator"].startswith("p. 2, line ") and hits[0]["quote"].strip()==lines[3],hits)
    for item,alias in zip(evidence["items"],("intro","novelty","architecture","results","risk","summary")):
        item["role"]=alias
        item["quote"]=item["quote"].replace("−","-")
        item.pop("locator")
        item["strength"]="analysis"
    evidence["items"][3].update(hits[0],strength="empirical")
    evidence["items"][4]["evidence_id"]="p"
    evidence["items"][5].pop("strength")
    write_json(folder/"evidence.json",evidence)
    execute(oral,"conference",("--evidence",folder/"evidence.json"))
    notes = read_json(folder/"conference/run_manifest.json")["normalization_notes"]
    require(any("p-2" in n for n in notes),notes)
    evidence["items"][3]["claim"]="Mean error was 45123."
    write_json(folder/"bad.json",evidence)
    require(load_context(case,task,folder/"bad.json")["items"][3]["strength"]=="unverified_or_missing","unsupported number")

    lab = fixture("group","record.md",False)
    folder,case,task = lab
    (folder/"record.md").write_text("夜间读数发生漂移。\n关键假设是参考探头稳定。\n方法采用同步配对。\n"
                                    "实验结果见配对数据。\n局限是只测试了夜间。\n结论需要白天复核。", encoding="utf-8")
    (folder/"readings.csv").write_text("Probe,mV\nA,4\nB,2\n",encoding="utf-8")
    for empty,label in ((False,"group-progress"),(True,"empty-path")):
        result = execute(lab,label,empty=empty)
        for name in ("run_manifest","evidence_map"):
            require(read_json(folder/label/(name+".json"))["extraction_mode"]=="conservative_extraction",name)
        require("4" in str(result["slides"][3]["visuals"]) and "readings" in result["slides"][3]["source_label"],
                "CSV source not bound")


def main():
    with tempfile.TemporaryDirectory(prefix="p04-",dir=OUTPUT_ROOT) as root:
        return suite(Path(root))


def suite(run_root):
    print(f"{EXAMPLE} · outputs under {run_root}", flush=True)
    start = time.monotonic()
    source, evidence = make_material(run_root / "study")
    missing_source, missing_evidence = make_material(run_root / "missing-study", missing_ablation=True)
    template = make_template(run_root)
    reviewer = make_case(run_root / "reviewer", source, evidence, template,
                         goal="基金或项目评审", audience="跨领域基金评委，熟悉应用场景，关注应用收益与样本代表性",
                         seconds=300, slides=6, backups=0)
    defense = make_case(run_root / "defense", source, evidence, template,
                         goal="开题中期答辩", audience="领域同行与导师答辩，熟悉传感器方案，关注创新及基线公平性",
                         seconds=900, slides=10, backups=2, exact=10)
    chinese = make_case(run_root / "chinese", source, evidence, template,
                         goal="组会进度汇报", audience="导师组会，关注校准假设、实验口径和下一站点计划",
                         seconds=600, slides=11, backups=2, exact=11)
    limited = make_case(run_root / "limited", missing_source, missing_evidence, template,
                         goal="基金或项目评审", audience="跨领域评委，关注缺失消融图对项目风险的影响",
                         seconds=300, slides=4, backups=0)
    constrained = make_case(run_root / "limited-time", missing_source, missing_evidence, template,
                            goal="基金或项目评审", audience="跨领域评委，关注缺失消融图对项目风险的影响",
                            seconds=300, slides=4, backups=0, max_slide_seconds=70)

    # Runner assertions below are intentionally stricter than the CLI return code.
    results = {}
    cases = {"reviewer": (reviewer, 300, 6, None), "defense": (defense, 900, 10, 10),
             "chinese": (chinese, 600, 11, 11), "limited": (limited, 300, 4, 4),
             "limited-time": (constrained, 280, 4, 4)}
    for name, (inputs, seconds, maximum, exact) in cases.items():
        destination = run_root / name / "output"
        call(destination, "run", *inputs)
        call(destination, "verify", *inputs)
        result = read_json(destination / "result.json")
        plan = read_json(destination / "slide_plan.json")
        main_slides, backups = slide_budget(plan, seconds, maximum, exact)
        check_qa(destination, plan)
        deck_facts = inspect_deck(destination, template, plan["slides"], name == "chinese")
        deck_facts.update(inspect_render(destination, len(plan["slides"])))
        results[name] = {"destination": destination, "result": result, "plan": plan,
                         "main": main_slides, "backup": backups, "deck_facts": deck_facts}
        if not name.startswith("limited"):
            require(result["status"]=="success",result["uncertainty"])
        if name=="reviewer":
            require(deck_facts["native_charts"] and plan["metrics"]["term_explanations"], "missing chart or terms")
        metrics = plan["metrics"]
        timing = f"{seconds}s" if seconds == metrics["requested_seconds"] else f"{seconds}/{metrics['requested_seconds']}s"
        print(f"  {name}: {len(main_slides)} + {len(backups)} pages, {timing}, {result['status']}", flush=True)

    additional_cases(run_root,template)
    differences = check_differences(results)
    sentinels = run_sentinels(run_root, results, cases)
    summary = {"label": EXAMPLE, "elapsed_seconds": round(time.monotonic() - start, 3),
               "cases": {name: {"status": item["result"]["status"], "main_slides": len(item["main"]),
                                "backup_slides": len(item["backup"]),
                                "slide_seconds": [slide["seconds"] for slide in item["plan"]["slides"]],
                                "unscheduled_seconds": item["plan"]["metrics"]["unscheduled_seconds"],
                                **item["deck_facts"]}
                         for name, item in results.items()}, "audience_comparison": differences,
               "sentinels": sentinels}
    write_json(run_root / "summary.json", summary)
    print(f"PASS · {EXAMPLE} · {len(sentinels)} sentinels · temporary artifacts cleaned on exit")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
