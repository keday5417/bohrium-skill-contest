#!/usr/bin/env python3
"""Build evidence-bearing PDF work products. Never publish a case result."""
import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack
import csv
import hashlib
import io
import json
import math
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
WORK_PRODUCTS = ("parsed_structure.json", "parsed_document.md",
                 "contract_summary.json", "tables_and_issues_digest.md")
BAD_GLYPH = re.compile(r"[\ufffd\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]|\(cid:\d+\)", re.I)
HEADING = re.compile(r"abstract|introduction|(?:materials and )?methods|results|discussion|conclusions?|references|acknowledg(?:e)?ments|appendix(?:\s+\w+)?|摘要|引言|方法|结果|讨论|结论|参考文献", re.I)
CAPTION = re.compile(r"^(fig(?:ure)?\.?|table|图|表)\s*([A-Z]?\d+(?:[.\-]\d+)*[a-z]?)\b", re.I)
MATERIAL = {"pdf", "pdfs", "pdf_path", "pdf_paths", "input_file", "input_files", "input_artifacts",
            "materials", "material", "documents", "document", "files", "artifacts", "attachments", "sources", "assets"}
LOCATOR = {"path", "file", "uri", "url", "file_path", "filepath", "local_path", "relative_path", "absolute_path", "mount_path"}
SUFFIXES = {".pdf", ".md", ".txt", ".xml", ".json"}

TYPES = {"object", "array", "string", "integer", "number", "boolean", "null"}
ARTIFACT_FIELDS = ("output_path", "result_path", "file", "files", "filename",
                   "artifacts", "output_files", "required_artifacts", "deliverables")
ANNOTATIONS = {"title", "description", "$comment", "$schema", "default", "examples", "format",
               "deprecated", "readOnly", "writeOnly", "example"}
RULES = {"properties", "required", "additionalProperties", "items", "type", "const", "enum",
         "minItems", "maxItems", "minLength", "maxLength", "minProperties", "maxProperties",
         "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "pattern", "uniqueItems",
         "anyOf", "oneOf", "allOf", "not"}
WRAPPERS = ("schema", "json_schema", "result_schema", "result", "fields",
            "required_fields", "required_keys", "output_fields")

def strict_json(text):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("Duplicate JSON key")
            result[key] = value
        return result

    def finite(number):
        value = float(number)
        if not math.isfinite(value):
            raise ValueError("Non-finite JSON number")
        return value
    return json.loads(text, object_pairs_hook=pairs, parse_float=finite, parse_constant=finite)

def declared_schema(spec, root=False):
    """Convert required-name lists and direct field maps. Preserve schema property names."""
    if isinstance(spec, list) and spec and all(isinstance(key, str) and key for key in spec):
        return {"type": "object", "required": spec}
    if not root and (spec is None or spec == {} or isinstance(spec, str)):
        return {"type": spec} if isinstance(spec, str) and spec in TYPES else True
    if type(spec) is bool or spec == {}:
        return spec
    if not isinstance(spec, dict):
        raise ValueError("Empty or unsupported output contract")
    if root:
        metadata = set(contract_paths(spec)) | {"notes", "instructions"}
        spec = {key: value for key, value in spec.items() if key not in metadata}
        if not spec:
            return {}
        wrappers = [key for key in WRAPPERS if key in spec and isinstance(spec[key], (dict, list))]
        structural = spec.keys() & (RULES - {"required"})
        if wrappers and not structural:
            clauses = [declared_schema(spec[key], True) for key in wrappers]
            if "required" in spec:
                clauses.append({"required": spec["required"]})
            fields = {key: value for key, value in spec.items() if key not in {*wrappers, *ANNOTATIONS, "required"}}
            if fields:
                clauses.append(declared_schema(fields, True))
            return {"type": "object", "allOf": clauses}
    if (spec.keys() & (RULES - {"required"}) or any(key.startswith("$") for key in spec) or
            isinstance(spec.get("required"), list) and set(spec) <= ANNOTATIONS | {"required"}
            and not any(name in spec for name in spec["required"] if isinstance(name, str))):
        return spec
    fields, required = {}, spec.get("required", []).copy() if isinstance(spec.get("required"), list) else []
    for name, field in spec.items():
        if name == "required" and isinstance(field, list):
            continue
        if isinstance(field, dict) and type(field.get("required")) is bool:
            if field["required"]:
                required.append(name)
            field = {key: val for key, val in field.items() if key != "required"}
            fields[name] = declared_schema(field)
        else:
            fields[name] = declared_schema(field)
            required += [name] if "required" not in spec else []
    return {"type": "object", "properties": fields, "required": required}

