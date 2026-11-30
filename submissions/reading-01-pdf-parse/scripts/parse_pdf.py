#!/usr/bin/env python3
"""Extract evidence-backed elements from scientific PDFs in CLI or Harbor mode."""
from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys
import time

sys.dont_write_bytecode = True

from pdf_contract import (
    CONTRACT_WARNING_CODES, FIELD_ISSUE_CODES, RESULT_LISTS, atomic_write, case_documents,
    fingerprint, issue, project_contract, read_json,
)
from pdf_engines import PDFUnavailable, extract_native, needs_native_fallback, recover_pages
from pdf_layout import caption_match
from pdf_structure import parse_structure

SCHEMA_VERSION = 1
OUTPUTS = ("result.json", "parsed_document.json", "parsed_document.md", "tables.json", "quality_report.json")

ACTIONABLE = {
    "HIGH_GARBLED_RATIO", "NO_COORDINATES", "IMAGE_OR_UNRESOLVED_TABLE", "LOW_OCR_CONFIDENCE",
    "GARBLED_GLYPHS", "EQUATION_GLYPHS_UNCERTAIN", "NO_EXTRACTED_TEXT",
    "OCR_TIMEOUT", "OCR_FAILED", "OCR_UNAVAILABLE", "OCR_LANGUAGE_UNAVAILABLE",
    "OCR_NO_IMPROVEMENT", "PAGE_EXTRACT_ERROR", "TIME_BUDGET", "LAYOUT_EXTRACT_ERROR",
}
FATAL_INPUT = {
    "PDF_NOT_FOUND", "PDF_AMBIGUOUS", "CASE_INVALID", "PDF_HEADER_INVALID", "ENCRYPTED",
    "CASE_ID_MISSING", "OUTPUT_CONTRACT_MISSING", "TASK_UNAVAILABLE",
}


def markdown_document(documents, result):
    rows = ["# Parsed PDF", "", f"**Status** `{result['status']}`", ""]
    for doc in documents:
        title = doc["metadata"].get("title")
        rows.extend([f"# {title['text'] if title else doc['filename']}", ""])
        blocks = {item["block_id"]: (field, item)
                  for field in ("paragraphs", "sections", "tables", "figures", "equations")
                  for item in doc[field]}
        for page in doc["pages"]:
            printed = f" (printed {page['printed_page']})" if page["printed_page"] else ""
            rows.extend([f"### PDF page {page['page']}{printed}", ""])
            for block_id in page["element_order"]:
                field, block = blocks[block_id]
                rows.extend([f"<!-- {block_id} ({block['column']}) -->"])
                if field == "sections":
                    rows.append(f"{'#' * min(6, block['level'] + 2)} {block['text']}")
                elif field == "tables":
                    if block["caption"]:
                        rows.append(block["caption"]["text"])
                    if block.get("panel"):
                        rows.append(block["panel"])
                    rows.extend(["", block["markdown"] or "*Cell structure requires source review.*"])
                else:
                    rows.append(block["text"])
                rows.append("")
            for field in ("footnotes", "references", "headers_footers"):
                units = [unit for unit in doc[field] if unit["page"] == page["page"]]
                if units:
                    rows.extend([f"#### {field.replace('_', ' ').capitalize()}", ""])
                for unit in units:
                    rows.append(f"<!-- {unit['block_id']} -->")
                    rows.append(unit["text"])
                    rows.append("")
    if result["handoff_points"]:
        rows.extend(["## Review", ""])
        rows.extend(f"- `{item['code']}` {item['detail']}" for item in result["handoff_points"])
    return "\n".join(rows) + "\n"


