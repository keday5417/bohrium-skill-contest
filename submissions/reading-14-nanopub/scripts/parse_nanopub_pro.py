#!/usr/bin/env python3
"""Probe local material, build an evidence index, and read bounded slices."""

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

sys.dont_write_bytecode = True
PDF_ENGINES = ("fitz", "pdfplumber", "poppler")
BAD_TEXT = re.compile(r"[\ufffd\ue000-\uf8ff\U000f0000-\U0010fffd]|\(cid:\d+\)", re.I)
WORK_DIR = Path("/app/work")
OUTPUT_DIR = Path("/app/output")
INPUT_DIR = Path("/input")
MATERIAL_TYPES = {".pdf", ".md", ".markdown", ".txt", ".json", ".xml", ".nxml"}
PHASES = (
    (150, "probe_and_checkpoint"),
    (660, "extract_and_bind"),
    (780, "audit_and_repair"),
    (840, "deliver_and_verify"),
    (900, "reserve"),
)
COMPOUND_PATTERNS = {
    key: re.compile(pattern, re.I)
    for key, pattern in {
        "coordination": r"并(?:且|同时)?|同时|以及|\b(?:and|also|while|whereas|both)\b",
        "paired": r"分别|各自|\brespectively\b",
        "causality": r"由于|因此|从而|导致|因果|\b(?:because|therefore|caus\w+|result(?:s|ed|ing)? in|lead(?:s|ing)? to)\b",
        "comparison": r"相[较比]|较之|高于|低于|比较|\b(?:than|versus|compar\w+|relative to)\b",
        "significance": r"显著|无差异|\b(?:significan\w+|statistically)\b",
        "condition": r"仅在|只有|前提|条件|若|\b(?:only (?:if|when|under|at)|provided that|unless|if|under)\b",
    }.items()
}
SENTENCE_END = re.compile(r"[。！？]+|[!?]+(?=\s|$)|\.(?=\s+[A-Z“\"(]|\s*$)")
SECTION_LINE = re.compile(
    r"^(?:\d+(?:\.\d+)*[.)]?\s+)?(abstract|introduction|methods?|materials and methods|"
    r"results?(?: and discussion)?|discussion|limitations|conclusions?|references|"
    r"摘要|引言|研究方法|材料与方法|方法|结果(?:与讨论)?|讨论|局限|结论|参考文献)\s*[:：.]?$",
    re.I,
)

def strict_json(raw, *, preserve_numbers=False):
    def object_pairs(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate JSON key")
        return result

    def invalid(value):
        raise ValueError("Non-finite JSON number")

    def finite(value):
        number = float(value)
        return invalid(value) if abs(number) == float("inf") else number

    if isinstance(raw, bytes):
        raw = raw.decode("utf-8-sig")
    value = json.loads(raw, object_pairs_hook=object_pairs, parse_constant=invalid,
                       parse_float=str if preserve_numbers else finite, parse_int=str if preserve_numbers else int)
    json.dumps(value, ensure_ascii=False).encode("utf-8")
    return value


def json_text(value):
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def compound_cues(text):
    return [key for key, pattern in COMPOUND_PATTERNS.items() if pattern.search(text)]


def sentences(text):
    start = 0
    for match in SENTENCE_END.finditer(text):
        yield start, match.end(), text[start:match.end()]
        start = match.end()
    if text[start:].strip():
        yield start, len(text), text[start:]

def tool(args, data=None, *, deadline=None):
    timeout = 45 if deadline is None else min(45, deadline - time.time())
    if timeout <= 0:
        raise subprocess.TimeoutExpired(args, 0)
    return subprocess.run(args, input=data, capture_output=True, check=True, timeout=timeout).stdout

def local(tag):
    return tag.rsplit("}", 1)[-1]


def poppler(path, deadline):
    root = ET.fromstring(tool(["pdftotext", "-bbox-layout", str(path), "-"], deadline=deadline))
    for page in root.iter():
        if local(page.tag) == "page":
            words = [(*[float(node.attrib[key]) for key in ("xMin", "yMin", "xMax", "yMax")],
                      "".join(node.itertext())) for node in page.iter() if local(node.tag) == "word"]
            yield float(page.attrib["width"]), words, [], 0


def python_pdf(path, engine):
    if engine == "fitz":
        import fitz
        document = fitz.open(str(path))
    else:
        import pdfplumber
        document = pdfplumber.open(str(path))
    with document:
        for page in (document if engine == "fitz" else document.pages):
            width = page.rect.width if engine == "fitz" else page.width
            words = ([tuple(w[:5]) for w in page.get_text("words")] if engine == "fitz" else
                     [tuple(w[k] for k in ("x0", "top", "x1", "bottom", "text")) for w in page.extract_words()])
            tables, table_problem = [], 0
            try:
                if hasattr(page, "find_tables"):
                    found = page.find_tables()
                    tables = [(tuple(t.bbox), t.extract()) for t in getattr(found, "tables", found)]
            except Exception:
                table_problem = 1
            yield width, words, tables, table_problem


def word_rows(words):
    rows, centers = [], []
    for word in sorted(words, key=lambda w: ((w[1] + w[3]) / 2, w[0])):
        center = (word[1] + word[3]) / 2
        if not centers or center - centers[-1] > max(2, min(5, (word[3] - word[1]) * .35)):
            rows.append([])
            centers.append(center)
        rows[-1].append(word)
    return [sorted(row, key=lambda w: w[0]) for row in rows]


def chunks(row, gap):
    groups = []
    for word in row:
        if not groups or word[0] - groups[-1][-1][2] > gap:
            groups.append([])
        groups[-1].append(word)
    return groups


def bounds(words):
    return [round(f(w[i] for w in words), 2) for i, f in enumerate((min, min, max, max))]


def in_box(word, box):
    x, y = (word[0] + word[2]) / 2, (word[1] + word[3]) / 2
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]


