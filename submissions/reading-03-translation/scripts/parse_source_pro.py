#!/usr/bin/env python3
"""Index research sources and write an anchored reading copy."""
import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

sys.dont_write_bytecode = True
from verify_translation_pro import INDEX, INPUT, OUTPUT, READING, SUSPECT_GLYPH, WORK
from verify_translation_pro import atomic_text, fence_after, json_text, local_path, parse_json, under


SUFFIXES = {".pdf", ".md", ".txt", ".tex", ".json", ".xml"}
MATERIAL_KEYS = set("input inputs materials material documents document files artifacts input_artifacts "
                    "attachments sources assets pdf pdfs pdf_paths input_file input_files".split())
PATH_KEYS = ("path", "file", "local_path", "absolute_path", "relative_path", "filepath",
             "file_path", "mount_path", "pdf_path", "pdf_paths", "uri", "url", "filename")
CAPTION = re.compile(r"^(?:Fig(?:ure)?\.?|Table|图|表)\s*[A-Z]?\d+(?=\b|[a-z]|[.:：])", re.I)
COMMON_HEAD = re.compile(
    r"(?:\d+(?:\.\d+)*\.?\s+)?(?:abstract|introduction|background|(?:materials and )?methods?"
    r"|results?(?: and discussion)?|discussion|conclusions?|limitations?|references|appendix(?: [A-Z])?"
    r"|摘要|引言|背景|材料与方法|方法|结果|讨论|结论|参考文献|附录)[.:：]?", re.I)
NUMBERED_HEAD = re.compile(r"\d+(?:\.\d+)*\.?\s+[A-Z][A-Za-z &/\-]{2,68}$")
SENTENCE_END = re.compile(r"[.!?。？！:：;；][\s\"'’”）)\]]*$")
FOLIO = re.compile(r"(?:p(?:age)?\.?\s*)?\d+(?:\s*/\s*\d+)?$", re.I)
WRAP = re.compile(r"(?<![\w/\-\u2010])([a-z]{2,})([-\u00ad\u2010])\n([a-z]{2,})(?![\w/\-\u2010])")
WORD = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[-\u2010][A-Za-z0-9]+)*")
ACRONYM = re.compile(r"[（(]([A-Z][A-Z0-9-]{1,11})[)）]")
STOP = set("the a an as and or is are was were be been by at in for from to of on this that these those "
           "it its which with without we our they their may can not only has have using based et al".split())
PDF_DPI = 130
OCR_LIMIT = 1.65


def readable(path):
    if under(path, OUTPUT):
        raise ValueError("Source path is inside final output")
    return path.resolve()


def read_source(path):
    path = readable(path)
    if path.stat().st_nlink != 1:
        raise ValueError("Source has a hard-linked alias")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("Expected a regular, single-link source file")
        return stream.read()


def declarations(value):
    if isinstance(value, dict):
        if key := next((key for key in PATH_KEYS if key in value), None):
            refs = value[key] if isinstance(value[key], list) else [value[key]]
            for ref in refs:
                if isinstance(ref, str):
                    yield ref, value.get("source_id", value.get("id"))
        else:
            yield from declarations(list(value.values()))
    elif isinstance(value, list):
        for item in value:
            yield from declarations(item)
    elif isinstance(value, str) and (Path(value).suffix.lower() in SUFFIXES or value.startswith("file:")):
        yield value, None


def material_paths(args, case, issues):
    root = readable(args.case_json).parent if args.case_json else Path.cwd()
    listed = [(str(p.absolute()), None) for p in args.input] or list(
        declarations([case[k] for k in case if k in MATERIAL_KEYS or k in PATH_KEYS]))
    if not listed:
        skip = {INDEX, READING, "case.json", "task.md", "verify_report.json"}
        for parent, dirs, files in os.walk(root):
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and
                             not under(Path(parent, d), OUTPUT) and Path(parent, d).resolve() != args.work_dir)
            listed.extend((str(Path(parent, name)), None) for name in sorted(files)
                          if name not in skip and not name.startswith(".") and Path(name).suffix.lower() in SUFFIXES)
    paths = {}
    for ref, sid in listed:
        try:
            path = readable(root / local_path(ref))
            if path.suffix.lower() not in SUFFIXES or path in (args.work_dir / INDEX, args.work_dir / READING):
                raise ValueError("Expected a supported source file")
            paths.setdefault(path, sid if isinstance(sid, str) and sid.strip() else None)
        except (OSError, RuntimeError, ValueError) as exc:
            issues.append(dict(code="material_not_found", detail=str(exc), locator=ref))
    return paths


