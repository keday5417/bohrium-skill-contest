#!/usr/bin/env python3
"""Index source manuscripts and save a partial writing checkpoint."""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True

from polish_core import (CAPS, STOP_WORDS, WORD, atomic_write, contract_problems, issue,
                         latex_errors, project_contract, read_json, segment)

SUFFIXES = {".txt", ".md", ".markdown", ".tex", ".json", ".pdf"}
LOCATORS = ("path", "file", "file_path", "filepath", "local_path", "relative_path",
            "absolute_path", "mount_path", "pdf_path", "filename")
MATERIAL_KEYS = {"material", "materials", "files", "file", "artifacts", "attachments",
                 "sources", "documents", "document", "manuscript", "manuscripts",
                 "input_file", "input_files", "draft", "drafts"}
CONTEXT_KEYS = {"input", "inputs", "payload", "case_inputs", "materials", "artifacts"}
TARGET_ROLES = {"manuscript", "manuscripts", "draft", "drafts", "target", "polish"}
SUPPORT_ROLES = {"reference", "references", "glossary", "terminology", "rubric", "style", "source",
                 "facts", "style_guide", "background", "guidelines", "constraints", "bibliography"}
TEXT_KEYS = {"text", "original_text", "manuscript_text", "draft_text", "source_text",
             "body", "content", "markdown", "latex", "abstract", "manuscript", "draft"}
SECTION_KEYS = {"sections", "chapters", "paragraphs", "sentences", "segments", "blocks", "abstract",
                "introduction", "methods", "results", "discussion", "conclusion", "limitations"}
VERSION = 1