def contract_paths(spec):
    """Read explicitly named files from a contract envelope, excluding schema fields."""
    if not isinstance(spec, dict):
        return {}

    def paths(value):
        if isinstance(value, str):
            if (not re.search(r'[\r\n<>*?\[\]]|://', value) and value == value.strip()
                    and (" " not in value or "/" in value)
                    and re.search(r'\.[A-Za-z][A-Za-z0-9]{0,9}$', value)):
                yield value
        elif isinstance(value, list):
            for entry in value:
                yield from paths(entry)
        elif isinstance(value, dict) and value.get("required") is not False:
            for name in ("path", "output_path", "file_path", "file", "filename"):
                yield from paths(value.get(name))

    return {key: found for key in ARTIFACT_FIELDS if (found := list(dict.fromkeys(paths(spec.get(key)))))}

def path_within(path, root):
    # macOS workspaces can resolve differently cased aliases on a case-insensitive volume.
    if os.sys.platform == "darwin":
        path, root = Path(str(path).casefold()), Path(str(root).casefold())
    return path.is_relative_to(root)

def work_directory(destination):
    requested = Path(os.path.abspath(destination))
    path = Path(os.path.realpath(destination))
    if any(path_within(candidate, boundary) for candidate in (requested, path)
           for root in PROTECTED for boundary in (root, root.resolve())):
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

def read_source(path):
    resolved = path.resolve()
    output = PROTECTED[0]
    if any(path_within(candidate, root / "result.json")
           for candidate in (path.absolute(), resolved) for root in (output, output.resolve())):
        raise ValueError("Final result is outside parser scope")
    return resolved.read_bytes()

def input_paths(args, case):
    if args.input:
        return list(dict.fromkeys(path.absolute() for path in args.input)), []
    if case is None:
        return [], [{"code": "case_unavailable"}]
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
        path = root / name
        if local and path.is_file():
            found.append(path)
        else:
            issues.append({"code": "declared_material_unavailable", "material_index": len(found) + len(issues) + 1})
    if not declared:
        candidates = sorted({path for path in root.rglob("*") if path.is_file() and path.suffix.lower() == ".pdf"})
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
                for page in tree.iterfind(".//{*}page")]
    except (OSError, subprocess.SubprocessError, ET.ParseError, KeyError, ValueError):
        pass
    try:
        tree = ET.fromstring(run(work, "pdftohtml", "-q", "-xml", "-i", "-stdout", "-zoom", "1",
                                 "-noroundcoord", "-nomerge", "-enc", "UTF-8", str(path)))
        pages = []
        for number, page in enumerate(tree.findall("page"), 1):
            if int(page.attrib["number"]) != number:
                raise ValueError("Nonconsecutive Poppler page index")
            fonts = {entry.attrib["id"]: entry.attrib for entry in page.findall("fontspec")}
            blocks = []
            for row in page.findall("text"):
                x, y, width, height = (float(row.attrib[key]) for key in ("left", "top", "width", "height"))
                font = fonts.get(row.get("font"), {})
                part = span("".join(row.itertext()), (x, y, x + width, y + height),
                            size=float(font.get("size", height)), font=font.get("family"))
                blocks.append(line([part], "poppler_html"))
            pages.append((float(page.attrib["width"]), float(page.attrib["height"]), blocks, 0))
        if pages:
            return pages
    except (OSError, subprocess.SubprocessError, ET.ParseError, KeyError, ValueError):
        pass
    raw = run(work, "pdftotext", "-enc", "UTF-8", "-layout", str(path), "-").decode()
    pages = raw.split("\f")
    if raw.endswith("\f") or not raw:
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
def order(items, width, page):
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
    if cuts:
        page["gutter_candidates"] = cuts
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
def preview(path, page, number, work, args, ocr_requested, record):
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
    if not ocr_requested:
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
            if any(BAD_GLYPH.search(b["text"]) for layer in layers for b in layer[2]):
                page["flags"].append("glyph_review_required")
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
            ocr_requested = args.ocr and (scan or args.pages is not None)
            render = args.render_pages == "all" or scan and args.render_pages == "scan" or ocr_requested
            if render and (args.pages is None or index + 1 in args.pages):
                fitz_page = readers["fitz"][index] if "fitz" in readers else None
                ocr = preview(path, fitz_page, index + 1, work, args, ocr_requested, page)
                if ocr and scan:
                    page["native_low_text"] = blocks
                    blocks = ocr
                    page["flags"].append("ocr_review_required")
                    tables = []  # OCR uses visual space and cannot establish cell ownership.
                elif ocr:
                    for number, block in enumerate(ocr, 1):
                        block.update(source_id=page["source_id"], page=page["page"],
                                     block_id=f"{page['source_id']}:p{page['page']:04d}:ocr{number:04d}")
                    page["ocr_alternative_blocks"] = ocr
                    page["flags"].append("ocr_alternative_review")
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
        width = page["visual_width"] if "ocr_review_required" in page["flags"] else page["width"]
        page["blocks"] = order(body, width, page) + rest
        for number, block in enumerate(page["blocks"], 1):
            block.update(source_id=doc["source_id"], page=page["page"], block_id=f"{doc['source_id']}:p{page['page']:04d}:b{number:04d}")
            if block["kind"] == "table" and any(BAD_GLYPH.search(cell["text"]) for cell in block["cells"]):
                if "glyph_review_required" not in page["flags"]:
                    page["flags"].append("glyph_review_required")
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

