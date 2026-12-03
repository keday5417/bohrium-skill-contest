#!/usr/bin/env python3
"""Build evidence-bearing PDF work products. Never publish a case result."""
import argparse
from collections import Counter, defaultdict
from contextlib import ExitStack, contextmanager
import csv
import fcntl
from functools import lru_cache
import hashlib
from html import escape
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
HEADING = re.compile(r"abstract|introduction|(?:materials and )?methods|results|discussion|conclusions?|references|bibliography|acknowledg(?:e)?ments|appendix(?:\s+\w+)?|摘要|引言|方法|结果|讨论|结论|参考文献", re.I)
SECTION_NUMBER = r"\d+(?:\.\d+)*[.)、]?"
NUMBERED_HEADING = re.compile(rf"^({SECTION_NUMBER})\s+(\S.*)$")
QUANTITY_START = re.compile(
    r"^\d+(?:[.,]\d+)*\s*(?:%|(?:bytes?|kb|mb|gb|years?|days?|hours?|minutes?|seconds?|ms|us|ns|"
    r"percent|items?|pages?|rows?|cols?|samples?|epochs?|steps?)(?!\w))", re.I)
CAPTION = re.compile(r"^(fig(?:ure)?\.?|table|图|续表|表)\s*([A-Z]?\d+(?:[.\-]\d+)*[a-z]?|[IVXLCDM]+)"
                     r"(?![A-Za-z0-9])", re.I)
CONTINUED = re.compile(r"\b(?:continued|cont['’]?d)\b|\bcont\.|续表|[（(]\s*续\s*[)）]", re.I)
TABLE_CAPTIONS = {"table", "表", "续表"}
EQUATION_LABEL = re.compile(r"\(([A-Za-z]?\d+(?:[.\-]\d+)*)\)")
MATH = re.compile(r"[=∑∫≈≡≤≥∂√∏∇]|\b[α-ωΑ-Ω]\s*[+−×/]")
REFERENCE = re.compile(r"^\[\d+\]|^\d+[.)]\s")
TERMINAL = re.compile(r"""[.!?。！？][”’"')\]）]*$""")
DEHYPHENATE = set("""
    analysis application approximation characteristic communication comparison computation
    configuration correlation decomposition determination development distribution document
    experimental extraction implementation information international laboratory measurement
    methodology normalization observations optimization paragraph performance probability
    publication reconstruction representation resolution scientific simulation transformation
""".split())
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

@contextmanager
def work_lock(path):
    # Serialize writers without leaving a lock artifact in the worksheet.
    fd = os.open(path, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)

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
    result = output / "result.json"
    if any(path_within(candidate, root)
           for candidate in (Path(os.path.abspath(path)), resolved) for root in (output, output.resolve())):
        raise ValueError("Final result is outside parser scope")
    try:
        if resolved.samefile(result):
            raise ValueError("Final result alias is outside parser scope")
    except FileNotFoundError:
        pass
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

def line(spans, engine, separator="", **geometry):
    return {"text": separator.join(part["text"] for part in spans), "spans": spans,
            "bbox": union(part["bbox"] for part in spans), "method": engine,
            "kind": "text", "origin": "ocr" if engine == "tesseract" else "native", **geometry}

def native(page, engine):
    if engine == "fitz":
        blocks = page.get_text("dict", flags=3)["blocks"]
        lines = [line([span(s["text"], s["bbox"], size=s["size"], font=s["font"], flags=s["flags"],
                            baseline=s["origin"][1]) for s in row["spans"]], engine,
                      source_block=number, horizontal=row.get("dir", (1, 0))[0] > .95)
                 for number, block in enumerate(blocks) for row in block.get("lines", []) if row["spans"]]
        return page.cropbox.width, page.cropbox.height, lines, page.rotation
    lines = []
    for row in page.extract_text_lines(layout=False, strip=True, return_chars=True):
        groups = [[]]
        for char in sorted(row["chars"], key=lambda char: char["x0"]):
            if groups[-1] and char["x0"] - groups[-1][-1]["bbox"][2] > max(18, char["size"] * 2.3):
                groups.append([])
            groups[-1].append(span(char["text"], [char[k] for k in ("x0", "top", "x1", "bottom")],
                                    size=char["size"], font=char["fontname"], baseline=char["bottom"]))
        lines.extend(line(group, engine) for group in filter(None, groups))
    return page.width, page.height, lines, page.rotation

def poppler_frames(path, work, count):
    try:
        data = run(work, "pdfinfo", "-f", "1", "-l", str(count), "-box", str(path)).decode(errors="replace")
    except (OSError, subprocess.SubprocessError):
        return {}
    frames = defaultdict(dict)
    for page, key, value in re.findall(r"^Page\s+(\d+)\s+(rot|MediaBox|CropBox):\s*(.+)$", data, re.M):
        frames[int(page)][key] = tuple(value.split())
    return frames

def poppler(path, work):
    # XML exposes font sizes and separately positioned spans, including scripts.
    xml_pages, frames = [], {}
    try:
        tree = ET.fromstring(run(work, "pdftohtml", "-q", "-xml", "-i", "-stdout", "-zoom", "1",
                                 "-noroundcoord", "-nomerge", "-enc", "UTF-8", str(path)))
        fonts = {}
        for number, page in enumerate(tree.findall("page"), 1):
            if int(page.attrib["number"]) != number:
                raise ValueError("Nonconsecutive Poppler page index")
            fonts.update({entry.attrib["id"]: entry.attrib for entry in page.findall("fontspec")})
            lines = []
            for row in page.findall("text"):
                x, y, width, height = (float(row.attrib[key]) for key in ("left", "top", "width", "height"))
                font = fonts.get(row.get("font"), {})
                size = float(font.get("size", height))
                value = "".join(row.itertext())
                bold_chars = sum(len("".join(tag.itertext()).strip()) for tag in row.iter("b"))
                part = span(value, (x, y, x + width, y + height),
                            size=size, font=font.get("family"), bold=bold_chars > len(value.strip()) / 2,
                            baseline=y + height * .78)
                lines.append(line([part], "poppler_html"))
            xml_pages.append((float(page.attrib["width"]), float(page.attrib["height"]), lines, 0))
        frames = poppler_frames(path, work, len(xml_pages)) if xml_pages else {}
        need_crop = {number for number, frame in frames.items()
                     if frame.get("MediaBox") != frame.get("CropBox") or frame.get("rot", ("0",)) != ("0",)}
        if xml_pages and not need_crop:
            return xml_pages
    except (OSError, subprocess.SubprocessError, ET.ParseError, KeyError, ValueError):
        xml_pages, need_crop = [], set()
    try:
        tree = ET.fromstring(run(work, "pdftotext", "-enc", "UTF-8", "-bbox-layout", "-cropbox", str(path), "-"))

        def bounds(element):
            return [float(element.attrib[key]) for key in ("xMin", "yMin", "xMax", "yMax")]

        pages = []
        for number, page in enumerate(tree.iterfind(".//{*}page"), 1):
            if xml_pages and number not in need_crop:
                pages.append(xml_pages[number - 1])
                continue
            lines = []
            for row in page.iterfind(".//{*}line"):
                parts = [span("".join(word.itertext()), bounds(word)) for word in row.findall("{*}word")]
                if parts:
                    lines.append(line(parts, "poppler_bbox", " "))
            pages.append((float(page.attrib["width"]), float(page.attrib["height"]), lines, 0))
        if pages:
            frames = frames or poppler_frames(path, work, len(pages))
            for number, (width, height, lines, rotation) in enumerate(pages, 1):
                if frames.get(number, {}).get("rot") in {("90",), ("270",)}:
                    for item in lines:
                        item["horizontal"] = item["bbox"][2] - item["bbox"][0] > item["bbox"][3] - item["bbox"][1]
                    # BBox output reports raw page dimensions and visible coordinates.
                    pages[number - 1] = (height, width, lines, rotation)
            return pages
    except (OSError, subprocess.SubprocessError, ET.ParseError, KeyError, ValueError):
        pass
    if xml_pages:
        return [(None, None, [{**line, "bbox": None, "spans": []} for line in lines], 0)
                if number in need_crop else (width, height, lines, rotation)
                for number, (width, height, lines, rotation) in enumerate(xml_pages, 1)]
    raw = run(work, "pdftotext", "-enc", "UTF-8", "-layout", str(path), "-").decode()
    pages = raw.split("")
    if not pages[-1]:
        pages.pop()
    return [(None, None, [{"text": row, "bbox": None, "spans": [], "method": "poppler_layout",
                          "kind": "text", "origin": "native"} for row in page.splitlines() if row.strip()], 0)
    for page in pages]