def aligned_tables(rows, width):
    """Propose three-or-more-column tables from consecutive aligned word runs."""
    blocks, current = [], []
    for row in rows + [[]]:
        cells = chunks(row, max(13, width * .023))
        starts = [cell[0][0] for cell in cells]
        if current:
            previous, baseline = current[-1], current[0]
            if (len(cells) != len(baseline) or row[0][1] - previous[0][0][3] > 25 or
                    any(abs(x - c[0][0]) > 9 for x, c in zip(starts, baseline))):
                if len(current) >= 3 and any(re.search(r"\d", w[4]) for r in current[1:] for c in r for w in c):
                    blocks.append((bounds([w for r in current for c in r for w in c]),
                                   [[" ".join(w[4] for w in c) for c in r] for r in current]))
                current = []
        if len(cells) >= 3:
            current.append(cells)
    return blocks


def ordered_blocks(width, words, tables):
    body = [w for w in words if not any(in_box(w, box) for box, _ in tables)]
    candidates = [width * n / 100 for n in range(35, 66, 2)]
    # Seek a recurring gutter, then regroup word baselines inside each column.
    def score(mid):
        return min(sum(w[2] < mid - 6 for w in body), sum(w[0] > mid + 6 for w in body)) - (
            6 * sum(w[0] <= mid + 6 and w[2] >= mid - 6 for w in body))
    mid = max(candidates, key=lambda x: (score(x), -abs(x - width / 2)))
    rows = word_rows(body)
    dual = score(mid) >= 8 and sum(
        any(w[2] < mid - 6 for w in row) and any(w[0] > mid + 6 for w in row) and
        any(a[-1][2] < mid < b[0][0] for a, b in zip(groups, groups[1:]))
        for row in rows for groups in [chunks(row, 14)]
    ) >= 2
    full, lanes, lane_tables = [], [[], []], [[], []]
    for box, data in tables:
        target = full if not dual or box[0] < mid < box[2] else lane_tables[int(box[0] >= mid)]
        target.append((box, "table", data))
    for row in rows:
        groups, box = chunks(row, 14), bounds(row)
        caption = (len(groups) == 1 and re.match(r"(?i)(table|figure|fig\.)\s*\d+|[表图]\s*\d+", " ".join(w[4] for w in row))
                   and any(kind == "table" and 0 < b[1] - box[3] < 65 for b, kind, _ in full))
        if not dual or caption or any(g[0][0] < mid + 5 and g[-1][2] > mid - 5 for g in groups):
            full.append((box, "line", row))
        else:
            for word in row:
                lanes[int(word[0] >= mid)].append(word)
    order = lambda item: (item[0][1], item[0][0])
    previous = float("-inf")
    for box, kind, payload in sorted(full, key=order) + [([0, float("inf")], "", None)]:
        for lane, nearby_tables in zip(lanes, lane_tables):
            lines = [(bounds(row), "line", row) for row in word_rows([w for w in lane if previous <= w[1] < box[1]])]
            for bbox, item_kind, data in sorted(lines + [t for t in nearby_tables if previous <= t[0][1] < box[1]], key=order):
                yield item_kind, bbox, data
        if kind:
            yield kind, box, payload
        previous = box[1]