def heading(text):
    value = re.sub(r"\s+#+$", "", text).strip()
    tex = re.fullmatch(r"\\(?:sub)*section\*?\{(.+)\}", value)
    if tex:
        return tex[1]
    if marked := re.match(r"^ {0,3}#{1,6}\s+(.+)", value):
        return marked[1]
    if COMMON_HEAD.fullmatch(value) or NUMBERED_HEAD.fullmatch(value):
        return value
    return None


def paragraphs(raw):
    pending, start, fence = [], 0, None
    for i, line in enumerate(raw.decode("utf-8-sig").splitlines(), 1):
        title = heading(line) if not fence else None
        next_fence = fence_after(line, fence)
        if pending and not fence and (title or next_fence or not line.strip()):
            yield "\n".join(pending), dict(line_start=start, line_end=i - 1)
            pending = []
        if title:
            yield line, dict(line_start=i, line_end=i, kind="heading", section=title)
        elif line.strip() or fence:
            if not pending:
                start = i
            pending.append(line)
            if fence and not next_fence:
                yield "\n".join(pending), dict(line_start=start, line_end=i, kind="code")
                pending = []
        fence = next_fence
    if pending:
        yield "\n".join(pending), dict(line_start=start, line_end=i)


def xml_units(node, path=""):
    tag = node.tag.rsplit("}", 1)[-1]
    path = path or f"/{tag}[1]"
    loc = {"xml_path": path}
    if node.get("id"):
        loc["xml_id"] = node.get("id")
    if tag in {"p", "title", "article-title", "td", "th", "mixed-citation", "math", "disp-formula"} or not len(node):
        body = "".join(node.itertext())
        if tag in {"math", "disp-formula"} or any("formula" in c.tag or "math" in c.tag for c in node):
            body = ET.tostring(node, encoding="unicode").removesuffix(node.tail or "")
        if tag in {"title", "article-title"}:
            loc.update(kind="heading", section=body)
        yield body, loc
        return
    yield node.text or "", loc
    counts = Counter()
    for child in node:
        name = child.tag.rsplit("}", 1)[-1]
        counts[name] += 1
        yield from xml_units(child, f"{path}/{name}[{counts[name]}]")
        yield child.tail or "", loc


def json_units(value, pointer=""):
    if isinstance(value, (dict, list)):
        for key, child in value.items() if isinstance(value, dict) else enumerate(value):
            yield from json_units(child, pointer + "/" + str(key).replace("~", "~0").replace("/", "~1"))
    else:
        yield value if isinstance(value, str) else json_text(value).strip(), {"json_pointer": pointer}


@dataclass(eq=False)
class Line:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str
    block: object = None
    column: int = 0
    band: int = 0
    kind: str = "text"


def run_tool(raw, *command, timeout=4):
    run = subprocess.run(command, input=raw, capture_output=True, check=False, timeout=timeout)
    if run.returncode:
        raise ValueError(f"{command[0]}: {run.stderr.decode('utf-8', 'replace').strip()[:240]}")
    return run.stdout


def group_words(words, width, block):
    lines = []
    for x0, y0, x1, y1, text in sorted(words):
        if lines and x0 - lines[-1].x1 < max(10, width * .022):
            line = lines[-1]
            line.x1, line.y0, line.y1 = max(line.x1, x1), min(y0, line.y0), max(y1, line.y1)
            line.text += " " + text
        else:
            lines.append(Line(x0, y0, x1, y1, text, block))
    return lines


