#!/usr/bin/env python3
"""Prepare anchored source units and write an early Harbor result checkpoint."""
import argparse
from collections import Counter
from pathlib import Path
import re
import subprocess
import sys

sys.dont_write_bytecode = True

from pdf_engines import PDFUnavailable
from translation_contract import (atomic_write, case_documents, contract_problems, file_fingerprint, issue,
                                  project_contract, read_json)
from translation_source import finalize_units, read_material
from translation_tokens import capture, glossary_candidates, infer_language


def page_range(value):
    match = re.fullmatch(r"([1-9]\d*)(?:-([1-9]\d*))?", value)
    if not match or int(match[1]) > int(match[2] or match[1]):
        raise argparse.ArgumentTypeError("expected a positive page or ascending page range, e.g. 1-2")
    return int(match[1]), int(match[2] or match[1])


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--input", type=Path)
    group.add_argument("--case-json", type=Path)
    parser.add_argument("--task-md", type=Path)
    parser.add_argument("--source-lang", choices=("en", "zh", "auto"))
    parser.add_argument("--target-lang", choices=("en", "zh"))
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--pages", type=page_range, help="inclusive physical PDF page range")
    parser.add_argument("--section", action="append", default=[], help="exact section name or @title")
    parser.add_argument("--unit-id", action="append", default=[], help="exact prepared ID")
    parser.add_argument("--ocr-lang", help="Tesseract language expression, e.g. eng+chi_sim")
    parser.add_argument("--extract-seconds", type=float, default=90, help="PDF extraction budget per file")
    args = parser.parse_args()
    if args.extract_seconds <= 0:
        parser.error("--extract-seconds must be positive")
    if not args.input:
        args.case_json = args.case_json or Path("/input/case.json")
        args.task_md = args.task_md or args.case_json.with_name("task.md")
    args.out_dir = args.out_dir or (None if args.input else Path("/app/output"))
    if args.out_dir is None:
        parser.error("standalone mode requires --out-dir")
    args.work_dir = args.work_dir or (args.out_dir if args.input else Path("/app/work"))
    return args


def language_setting(case, key):
    aliases = {
        "source_lang": ("source_language", "sourceLanguage", "from_language"),
        "target_lang": ("target_language", "targetLanguage", "to_language"),
    }
    translations = case.get("translation", {})
    aliases_for_values = {"en": "en", "zh": "zh", "zh-cn": "zh", "zh-hans": "zh",
                          "english": "en", "英文": "en", "英语": "en", "chinese": "zh",
                          "中文": "zh", "汉语": "zh", "简体中文": "zh", "auto": "auto"}
    for container in (case, translations):
        if isinstance(container, dict):
            for name in (key, *aliases[key]):
                value = container.get(name)
                if isinstance(value, str) and value.strip().casefold() in aliases_for_values:
                    return aliases_for_values[value.strip().casefold()]
    return None


def checkpoint(prepared, out):
    status = ("refused" if prepared["refused"] else "partial" if prepared["units"] or prepared["phase"] == "starting"
              else "unverifiable")
    note = ([] if status in {"refused", "unverifiable"} else [
        issue("TRANSLATION_PENDING", "Source checkpoint saved; translation and final verification are pending")])
    result = {"case_id": prepared["case_id"], "status": status, "sources": prepared["sources"],
              "uncertainty": [*prepared["issues"], *note],
              "change_records": [{"action": "prepare", "phase": prepared["phase"],
                                  "unit_count": len(prepared["units"])}],
              "handoff_points": [item for item in prepared["issues"] if item.get("blocking")] + note}
    available = {"translations": [], "translation_units": [], "bilingual_alignment": [],
                 "glossary": [], "unit_count": len(prepared["units"]), "translated_count": 0,
                 "source_lang": prepared["source_lang"], "target_lang": prepared["target_lang"]}
    project_contract(result, prepared["output_contract"], available)
    result["uncertainty"].extend(contract_problems(result, prepared["output_contract"]))
    atomic_write(out / "result.json", result)


