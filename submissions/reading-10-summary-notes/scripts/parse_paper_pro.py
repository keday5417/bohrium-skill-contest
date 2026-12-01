#!/usr/bin/env python3
"""Prepare an anchored reading copy and outline from actual paper files."""
import argparse, base64
from collections import Counter, defaultdict
from dataclasses import dataclass
import hashlib
from html.parser import HTMLParser
import json, os
from pathlib import Path
import re, stat
import subprocess
import sys, time
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET

CASE, TASK, WORK, OUT = map(Path, ("/input/case.json", "/input/task.md", "/app/work", "/app/output"))
SUFFIXES = {".pdf", ".md", ".markdown", ".txt", ".json", ".xml", ".jats", ".html", ".htm", ".xhtml", ".tex"}
WORK_FILES = ("paper_outline.json", "clean_paper.md", "contract_summary.json", "tables_and_figures.md")
CORE = {"case_id", "status", "sources", "uncertainty", "change_records"}
FIELD_MAPS = {"direct_fields", "fields", "output_fields", "required_fields", "required_keys"}
WRAPPERS = {"schema", "json_schema", "result_schema"}
ASSET_KEYS = {"artifacts", "output_files", "artifact_paths", "deliverables"}
FILE_METADATA = {"file", "filename", "output_path", "result_path", "files", "required_files"}
FILE_KEYS = ASSET_KEYS | FILE_METADATA
SCHEMA_KEYS = set("""type required properties items minItems additionalProperties enum const allOf description title
    $schema $id $comment default examples format $ref $defs definitions oneOf anyOf not if then else pattern
    patternProperties minimum maximum minLength maxLength maxItems uniqueItems contains prefixItems dependentRequired
    dependentSchemas minProperties maxProperties unevaluatedProperties instructions notes constraints""".split())
MATERIALS = set("material materials paper papers source sources document documents files attachments assets input_files input_artifacts artifacts pdf pdfs".split())
LOCATORS = "path local_path mount_path file_path filepath absolute_path relative_path pdf_path pdf_paths material_path input_path input_file file uri url".split()
CAPTION = re.compile(r"^((?:fig(?:ure)?\.?|table|图|表|eq(?:uation)?\.?|式)\s*[A-Z]?\d+(?:[.\-]\d+)*(?:[a-z])?)(?=\W|$|[\u3400-\u9fff])", re.I)
TABLE_LABEL = re.compile(r"^(?:table|表)", re.I)
NOTE_LINE = re.compile(r"^\s*(?:[*†‡§]|(?:notes?|source|abbreviations?|注|资料来源)\s*[:：.]|\([a-z0-9]+\)\s)", re.I)
DELIMITER = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$")
COMMON = re.compile(r"abstract|introduction|background|related work|materials and methods|methods?|methodology|experiments?|evaluation|results?(?: and discussion)?|discussion|conclusions?|limitations|references|appendix(?: [A-Z])?|摘要|引言|背景|方法|实验|结果(?:与讨论)?|讨论|局限(?:性)?|结论|附录|参考文献", re.I)
NUMBERED = re.compile(r"^(\d{1,2}(?:\.\d{1,2})*|[IVX]+\.|[A-Z]\.)(?:[.)、])?\s+([^\d].{1,100})$")
CORRUPT = re.compile(r"[\ufffd\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]|\(cid\s*:\s*\d+\)", re.I)

def safe_work(path):
    protected = {OUT, CASE.parent, OUT.resolve(), CASE.parent.resolve()}
    for directory in (Path(os.path.abspath(path)), path.resolve()):
        if protected.intersection((directory, *directory.parents)):
            raise ValueError("Work directory must be separate from Harbor input and output")
    return path.resolve()

def write_work(path, content):
    path = safe_work(path.parent) / path.name
    if path.name == "result.json":
        raise ValueError("result.json is reserved for the final deliverable")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f"Expected an independent regular work file: {path.name}")
        stream.truncate(0)
        stream.write(content)

def direct_field(key, spec, schema_style):
    typed = isinstance(spec, (dict, bool)) or isinstance(spec, str) and spec in {
        "object", "array", "string", "boolean", "null", "integer", "number"}
    return key not in SCHEMA_KEYS | FILE_METADATA or (
        key in {"title", "format"} and (typed or not schema_style and spec not in ("json", "JSON")))

def schema_style(rule):
    return bool(rule.keys() & {"type", "required", "properties", "items", "minItems",
                               "additionalProperties", "enum", "const", "allOf", "$schema"})