def file_snapshot(path):
    raw = path.read_bytes()
    return raw, {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def source_entry(path, role):
    raw, fingerprint = file_snapshot(path)
    return raw, {"path": str(path), "role": role, **fingerprint}


def structural_json(value, path=(), inherited=""):
    """Yield prose leaves with their actual keys or array positions."""
    if isinstance(value, str) and value.strip():
        yield {"text": value, "json_path": list(path), "section": inherited}
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from structural_json(item, (*path, index), inherited)
    elif isinstance(value, dict):
        section = value.get("section") or value.get("heading") or value.get("title")
        section = section if isinstance(section, str) else inherited
        map_of_sections = bool(path and path[-1] in ("sections", "chapters"))
        for key, item in value.items():
            label = key.lower().replace("-", "_")
            if label in TEXT_KEYS or label in SECTION_KEYS or map_of_sections:
                name = key if label in SECTION_KEYS or map_of_sections else section
                yield from structural_json(item, (*path, key), name)


def pdf_blocks(path):
    tool = shutil.which("pdftotext")
    if not tool:
        raise ValueError("pdftotext is unavailable. Supply page-traceable extracted text or use the runtime PDF tool.")
    completed = subprocess.run([tool, "-layout", "-enc", "UTF-8", str(path), "-"],
                               capture_output=True, timeout=120, check=False)
    if completed.returncode:
        raise ValueError(f"pdftotext exit {completed.returncode}: "
                         + completed.stderr.decode("utf-8", errors="replace").strip()[:500])
    pages = completed.stdout.decode("utf-8").split("\f")
    if pages and pages[-1] == "":
        pages.pop()
    return [{"text": page, "page": number} for number, page in enumerate(pages, 1)]


def document_blocks(path, raw, extension, inline=None):
    if inline is not None:
        return [{"text": inline}], None, False
    if extension == "pdf":
        return pdf_blocks(path), None, False
    value = raw.decode("utf-8-sig")
    if extension == "json":
        payload = read_json(path)
        return list(structural_json(payload)), payload, False
    return [{"text": value}], None, raw.startswith(b"\xef\xbb\xbf")


def material_candidates(case, root, excluded):
    """Use actual local paths and explicitly typed inline draft text."""
    files, inline, problems = {}, [], []
    unresolved = set()

    def resolve(locator, role, declared):
        if locator.startswith("file://"):
            from urllib.parse import unquote, urlsplit
            uri = urlsplit(locator)
            locator = unquote(uri.path) if uri.netloc in ("", "localhost") else locator
        if "://" in locator or "\0" in locator:
            if declared:
                unresolved.add(locator)
            return
        path = (root / locator).resolve()
        if path not in excluded and path.is_file() and path.suffix.lower() in SUFFIXES:
            if path not in files or files[path] == "candidate" or role == "manuscript":
                files[path] = role
        elif declared and path not in excluded:
            unresolved.add(locator)

    def visit(value, role="candidate", material=False, path=()):
        if isinstance(value, list):
            for idx, item in enumerate(value):
                visit(item, role, material, (*path, idx))
        elif isinstance(value, dict):
            label = value.get("role") or value.get("kind") or value.get("type")
            if isinstance(label, str):
                if label.lower() in TARGET_ROLES:
                    role = "manuscript"
                elif label.lower() in SUPPORT_ROLES:
                    role = "reference"
            locators = [value[key] for key in LOCATORS if isinstance(value.get(key), str)
                        and value[key].strip()]
            if locators:
                # The path can be paired with a friendly filename. Use a real path first.
                resolve(locators[0], role, True)
                return
            for key, item in value.items():
                key_role = "manuscript" if key in TARGET_ROLES else "reference" if key in SUPPORT_ROLES else role
                if key in {"manuscript_text", "draft_text"} and isinstance(item, str) and item.strip():
                    inline.append(((*path, key), item))
                elif material and key_role == "manuscript" and key in TEXT_KEYS and isinstance(item, str):
                    inline.append(((*path, key), item))
                elif key in MATERIAL_KEYS | CONTEXT_KEYS or material and isinstance(item, (dict, list)):
                    visit(item, key_role, key in MATERIAL_KEYS or material, (*path, key))
                elif key in SUPPORT_ROLES and isinstance(item, str) and "\n" not in item and Path(item).suffix.lower() in SUFFIXES:
                    resolve(item, "reference", True)
        elif material and isinstance(value, str) and value.strip():
            is_path = "\n" not in value and (Path(value).suffix.lower() in SUFFIXES or "://" in value)
            if is_path:
                resolve(value, role, True)
            elif role == "manuscript":
                inline.append((path, value))

    visit(case)
    if not files and not inline and not unresolved:
        for path in sorted(root.rglob("*")):
            if path.is_file() and path.suffix.lower() in SUFFIXES and path.resolve() not in excluded:
                files[path.resolve()] = "candidate"
    for locator in sorted(unresolved):
        problems.append(issue("MATERIAL_MISSING", "Declared material is unavailable as a local supported file",
                              locator=locator))
    return files, inline, problems


def term_inventory(units):
    terms, abbreviations, usages = Counter(), [], Counter()
    for unit in units:
        if not unit["editable"]:
            continue
        text = unit["original_text"]
        terms.update(m[0].casefold() for m in WORD.finditer(text) if m[0].casefold() not in STOP_WORDS)
        usages.update(CAPS.findall(text))
        abbreviations.extend({**item, "sentence_id": unit["sentence_id"]}
                             for item in unit["invariants"]["abbreviation_definitions"])
    return {
        "frequent_terms": [{"term": term, "count": count}
                           for term, count in terms.most_common(80) if count > 1],
        "abbreviations": abbreviations,
        "abbreviation_candidates": dict(usages.most_common(80)),
    }


def index_material(path, role, source_id, inline=None, pointer=None):
    extension = path.suffix.lower().lstrip(".") if inline is None else "txt"
    if extension == "markdown":
        extension = "md"
    raw, source = source_entry(path, role)
    source.update(source_id=source_id, format=extension)
    if pointer is not None:
        source["json_path"] = list(pointer)
    if role == "reference":
        return source, None, []
    try:
        blocks, payload, bom = document_blocks(path, raw, extension, inline)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return source, None, [issue("EXTRACTION_FAILED", str(exc), source_id=source_id)]
    if not blocks or not any(block["text"].strip() for block in blocks):
        return source, None, [issue("NO_EDITABLE_TEXT", "No readable manuscript text in this source",
                                   source_id=source_id)]
    warnings = []
    units = []
    for block_no, block in enumerate(blocks):
        source_text = block["text"]
        block_ext = extension if extension != "json" else (
            "tex" if block.get("json_path", [""])[-1:] == ["latex"] else "md"
        )
        block["format"] = block_ext
        if "\ufffd" in source_text:
            warnings.append(issue("SOURCE_U_FFFD", "Input extraction contains U+FFFD. Recover the source text.",
                                  source_id=source_id, block=block_no))
        if extension == "pdf" and not source_text.strip():
            warnings.append(issue("PDF_PAGE_UNREADABLE", "No text extracted on this page. Inspect or OCR the original.",
                                  source_id=source_id, page=block["page"]))
        for problem in latex_errors(source_text, block_ext):
            warnings.append(issue("SOURCE_LATEX", problem, source_id=source_id, block=block_no))
        for unit in segment(source_text, block_ext):
            unit.update(source_id=source_id, block=block_no,
                        sentence_id=f"{source_id}-S{len(units) + 1:04d}")
            if not unit["section"]:
                unit["section"] = block.get("section", "")
            for key in ("page", "json_path"):
                if key in block:
                    unit[key] = block[key]
            units.append(unit)
    return source, {
        "source_id": source_id, "extension": extension, "bom": bom, "target": role == "manuscript",
        "blocks": blocks, "units": units, "json_payload": payload,
        "terminology": term_inventory(units),
    }, warnings


def make_index(args):
    case_id, contract = (None if args.case_json else args.case_id), {}
    sources, documents, errors, warnings = [], [], [], []
    if args.case_json:
        case_path = args.case_json.resolve()
        task_path = (args.task_md or case_path.with_name("task.md")).resolve()
        inline = []
        files = {}
        try:
            case = read_json(case_path)
            if not isinstance(case, dict):
                raise ValueError("case.json must contain an object")
            _, record = source_entry(case_path, "case")
            sources.append(dict(record, source_id="case"))
            supplied_id = case.get("case_id")
            if not isinstance(supplied_id, str) or not supplied_id.strip():
                raise ValueError("Missing or invalid case_id in case.json")
            case_id = supplied_id
            if "output_contract" not in case:
                raise ValueError("Missing output_contract in case.json")
            contract = case["output_contract"]
            if contract is None:
                raise ValueError("Null output_contract in case.json")
            files, inline, problems = material_candidates(case, case_path.parent, {case_path, task_path})
            errors.extend(problems)
            if args.manuscript:
                files = {path: "reference" for path in files}
                inline = []
                for location in args.manuscript:
                    path = (case_path.parent / location).resolve()
                    if path in (case_path, task_path):
                        raise ValueError("--manuscript must point to case material, outside case.json and task.md")
                    files[path] = "manuscript"
            elif not inline and "manuscript" not in files.values():
                candidates = [path for path, role in files.items() if role == "candidate"]
                if len(candidates) == 1:
                    files[candidates[0]] = "manuscript"
                elif candidates:
                    warnings.append(issue("TARGET_AMBIGUOUS",
                                          "Identify the manuscript using case instructions and rerun with --manuscript"))
        except (OSError, ValueError) as exc:
            errors.append(issue("CASE_INPUT", str(exc), path=str(case_path)))
        try:
            raw, record = source_entry(task_path, "task")
            task = raw.decode("utf-8-sig")
            sources.append(dict(record, source_id="task"))
            if not task.strip():
                raise ValueError("Task instructions are empty")
            if "\ufffd" in task:
                raise ValueError("Task instructions contain U+FFFD")
        except (OSError, ValueError) as exc:
            errors.append(issue("TASK_INPUT", str(exc), path=str(task_path)))
    else:
        files = {item.resolve(): "manuscript" for item in args.input}
        inline = []
    inputs = [(path, role, None, None) for path, role in files.items()]
    if inline:
        inputs.extend((case_path, "manuscript", value, pointer) for pointer, value in inline)
    for order, (path, role, value, pointer) in enumerate(inputs, 1):
        source_id = f"M{order:03d}"
        try:
            if path.suffix.lower() not in SUFFIXES:
                raise ValueError(f"Unsupported input extension: {path.suffix or '(none)'}")
            source, document, problems = index_material(path, role, source_id, value, pointer)
            sources.append(source)
            if document:
                documents.append(document)
                warnings.extend(problems)
            elif role == "manuscript":
                errors.extend(problems)
            else:
                warnings.extend(problems)
        except (OSError, ValueError) as exc:
            errors.append(issue("MATERIAL_INPUT", str(exc), path=str(path), source_id=source_id))
    if not inputs and not errors:
        errors.append(issue("MATERIAL_MISSING", "No manuscript inputs were found"))
    return {"version": VERSION, "case_id": case_id, "output_contract": contract, "sources": sources,
            "documents": documents, "warnings": warnings, "errors": errors}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--input", type=Path, action="append", help="Standalone manuscript, repeatable")
    mode.add_argument("--case-json", type=Path)
    parser.add_argument("--task-md", type=Path)
    parser.add_argument("--manuscript", type=Path, action="append", help="Select a Harbor target; repeat as needed")
    parser.add_argument("--case-id", default="standalone")
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--out-dir", type=Path)
    args = parser.parse_args()
    if args.input and (args.task_md or args.manuscript):
        parser.error("--task-md and --manuscript require --case-json")
    if args.input and not args.case_id.strip():
        parser.error("--case-id must be nonempty")
    work = args.work_dir or Path("/app/work" if args.case_json else "work")
    out = args.out_dir or Path("/app/output" if args.case_json else "output")
    index = make_index(args)
    index_path, result_path = work / "manuscript_index.json", out / "result.json"
    targets = [doc for doc in index["documents"] if doc["target"]]
    if not targets and not index["errors"] and not index["warnings"]:
        index["warnings"].append(issue("NO_TARGET", "Review the case and select the actual manuscript"))
    try:
        previous = read_json(index_path) if index_path.is_file() else None
    except (OSError, ValueError):
        previous = None
    atomic_write(index_path, index)
    if previous != index or not result_path.is_file():
        message = "Index saved. The language review and final verification are pending."
        checkpoint = {
            "case_id": index["case_id"], "status": "partial" if index["documents"] else "refused",
            "stage": "indexed", "sources": index["sources"], "change_records": [],
            "uncertainty": [issue("REVIEW_PENDING", message)] + index["errors"] + index["warnings"],
            "output_contract": index["output_contract"],
        }
        project_contract(checkpoint, index["output_contract"], {})
        spec_warnings, _ = contract_problems(checkpoint, index["output_contract"])
        checkpoint["uncertainty"].extend(spec_warnings)
        atomic_write(result_path, checkpoint)
    print(json.dumps({"case_id": index["case_id"], "index": str(index_path),
                      "targets": [doc["source_id"] for doc in targets],
                      "units": sum(len(doc["units"]) for doc in targets),
                      "sources": index["sources"], "warnings": index["warnings"],
                      "errors": index["errors"]}, ensure_ascii=False))
    return int(bool(index["errors"]))


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
