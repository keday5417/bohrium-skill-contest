"""Read local materials into evidence-bearing paragraph candidates."""
import re
import shutil
from statistics import median
import subprocess
import time

from pdf_engines import Line, extract_native, garbled_ratio, group_rows, recover_pages, union
from pdf_layout import attach_labels, caption_match, known_vocabulary, lines_text, native_order, remove_margins
from translation_contract import issue, read_json
from translation_integrity import character_problems, fence_scan, fence_transition
from translation_tokens import infer_language

ABSTRACT = re.compile(r"^(?:abstract|摘要|内容摘要)\s*(?:[:：.—-]\s*)?$", re.I)
ABSTRACT_INLINE = re.compile(r"^(?:abstract|摘要|内容摘要)\s*[:：.—–-]\s*(\S.*)$", re.I)
REF_HEADING = re.compile(r"^(?:references|bibliography|参考文献|引用文献)\s*[:：]?$", re.I)
REF_HEAD = re.compile(r"^(?:\[\d{1,4}\]|\d{1,3}[.)]?\s+(?=[A-Z\u3400-\u9fff]))")
KNOWN_HEADING = re.compile(
    r"^(?:introduction|background|related work|methods?(?: and materials)?|materials and methods|"
    r"results?(?: and discussion)?|experiments?|discussion|conclusions?|limitations|"
    r"acknowledg(?:e)?ments?|appendix(?:\s+[A-Z])?|引言|简介|背景|相关工作|研究方法|"
    r"材料与方法|方法|实验|结果|结果与讨论|讨论|结论|局限性|致谢|附录)\s*[:：]?$", re.I
)
NUMBERED = re.compile(r"^(?:(?:\d{1,2}(?:\.\d{1,2}){0,5}\.?|[IVX]{1,6}\.)\s+|[一二三四五六七八九十]+[、.]\s*)")
METADATA = re.compile(r"^(?:(?:\d{4}\s+)?ACM Subject Classification|Keywords(?: and phrases)?|"
                      r"Digital Object Identifier|Related Version|Supplementary Material|©|关键词)", re.I)
AUTHOR_LINE = re.compile(r"^(?:[A-Z][a-z]+(?:[ -][A-Z][a-z]+){1,5})(?:\s*[#†‡]|$)")
AFFILIATION = re.compile(r"\b(?:University|Department|Institute|Laboratory|School|Centre|Center)\b")
EQUATION_LINE = re.compile(r"^(?:\$\$.+|\\\[.+|\\begin\{(?:equation|align|gather)\*?\}|"
                           r"(?:[A-Za-zα-ωΑ-Ω](?:\w{0,12}|\([^)]{1,20}\)))\s*[=≠≤≥≈<>]\s*\S)")
FINAL_SENTENCE = re.compile(r"""[.!?。！？:：;；][\])”’"』」）]*(?:\s*\[\d+(?:[,;\- ]\d+)*\])?$""")
LEGACY_MEDIA = re.compile(r"^[!]?\[[^\]]*\]\((?:[^)]*\.(?:png|gif|jpg|jpeg|svg|webp|pdf))\)$", re.I)
TABLE_SEPARATOR = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?\s*$")

KIND_ALIASES = {
    "paragraph": "paragraph", "body": "paragraph", "title": "title", "heading": "heading",
    "section": "heading", "abstract": "abstract", "caption": "caption",
    "figure_caption": "caption", "table_caption": "caption", "table_header": "table_header",
    "table_head": "table_header", "table_row": "table_row", "formula": "formula",
    "equation": "formula", "reference": "reference", "bibliography": "reference",
    "metadata": "metadata", "footnote": "footnote", "code": "code",
}
RATIONALE_KINDS = {"title", "abstract", "caption", "table_header", "formula", "reference"}