def poppler_layout(raw):
    dom = ET.fromstring(run_tool(raw, "pdftotext", "-enc", "UTF-8", "-bbox-layout", "-", "-"))
    pages = dom.findall(".//{*}page")
    if not pages:
        return []
    rotated = set()
    try:
        info = run_tool(raw, "pdfinfo", "-f", "1", "-l", str(len(pages)), "-", timeout=.5)
        rotated = {int(n) for n, deg in re.findall(rb"^Page\s+(\d+)\s+rot:\s+(\d+)", info, re.M)
                   if int(deg) % 180}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    result = []
    for i, page in enumerate(pages, 1):
        width, height = float(page.get("width")), float(page.get("height"))
        if i in rotated:
            width, height = height, width
        lines = []
        for n, block in enumerate(page.findall(".//{*}block")):
            for line in block.findall("{*}line"):
                words = [(*[float(w.get(k)) for k in ("xMin", "yMin", "xMax", "yMax")], w.text or "")
                         for w in line.findall("{*}word") if w.text and w.text.strip()]
                lines.extend(group_words(words, width, n))
        result.append((width, height, lines))
    return result


def fitz_layout(raw):
    import fitz

    pages = []
    with fitz.open(stream=raw, filetype="pdf") as doc:
        for page in doc:
            rows = defaultdict(list)
            for x0, y0, x1, y1, word, block, line, _ in page.get_text("words"):
                box = fitz.Rect(x0, y0, x1, y1) * page.rotation_matrix
                rows[block, line].append((*box, word))
            width = page.rect.width
            lines = [line for (block, _), row in rows.items() for line in group_words(row, width, block)]
            pages.append((width, page.rect.height, lines))
    return pages


def read_layout(raw):
    failures = []
    for name, extractor in (("poppler", poppler_layout), ("pymupdf", fitz_layout)):
        try:
            if pages := extractor(raw):
                return name, pages
        except (ImportError, OSError, RuntimeError, TypeError, ValueError, ET.ParseError, subprocess.TimeoutExpired) as exc:
            failures.append(f"{name}: {exc}")
    raise ValueError("PDF extraction failed: " + " / ".join(failures))


def classify(line, height):
    if (line.y1 < height * .11 or line.y0 > height * .89) and FOLIO.fullmatch(line.text):
        return "folio"
    if CAPTION.match(line.text):
        return "caption"
    return "heading" if heading(line.text) else "text"


def reading_order(lines, width):
    position = lambda line: (round(line.y0 / 2), line.x0, line.y0)
    body = sorted((line for line in lines if line.kind == "text"), key=lambda line: line.y0)
    best = (0, 0, 0)
    for fraction in range(12, 29):
        cut = fraction * width / 40
        gap = width * .012
        left = [line for line in body if line.x1 <= cut - gap]
        right = [line for line in body if line.x0 >= cut + gap]
        if min(len(left), len(right)) >= 2 and max(left[0].y0, right[0].y0) <= min(
                max(p.y1 for p in left), max(p.y1 for p in right)):
            best = max(best, (len(left) + len(right), -abs(cut - width / 2), cut))
    cut = best[-1]
    if not cut:
        return sorted(lines, key=position)
    spans = sorted((p for p in lines if p.x0 < cut < p.x1 or p.kind == "folio"), key=position)
    order = {line: (i, 3) for i, line in enumerate(spans)}
    for line in lines:
        if line not in order:
            line.column = 1 if line.x0 < cut else 2
            line.band = sum(position(p) <= position(line) for p in spans)
            order[line] = line.band, line.column
    return sorted(lines, key=lambda line: (*order[line], *position(line)))


def page_groups(lines, width, height):
    for line in lines:
        line.kind = classify(line, height)
    groups = []
    for line in reading_order(lines, width):
        prior = groups[-1][-1] if groups else None
        if (prior and line.kind == "text" and prior.kind in {"text", "caption"}
                and (line.column, line.band) == (prior.column, prior.band)
                and abs(line.x0 - prior.x0) <= max(2, width * .021)
                and -2 <= line.y0 - prior.y1 <= max(2, (prior.y1 - prior.y0) * .55)
                and (line.block == prior.block or not SENTENCE_END.search(prior.text))):
            groups[-1].append(line)
        else:
            groups.append([line])
    return groups


def character_count(lines):
    return sum(c.isprintable() and not c.isspace() for line in lines for c in SUSPECT_GLYPH.sub("", line.text))