def load_case(args):
    if args.input:
        return args.input.stem, {}, [(args.input, None)], [], False
    case, problems, task = {}, [], ""
    try:
        case = read_json(args.case_json)
        if not isinstance(case, dict):
            raise ValueError("case.json must contain an object")
    except (OSError, ValueError) as exc:
        case = {}
        problems.append(issue("CASE_UNREADABLE", str(exc), blocking=True))
    try:
        task = args.task_md.read_text(encoding="utf-8-sig")
        if not task.strip():
            raise ValueError("task.md is empty")
    except (OSError, ValueError) as exc:
        problems.append(issue("TASK_UNREADABLE", str(exc), blocking=True))
    identifier = case.get("case_id")
    if type(identifier) not in (int, str) or isinstance(identifier, str) and not identifier.strip():
        problems.append(issue("CASE_ID_UNAVAILABLE", "case.json must supply the case_id", blocking=True))
    fatal = bool(problems)
    paths = []
    if not fatal:
        try:
            paths, missing = case_documents(case, args.case_json.parent, {args.case_json, args.task_md})
            problems.extend({**item, "blocking": True} for item in missing)
        except (OSError, ValueError) as exc:
            problems.append(issue("MATERIAL_LOCATION_INVALID", str(exc), blocking=True))
    return identifier, case, paths, problems, fatal


def scope_units(units, args):
    selected, unmatched = [], []
    sections = {section.casefold() for section in args.section}
    ids = set(args.unit_id)
    for unit in units:
        if sections and unit["section"].casefold() not in sections and not (
            "@title" in sections and unit["kind"] == "title"
        ):
            continue
        if not ids or unit["unit_id"] in ids:
            selected.append(unit)
    for section in sorted(sections):
        if not any(unit["section"].casefold() == section or section == "@title" and unit["kind"] == "title"
                   for unit in units):
            unmatched.append(f"section:{section}")
    unmatched.extend(sorted(ids - {unit["unit_id"] for unit in selected}))
    return selected, unmatched