def contract_summary(case):
    required, properties, files, explicit_files = set(), set(), set(), set()
    declarations = {}

    def filenames(node, target, literal_only=False):
        if isinstance(node, str):
            if re.fullmatch(r"(?:/app/output/)?[\w./ -]+\.[A-Za-z][A-Za-z0-9]{0,11}", node):
                target.add(node)
        elif isinstance(node, list):
            for item in node:
                filenames(item, target, literal_only)
        elif isinstance(node, dict):
            for key, item in node.items():
                if key in {"examples", "description", "title", "$comment"} or literal_only and key in SCHEMA_KEYS:
                    continue
                filenames(key, target, literal_only)
                filenames(item, target, literal_only)

    def fields(rule):
        if isinstance(rule, list):
            required.update(key for key in rule if isinstance(key, str))
        elif isinstance(rule, dict):
            for key, spec in rule.items():
                if key in WRAPPERS:
                    fields(spec)
                elif key == "allOf" and isinstance(spec, list):
                    for clause in spec:
                        fields(clause)
                elif key == "properties" and isinstance(spec, dict):
                    properties.update(spec)
                    for name, field in spec.items():
                        if name in FILE_KEYS or name.endswith(("_path", "_file", "_md")):
                            filenames(field, files)
                elif key in FIELD_MAPS | {"required"}:
                    fields(list(spec) if isinstance(spec, dict) else spec)
                    if isinstance(spec, dict):
                        for name, field in spec.items():
                            if name in FILE_KEYS or name.endswith(("_path", "_file", "_md")):
                                filenames(field, files)
                elif direct_field(key, spec, schema_style(rule)):
                    required.add(key)
                if key in FILE_KEYS or key.endswith(("_path", "_file", "_md")):
                    declarations[key] = spec
                    filenames(spec, files)
                    if key in FILE_KEYS:
                        filenames(spec, explicit_files, literal_only=True)

    contract = case.get("output_contract")
    fields(contract)
    return dict(case_id=case.get("case_id"), runtime_required_fields=sorted(CORE),
                required_fields=sorted(required), declared_top_level_fields=sorted(required | properties),
                deliverable_filenames=sorted(files), explicit_file_literals=sorted(explicit_files),
                file_declarations=declarations, output_contract=contract)

def locations(node, active=False, explicit=False, sid=None):
    if isinstance(node, dict):
        if active:
            sid = node.get("source_id") or node.get("id") or sid
            for key in LOCATORS + ["filename", "file_name"]:
                if isinstance(item := node.get(key), (str, list)):
                    yield from locations(item, True, True, sid)
                    return
        for key, value in node.items():
            if key not in {"output_contract", "rubric", "examples", "example", "expected_output"}:
                yield from locations(value, active or key in MATERIALS or key in LOCATORS, key in LOCATORS, sid)
    elif isinstance(node, list):
        for item in node:
            yield from locations(item, active, explicit, sid)
    elif isinstance(node, str) and active and (explicit or "/" in node or Path(node).suffix.lower() in SUFFIXES):
        yield node, sid

def discover(root, excluded):
    return [(str(p), None) for p in sorted(root.rglob("*")) if p.suffix.lower() in SUFFIXES and p.is_file()
            and not any(part.startswith(".") for part in p.relative_to(root).parts)
            and not excluded.intersection((p.resolve(), *p.resolve().parents))]

def sources_for(case, root, explicit, excluded, outputs, issues):
    declared = [(str(Path(p).absolute()), None) for p in explicit] or list(locations(case)) or discover(root, excluded)
    found = {}
    for raw, sid in declared:
        try:
            uri = urlsplit(raw) if raw.startswith("file:") or "://" in raw else None
            if uri and (uri.scheme != "file" or uri.netloc not in ("", "localhost") or uri.query or uri.fragment):
                raise ValueError("Expected a local path or file URI")
            path = (root / (unquote(uri.path) if uri else raw)).resolve()
            if path in outputs:
                issues.append({"code": "WORK_SOURCE_COLLISION", "locator": raw})
                continue
            if excluded.intersection((path, *path.parents)):
                raise ValueError("Path refers to input control or generated work/output")
            if path.is_dir() and explicit:
                found.update((Path(file).resolve(), None) for file, _ in discover(path, excluded))
            elif path.is_file() and path.suffix.lower() in SUFFIXES:
                found.setdefault(path, sid)
            else:
                raise ValueError("Missing or unsupported file at exact path")
        except (OSError, ValueError, RuntimeError) as exc:
            issues.append({"code": "MATERIAL_UNAVAILABLE", "locator": raw, "detail": str(exc)})
    return found

@dataclass
class Box:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str
    size: float = 0
    bold: bool = False
    table: bool = False

def table_markdown(rows):
    rows = [row for row in rows if any(str(cell or "").strip() for cell in row)]
    if len(rows) < 2 or (width := max(map(len, rows))) < 2:
        return ""
    def cell(value):
        return "<br>".join(part.strip().replace("\\", "\\\\").replace("|", "\\|")
                           for part in str(value if value is not None else "").split("\n"))
    lines = [[cell(value) for value in row] + [""] * (width - len(row)) for row in rows]
    lines.insert(1, ["---"] * width)
    return "\n".join("| " + " | ".join(row) + " |" for row in lines)

