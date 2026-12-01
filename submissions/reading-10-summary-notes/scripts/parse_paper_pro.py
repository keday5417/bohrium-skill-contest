#!/usr/bin/env python3
"""Prepare an anchored reading copy and outline from actual paper files."""
import argparse, base64
from collections import Counter, defaultdict
from dataclasses import dataclass
import hashlib
import json, os
from pathlib import Path
import re, stat
import subprocess
import sys, time
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET

CASE, TASK, WORK, OUT = map(Path, ("/input/case.json", "/input/task.md", "/app/work", "/app/output"))
SUFFIXES = {".pdf", ".md", ".txt", ".json", ".xml", ".tex"}
MATERIALS = set("material materials paper papers source sources document documents files attachments assets input_files input_artifacts artifacts pdf pdfs".split())
LOCATORS = "path local_path mount_path file_path filepath absolute_path relative_path pdf_path pdf_paths material_path input_path input_file file uri url".split()
CAPTION = re.compile(r"^(?:fig(?:ure)?\.?|table|图|表)\s*[A-Z]?\d+[\w.\-]*(?:\s|[:：.)]|$)", re.I)
COMMON = re.compile(r"abstract|introduction|background|related work|materials and methods|methods?|methodology|experiments?|evaluation|results?(?: and discussion)?|discussion|conclusions?|limitations|references|appendix(?: [A-Z])?|摘要|引言|背景|方法|实验|结果(?:与讨论)?|讨论|局限(?:性)?|结论|附录|参考文献", re.I)
NUMBERED = re.compile(r"^(\d{1,2}(?:\.\d{1,2})*|[IVX]+\.|[A-Z]\.)(?:[.)、])?\s+([^\d].{1,100})$")
CORRUPT = re.compile(r"[\ufffd\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]|\(cid\s*:\s*\d+\)", re.I)

def write_work(path, content):
    path = path.parent.resolve() / path.name
    if {OUT.resolve(), CASE.parent.resolve()}.intersection(path.parents):
        raise ValueError("Work directory must be separate from Harbor input and output")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError(f"Expected an independent regular work file: {path.name}")
        stream.truncate(0)
        stream.write(content)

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

def sources_for(case, root, explicit, excluded, issues):
    declared = [(str(Path(p).absolute()), None) for p in explicit] or list(locations(case)) or discover(root, excluded)
    found = {}
    for raw, sid in declared:
        try:
            uri = urlsplit(raw) if raw.startswith("file:") or "://" in raw else None
            if uri and (uri.scheme != "file" or uri.netloc not in ("", "localhost") or uri.query or uri.fragment):
                raise ValueError("Expected a local path or file URI")
            path = (root / (unquote(uri.path) if uri else raw)).resolve()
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

def poppler_pages(path):
    try:
        raw = run_tool("pdftotext", "-enc", "UTF-8", "-bbox-layout", str(path), "-")
        pages = ET.fromstring(raw).findall(".//{*}page")
        for page in pages:
            width, height = float(page.attrib["width"]), float(page.attrib["height"])
            lines = [[(*map(float, (w.get(k) for k in ("xMin", "yMin", "xMax", "yMax"))), w.text or "")
                      for w in line.findall("{*}word")] for line in page.findall(".//{*}line")]
            yield width, height, [b for line in lines for b in line_runs(line, width)], []
    except (ET.ParseError, ValueError, TypeError):
        pages = []
    if pages:
        return
    raw = run_tool("pdftotext", "-enc", "UTF-8", "-layout", str(path), "-").decode("utf-8")
    for page in raw.removesuffix("\f").split("\f"):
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

def pdf_content(path, record, warn, selected, ocr, lang, deadline):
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
    record.update(scanned_pages=[], ocr_pages=[], parsed_pages=[p for p in range(1, len(layouts) + 1) if not selected or p in selected])
    for page, (width, height, boxes, tables) in enumerate(layouts, 1):
        if selected and page not in selected:
            continue
        boxes = [b for b in boxes if not (counts[furniture(b)] >= 2 and (b.y0 < height * .06 or b.y1 > height * .95))]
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