def point_size(item):
    if item.get("spans"):
        stats = [(part.get("size", 0), len(part["text"].strip())) for part in item["spans"]]
        total = sum(weight for _, weight in stats)
        cumulative = 0
        for size, weight in sorted(stats):
            cumulative += weight
            if size and cumulative >= total / 2:
                return size
    box = item["bbox"]
    return max(1, box[3] - box[1]) if box else 10

def part_baseline(part):
    box = part["bbox"]
    return part.get("baseline", box[3] - .22 * (box[3] - box[1]))

def baseline(item):
    if item.get("spans"):
        main = max(item["spans"], key=lambda part: (part.get("size", 0), len(part["text"])))
        return part_baseline(main)
    return item["bbox"][3]

def bold_span(part):
    return (part.get("bold") or part.get("flags", 0) & 16
            or "bold" in (part.get("font") or "").casefold())

def line_gap(left, right, cuts):
    left_size, right_size = point_size(left), point_size(right)
    size = max(left_size, right_size)
    gap = right["bbox"][0] - left["bbox"][2]
    if any(left["bbox"][2] <= cut <= right["bbox"][0] for cut in cuts):
        return None
    math_neighbor = any(MATH.search(part["text"]) or re.fullmatch(r"[+−×=/]|[α-ωΑ-Ω]", part["text"].strip())
                        for item in (left, right) for part in item["spans"])
    limit = min(14, size * 1.1) if math_neighbor else min(8, size * .68)
    # Hanging section numbers are often a separate run, spaced farther than a word.
    if (limit < gap <= min(18, size * 1.4)
            and len(left["spans"]) == 1 and right["spans"]
            and re.fullmatch(SECTION_NUMBER, left["text"].strip())
            and min(left_size, right_size) >= size * .8
            and abs(baseline(left) - baseline(right)) <= size * .2):
        initial = min(right["spans"], key=lambda part: part["bbox"][0])
        first = next((char for char in initial["text"] if char.isalpha()), "")
        if first and not first.islower() and bold_span(left["spans"][0]) and bold_span(initial):
            limit = gap
    return gap if -min(left_size, right_size) * .23 <= gap <= limit else None

def prepare_lines(lines, width=None):
    """Put detached style spans back on their visual line before ordering paragraphs."""
    cuts = gutter_cuts(lines, width)
    ready, by_y = [], defaultdict(list)
    for item in sorted((row for row in lines if row["bbox"] and row["text"].strip()),
                       key=lambda row: (-point_size(row), row["bbox"][0], baseline(row))):
        if not item.get("horizontal", True) or not item.get("spans") or item["method"] == "poppler_bbox":
            ready.append(item)
            continue
        size, y = point_size(item), baseline(item)
        band = int(y // 8)
        candidates = []
        for bucket in (band - 1, band, band + 1):
            for other in by_y[bucket]:
                if item["method"] != other["method"]:
                    continue
                other_size = point_size(other)
                if abs(baseline(other) - y) > other_size * (.62 if size < other_size * .88 else .23):
                    continue
                left, right = sorted((item, other), key=lambda row: row["bbox"][0])
                gap = line_gap(left, right, cuts)
                x = item["bbox"][0]
                if x < other["bbox"][2] and size < other_size * .88 and abs(baseline(other) - y) > other_size * .15:
                    near = [x - part["bbox"][2] for part in other["spans"] if part["bbox"][0] < x and
                            -.30 * other_size <= x - part["bbox"][2] <= .43 * other_size]
                    if near:
                        gap = min(near, key=abs)
                if gap is not None:
                    candidates.append((abs(gap) + abs(baseline(other) - y) * .25, other))
        if candidates:
            other = min(candidates, key=lambda candidate: candidate[0])[1]
            other["spans"].extend(item["spans"])
            other["bbox"] = union([other["bbox"], item["bbox"]])
        else:
            ready.append(item)
            by_y[band].append(item)
    # A same-baseline fragment can bridge two runs already collected on either side.
    stitched, by_y = [], defaultdict(list)
    for item in sorted(ready, key=lambda row: row["bbox"][0]):
        y = baseline(item)
        band = int(y // 8)
        matches = [other for bucket in (band - 1, band, band + 1) for other in by_y[bucket]
                   if item["method"] == other["method"] and item["method"] != "poppler_bbox"
                   and item.get("horizontal", True) and other.get("horizontal", True)
                   and abs(baseline(other) - y) <= max(point_size(item), point_size(other)) * .25
                   and line_gap(other, item, cuts) is not None]
        if matches:
            previous = max(matches, key=lambda row: row["bbox"][2])
            previous["spans"].extend(item["spans"])
            previous["bbox"] = union([previous["bbox"], item["bbox"]])
        else:
            stitched.append(item)
            by_y[band].append(item)
    for item in stitched:
        parts = item["spans"]
        if not parts or item["method"] == "poppler_bbox" or not item.get("horizontal", True):
            continue
        parts.sort(key=lambda part: part["bbox"][0])
        size = point_size(item)
        reference = baseline(item)
        text, active, previous = "", "", None
        for part in parts:
            value = part["text"]
            delta = part_baseline(part) - reference
            small = part.get("size", size) <= size * .88
            flag = part.get("flags", 0) & 1
            nearby = previous is not None and part["bbox"][0] - previous["bbox"][2] < size * .43
            marker = ""
            if value.strip() and nearby and (flag or small and abs(delta) > size * .15):
                marker = "^" if flag or delta < 0 else "_"
                part["script"] = "superscript" if marker == "^" else "subscript"
            if marker != active:
                if active:
                    text += "}"
                if marker:
                    text = text.rstrip() + marker + "{"
                active = marker
            if marker:
                text += value.strip()
            else:
                if (previous and text and not text[-1].isspace()
                        and value and not value[0].isspace() and part["bbox"][0] - previous["bbox"][2] > size * .19):
                    text += " "
                text += value
            previous = part
        item["text"] = (text + ("}" if active else "")).strip()
    return stitched + [row for row in lines if row["bbox"] is None and row["text"].strip()]

def intersection(a, b):
    return max(0, min(a[2], b[2]) - max(a[0], b[0])) * max(0, min(a[3], b[3]) - max(a[1], b[1]))
def area(box):
    return max(0, box[2] - box[0]) * max(0, box[3] - box[1])
def axis(values, tolerance=2):
    edges = []
    for value in sorted(values):
        if not edges or value - edges[-1] > tolerance:
            edges.append(value)
    return edges

def table_grid(entries, engine):
    if not entries:
        return None
    cols = axis(box[i] for box, _ in entries for i in (0, 2))
    rows = axis(box[i] for box, _ in entries for i in (1, 3))
    if min(len(cols), len(rows)) < 3:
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
                      "bbox": list(box), "text": value})
    if sum(any(value for value in row) for row in grid) < 2:
        return None
    return {"kind": "table", "method": engine, "bbox": [cols[0], rows[0], cols[-1], rows[-1]],
            "rows": grid, "cells": sorted(cells, key=lambda cell: (cell["row"], cell["col"])),
            "column_edges": cols, "uncovered_slots": sum(map(len, grid)) - len(occupied),
            "review_required": True}

