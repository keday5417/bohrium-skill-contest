#!/usr/bin/env python3
"""Extract anchored translation units and visual evidence into the work directory."""
import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from io import BytesIO
import hashlib
import json
import math
import os
import tempfile
from pathlib import Path
import re
import shutil
import subprocess
import sys
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET

sys.dont_write_bytecode = True
from verify_translation_pro import BAD_TEXT, DIRECTION_KEYS, FENCE, case_output_files, contract, protected

SUFFIXES = {".pdf", ".md", ".tex", ".txt", ".json", ".xml"}
MATERIALS = set("materials documents document files artifacts attachments sources assets pdf pdfs "
                "pdf_paths input_file input_files input_artifacts material".split())
LOCATORS = ("path", "file", "local_path", "absolute_path", "relative_path", "filepath", "file_path",
            "mount_path", "pdf_path", "pdf_paths", "uri", "url")
HEADING = re.compile(r"^(?:#{1,6}\s+|\\(?:sub)*section\*?\{|(?:\d+(?:\.\d+)*[. ]+)"
                     r"(?=[A-Z][A-Za-z -]{2,70}$)|(?=(?:Abstract|Introduction|Methods|Results|"
                     r"Discussion|Conclusions?|References|摘要|引言|方法|结果|讨论|结论|参考文献)$))", re.I)
CAPTION = re.compile(r"^(?:Fig(?:ure)?\.?|Table|图|表)\s*[A-Z]?\d+", re.I)
VERSION = re.compile(r"^.{0,35}(?:arXiv:|preprint|accepted manuscript|version of record|dissertation|预印本).{0,130}$", re.I | re.M)
WORK = Path("/app/work")
INPUT = Path("/input")
OUTPUT = Path("/app/output")
WORK_FILES = {"source_outline.json", "clean_source_units.md", "contract_summary.json",
              "terminology_and_chunks.md", "verify_report.json"}