def save_outputs(folder, case_id, contract, documents, sources, problems, diagnostics, stage, start,
                 task_notes=()):
    uncertainty = list(problems)
    handoff_points = list(problems)
    for doc in documents:
        for page in doc["pages"]:
            for flag in page["flags"]:
                located = issue(flag["code"], flag["detail"], source_id=doc["source_id"], page=page["page"])
                uncertainty.append(located)
                if flag["code"] in ACTIONABLE:
                    handoff_points.append(located)
        for field, code in (("tables", "CHECK_TABLE_GRID"), ("equations", "CHECK_EQUATION_SYMBOLS")):
            for unit in doc[field]:
                if unit["review_required"] and unit.get("status") != "caption_only":
                    handoff_points.append(issue(code, f"Compare {unit['block_id']} with the source region",
                                                source_id=doc["source_id"], page=unit["page"],
                                                block_id=unit["block_id"], bbox=unit["bbox"]))
    handoff_points.extend(task_notes)
    line_count = sum(page["line_count"] for doc in documents for page in doc["pages"])
    if stage != "finished":
        status = "partial"
        uncertainty.append(issue("IN_PROGRESS", f"Evidence saved at stage {stage}"))
    elif line_count:
        status = "partial" if problems or any(item["code"] in ACTIONABLE for item in handoff_points) else "success"
    elif documents or any(item["code"] not in FATAL_INPUT for item in problems):
        status = "unverifiable"
    else:
        status = "refused"
    summaries = [
        {"source_id": doc["source_id"], "filename": doc["filename"], "page_count": len(doc["pages"]),
         **doc["metadata"]} for doc in documents
    ]
    result = {
        "schema_version": SCHEMA_VERSION, "case_id": case_id, "status": status,
        "document_summary": {"document_count": len(documents),
                             "page_count": sum(len(doc["pages"]) for doc in documents),
                             "documents": summaries},
        **{field: [item for doc in documents for item in doc[field]] for field in RESULT_LISTS},
        "sources": sources, "uncertainty": uncertainty, "handoff_points": handoff_points,
        "change_records": [
            {"stage": "input", "action": "Read case/task and resolve PDF materials"},
            {"stage": stage, "action": "Save extracted evidence, quality and contract coverage",
             "documents_processed": len(documents)},
        ],
        "artifacts": {"document_json": OUTPUTS[1], "document_markdown": OUTPUTS[2],
                      "tables_json": OUTPUTS[3], "quality_report": OUTPUTS[4]},
    }
    project_contract(result, contract, documents)
    for item in result["uncertainty"]:
        if item["code"] in FIELD_ISSUE_CODES | CONTRACT_WARNING_CODES:
            field_list = ", ".join(item.get("fields", [])[:15])
            handoff_points.append({**item, "detail": f"{item['detail']} ({field_list})" if field_list
                                   else item["detail"]})
    quality = {
        "schema_version": SCHEMA_VERSION, "case_id": case_id, "status": result["status"], "stage": stage,
        "elapsed_seconds": round(time.monotonic() - start, 3), "output_contract": contract,
        "pages": [{**page, "source_id": doc["source_id"]} for doc in documents for page in doc["pages"]],
        "engine_diagnostics": diagnostics, "issues": uncertainty, "handoff_points": handoff_points,
    }
    atomic_write(folder / OUTPUTS[1], {"schema_version": SCHEMA_VERSION, "case_id": case_id,
                                      "documents": documents})
    atomic_write(folder / OUTPUTS[2], markdown_document(documents, result), is_json=False)
    atomic_write(folder / OUTPUTS[3], {"schema_version": SCHEMA_VERSION, "case_id": case_id,
                                      "tables": result["tables"],
                                      "table_groups": [group for doc in documents for group in
                                                       doc["table_groups"]]})
    atomic_write(folder / OUTPUTS[4], quality)
    atomic_write(folder / OUTPUTS[0], result)
    return result


def validate_pdf(path):
    with path.open("rb") as stream:
        signature = stream.read(1024)
    if b"%PDF-" not in signature:
        raise PDFUnavailable("PDF_HEADER_INVALID", "File is empty or lacks a PDF signature")