def table_extract(table, engine):
    matrix = table.extract()
    entries = [(list(box), matrix[r][c]) for r, row in enumerate(table.rows)
               for c, box in enumerate(row.cells) if box is not None]
    parsed = table_grid(entries, engine)
    header = getattr(table, "header", None)
    if parsed and getattr(header, "external", False) and len(header.names) == len(parsed["rows"][0]):
        parsed["external_header"] = {"texts": header.names, "bbox": list(header.bbox)}
    return parsed

def raster_rules(pixels, width, height, scale):
    # Detect straight rules at the raster resolution. Close alignment allows thin and double lines.
    runs = re.compile(b"\x01{" + str(max(12, int(18 / scale))).encode() + b",}")
    strokes = []
    for index in range(height):
        row = pixels[index * width:(index + 1) * width]
        for found in runs.finditer(row):
            start, stop = found.span()
            if any(index - at <= 2 and abs(start - first) <= 2 and abs(stop - last) <= 2
                   for at, first, last in reversed(strokes) if index - at <= 2):
                continue
            strokes.append((index, start, stop))
    return [(at * scale, start * scale, stop * scale) for at, start, stop in strokes]

def rule_components(horizontal, vertical):
    indexes = defaultdict(set)
    n = len(horizontal)
    for h, (y, left, right) in enumerate(horizontal):
        for v, (x, top, bottom) in enumerate(vertical, n):
            if left - 2 <= x <= right + 2 and top - 2 <= y <= bottom + 2:
                indexes[h].add(v)
                indexes[v].add(h)
    while indexes:
        pending, group = set([next(iter(indexes))]), set()
        while pending:
            node = pending.pop()
            group.add(node)
            pending.update(indexes.pop(node, set()) - group)
        yield [horizontal[i] for i in group if i < n], [vertical[i - n] for i in group if i >= n]

def ruled_grid(horizontal, vertical, blocks):
    xs, ys = axis(x for x, _, _ in vertical), axis(y for y, _, _ in horizontal)
    if min(len(xs), len(ys)) < 3 or len(xs) * len(ys) > 40000:
        return None

    def edges(points, rules, ticks):
        coverage = set()
        for i, point in enumerate(points):
            for center, start, stop in rules:
                if abs(point - center) <= 2:
                    coverage.update((i, j) for j, (a, b) in enumerate(zip(ticks, ticks[1:]))
                                    if start <= a + 2 and stop >= b - 2)
        return coverage

    h = edges(ys, horizontal, xs)
    v = edges(xs, vertical, ys)
    cols, rows = len(xs) - 1, len(ys) - 1
    if (not all((y, c) in h for c in range(cols) for y in (0, rows)) or
            not all((x, r) in v for r in range(rows) for x in (0, cols))):
        return None
    # Join neighboring slots only across an observed gap in the ruling.
    pending = {(r, c) for r in range(rows) for c in range(cols)}
    owners, boxes = {}, []
    while pending:
        queue, group = [min(pending)], set()
        pending.remove(queue[0])
        while queue:
            r, c = queue.pop()
            group.add((r, c))
            for point, ruled in (((r - 1, c), (r, c) in h), ((r + 1, c), (r + 1, c) in h),
                                 ((r, c - 1), (c, r) in v), ((r, c + 1), (c + 1, r) in v)):
                if point in pending and not ruled:
                    pending.remove(point)
                    queue.append(point)
        top, left = min(r for r, _ in group), min(c for _, c in group)
        bottom, right = max(r for r, _ in group) + 1, max(c for _, c in group) + 1
        if len(group) != (bottom - top) * (right - left):
            return None
        owners.update({point: len(boxes) for point in group})
        boxes.append([xs[left], ys[top], xs[right], ys[bottom]])
    values = defaultdict(list)
    for block in blocks:
        # Preserve formatted math for in-cell lines when the line belongs to one cell.
        parts = [block] if block["bbox"] and any(
            intersection(block["bbox"], box) >= area(block["bbox"]) * .92 for box in boxes
        ) else block["spans"]
        for part in parts:
            x0, y0, x1, y1 = part["bbox"]
            x, y = (x0 + x1) / 2, (y0 + y1) / 2
            c = next((i for i, (a, b) in enumerate(zip(xs, xs[1:])) if a <= x < b), -1)
            r = next((i for i, (a, b) in enumerate(zip(ys, ys[1:])) if a <= y < b), -1)
            if r >= 0 and c >= 0:
                owner = owners[r, c]
                if intersection(part["bbox"], boxes[owner]) >= area(part["bbox"]) * .55:
                    values[owner].append(part)
    entries = []
    for i, box in enumerate(boxes):
        cell_lines = []
        for part in sorted(values[i], key=lambda part: (part["bbox"][1], part["bbox"][0])):
            if not cell_lines or abs(part["bbox"][1] - cell_lines[-1][0]["bbox"][1]) > 3:
                cell_lines.append([])
            cell_lines[-1].append(part)
        text = "\n".join(" ".join(part["text"].strip() for part in sorted(
            row, key=lambda part: part["bbox"][0])) for row in cell_lines)
        entries.append((box, text))
    return table_grid(entries, "poppler_ruled_grid")

def raster_tables(path, work, number, width, height, blocks):
    raw = run(work, "pdftoppm", "-f", str(number), "-l", str(number), "-cropbox",
              "-scale-to", "1200", "-gray", "-singlefile", str(path))
    header = re.match(rb"P5\s+(\d+)\s+(\d+)\s+255\r?\n", raw)
    if not header:
        raise ValueError("Unexpected Poppler gray raster")
    w, h = map(int, header.groups())
    if not w or not h or len(raw) - header.end() != w * h:
        raise ValueError("Invalid Poppler raster dimensions")
    pixels = raw[header.end():].translate(bytes([1] * 160 + [0] * 96))
    horizontal = raster_rules(pixels, w, h, height / h)
    if len(horizontal) < 3 or len(horizontal) > 400:
        return []
    vertical = raster_rules(b"".join(pixels[x::w] for x in range(w)), h, w, width / w)
    # Each orientation has its own point scale along the rule as well as across it.
    horizontal = [(y, a * width * h / (w * height), b * width * h / (w * height))
                  for y, a, b in horizontal]
    vertical = [(x, a * height * w / (h * width), b * height * w / (h * width))
                for x, a, b in vertical]
    if len(vertical) < 3 or len(vertical) > 400:
        return []
    tables = []
    for hs, vs in rule_components(horizontal, vertical):
        grid = ruled_grid(hs, vs, blocks)
        if grid:
            tables.append(grid)
    return tables

NUMERIC = re.compile(r"^[+−–-]?(?:\d[\d.,]*(?:[eE][+−-]?\d+)?%?|[-–—]|N/?A)$", re.I)