def prepare(args):
    args.out_dir.mkdir(parents=True, exist_ok=True)
    args.work_dir.mkdir(parents=True, exist_ok=True)
    case_id, case, paths, issues, refused = load_case(args)
    generated = {args.out_dir / "result.json", *(
        args.work_dir / name for name in ("translation_units.json", "glossary_draft.json", "protected_tokens.json")
    )}
    inputs = {path.resolve() for path, _ in paths}
    inputs.update(path.resolve() for path in (args.case_json, args.task_md) if path)
    if inputs & {path.resolve() for path in generated}:
        print("refused: preparation outputs would overwrite a source or case input", file=sys.stderr)
        return 1
    source_lang = args.source_lang or language_setting(case, "source_lang") or "auto"
    target_lang = args.target_lang or language_setting(case, "target_lang")
    if target_lang == "auto":
        target_lang = None
    if args.input and target_lang is None:
        issues.append(issue("TARGET_LANGUAGE_REQUIRED", "Standalone mode requires --target-lang", blocking=True))
        refused = True

    prepared = {"format_version": 1, "phase": "starting", "case_id": case_id, "source_lang": source_lang,
                "target_lang": target_lang, "sources": [], "units": [], "issues": issues, "refused": refused,
                "output_contract": case.get("output_contract"), "scope": {
                    "pages": list(args.pages) if args.pages else None, "sections": args.section,
                    "unit_ids": args.unit_id}}
    # A fresh generation invalidates any prior alignment before potentially slow extraction.
    checkpoint(prepared, args.out_dir)
    atomic_write(args.work_dir / "translation_units.json", prepared)

    ids, units = set(), []
    if not refused:
        for index, (path, source_id) in enumerate(paths, 1):
            source_id = source_id or f"S{index:02d}"
            if source_id in ids:
                issues.append(issue("SOURCE_ID_DUPLICATE", "Two material files use the same source_id",
                                    source_id=source_id, path=str(path), blocking=True))
                continue
            ids.add(source_id)
            source = {"source_id": source_id, "path": str(path.resolve()), "filename": path.name,
                      "format": path.suffix.lower().lstrip(".")}
            try:
                if not path.is_file():
                    raise FileNotFoundError(str(path))
                fingerprint = file_fingerprint(path)
                source.update(fingerprint)
                prepared["sources"].append(source)
                if source["format"] not in {"pdf", "md", "txt", "json"}:
                    raise ValueError("Unsupported material type")
                if args.pages and source["format"] != "pdf":
                    issues.append(issue("PAGE_SCOPE_NOT_APPLICABLE", "Physical page scope requires PDF",
                                        source_id=source_id, blocking=True))
                    continue
                if fingerprint["bytes"] == 0:
                    raise ValueError("Empty source file")
                extracted, problems = read_material(path.resolve(), source, args.work_dir, args)
                if file_fingerprint(path) != fingerprint:
                    issues.append(issue("SOURCE_FINGERPRINT_MISMATCH", "Material changed during extraction",
                                        source_id=source_id, path=str(path), blocking=True))
                if not extracted and not problems:
                    problems = [issue("MATERIAL_EMPTY", "No translatable source text", blocking=True)]
                issues.extend({**item, "source_id": source_id} for item in problems)
                units.extend(finalize_units(extracted, source_id, source_lang))
            except (OSError, ValueError, PDFUnavailable, subprocess.SubprocessError) as exc:
                code = (exc.code if isinstance(exc, PDFUnavailable) else
                        "MATERIAL_NOT_FOUND" if isinstance(exc, FileNotFoundError) else "MATERIAL_UNREADABLE")
                issues.append(issue(code, str(exc)[:700], source_id=source_id, path=str(path), blocking=True))
    if not refused and not units and issues and all(
        item["code"] in {"MATERIAL_NOT_FOUND", "MATERIAL_AMBIGUOUS"} for item in issues
    ):
        prepared["refused"] = True

    selected, unmatched = scope_units(units, args)
    if unmatched:
        issues.append(issue("SCOPE_UNMATCHED", "Requested section or unit is unavailable",
                            scope=unmatched, blocking=True))
    fragments = [unit for unit in selected if unit.get("source_fragment")]
    for unit in fragments:
        issues.append(issue("SOURCE_FRAGMENT", unit["source_fragment"], unit_id=unit["unit_id"],
                            source_id=unit["source_id"], page=unit["page"], blocking=True))
    language_counts = Counter(unit["source_lang"] for unit in selected if unit["kind"] not in {
        "formula", "reference", "metadata", "table_row"})
    if source_lang == "auto":
        source_lang = next((key for key, _ in language_counts.most_common() if key in {"en", "zh"}), "auto")
    if selected and not target_lang:
        if source_lang in {"en", "zh"}:
            target_lang = {"en": "zh", "zh": "en"}[source_lang]
            issues.append(issue("TARGET_LANGUAGE_INFERRED", "Confirm target against task.md",
                                target_lang=target_lang, blocking=False))
        else:
            issues.append(issue("TARGET_LANGUAGE_UNRESOLVED", "Set the requested target explicitly",
                                blocking=True))
    if language_counts.get("mixed") or language_counts.get("en") and language_counts.get("zh"):
        issues.append(issue("SOURCE_LANGUAGE_MIXED", "Review language per unit and preserve already-target prose",
                            counts=dict(language_counts), blocking=False))

    prepared.update(units=selected, source_lang=source_lang, target_lang=target_lang, phase="prepared")
    glossary = glossary_candidates(selected)
    tokens = {unit["unit_id"]: capture(unit["source_text"], unit["kind"]) for unit in selected}
    atomic_write(args.work_dir / "glossary_draft.json", glossary)
    atomic_write(args.work_dir / "protected_tokens.json", tokens)
    atomic_write(args.work_dir / "translation_units.json", prepared)
    checkpoint(prepared, args.out_dir)
    phase = "refused" if prepared["refused"] else "prepared" if selected else "unverifiable"
    print(f"{phase}: {len(selected)} unit(s), "
          f"{len(paths)} material(s), {len(issues)} source issue(s)")
    return 0 if selected and not prepared["refused"] else 1


if __name__ == "__main__":
    sys.exit(prepare(cli()))
