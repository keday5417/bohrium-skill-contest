#!/usr/bin/env python3
"""Prepare source anchors or validate an RDF dataset. RDF mode is read-only."""

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

sys.dont_write_bytecode = True
PDF_ENGINES = ("fitz", "pdfplumber", "poppler")
NP = "http://www.nanopub.org/nschema#"
RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
ABS = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:[^\s<>\x00-\x20{}|^\x60\\]*")
BAD_TEXT = re.compile(r"[\ufffd\ue000-\uf8ff\U000f0000-\U0010fffd]|\(cid:\d+\)", re.I)

def strict_json(raw):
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

    return json.loads(raw, object_pairs_hook=object_pairs, parse_constant=invalid, parse_float=finite)

def tool(args, data=None):
    return subprocess.run(args, input=data, capture_output=True, check=True, timeout=45).stdout

def local(tag):
    return tag.rsplit("}", 1)[-1]


def poppler(path):
    root = ET.fromstring(tool(["pdftotext", "-bbox-layout", str(path), "-"]))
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


def ocr_page(path, number):
    if not all(shutil.which(name) for name in ("pdftoppm", "tesseract")):
        return []
    image = tool(["pdftoppm", "-f", str(number), "-l", str(number), "-r", "180", "-png", str(path)])
    data = tool(["tesseract", "stdin", "stdout", "--psm", "3"], image).decode("utf-8")
    return [line.strip() for line in data.splitlines() if line.strip()]

def pdf_items(path, issues, pages):
    available = {}
    for engine in PDF_ENGINES:
        try:
            iterator = poppler(path) if engine == "poppler" else python_pdf(path, engine)
            for number, (width, words, native, problem) in enumerate(iterator, 1):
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
            info = tool(["pdfinfo", str(path)]).decode("utf-8")
            count = int(re.search(r"(?m)^Pages:\s+(\d+)", info)[1])
            available = dict.fromkeys(range(1, count + 1))
        except (OSError, TypeError, ValueError, subprocess.SubprocessError):
            issues.append({"code": "pdf_pages_unavailable"})
    for number, payload in sorted(available.items()):
        prefix = f"p{number}"
        if not payload:
            try:
                lines = ocr_page(path, number)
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
        yield from walk(strict_json(raw))
    elif suffix == ".xml":
        def walk(node, path):
            name = local(node.tag)
            identifier = node.get("id") or node.get("{http://www.w3.org/XML/1998/namespace}id")
            if name in {"p", "title", "caption", "td", "th", "article-title", "mixed-citation"} or not len(node):
                value = "".join(node.itertext()).strip()
                if value:
                    yield {"locator": path, "kind": "xml_path", "text": value, "native_id": identifier}
                return
            counts = Counter()
            for child in node:
                tag = local(child.tag)
                counts[tag] += 1
                yield from walk(child, f"{path}/{tag}[{counts[tag]}]")
        root = ET.fromstring(raw)
        yield from walk(root, f"/{local(root.tag)}[1]")
    elif suffix in {".md", ".markdown", ".txt"}:
        for number, line in enumerate(raw.decode("utf-8-sig").splitlines(), 1):
            if line.strip():
                yield {"locator": f"L{number}", "kind": "text_line", "text": line}
    else:
        raise ValueError("Unsupported material format")

def prepare(work, inputs, case_path, task_path):
    parse_case = strict_json(case_path.read_bytes()) if case_path else {}
    if not isinstance(parse_case, dict):
        raise ValueError("case.json must be an object")
    context = {label: hashlib.sha256(p.read_bytes()).hexdigest()
               for label, p in (("case", case_path), ("task", task_path)) if p}
    if task_path:
        task_path.read_text(encoding="utf-8-sig")
    index = {"version": 3, "case_id": parse_case.get("case_id"), "input_hashes": context, "sources": [], "issues": []}
    markdown = ["# Extracted evidence index", ""]
    for path in dict.fromkeys(p.resolve() for p in inputs):
        issues, pages = [], []
        try:
            data = path.read_bytes()
        except OSError:
            index["issues"].append({"code": "material_unreadable", "file": path.name})
            continue
        digest = hashlib.sha256(data).hexdigest()
        source = {"source_id": f"source-{len(index['sources']) + 1:03}", "file": path.name,
                  "bytes": len(data), "sha256": digest, "format": path.suffix.lower().lstrip("."),
                  "issues": issues, "pages": pages, "anchors": []}
        index["sources"].append(source)
        suffix = path.suffix.lower()
        try:
            anchors = pdf_items(path, issues, pages) if suffix == ".pdf" else document_items(suffix, data)
            source["anchors"] = list(anchors)
        except (ValueError, ET.ParseError):
            issues.append({"code": "material_parse_error"})
        if not source["anchors"]:
            issues.append({"code": "no_anchors"})
        markdown += [f"## {source['source_id']}", ""]
        for a in source["anchors"]:
            if BAD_TEXT.search(a["text"]):
                issues.append({"code": "text_encoding_review", "locator": a["locator"]})
            if a["kind"] == "table":
                if not markdown[-1].startswith("| " + a["locator"].rsplit(":", 1)[0] + ":"):
                    markdown += ["", f"Table {a['locator'].rsplit(':', 1)[0]} ({a['table_method']})", "",
                                 "| Anchor | " + " | ".join("Column " + str(i + 1) for i in range(len(a["cells"]))) + " |",
                                 "| " + " | ".join(["---"] * (len(a["cells"]) + 1)) + " |"]
                cells = [c.replace("|", r"\|") for c in a["cells"]]
                markdown.append("| " + a["locator"] + " | " + " | ".join(cells) + " |")
            else:
                markdown += ["", f"[{a['locator'] or '(JSON root)'}] {a['text']}"]
    for name, content in (("clean_paper.md", "\n".join(markdown) + "\n"),
                          ("source_outline.json", json.dumps(index, ensure_ascii=False, indent=2, allow_nan=False) + "\n")):
        write_work_text(work / name, content)
    return {"ok": any(s["anchors"] for s in index["sources"]), "sources": len(index["sources"]),
            "anchors": sum(len(s["anchors"]) for s in index["sources"])}