def sentence_parts(text, kind):
    if kind in {"formula", "table_header", "table_row", "reference", "heading", "title"}:
        return [text]
    boundaries = re.compile(r"[。！？]+[”’」』）]?|[.!?]+[”’\"\])]*(?=\s+|$)")
    parts, start = [], 0
    for match in boundaries.finditer(text):
        left = text[start:match.end()]
        if re.search(r"(?:\bet al|e\.g|i\.e|\b(?:Fig|Eq|Sec|Dr|No|cf|pp)|\b[A-Z])\.$",
                     left, re.I):
            continue
        if left.strip():
            parts.append(left.strip())
        start = match.end()
    if text[start:].strip():
        parts.append(text[start:].strip())
    return parts or [text]


def looks_heading(text, font_heading=False):
    shortened = NUMBERED.sub("", text).strip()
    if KNOWN_HEADING.fullmatch(shortened) or REF_HEADING.fullmatch(shortened) or ABSTRACT.fullmatch(shortened):
        return True
    return (bool(shortened) and len(shortened) <= 100 and len(shortened.split()) < 12
            and not re.search(r"[.!?。！？,，;；]$", shortened)
            and (font_heading or shortened != text and len(shortened.split()) > 1
                 and not re.search(r"\b(?:is|are|was|were|will|can|should)\b", shortened)))


def classify(text, section, font_heading=False):
    if LEGACY_MEDIA.fullmatch(text):
        return "image"
    if METADATA.match(text):
        return "metadata"
    if caption_match(text):
        return "caption"
    if EQUATION_LINE.match(text):
        return "formula"
    in_references = REF_HEADING.fullmatch(NUMBERED.sub("", section))
    if in_references and REF_HEAD.match(text):
        return "reference"
    if looks_heading(text, font_heading):
        return "heading"
    if in_references:
        return "reference"
    if ABSTRACT.fullmatch(section):
        return "abstract"
    return "paragraph"


def record(text, kind, section, confidence=1.0, **kw):
    text = text.strip()
    rationale = kind in RATIONALE_KINDS or bool(
        re.search(r"\b(?:no|not|only|may|suggests?)\b|[不未仅]|\d", text, re.I))
    return {"kind": kind, "section": section, "source_text": text,
            "cross_page_merged": False, "translation_rationale_needed": rationale,
            "extraction_confidence": round(confidence, 3), **kw}


def start_section(text):
    if ABSTRACT.fullmatch(text):
        return "Abstract"
    return text.strip().rstrip(":：")


def text_records(text):
    pending, fenced, active = [], [], None
    for line in text.splitlines():
        updated = fence_transition(line, active)
        if updated and not active:
            yield from prose_records("\n".join(pending))
            pending.clear()
        if active or updated:
            fenced.append(line)
            if not updated:
                yield "\n".join(fenced), "code"
                fenced.clear()
        else:
            pending.append(line)
        active = updated
    if fenced:
        yield "\n".join(fenced), "code"
    yield from prose_records("\n".join(pending))


def prose_records(text):
    for block in re.split(r'\n[ \t]*\n', text):
        if not block.strip():
            continue
        pending, math = [], None
        table = False
        for line in block.splitlines():
            line = line.strip()
            if not line:
                continue
            if math:
                pending.append(line)
                if math in line:
                    yield "\n".join(pending), "formula"
                    pending, math = [], None
                continue
            opening = re.match(r"^\$\$|^\\\[|^\\begin\{(equation\*?|align\*?|gather\*?)\}", line)
            if opening:
                if pending:
                    yield " ".join(pending), None
                end = {"$$": "$$", r"\[": r"\]"}.get(opening[0]) if not opening[1] else r"\end{" + opening[1] + "}"
                if end in line[opening.end():]:
                    yield line, "formula"
                    pending = []
                else:
                    pending, math = [line], end
                continue
            heading = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", line)
            table_line = line.count("|") >= 2 and (line.startswith("|") or line.endswith("|"))
            special = heading or table_line or TABLE_SEPARATOR.fullmatch(line) or LEGACY_MEDIA.fullmatch(line)
            if special and pending:
                yield " ".join(pending), None
                pending = []
            if heading:
                yield heading[2], "top_heading" if len(heading[1]) == 1 else "heading"
            elif TABLE_SEPARATOR.fullmatch(line):
                table = True
            elif table_line:
                yield line, "table_row" if table else "table_header"
                table = True
            elif LEGACY_MEDIA.fullmatch(line):
                yield line, "image"
            elif ABSTRACT.fullmatch(line) or REF_HEADING.fullmatch(line) or KNOWN_HEADING.fullmatch(line):
                if pending:
                    yield " ".join(pending), None
                    pending = []
                yield line, "heading"
            elif line.startswith("[") and REF_HEAD.match(line):
                if pending:
                    yield " ".join(pending), None
                pending = [line]
            else:
                pending.append(line)
        if pending:
            yield ("\n" if math else " ").join(pending), "unclosed_formula" if math else None