def reading_order(boxes, left, right):
    """Find a gutter with vertically coexisting text and split around spanning objects."""
    width = right - left
    candidates = []
    order = lambda box: (round(box.y0 / 3), box.x0, box.y0)
    for cut in (left + width * n / 40 for n in range(9, 32)):
        a = [b for b in boxes if b.x1 <= cut - width * .008 and not b.table]
        b = [b for b in boxes if b.x0 >= cut + width * .008 and not b.table]
        if min(len(a), len(b)) < 3:
            continue
        top, bottom = max(min(x.y0 for x in a), min(x.y0 for x in b)), min(max(x.y1 for x in a), max(x.y1 for x in b))
        overlap = min(sum(top <= x.y0 <= bottom for x in side) for side in (a, b))
        if overlap >= 3:
            gap = min(x.x0 for x in b) - max(x.x1 for x in a)
            candidates.append((overlap, len(a) + len(b), gap, -abs(cut - (left + right) / 2), cut))
    if not candidates:
        return sorted(boxes, key=order)
    cut = max(candidates)[-1]
    spans = sorted((b for b in boxes if b.x0 < cut < b.x1), key=order)
    bands = defaultdict(list)
    for box in (b for b in boxes if not b.x0 < cut < b.x1):
        bands[sum(span.y0 <= box.y0 for span in spans), box.x0 >= cut].append(box)
    output = []
    for row, span in enumerate([*spans, None]):
        output.extend(reading_order(bands[row, False], left, cut))
        output.extend(reading_order(bands[row, True], cut, right))
        if span:
            output.append(span)
    return output

def line_runs(words, width):
    """Split large horizontal gaps while retaining a physically positioned text line."""
    runs = []
    for x0, y0, x1, y1, text in sorted(words):
        if runs and x0 - runs[-1].x1 < max(9, width * .025):
            run = runs[-1]
            run.text += " " + text
            run.x1, run.y0, run.y1 = max(run.x1, x1), min(run.y0, y0), max(run.y1, y1)
        else:
            runs.append(Box(x0, y0, x1, y1, text))
    return runs

def fitz_pages(path):
    import fitz
    with fitz.open(str(path)) as doc:
        if doc.needs_pass:
            raise ValueError("Encrypted PDF requires a password")
        for page in doc:
            boxes, tables = [], []
            for block in page.get_text("dict", flags=fitz.TEXTFLAGS_TEXT)["blocks"]:
                for line in block.get("lines", []):
                    spans = [s for s in line["spans"] if s["text"].strip()]
                    if spans:
                        text = "".join((" " if i and span["bbox"][0] - spans[i-1]["bbox"][2] > 1.5 else "")
                                       + span["text"] for i, span in enumerate(spans)).strip()
                        boxes.append(Box(*line["bbox"], text, max(s["size"] for s in spans),
                                         all(s["flags"] & 16 for s in spans)))
            try:
                tables = [(t.bbox, t.extract()) for t in page.find_tables().tables]
            except (RuntimeError, ValueError, TypeError, AttributeError):
                pass
            yield page.rect.width, page.rect.height, boxes, tables

def plumber_pages(path):
    import pdfplumber
    with pdfplumber.open(str(path)) as doc:
        for page in doc.pages:
            rows, tables = defaultdict(list), []
            for word in page.extract_words():
                rows[round(word["top"] / 3)].append(tuple(word[k] for k in ("x0", "top", "x1", "bottom", "text")))
            try:
                tables = [(t.bbox, t.extract()) for t in page.find_tables()]
            except (RuntimeError, ValueError, TypeError, AttributeError):
                pass
            yield page.width, page.height, [b for row in sorted(rows) for b in line_runs(rows[row], page.width)], tables

def run_tool(*args, data=None, timeout=45):
    process = subprocess.run(args, input=data, capture_output=True, timeout=timeout)
    if process.returncode:
        raise ValueError(f"{args[0]}: {process.stderr.decode('utf-8', 'replace').strip()[:300]}")
    return process.stdout

def layout_pages(path):
    raw = run_tool("pdftotext", "-enc", "UTF-8", "-layout", str(path), "-").decode("utf-8")
    return raw.removesuffix("\f").split("\f")

def poppler_pages(path):
    try:
        raw = run_tool("pdftotext", "-enc", "UTF-8", "-bbox-layout", str(path), "-")
        pages = ET.fromstring(raw).findall(".//{*}page")
        layouts = []
        for page in pages:
            width, height = float(page.attrib["width"]), float(page.attrib["height"])
            lines = [[(*map(float, (w.get(k) for k in ("xMin", "yMin", "xMax", "yMax"))), w.text or "")
                      for w in line.findall("{*}word")] for line in page.findall(".//{*}line")]
            layouts.append((width, height, [b for line in lines for b in line_runs(line, width)], []))
    except (ET.ParseError, ValueError, TypeError):
        pages = []
    if pages:
        yield from layouts
        return
    for page in layout_pages(path):
        lines = page.splitlines()
        width = max(map(len, lines), default=1) or 1
        boxes = [Box(m.start(), y * 3, m.end(), y * 3 + 2, m.group())
                 for y, line in enumerate(lines) for m in re.finditer(r"\S+(?: {1,2}\S+)*", line)]
        yield width, max(1, len(lines) * 3), boxes, []