def ocr_page(path, number, deadline):
    if not all(shutil.which(name) for name in ("pdftoppm", "tesseract")):
        return []
    image = tool(["pdftoppm", "-f", str(number), "-l", str(number), "-r", "180", "-png", str(path)], deadline=deadline)
    data = tool(["tesseract", "stdin", "stdout", "--psm", "3"], image, deadline=deadline).decode("utf-8")
    return [line.strip() for line in data.splitlines() if line.strip()]

def pdf_items(path, issues, pages, deadline):
    available = {}
    for engine in PDF_ENGINES:
        try:
            if time.time() >= deadline:
                break
            iterator = poppler(path, deadline) if engine == "poppler" else python_pdf(path, engine)
            for number, (width, words, native, problem) in enumerate(iterator, 1):
                if time.time() >= deadline:
                    issues.append({"code": "pdf_time_gate", "first_unchecked_page": number})
                    break
                usable = [w for w in words if str(w[4]).strip()]
                table_method = "native"
                if not native:
                    native = aligned_tables(word_rows(usable), width)
                    table_method = "alignment_candidate"
                if available.get(number) is None and usable and not all(BAD_TEXT.search(w[4]) for w in usable):
                    available[number] = width, usable, native, engine, table_method, problem
                else:
                    available.setdefault(number, None)
            if available and all(available.values()):
                break
        except (ImportError, ModuleNotFoundError, FileNotFoundError):
            continue
        except Exception:
            issues.append({"code": "pdf_backend_failed", "engine": engine})
    if not available:
        try:
            info = tool(["pdfinfo", str(path)], deadline=deadline).decode("utf-8")
            count = int(re.search(r"(?m)^Pages:\s+(\d+)", info)[1])
            available = dict.fromkeys(range(1, count + 1))
        except (OSError, TypeError, ValueError, subprocess.SubprocessError):
            issues.append({"code": "pdf_pages_unavailable"})
    for number, payload in sorted(available.items()):
        prefix = f"p{number}"
        if not payload:
            try:
                lines = ocr_page(path, number, deadline)
            except (OSError, ValueError, subprocess.SubprocessError):
                lines = []
            pages.append({"page": number, "method": "ocr" if lines else "unavailable"})
            issues.append({"code": "ocr_visual_review" if lines else "page_unreadable", "page": number})
            for index, line in enumerate(lines, 1):
                yield {"locator": f"{prefix}:ocr{index}", "text": line, "kind": "ocr", "page": number}
            continue
        width, words, tables, engine, table_method, problem = payload
        pages.append({"page": number, "method": engine, "tables": len(tables)})
        if problem:
            issues.append({"code": "native_table_extraction_failed", "page": number})
        line_number, table_number = 0, 0
        for kind, box, content in ordered_blocks(width, words, tables):
            common = {"page": number, "bbox": box, "method": engine}
            if kind == "line":
                line_number += 1
                yield {**common, "locator": f"{prefix}:l{line_number}", "kind": kind,
                       "text": " ".join(w[4] for w in content)}
                continue
            table_number += 1
            for row, cells in enumerate(content, 1):
                values = [" ".join(str(cell or "").split()) for cell in cells]
                if any(values):
                    yield {**common, "locator": f"{prefix}:t{table_number}:r{row}", "kind": "table",
                           "text": "\t".join(values), "cells": values, "table_method": table_method}