def ocr_page(raw, number, args, deadline):
    def run(data, *command, limit):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("OCR time budget exhausted")
        return run_tool(data, *command, timeout=min(remaining, limit))

    if not hasattr(args, "languages"):
        langs = run(b"", "tesseract", "--list-langs", limit=.35).decode().splitlines()
        args.languages = set(langs[1:])
    choices = [l for l in ([args.ocr_lang] if args.ocr_lang else ["eng+chi_sim", "eng"])
               if set(l.split("+")) <= args.languages]
    if not choices:
        raise ValueError("Requested Tesseract language data unavailable")
    png = run(raw, "pdftoppm", "-f", str(number), "-l", str(number), "-r", str(PDF_DPI),
              "-gray", "-png", "-singlefile", "-", limit=.5)
    if not png.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("Renderer returned no PNG")
    for lang in choices:
        try:
            tsv = run(png, "tesseract", "stdin", "stdout", "-l", lang, "-c",
                      "tessedit_create_tsv=1", limit=1.2).decode("utf-8")
            if not tsv.startswith("level\tpage_num\t"):
                raise ValueError("Tesseract returned no word index")
            break
        except (ValueError, subprocess.TimeoutExpired):
            if lang == choices[-1]:
                raise
    scale = 72 / PDF_DPI
    words, low = defaultdict(list), 0
    for row in tsv.splitlines()[1:]:
        cols = row.split("\t", 11)
        if len(cols) == 12 and cols[0] == "5" and cols[-1].strip():
            x, y, w, h = map(int, cols[6:10])
            words[tuple(cols[2:5])].append(tuple(v * scale for v in (x, y, x + w, y + h)) + (cols[-1],))
            low += float(cols[10]) < 70 or bool(SUSPECT_GLYPH.search(cols[-1]))
    width, height = (int.from_bytes(png[i:i + 4], "big") * scale for i in (16, 20))
    return width, height, [line for block, row in words.items()
                           for line in group_words(row, width, block[:2])], lang, low


def continuation(left, right):
    return (left.kind == right.kind == "text" and len(left.text) >= 12
            and not SENTENCE_END.search(left.text) and not SUSPECT_GLYPH.search(left.text + right.text)
            and bool(re.match(r"[a-z]{2}|[\u3400-\u9fff]", right.text)))


def join_wraps(text, intact):
    def join(match):
        left, mark, right = match.groups()
        before = text.rfind("\n", 0, match.start()) + 1
        after = text.find("\n", match.end())
        context = text[before:after if after >= 0 else len(text)]
        if any(flag in context for flag in ("$", "\\", "://", "doi:", "\x60")):
            return match[0]
        combined, hyphenated = left + right, left + "-" + right
        suffix = re.fullmatch(r"(?:[as]?tions?|sions?|it(?:y|ies))", right)
        if mark == "\u00ad" or (suffix and combined in intact and hyphenated not in intact):
            return combined
        return match[0]

    return WRAP.sub(join, text)


def pdf_units(raw, source, args, note):
    backend, pages = read_layout(raw)
    first, last = args.pages or (1, len(pages))
    selected = range(first, min(last, len(pages)) + 1)
    source.update(backend=backend, total_pages=len(pages), scanned_pages=[], ocr_pages=[], parsed_pages=list(selected))
    if last > len(pages):
        note("page_out_of_range", f"PDF has {len(pages)} physical pages")
    units, previous = [], None
    deadline = None

    def connect(left, anchor, ref):
        left[1]["continues_to"], anchor["continues_from"] = ref, left[2]

    for number in selected:
        width, height, lines = pages[number - 1]
        count, lang = character_count(lines), None
        if count < 20:
            source["scanned_pages"].append(number)
            note("low_text_page", f"Native text contains {count} usable characters", page=number)
            if args.auto_ocr:
                try:
                    if deadline is None:
                        deadline = time.monotonic() + OCR_LIMIT
                    ow, oh, recovered, language, low = ocr_page(raw, number, args, deadline)
                    if character_count(recovered) > count:
                        width, height, lines, lang = ow, oh, recovered, language
                        source["ocr_pages"].append(number)
                        if low:
                            note("ocr_low_confidence", f"{low} suspect or low-confidence OCR words", page=number)
                    else:
                        note("ocr_no_gain", "OCR returned no additional usable text", page=number)
                except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                    note("ocr_unavailable", str(exc), page=number)
        edge, prior = None, None
        for paragraph, group in enumerate(page_groups(lines, width, height), 1):
            head, tail = group[0], group[-1]
            ref = f"{source['prefix']}-U{len(units) + 1:04d}"
            anchor = dict(page=number, paragraph=paragraph, kind=head.kind)
            anchor["bbox"] = [round(v, 2) for v in (min(p.x0 for p in group), min(p.y0 for p in group),
                                                   max(p.x1 for p in group), max(p.y1 for p in group))]
            if head.kind != "folio":
                if not edge and previous and head.y0 <= height * .35 and continuation(previous[0], head):
                    connect(previous, anchor, ref)
                edge = (tail, anchor, ref)
            if (prior and prior[0].column == 1 and head.column == 2 and prior[0].band == head.band
                    and head.y0 < prior[0].y0 and continuation(prior[0], head)):
                connect(prior, anchor, ref)
            if lang:
                anchor.update(extraction="ocr", ocr_language=lang)
            if head.kind == "heading":
                anchor["section"] = heading(head.text)
            units.append(("\n".join(line.text for line in group), anchor))
            prior = (tail, anchor, ref)
        previous = edge if edge and edge[0].y1 >= height * .65 else None
    intact = {m[0].lower().replace("\u2010", "-") for body, loc in units if loc["kind"] == "text" for m in WORD.finditer(body)}
    for body, anchor in units:
        clean = join_wraps(body, intact) if anchor["kind"] == "text" else body
        if body != clean:
            anchor["source_text_raw"] = body
        yield clean, anchor