def add_tables(boxes, tables):
    for (x0, y0, x1, y1), rows in tables:
        if body := table_markdown(rows):
            outside = [b for b in boxes if not (x0 <= (b.x0 + b.x1) / 2 <= x1 and y0 <= (b.y0 + b.y1) / 2 <= y1)]
            boxes = outside + [Box(x0, y0, x1, y1, body, table=True)]
    return boxes

def render(path, page):
    png = run_tool("pdftoppm", "-f", str(page), "-l", str(page), "-r", "150", "-png", "-singlefile", str(path))
    if not png.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError(f"No PNG for physical page {page}")
    return png

def heading_level(text, style=False):
    if CAPTION.match(text):
        return 0
    if (numbered := NUMBERED.fullmatch(text)) and not text.endswith((".", "。", "?", "!")):
        return len(numbered[1].strip(".").split("."))
    return int(bool(COMMON.fullmatch(text) or style and 1 < len(text) <= 90 and not text.endswith((".", "。", ":", "："))))

def fenced(text, language="text"):
    ticks = "`" * max(3, 1 + max(map(len, re.findall(r"`+", text)), default=0))
    return f"{ticks}{language}\n{text}\n{ticks}"

def pdf_evidence(page, height, boxes, tables, layout):
    captions = [(box, match[1]) for box in boxes if (match := CAPTION.match(box.text))]
    used, entries = set(), []
    for (x0, y0, x1, y1), rows in tables:
        body = table_markdown(rows)
        if not body:
            continue
        nearby = [(max(y0 - box.y1, box.y0 - y1, 0), i) for i, (box, label) in enumerate(captions)
                  if i not in used and TABLE_LABEL.match(label) and box.x0 < x1 and box.x1 > x0
                  and max(y0 - box.y1, box.y0 - y1) <= min(72, height * .09)]
        notes = [box.text for box in sorted(boxes, key=lambda b: (b.y0, b.x0))
                 if y1 <= box.y0 <= y1 + min(52, height * .065) and box.x0 < x1 and box.x1 > x0
                 and NOTE_LINE.match(box.text)]
        caption, label = "", "表格网格（表号待核）"
        if nearby:
            _, index = min(nearby)
            used.add(index)
            box, label = captions[index]
            caption = box.text
        entries.append((page, label, "\n\n".join(filter(None, (caption, body,
                        "邻近脚注候选（核对归属）\n\n" + "\n".join(notes) if notes else "")))))
    lines = layout.splitlines()
    for index, (box, label) in enumerate(captions):
        if index in used:
            continue
        matches = [i for i, line in enumerate(lines)
                   if (match := CAPTION.match(line.lstrip())) and match[1].casefold() == label.casefold()]
        context = ""
        if len(matches) == 1:
            i = matches[0]
            after = []
            for line in lines[i + 1:i + 31]:
                if CAPTION.match(line.lstrip()) or len(after) >= 5 and not line.strip():
                    break
                after.append(line)
            before = []
            if TABLE_LABEL.match(label) and not any(re.search(r"\S {2,}\S", line.strip()) for line in after):
                for line in reversed(lines[max(0, i - 12):i]):
                    if CAPTION.match(line.lstrip()) or before and not line.strip():
                        break
                    before.append(line)
            context = "\n".join([*reversed(before), lines[i], *after]).strip("\n")
        mode = "保留版面空格的原文片段（核对行列和脚注归属）"
        entries.append((page, label, f"{mode}\n\n{fenced(context)}" if context else box.text))
    return entries

