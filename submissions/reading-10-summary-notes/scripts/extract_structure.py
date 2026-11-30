#!/usr/bin/env python3
"""Index the actual material and write an incremental, contract-shaped checkpoint."""
from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
import re
import subprocess
import sys
import time
import unicodedata

from note_structure import extract_document
from notes_contract import (
    MATERIAL_SUFFIXES, atomic_write, case_documents, contract_problems, file_fingerprint,
    issue, project_contract, read_json,
)
from pdf_engines import PDFUnavailable, garbled_ratio

CORE_FIELDS = {
    "case_id", "status", "sources", "uncertainty", "change_records", "handoff_points",
    "title", "abstract", "section_summaries", "paper_card", "additional_paper_cards",
    "knowledge_points", "artifacts",
}
ARTIFACTS = {
    "structured_notes": "structured_notes.md", "paper_card": "paper_card.json",
    "knowledge_points": "knowledge_points.json", "notes_verification": "notes_verification.json",
}
SCOPE_CLAUSE = re.compile(r"[。！？；;，,\n]+|(?<=[.!?])(?=\s|$)")
FULL_SUMMARY = re.compile(
    r"逐[章节]\s*(?:总结|摘要|概括|梳理|整理|归纳)"
    r"|(?:总结|摘要|概括|覆盖|梳理|归纳|笔记)[^，。；\n]{0,20}(?:全文|全篇|全[部文篇]各?章节|整[篇份]|每[个一]?[章节]|所有章节)"
    r"|(?:全文|全篇|整[篇份]|全[部文篇]各?章节|每[个一]?[章节]|所有章节)[^，。；\n]{0,20}(?:总结|摘要|概括|梳理|归纳|笔记)"
    r"|(?:summari[sz]\w*|summary|notes|cover\w*|outline)[^.?!;\n]{0,45}"
    r"\b(?:all (?:the )?(?:sections|chapters)|every (?:section|chapter)|(?:entire|whole|full) "
    r"(?:paper|article|document|text)|section[- ]by[- ]section)\b"
    r"|\b(?:all (?:the )?(?:sections|chapters)|every (?:section|chapter)|(?:entire|whole|full) "
    r"(?:paper|article|document|text))\b[^.?!;\n]{0,45}(?:summari[sz]\w*|summary|notes|cover\w*|outline)",
    re.I,
)
NARROW_SUMMARY = re.compile(
    r"^(?:请\s*)?(?:只|仅)(?:需|需要|允许)?\s*(?:总结|概括|归纳|摘要|覆盖|限于|限)\s*(?P<zh>.+)"
    r"|^(?:请\s*)?(?:只|仅)(?:对|围绕)\s*(?P<zh_target>.+?)\s*(?:做|进行)(?:章节)?(?:总结|摘要|概括)"
    r"|^(?:please\s+)?(?:only\s+summari[sz]e|summari[sz]e\s+only|"
    r"only\s+cover|cover\s+only|limit\s+(?:the\s+)?(?:section\s+)?(?:summary|summaries|notes)\s+to)"
    r"\s+(?P<en>.+)",
    re.I,
)


def contract_values(skeleton, result):
    return {
        **result,
        "publication_identity": (skeleton["sources"][0].get("publication_identity")
                                 if skeleton["sources"] else None),
    }


def checkpoint(skeleton, output):
    lead = skeleton["sources"][0] if skeleton["sources"] else {}
    stage = skeleton["extraction_status"]
    result = {
        "case_id": skeleton["case_id"], "status": stage, "sources": skeleton["sources"],
        "uncertainty": list(skeleton["issues"]), "change_records": [
            {"step": "extract_structure", "detail": "已记录当前可定位的材料结构和输入指纹"}
        ],
        "handoff_points": ["核查实际材料及解析问题，再填写有锚点的笔记。"],
        "title": lead.get("title"), "abstract": lead.get("abstract"),
        "section_summaries": [], "paper_card": {}, "additional_paper_cards": [],
        "knowledge_points": [], "artifacts": {},
    }
    project_contract(result, skeleton["output_contract"], contract_values(skeleton, result),
                     protected=CORE_FIELDS - {"artifacts"})
    result["uncertainty"].extend(contract_problems(result, skeleton["output_contract"]))
    atomic_write(output / "result.json", result)


def save(skeleton, work, output):
    atomic_write(work / "section_skeleton.json", skeleton)
    checkpoint(skeleton, output)