def full_form(prefix, acronym):
    chars = acronym.lower().replace("-", "")
    tail = list(WORD.finditer(prefix))[-2 * len(chars):]
    if not tail or prefix[tail[-1].end():].strip():
        return None
    phrase = prefix[tail[0].start():].strip()
    end = len(phrase)
    for index in reversed(range(len(chars))):
        end = phrase.lower().rfind(chars[index], 0, end)
        while index == 0 and end > 0 and phrase[end - 1].isalnum():
            end = phrase.lower().rfind(chars[index], 0, end)
        if end < 0:
            return None
    return phrase[end:]


def candidates(units):
    counts, first, definitions = Counter(), {}, {}
    for unit, body in units:
        uid = unit["unit_id"]
        if unit["anchor"].get("kind") in {"code", "folio"}:
            continue
        for sentence in re.split(r"(?<=[.!?。！？])\s+", " ".join(body.split())):
            for match in ACRONYM.finditer(sentence):
                if form := full_form(sentence[:match.start()], match[1]):
                    definitions.setdefault(match[1], (uid, form))
            for word in WORD.findall(sentence):
                if word.lower() not in STOP and len(word) >= 4:
                    counts[word] += 1
                    first.setdefault(word, uid)
    ranking = sorted(counts.keys() | definitions.keys(), key=lambda k: (k not in definitions, -counts[k], k))
    for term in ranking[:32]:
        uid, form = definitions.get(term, ("—", "—"))
        yield term, counts[term], first.get(term, uid), uid, form


def reading_copy(units):
    lines = ["# 原文阅读副本", "", "## 术语候选", "",
             "| 词形 | 次数 | 首现单元 | 定义单元 | 候选全称 |",
             "| --- | ---: | --- | --- | --- |"]
    for row in candidates(units):
        lines.append("| " + " | ".join(str(cell).replace("|", r"\|") for cell in row) + " |")
    previous = None
    for unit, body in units:
        loc = unit["anchor"]
        prefix = unit["unit_id"].split("-")[0]
        group = (prefix, loc["section"])
        if group != previous:
            lines.extend(("", f"## {prefix} · {loc['section']}"))
            previous = group
        location = loc.get("xml_path") or loc.get("json_pointer") or "/"
        if "page" in loc:
            location = f"p.{loc['page']}"
        if "line_start" in loc:
            location = f"l.{loc['line_start']}–{loc['line_end']}"
        para = f" ¶{loc['paragraph']}" if "paragraph" in loc else ""
        lines += ["", f"### {unit['unit_id']} [{location} | {loc['section']}]{para}", ""]
        start = len(lines) + 1
        lines.extend(body.split("\n"))
        unit["work_lines"] = [start, len(lines)]
    return "\n".join(lines) + "\n"


