#!/usr/bin/env python3
"""Build evidence-bearing PDF work products. Never publish a case result."""
import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
from statistics import median
from urllib.parse import unquote, urlsplit
import struct
import subprocess
import tempfile
import xml.etree.ElementTree as ET

HARBOR = Path("/app/work")
PROTECTED = (Path("/app/output"), Path("/input"))
BAD_GLYPH = re.compile(r"[\ufffd\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]|\(cid:\d+\)", re.I)
HEADING = re.compile(r"abstract|introduction|(?:materials and )?methods|results|discussion|conclusions?|references|acknowledg(?:e)?ments|appendix(?:\s+\w+)?|摘要|引言|方法|结果|讨论|结论|参考文献", re.I)
CAPTION = re.compile(r"^(fig(?:ure)?\.?|table|图|表)\s*([A-Z]?\d+(?:[.\-]\d+)*[a-z]?)\b", re.I)
MATERIAL = {"pdf", "pdfs", "pdf_path", "pdf_paths", "input_file", "input_files", "input_artifacts",
            "materials", "material", "documents", "document", "files", "artifacts", "attachments", "sources", "assets"}
LOCATOR = {"path", "file", "uri", "url", "file_path", "filepath", "local_path", "relative_path", "absolute_path", "mount_path"}
SUFFIXES = {".pdf", ".md", ".txt", ".xml", ".json"}

def work_directory(destination):
    requested = Path(os.path.abspath(destination))
    path = Path(os.path.realpath(destination))
    if any(requested.is_relative_to(root) or path.is_relative_to(root)
           or path.is_relative_to(Path(os.path.realpath(root))) for root in PROTECTED):
        raise ValueError("Work directory must stay outside /app/output and /input")
    path.mkdir(parents=True, exist_ok=True)
    return path
def save(path, payload):
    if not isinstance(payload, bytes):
        payload = (json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(payload)
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
def run(work, *command, data=None):
    env = dict(os.environ, TMPDIR=str(work), TMP=str(work), TEMP=str(work))
    return subprocess.run(command, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          cwd=work, env=env, check=True, timeout=45).stdout

def input_paths(args):
    if args.input:
        return list(dict.fromkeys(path.resolve() for path in args.input)), []
    case = json.loads(args.case.read_text(encoding="utf-8-sig"))
    found, issues, declared = [], [], []
    def visit(node, active=False):
        if isinstance(node, dict):
            exact = bool(node.keys() & (LOCATOR | MATERIAL))
            for key, child in node.items():
                if key not in {"output_contract", "expected_output", "examples", "rubric"}:
                    visit(child, key in MATERIAL or (active and (not exact or key in LOCATOR)))
        elif isinstance(node, list):
            for child in node:
                visit(child, active)
        elif active and isinstance(node, str) and not re.search(r"[\x00\r\n]", node):
            uri = urlsplit(node) if "://" in node or node.startswith("file:") else None
            name = unquote(uri.path) if uri else node
            if Path(name).suffix.lower() in SUFFIXES:
                declared.append((name, uri is None or (uri.scheme == "file" and uri.netloc in ("", "localhost"))))
    visit(case)
    root = args.case.resolve().parent
    for name, local in dict.fromkeys(declared):
        path = (root / name).resolve()
        if local and path.is_file():
            found.append(path)
        else:
            issues.append({"code": "declared_material_unavailable", "material_index": len(found) + len(issues) + 1})
    if not declared:
        candidates = sorted({path.resolve() for path in root.rglob("*") if path.is_file() and path.suffix.lower() == ".pdf"})
        if len(candidates) == 1:
            found = candidates
            issues.append({"code": "source_discovered_verify_scope"})
        else:
            issues.append({"code": "pdf_scope_ambiguous" if candidates else "pdf_missing"})
    return list(dict.fromkeys(found)), issues

def union(boxes):
    boxes = list(boxes)
    return [min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes)]
def span(text, box, **style):
    return {"text": text, "bbox": list(box), **style}
def line(spans, engine, separator=""):
    text = separator.join(part["text"] for part in spans)
    return {"text": text, "spans": spans, "bbox": union(p["bbox"] for p in spans),
            "method": engine, "kind": "text"}