def plain_units(records):
    units, problems = [], []
    section = "Front matter"
    records = list(records)
    if (len(records) > 1 and records[0][1] is None and len(records[0][0]) <= 220
            and not FINAL_SENTENCE.search(records[0][0]) and
            (ABSTRACT.fullmatch(records[1][0]) or ABSTRACT_INLINE.fullmatch(records[1][0]))):
        records[0] = (records[0][0], "title")
    for text, forced in records:
        abstract = ABSTRACT_INLINE.fullmatch(text) if not forced else None
        if abstract:
            section = "Abstract"
            header = text[:abstract.start(1)].rstrip(":：.—–- ")
            units.append(record(header, "heading", section))
            text, forced = abstract[1], "abstract"
        kind = forced or classify(text, section)
        if kind == "top_heading":
            kind = "title" if not units and not looks_heading(text) else "heading"
        if kind in {"image", "unclosed_formula"}:
            problems.append(issue("IMAGE_TEXT_UNAVAILABLE" if kind == "image" else "FORMULA_TRUNCATED",
                                  text[:300], section=section, blocking=True))
            if kind == "image":
                continue
            kind = "formula"
        if kind == "heading":
            section = start_section(text)
        elif kind == "abstract":
            section = "Abstract"
        units.append(record(text, kind, section))
    return units, problems


def json_records(data):
    """Accept actual text records and avoid translating metadata keys/opaque IDs."""
    if isinstance(data, str) and data.strip():
        yield from text_records(data)
    elif isinstance(data, list):
        for item in data:
            yield from json_records(item)
    elif isinstance(data, dict):
        text = next((data[key] for key in ("source_text", "text", "markdown")
                     if isinstance(data.get(key), str) and data[key].strip()), None)
        if text:
            kind = data.get("kind")
            yield text, KIND_ALIASES.get(kind) if isinstance(kind, str) else None
            return
        for key in ("title", "abstract", "body", "content", "paragraphs", "sections", "units",
                    "translation_units", "documents", "captions", "table_headers", "formulas", "references"):
            value = data.get(key)
            kinds = {"captions": "caption", "table_headers": "table_header", "formulas": "formula",
                     "references": "reference"}
            if key in {"title", "abstract"} and isinstance(value, str) and value.strip():
                yield value, key
            elif value:
                if key in kinds and isinstance(value, list):
                    for item in value:
                        if isinstance(item, str) and item.strip():
                            yield item, kinds[key]
                        else:
                            yield from json_records(item)
                else:
                    if key == "sections" and isinstance(value, list):
                        for item in value:
                            if isinstance(item, dict) and isinstance(item.get("heading"), str) and item["heading"].strip():
                                yield item["heading"], "heading"
                            yield from json_records(item)
                    else:
                        yield from json_records(value)