def page_range(value):
    match = re.fullmatch(r"([1-9]\d*)(?:-([1-9]\d*))?", value)
    if match and int(match[1]) <= int(match[2] or match[1]):
        return int(match[1]), int(match[2] or match[1])
    raise argparse.ArgumentTypeError("Expected a physical page or inclusive range")


def collect(args, case):
    issues, sources, units = [], [], []
    paths = material_paths(args, case, issues)
    reserved = {sid for sid in paths.values() if sid}
    used = set()
    for index, (path, name) in enumerate(paths.items(), 1):
        prefix = f"S{index:02d}"
        sid = name or prefix
        while sid in used or not name and sid in reserved:
            sid += "-generated"
        used.add(sid)
        source = dict(source_id=sid, prefix=prefix, path=str(path), format=path.suffix[1:].lower())
        sources.append(source)

        def note(code, detail, **loc):
            issues.append(dict(code=code, detail=detail, source_id=sid, **loc))

        try:
            raw = read_source(path)
            source.update(sha256=hashlib.sha256(raw).hexdigest(), bytes=len(raw))
            readers = {".pdf": lambda: pdf_units(raw, source, args, note),
                       ".xml": lambda: xml_units(ET.fromstring(raw)),
                       ".json": lambda: json_units(parse_json(raw, number=str))}
            stream = readers.get(path.suffix.lower(), lambda: paragraphs(raw))()
            section = "文首"
            for ordinal, (body, loc) in enumerate(((t, a) for t, a in stream if t.strip()), 1):
                section = " ".join((loc.get("section") or section).split())
                uid = f"{prefix}-U{ordinal:04d}"
                extra = {k: loc.pop(k) for k in ("continues_from", "continues_to", "source_text_raw") if k in loc}
                units.append((dict(unit_id=uid, source_id=sid, anchor=dict(loc, section=section), **extra), body.strip()))
                if SUSPECT_GLYPH.search(body):
                    note("source_text_suspect", "Review original glyphs", unit_id=uid)
        except (OSError, RuntimeError, ValueError, ET.ParseError) as exc:
            note("material_unreadable", str(exc), path=str(path))
    return sources, units, issues


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case-json", type=Path)
    parser.add_argument("--input", "--material", type=Path, action="append", default=[])
    parser.add_argument("--work-dir", type=Path, default=WORK)
    parser.add_argument("--pages", type=page_range)
    ocr = parser.add_mutually_exclusive_group()
    ocr.add_argument("--auto-ocr", "--ocr", action="store_true", default=True)
    ocr.add_argument("--no-auto-ocr", dest="auto_ocr", action="store_false")
    parser.add_argument("--ocr-lang", help="Tesseract language codes joined by +")
    args = parser.parse_args()
    try:
        if any(under(args.work_dir, root) for root in (INPUT, OUTPUT)):
            raise ValueError("Work directory must be outside /input and /app/output")
        args.work_dir = args.work_dir.resolve()
        for name in (INDEX, READING):
            path = args.work_dir / name
            if path.is_symlink() or path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
                raise ValueError(f"Unsafe work file: {path}")
        if args.ocr_lang and not re.fullmatch(r"[A-Za-z0-9_]+(?:\+[A-Za-z0-9_]+)*", args.ocr_lang):
            raise ValueError("Expected Tesseract language codes joined by +")
        if not args.case_json and not args.input:
            args.case_json = INPUT / "case.json" if (INPUT / "case.json").is_file() else Path("case.json")
        case = parse_json(read_source(args.case_json)) if args.case_json else {"case_id": args.input[0].stem}
        if not isinstance(case, dict) or type(case.get("case_id")) not in (str, int) or not str(case["case_id"]).strip():
            raise ValueError("Expected a nonempty string or integer case_id")
        sources, units, issues = collect(args, case)
        copy = reading_copy(units)
        outline = dict(case_id=case["case_id"], output_contract=case.get("output_contract", {}),
                       sources=sources, units=[unit for unit, _ in units], issues=issues)
        args.work_dir.mkdir(parents=True, exist_ok=True)
        atomic_text(args.work_dir / READING, copy)
        atomic_text(args.work_dir / INDEX, json_text(outline))
        print(f"{len(sources)} sources, {len(units)} units, {len(issues)} issues in {args.work_dir}")
        return int(not units)
    except (OSError, RuntimeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