def document_items(suffix, raw):
    if suffix == ".json":
        def walk(value, pointer=""):
            if isinstance(value, (dict, list)):
                pairs = value.items() if isinstance(value, dict) else enumerate(value)
                for key, child in pairs:
                    token = str(key).replace("~", "~0").replace("/", "~1")
                    yield from walk(child, f"{pointer}/{token}")
            else:
                yield {"locator": pointer, "kind": "json_pointer",
                       "text": value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)}
        yield from walk(strict_json(raw, preserve_numbers=True))
    elif suffix in {".xml", ".nxml"}:
        def walk(node, path, section=""):
            name = local(node.tag)
            identifier = node.get("id") or node.get("{http://www.w3.org/XML/1998/namespace}id")
            if name in {"sec", "abstract", "body", "back"}:
                heading = next((child for child in node if local(child.tag) == "title"), None)
                section = "".join(heading.itertext()).strip() if heading is not None else section or name
            if name in {"p", "title", "caption", "td", "th", "article-title", "mixed-citation"} or not len(node):
                value = "".join(node.itertext()).strip()
                if value:
                    yield {"locator": path, "kind": "xml_path", "text": value, "native_id": identifier,
                           "section": section}
                return
            counts = Counter()
            for child in node:
                tag = local(child.tag)
                counts[tag] += 1
                yield from walk(child, f"{path}/{tag}[{counts[tag]}]", section)
        root = ET.fromstring(raw)
        yield from walk(root, f"/{local(root.tag)}[1]")
    elif suffix in {".md", ".markdown", ".txt"}:
        for number, line in enumerate(raw.decode("utf-8-sig").splitlines(), 1):
            if line.strip():
                yield {"locator": f"L{number}", "kind": "text_line", "text": line}
    else:
        raise ValueError("Unsupported material format")


def write_work_text(path, content):
    """Replace a directory entry without following an old file link."""
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        scratch = Path(directory) / path.name
        scratch.write_text(content, encoding="utf-8")
        scratch.replace(path)


def in_tree(path, root):
    return path == root or root in path.parents


def protect_tree(path, roots):
    resolved = path.resolve()
    lexical = Path(os.path.abspath(path))
    for root in roots:
        if in_tree(lexical, Path(os.path.abspath(root))) or in_tree(resolved, root.resolve()):
            raise ValueError("Destination overlaps a protected input or output directory")
    return resolved


def work_directory(path, output=OUTPUT_DIR, input_root=None):
    protected = [INPUT_DIR, OUTPUT_DIR, output]
    if input_root is not None:
        protected.append(input_root)
    return protect_tree(path, protected)


def clock_stage(started_at, elapsed=0, *, now=None):
    seconds = max(elapsed, (time.time() if now is None else now) - started_at, 0)
    phase = next((label for limit, label in PHASES if seconds <= limit), "expired")
    return {"started_at_epoch": started_at, "elapsed_seconds": round(seconds, 3),
            "phase": phase, "deadlines_seconds": {label: limit for limit, label in PHASES},
            "remaining_seconds": round(max(900 - seconds, 0), 3)}


def case_context(case_path, task_path, issues):
    case, hashes, task = {}, {}, None
    try:
        data = case_path.read_bytes()
        case = strict_json(data)
        if not isinstance(case, dict):
            raise ValueError("case.json must be an object")
        hashes["case"] = digest(data)
    except (ValueError, OSError) as error:
        issues.append({"code": "case_unavailable", "detail": str(error) if isinstance(error, ValueError) else type(error).__name__})
        case = {}
    for key in ("case_id", "output_contract"):
        if "case" in hashes and key not in case:
            issues.append({"code": "case_key_missing", "field": key})
    try:
        data = task_path.read_bytes()
        task = data.decode("utf-8-sig")
        hashes["task"] = digest(data)
    except (ValueError, OSError):
        issues.append({"code": "task_unavailable"})
    return case, hashes, task


def discover_materials(root, excluded, work, output):
    paths = []
    excluded_trees = (work, output.resolve(), OUTPUT_DIR.resolve())
    for folder, dirs, files in os.walk(root):
        base = Path(folder)
        dirs[:] = sorted(d for d in dirs if not any(
            in_tree((base / d).resolve(), blocked) for blocked in excluded_trees
        ))
        for name in sorted(files):
            path = base / name
            if path.resolve() not in excluded and path.is_file():
                paths.append(path)
    return paths