def positional_table_headers(body):
    """Recover a narrow case of text-layer table headers near a visible caption."""
    captions = [line for line in body if line.box and
                (match := caption_match(line.text)) and match[0] == "table"]
    recovered, used = [], set()
    for index, caption in enumerate(captions):
        nearby = [line for line in body if line.box and caption.box[3] + 4 <= line.box[1] <= caption.box[3] + 110
                  and line.block != caption.block and len(line.text) <= 55 and not caption_match(line.text)]
        rows = group_rows(nearby, lambda line: line.box, 3)
        for row_index, (header, data) in enumerate(zip(rows, rows[1:])):
            if len(header) < 2 or any(id(line) in used for line in header):
                continue
            if data[0].box[1] - header[0].box[1] > 28:
                continue
            if any(re.match(r"^\s*[-+−]?\d", line.text) for line in header):
                continue
            second_header = []
            if not any(re.match(r"^\s*[-+−]?\d", line.text) for line in data):
                if row_index + 2 >= len(rows) or len(data) < 2:
                    continue
                second_header, data = data, rows[row_index + 2]
            numeric = [line for line in data if re.match(r"^\s*[-+−]?\d", line.text)]
            if len(numeric) < 2 or data[0].box[1] - header[0].box[1] > 42:
                continue
            if not any(line.box[0] - 16 <= value.box[0] <= line.box[2] + 22
                       for line in header + second_header for value in numeric):
                continue
            for level, cells in enumerate((header, second_header)):
                if not cells:
                    continue
                used.update(map(id, cells))
                recovered.append(Line(" | ".join(line.text for line in cells),
                                      union(line.box for line in cells), f"positional:{index}:{level}",
                                      min(line.size for line in cells), confidence=0.70))
            break
    return [line for line in body if id(line) not in used], recovered


def page_groups(page, body):
    body = attach_labels(body)
    tables = page.native_tables
    markers = []
    if not tables:
        body, markers = positional_table_headers(body)
    for idx, table in enumerate(tables):
        box = table["bbox"]
        body = [line for line in body if not line.box or not (
            box[0] - 3 <= (line.box[0] + line.box[2]) / 2 <= box[2] + 3
            and box[1] - 3 <= (line.box[1] + line.box[3]) / 2 <= box[3] + 3)]
        for row, cells in enumerate(table["rows"]):
            text = " | ".join((cell or "").replace("\n", " ") for cell in cells)
            boxes = table["cell_boxes"]
            row_box = union(boxes[row]) if row < len(boxes) else None
            if text.strip(" |"):
                markers.append(Line(text, row_box or box, f"table:{idx}:{row}", 9, confidence=0.82))
    ordered, zones = native_order(page, body + markers)
    if not ordered:
        return [], len(zones)
    line_height = median([line.box[3] - line.box[1] for line, _, _ in ordered if line.box
                          and 4 <= line.box[3] - line.box[1] <= 20] or [9])
    baselines = {}
    for line, column, zone in ordered:
        if line.box:
            baselines[(column, zone)] = min(baselines.get((column, zone), line.box[0]), line.box[0])
    groups = []
    for line, column, zone in ordered:
        font_heading = (line.size >= line_height * 1.24
                        and bool(re.search(r"\b(?:bold|cmbx|lmbx|semibold)\b",
                                           " ".join(span.get("font", "") for span in line.spans), re.I)))
        table_kind = None
        if line.block.startswith("positional:") or line.block.startswith("table:") and line.block.endswith(":0"):
            table_kind = "table_header"
        elif line.block.startswith("table:"):
            table_kind = "table_row"
        standalone = table_kind or classify(line.text, "", font_heading)
        standalone = standalone if standalone != "paragraph" else None
        if (page.number == 1 and standalone == "heading" and font_heading
                and not looks_heading(line.text) and (not groups or len(groups) == 1)
                and line.block == ordered[0][0].block):
            standalone = None
        base = baselines.get((column, zone), 0)
        if (page.height and line.box and line.box[1] >= page.height * 0.84 and line.size <= line_height * 0.94
                and re.match(r"^(?:\d{1,3}|[*†‡])\s+\D", line.text)):
            standalone = "footnote"
        if not groups:
            groups.append(([line], column, zone, standalone))
            continue
        prior_lines, prior_column, prior_zone, prior_kind = groups[-1]
        prior = prior_lines[-1]
        previous_bounds, bounds = prior.box, line.box
        if not previous_bounds or not bounds:
            split = prior.block != line.block
        else:
            gap = bounds[1] - previous_bounds[3]
            indented = (bounds[0] - previous_bounds[0] > max(7, line_height * .8)
                        and bounds[0] - base > max(7, line_height * .8))
            next_line = line.block == prior.block
            # Captions and footnotes may wrap in the same native block.
            split = (gap > max(8, line_height * 1.2) or
                     indented and bool(FINAL_SENTENCE.search(prior.text)) or
                     not next_line and (bool(FINAL_SENTENCE.search(prior.text)) or
                                        gap > line_height * 0.77 or indented))
        kind_break = standalone is not None or prior_kind in {"heading", "formula", "table_header", "table_row"}
        if prior_kind in {"caption", "footnote", "metadata"} and prior.block != line.block:
            kind_break = True
        if split or kind_break or (column, zone) != (prior_column, prior_zone):
            groups.append(([line], column, zone, standalone))
        else:
            prior_lines.append(line)
    return groups, sum(bool(zone["gutters"]) for zone in zones)