def read_inputs(args, skeleton):
    if args.input:
        path = args.input.resolve()
        skeleton["case_id"] = path.stem
        if not path.is_file() or path.suffix.lower() not in MATERIAL_SUFFIXES:
            raise ValueError("Standalone input must be an existing PDF, Markdown, TXT or JSON file")
        return [(path, None)], ""

    case_path = args.case_json.resolve()
    task_path = (args.task_md or (case_path.parent / "task.md")).resolve()
    inputs, issues = skeleton["inputs"], skeleton["issues"]
    try:
        case = read_json(case_path)
        inputs["case"] = {"path": str(case_path), **file_fingerprint(case_path)}
        if not isinstance(case, dict):
            raise ValueError("case.json must be an object")
    except (OSError, ValueError) as exc:
        case = {}
        issues.append(issue("CASE_INVALID", str(exc), blocking=True))
    skeleton["case_id"] = case.get("case_id")
    skeleton["output_contract"] = case.get("output_contract")
    if skeleton["case_id"] is None or isinstance(skeleton["case_id"], str) and not skeleton["case_id"].strip():
        issues.append(issue("CASE_ID_MISSING", "case.json has no usable case_id", blocking=True))
    if skeleton["output_contract"] is None:
        issues.append(issue("OUTPUT_CONTRACT_MISSING", "case.json has no output_contract", blocking=True))
    try:
        task = task_path.read_text(encoding="utf-8-sig")
        inputs["task"] = {"path": str(task_path), **file_fingerprint(task_path)}
        if not task.strip():
            raise ValueError("task.md is empty")
    except (OSError, ValueError) as exc:
        task = ""
        issues.append(issue("TASK_INVALID", str(exc), blocking=True))
    if not case:
        return [], task
    generated = ("result.json", "section_skeleton.json", *ARTIFACTS.values())
    excluded = [case_path, task_path, *(path / name for path in (args.work_dir, args.out_dir)
                                        for name in generated)]
    documents, problems = case_documents(case, case_path.parent, excluded, (args.work_dir, args.out_dir))
    issues.extend({**problem, "blocking": True} for problem in problems)
    return documents, task


def scope_instruction(task, quote, sections, selected):
    if not quote or quote not in task:
        return "Supply a verbatim, complete limiting clause from task.md"
    def clean_clause(clause):
        return re.sub(r"^(?:[>*+-]|\d+[.)])\s+", "", clause.strip()).strip("。！？；;，,.!?")

    clauses = [clean_clause(clause) for clause in SCOPE_CLAUSE.split(task)]
    if any(FULL_SUMMARY.search(clause) for clause in clauses):
        return "task.md requests whole-document or all-section coverage"
    quote_clause = clean_clause(quote)
    match = NARROW_SUMMARY.fullmatch(quote_clause) if quote_clause in clauses else None
    if not match:
        return "Quote a complete instruction expressly limiting the section summary"

    def normalize(value):
        value = unicodedata.normalize("NFKC", value).casefold().strip()
        value = re.sub(r"^(?:the\s+|(?:本文|论文|文章)(?:的)?)", "", value)
        value = re.sub(r"\s+(?:section|chapter)$|\s*(?:一节|这一节|章节|一章|节|章)$", "", value)
        return " ".join(value.strip(' "`“”‘’《》').split())

    target = match["zh"] or match["zh_target"] or match["en"]
    names = [normalize(target)] if len(selected) == 1 else [
        normalize(part) for part in re.split(r"\s+and\s+|、|与|和", target, flags=re.I)
    ]
    aliases = {}
    for key, section in sections.items():
        title, number = section["title"], section.get("number")
        choices = {normalize(value) for value in (title, key, section["section_id"])}
        if number:
            choices.update(normalize(value) for value in
                           (number, f"{number} {title}", f"第 {number} 节", f"section {number}"))
            choices.add(f"第{number}")
        aliases[key] = choices
    matches = [{key for key, choices in aliases.items() if name in choices} for name in names]
    if (len(matches) != len(selected) or any(len(keys) != 1 for keys in matches)
            or set().union(*matches) != selected.keys()):
        return "The limiting clause must explicitly name the selected section(s)"
    return None


def resolve_scope(skeleton, selections, task, quote, harbor):
    all_sections = {f'{section["source_id"]}:{section["section_id"]}': section
                    for section in skeleton["sections"]}
    if selections:
        unknown = [value for value in selections if value not in all_sections]
        selected = {key: section for key, section in all_sections.items() if key in selections}
        reason = "Unknown selected section" if unknown else (
            scope_instruction(task, quote, all_sections, selected) if harbor else None)
        if reason:
            skeleton["issues"].append(issue(
                "INVALID_NOTE_SCOPE", reason,
                unresolved_sections=unknown, blocking=True))
        else:
            skeleton["scope"] = {
                "mode": "explicit_sections", "task_quote": quote,
                "sections": list(selected),
            }
            return
    skeleton["scope"] = {"mode": "whole_material", "task_quote": None,
                         "sections": [key for key, section in all_sections.items()
                                      if section["required_summary"]]}


