#!/usr/bin/env python3
"""Validate parse artifacts and optionally compare them with a page-separated text baseline."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import math
from pathlib import Path
import re
import sys
import unicodedata

sys.dont_write_bytecode = True

from pdf_contract import (
    ANCHOR_KEYS, CORE, RESULT_LISTS, atomic_write, contract_problems, normalize_contract, read_json,
)
from pdf_layout import column_rank
from pdf_structure import KNOWN


def numeric(value):
    return type(value) in (int, float) and (type(value) is int or math.isfinite(value))


def anchors(documents):
    for doc in documents:
        for field in ("paragraphs", *RESULT_LISTS):
            for unit in doc[field]:
                yield unit
                if field == "tables":
                    if unit["caption"]:
                        yield unit["caption"]
                    for row in unit["cells"]:
                        yield from (cell for cell in row if cell is not None)
                if field == "references":
                    yield from unit.get("anchors", [])
                if field == "figures" and unit.get("associated_plot_text"):
                    yield unit["associated_plot_text"]
        metadata = doc["metadata"]
        for field in ("title", "abstract"):
            if metadata.get(field):
                yield metadata[field]
        for field in ("authors", "affiliations"):
            yield from metadata.get(field, [])


def page_reference_issues(value, artifact, source_counts, pages):
    """Check physical page numbers even in abbreviated or task-defined evidence."""
    errors = []
    default_source = next(iter(source_counts)) if len(source_counts) == 1 else None

    def walk(node, path, inherited=None):
        if isinstance(node, dict):
            source = node.get("source_id", inherited)
            if source is None and isinstance(node.get("block_id"), str):
                block_source, separator, _ = node["block_id"].partition(":")
                if separator and block_source in source_counts:
                    source = block_source
            if "page" in node:
                number = node["page"]
                key = source if source is not None else default_source
                location = f"{path}.page"
                if type(number) is not int or number < 1:
                    errors.append(f"{location}: expected a positive integer physical page; got {number!r}")
                elif not isinstance(key, str) or key not in source_counts:
                    errors.append(f"{location}: missing, ambiguous or unknown PDF source {key!r}")
                elif not 1 <= number <= source_counts[key]:
                    errors.append(f"{location}: physical page {number} outside 1..{source_counts[key]} ({key})")
                elif (key, number) not in pages:
                    errors.append(f"{location}: physical page {number} has no page record ({key})")
            for name, child in node.items():
                walk(child, f"{path}.{name}", source)
        elif isinstance(node, list):
            for index, child in enumerate(node):
                walk(child, f"{path}[{index}]", inherited)

    walk(value, artifact)
    return errors


def complete_anchors(value):
    if isinstance(value, dict):
        if all(key in value for key in ("block_id", "page", "source_id", "extraction_method")):
            yield value
        for child in value.values():
            yield from complete_anchors(child)
    elif isinstance(value, list):
        for child in value:
            yield from complete_anchors(child)


def anchor_issues(items, pages, status):
    errors, missing_boxes = [], 0
    visited = {}
    for unit in items:
        if not isinstance(unit, dict):
            errors.append("Non-object anchor")
            continue
        missing = [key for key in ANCHOR_KEYS if key not in unit]
        block_id = unit.get("block_id")
        if missing:
            errors.append(f"{block_id}: missing anchor fields {', '.join(missing)}")
            continue
        source, number = unit["source_id"], unit["page"]
        if not isinstance(source, str) or type(number) is not int or number < 1:
            errors.append(f"{block_id}: invalid source or physical page")
            continue
        page = pages.get((source, number))
        if page is None:
            errors.append(f"{block_id}: unknown source/page {source}/{number}")
            continue
        if not isinstance(block_id, str) or not block_id.startswith(f"{source}:p{number:04d}:"):
            errors.append(f"{source}/{number}: invalid block ID")
        elif block_id in visited and visited[block_id] != unit:
            errors.append(f"{block_id}: conflicting anchor records")
        else:
            visited[block_id] = unit
        if not numeric(unit["confidence"]) or not 0 <= unit["confidence"] <= 1:
            errors.append(f"{block_id}: confidence outside [0, 1]")
        if not isinstance(unit["extraction_method"], str) or not unit["extraction_method"]:
            errors.append(f"{block_id}: missing extraction method")
        if unit["printed_page"] != page["printed_page"]:
            errors.append(f"{block_id}: printed page differs from the physical page record")
        if not re.fullmatch(r"full|left|right|col_[1-9]\d*", str(unit["column"])):
            errors.append(f"{block_id}: invalid column")
        box = unit["bbox"]
        if box is None:
            missing_boxes += 1
            no_coords = any(flag["code"] == "NO_COORDINATES" for flag in page["flags"])
            if status == "success" or not no_coords:
                errors.append(f"{block_id}: missing coordinates without a page limitation")
            continue
        if not isinstance(box, list) or len(box) != 4 or not all(map(numeric, box)):
            errors.append(f"{block_id}: invalid bounding box")
            continue
        x0, y0, x1, y1 = box
        w, h = page["width"], page["height"]
        if not (x0 <= x1 and y0 <= y1 and x0 >= -3 and y0 >= -3
                and (not w or x1 <= w + 3) and (not h or y1 <= h + 3)):
            errors.append(f"{block_id}: bounding box is inverted or outside the visual page")
    return errors, missing_boxes


def reading_checks(documents):
    failures, jumps, multi_pages = [], 0, 0
    for doc in documents:
        blocks = {unit["block_id"]: unit for key in ("sections", "paragraphs") for unit in doc[key]}
        elements = defaultdict(set)
        for key in ("sections", "paragraphs", "tables", "figures", "equations"):
            for unit in doc[key]:
                elements[unit["page"]].add(unit["block_id"])
        seen = set()
        for page in doc["pages"]:
            element_order = page["element_order"]
            if len(element_order) != len(set(element_order)) or set(element_order) != elements[page["page"]]:
                failures.append(f"{doc['source_id']}/{page['page']}: invalid element_order inventory")
            if [block_id for block_id in element_order if block_id in blocks] != page["reading_order"]:
                failures.append(f"{doc['source_id']}/{page['page']}: element_order changes body order")
            if any(zone["gutters"] for zone in page["zones"]):
                multi_pages += 1
            prior = None
            for block_id in page["reading_order"]:
                unit = blocks.get(block_id)
                if not unit or unit["page"] != page["page"] or block_id in seen:
                    failures.append(f"{block_id}: reading_order entry is unknown, misplaced or repeated")
                    continue
                seen.add(block_id)
                rank = unit["zone"], column_rank(unit["column"])
                raw_lines = unit.get("raw_lines")
                box = raw_lines[0].get("bbox") if raw_lines else unit["bbox"]
                y = (box[1] + box[3]) / 2 if box else None
                if prior and (rank < prior[0] or (rank == prior[0] and y is not None and
                                                  prior[1] is not None and y < prior[1] - 10)):
                    jumps += 1
                    failures.append(f"{block_id}: reading order moves backward within or between columns")
                prior = rank, y
        for missing in blocks.keys() - seen:
            failures.append(f"{missing}: absent from reading_order")
    return failures, jumps, multi_pages


def table_checks(tables):
    errors, expected, regular, count, filled_cells, cell_slots = [], 0, 0, 0, 0, 0
    for table in tables:
        if table["status"] == "caption_only":
            if table["rows"] or table["cells"] or not table["review_required"] or not table["caption"]:
                errors.append(f"{table['block_id']}: invalid caption-only table")
            continue
        if table["status"] != "structured":
            errors.append(f"{table['block_id']}: unknown table status")
            continue
        count += 1
        rows, cells = table["rows"], table["cells"]
        if not rows or len(rows) != len(cells):
            errors.append(f"{table['block_id']}: missing rows or cell evidence")
            continue
        width = len(rows[0])
        expected += len(rows)
        if width < 2:
            errors.append(f"{table['block_id']}: expected a table with at least two columns")
        for i, (row, cell_row) in enumerate(zip(rows, cells), 1):
            cell_slots += len(row)
            filled_cells += sum(value is not None for value in row)
            if len(row) != width or len(cell_row) != width:
                errors.append(f"{table['block_id']}: row {i} differs from declared grid width")
                continue
            regular += 1
            for value, cell in zip(row, cell_row):
                if cell is None and value is None:
                    continue
                if (not isinstance(cell, dict) or any(key not in cell for key in ANCHOR_KEYS)
                        or cell.get("text") != value):
                    errors.append(f"{table['block_id']}: row {i} contains a value without matching cell evidence")
                elif (cell["source_id"], cell["page"]) != (table["source_id"], table["page"]):
                    errors.append(f"{table['block_id']}: row {i} cell is anchored to a different physical page")
    return errors, count, round(regular / expected, 4) if expected else None, filled_cells, cell_slots


def normalize(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def baseline_comparison(documents, baseline_text, structured_tables):
    if len(documents) != 1:
        return {"method": "single-document comparison", "available": False,
                "reason": "The baseline cannot be assigned unambiguously to an input document"}
    doc = documents[0]
    pages = baseline_text.split("\f")
    if len(pages) == len(doc["pages"]) + 1 and not pages[-1].strip():
        pages.pop()
    aligned = len(pages) == len(doc["pages"])
    base_text = normalize(baseline_text)
    baseline_pages = [normalize(text) for text in pages] if aligned else []
    margin_hits = sum(normalize(unit["text"]) in (
        baseline_pages[unit["page"] - 1] if aligned else base_text
    ) for unit in doc["headers_footers"])
    blocks = {unit["block_id"]: unit for unit in doc["paragraphs"]}
    body_lines = defaultdict(set)
    for unit in blocks.values():
        body_lines[unit["page"]].update(normalize(line["text"]) for line in unit["raw_lines"])
    margins = [unit for unit in doc["headers_footers"]
               if unit["kind"] not in ("page_label", "publication_imprint")]
    repeated_in_body = sum(normalize(unit["text"]) in body_lines[unit["page"]] for unit in margins)
    repeat_count = len(margins)
    headings = sum(bool(KNOWN.fullmatch(line.strip())) for line in baseline_text.splitlines())
    matched, checked, baseline_jumps, output_jumps, compared_zones = 0, 0, 0, 0, 0
    if aligned:
        for page, baseline_page in zip(doc["pages"], pages):
            source = normalize(baseline_page)
            runs = defaultdict(list)
            for block_id in page["reading_order"]:
                unit = blocks.get(block_id)
                if not unit or unit["column"] == "full":
                    continue
                for line in unit["raw_lines"]:
                    key = normalize(line["text"])
                    if len(key) < 20:
                        continue
                    checked += 1
                    location = source.find(key)
                    if location >= 0 and source.find(key, location + 1) < 0:
                        matched += 1
                        runs[unit["zone"]].append((location, column_rank(unit["column"])))
            for pairs in runs.values():
                if len({column for _, column in pairs}) < 2:
                    continue
                compared_zones += 1
                native = [rank for _, rank in sorted(pairs)]
                ours = [rank for _, rank in pairs]
                baseline_jumps += sum(a > b for a, b in zip(native, native[1:]))
                output_jumps += sum(a > b for a, b in zip(ours, ours[1:]))
    return {
        "available": True,
        "method": "Unique normalized source-line matches per physical page. Layout proxies, not accuracy scores.",
        "baseline_heading_label_lines": headings,
        "output_detected_sections": len(doc["sections"]),
        "baseline_contains_margin_text_instances": margin_hits,
        "archived_repeated_margins": repeat_count,
        "archived_margin_strings_also_found_in_output_body": repeated_in_body,
        "margin_string_removal_proxy": round(1 - repeated_in_body / repeat_count, 4) if repeat_count else None,
        "physical_page_alignment": aligned,
        "multicolumn_candidate_lines": checked,
        "multicolumn_matched_lines": matched,
        "compared_multicolumn_zones": compared_zones,
        "baseline_backward_column_switches": baseline_jumps if compared_zones else None,
        "output_backward_column_switches_on_matches": output_jumps if compared_zones else None,
        "backward_switches_removed": baseline_jumps - output_jumps if compared_zones else None,
        "output_structured_tables": structured_tables,
    }


def validate(out, baseline, case_json):
    result = read_json(out / "result.json")
    parsed = read_json(out / "parsed_document.json")
    quality = read_json(out / "quality_report.json")
    tables_file = read_json(out / "tables.json")
    for record in (result, parsed, quality, tables_file):
        if not isinstance(record, dict):
            raise ValueError("JSON artifacts must each be an object")
    documents = parsed["documents"]
    pages = {(doc["source_id"], page["page"]): page for doc in documents for page in doc["pages"]}
    status = result.get("status")
    errors = [f"Missing core field: {key}" for key in sorted(CORE - result.keys())]
    if status not in ("success", "partial", "unverifiable", "refused"):
        errors.append("Invalid status")
    for field in (*RESULT_LISTS, "sources", "uncertainty", "change_records", "handoff_points"):
        if not isinstance(result.get(field), list):
            errors.append(f"{field}: expected an array")
    if not result.get("change_records"):
        errors.append("Missing execution change records")
    if result.get("document_summary") in (None, "", {}):
        if not any(item.get("code") == "UNRESOLVED_CONTRACT_FIELD" and
                   "document_summary" in item.get("fields", [])
                   for item in result.get("uncertainty", []) if isinstance(item, dict)):
            errors.append("Missing document summary without an uncertainty record")
    if result.get("case_id") in (None, "") and not (status != "success" and any(
        item.get("code") in ("CASE_ID_MISSING", "CASE_INVALID")
        for item in result.get("uncertainty", []) if isinstance(item, dict)
    )):
        errors.append("case_id is empty without an input error")
    case_id = result.get("case_id")
    if any(record.get("case_id") != case_id for record in (parsed, quality, tables_file)):
        errors.append("case_id mismatch between artifacts")
    if case_json:
        case = read_json(case_json)
        if case.get("case_id") != case_id:
            errors.append("case_id differs from the original case")
        contract = case.get("output_contract")
        if quality.get("output_contract") != contract:
            errors.append("Saved output_contract differs from the case input")
    else:
        contract = quality.get("output_contract")
    contract_tree, contract_warnings = normalize_contract(contract)
    contract_errors, pending = contract_problems(
        result, contract_tree, contract_warnings, allow_pending=status != "success")
    errors.extend(contract_errors)
    if status != "success" and not result.get("uncertainty"):
        errors.append("Non-success status lacks uncertainty reasons")
    if status == "success" and (not result.get("sources") or not pages):
        errors.append("Success without an extracted PDF")
    sources = {source["source_id"]: source for source in result["sources"]}
    if len(sources) != len(result["sources"]):
        errors.append("Duplicate PDF source ID")
    source_counts = {}
    for key, source in sources.items():
        if not isinstance(key, str) or type(source.get("pages")) is not int or source["pages"] < 0:
            errors.append(f"{key}: invalid PDF source or physical page count")
        else:
            source_counts[key] = source["pages"]
    expected_pages = sum(source_counts.values())
    pages_with_text = sum(page["line_count"] > 0 for page in pages.values())
    if status == "success" and pages_with_text != expected_pages:
        errors.append("Success without text on every recorded page")
    for doc in documents:
        source = sources.get(doc["source_id"])
        if not source or not source.get("sha256") or source["filename"] != doc["filename"]:
            errors.append(f"{doc['source_id']}: missing fingerprinted PDF source")
        if source_counts.get(doc["source_id"]) != len(doc["pages"]):
            errors.append(f"{doc['source_id']}: source page count differs from parsed page records")
        if [page["page"] for page in doc["pages"]] != list(range(1, len(doc["pages"]) + 1)):
            errors.append(f"{doc['source_id']}: unexpected physical page sequence")
    items = list(anchors(documents))
    anchor_errors, missing_boxes = anchor_issues(items, pages, status)
    errors.extend(anchor_errors)
    # The saved contract describes fields, so its schema nodes aren't page evidence.
    quality_evidence = {key: value for key, value in quality.items() if key != "output_contract"}
    for artifact, value in (("result.json", result), ("parsed_document.json", parsed),
                            ("tables.json", tables_file), ("quality_report.json", quality_evidence)):
        errors.extend(page_reference_issues(value, artifact, source_counts, pages))
    for field in RESULT_LISTS:
        for unit in result[field]:
            if not isinstance(unit, dict) or any(key not in unit for key in ANCHOR_KEYS):
                errors.append(f"{field}: final-result element lacks a complete source anchor")
    errors.extend(anchor_issues(complete_anchors(result), pages, status)[0])
    errors.extend(anchor_issues(complete_anchors(tables_file), pages, status)[0])
    read_errors, jumps, multi_pages = reading_checks(documents)
    errors.extend(read_errors)
    table_errors, structured, regularity, filled, slots = table_checks(tables_file["tables"])
    errors.extend(table_errors)
    if result["tables"] != tables_file["tables"]:
        errors.extend(table_checks(result["tables"])[0])
    if not (out / "parsed_document.md").is_file():
        errors.append("Missing parsed_document.md")
    avg_garbled = sum(page["garbled_ratio"] for page in pages.values()) / len(pages) if pages else None
    metrics = {
        "pdf_pages_recorded": expected_pages, "pages_represented": len(pages),
        "pages_with_text": pages_with_text, "text_page_coverage": round(
            pages_with_text / expected_pages, 4) if expected_pages else None,
        "mean_page_garbled_ratio": round(avg_garbled, 5) if avg_garbled is not None else None,
        "multicolumn_pages_detected": multi_pages, "backward_reading_order_jumps": jumps,
        "source_units": len(items), "missing_bbox_units": missing_boxes,
        "missing_bbox_rate": round(missing_boxes / len(items), 5) if items else None,
        "structured_tables": structured, "table_regular_row_rate": regularity,
        "nonempty_table_cells": filled, "table_cell_slots": slots,
        "flag_counts": dict(Counter(flag["code"] for page in pages.values() for flag in page["flags"])),
    }
    report = {"passed": not errors, "status": status, "case_id": case_id,
              "checked_contract_fields": sorted(contract_tree.fields),
              "pending_contract_fields": pending, "contract_warnings": contract_warnings,
              "metrics": metrics, "errors": errors,
              "scope": "Checks output consistency, physical anchors and documented contract forms. "
                       "Source comparison is required for text, table and formula fidelity."}
    if baseline:
        report["baseline_comparison"] = baseline_comparison(
            documents, baseline.read_text(encoding="utf-8-sig", errors="replace"), structured)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--baseline-text", type=Path)
    parser.add_argument("--case-json", type=Path)
    args = parser.parse_args()
    try:
        report = validate(args.out_dir, args.baseline_text, args.case_json)
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
        report = {"passed": False, "errors": [f"{type(exc).__name__}: {exc}"]}
    try:
        atomic_write(args.out_dir / "verification_report.json", report)
    except OSError as exc:
        print(f"Cannot write verification report: {exc}", file=sys.stderr)
        return 1
    print(f"{'PASS' if report['passed'] else 'FAIL'} {args.out_dir / 'verification_report.json'}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