def borderless_table(caption, blocks, width, existing):
    """Read a caption-adjacent run with recurring independent text columns."""
    x0, _, _, y0 = caption["bbox"]
    rows = []
    for item in sorted(blocks, key=lambda block: (block["bbox"][1], block["bbox"][0])):
        x, y, right, bottom = item["bbox"]
        if item is caption or not y0 - 1 <= y <= y0 + 220 or x < x0 - 25 or right - x > width * .65:
            continue
        if any(intersection(item["bbox"], table["bbox"]) > area(item["bbox"]) * .6 for table in existing):
            continue
        if CAPTION.match(item["text"]):
            break
        if not rows or abs(baseline(item) - baseline(rows[-1][0])) > 3.5:
            rows.append([])
        rows[-1].append(item)
    if not rows:
        return None
    data = []
    for row in rows:
        if len(row) < 2 or len(row) > 25 or (data and baseline(row[0]) - baseline(data[-1][0]) > 32):
            break
        data.append(sorted(row, key=lambda item: item["bbox"][0]))
    if len(data) < 3:
        return None
    count = len(data[0])
    starts = [block["bbox"][0] for block in data[0]]
    ends = [block["bbox"][2] for block in data[0]]
    aligned = []
    for row in data:
        # A numeric column can have either a stable right edge or a stable left edge.
        if len(row) != count or any(min(abs(block["bbox"][0] - starts[c]), abs(block["bbox"][2] - ends[c])) > 12
                                    for c, block in enumerate(row)):
            break
        aligned.append(row)
    if len(aligned) < 3 or not any(NUMERIC.fullmatch(b["text"].strip()) for row in aligned[1:] for b in row):
        return None
    columns = [min(row[0]["bbox"][0] for row in aligned) - 1]
    for c in range(1, count):
        left = max(row[c - 1]["bbox"][2] for row in aligned)
        right = min(row[c]["bbox"][0] for row in aligned)
        if right - left < 4:
            return None
        columns.append((left + right) / 2)
    columns.append(max(row[-1]["bbox"][2] for row in aligned) + 1)
    top = [min(b["bbox"][1] for b in row) for row in aligned]
    bottom = [max(b["bbox"][3] for b in row) for row in aligned]
    if any(a > b + 2 for a, b in zip(bottom, top[1:])):
        return None
    ys = [top[0] - 1, *((a + b) / 2 for a, b in zip(bottom, top[1:])), bottom[-1] + 1]
    entries = [([columns[c], ys[r], columns[c + 1], ys[r + 1]], b["text"])
               for r, row in enumerate(aligned) for c, b in enumerate(row)]
    return table_grid(entries, "caption_aligned_candidates")

def table_headers(table, lines):
    rows = table["rows"]
    top = [cell for cell in table["cells"] if cell["row"] == 1]
    labels = [cell["text"].strip() for cell in top if cell["text"].strip()]
    depth = 0
    evidence = "unresolved"
    def bold(row):
        cells = [cell for cell in table["cells"] if cell["row"] == row and cell["text"].strip()]
        parts = [part for item in lines for part in item["spans"] if
                 any(area(part["bbox"]) > 0 and intersection(part["bbox"], cell["bbox"]) > area(part["bbox"]) * .8
                     for cell in cells)]
        strong = sum(len(part["text"].strip()) for part in parts if bold_span(part))
        return bool(strong) and strong > sum(len(part["text"].strip()) for part in parts) * .5

    first_bold = bold(1)
    if labels and (first_bold or not any(NUMERIC.fullmatch(value) for value in labels)):
        depth = 1
        evidence = "first_row_style" if first_bold else "first_row_labels"
        # A higher group must cover real child labels in the row below.
        if any(cell["colspan"] > 1 or cell["rowspan"] > 1 for cell in top):
            for r in range(2, len(rows)):
                children = [cell for cell in table["cells"] if cell["row"] == r and cell["text"].strip()]
                parents = [cell for cell in table["cells"] if cell["row"] == r - 1]
                if (not children or any(NUMERIC.fullmatch(cell["text"].strip()) for cell in children) or
                        not any(parent["colspan"] > 1 and sum(
                            parent["col"] <= child["col"] < parent["col"] + parent["colspan"] for child in children
                        ) > 1 for parent in parents)):
                    break
                depth = r
                evidence = "grouped_header_geometry"
        if first_bold:
            styled_depth = depth
            for r in range(depth + 1, len(rows)):
                if not bold(r):
                    break
                styled_depth = r
            if styled_depth > depth and not bold(styled_depth + 1):
                depth = styled_depth
                evidence = "repeated_header_style"
    paths = [[] for _ in rows[0]]
    if not depth and table.get("external_header"):
        paths = [[name] if name else [] for name in table["external_header"]["texts"]]
        evidence = "external_header_geometry"
    for cell in table["cells"]:
        if cell["row"] <= depth and cell["text"].strip():
            for path in paths[cell["col"] - 1:cell["col"] + cell["colspan"] - 1]:
                path.append(cell["text"])
    table.update(header_rows=depth, header_path=paths, header_evidence=evidence)

def margin_zone(item, height):
    box = item["bbox"]
    if not box or not height:
        return None
    if box[1] < height * .075:
        return "header"
    if box[3] > height * .935:
        return "footer"
    return None

def margin_key(item, height):
    zone = margin_zone(item, height)
    text = re.sub(r"\s+", " ", item["text"].strip()).casefold()
    text = re.sub(r"(?:\s+[|·]\s*|\s+p(?:age)?\.?\s+)\d+$", " <page>", text)
    return zone, text

def caption_match(text):
    match = CAPTION.match(text)
    if match and not re.match(r"\s+(?:shows?|reports?|lists?|illustrates?|presents?|provides?)\b",
                              text[match.end():], re.I):
        return match
    return None

def heading_level(item, text, size, typical):
    if (len(text) > 150 or QUANTITY_START.match(text) or TERMINAL.search(text)
            or text.endswith((",", ";", "-", "\u00ad", "‐", "‑", "‒", "–", "—"))):
        return None
    numbered = NUMBERED_HEADING.match(text)
    title = numbered[2] if numbered else text
    first = next((char for char in title if char.isalpha()), "")
    named = HEADING.fullmatch(title)
    if not first or (first.islower() and (numbered or not named)):
        return None

    parts = item["spans"]
    bold = sum(len(part["text"].strip()) for part in parts if bold_span(part)) > len(text) / 2
    if numbered and len(title.split()) <= 12 and (named or bold or size >= typical * 1.19):
        return min(6, numbered[1].rstrip(".)、").count(".") + 2)
    if not numbered and (named or size >= typical * 1.35 or bold and size >= typical * 1.1):
        return 1 if size > typical * 1.45 else 2
    return None

def classify(item, height, typical, repeated):
    text, box = item["text"].strip(), item["bbox"]
    size = point_size(item)
    zone, key = margin_key(item, height)
    if zone and ((zone, key) in repeated or re.fullmatch(
            r"(?:page\s+|p\.\s*)?(?:\d+(?:\s*/\s*\d+)?|[ivxlcdm]{1,5})", text, re.I)):
        item["margin"] = zone
        if re.fullmatch(r"\d+|[ivxlcdm]{1,5}", text, re.I):
            item["printed_label_candidate"] = text
        return "running_margin"
    match = caption_match(text)
    if match:
        item["label"] = match.group(2)
        if CONTINUED.search(text):
            item["continued_marker"] = True
        return "table_caption" if match.group(1).lower() in TABLE_CAPTIONS else "figure_caption"
    if box and height and box[1] > height * .78 and re.match(
            r"^(?:\^\{|[*†‡⁎¹²³⁴⁵⁶⁷⁸⁹]|\d+[.)]?\s)", text) and size < typical * .95:
        return "footnote_candidate"
    number = re.search(EQUATION_LABEL.pattern + r"\s*$", text)
    if MATH.search(text) and (number and len(text.split()) <= 25 or len(text.split()) <= 12
                             and not TERMINAL.search(text)):
        if number:
            item["label"] = number.group(1)
        return "equation_candidate"
    level = heading_level(item, text, size, typical)
    if level is not None:
        item["level"] = level
        return "heading_candidate"
    return "text"