def extract_one(path, source_id, args, skeleton, remaining):
    source = {"source_id": source_id, "path": str(path), "format": path.suffix[1:].lower()}
    try:
        source.update(file_fingerprint(path))
        skeleton["sources"].append(source)
        structure, details, problems = extract_document(path, source_id, args.work_dir, remaining,
                                                        args.ocr_lang)
        # Raw glyphs stay in the index for review. An unreliable title or abstract stays empty.
        for key in ("title", "abstract"):
            if details.get(key) and garbled_ratio(details[key]):
                details[key] = None
        for key in ("pages", "engine_diagnostics"):
            if key in details:
                skeleton["diagnostics"].setdefault(source_id, {})[key] = details.pop(key)
        source.update(details)
        skeleton["sections"].extend(structure.sections)
        skeleton["paragraphs"].extend(structure.units)
        skeleton["issues"].extend(problems)
    except (OSError, ValueError, PDFUnavailable, subprocess.SubprocessError) as exc:
        code = exc.code if isinstance(exc, PDFUnavailable) else "MATERIAL_UNREADABLE"
        # Engine errors may echo malformed source bytes. Keep diagnostics readable.
        detail = str(exc).replace(chr(0xfffd), "[undecodable]")
        skeleton["issues"].append(issue(code, detail, source_id=source_id, blocking=True))
        if source in skeleton["sources"]:
            source["read_error"] = code


def make_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--input", type=Path)
    mode.add_argument("--case-json", type=Path)
    parser.add_argument("--task-md", type=Path)
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--ocr-lang", help="Tesseract language code(s), e.g. eng+chi_sim")
    parser.add_argument("--time-budget", type=float, default=165, metavar="SECONDS")
    parser.add_argument("--section", action="append", default=[], metavar="SOURCE_ID:SECTION_ID")
    parser.add_argument("--scope-quote", help="Verbatim task.md instruction supporting --section")
    return parser


def main():
    parser = make_parser()
    args = parser.parse_args()
    if not 0 < args.time_budget < float("inf"):
        parser.error("--time-budget must be positive and finite")
    if args.input and args.task_md:
        parser.error("--task-md requires --case-json")
    args.out_dir = args.out_dir.resolve()
    args.work_dir = (args.work_dir or args.out_dir).resolve()
    for directory in (args.work_dir, args.out_dir):
        directory.mkdir(parents=True, exist_ok=True)
    skeleton = {
        "schema_version": 1, "case_id": None, "output_contract": None, "extraction_status": "partial",
        "stage": "reading_materials", "inputs": {}, "sources": [], "sections": [], "paragraphs": [],
        "scope": {"mode": "whole_material", "task_quote": None, "sections": []},
        "issues": [], "diagnostics": {},
    }
    try:
        documents, task = read_inputs(args, skeleton)
    except (OSError, ValueError) as exc:
        documents, task = [], ""
        skeleton["issues"].append(issue("INPUT_INVALID", str(exc), blocking=True))
    save(skeleton, args.work_dir, args.out_dir)
    deadline = time.monotonic() + args.time_budget

    def remaining(cap=None):
        left = deadline - time.monotonic()
        if left <= 0:
            raise subprocess.TimeoutExpired("PDF extraction", args.time_budget)
        return min(left, cap) if cap is not None else left

    supplied = Counter(identifier for _, identifier in documents if identifier)
    used = set(supplied)
    for index, (path, identifier) in enumerate(documents, 1):
        if identifier and supplied[identifier] == 1 and ":" not in identifier:
            source_id = identifier
        else:
            source_id = f"source-{index}"
            while source_id in used:
                source_id += "-material"
            used.add(source_id)
        extract_one(path, source_id, args, skeleton, remaining)
        save(skeleton, args.work_dir, args.out_dir)

    resolve_scope(skeleton, args.section, task, args.scope_quote, bool(args.case_json))
    skeleton["stage"] = "ready_for_notes"
    if not skeleton["paragraphs"]:
        skeleton["extraction_status"] = ("refused" if not skeleton["sources"] or
                                          all(source.get("read_error") == "ENCRYPTED"
                                              for source in skeleton["sources"]) else "unverifiable")
    save(skeleton, args.work_dir, args.out_dir)
    counts = Counter(unit["kind"] for unit in skeleton["paragraphs"])
    print(f"{skeleton['extraction_status']} {skeleton['case_id']!r}: {len(skeleton['sources'])} sources, "
          f"{len(skeleton['sections'])} sections, {dict(counts)}; {args.work_dir / 'section_skeleton.json'}")
    return int(not skeleton["paragraphs"])


if __name__ == "__main__":
    sys.exit(main())