def write_work_text(path, content):
    """Replace a work-file directory entry without mutating an existing target."""
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        scratch = Path(directory) / path.name
        scratch.write_text(content, encoding="utf-8")
        scratch.replace(path)

def offline_contexts(node):
    if isinstance(node, dict):
        context = node.get("@context")
        if "@import" in node or any(item is not None and not isinstance(item, dict)
                                    for item in (context if isinstance(context, list) else [context])):
            raise ValueError("Use inline JSON-LD contexts without imports")
    for child in node if isinstance(node, list) else node.values() if isinstance(node, dict) else ():
        offline_contexts(child)

def work_directory(path):
    resolved = path.resolve()
    protected = [root for name in ("/input", "/app/output") for root in (Path(name), Path(name).resolve())]
    for candidate in (path.absolute(), resolved):
        if any(candidate == root or root in candidate.parents for root in protected):
            raise ValueError("Work directory overlaps a protected output or input subtree")
    return resolved

def validate_rdf(path):
    format_name = {".trig": "trig", ".jsonld": "json-ld", ".json": "json-ld"}.get(path.suffix.lower())
    if not format_name:
        raise ValueError("Use .trig, .jsonld or .json for RDF data")
    raw = path.read_text(encoding="utf-8-sig")
    document = strict_json(raw) if format_name == "json-ld" else None
    if BAD_TEXT.search(json.dumps(document, ensure_ascii=False) if format_name == "json-ld" else raw):
        raise ValueError("RDF contains damaged text")
    from verify_nanopub_pro import rdf_fallback
    if format_name == "json-ld":
        offline_contexts(document)
    try:
        from rdflib import Dataset, URIRef
    except ImportError:
        graphs, engine = rdf_fallback(raw, document, format_name), "stdlib"
    else:
        dataset, graphs, engine = Dataset(), {}, "rdflib"
        default = dataset.default_graph if hasattr(dataset, "default_graph") else dataset.default_context
        dataset.parse(data=raw, format=format_name, publicID=str(default.identifier))
        for graph in dataset.graphs():
            if graph.identifier != default.identifier and not len(graph):
                raise ValueError("Empty named RDF graph")
        for s, p, o, graph in dataset.quads((None, None, None, None)):
            name = getattr(graph, "identifier", graph)
            if name == default.identifier or not isinstance(name, URIRef) or not ABS.fullmatch(str(name)):
                raise ValueError("RDF data contains a default or unnamed graph")
            graphs.setdefault(str(name), set()).add((str(s) if isinstance(s, URIRef) else None, str(p),
                                                     str(o) if isinstance(o, URIRef) else None))
    used, ids, count = set(), set(), 0
    keys = [NP + part for part in ("hasAssertion", "hasProvenance", "hasPublicationInfo")]
    for head, triples in graphs.items():
        owners = [s for s, p, o in triples if (p, o) == (RDF_TYPE, NP + "Nanopublication")]
        if not owners:
            continue
        if len(owners) != 1 or not owners[0] or owners[0] in ids:
            raise ValueError("Expected one distinct Nanopublication IRI per head")
        owner, parts = owners[0], [head]
        for key in keys:
            targets = [(s, o) for s, p, o in triples if p == key]
            if len(targets) != 1 or targets[0][0] != owner or targets[0][1] not in graphs:
                raise ValueError(f"Head requires one named target for {key.split('#')[-1]}")
            parts.append(targets[0][1])
        if len(set(parts)) != 4 or set(parts) & used or set(parts) & (ids | {owner}) or owner in used:
            raise ValueError("Graph and publication IRIs must be distinct and cannot be reused")
        for graph, resource in ((parts[2], parts[1]), (parts[3], owner)):
            if not any(resource in (s, o) for s, _, o in graphs[graph]):
                raise ValueError("Provenance or publication info lacks its required RDF reference")
        used.update(parts)
        ids.add(owner)
        count += 1
    if not count or used != graphs.keys():
        raise ValueError("Expected four populated named graphs for every Nanopublication, without orphan graphs")
    return {"ok": True, "engine": engine, "nanopublications": count, "graphs": len(used)}

def validation_message(error):
    return str(error) if isinstance(error, ValueError) else type(error).__name__

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, nargs="+", help="Actual local material files")
    parser.add_argument("--case-json", type=Path)
    parser.add_argument("--task-md", type=Path)
    parser.add_argument("--work-dir", type=Path, default=Path("/app/work"))
    parser.add_argument("--validate-rdf", type=Path)
    args = parser.parse_args()
    if bool(args.input) == bool(args.validate_rdf) or (args.validate_rdf and (args.case_json or args.task_md)):
        parser.error("Choose material preparation (--input) or RDF validation (--validate-rdf)")
    try:
        work = work_directory(args.work_dir)
        if args.validate_rdf:
            report = validate_rdf(args.validate_rdf)
        else:
            work.mkdir(parents=True, exist_ok=True)
            report = prepare(work, args.input, args.case_json, args.task_md)
    except Exception as error:
        # Backend diagnostics can embed input paths. Emit controlled validation messages only.
        report = {"ok": False, "error": validation_message(error)}
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["ok"] else 1

if __name__ == "__main__":
    sys.exit(main())