def contract_summary(case, task_text):
    spec = case.get("output_contract") if case else None

    def required(schema):
        if not isinstance(schema, dict):
            return set()
        names = schema.get("required", [])
        keys = {key for key in names if isinstance(key, str)} if isinstance(names, list) else set()
        for name in ("allOf", "anyOf", "oneOf"):
            clauses = schema.get(name)
            if isinstance(clauses, list) and clauses:
                groups = [required(clause) for clause in clauses]
                keys.update(set.union(*groups) if name == "allOf" else set.intersection(*groups))
        return keys

    paths = contract_paths(spec)
    summary = {"case_id": case.get("case_id") if case else None, "output_contract": spec,
               "required_top_level": [], "declared_output_paths": paths,
               "harbor_result_path": "/app/output/result.json",
               "task_output_paths": list(dict.fromkeys(re.findall(
                   r"/app/output/(?:[\w./-]+/)?[\w.-]+\.[A-Za-z0-9]+", task_text))),
               "worksheet_conventions": {"page": "1-based physical PDF page, separate from printed label",
                   "reading_order": "pages[].blocks in candidate order, column is 1-based or full",
                   "table_grid": "cells are 1-based origins with rowspan and colspan, rows uses null for non-origin slots"},
               "task_layout_and_delivery_lines": [row for row in task_text.splitlines()
                   if re.search(r"页|栏|表|交付|附件|产物|公式|脚注|扫描|\b(?:pages?|columns?|tables?|"
                                r"artifacts?|deliverables?|output|rowspan|colspan|OCR|formula)\b", row, re.I)]}
    try:
        summary["required_top_level"] = sorted(required(declared_schema(spec, True)))
    except ValueError:
        summary["contract_review_required"] = "Read the original output_contract"
    return summary

def digest(documents, issues):
    out = ["# Table and issue review", "",
           "Candidate anchors use 1-based physical pages. Full evidence is in parsed_structure.json.", ""]
    out.extend(f"- {issue['code']}" for issue in issues)
    for doc in documents:
        out += [f"## {doc['source_id']} · {doc['total_pages']} physical pages", ""]
        out.extend(f"- Source issue: {issue}" for issue in doc["issues"])
        for page in doc["pages"]:
            blocks = page["blocks"]
            gutters = page.get("gutter_candidates", [])
            flags = page["flags"]
            candidates = [b for b in blocks if b.get("column") == "full"
                          or b["kind"] in {"table", "table_caption", "equation_candidate"}]
            if not (gutters or flags or candidates or page.get("preview")):
                continue
            out += ["", f"### [p.{page['page']}]", ""]
            if flags:
                out.append("- Issues: " + ", ".join(flags))
            if page.get("preview"):
                out.append(f"- Preview: `{page['preview']}`")
            if gutters:
                out.append("- Candidate gutter x (pt): " + ", ".join(f"{x:.1f}" for x in gutters))
            indices = {block["block_id"]: index for index, block in enumerate(blocks)}
            for block in candidates:
                index = indices[block["block_id"]]
                anchor = block["block_id"]
                if block.get("column") == "full":
                    previous = blocks[index - 1]["block_id"] if index else "page start"
                    next_body = blocks[index + 1] if index + 1 < len(blocks) else None
                    following = next_body["block_id"] if next_body and next_body.get("column") else "end of ordered blocks"
                    out.append(f"- Cross-gutter boundary: {previous} → {anchor} → {following} at {block['bbox']}")
                if block["kind"] == "table":
                    rows = block["rows"]
                    merged = [cell for cell in block["cells"] if cell["rowspan"] > 1 or cell["colspan"] > 1]
                    out.append(f"- Table {anchor} at {block['bbox']}: {len(rows)}×{len(rows[0])}, "
                               f"{len(merged)} merged cells, {block['uncovered_slots']} uncovered slots")
                    for cell in merged[:12]:
                        out.append(f"  - r{cell['row']}c{cell['col']} spans {cell['rowspan']}×{cell['colspan']} at {cell['bbox']}")
                    if len(merged) > 12:
                        out.append("  - Remaining merge boundaries are in structure JSON.")
                    out.append("  - Grid preview, up to 6 rows × 8 columns. null marks a non-origin slot.")
                    for row in rows[:6]:
                        excerpt = [value[:80] + ("…" if len(value) > 80 else "") if value is not None else None
                                   for value in row[:8]]
                        out.append("    - " + json.dumps(excerpt, ensure_ascii=False))
                elif block["kind"] in {"table_caption", "equation_candidate"}:
                    out.append(f"- {block['kind']} {anchor} at {block['bbox']}: {block['text'][:120]}")
    return ("\n".join(out) + "\n").encode()

