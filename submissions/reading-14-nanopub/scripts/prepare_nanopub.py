#!/usr/bin/env python3
"""Read the actual documents, write an early checkpoint, and index evidence."""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import subprocess
import sys
import time

sys.dont_write_bytecode = True

from nanopub_contract import (INDEX_BINDING, MATERIAL_SUFFIXES, atomic_write, case_documents, directory_locks, file_fingerprint,
                              issue, project_contract, read_json)
from nanopub_source import SourceIndex, json_material, pdf_material, text_material
from pdf_engines import PDFUnavailable
from probe_env import probe


def disk_entry(path):
    return {"path": str(path), **file_fingerprint(path)}


def public_sources(index):
    return [{key: value for key, value in source.items() if key not in {"pages", "engine_diagnostics"}}
            for source in index["sources"]]


def checkpoint(index, output, indexed=None):
    result = {
        "case_id": index["case_id"], "status": "partial" if index["stage"] in {"preparing", "indexed"}
        else "unverifiable", "sources": public_sources(index), "uncertainty": index["issues"],
        "change_records": [{"step": index["stage"], "detail": "Source index preparation and fingerprinting"}],
        "nanopublications": [], "conflicts": [], "artifacts": {},
    }
    if indexed:
        result["source_index_sha256"] = indexed["sha256"]
    defaults = {**result, "assertions": [], "claims": [], "evidence": [], "records": []}
    project_contract(result, index["output_contract"], defaults)
    atomic_write(output / "result.json", result)


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--case-json", type=Path)
    mode.add_argument("--input", type=Path, nargs="+")
    parser.add_argument("--task-md", type=Path)
    parser.add_argument("--work-dir", type=Path, default=Path("/app/work"))
    parser.add_argument("--out-dir", type=Path, default=Path("/app/output"))
    parser.add_argument("--pdf-seconds", type=float, default=150)
    parser.add_argument("--ocr-lang", default="eng")
    args = parser.parse_args()
    if bool(args.case_json) != bool(args.task_md):
        parser.error("--task-md is required with --case-json and belongs to Harbor mode")
    if not 0 < args.pdf_seconds < 600:
        parser.error("--pdf-seconds must be between 0 and 600")
    return args


def clean_error(exc):
    return str(exc).replace("\ufffd", "[undecodable]")[:1400]


def main():
    args = parse_args()
    work, output = args.work_dir.resolve(), args.out_dir.resolve()
    index_path = work / "source_index.json"
    direct = args.input or [args.case_json, args.task_md]
    if any(path.resolve() in {index_path, work / INDEX_BINDING, output / "result.json"} for path in direct):
        raise SystemExit("Input and generated paths must differ")
    work.mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    with directory_locks(work, output):
        return prepare(args, work, output, index_path)