def continuation(previous, current):
    if previous["kind"] not in {"paragraph", "abstract"} or current["kind"] != previous["kind"]:
        return False
    if previous["section"] != current["section"] or FINAL_SENTENCE.search(previous["source_text"]):
        return False
    return bool(re.match(r"^[a-z\u3400-\u9fff]", current["source_text"])
                or previous["source_text"].endswith(("-", "\u00ad")))


def merge_units(previous, current, known):
    joined, notes = lines_text([Line(previous["source_text"], None, ""),
                                Line(current["source_text"], None, "")], known)
    previous["source_text"] = joined
    last_page = previous.get("page_end", previous["page"])
    previous["page_end"] = current.get("page_end", current["page"])
    previous["physical_anchors"].extend(current["physical_anchors"])
    previous["cross_page_merged"] = previous["page"] != previous["page_end"]
    previous["cross_column_merged"] = (last_page == current["page"] and previous["column"] != current["column"]
                                        or previous.get("cross_column_merged", False))
    previous["extraction_confidence"] = min(previous["extraction_confidence"],
                                            current["extraction_confidence"])
    previous["translation_rationale_needed"] |= current["translation_rationale_needed"]
    if notes or current.get("normalizations"):
        previous.setdefault("normalizations", []).extend(notes + current.get("normalizations", []))


def pdf_group_text(lines, known):
    joined = []
    notes = []
    for line in lines:
        if joined and re.search(r"https?://\S+[-/]$", joined[-1].text) and re.match(r"^[\w/%]", line.text):
            prior = joined.pop()
            joined.append(Line(prior.text + line.text, union([prior.box, line.box]), prior.block))
            notes.append({"kind": "line_wrapped_url", "raw": prior.text + "\n" + line.text,
                          "text": prior.text + line.text, "confidence": 0.85})
        else:
            joined.append(line)
    text, hyphens = lines_text(joined, known)
    return text, notes + hyphens


def raster_pages(path, remaining):
    engine = shutil.which("pdfimages")
    if not engine:
        return set()
    try:
        output = subprocess.run([engine, "-list", str(path)], capture_output=True,
                                check=True, timeout=remaining(15)).stdout.decode(errors="replace")
    except (OSError, subprocess.SubprocessError):
        return set()
    return {int(match[1]) for line in output.splitlines()
            if (match := re.match(r"^\s*(\d+)\s+\d+\s+image\s+(\d+)\s+(\d+)", line))
            and min(int(match[2]), int(match[3])) >= 36}