def bind_equations(items, width):
    equations = [item for item in items if item["kind"] == "equation_candidate" and not item.get("label")
                 and item["bbox"]]
    numbers = [item for item in items if item["bbox"] and EQUATION_LABEL.fullmatch(item.get("text", ""))]
    attached = set()
    for number in numbers:
        size, box = point_size(number), number["bbox"]
        candidates = [item for item in equations if not item.get("label")
                      and 3 < box[0] - item["bbox"][2] <= width * .67
                      and abs(baseline(item) - baseline(number)) <= max(3, size * .33)]
        if candidates:
            best = min(candidates, key=lambda item: box[0] - item["bbox"][2])
            best.update(label=EQUATION_LABEL.fullmatch(number["text"]).group(1), label_bbox=box,
                        formula_bbox=best["bbox"], bbox=union([best["bbox"], box]),
                        text=best["text"] + " " + number["text"],
                        label_spans=number["spans"])
            attached.add(id(number))
    return [item for item in items if id(item) not in attached]

def gutter_cuts(items, width):
    if not width or not items:
        return []
    # A gutter needs several persistent, horizontally separated lines on both sides.
    main = [b["bbox"] for b in items if b["kind"] in {"text", "reference_candidate"}
            and b["bbox"] and b["bbox"][2] - b["bbox"][0] >= width * .09]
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
    return sorted(cuts)

def order(items, width, page):
    cuts = gutter_cuts(items, width)
    if cuts:
        page["gutter_candidates"] = cuts
    ordered, pending = [], []
    region, in_full = 1, False
    xy = lambda b: (b["bbox"][1], b["bbox"][0])
    for item in sorted(items, key=xy):
        x0, _, x1, _ = item["bbox"]
        full = any(x0 + 4 < cut < x1 - 4 for cut in cuts)
        if full and not in_full:
            ordered.extend(sorted(pending, key=lambda b: (b["column"], *xy(b))))
            pending.clear()
        if full != in_full:
            region += 1
            in_full = full
        item["region"] = region
        if full:
            item["column"] = "full"
            ordered.append(item)
        else:
            item["column"] = 1 + sum(cut < (x0 + x1) / 2 for cut in cuts)
            pending.append(item)
    return ordered + sorted(pending, key=lambda b: (b["column"], *xy(b)))
@lru_cache(maxsize=4)
def ocr_language(work, requested):
    available = set(run(work, "tesseract", "--list-langs").decode().splitlines())
    if requested:
        return requested if set(requested.split("+")) <= available else None
    if {"chi_sim", "eng"} <= available:
        return "chi_sim+eng"
    return "eng" if "eng" in available else None

def preview(path, page, number, work, args, ocr_requested, keep, record):
    lang = None
    if ocr_requested:
        try:
            lang = ocr_language(work, args.lang)
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            record["flags"].append("ocr_unavailable:" + type(exc).__name__)
        else:
            if lang is None:
                record["flags"].append("ocr_language_unavailable")
    if not keep and not lang:
        return []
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
        if keep:
            name = f"{record['source_id']}-p{number:04d}.png"
            save(work / name, png)
            record["preview"] = name
    except (OSError, ValueError, RuntimeError, struct.error, subprocess.SubprocessError) as exc:
        record["flags"].append("preview_unavailable:" + type(exc).__name__)
        return []
    if not lang:
        return []
    record["ocr"] = {"language": lang, "dpi": args.dpi, "psm": args.psm, "image_pixels": [px, py]}
    try:
        tsv = run(work, "tesseract", "stdin", "stdout", "-l", lang, "--psm", str(args.psm), "tsv", data=png)
        rows = defaultdict(list)
        vw = record["visual_width"] or px * 72 / args.dpi
        vh = record["visual_height"] or py * 72 / args.dpi
        if record["width"] is None:
            record.update(width=vw, height=vh, visual_width=vw, visual_height=vh)
            record["flags"].append("page_size_from_ocr_raster")
        sx, sy = vw / px, vh / py
        rotation = record["rotation"] % 360
        unrotated_width, unrotated_height = record["width"], record["height"]

        def visual_to_pdf(a, b, c, d):
            if rotation == 90:
                return b, unrotated_height - c, d, unrotated_height - a
            if rotation == 180:
                return unrotated_width - c, unrotated_height - d, unrotated_width - a, unrotated_height - b
            if rotation == 270:
                return unrotated_width - d, a, unrotated_width - b, c
            return a, b, c, d

        for word in csv.DictReader(io.StringIO(tsv.decode()), delimiter="\t"):
            if word["level"] != "5" or not (word["text"] or "").strip():
                continue
            x, y, w, h = (int(word[key]) for key in ("left", "top", "width", "height"))
            pixel_box = [x, y, x + w, y + h]
            rows[tuple(word[key] for key in ("block_num", "par_num", "line_num"))].append(
                span(word["text"], visual_to_pdf(x * sx, y * sy, (x + w) * sx, (y + h) * sy),
                     pixel_bbox=pixel_box, confidence=float(word["conf"]), origin="ocr"))
        if rows:
            record["ocr"]["word_count"] = sum(map(len, rows.values()))
            return [line(parts, "tesseract", " ", horizontal=rotation == 0) for parts in rows.values()]
        record["flags"].append("ocr_empty")
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
        record["flags"].append("ocr_unavailable:" + type(exc).__name__)
    return []

def table_captions(blocks, tables, width):
    captions = [item for item in blocks if item["bbox"] and (match := caption_match(item["text"]))
                and match.group(1).lower() in TABLE_CAPTIONS]
    for caption in captions:
        match = caption_match(caption["text"])
        x0, y0, x1, y1 = caption["bbox"]
        nearby = []
        for table in tables:
            if "_caption" in table:
                continue
            a, b, c, d = table["bbox"]
            distance = max(b - y1, y0 - d)
            if -2 <= distance <= 60 and min(c, x1) - max(a, x0) > 0:
                nearby.append((distance + (0 if b >= y1 else 8), table))
        if nearby:
            table = min(nearby, key=lambda candidate: candidate[0])[1]
        else:
            table = borderless_table(caption, [item for item in blocks if item["bbox"]], width, tables)
            if not table:
                continue
            tables.append(table)
        table.update(label=match.group(2), _caption=caption, continued_marker=bool(CONTINUED.search(caption["text"])))
    for table in tables:
        table_headers(table, blocks)