def text_content(path):
    suffix = path.suffix.lower()
    if suffix == ".xml":
        node = ET.parse(path).getroot()
        def walk(element, pointer, depth):
            tag = element.tag.split("}")[-1]
            anchor = {"xml_path": pointer, "xml_id": element.get("id") or element.get("{http://www.w3.org/XML/1998/namespace}id")}
            if tag in {"title", "article-title", "p", "caption", "td", "th", "disp-formula"} or not len(element):
                yield " ".join("".join(element.itertext()).split()), anchor, depth if tag == "title" else 0
            else:
                counts = Counter()
                for child in element:
                    name = child.tag.split("}")[-1]
                    counts[name] += 1
                    yield from walk(child, f"{pointer}/{name}[{counts[name]}]", depth + int(name == "sec"))
        yield from walk(node, "/" + node.tag.split("}")[-1] + "[1]", 0)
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
    else:
        fence = ""
        for line, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
            text, anchor = raw.strip(), {"line": line}
            mark = re.match(r"^(`{3,}|~{3,})(.*)$", text) if suffix == ".md" else None
            heading = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", text) if suffix == ".md" and not fence else None
            tex = re.match(r"^\\(part|chapter|section|subsection|subsubsection)\*?\{(.+)\}", text) if suffix == ".tex" else None
            if heading:
                yield heading[2], anchor, len(heading[1])
            elif tex:
                yield tex[2], anchor, ("part", "chapter", "section", "subsection", "subsubsection").index(tex[1]) + 1
            else:
                yield raw, anchor, heading_level(text) if suffix == ".txt" else 0
            if mark and (not fence or mark[1].startswith(fence) and not mark[2].strip()):
                fence = "" if fence else mark[1]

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
        case = json.loads(case_path.read_text(encoding="utf-8-sig")) if case_path else {}
        if not isinstance(case, dict):
            raise ValueError("Expected case.json to contain an object")
        root = case_path.resolve().parent if case_path else Path.cwd()
        work = args.work_dir.resolve()
        issues, records, markdown = [], [], ["# Paper reading copy"]
        excluded = {p.resolve() for p in (case_path, root / TASK.name, OUT, work / "clean_paper.md", work / "paper_outline.json") if p}
        paths = sources_for(case, root, args.input, excluded, issues)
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
            records.append(dict(source_id=sid, path=str(path), sections=[], captions=[]))
            record = records[-1]
            def warn(code, detail, **fields):
                issues.append(dict(code=code, detail=detail, source_id=sid, **fields))
            try:
                data = path.read_bytes()
                record.update(sha256=hashlib.sha256(data).hexdigest(), bytes=len(data), format=path.suffix.lower()[1:])
                entries = (list(pdf_content(path, record, warn, selected, args.ocr, args.ocr_lang, deadline))
                           if record["format"] == "pdf" else list(text_content(path)))
                record["readable"] = any(text.strip() for text, _, _ in entries)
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
                    if record["format"] == "md":
                        markdown.append("#" * level + " " + text if level else text)
                    elif text.strip():
                        loc = (f"p.{page} ¶{anchor['paragraph']}" if page else f"L{anchor['line']}" if "line" in anchor
                               else anchor.get("json_pointer", anchor.get("xml_id") or anchor.get("xml_path")) or "/")
                        markdown.append(f"\n[{sid} {loc}]\n\n" + ("#" * min(6, level + 3) + " " if level else "") + text)
            except (OSError, ValueError, ET.ParseError, RecursionError, subprocess.SubprocessError) as exc:
                warn("READ_FAILED", str(exc))
        issues = issues or ([] if records else [dict(code="MATERIAL_NOT_FOUND", detail="No supported paper material found")])
        write_work(work / "clean_paper.md", "\n".join(markdown) + "\n")
        outline = dict(case_id=case.get("case_id"), case_path=str(case_path.resolve()) if case_path else None,
                       sources=records, issues=issues)
        write_work(work / "paper_outline.json", json.dumps(outline, ensure_ascii=False, indent=2) + "\n")
        return int(not any(r.get("readable") for r in records))
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        print(exc, file=sys.stderr)
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