def pdf_content(path, record, warn, selected, ocr, lang, deadline, evidence):
    attempts, layouts = {}, []
    for backend, reader in (("pymupdf", fitz_pages), ("pdfplumber", plumber_pages), ("poppler", poppler_pages)):
        try:
            candidate = list(reader(path))
            readable = any(p[2] for p in candidate)
            if candidate and (not layouts or readable):
                layouts, record["backend"] = candidate, backend
            if readable:
                break
        except Exception as exc:
            attempts[backend] = f"{type(exc).__name__}: {exc}"
    record.update(backend_failures=attempts, total_pages=len(layouts) or None)
    if not layouts:
        return warn("PDF_UNAVAILABLE", "No PDF backend could read this material")
    if record["backend"] == "poppler":
        try:
            match = re.search(rb"^Pages:\s+(\d+)", run_tool("pdfinfo", str(path)), re.M)
            if match and int(match[1]) != len(layouts):
                warn("PAGE_COUNT_MISMATCH", "Poppler text and pdfinfo disagree on the physical page count")
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            record["pdfinfo_failure"] = str(exc)
    if missing := sorted(p for p in selected if p > len(layouts)):
        warn("PAGE_UNAVAILABLE", "Requested page exceeds the physical page count", pages=missing)
    furniture = lambda b: re.sub(r"\d+", "#", b.text).strip()
    counts = Counter(k for _, h, boxes, _ in layouts for k in
                     {furniture(b) for b in boxes if b.y0 < h * .06 or b.y1 > h * .95})
    positioned = []
    needs_layout = False
    for page, (_, _, boxes, tables) in enumerate(layouts, 1):
        if selected and page not in selected:
            continue
        labels = [match[1] for box in boxes if (match := CAPTION.match(box.text))]
        if len(labels) > len(tables) or any(not TABLE_LABEL.match(label) for label in labels):
            needs_layout = True
            break
    if needs_layout:
        try:
            positioned = layout_pages(path)
            if len(positioned) != len(layouts):
                warn("EVIDENCE_PAGE_MISMATCH", "Layout evidence requires matching physical page counts")
                positioned = []
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            warn("LAYOUT_EVIDENCE_UNAVAILABLE", str(exc))
    record.update(scanned_pages=[], ocr_pages=[], parsed_pages=[p for p in range(1, len(layouts) + 1) if not selected or p in selected])
    for page, (width, height, boxes, tables) in enumerate(layouts, 1):
        if selected and page not in selected:
            continue
        boxes = [b for b in boxes if not (counts[furniture(b)] >= 2 and (b.y0 < height * .06 or b.y1 > height * .95))]
        for number, label, body in pdf_evidence(page, height, boxes, tables, positioned[page - 1] if positioned else ""):
            evidence.append((label, {"page": number, "label": label}, body))
        text = " ".join(b.text for b in boxes)
        if sum(ch.isalnum() for ch in CORRUPT.sub("", text)) < 25:
            record["scanned_pages"].append(page)
            if ocr and time.monotonic() < deadline:
                try:
                    data = render(path, page)
                    text = run_tool("tesseract", "stdin", "stdout", "-l", lang, data=data, timeout=25).decode("utf-8").strip()
                    if text and not CORRUPT.search(text):
                        record["ocr_pages"].append(page)
                        yield text, {"page": page, "paragraph": 1, "kind": "ocr"}, 0
                        continue
                except (OSError, ValueError, subprocess.SubprocessError) as exc:
                    warn("OCR_UNAVAILABLE", str(exc), page=page)
            warn("LOW_TEXT_PAGE", "Inspect the physical page for scan, figures, formulas or a sparse page", page=page)
        if CORRUPT.search(text):
            warn("TEXT_CORRUPTION", "Check extracted text against the original page", page=page)
        sizes = Counter(round(b.size) for b in boxes if len(b.text) > 24 and b.size)
        font = max(sizes, key=sizes.get, default=0)
        blocks = reading_order(add_tables(boxes, tables), 0, width)
        for number, box in enumerate(blocks, 1):
            style = font > 0 and (box.size > font * 1.13 or box.bold)
            yield box.text, {"page": page, "paragraph": number}, 0 if box.table else heading_level(box.text, style)
        if not blocks:
            yield "", {"page": page, "paragraph": 0}, 0