def pdf_pages(path, work, args, doc):
    with ExitStack() as stack:
        readers = {}
        for engine in ("fitz", "pdfplumber"):
            try:
                module = __import__(engine)
                reader = stack.enter_context(module.open(str(path)))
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
            number = index + 1
            page = {"page": number, "source_id": doc["source_id"], "flags": [], "blocks": []}
            layers, tables = [], []
            for engine, reader in readers.items():
                try:
                    native_page = reader[index]
                    if not layers or not layers[0][2] or any(BAD_GLYPH.search(b["text"]) for b in layers[0][2]):
                        layers.append(native(native_page, engine))
                    if tables or not hasattr(native_page, "find_tables"):
                        continue
                    result = native_page.find_tables()
                    for candidate in getattr(result, "tables", result):
                        try:
                            parsed = table_extract(candidate, engine)
                            if parsed:
                                tables.append(parsed)
                        except (TypeError, IndexError, ValueError) as exc:
                            page["flags"].append(engine + "_table_grid:" + type(exc).__name__)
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
            chars = sum(sum(char.isalnum() for char in b["text"]) for b in blocks if not BAD_GLYPH.search(b["text"]))
            scan = chars < 64
            if scan:
                doc["scanned_pages"].append(number)
                page["flags"].append("low_text_verify_scan")
            visual_width, visual_height = (height, width) if rotation % 180 else (width, height)
            page.update(width=width, height=height, visual_width=visual_width, visual_height=visual_height,
                        rotation=rotation, native_chars=chars, scanned_candidate=scan,
                        coordinate_space="cropbox_pdf_points" if blocks and blocks[0]["method"] == "fitz"
                        else "visual_pdf_points")
            fitz_page = readers["fitz"][index] if "fitz" in readers else None
            selected = args.pages is None or number in args.pages
            manual = args.ocr and (scan or args.pages is not None)
            request_ocr = manual or args.auto_ocr and scan
            keep = args.render_pages == "all" or scan and args.render_pages == "scan" or manual
            blocks = prepare_lines(blocks, width)
            if selected and (keep or request_ocr):
                # A Poppler fallback from a rotated native page already uses visual boxes.
                render_page = fitz_page if not fitz_page or rotation == fitz_page.rotation else None
                ocr = preview(path, render_page, number, work, args, request_ocr, keep, page)
                if ocr and scan:
                    page["native_low_text"] = blocks
                    remainder = [item for item in blocks if item["bbox"] and not BAD_GLYPH.search(item["text"])
                                 and not any(intersection(item["bbox"], row["bbox"]) > area(item["bbox"]) * .2
                                             or abs(baseline(item) - baseline(row)) < 4 and
                                             abs(item["bbox"][0] - row["bbox"][0]) < 12 for row in ocr)]
                    blocks = ocr + remainder
                    page["flags"].append("ocr_review_required")
                elif ocr:
                    for serial, block in enumerate(ocr, 1):
                        block.update(source_id=page["source_id"], page=number,
                                     block_id=f"{page['source_id']}:p{number:04d}:ocr{serial:04d}")
                    page["ocr_alternative_blocks"] = ocr
                    page["flags"].append("ocr_alternative_review")
            width, height = page["width"], page["height"]
            if width and not tables and blocks and not rotation:
                try:
                    tables = raster_tables(path, work, number, width, height, blocks)
                except (OSError, ValueError, subprocess.SubprocessError) as exc:
                    page["flags"].append("ruled_grid_unavailable:" + type(exc).__name__)
            if width:
                table_captions(blocks, tables, width)
            for table in tables:
                table["origin"] = "ocr" if any(
                    item["origin"] == "ocr" and intersection(item["bbox"], table["bbox"]) > 0
                    for item in blocks if item["bbox"]
                ) else "native"
            present = [b for b in blocks if not (b["bbox"] and any(
                b is not t.get("_caption") and area(b["bbox"]) > 0 and
                intersection(b["bbox"], t["bbox"]) > .8 * area(b["bbox"]) for t in tables))]
            page["blocks"] = present + tables
            yield page

def join_lines(left, right, vocabulary):
    # Retain the spelling unless the soft hyphen, joined form or known print split is evidence.
    if left.endswith("\u00ad"):
        return left[:-1] + right, "soft_hyphen"
    if re.search(r"\d[-‐–−]$", left) and right[0].isdigit():
        return left + right, None
    match = re.search(r"([A-Za-z]+)[-‐]$", left)
    following = re.match(r"[a-z]+", right)
    if match and following:
        a, b = match.group(1), following.group()
        closed = (a + b).casefold()
        prefix = left[:match.start()]
        compound = (a + "-" + b).casefold()
        if (closed in vocabulary or closed in DEHYPHENATE) and compound not in vocabulary and not (
                prefix.endswith(("-", "‐")) or right[len(b):].startswith(("-", "‐"))):
            return left[:-1] + right, "joined_attested_word"
        return left + right, None
    cjk = r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]"
    if re.search(cjk + r"$", left) and re.match(cjk + r"|^[，。；：！？、）]", right):
        return left + right, None
    return left + " " + right, None

def paragraphs(ordered, vocabulary, height, references):
    groups = defaultdict(list)
    for item in ordered:
        if item["kind"] == "text" and item["bbox"]:
            groups[item.get("region"), item.get("column")].append(item)
    metrics = {}
    for key, lines in groups.items():
        sizes = [point_size(item) for item in lines]
        size = median(sizes)
        y = [baseline(item) for item in lines]
        gaps = [b - a for a, b in zip(y, y[1:]) if .65 * size <= b - a <= 1.7 * size]
        rights = sorted(item["bbox"][2] for item in lines)
        metrics[key] = (median(gaps) if gaps else size * 1.20, rights[int(.8 * (len(rights) - 1))],
                        min(item["bbox"][0] for item in lines))

    output, previous = [], None
    for item in ordered:
        kind, box = item["kind"], item["bbox"]
        if kind == "heading_candidate":
            references = bool(re.fullmatch(r"(?:\d+(?:\.\d+)*[.)]?\s+)?(?:references|bibliography|参考文献)",
                                           item["text"], re.I))
        key = (item.get("region"), item.get("column"))
        if kind == "text" and references:
            kind = item["kind"] = "reference_candidate"
        previous_kind = previous["kind"] if previous else None
        if (kind == "text" and previous_kind == "footnote_candidate" and box and height
                and box[1] > height * .78 and point_size(item) <= 1.10 * point_size(previous)):
            kind = item["kind"] = "footnote_candidate"
        can_join = False
        if (box and previous and previous["bbox"] and kind == previous_kind
                and kind in {"text", "reference_candidate", "footnote_candidate"}
                and (previous.get("region"), previous.get("column")) == key
                and previous["origin"] == item["origin"] and previous["method"] == item["method"]
                and previous.get("horizontal", True) and item.get("horizontal", True)):
            size = point_size(previous)
            leading, right, left = metrics.get(key, (size * 1.2, previous["bbox"][2], previous["bbox"][0]))
            distance = baseline(item) - baseline(previous)
            offset = box[0] - previous["bbox"][0]
            close_size = .81 <= point_size(item) / size <= 1.23
            indented = offset > size * .65 and box[0] > left + size * .65
            short_end = right - previous["bbox"][2] > size * 2.5 and TERMINAL.search(previous["text"])
            new_item = kind == "reference_candidate" and REFERENCE.match(item["text"])
            new_item = new_item or kind == "footnote_candidate" and re.match(
                r"^(?:\^\{|[*†‡⁎¹²³⁴⁵⁶⁷⁸⁹]|\d+[.)]?\s)", item["text"])
            if kind == "reference_candidate":
                indented, short_end = False, False
            can_join = close_size and size * .65 <= distance <= leading * 1.27 and not (
                indented or short_end or new_item)
        if can_join:
            block = output[-1]
            block["text"], repair = join_lines(block["text"], item["text"], vocabulary)
            block["bbox"] = union([block["bbox"], box])
            if repair:
                block.setdefault("line_repairs", []).append({"before_line": len(block["lines"]) + 1, "method": repair})
            block["lines"].append(item)
        else:
            block = item.copy()
            if kind in {"text", "reference_candidate", "footnote_candidate"}:
                block["lines"] = [item]
                block.pop("spans", None)
            output.append(block)
        previous = item
    return output, references

def continuation(left, right, scope):
    a, b = left["text"].rstrip(), right["text"].lstrip()
    if len(a) < 25 or TERMINAL.search(a) or a.endswith((":", ";", "：", "；")):
        return
    if not re.match(r"[a-z\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", b):
        return
    left_line, right_line = left["lines"][-1], right["lines"][0]
    relative_size = point_size(left_line) / point_size(right_line)
    if not .82 <= relative_size <= 1.22:
        return
    left.update(continues_to=right["block_id"], continuation_scope=scope)
    right.update(continuation_of=left["block_id"])