def native(page, engine):
    if engine == "fitz":
        blocks = page.get_text("dict", flags=3)["blocks"]
        lines = [line([span(s["text"], s["bbox"], size=s["size"], font=s["font"], flags=s["flags"],
                            origin=list(s["origin"])) for s in row["spans"]], engine)
                 for block in blocks for row in block.get("lines", []) if row["spans"]]
        return page.cropbox.width, page.cropbox.height, lines, page.rotation
    lines = []
    for row in page.extract_text_lines(layout=False, strip=True, return_chars=True):
        groups = [[]]
        chars = sorted(row["chars"], key=lambda char: char["x0"])
        for char in chars:
            if groups[-1] and char["x0"] - groups[-1][-1]["bbox"][2] > max(18, char["size"] * 2.3):
                groups.append([])
            groups[-1].append(span(char["text"], [char[k] for k in ("x0", "top", "x1", "bottom")],
                                    size=char["size"], font=char["fontname"]))
        for group in filter(None, groups):
            entry = line(group, engine)
            pieces = [group[0]["text"]]
            for left, right in zip(group, group[1:]):
                gap = right["bbox"][0] - left["bbox"][2]
                pieces.append((" " if gap > max(1, right["size"] * .22) else "") + right["text"])
            entry["text"] = "".join(pieces) if len(groups) > 1 else row["text"]
            lines.append(entry)
    return page.width, page.height, lines, 0

def poppler(path, work):
    try:
        tree = ET.fromstring(run(work, "pdftotext", "-enc", "UTF-8", "-bbox-layout", "-cropbox", str(path), "-"))
        def bounds(element):
            return [float(element.attrib[key]) for key in ("xMin", "yMin", "xMax", "yMax")]
        return [(float(page.attrib["width"]), float(page.attrib["height"]),
                 [line([span("".join(w.itertext()), box, size=box[3] - box[1]) for w in row.findall("{*}word") for box in (bounds(w),)], "poppler_bbox", " ")
                  for row in page.iterfind(".//{*}line") if row.find("{*}word") is not None], 0)
                for page in tree.iterfind(".//{*}page") if "width" in page.attrib]
    except (OSError, subprocess.SubprocessError, ET.ParseError, KeyError, ValueError):
        raw = run(work, "pdftotext", "-enc", "UTF-8", "-layout", str(path), "-").decode()
        pages = raw.split("\f")
        if raw.endswith("\f"):
            pages.pop()
        return [(None, None, [{"text": row, "bbox": None, "spans": [], "method": "poppler_layout", "kind": "text"}
                              for row in page.splitlines() if row.strip()], 0) for page in pages]

def intersection(a, b):
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
def area(box):
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])
def table_extract(table, engine):
    matrix = table.extract()
    entries = [(list(box), matrix[r][c]) for r, row in enumerate(table.rows)
               for c, box in enumerate(row.cells) if box is not None]
    def axis(values):
        edges = []
        for value in sorted(values):
            if not edges or value - edges[-1] > 2:
                edges.append(value)
        return edges
    cols = axis(box[i] for box, _ in entries for i in (0, 2))
    rows = axis(box[i] for box, _ in entries for i in (1, 3))
    if len(cols) < 3 or len(rows) < 3 or (len(cols) - 1) * (len(rows) - 1) > 10000:
        return None
    grid = [[None] * (len(cols) - 1) for _ in rows[1:]]
    cells, occupied = [], set()
    for box, text in entries:
        c, r, end_c, end_r = [min(range(len(edges)), key=lambda i: abs(edges[i] - value))
                              for value, edges in zip(box, (cols, rows, cols, rows))]
        covered = {(y, x) for y in range(r, end_r) for x in range(c, end_c)}
        if not covered or occupied & covered:
            raise ValueError("Conflicting grid cells")
        occupied.update(covered)
        value = "" if text is None else str(text)
        grid[r][c] = value
        cells.append({"row": r + 1, "col": c + 1, "rowspan": end_r - r, "colspan": end_c - c,
                      "bbox": box, "text": value})
    return {"kind": "table", "method": engine, "bbox": list(table.bbox), "rows": grid, "cells": cells,
            "uncovered_slots": sum(map(len, grid)) - len(occupied), "header_rows": None, "review_required": True}