def read_json(path, raw=None, parse_number=None):
    def unique(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(f"duplicate JSON key {key!r}")
            obj[key] = value
        return obj
    def finite(literal):
        value = float(literal)
        if not math.isfinite(value):
            raise ValueError(f"non-finite JSON number {literal}")
        return value
    return json.loads((path.read_bytes() if raw is None else raw).decode("utf-8-sig"), object_pairs_hook=unique,
                      parse_constant=finite, parse_float=parse_number or finite, parse_int=parse_number)
def atomic_write(path, payload):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(payload)
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
def atomic_json(path, value):
    atomic_write(path, (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8", "backslashreplace"))
def issue(code, detail, **anchor):
    return {"code": code, "detail": detail, **anchor}
def declarations(value, active=False):
    if isinstance(value, dict):
        locator = next((k for k in (*LOCATORS, "filename", "file_name", "name") if active and k in value), None)
        if locator:
            paths = value[locator]
            for path in paths if isinstance(paths, list) and paths else [paths]:
                yield path, value.get("source_id") or value.get("id")
        else:
            for key, child in value.items():
                if key not in {"output_contract", "rubric", "examples", "expected_output"}:
                    nested = active and (isinstance(child, (dict, list)) or isinstance(child, str) and Path(child).suffix.lower() in SUFFIXES)
                    yield from declarations(child, nested or key in MATERIALS or key in LOCATORS)
    elif isinstance(value, list):
        for child in value:
            yield from declarations(child, active)
    elif active:
        yield value, None
def materials(args, case, issues):
    root = args.case_json.resolve().parent if args.case_json else Path.cwd()
    excluded = {p.resolve() for p in (args.case_json, root / "task.md") if p}
    def valid(p):
        return (p.suffix.lower() in SUFFIXES and not protected_path(p, OUTPUT)
                and p not in excluded and not (p.parent == args.work_dir and p.name in WORK_FILES) and p.is_file())
    declared = [(str(p.absolute()), None) for p in args.input] or list(declarations(case))
    if not declared:
        return {p.resolve(): None for p in sorted(root.rglob("*")) if valid(p.resolve()) and
                not (args.work_dir != root and args.work_dir.is_relative_to(root)
                     and p.resolve().is_relative_to(args.work_dir)) and
                not any(part.startswith(".") for part in p.relative_to(root).parts)}
    found = {}
    for locator, sid in declared:
        try:
            uri = urlsplit(locator) if isinstance(locator, str) and (locator.startswith("file:") or "://" in locator) else None
            p = (root / (unquote(uri.path) if uri and uri.scheme == "file" and uri.netloc in ("", "localhost")
                         and not uri.query and not uri.fragment else locator)).resolve()
            if not valid(p):
                raise ValueError("No supported material at the exact input path")
            found.setdefault(p, sid if isinstance(sid, str) and sid.strip() else None)
        except (ValueError, OSError, RuntimeError, TypeError) as exc:
            issues.append(issue("material_not_found", str(exc), locator=locator))
    return found
@dataclass
class Box:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str
    kind: str = "text"
    block: int = -1
    size: float = 0
def order(boxes, left, right):
    width, midpoint = right - left, (right + left) / 2
    key = lambda box: (round(box.y0 / 2), box.x0, box.y0)
    body = [b for b in boxes if b.kind == "text"]
    candidates = []
    for n in range(10, 31):
        cut = left + width * n / 40
        a = [b for b in body if b.x1 <= cut - width * .01]
        b = [b for b in body if b.x0 >= cut + width * .01]
        if min(len(a), len(b)) >= 2 and max(min(p.y0 for p in side) for side in (a, b)) <= min(max(p.y1 for p in side) for side in (a, b)):
            candidates.append((len(a) + len(b), -abs(cut - midpoint), cut))
    if not candidates:
        return sorted(boxes, key=key)
    cut = max(candidates)[-1]
    spanning = [b for b in boxes if b.x0 < cut < b.x1]
    spanning_tables = [b for b in spanning if b.kind.startswith("table")]
    spanning.extend(b for b in boxes if b not in spanning and re.match(r"^(?:Table|表)\s*[A-Z]?\d+", b.text, re.I)
                    and any(0 <= table.y0 - b.y1 <= width * .07 for table in spanning_tables))
    spans, bands = sorted(spanning, key=key), defaultdict(list)
    for box in boxes:
        if box not in spanning:
            bands[sum(span.y0 <= box.y0 for span in spans), box.x0 >= cut].append(box)
    return [box for i, span in enumerate([*spans, None]) for group in
            (sorted(bands[i, False], key=key), sorted(bands[i, True], key=key), [span] if span else []) for box in group]
def line_runs(words, width, block=-1):
    runs = []
    for x0, y0, x1, y1, text in sorted(words):
        if runs and x0 - runs[-1].x1 < max(11, width * .024):
            run = runs[-1]
            run.text += " " + text
            run.x1, run.y0, run.y1 = max(run.x1, x1), min(run.y0, y0), max(run.y1, y1)
        else:
            runs.append(Box(x0, y0, x1, y1, text, block=block))
    return runs
def native_tables(page):
    try:
        found = page.find_tables()
        return [(table.bbox, table.extract()) for table in getattr(found, "tables", found)]
    except (AttributeError, RuntimeError, ValueError, TypeError):
        return []
def fitz_pages(raw):
    import fitz
    with fitz.open(stream=raw, filetype="pdf") as doc:
        if doc.needs_pass:
            raise ValueError("Encrypted PDF requires a password")
        for page in doc:
            boxes = []
            for i, block in enumerate(page.get_text("dict", flags=fitz.TEXTFLAGS_TEXT)["blocks"]):
                for line in block.get("lines", []):
                    spans = [s for s in line["spans"] if s["text"].strip()]
                    if spans:
                        value = "".join((" " if n and s["bbox"][0] - spans[n-1]["bbox"][2] > 1.5 else "")
                                        + s["text"] for n, s in enumerate(spans)).strip()
                        boxes.append(Box(*line["bbox"], value, block=i, size=max(s["size"] for s in spans)))
            yield page.rect.width, boxes, native_tables(page)
def plumber_pages(raw):
    import pdfplumber
    with pdfplumber.open(BytesIO(raw)) as doc:
        for page in doc.pages:
            rows = defaultdict(list)
            for word in page.extract_words():
                rows[round(word["top"] / 3)].append(tuple(word[k] for k in ("x0", "top", "x1", "bottom", "text")))
            yield page.width, [b for row in rows.values() for b in line_runs(row, page.width)], native_tables(page)
def run_tool(*args, raw, timeout=35):
    run = subprocess.run(args, input=raw, capture_output=True, timeout=timeout, check=False)
    run.check_returncode()
    return run.stdout
def poppler_pages(raw):
    try:
        pages = ET.fromstring(run_tool("pdftotext", "-enc", "UTF-8", "-bbox-layout", "-", "-", raw=raw)).findall(".//{*}page")
        if pages:
            for page in pages:
                width, boxes = float(page.get("width")), []
                for i, block in enumerate(page.findall(".//{*}block")):
                    for line in block.findall("{*}line"):
                        words = [(*map(float, (w.get(k) for k in ("xMin", "yMin", "xMax", "yMax"))), w.text or "")
                                 for w in line.findall("{*}word")]
                        boxes.extend(line_runs(words, width, i))
                yield width, boxes, []
            return
    except (ET.ParseError, ValueError, subprocess.CalledProcessError):
        pass
    text = run_tool("pdftotext", "-enc", "UTF-8", "-layout", "-", "-", raw=raw).decode("utf-8")
    for page in text.removesuffix("\f").split("\f"):
        lines = page.splitlines()
        yield max(1, max(map(len, lines), default=0)), [
            Box(m.start(), y * 3, m.end(), y * 3 + 2, m[0])
            for y, line in enumerate(lines) for m in re.finditer(r"\S+(?: {1,2}\S+)*", line)], []
def markdown_table(rows):
    width = max(map(len, rows), default=0)
    def cell(value):
        return "<br>".join(part.strip().replace("|", r"\|") for part in str(value if value is not None else "").split("\n"))
    lines = [[cell(value) for value in row] + [""] * (width - len(row)) for row in rows]
    return "\n".join("| " + " | ".join(row) + " |" for row in [lines[0], ["---"] * width, *lines[1:]]) if width >= 2 and len(lines) >= 2 else ""
def tables_in(boxes, tables, width):
    for (x0, y0, x1, y1), rows in tables:
        if body := markdown_table(rows):
            boxes = [b for b in boxes if not (x0 <= (b.x0 + b.x1) / 2 <= x1 and y0 <= (b.y0 + b.y1) / 2 <= y1)]
            boxes.append(Box(x0, y0, x1, y1, body, "table"))
    for caption in ([] if tables else [b for b in boxes if re.match(r"^(?:Table|表)\s*[A-Z]?\d+", b.text, re.I)]):
        rows = defaultdict(list)
        tolerance = max(2, min(7, width * .012))
        for b in sorted(boxes, key=lambda b: (b.y0, b.x0)):
            if b.kind == "text" and 0 < b.y0 - caption.y0 <= 11 * tolerance:
                baseline = next((y for y in reversed(rows) if abs(y - b.y0) <= 2), b.y0)
                rows[baseline].append(b)
        grid, previous = [], caption.y0
        for row in rows.values():
            row.sort(key=lambda b: b.x0)
            aligned = not grid or len(grid[0]) == len(row) and all(abs(a.x0 - b.x0) <= tolerance for a, b in zip(grid[0], row))
            if row[0].y0 - previous > 4 * tolerance or len(row) < 2 or CAPTION.match(row[0].text) or not aligned:
                break
            grid.append(row)
            previous = row[0].y0
        if len(grid) >= 2:
            cells = [b for row in grid for b in row]
            bounds = (min(b.x0 for b in cells), min(b.y0 for b in cells), max(b.x1 for b in cells), max(b.y1 for b in cells))
            boxes = [b for b in boxes if b not in cells] + [Box(*bounds, markdown_table([[b.text for b in row] for row in grid]), "table_candidate")]
    return boxes
def structured(node, anchor=""):
    if isinstance(node, ET.Element):
        tag = node.tag.rsplit("}", 1)[-1]
        here = anchor or f"/{tag}[1]"
        loc = {"xml_path": here, "xml_id": node.get("id") or node.get("{http://www.w3.org/XML/1998/namespace}id")}
        formulas = {"disp-formula", "math", "tex-math", "inline-formula"}
        if tag in formulas:
            yield ET.tostring(node, encoding="unicode").removesuffix(node.tail or ""), loc
        elif tag in {"p", "title", "article-title", "td", "th", "mixed-citation", "label"} or not len(node):
            inline = [ET.tostring(c, encoding="unicode") if c.tag.rsplit("}", 1)[-1] in formulas
                      else "".join(c.itertext()) + (c.tail or "") for c in node]
            yield (node.text or "") + "".join(inline), loc
        else:
            yield node.text or "", loc
            counts = Counter()
            for child in node:
                name = child.tag.rsplit("}", 1)[-1]
                counts[name] += 1
                yield from structured(child, f"{here}/{name}[{counts[name]}]")
                yield child.tail or "", loc
    elif isinstance(node, (dict, list)):
        for key, value in node.items() if isinstance(node, dict) else enumerate(node):
            yield from structured(value, anchor + "/" + str(key).replace("~", "~0").replace("/", "~1"))
    else:
        yield node if isinstance(node, str) else json.dumps(node), {"json_pointer": anchor}
def plaintext(raw):
    pending, fence = [], None
    lines = raw.decode("utf-8-sig").splitlines() + [""]
    for n, line in enumerate(lines, 1):
        marker = FENCE.match(line)
        heading = not fence and HEADING.match(line)
        if pending and (n == len(lines) or not fence and (marker or heading or not line.strip())):
            yield "\n".join(t for _, t in pending), {"line_start": pending[0][0], "line_end": pending[-1][0]}
            pending.clear()
        if heading:
            yield line, {"line_start": n, "line_end": n, "kind": "heading"}
        elif fence or line.strip():
            pending.append((n, line))
            if marker and (not fence or marker[1].startswith(fence) and not marker[2].strip()):
                fence = None if fence else marker[1]
def render(raw, page):
    if shutil.which("pdftoppm"):
        png = run_tool("pdftoppm", "-f", str(page), "-l", str(page), "-r", "175", "-png", "-singlefile", "-", raw=raw)
    else:
        import fitz
        with fitz.open(stream=raw, filetype="pdf") as doc:
            png = doc[page - 1].get_pixmap(matrix=fitz.Matrix(2.5, 2.5)).tobytes("png")
    if not png.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError(f"No rendered image for page {page}")
    return png
def pdf_units(raw, source, args, note):
    layouts = []
    for backend, reader in (("pymupdf", fitz_pages), ("pdfplumber", plumber_pages), ("poppler", poppler_pages)):
        try:
            found = list(reader(raw))
            readable = any(p[1] for p in found)
            if found and (not layouts or readable):
                layouts, source["backend"] = found, backend
            if readable:
                break
        except Exception as exc:
            source.setdefault("backend_failures", {})[backend] = str(exc)
    pages = len(layouts)
    if not pages:
        raise ValueError("No PDF text/layout backend is available or could open the PDF")
    source.update(total_pages=pages, scanned_pages=[], ocr_pages=[], rendered_pages={}, parsed_pages=[])
    if source["backend"] == "poppler" and shutil.which("pdfinfo"):
        try:
            count = re.search(rb"^Pages:\s+(\d+)", run_tool("pdfinfo", "-", raw=raw), re.M)
            if count and int(count[1]) != pages:
                note("page_count_mismatch", "pdfinfo and text extraction disagree")
                source["total_pages"] = int(count[1])
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            note("pdfinfo_failed", str(exc))
    first, last = args.pages or (1, pages)
    if max(last, max(args.render_pages, default=0)) > pages:
        note("page_out_of_range", f"Available extracted physical pages: 1–{pages}")
    source["parsed_pages"] = list(range(first, min(last, pages) + 1))
    for number, (width, boxes, tables) in enumerate(layouts, 1):
        selected = first <= number <= last
        scan = selected and sum(c.isalnum() for b in boxes for c in BAD_TEXT.sub("", b.text)) < 25
        if scan:
            source["scanned_pages"].append(number)
            note("low_text_page", "Inspect page image and any OCR transcription", page=number)
        if number in args.render_pages or scan and args.ocr:
            try:
                png = render(raw, number)
                filename = f"{source['prefix']}-p{number:04d}.png"
                atomic_write(args.work_dir / filename, png)
                source["rendered_pages"][str(number)] = filename
                if scan and args.ocr:
                    words = run_tool("tesseract", "stdin", "stdout", "-l", args.ocr_lang, raw=png, timeout=25).decode("utf-8").strip()
                    if words and not BAD_TEXT.search(words):
                        source["ocr_pages"].append(number)
                        yield words, {"page": number, "paragraph": 1, "kind": "ocr"}
                        continue
                    note("ocr_empty_or_suspect", "No reliable text returned", page=number)
            except Exception as exc:
                note("render_or_ocr_failed", str(exc), page=number)
        if not selected:
            continue
        ordered = order(tables_in(boxes, tables, width), 0, width)
        normal = next((b.size for b in ordered if b.size and len(b.text) > 60), 0)
        groups = []
        for b in ordered:
            if b.kind == "text" and CAPTION.match(b.text):
                b.kind = "caption"
            elif b.kind == "text" and (HEADING.match(b.text) or normal and b.size >= normal * 1.22 and len(b.text) < 130):
                b.kind = "heading"
            prev = groups[-1][-1] if groups else None
            if (prev and b.kind == prev.kind == "text" and abs(b.x0 - prev.x0) <= max(2, width * .025)
                    and -3 <= b.y0 - prev.y1 <= max(2, (prev.y1 - prev.y0) * .55)
                    and (b.block == prev.block or not re.search(r"[.!?。？！]$", prev.text))):
                groups[-1].append(b)
            else:
                groups.append([b])
        for n, group in enumerate(groups, 1):
            b = group[0]
            bounds = [min(z.x0 for z in group), b.y0, max(z.x1 for z in group), max(z.y1 for z in group)]
            yield "\n".join(z.text for z in group), {"page": number, "paragraph": n, "kind": b.kind, "bbox": bounds}
def page_range(value):
    match = re.fullmatch(r"([1-9]\d*)(?:-([1-9]\d*))?", value)
    if not match or not 0 <= int(match[2] or match[1]) - int(match[1]) <= 2000:
        raise argparse.ArgumentTypeError("Expected a positive physical page or inclusive range of up to 2001 pages")
    return int(match[1]), int(match[2] or match[1])
def protected_path(path, root):
    return Path(os.path.abspath(path)).is_relative_to(root) or path.resolve().is_relative_to(root.resolve())
def contract_summary(case):
    spec = case.get("output_contract", {})
    keys = set()
    def collect(code, _detail, *, path):
        if code == "contract_required":
            keys.add(path[2:])
    contract({}, spec, collect, lambda *_args, **_kw: None)
    direction = {}
    for label, container in (("case", case), ("translation", case.get("translation")),
                             ("task", case.get("task")),
                             ("constraints", case.get("constraints")), ("requirements", case.get("requirements")),
                             ("output_contract", spec)):
        if isinstance(container, dict):
            direction.update({f"{label}.{key}": container[key] for key in DIRECTION_KEYS if key in container})
    return dict(case_id=case["case_id"], required_top_level_keys=sorted(keys), translation_direction=direction,
                declared_output_files=sorted(case_output_files(case)),
                suggested_output_files=["result.json", "bilingual_translation.md", "glossary.json"])

WORD = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*")
STOP = set("the a an as and or is are was were be been by at in for from to of on this that these those it its "
           "which with without we our they their can may not only has have will can using based et al fig table".split())
ACRONYM = re.compile(r"\(([A-Z][A-Z0-9-]{1,11})\)")
DEFINITION = re.compile(r"\b(?:is|are|was|were)\s+(?:here\s+)?(?:defined as|called|referred to as)\b", re.I)
WRAPPED_HYPHEN = re.compile(r"(?<=\w)[-\u00ad\u2010]\n(?=\w)")

def expansion(prefix, acronym):
    letters = "".join(c.lower() for c in acronym if c.isalnum())
    words = list(WORD.finditer(prefix))[-min(len(letters) + 5, 2 * len(letters)):]
    if not words or prefix[words[-1].end():].strip():
        return None
    phrase = prefix[words[0].start():].rstrip()
    end = len(phrase)
    for i in range(len(letters) - 1, -1, -1):
        end = phrase.lower().rfind(letters[i], 0, end)
        while i == 0 and end > 0 and phrase[end - 1].isalnum():
            end = phrase.lower().rfind(letters[i], 0, end)
        if end < 0:
            return None
    return phrase[end:]

def terminology(units, limit=40):
    counts, first, definitions = Counter(), {}, {}
    for unit in units:
        uid, body = unit["unit_id"], unit["source_text"]
        # Join only discretionary hyphens for term matching. Leave the indexed source intact.
        if unit["anchor"].get("page"):
            body = re.sub(r"(?<=\w)\u00ad\n(?=\w)", "", body)
        for part in re.split(r"(?<=[.!?。！？])\s+|\n\s*\n", body):
            sentence = " ".join(part.split())
            for match in ACRONYM.finditer(sentence):
                acronym = match[1]
                full = expansion(sentence[:match.start()], acronym)
                if full:
                    definitions.setdefault(acronym, (uid, full, sentence))
            if match := DEFINITION.search(sentence):
                subject = sentence[:match.start()].strip(" #")
                words = WORD.findall(subject)
                if 1 <= len(words) <= 5 and " ".join(words) == subject:
                    key = subject if subject.isupper() else subject.lower()
                    definitions.setdefault(key, (uid, None, sentence))
            for phrase in re.findall(r"[A-Za-z0-9-]+(?:[ \t]+[A-Za-z0-9-]+)*", sentence):
                words = WORD.findall(phrase)
                for start, word in enumerate(words):
                    if word.lower() in STOP or len(word) < 2:
                        continue
                    for length in range(1, min(3, len(words) - start) + 1):
                        span = words[start:start + length]
                        if span[-1].lower() in STOP:
                            continue
                        key = word if length == 1 and word.isupper() else " ".join(span).lower()
                        counts[key] += 1
                        first.setdefault(key, uid)
    ranked = sorted((k for k in counts.keys() | definitions.keys()
                     if k in definitions or k.isupper() or "-" in k or counts[k] >= 2 and " " in k),
                    key=lambda k: (k not in definitions, not k.isupper(), -counts[k], k))
    terms = []
    for term in ranked[:limit]:
        row = dict(term=term, count=counts[term], first_unit=first.get(term))
        if term in definitions:
            uid, full, sentence = definitions[term]
            row.update(definition_unit=uid, full_form=full, definition_sentence=sentence)
        terms.append(row)
    return terms

def translation_chunks(units):
    batch, size, previous = [], 0, None
    for unit in units:
        anchor, body = unit["anchor"], unit["source_text"]
        here = (unit["source_id"], anchor.get("page"))
        heading = anchor.get("kind") == "heading" or HEADING.match(body)
        if batch and (here != previous or heading or len(batch) >= 12 or size + len(body) > 8000):
            yield batch
            batch, size = [], 0
        batch.append(unit)
        size += len(body)
        previous = here
    if batch:
        yield batch

def guide(units, terms):
    def cell(value):
        return str(value if value else "—").replace("|", r"\|")
    lines = ["# 术语候选与连续翻译批次", "",
             "频次来自抽取得到的词形。缩写展开和定义句是原文候选，须回锚点确认词义、作用域与译名。",
             "跨栏、跨页续句可跨批次阅读。各单元按此顺序只交付一次。密度为每千原文字符中的可识别标记数。", "",
             "## 翻译批次", "",
             "| 单元范围 | 位置 | 单元数 | 公式 / 表格 / 引用计数 | 总密度 | 断行连字符候选 |",
             "| --- | --- | ---: | --- | ---: | --- |"]
    for batch in translation_chunks(units):
        count, hyphens, size = Counter(), [], 0
        for unit in batch:
            body, anchor = unit["source_text"], unit["anchor"]
            size += len(body)
            for token in unit["protected"]:
                if token["kind"] in {"formula", "citation"}:
                    count[token["kind"]] += token["count"]
            count["table"] += int(anchor.get("kind", "").startswith("table") or
                                  any(mark in body for mark in ("\n| ---", r"\begin{tabular", r"\toprule")))
            if anchor.get("page") and (WRAPPED_HYPHEN.search(body) or body.endswith(("-", "\u00ad", "\u2010"))):
                hyphens.append(unit["unit_id"])
        first, last = batch[0], batch[-1]
        anchor = first["anchor"]
        location = f"p.{anchor['page']}" if "page" in anchor else (
            f"行 {anchor['line_start']}–{last['anchor']['line_end']}" if "line_start" in anchor else cell(first["source_id"]))
        lines.append(f"| {first['unit_id']}–{last['unit_id']} | {location} | {len(batch)} | "
                     f"{count['formula']} / {count['table']} / {count['citation']} | "
                     f"{1000 * sum(count.values()) / max(1, size):.1f} | {cell(', '.join(hyphens))} |")
    lines += ["", "## 术语候选", "", "| 词形 | 次数 | 首现单元 | 定义单元 | 候选全称 | 原文定义句 |",
              "| --- | ---: | --- | --- | --- | --- |"]
    for term in terms:
        lines.append("| " + " | ".join(cell(term.get(k)) for k in
                     ("term", "count", "first_unit", "definition_unit", "full_form", "definition_sentence")) + " |")
    return "\n".join(lines) + "\n"

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case-json", type=Path)
    parser.add_argument("--input", "--material", type=Path, action="append", default=[])
    parser.add_argument("--work-dir", type=Path, default=WORK)
    for option in ("--pages", "--render-pages"):
        parser.add_argument(option, type=page_range)
    parser.add_argument("--ocr", action="store_true")
    parser.add_argument("--ocr-lang", default="eng")
    args = parser.parse_args()
    if not args.case_json and not args.input:
        args.case_json = next((p for p in (INPUT / "case.json", Path("case.json")) if p.is_file()), INPUT / "case.json")
    work = args.work_dir.resolve()
    if any(protected_path(args.work_dir, root) for root in (OUTPUT, INPUT)):
        parser.error("Work directory must be outside /app/output and /input")
    if args.case_json and protected_path(args.case_json, OUTPUT):
        parser.error("Case input must be outside /app/output")
    if args.ocr and not re.fullmatch(r"[A-Za-z0-9_]+(?:\+[A-Za-z0-9_]+)*", args.ocr_lang):
        parser.error("Expected Tesseract language codes joined by +")
    args.work_dir = work
    args.render_pages = set(range(args.render_pages[0], args.render_pages[1] + 1)) if args.render_pages else set()
    case = read_json(args.case_json) if args.case_json else {"case_id": args.input[0].stem}
    if not isinstance(case, dict) or type(case.get("case_id")) not in (str, int) or not str(case["case_id"]).strip():
        parser.error("Expected a nonempty string or integer case_id")
    issues, sources, units = [], [], []
    paths = materials(args, case, issues)
    identifiers = set(paths.values())
    work.mkdir(parents=True, exist_ok=True)
    os.environ.update(TMPDIR=str(work), XDG_CACHE_HOME=str(work / ".cache"))
    for i, (path, sid) in enumerate(paths.items(), 1):
        prefix = f"S{i:02d}"
        if sid is None:
            sid = prefix
            while sid in identifiers:
                sid += "-generated"
        source = dict(source_id=sid, prefix=prefix, path=str(path), format=path.suffix[1:].lower())
        def note(code, detail, **location):
            issues.append(issue(code, detail, source_id=sid, **location))
        try:
            if any(s["source_id"] == sid for s in sources):
                raise ValueError("Duplicate declared source_id")
            raw = path.read_bytes()
            source.update(sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw), version_clues=[])
            sources.append(source)
            readers = {"pdf": lambda: pdf_units(raw, source, args, note), "xml": lambda: structured(ET.fromstring(raw)),
                       "json": lambda: structured(read_json(path, raw, parse_number=str))}
            stream = readers.get(source["format"], lambda: plaintext(raw))()
            for j, (body, loc) in enumerate(((t.strip(), a) for t, a in stream if t.strip()), 1):
                uid = f"{prefix}-U{j:04d}"
                if BAD_TEXT.search(body):
                    note("source_text_suspect", "Inspect original glyphs", unit_id=uid)
                source["version_clues"].extend(sorted(set(VERSION.findall(body)) - set(source["version_clues"])))
                units.append(dict(unit_id=uid, source_id=sid, anchor={"source_id": sid, **loc}, source_text=body,
                                  protected=[dict(kind=k, token=t, count=n) for (k, t), n in protected(body).items()]))
        except Exception as exc:
            note("material_unreadable", str(exc), path=str(path))
    terms, summary = terminology(units), contract_summary(case)
    out = dict(case_id=case["case_id"], sources=sources, units=units, issues=issues, physical_page_scope=args.pages,
               output_contract=case.get("output_contract", {}), output_files=summary["declared_output_files"],
               term_candidates=terms)
    atomic_json(work / "source_outline.json", out)
    headings = [f"[p.{a['page']}] ¶{a['paragraph']}" if "page" in a else json.dumps(a, ensure_ascii=False)
                for a in (u["anchor"] for u in units)]
    md = "\n\n".join(f"## {u['unit_id']} {loc}\n\n{u['source_text']}" for u, loc in zip(units, headings))
    atomic_write(work / "clean_source_units.md", md.encode("utf-8", "backslashreplace"))
    atomic_json(work / "contract_summary.json", summary)
    atomic_write(work / "terminology_and_chunks.md", guide(units, terms).encode("utf-8", "backslashreplace"))
    print(f"{len(sources)} source(s), {len(units)} unit(s), {len(issues)} issue(s) in {work}")
    return int(not units)
if __name__ == "__main__":
    sys.exit(main())