def link_tables(doc):
    for before_page, after_page in zip(doc["pages"], doc["pages"][1:]):
        prior = [b for b in before_page["blocks"] if b["kind"] == "table"]
        later = [b for b in after_page["blocks"] if b["kind"] == "table"]
        for table in later:
            candidates = []
            for previous in prior:
                if previous.get("continues_to") or len(previous["column_edges"]) != len(table["column_edges"]):
                    continue
                if previous.get("label") and table.get("label") and previous["label"].lower() != table["label"].lower():
                    continue
                same_label = previous.get("label") and previous.get("label", "").lower() == table.get("label", "").lower()
                if same_label and table.get("continued_marker"):
                    candidates.append((0, previous))
                    continue
                edges = max(abs(x - y) for x, y in zip(previous["column_edges"], table["column_edges"]))
                edge_pages = (previous["bbox"][3] >= (before_page["height"] or 0) * .68 and
                              table["bbox"][1] <= (after_page["height"] or 0) * .32)
                headings_match = previous["header_path"] == table["header_path"] and any(table["header_path"])
                if edges <= 9 and edge_pages and (headings_match or not any(table["header_path"])) and (
                        same_label or not table.get("label")):
                    candidates.append((1 if headings_match else 2, previous))
            if not candidates:
                continue
            best_score = min(score for score, _ in candidates)
            best = [item for score, item in candidates if score == best_score]
            if len(best) != 1:
                after_page["flags"].append("ambiguous_table_continuation")
                continue
            previous = best[0]
            previous["continues_to"] = table["block_id"]
            table.update(continuation_of=previous["block_id"], table_id=previous.get("table_id", previous["block_id"]),
                         continuation_basis=("explicit_label", "aligned_repeated_header", "aligned_page_edges")[best_score])
            if not any(table["header_path"]) and any(previous["header_path"]):
                table.update(header_path=previous["header_path"], header_evidence="previous_fragment",
                             header_source=previous.get("header_source", previous["block_id"]))

def structure(doc):
    margins = Counter(key for page in doc["pages"] for key in {
        margin_key(b, page["height"]) for b in page["blocks"] if "text" in b and margin_zone(b, page["height"])})
    repeated = {key for key, count in margins.items() if count >= 2}
    vocabulary = set(re.findall(r"[A-Za-z]+(?:[-‐][A-Za-z]+)*", " ".join(
        block.get("text", "") for page in doc["pages"] for block in page["blocks"]).casefold()))
    vocabulary.update(word.replace("‐", "-") for word in tuple(vocabulary) if "‐" in word)
    # Weight by text volume so fragmented diagrams and equations don't set the body size.
    page_sizes, document_sizes = [], defaultdict(Counter)
    for page in doc["pages"]:
        weights = defaultdict(Counter)
        for block in page["blocks"]:
            if block["kind"] == "text" and block["bbox"]:
                weights[block["method"]][point_size(block)] += len(block["text"])
        page_sizes.append(weights)
        for method, sizes in weights.items():
            document_sizes[method].update(sizes)
    document_typical = {method: sizes.most_common(1)[0][0] for method, sizes in document_sizes.items()}
    references = False
    for page, weights in zip(doc["pages"], page_sizes):
        blocks = page["blocks"]
        typical = {method: max(sizes.most_common(1)[0][0], document_typical[method])
                   for method, sizes in weights.items()}
        for block in blocks:
            if "text" in block:
                block["kind"] = classify(block, page["height"], typical.get(block["method"], 10), repeated)
            texts = [block["text"]] if "text" in block else [cell["text"] for cell in block["cells"]]
            if any(BAD_GLYPH.search(text) for text in texts) and "glyph_review_required" not in page["flags"]:
                page["flags"].append("glyph_review_required")
        width = page["width"]
        body = [b for b in blocks if b["bbox"] and b["kind"] != "running_margin"]
        running = [b for b in blocks if b["kind"] == "running_margin"]
        unpaged = [b for b in blocks if not b["bbox"]]
        body = bind_equations(body, width) if width else body
        if width:
            body = order(body, width, page)
        ordered, references = paragraphs(body + unpaged, vocabulary, page["height"], references)
        page["blocks"] = ordered
        page["running_margins"] = running
        for number, block in enumerate(page["blocks"] + running, 1):
            block.update(source_id=doc["source_id"], page=page["page"],
                         block_id=f"{doc['source_id']}:p{page['page']:04d}:b{number:04d}")
        for block in page["blocks"]:
            caption = block.pop("_caption", None)
            if caption:
                # Caption blocks keep their own line coordinates and identifier.
                hit = next((entry for entry in page["blocks"] if entry.get("kind") == "table_caption" and
                            entry["bbox"] == caption["bbox"]), None)
                if hit:
                    block["caption_block_id"] = hit["block_id"]
                    hit["table_block_id"] = block["block_id"]
        for left, right in zip(page["blocks"], page["blocks"][1:]):
            if (left["kind"] == right["kind"] == "text" and left["bbox"] and right["bbox"]
                    and left.get("region") == right.get("region")
                    and isinstance(left.get("column"), int) and isinstance(right.get("column"), int)
                    and left["column"] < right["column"]):
                continuation(left, right, "column")
    for left_page, right_page in zip(doc["pages"], doc["pages"][1:]):
        before = [b for b in left_page["blocks"] if b["kind"] != "footnote_candidate"]
        after = right_page["blocks"]
        if not before or not after or not left_page["height"] or not right_page["height"]:
            continue
        left, right = before[-1], after[0]
        if (left["kind"] == right["kind"] == "text" and left["bbox"] and right["bbox"] and
                left["bbox"][3] >= left_page["height"] * .65 and right["bbox"][1] <= right_page["height"] * .30):
            continuation(left, right, "page")
    link_tables(doc)

def markdown_table(table):
    def cell(value):
        return escape(value, quote=False).replace("\\", "\\\\").replace("|", "\\|").replace(
            "`", "\\`").replace("*", "\\*").replace("_", "\\_").replace("[", "\\[").replace(
            "]", "\\]").replace("\r\n", "\n").replace("\n", "<br>")

    def row(values):
        return "| " + " | ".join(values) + " |"

    header = [cell(" / ".join(path)) for path in table["header_path"]]
    depth = table["header_rows"]
    covered = {(r, c) for owner in table["cells"]
               for r in range(owner["row"], owner["row"] + owner["rowspan"])
               for c in range(owner["col"], owner["col"] + owner["colspan"])
               if (r, c) != (owner["row"], owner["col"])}
    rich_header = any(value in ("", None) for header_row in table["rows"][:depth] for value in header_row)
    start = 0 if rich_header or depth > 1 else depth
    output = []
    if start < depth:
        output.extend([f"前 {depth} 行保留原表头网格。", ""])
    output.extend([row(header), row(["---"] * len(header))])
    for r, values in enumerate(table["rows"][start:], start + 1):
        output.append(row([cell(value) if value else "`\"\"`" if value == "" else
                           "`[merged]`" if (r, c) in covered else "`[unresolved]`"
                           for c, value in enumerate(values, 1)]))
    return output