def classify(item, height, typical, repeated):
    text, box = item["text"].strip(), item["bbox"]
    size = median([s.get("size", 0) for s in item["spans"]]) if item["spans"] else 0
    if box and height and ((box[1] < height * .075 or box[3] > height * .935) and
                           (text in repeated or re.fullmatch(r"\d+|[ivxlcdm]{1,5}", text, re.I))):
        return "running_margin"
    match = CAPTION.match(text)
    if match and (re.match(r"^\s*[:.\-–—]", text[match.end():]) or
                  not re.match(r"\s+(?:shows?|reports?|lists?|illustrates?|presents?)\b", text[match.end():], re.I)):
        item["label"] = match.group(2)
        return "table_caption" if match.group(1).lower() in ("table", "表") else "figure_caption"
    if box and height and box[1] > height * .80 and re.match(r"^[*†‡⁎¹²³⁴⁵⁶⁷⁸⁹]|^\d+[.)]\s", text) and (not size or size < typical * .94):
        return "footnote_candidate"
    number = re.search(r"\(([A-Za-z]?\d+(?:[.\-]\d+)*)\)$", text)
    if re.search(r"[=∑∫≈≡≤≥]", text) and (number or len(text.split()) <= 12):
        item["label"] = number.group(1) if number else None
        return "equation_candidate"
    numbered = re.match(r"^(\d+(?:\.\d+)*)(?:[.)])?\s+\D", text)
    if len(text) <= 150 and not text.endswith((".", ",", ";")) and (HEADING.fullmatch(text) or
            (size > 0 and size >= typical * 1.17) or (numbered and len(text.split()) <= 12)):
        item["level"] = min(6, numbered.group(1).count(".") + 2) if numbered else (1 if size > typical * 1.45 else 2)
        return "heading_candidate"
    return "text"