def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--case", type=Path, default=Path("/input/case.json"))
    cli.add_argument("--task", type=Path, help="Task text. Defaults to task.md beside the case.")
    cli.add_argument("--input", type=Path, action="append", help="Exact PDF or auxiliary file. Repeat for multiple sources.")
    cli.add_argument("--work-dir", type=Path, default=HARBOR)
    cli.add_argument("--render-pages", nargs="?", const="all", choices=("all", "scan", "none"), default="none")
    cli.add_argument("--ocr", action="store_true")
    cli.add_argument("--pages", type=int, nargs="+", help="Limit raster/OCR to these physical pages.")
    cli.add_argument("--lang", default="eng")
    cli.add_argument("--psm", type=int, choices=(1, 3, 4, 6, 11, 12), default=3)
    cli.add_argument("--dpi", type=int, choices=range(72, 401), metavar="72..400", default=230)
    args = cli.parse_args()
    if args.pages and min(args.pages) < 1:
        cli.error("--pages uses positive physical page numbers")
    try:
        work = work_directory(args.work_dir)
    except (ValueError, OSError, RuntimeError):
        cli.exit(2, "Cannot use work directory\n")
    task = args.task or args.case.with_name("task.md")
    issues = []
    try:
        case = strict_json(read_source(args.case).decode("utf-8-sig"))
        if not isinstance(case, dict):
            raise ValueError("Case must be a JSON object")
    except (ValueError, OSError, RuntimeError):
        case = None
        issues.append({"code": "case_unavailable_or_invalid"})
    try:
        task_text = read_source(task).decode("utf-8-sig")
    except (ValueError, OSError, RuntimeError):
        task_text = ""
        if case is not None or args.task:
            issues.append({"code": "task_unavailable_or_invalid"})
    try:
        paths, material_issues = input_paths(args, case)
    except (ValueError, OSError, RuntimeError, RecursionError):
        paths, material_issues = [], [{"code": "material_discovery_failed"}]
    issues.extend(material_issues)
    reserved = {work / name for name in WORK_PRODUCTS}
    try:
        candidates = [candidate for path in [args.case, task, *paths]
                      for candidate in (path.parent.resolve() / path.name, path.resolve())]
        if any(any(path_within(candidate, product) for product in reserved)
               or path_within(candidate.parent, work) and re.fullmatch(r"s\d+-p\d+\.png", candidate.name, re.I)
               for candidate in candidates):
            cli.exit(2, "Input collides with a work product\n")
        paths = list(dict.fromkeys(path.resolve() for path in paths))
    except (OSError, RuntimeError):
        cli.exit(2, "Cannot resolve input paths\n")
    docs = []
    for number, path in enumerate(paths, 1):
        source = {"source_id": f"s{number:03d}", "pages": [], "scanned_pages": [], "issues": []}
        docs.append(source)
        try:
            if path.suffix.lower() not in SUFFIXES:
                raise ValueError("Unsupported source")
            raw = read_source(path)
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
    save(work / "parsed_structure.json", {"version": "4.0", "documents": docs, "issues": issues})
    save(work / "contract_summary.json", contract_summary(case, task_text))
    save(work / "tables_and_issues_digest.md", digest(docs, issues))
    print(f"Sources: {len(docs)}. Physical pages: {sum(d['total_pages'] for d in docs)}.")
    return 0 if any(d["pages"] or d.get("unpaged_text") for d in docs) else 2

if __name__ == "__main__":
    raise SystemExit(main())