def prepare(args, work, output, index_path):
    index = {
        "schema_version": 1, "case_id": args.input[0].stem if args.input else None,
        "output_contract": {}, "inputs": {}, "stage": "preparing", "sources": [],
        "sections": [], "paragraphs": [], "issues": [],
    }

    def save():
        atomic_write(index_path, index)
        fingerprint = file_fingerprint(index_path)
        atomic_write(work / INDEX_BINDING, fingerprint)
        checkpoint(index, output, fingerprint)

    if args.case_json:
        try:
            case_path = args.case_json.resolve()
            index["inputs"]["case"] = disk_entry(case_path)
            case = read_json(case_path)
            if not isinstance(case, dict):
                raise ValueError("case.json must contain an object")
            index["case_id"] = case.get("case_id")
            index["output_contract"] = case.get("output_contract", {})
            if index["case_id"] is None or index["case_id"] == "":
                raise ValueError("case_id is required")
            if "\ufffd" in repr(case):
                raise ValueError("case.json contains U+FFFD")
            if file_fingerprint(case_path) != {key: index["inputs"]["case"][key] for key in ("sha256", "bytes")}:
                raise ValueError("case.json changed while it was read")
        except (OSError, ValueError, RecursionError) as exc:
            index["issues"].append(issue("CASE_INVALID", clean_error(exc), blocking=True))
            index["stage"] = "unavailable"
            if "\ufffd" in repr(index):
                index.update(case_id=None, output_contract={})
            save()
            return 1
    try:
        if args.case_json:
            task_path = args.task_md.resolve()
            index["inputs"]["task"] = disk_entry(task_path)
            task = task_path.read_text(encoding="utf-8-sig")
            if not task.strip() or "\ufffd" in task:
                raise ValueError("task.md has no usable UTF-8 task text")
            if file_fingerprint(task_path) != {key: index["inputs"]["task"][key] for key in ("sha256", "bytes")}:
                raise ValueError("task.md changed while it was read")
            documents, problems = case_documents(case, case_path.parent, [case_path, task_path],
                                                 [work, output])
            index["issues"].extend({**problem, "blocking": True} for problem in problems)
        else:
            documents = [(path.resolve(), None) for path in dict.fromkeys(args.input)]
    except (OSError, ValueError, RecursionError) as exc:
        index["issues"].append(issue("INPUT_INVALID", clean_error(exc), blocking=True))
        documents = []
    if any(path in {index_path, work / INDEX_BINDING, output / "result.json"} for path, _ in documents):
        raise SystemExit("Material and generated paths must differ")
    checkpoint(index, output)
    index["environment"] = probe()
    deadline = time.monotonic() + args.pdf_seconds

    def remaining(cap=60):
        allowance = deadline - time.monotonic()
        if allowance <= 0:
            raise subprocess.TimeoutExpired("PDF extraction", args.pdf_seconds)
        return min(allowance, cap)

    used = set()
    for number, (path, given_id) in enumerate(dict(documents).items(), 1):
        source_id = given_id or f"source-{number:03d}"
        if source_id in used or "\ufffd" in source_id or re.search(r"[\x00-\x1f]", source_id):
            index["issues"].append(issue("SOURCE_ID_INVALID", f"Invalid or duplicate source_id at material {number}",
                                         blocking=True))
            continue
        used.add(source_id)
        entry = None
        try:
            if path.suffix.lower() not in MATERIAL_SUFFIXES:
                raise ValueError("Expected PDF, Markdown, text or JSON material")
            entry = {"source_id": source_id, **disk_entry(path), "filename": path.name}
            source = SourceIndex(source_id)
            suffix = path.suffix.lower()
            if suffix == ".pdf":
                details = pdf_material(path, source, work, remaining, args.ocr_lang)
            else:
                (json_material if suffix == ".json" else text_material)(path, source)
                details = {"page_count": None}
            if file_fingerprint(path) != {key: entry[key] for key in ("sha256", "bytes")}:
                raise ValueError("Original file changed during extraction")
            entry.update(format=suffix[1:], metadata=source.metadata, metadata_basis=source.metadata_basis,
                         extraction_status="indexed" if source.paragraphs else "unavailable", **details)
            index["sources"].append(entry)
            index["sections"].extend(source.sections)
            index["paragraphs"].extend(source.paragraphs)
            index["issues"].extend(source.issues)
            if not source.paragraphs:
                index["issues"].append(issue("NO_SOURCE_TEXT", "No evidence text could be indexed",
                                             source_id=source_id, blocking=True))
        except (OSError, ValueError, PDFUnavailable, subprocess.SubprocessError, RecursionError) as exc:
            code = (exc.code if isinstance(exc, PDFUnavailable) else "MATERIAL_NOT_FOUND"
                    if isinstance(exc, FileNotFoundError) else "TIME_BUDGET"
                    if isinstance(exc, subprocess.TimeoutExpired) else "EXTRACTION_FAILED")
            if entry:
                index["sources"].append({**entry, "format": path.suffix.lower()[1:], "page_count": None,
                                         "metadata": SourceIndex(source_id).metadata, "metadata_basis": {},
                                         "extraction_status": "unavailable"})
            index["issues"].append(issue(code, clean_error(exc), source_id=source_id, blocking=True))
        index["stage"] = "indexed" if index["paragraphs"] else "unavailable"
        save()
    index["stage"] = "indexed" if index["paragraphs"] else "unavailable"
    save()
    print(f"{index_path}: {len(index['sources'])} source(s), {len(index['paragraphs'])} paragraph(s), "
          f"{sum(len(p['sentences']) for p in index['paragraphs'])} sentence(s), stage={index['stage']}")
    return 0 if index["paragraphs"] else 1


if __name__ == "__main__":
    sys.exit(main())