class PaperHTML(HTMLParser):
    void = set("area base br col embed hr img input link meta param source track wbr".split())
    ignored = {"script", "style", "template", "noscript"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = ET.Element("document")
        self.stack = [self.root]
        self.lines = {}

    def handle_starttag(self, tag, attrs):
        if tag == "p" or tag in {"td", "th", "tr", "li"}:
            boundary = {"td": {"tr", "table"}, "th": {"tr", "table"}, "tr": {"table"},
                        "li": {"ul", "ol"}}.get(tag, {"article", "section", "div"})
            implicit = {"td", "th"} if tag in {"td", "th"} else {tag}
            for parent in reversed(self.stack[1:]):
                if parent.tag in boundary:
                    break
                if parent.tag in implicit:
                    self.handle_endtag(parent.tag)
                    break
        element = ET.SubElement(self.stack[-1], tag, {k: v or "" for k, v in attrs})
        self.lines[element] = self.getpos()[0]
        if tag == "br":
            element.tail = " "
        if tag not in self.void:
            self.stack.append(element)

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        node = self.stack[-1]
        if len(node):
            child = node[-1]
            child.tail = (child.tail or "") + data
        else:
            node.text = (node.text or "") + data

def tag_name(element):
    return element.tag.split("}")[-1].lower()

def element_text(element):
    return " ".join("".join(element.itertext()).split())

def markup_content(path, evidence):
    html = path.suffix.lower() in {".html", ".htm", ".xhtml"}
    lines = {}
    if html:
        parser = PaperHTML()
        parser.feed(path.read_text(encoding="utf-8-sig"))
        parser.close()
        node, lines = parser.root, parser.lines
    else:
        node = ET.parse(path).getroot()

    def anchor_for(element, pointer):
        return {"xml_path": pointer, "xml_id": element.get("id") or
                element.get("{http://www.w3.org/XML/1998/namespace}id"),
                **({"line": lines[element]} if element in lines else {})}

    def children(element, pointer):
        counts = Counter()
        for child in element:
            name = tag_name(child)
            counts[name] += 1
            yield child, name, f"{pointer}/{name}[{counts[name]}]"

    def walk(element, pointer, depth):
        tag = tag_name(element)
        if html and tag in PaperHTML.ignored:
            return
        anchor = anchor_for(element, pointer)
        if tag in {"table-wrap", "table", "fig", "figure", "disp-formula"} or (
                tag == "math" and (element.get("display") == "block" or not html)):
            label = next((element_text(child) for child in element if tag_name(child) == "label"), "")
            caption = "\n\n".join(element_text(child) for child in element
                                  if tag_name(child) in {"caption", "figcaption"})
            if not label and (match := CAPTION.match(caption)):
                label = match[1]
            caption = " ".join(filter(None, (label if not caption.startswith(label) else "", caption)))
            table = next((item for item in element.iter() if tag_name(item) == "table"), ())
            rows = [[element_text(cell) for cell in row if tag_name(cell) in {"td", "th"}]
                    for group in table if tag_name(group) in {"tr", "thead", "tbody"}
                    for row in ([group] if tag_name(group) == "tr" else group.findall("{*}tr"))]
            notes = [element_text(child) for child in element.iter()
                     if tag_name(child) in {"table-wrap-foot", "tfoot"}]
            grid = table_markdown(rows)
            if rows and not grid:
                grid = fenced("\n".join(" | ".join(row) for row in rows))
            formula = ""
            if tag in {"disp-formula", "math"}:
                tex = next((element_text(item) for item in element.iter() if tag_name(item) == "tex-math"), "")
                formula = fenced(tex, "tex") if tex else fenced(ET.tostring(element, encoding="unicode"), "xml")
            body = "\n\n".join(filter(None, (caption, grid, "\n".join(notes), formula)))
            if body:
                name = label or ("公式" if formula else "表格" if rows else "图注")
                evidence.append((name, anchor, body))
                yield body, anchor, 0
                return
        if tag in {"title", "article-title", "p", "caption", "figcaption", "td", "th"} or re.fullmatch(r"h[1-6]", tag):
            text = element_text(element)
            level = int(tag[1]) if re.fullmatch(r"h[1-6]", tag) else depth if tag == "title" else 0
            yield text, anchor, level
            for child, name, location in children(element, pointer):
                if name in {"disp-formula", "math"}:
                    yield from walk(child, location, depth)
            return
        # Preserve loose text in ordinary HTML containers as well as tagged paragraphs.
        if element.text and element.text.strip():
            yield " ".join(element.text.split()), anchor, 0
        for child, name, location in children(element, pointer):
            yield from walk(child, location, depth + int(name == "sec"))
            if child.tail and child.tail.strip():
                yield " ".join(child.tail.split()), anchor, 0

    yield from walk(node, f"/{tag_name(node)}[1]", 0)

def markdown_content(lines, evidence):
    index = 0
    caption = None
    while index < len(lines):
        start = index
        raw = lines[index]
        index += 1
        text = raw.strip()
        anchor = {"line": start + 1}
        if (mark := re.match(r"^(`{3,}|~{3,})", text)):
            while index < len(lines):
                index += 1
                if re.fullmatch(re.escape(mark[1][0]) + r"{%d,}\s*" % len(mark[1]), lines[index - 1].strip()):
                    break
            yield "\n".join(lines[start:index]), {**anchor, "line_end": index}, 0
        elif text.startswith("$$") or text == r"\[":
            closing = "$$" if text.startswith("$$") else r"\]"
            if len(text) <= 2 or not text.endswith(closing):
                while index < len(lines):
                    index += 1
                    if lines[index - 1].strip().endswith(closing):
                        break
            body = "\n".join(lines[start:index])
            anchor["line_end"] = index
            evidence.append(("公式", anchor, fenced(body, "tex")))
            yield body, anchor, 0
        elif "|" in raw and index < len(lines) and DELIMITER.fullmatch(lines[index]):
            index += 1
            while index < len(lines) and lines[index].strip() and "|" in lines[index]:
                index += 1
            end = index
            captions = [caption] if caption and start - caption[0] <= 3 else []
            for candidate in range(index, min(index + 5, len(lines))):
                if NOTE_LINE.match(lines[candidate]):
                    end = candidate + 1
                elif not lines[candidate].strip():
                    continue
                elif (match := CAPTION.match(lines[candidate].strip())) and TABLE_LABEL.match(match[1]) and not captions:
                    captions.append((candidate, match[1]))
                    end = candidate + 1
                else:
                    break
            label = captions[0][1] if captions else "表格"
            first = min(start, captions[0][0]) if captions else start
            evidence.append((label, {"line": first + 1, "line_end": end}, "\n".join(lines[first:end])))
            caption = None
            yield "\n".join(lines[start:index]), {**anchor, "line_end": index}, 0
        else:
            heading = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", text)
            if match := CAPTION.match(heading[2] if heading else text):
                if TABLE_LABEL.match(match[1]):
                    caption = (start, match[1])
                else:
                    evidence.append((match[1], anchor, raw))
            if heading:
                yield heading[2], anchor, len(heading[1])
            else:
                yield raw, anchor, 0

def text_content(path, evidence):
    suffix = path.suffix.lower()
    if suffix in {".xml", ".jats", ".html", ".htm", ".xhtml"}:
        yield from markup_content(path, evidence)
    elif suffix == ".json":
        def walk(node, pointer="", depth=0):
            if isinstance(node, dict):
                for key, item in node.items():
                    target = pointer + "/" + key.replace("~", "~0").replace("/", "~1")
                    if key in {"title", "heading", "section_title"} and depth and isinstance(item, str):
                        yield item, {"json_pointer": target}, depth
                    else:
                        yield from walk(item, target, depth + int(key in {"sections", "subsections"}))
            elif isinstance(node, list):
                for idx, item in enumerate(node):
                    yield from walk(item, f"{pointer}/{idx}", depth)
            else:
                yield node if isinstance(node, str) else json.dumps(node), {"json_pointer": pointer}, 0
        yield from walk(json.loads(path.read_text(encoding="utf-8-sig")))
    elif suffix in {".md", ".markdown"}:
        yield from markdown_content(path.read_text(encoding="utf-8-sig").splitlines(), evidence)
    else:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
        for line, raw in enumerate(lines, 1):
            text, anchor = raw.strip(), {"line": line}
            tex = re.match(r"^\\(part|chapter|section|subsection|subsubsection)\*?\{(.+)\}", text) if suffix == ".tex" else None
            if match := CAPTION.match(text):
                end = line
                while end < min(len(lines), line + 20) and lines[end].strip() and not CAPTION.match(lines[end].strip()):
                    end += 1
                evidence.append((match[1], {**anchor, "line_end": end}, fenced("\n".join(lines[line - 1:end]))))
            if tex:
                yield tex[2], anchor, ("part", "chapter", "section", "subsection", "subsubsection").index(tex[1]) + 1
            else:
                yield raw, anchor, heading_level(text) if suffix == ".txt" else 0

def citation(sid, anchor):
    if page := anchor.get("page"):
        position = f"p.{page}"
        label = anchor.get("label") or (f"¶{anchor['paragraph']}" if anchor.get("paragraph") else "")
        position += f", {label}" if label else ""
    elif xml_id := anchor.get("xml_id"):
        position = "#" + xml_id
    elif line := anchor.get("line"):
        end = anchor.get("line_end", line)
        position = f"L{line}" + (f"-{end}" if end > line else "")
    else:
        position = anchor.get("json_pointer") or anchor.get("xml_path") or "/"
    return f"[{sid} {position}]"

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case-json", type=Path)
    parser.add_argument("--input", action="append", default=[], help="Exact path to a paper or a directory, repeatable")
    parser.add_argument("--work-dir", type=Path, default=WORK)
    parser.add_argument("--pages", help="Physical numbers and inclusive ranges, e.g. 1,3-5")
    parser.add_argument("--render-pages", help="PNG to stdout for one page; base64 JSON for multiple")
    parser.add_argument("--ocr", action="store_true")
    parser.add_argument("--ocr-lang", default="eng")
    def page_set(raw):
        pages = set()
        for part in raw.split(",") if raw else ():
            match = re.fullmatch(r"\s*([1-9]\d*)(?:-([1-9]\d*))?\s*", part)
            if not match or not 0 <= int(match[2] or match[1]) - int(match[1]) < 10000:
                parser.error("Expected positive page numbers or ascending ranges")
            pages.update(range(int(match[1]), int(match[2] or match[1]) + 1))
        return pages
    args = parser.parse_args()
    selected, previews = page_set(args.pages), page_set(args.render_pages)
    default_case = next((p for p in (CASE, Path("case.json")) if p.is_file()), None if args.input else CASE)
    case_path = args.case_json or default_case
    try:
        work = safe_work(args.work_dir)
        case = json.loads(case_path.read_text(encoding="utf-8-sig")) if case_path else {}
        if not isinstance(case, dict):
            raise ValueError("Expected case.json to contain an object")
        root = case_path.resolve().parent if case_path else Path.cwd()
        issues, records, markdown = [], [], ["# Paper reading copy"]
        evidence_md = ["# 图表与公式取证索引", "条目保留原文或抽取片段。行列、脚注和符号须回原页复核。"]
        outputs = {work / name for name in WORK_FILES}
        if case_path and case_path.resolve() in outputs:
            raise ValueError("A generated work file would overwrite the case input")
        excluded = {p.resolve() for p in (case_path, root / TASK.name, OUT) if p} | outputs
        paths = sources_for(case, root, args.input, excluded, outputs, issues)
        if collision := next((item["locator"] for item in issues if item["code"] == "WORK_SOURCE_COLLISION"), None):
            raise ValueError(f"A generated work file would overwrite the source: {collision}")
        if previews:
            if issues or len(paths) != 1 or (path := next(iter(paths))).suffix.lower() != ".pdf":
                raise ValueError("Rendering requires one readable PDF; select it with --input")
            frames = {page: render(path, page) for page in sorted(previews)}
            if len(frames) == 1:
                sys.stdout.buffer.write(next(iter(frames.values())))
            else:
                print(json.dumps({page: base64.b64encode(data).decode("ascii") for page, data in frames.items()}))
            return 0
        deadline, used = time.monotonic() + 120, set()
        for path, raw_id in paths.items():
            sid = raw_id if isinstance(raw_id, str) and re.fullmatch(r"[\w.-]+", raw_id) and raw_id not in used else f"S{len(used) + 1}"
            while sid in used:
                sid += "_"
            used.add(sid)
            records.append(dict(source_id=sid, path=str(path), sections=[], captions=[], evidence=[]))
            record = records[-1]
            def warn(code, detail, **fields):
                issues.append(dict(code=code, detail=detail, source_id=sid, **fields))
            try:
                data = path.read_bytes()
                record.update(sha256=hashlib.sha256(data).hexdigest(), bytes=len(data), format=path.suffix.lower()[1:])
                evidence = []
                entries = (list(pdf_content(path, record, warn, selected, args.ocr, args.ocr_lang, deadline, evidence))
                           if record["format"] == "pdf" else list(text_content(path, evidence)))
                record["readable"] = any(text.strip() for text, _, _ in entries)
                if evidence:
                    evidence_md.append(f"## {sid} · {path.name}")
                    for label, anchor, body in evidence:
                        cite = citation(sid, anchor)
                        if not anchor.get("page"):
                            cite += f" · {label}"
                        record["evidence"].append(dict(label=label, anchor=anchor))
                        evidence_md.append(f"### {cite}\n\n{body}")
                head = " ".join(t for t, a, _ in entries if a.get("page", 1) == 1)[:7000]
                record["identity_hints"] = re.findall(
                    r"arxiv:\s*[\w./-]+|\b10\.\d{4,9}/[-._;()/\w]+|(?:doctoral|master'?s?) thesis|学位论文"
                    r"|journal of|proceedings of|version of record|preprint", head, re.I)
                markdown.append(f"\n## {sid} · {path.name}\n")
                last_page, parents, sections = None, [], record["sections"]
                for text, anchor, level in entries:
                    if (page := anchor.get("page")) != last_page:
                        markdown.append(f"\n### [p.{page}]\n")
                    last_page = page
                    if level and text.strip():
                        parents = [parent for parent in parents if parent["level"] < level]
                        sections.append(dict(id=f"s{len(sections) + 1:03d}", title=text, level=level, anchor=anchor,
                                             parent_id=parents[-1]["id"] if parents else None))
                        parents.append(sections[-1])
                    if CAPTION.match(text):
                        record["captions"].append(dict(text=text, anchor=anchor))
                    if text.strip():
                        markdown.append(f"\n{citation(sid, anchor)}\n\n" +
                                        ("#" * min(6, level + 3) + " " if level else "") + text)
            except (OSError, ValueError, ET.ParseError, RecursionError, subprocess.SubprocessError) as exc:
                warn("READ_FAILED", str(exc))
        issues = issues or ([] if records else [dict(code="MATERIAL_NOT_FOUND", detail="No supported paper material found")])
        write_work(work / "clean_paper.md", "\n".join(markdown) + "\n")
        outline = dict(case_id=case.get("case_id"), case_path=str(case_path.resolve()) if case_path else None,
                       sources=records, issues=issues)
        write_work(work / "paper_outline.json", json.dumps(outline, ensure_ascii=False, indent=2) + "\n")
        summary = contract_summary(case)
        write_work(work / "contract_summary.json", json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
        if len(evidence_md) == 2:
            evidence_md.append("当前抽取未定位图表或公式候选。以实际来源为准。")
        write_work(work / "tables_and_figures.md", "\n\n".join(evidence_md) + "\n")
        return int(not any(r.get("readable") for r in records))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(exc, file=sys.stderr)
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