def annotate_anchors(source):
    section = ""
    for anchor in source["anchors"]:
        text = anchor["text"]
        heading = re.match(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$", text) or SECTION_LINE.fullmatch(text.strip())
        if heading and anchor["kind"] in {"text_line", "line", "ocr"}:
            section = heading[1]
        anchor["section"] = anchor.get("section") or section or "Unsectioned"
        if BAD_TEXT.search(text):
            source["issues"].append({"code": "text_encoding_review", "locator": anchor["locator"]})
        candidates = []
        for start, end, sentence in sentences(text):
            signals = compound_cues(sentence)
            if signals:
                begin = start + len(sentence) - len(sentence.lstrip())
                candidates.append({"char_start": begin, "char_end": end, "signals": signals})
        if candidates:
            anchor["candidates"] = candidates


def index_materials(inputs, deadline):
    sources = []
    for path in dict.fromkeys(p.resolve() for p in inputs):
        issues, pages = [], []
        suffix = path.suffix.lower()
        source = {"source_id": f"source-{len(sources) + 1:03}", "file": path.name,
                  "path": str(path), "format": suffix.lstrip("."), "issues": issues,
                  "pages": pages, "anchors": []}
        sources.append(source)
        if suffix not in MATERIAL_TYPES:
            issues.append({"code": "unsupported_material_format"})
            continue
        if time.time() >= deadline:
            issues.append({"code": "material_time_gate"})
            continue
        try:
            if not path.is_file():
                raise FileNotFoundError(path.name)
            data = path.read_bytes()
            source.update(bytes=len(data), sha256=digest(data))
            anchors = pdf_items(path, issues, pages, deadline) if suffix == ".pdf" else document_items(suffix, data)
            source["anchors"] = list(anchors)
        except (OSError, ValueError, ET.ParseError) as error:
            issues.append({"code": "material_unreadable" if isinstance(error, OSError) else "material_parse_error",
                           "detail": type(error).__name__})
        if not source["anchors"]:
            issues.append({"code": "no_anchors"})
        annotate_anchors(source)
    return sources


def paper_view(sources):
    lines = ["# Source evidence index"]
    for source in sources:
        lines.extend(("", f"## {source['source_id']} | {source['file']}"))
        section = None
        for anchor in source["anchors"]:
            if section != anchor["section"]:
                section = anchor["section"]
                lines.extend(("", f"### {section}"))
            cues = sorted({signal for c in anchor.get("candidates", []) for signal in c["signals"]})
            locator = anchor["locator"] or "(JSON root)"
            lines.extend(("", f"[{locator}] {anchor['text']}"))
            if cues:
                lines.append(f"  Candidate cues: {', '.join(cues)}")
    return "\n".join(lines) + "\n"


def load_outline(path, *, data=None):
    outline = strict_json(path.read_bytes() if data is None else data)
    if not isinstance(outline, dict) or not isinstance(outline.get("sources"), list):
        raise ValueError("Expected an object with a sources array in the source outline")
    return outline


def probe(args, work):
    started_at = time.time() - (args.elapsed or 0)
    case_path = args.case_json or (args.input_dir or INPUT_DIR) / "case.json"
    root = args.input_dir or case_path.parent
    task_path = args.task_md or root / "task.md"
    context_paths = {p.resolve() for p in (case_path, task_path)}
    issues = []
    case, hashes, task = case_context(case_path, task_path, issues)
    outline_path = work / "source_outline.json"
    matching_outline = None
    try:
        previous = load_outline(outline_path)
        if previous.get("input_hashes") == hashes and previous.get("case_id") == case.get("case_id"):
            matching_outline = previous
            stored_start = previous["clock"].get("started_at_epoch") if isinstance(previous.get("clock"), dict) else None
            if type(stored_start) in (int, float):
                started_at = min(stored_start, started_at)
    except (OSError, ValueError):
        pass
    present = discover_materials(root, context_paths, work, args.output_dir)
    inputs = args.input if args.input is not None else present
    originals = context_paths | {p.resolve() for p in inputs}
    for name in ("source_outline.json", "clean_paper.md"):
        if work / name in originals:
            raise ValueError("Work file would replace an input")
    sources = [] if args.inventory_only else index_materials(inputs, started_at + 660)
    if not args.inventory_only and not any(s["anchors"] for s in sources):
        issues.append({"code": "no_material_anchors"})
    clock = clock_stage(started_at)
    outline = {"version": 4, "case_id": case.get("case_id"), "output_contract": case.get("output_contract"),
               "input_hashes": hashes, "clock": clock, "sources": sources, "issues": issues}
    work.mkdir(parents=True, exist_ok=True)
    if not args.inventory_only:
        write_work_text(work / "clean_paper.md", paper_view(sources))
    if args.inventory_only and matching_outline and matching_outline["sources"]:
        outline = {**matching_outline, "clock": clock}
    write_work_text(outline_path, json_text(outline))
    anchors = sum(len(s["anchors"]) for s in sources)
    ok = anchors > 0 or args.inventory_only and "case" in hashes
    return {"status": "success" if ok and not issues and not any(s["issues"] for s in sources) else "partial",
            "ok": ok, "case_id": case.get("case_id"), "output_contract": case.get("output_contract"),
            "task": {"file": str(task_path), "read": task is not None, "lines": len(task.splitlines()) if task else 0},
            "available_files": [str(p) for p in present],
            "sources": len(sources), "anchors": anchors,
            "materials": [{**{key: value for key, value in s.items() if key != "anchors"},
                           "anchor_count": len(s["anchors"]),
                           "sections": list(dict.fromkeys(a["section"] for a in s["anchors"]))} for s in sources],
            "issues": issues, "clock": clock}


def span(value):
    match = re.fullmatch(r"(\d+)(?::(\d+))?", value)
    if not match:
        raise argparse.ArgumentTypeError("Expected N or START:END")
    first, last = int(match[1]), int(match[2] or match[1])
    if first < 1 or last < first:
        raise argparse.ArgumentTypeError("Expected 1 <= START <= END")
    return first, last


def read_slice(outline, args):
    units = []
    for source in outline["sources"]:
        if args.source and args.source not in (source.get("source_id"), source.get("file")):
            continue
        for anchor in source["anchors"]:
            if args.section and args.section.casefold() not in anchor.get("section", "").casefold():
                continue
            page = anchor.get("page")
            if args.page and (page is None or not args.page[0] <= page <= args.page[1]):
                continue
            if args.grep and args.grep.casefold() not in anchor["text"].casefold():
                continue
            if args.candidates and not anchor.get("candidates"):
                continue
            units.append({"source_id": source["source_id"], "file": source["file"], **anchor})
    start, end = args.range or (1, 30)
    return {"status": "success", "ok": True, "matches": len(units), "range": [start, end],
            "next_range": [end + 1, min(len(units), end + end - start + 1)] if end < len(units) else None,
            "units": units[start - 1:end]}


def validate_rdf_legacy(path):
    from audit_and_export_nanopub import check_rdf_file
    return {"status": "success", "ok": True, **check_rdf_file(path)}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command", nargs="?", choices=("probe", "read", "clock"))
    cli.add_argument("--input", type=Path, nargs="+")
    for flag in ("input-dir", "case-json", "task-md", "validate-rdf"):
        cli.add_argument("--" + flag, type=Path)
    cli.add_argument("--work-dir", type=Path, default=WORK_DIR)
    cli.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    cli.add_argument("--section")
    cli.add_argument("--source")
    cli.add_argument("--grep")
    cli.add_argument("--page", type=span)
    cli.add_argument("--range", type=span)
    cli.add_argument("--candidates", action="store_true")
    cli.add_argument("--inventory-only", action="store_true", help="Read case/task and list files before extracting material")
    cli.add_argument("--elapsed", type=float, help="Elapsed seconds already used when the first probe starts")
    args = cli.parse_args()
    if args.elapsed is not None and not 0 <= args.elapsed < float("inf"):
        cli.error("--elapsed must be a finite nonnegative number")
    filtering = any((args.section, args.source, args.grep, args.page, args.range, args.candidates))
    command = args.command or ("read" if filtering else "probe")
    report = None
    try:
        if args.validate_rdf:
            report = validate_rdf_legacy(args.validate_rdf)
        else:
            work = work_directory(args.work_dir, args.output_dir, args.input_dir)
            if command == "probe":
                report = probe(args, work)
            elif command == "read":
                report = read_slice(load_outline(work / "source_outline.json"), args)
            else:
                path = work / "source_outline.json"
                now = time.time()
                seed = now - (args.elapsed or 0)
                clock = load_outline(path).get("clock") if path.exists() else None
                stored = clock.get("started_at_epoch") if isinstance(clock, dict) else None
                started_at = stored if type(stored) in (int, float) else None
                if started_at is None and args.elapsed is None:
                    raise ValueError("Run probe or pass --elapsed to establish the clock")
                # A supplied elapsed time is a floor. The clock's saved epoch controls normal runs.
                report = {"status": "success", "ok": True,
                          "clock": clock_stage(started_at if started_at is not None else seed,
                                               elapsed=args.elapsed or 0, now=now)}
    except (OSError, ValueError, RuntimeError) as error:
        report = {"status": "error", "ok": False, "error": str(error)}
    print(json_text(report), end="")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