def order(items, width):
    if not width or not items:
        return items
    # A gutter needs several persistent, horizontally separated lines on both sides.
    main = [b["bbox"] for b in items if b["kind"] == "text" and b["bbox"][2] - b["bbox"][0] >= width * .09]
    scores = []
    for step in range(19, 82):
        x, margin = step * width / 100, width * .009
        left = [b for b in main if b[2] <= x - margin]
        right = [b for b in main if b[0] >= x + margin]
        bands = lambda boxes: {int(b[1] // 18) for b in boxes}
        right_bands = bands(right)
        shared = {y for y in bands(left) if any(k in right_bands for k in (y - 1, y, y + 1))}
        if len(shared) >= 3 and min(len(left), len(right)) >= 3:
            crossing = len(main) - len(left) - len(right)
            if crossing <= max(2, min(len(left), len(right)) // 2):
                scores.append((len(shared) - crossing, min(x - max(b[2] for b in left),
                                                          min(b[0] for b in right) - x), x))
    cuts = []
    for _, _, x in sorted(scores, reverse=True):
        if len(cuts) < 2 and all(abs(x - prior) > width * .21 for prior in cuts):
            cuts.append(x)
    cuts.sort()
    ordered, pending = [], []
    xy = lambda b: (b["bbox"][1], b["bbox"][0])
    for item in sorted(items, key=xy):
        x0, _, x1, _ = item["bbox"]
        item["column"] = 1 + sum(cut < (x0 + x1) / 2 for cut in cuts)
        if any(x0 + 4 < cut < x1 - 4 for cut in cuts):
            ordered.extend(sorted(pending, key=lambda b: (b["column"], *xy(b))))
            item["column"] = "full"
            ordered.append(item)
            pending.clear()
        else:
            pending.append(item)
    return ordered + sorted(pending, key=lambda b: (b["column"], *xy(b)))
def preview(path, page, number, work, args, scan, record):
    try:
        try:
            png = page.get_pixmap(dpi=args.dpi, alpha=False).tobytes("png") if page is not None else b""
        except (OSError, RuntimeError, ValueError, AttributeError):
            png = b""
        if not png:
            png = run(work, "pdftoppm", "-f", str(number), "-l", str(number), "-r", str(args.dpi),
                      "-cropbox", "-singlefile", "-png", str(path))
        px, py = struct.unpack(">II", png[16:24])
        if not png.startswith(b"\x89PNG\r\n\x1a\n") or min(px, py) < 1:
            raise ValueError("Invalid PNG")
        name = f"{record['source_id']}-p{number:04d}.png"
        save(work / name, png)
        record["preview"] = name
    except (OSError, ValueError, RuntimeError, struct.error, subprocess.SubprocessError) as exc:
        record["flags"].append("preview_unavailable:" + type(exc).__name__)
        return []
    if not (args.ocr and scan):
        return []
    try:
        tsv = run(work, "tesseract", "stdin", "stdout", "-l", args.lang, "--psm", str(args.psm), "tsv", data=png)
        rows = defaultdict(list)
        sx, sy = (record["visual_width"] or px * 72 / args.dpi) / px, (record["visual_height"] or py * 72 / args.dpi) / py
        for word in csv.DictReader(io.StringIO(tsv.decode()), delimiter="\t"):
            if word["level"] != "5" or not word["text"].strip():
                continue
            x, y, w, h = (int(word[key]) for key in ("left", "top", "width", "height"))
            rows[tuple(word[key] for key in ("block_num", "par_num", "line_num"))].append(
                span(word["text"], (x * sx, y * sy, (x + w) * sx, (y + h) * sy), confidence=float(word["conf"])))
        if rows:
            return [line(parts, "tesseract", " ") for parts in rows.values()]
        record["flags"].append("ocr_empty")
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
        record["flags"].append("ocr_unavailable:" + type(exc).__name__)
    return []
def pdf_pages(path, work, args, doc):
    with ExitStack() as stack:
        readers = {}
        for engine, module in (("fitz", "fitz"), ("pdfplumber", "pdfplumber")):
            try:
                reader = stack.enter_context(__import__(module).open(str(path)))
                if not getattr(reader, "needs_pass", False):
                    readers[engine] = reader if engine == "fitz" else reader.pages
                else:
                    doc["issues"].append("encrypted_pdf")
            except Exception as exc:
                doc["issues"].append(engine + "_unavailable:" + type(exc).__name__)
        fallback = None
        total = len(next(iter(readers.values()))) if readers else 0
        if not total:
            fallback = poppler(path, work)
            total = len(fallback)
        for index in range(total):
            page = {"page": index + 1, "source_id": doc["source_id"], "flags": [], "blocks": []}
            layers, tables = [], []
            for engine, reader in readers.items():
                try:
                    native_page = reader[index]
                    if not layers or not layers[0][2] or any(BAD_GLYPH.search(b["text"]) for b in layers[0][2]):
                        layers.append(native(native_page, engine))
                    if hasattr(native_page, "find_tables"):
                        result = native_page.find_tables()
                        for candidate in getattr(result, "tables", result):
                            parsed = table_extract(candidate, engine)
                            if parsed and not any(intersection(parsed["bbox"], t["bbox"]) >
                                                  .6 * max(area(t["bbox"]), area(parsed["bbox"])) for t in tables):
                                tables.append(parsed)
                except Exception as exc:
                    page["flags"].append(engine + "_page_or_table:" + type(exc).__name__)
            if not layers or not layers[0][2] or any(BAD_GLYPH.search(b["text"]) for b in layers[0][2]):
                try:
                    fallback = poppler(path, work) if fallback is None else fallback
                    layers.append(fallback[index])
                except (OSError, ValueError, IndexError, subprocess.SubprocessError) as exc:
                    page["flags"].append("poppler_unavailable:" + type(exc).__name__)
            width, height, blocks, rotation = max(layers, key=lambda layer: (
                bool(layer[2]), not any(BAD_GLYPH.search(b["text"]) for b in layer[2])), default=(None, None, [], 0))
            if not width:
                page["flags"].append("coordinates_unavailable")
            chars = sum(sum(char.isalnum() for char in b["text"]) for b in blocks)
            scan = chars < 24
            if scan:
                doc["scanned_pages"].append(index + 1)
                page["flags"].append("low_text_verify_scan")
            visual_width, visual_height = (height, width) if rotation % 180 else (width, height)
            page.update(width=width, height=height, visual_width=visual_width, visual_height=visual_height,
                        rotation=rotation, native_chars=chars, scanned_candidate=scan)
            render = args.render_pages == "all" or scan and (args.render_pages == "scan" or args.ocr)
            if render and (args.pages is None or index + 1 in args.pages):
                fitz_page = readers["fitz"][index] if "fitz" in readers else None
                ocr = preview(path, fitz_page, index + 1, work, args, scan, page)
                if ocr:
                    page["native_low_text"] = blocks
                    blocks = ocr
                    page["flags"].append("ocr_review_required")
                    tables = []  # OCR uses visual space and cannot establish cell ownership.
            present = [b for b in blocks if b["text"].strip() and not (b["bbox"] and
                       any(intersection(b["bbox"], t["bbox"]) > .8 * area(b["bbox"]) for t in tables))]
            page["blocks"] = present + tables
            yield page
def structure(doc):
    margins = Counter(text for page in doc["pages"] for text in {
        b["text"].strip() for b in page["blocks"] if "text" in b and b["bbox"] and page["height"] and
        (b["bbox"][1] < page["height"] * .075 or b["bbox"][3] > page["height"] * .935)})
    repeated = {text for text, count in margins.items() if count >= 2}
    for page in doc["pages"]:
        blocks = page["blocks"]
        sizes = [s["size"] for b in blocks for s in b.get("spans", []) if s.get("size", 0) > 0]
        typical = median(sizes) if sizes else 0
        for block in blocks:
            if "text" in block:
                block["kind"] = classify(block, page["visual_height"] if "ocr_review_required" in page["flags"] else page["height"],
                                         typical, repeated)
                if BAD_GLYPH.search(block["text"]) and "glyph_review_required" not in page["flags"]:
                    page["flags"].append("glyph_review_required")
        body = [b for b in blocks if b["bbox"] and b["kind"] != "running_margin"]
        rest = [b for b in blocks if not b["bbox"] or b["kind"] == "running_margin"]
        # Without coordinates, preserve engine order. OCR anchors use visual coordinates.
        page["blocks"] = order(body, page["visual_width"] if "ocr_review_required" in page["flags"] else page["width"]) + rest
        for number, block in enumerate(page["blocks"], 1):
            block.update(source_id=doc["source_id"], page=page["page"], block_id=f"{doc['source_id']}:p{page['page']:04d}:b{number:04d}")
def markdown(documents):
    def cell(value):
        return "" if value is None else value.replace("\\", "\\\\").replace("|", "\\|").replace("\n", "<br>")
    out = ["# PDF extraction worksheet", ""]
    for doc in documents:
        out.extend([f"## {doc['source_id']}", ""])
        for page in doc["pages"]:
            out.extend([f"### [p.{page['page']}]", ""])
            for b in page["blocks"]:
                out.append(f"**{b['kind']}** `{b['block_id']}`")
                if b["kind"] == "table":
                    out += ["| " + " | ".join(f"Column {i + 1}" for i in range(len(b["rows"][0]))) + " |",
                            "| " + " | ".join("---" for _ in b["rows"][0]) + " |"]
                    out.extend("| " + " | ".join(map(cell, row)) + " |" for row in b["rows"])
                else:
                    out.append(b["text"])
                out.append("")
        if "unpaged_text" in doc:
            out += ["### Unpaged auxiliary source", "", doc["unpaged_text"], ""]
    return ("\n".join(out) + "\n").encode()

def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--case", type=Path, default=Path("/input/case.json"))
    cli.add_argument("--input", type=Path, action="append", help="Exact PDF or auxiliary file. Repeat for multiple sources.")
    cli.add_argument("--work-dir", type=Path, default=HARBOR)
    cli.add_argument("--render-pages", nargs="?", const="all", choices=("all", "scan", "none"), default="none")
    cli.add_argument("--ocr", action="store_true")
    cli.add_argument("--pages", type=int, nargs="+", help="Limit raster/OCR to these physical pages.")
    cli.add_argument("--lang", default="eng")
    cli.add_argument("--psm", type=int, choices=(1, 3, 4, 6, 11, 12), default=3)
    cli.add_argument("--dpi", type=int, choices=range(72, 401), metavar="72..400", default=230)
    args = cli.parse_args()
    try:
        work = work_directory(args.work_dir)
        paths, issues = input_paths(args)
    except (ValueError, OSError) as exc:
        cli.exit(2, "Cannot read case or use work directory: " + type(exc).__name__ + "\n")
    docs = []
    for number, path in enumerate(paths, 1):
        source = {"source_id": f"s{number:03d}", "pages": [], "scanned_pages": [], "issues": []}
        docs.append(source)
        try:
            if path in (work / "parsed_structure.json", work / "parsed_document.md") or path.suffix.lower() not in SUFFIXES:
                raise ValueError("Unsupported source or work-product collision")
            raw = path.read_bytes()
            source.update(sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw), extension=path.suffix.lower())
            if path.suffix.lower() == ".pdf":
                source["pages"].extend(pdf_pages(path, work, args, source))
                structure(source)
            else:
                source["unpaged_text"] = raw.decode("utf-8-sig")
                source["issues"].append("auxiliary_text_no_pdf_anchors")
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            source["issues"].append("source_unavailable:" + type(exc).__name__)
        source["total_pages"] = len(source["pages"])
    save(work / "parsed_document.md", markdown(docs))
    save(work / "parsed_structure.json", {"version": "3.0", "documents": docs, "issues": issues})
    print(f"Sources: {len(docs)}. Physical pages: {sum(d['total_pages'] for d in docs)}.")
    return 0 if any(d["pages"] or d.get("unpaged_text") for d in docs) else 2

if __name__ == "__main__":
    raise SystemExit(main())