def pdf_units(path, source, work, args):
    deadline = time.monotonic() + args.extract_seconds

    def remaining(cap=None):
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise subprocess.TimeoutExpired("PDF extraction", args.extract_seconds)
        return min(seconds, cap) if cap else seconds

    pages, diagnostics = extract_native(path, remaining, lambda _: False, lambda *_: None)
    page_count = len(pages)
    start, end = args.pages or (1, page_count)
    problems = []
    if end > page_count:
        problems.append(issue("PAGE_SCOPE_OUT_OF_RANGE", "Requested pages exceed the physical PDF",
                              page_count=page_count, requested=[start, end], blocking=True))
    selected = pages[start-1:end]
    selected = recover_pages(path, selected, work, remaining, args.ocr_lang)
    pages[start-1:end] = selected
    known = known_vocabulary(pages)
    margin, bodies = remove_margins(pages, source["source_id"])
    images = raster_pages(path, remaining)
    source.update(page_count=page_count, diagnostics=diagnostics, pages=[],
                  removed_margin_count=sum(start <= item["page"] <= end for item in margin))
    units, section = [], "Front matter"
    for page in pages[:start-1]:
        for lines, _, _, forced in page_groups(page, bodies[page.number])[0]:
            if forced == "heading":
                section = start_section(lines[0].text)
    for page in selected:
        page_text = "\n".join(line.text for line in page.lines)
        problems.extend({**problem, "page": page.number, "blocking": True}
                        for problem in character_problems(page_text))
        if page.method in {"fitz", "pdfplumber"} and page.number and not page.native_tables:
            # Native grid extraction runs only where a table caption is visible.
            try:
                if any((match := caption_match(line.text)) and match[0] == "table" for line in bodies[page.number]):
                    if page.method == "fitz":
                        import fitz
                        from pdf_engines import fitz_page
                        with fitz.open(str(path)) as doc:
                            page.native_tables = fitz_page(fitz, doc[page.number-1], page.number,
                                                           lambda _: True, []).native_tables
                    else:
                        import pdfplumber
                        from pdf_engines import plumber_page
                        with pdfplumber.open(str(path)) as doc:
                            page.native_tables = plumber_page(doc.pages[page.number-1], page.number,
                                                              lambda _: True).native_tables
            except (OSError, ValueError, RuntimeError, AttributeError) as exc:
                page.flags.append(issue("TABLE_GRID_UNAVAILABLE", str(exc)[:200]))
        groups, columns = page_groups(page, bodies[page.number])
        source["pages"].append({"page": page.number, "extraction_method": page.method,
                                "column_zones": columns, "flags": page.flags,
                                "raster_images_detected": bool(page.images or page.number in images)})
        if not groups:
            problems.append(issue("PAGE_TEXT_UNAVAILABLE", "No recoverable page text", page=page.number,
                                  blocking=True))
            continue
        if page.method == "tesseract_ocr":
            problems.append(issue("OCR_REVIEW_REQUIRED", "Review recovered text against the page image",
                                  page=page.number, blocking=True))
        elif any(flag["code"] in {"HIGH_GARBLED_RATIO", "NO_COORDINATES", "LOW_TEXT_LAYER"}
                 for flag in page.flags):
            problems.append(issue("PAGE_EXTRACTION_REVIEW", "Verify glyphs and reading order against PDF",
                                  page=page.number, blocking=True))
        if page.images or page.number in images:
            problems.append(issue("RASTER_CONTENT_REVIEW", "Inspect images for in-scope formulas, tables or text",
                                  page=page.number, blocking=False))
        if any(kind == "caption" and any(caption_match(line.text) and caption_match(line.text)[0] == "table"
                                         for line in lines)
               for lines, _, _, kind in groups) and not page.native_tables:
            problems.append(issue("TABLE_GRID_REVIEW", "Table caption found; verify headers and cell order",
                                  page=page.number, blocking=False))
        for group_index, (lines, column, _, forced) in enumerate(groups):
            if page.number != 1 and group_index == 0 and lines[0].box and page.height and (
                lines[0].box[3] < page.height * .103 and
                not forced and len(lines[0].text.split()) <= 12 and not FINAL_SENTENCE.search(lines[0].text)
                and any(marker["page"] == page.number and marker["kind"] == "page_label" for marker in margin)
            ):
                source["removed_margin_count"] += len(lines)
                continue
            text, notes = pdf_group_text(lines, known)
            abstract = ABSTRACT_INLINE.match(text) if not forced else None
            if abstract:
                section, text, forced = "Abstract", abstract[1], "abstract"
            kind = forced or classify(text, section)
            if (kind == "heading" and REF_HEADING.fullmatch(NUMBERED.sub("", section))
                    and REF_HEAD.match(text) and not KNOWN_HEADING.fullmatch(NUMBERED.sub("", text))):
                kind = "reference"
            if page.number == 1 and group_index == 0 and section == "Front matter" and kind == "paragraph":
                sizes = [line.size for line in page.lines if line.size > 0]
                if sizes and lines[0].size >= median(sizes) * 1.28 and len(text) <= 230:
                    kind = "title"
            if kind == "heading":
                section = start_section(text)
            if kind == "paragraph" and section == "Front matter":
                if (page.number == 1 and column == "full" and len(text) <= 130 and
                    any(unit["kind"] == "title" for unit in units) and
                    (AUTHOR_LINE.match(text) or AFFILIATION.search(text) or re.search(r"\S+@\S+\.\S+", text))):
                    kind = "metadata"
                else:
                    section = "Body"
            if kind == "metadata" and section == "Abstract":
                anchor_section = "Front matter"
            else:
                anchor_section = section
            confidence = min(line.confidence for line in lines)
            if page.method == "tesseract_ocr":
                confidence = min(confidence, 0.65)
            if garbled_ratio(text) > 0.08:
                confidence = min(confidence, 0.45)
            box = union(line.box for line in lines)
            anchor = {"page": page.number, "column": column, "bbox": [round(value, 2) for value in box] if box else None}
            unit = record(text, kind, anchor_section, confidence, page=page.number, column=column,
                          extraction_method=page.method, physical_anchors=[anchor],
                          **({"printed_page": page.label} if page.label else {}),
                          **({"normalizations": notes} if notes else {}))
            prev_index = next((i for i in range(len(units) - 1, -1, -1)
                               if units[i]["kind"] != "footnote"), None)
            if prev_index is not None:
                previous = units[prev_index]
                prior_page = previous.get("page_end", previous["page"])
                boundary = (prior_page == page.number - 1 or
                            prior_page == page.number and previous["column"] == "left" and column == "right")
                if boundary and continuation(previous, unit):
                    merge_units(previous, unit, known)
                    continue
            units.append(unit)
    if selected and end < page_count:
        tail = next((unit for unit in reversed(units) if unit["kind"] in {"paragraph", "abstract"}), None)
        if tail and tail.get("page_end", tail["page"]) == end and not FINAL_SENTENCE.search(tail["source_text"]):
            tail["source_fragment"] = "continues_outside_selected_pages"
    return units, problems


def read_material(path, source, work, args):
    if path.suffix.lower() == ".pdf":
        return pdf_units(path, source, work, args)
    if path.suffix.lower() == ".json":
        units, problems = plain_units(json_records(read_json(path)))
        texts = (unit["source_text"] for unit in units)
    else:
        text = path.read_text(encoding="utf-8-sig")
        units, problems = plain_units(text_records(text))
        texts = [text]
    for text in texts:
        problems.extend({**problem, "blocking": True} for problem in character_problems(text))
        _, opening = fence_scan(text)
        if opening is not None:
            problems.append(issue("MARKDOWN_FENCE_UNCLOSED", "Source code block has no closing fence",
                                  line=opening, blocking=True))
    return units, problems


def finalize_units(units, source_id, preferred_language):
    for index, unit in enumerate(units, 1):
        inferred = infer_language(unit["source_text"])
        unit.update(unit_id=f"{source_id}:u{index:04d}", source_id=source_id,
                    paragraph_index=index, source_lang=inferred if inferred != "und" else preferred_language,
                    source_sentences=sentence_parts(unit["source_text"], unit["kind"]))
    return units