def markdown(documents):
    out = ["# PDF 解析底稿", "",
           "表格中的 `\"\"` 表示空实格，`[merged]` 表示合并覆盖槽，`[unresolved]` 表示归属待核。", ""]
    for doc in documents:
        out.extend([f"## {doc['source_id']}", ""])
        for page in doc["pages"]:
            out.extend([f"### [p.{page['page']}]", ""])
            for b in page["blocks"]:
                anchor = f"[p.{page['page']} | {b['block_id']}]"
                label = f" ({b['label']})" if b.get("label") and b["kind"] in {"table", "equation_candidate"} else ""
                out.extend([f"**{b['kind']}{label}** {anchor}", ""])
                for field in ("continuation_of", "continues_to"):
                    if b.get(field):
                        out.extend([f"`{field}` → `{b[field]}`", ""])
                if b["kind"] == "table":
                    out.extend(markdown_table(b))
                elif b["kind"] == "heading_candidate":
                    out.append("#" * min(6, b["level"] + 2) + " " + escape(b["text"], quote=False))
                else:
                    # Preserve literal Markdown fence tokens from the PDF as source text.
                    out.append(re.sub(r"(?m)^ {0,3}(?=[`~]{3})", lambda m: m[0] + "\\",
                                      escape(b["text"], quote=False)))
                out.append("")
            if page["running_margins"]:
                out.extend(["**页眉、页脚与印页候选**", ""])
                out.extend(f"- [p.{page['page']} | {b['block_id']}] {escape(b['text'], quote=False)}"
                           for b in page["running_margins"])
                out.append("")
        if "unpaged_text" in doc:
            out.extend(["### 无分页辅助材料", "", doc["unpaged_text"], ""])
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
                   "reading_order": "pages[].blocks in candidate order; running_margins is separate",
                   "table_grid": "cells are 1-based origins with rowspan and colspan; header_path is indexed by column"},
               "task_layout_and_delivery_lines": [row for row in task_text.splitlines()
                   if re.search(r"页|栏|表|交付|附件|产物|公式|脚注|扫描|\b(?:pages?|columns?|tables?|"
                                r"artifacts?|deliverables?|output|rowspan|colspan|OCR|formula)\b", row, re.I)]}
    try:
        summary["required_top_level"] = sorted(required(declared_schema(spec, True)))
    except ValueError:
        summary["contract_review_required"] = "Read the original output_contract"
    return summary

def digest(documents, issues):
    out = ["# 表格与问题摘要", "", "页号从物理第 1 页起算。完整内容和框见结构 JSON 与 Markdown 底稿。", ""]
    out.extend(f"- {issue['code']}" for issue in issues)
    for doc in documents:
        out += ["", f"## {doc['source_id']} · {doc['total_pages']} 个物理页", ""]
        out.extend(f"- 来源提示：{issue}" for issue in doc["issues"])
        for page in doc["pages"]:
            blocks = page["blocks"]
            gutters, flags = page.get("gutter_candidates", []), page["flags"]
            candidates = [b for b in blocks if b.get("column") == "full" or b.get("continues_to")
                          or b.get("continuation_of") or b["kind"] in {"table", "table_caption", "equation_candidate"}]
            if not (gutters or flags or candidates or page.get("preview")):
                continue
            out += ["", f"### [p.{page['page']}]", ""]
            if flags:
                out.append("- 页提示：" + ", ".join(flags))
            if page.get("ocr"):
                ocr = page["ocr"]
                out.append(f"- OCR：{ocr['language']}，{ocr['dpi']} DPI，{ocr.get('word_count', 0)} 个词框。")
            if page.get("preview"):
                out.append(f"- 预览：`{page['preview']}`")
            if gutters:
                out.append("- 栏沟 x（pt）：" + ", ".join(f"{x:.1f}" for x in gutters))
            for left, right in zip(blocks, blocks[1:]):
                if (isinstance(left.get("column"), int) and isinstance(right.get("column"), int)
                        and left["column"] != right["column"]):
                    out.append(f"- 栏间边界：{left['block_id']} → {right['block_id']}")
            indices = {block["block_id"]: index for index, block in enumerate(blocks)}
            for block in candidates:
                index = indices[block["block_id"]]
                anchor = block["block_id"]
                if block.get("column") == "full":
                    previous = blocks[index - 1]["block_id"] if index else "页首"
                    following = blocks[index + 1]["block_id"] if index + 1 < len(blocks) else "页末"
                    out.append(f"- 横跨栏沟：{previous} → {anchor} → {following}，框 {block['bbox']}")
                if block.get("continuation_of"):
                    out.append(f"- 续接候选：{block['continuation_of']} → {anchor}"
                               + (f"（{block['continuation_basis']}）" if block.get("continuation_basis") else ""))
                if block["kind"] == "table":
                    rows = block["rows"]
                    merged = [cell for cell in block["cells"] if cell["rowspan"] > 1 or cell["colspan"] > 1]
                    blanks = sum(cell["text"] == "" for cell in block["cells"])
                    out.append(f"- 表格 {anchor}，{len(rows)}×{len(rows[0])}，{len(block['cells'])} 个实格，"
                               f"{len(merged)} 个合并格，{blanks} 个空实格，{block['uncovered_slots']} 个待核槽。"
                               f"方法 {block['method']}，框 {block['bbox']}。")
                    out.append(f"  - 表头依据 {block['header_evidence']}，列路径 "
                               + json.dumps(block["header_path"], ensure_ascii=False))
                    if block["header_evidence"] == "unresolved":
                        out.append("  - 检查首行或前片是否提供真实列名。")
                    for cell in merged:
                        out.append(f"  - r{cell['row']}c{cell['col']} 跨 {cell['rowspan']}×{cell['colspan']}，框 {cell['bbox']}。")
                elif block["kind"] == "table_caption" and not block.get("table_block_id"):
                    out.append(f"- 题注 {anchor} 未关联网格，框 {block['bbox']}，{block['text']}")
                elif block["kind"] == "equation_candidate":
                    out.append(f"- 公式 {anchor}，编号 {block.get('label') or '待核'}，框 {block['bbox']}，{block['text']}")
    return ("\n".join(out) + "\n").encode()

def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--case", type=Path, default=Path("/input/case.json"))
    cli.add_argument("--task", type=Path, help="Task text. Defaults to task.md beside the case.")
    cli.add_argument("--input", type=Path, action="append", help="Exact PDF or auxiliary file. Repeat for multiple sources.")
    cli.add_argument("--work-dir", type=Path, default=HARBOR)
    cli.add_argument("--render-pages", nargs="?", const="all", choices=("all", "scan", "none"), default="none")
    cli.add_argument("--auto-ocr", action=argparse.BooleanOptionalAction, default=True,
                     help="OCR scan and low-text pages (default).")
    cli.add_argument("--ocr", action="store_true", help="Explicitly OCR selected pages and keep previews.")
    cli.add_argument("--pages", type=int, nargs="+", help="Limit raster/OCR to these physical pages.")
    cli.add_argument("--lang", help="Override automatic Tesseract language selection.")
    cli.add_argument("--psm", type=int, choices=(1, 3, 4, 6, 11, 12), default=3)
    cli.add_argument("--dpi", type=int, choices=range(72, 401), metavar="72..400", default=230)
    args = cli.parse_args()
    if args.pages and min(args.pages) < 1:
        cli.error("--pages uses positive physical page numbers")
    try:
        work = work_directory(args.work_dir)
    except (ValueError, OSError, RuntimeError):
        cli.exit(2, "Cannot use work directory\n")
    try:
        with work_lock(work):
            return build_worksheet(args, work, cli)
    except OSError as exc:
        cli.exit(2, f"Cannot write work products: {type(exc).__name__}\n")

def build_worksheet(args, work, cli):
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
        source = {"source_id": f"s{number:03d}", "filename": path.name, "pages": [], "scanned_pages": [], "issues": []}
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
    save(work / "parsed_structure.json", {"version": "5.0", "documents": docs, "issues": issues})
    save(work / "contract_summary.json", contract_summary(case, task_text))
    save(work / "tables_and_issues_digest.md", digest(docs, issues))
    print(f"Sources: {len(docs)}. Physical pages: {sum(d['total_pages'] for d in docs)}.")
    return 0 if any(d["pages"] or d.get("unpaged_text") for d in docs) else 2

if __name__ == "__main__":
    raise SystemExit(main())