def run(args):
    start = time.monotonic()
    deadline = start + args.time_budget

    def remaining(cap=None):
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise subprocess.TimeoutExpired("parse_pdf", args.time_budget)
        return min(seconds, cap) if cap else seconds

    out = args.out_dir.resolve()
    work = args.work_dir.resolve() if args.work_dir else (Path("/app/work") if args.case_json and
            args.case_json.parent == Path("/input") else out)
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    case_file = args.case_json.resolve() if args.case_json else None
    task = (args.task_md or case_file.parent / "task.md").resolve() if case_file else None
    occupied = {path.resolve() for path in (case_file, task, args.pdf) if path is not None}
    if any((out / name).resolve() in occupied for name in OUTPUTS):
        raise ValueError("Output would overwrite an input")
    problems, diagnostics, task_notes = [], [], []
    case_id, contract = None, None
    if case_file:
        try:
            case = read_json(case_file)
            if not isinstance(case, dict):
                raise ValueError("Case JSON must be an object")
            case_id = case.get("case_id")
            contract = case.get("output_contract")
            if case_id is None or case_id == "":
                problems.append(issue("CASE_ID_MISSING", "case_id is absent or empty in case.json"))
            if contract is None:
                problems.append(issue("OUTPUT_CONTRACT_MISSING", "output_contract is absent in case.json"))
            paths, errors = case_documents(case, case_file.parent)
            problems.extend(errors)
        except (OSError, ValueError) as exc:
            paths = []
            problems.append(issue("CASE_INVALID", f"{type(exc).__name__}: {exc}"))
        try:
            if not task.read_text(encoding="utf-8-sig").strip():
                raise ValueError("Task document is empty")
            task_notes.append(issue("REVIEW_CASE_TASK",
                                    "Use task.md to verify task-specific claims and evidence before completion",
                                    path=str(task)))
        except (OSError, ValueError) as exc:
            problems.append(issue("TASK_UNAVAILABLE", f"{type(exc).__name__}: {exc}", path=str(task)))
    else:
        path = args.pdf.resolve()
        case_id = path.stem
        paths = [path] if path.is_file() else []
        if not paths:
            problems.append(issue("PDF_NOT_FOUND", str(path)))
    documents, sources = [], []

    def checkpoint(stage):
        return save_outputs(out, case_id, contract, documents, sources, problems,
                            diagnostics, stage, start, task_notes)

    checkpoint("input_checked")
    for idx, path in enumerate(paths, 1):
        source_id = f"doc{idx}"
        source = {"source_id": source_id, "filename": path.name, "path": str(path),
                  "sha256": None, "pages": 0, "extraction_methods": []}
        sources.append(source)

        def make_document(pages):
            doc = parse_structure(pages, source_id)
            doc.update(source_id=source_id, filename=path.name)
            return doc

        try:
            remaining()
            validate_pdf(path)
            source["sha256"] = fingerprint(path)
            pages, engine_notes = extract_native(
                path, remaining,
                lambda page: any((label := caption_match(line.text)) and label[0] == "table"
                                 for line in page.lines) or bool(page.rules),
                lambda count, total: print(f"{source_id}: {count}/{total} native pages",
                                           file=sys.stderr, flush=True)
                if count == total or count % 20 == 0 else None,
            )
            diagnostics.extend({**note, "source_id": source_id} for note in engine_notes)
            source["pages"] = len(pages)
            source["extraction_methods"] = sorted({page.method for page in pages})
            source["status"] = "extracted"
            if any(needs_native_fallback(page) for page in pages) and any(page.lines for page in pages):
                documents.append(make_document(pages))
                checkpoint("native_text_saved")
                documents.pop()
            recover_pages(path, pages, work, remaining, args.ocr_lang)
            source["extraction_methods"] = sorted({page.method for page in pages})
            documents.append(make_document(pages))
        except PDFUnavailable as exc:
            source["status"] = "refused" if exc.code in FATAL_INPUT else "unverifiable"
            problems.append(issue(exc.code, str(exc), source_id=source_id))
        except subprocess.TimeoutExpired:
            source["status"] = "unverifiable"
            problems.append(issue("TIME_BUDGET", "Document processing exceeded the parser budget",
                                  source_id=source_id))
        except (OSError, ValueError, RuntimeError, KeyError, TypeError, IndexError, ArithmeticError) as exc:
            source["status"] = "unverifiable"
            problems.append(issue("LAYOUT_EXTRACT_ERROR", f"{type(exc).__name__}: {exc}"[:400],
                                  source_id=source_id))
        if idx < len(paths):
            checkpoint("document_saved")
    return checkpoint("finished")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--pdf", type=Path)
    mode.add_argument("--case-json", type=Path)
    parser.add_argument("--task-md", type=Path, help="Defaults to task.md beside case.json")
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--ocr-lang", help="Tesseract language(s), for example eng+chi_sim")
    parser.add_argument("--time-budget", type=float, default=480, help="Soft parser deadline in seconds")
    args = parser.parse_args()
    if not 0 < args.time_budget < float("inf"):
        parser.error("--time-budget must be a positive finite number")
    if args.pdf and args.task_md:
        parser.error("--task-md requires --case-json")
    try:
        result = run(args)
    except (OSError, ValueError) as exc:
        print(f"Cannot write parse result: {exc}", file=sys.stderr)
        return 2
    print(f"{result['status']} {args.out_dir / 'result.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
