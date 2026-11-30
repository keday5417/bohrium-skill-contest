"""Identify scientific document elements without interpreting their scientific claims."""
from __future__ import annotations

from dataclasses import replace
import re
import unicodedata

from pdf_engines import Line, garbled_ratio, group_rows, midpoint, union, warning
from pdf_layout import (
    attach_labels, column_rank, known_vocabulary, line_record, native_order, page_size,
    position, remove_margins, source_unit, split_footnotes, unit_text,
)
from pdf_tables import build_table, find_captions, link_table_fragments, tables_on_page

KNOWN = re.compile(
    r"^(abstract|introduction|background|related work|literature review|materials and methods|"
    r"methods?|methodology|experimental (?:setup|design|procedures)|experiments?|results?|"
    r"results and discussion|discussion|conclusions?|concluding remarks|references|bibliography|"
    r"acknowledg[e]?ments?|limitations|supplementary (?:materials?|information)|appendix(?:\s+[A-Z0-9]+)?|"
    r"摘要|引言|绪论|研究背景|相关工作|材料与方法|方法|实验|结果|讨论|结论|参考文献|致谢|附录(?:\s*[A-Z0-9]+)?)"
    r"[.：:]?$", re.I,
)
HEADING_PREFIX = re.compile(
    r"^((?:\d{1,2}(?:\.\d{1,2}){0,5}\.?|[IVX]{1,6}\.|[A-Z]\.|"
    r"[一二三四五六七八九十]+[、.．]))\s*(?:\s|(?=[\u3400-\u9fff]))(\S.*)$"
)
ATTACHED_ABSTRACT = re.compile(r"^(Abstract|摘要)\s*[:：—–]\s*(\S.*)$", re.I)
REF_HEADING = re.compile(r"^(references|bibliography|参考文献)[.：:]?$", re.I)
REFERENCE_MARKER = re.compile(r"^(?:\[(\d{1,3})\]|(\d{1,3})[.)]?)\s+(.+)")
AUTHOR_AFFILIATION = re.compile(
    r"\buniversity\b|\binstitute\b|\bdepartment\b|\blabs?\b|\bcollege\b|\bfaculty\b|"
    r"\bcentre\b|\bcenter\b|\bschool of\b|\bresearch group\b|\bacademy\b|"
    r"大学|学院|研究所|实验室|研究院|工程中心", re.I,
)
FRONT_BREAK = re.compile(
    r"^(?:keywords?\b|key words\b|index terms\b|\d{4}\s+ACM\b|CCS concepts\b|"
    r"digital object identifier\b|doi\s*:|related version\b|supplementary material\b|关键词|关键字)", re.I
)
EQUATION_NUMBER = re.compile(r"[（(]\s*([A-Za-z]?\d+(?:[.\-]\d+)*[a-z]?)\s*[)）]\s*$")
MATH = re.compile(r"[=+−±×÷<>≤≥∑∫√∂∞≈≠∝∇∏∈∉⊂∪∩∧∨≔α-ωΑ-Ω⁰¹²³⁴-⁹₀-₉]")
OPERATORS = re.compile(r"[=≤≥≈≠≔∑∫∏√∂∈∝]")
COPYRIGHT = re.compile(
    r"^(?:©|licensed under |\d+(?:st|nd|rd|th) Conference on |Editors: |"
    r"Leibniz International Proceedings |Schloss Dagstuhl)", re.I
)


def heading(line, body_size, in_references):
    text = line.text.strip()
    abstract = ATTACHED_ABSTRACT.match(text)
    if abstract:
        return None, abstract[1], 1, .92, abstract
    if KNOWN.fullmatch(text):
        return None, text.rstrip(".：:"), 1, .91, None
    prefix = HEADING_PREFIX.match(text)
    if not prefix:
        appendix = re.match(r"^(Appendix\s+[A-Z0-9]+)\s*[:.\-–—]\s*(.+)$", text, re.I)
        return (appendix[1], appendix[2], 1, .85, None) if appendix else None
    number, title = prefix.groups()
    if len(title) > 102 or len(title.split()) > 13 or title.endswith((".", ",")):
        return None
    style = line.size >= body_size * 1.02 or any("bold" in span["font"].lower()
                                                 for span in line.spans)
    known = bool(KNOWN.fullmatch(title))
    if in_references and (not known and not re.fullmatch(r"(?:[A-Z]\.|[IVX]{1,6}\.)", number)):
        return None
    if not known and not style and (not title[0].isupper() and title[0].isascii()):
        return None
    if not style and not known and len(title.split()) >= 8:
        return None
    if re.fullmatch(r"[IVX]+\.", number):
        level = 1
    elif re.fullmatch(r"[A-Z]\.", number):
        level = 2
    else:
        level = number.rstrip(".").count(".") + 1
    return number, title, level, .88 if known or style else .69, None


def heading_key(title):
    title = unicodedata.normalize("NFKC", title)
    prefix = HEADING_PREFIX.match(title)
    return re.sub(r"[^\w]+", "", (prefix[2] if prefix else title).casefold())


def standalone_heading(line, previous, following, body_size):
    """Return a heading decision and flag uniformly styled labels needing review."""
    name = line.text.strip()
    if (not line.box or line.sideways or not following or not following.box
            or not 3 <= len(name) <= 96 or not name[0].isalpha()
            or name.endswith((".", ",", ":", ";", "。", "：", "，", "；", "!", "?"))
            or re.search(r"\d{3,}|://|@|[.?:;.!\[\]{}=]|\b(?:et al|figure|table)\b", name, re.I)
            or FRONT_BREAK.match(name) or COPYRIGHT.match(name) or AUTHOR_AFFILIATION.search(name)
            or AUTHOR_AFFILIATION.search(following.text)):
        return False, False
    tokens = name.split()
    if len(tokens) > 12 or not (name[0].isupper() or not name[0].isascii()):
        return False, False
    gap = following.box[1] - line.box[3]
    above = line.box[1] - previous.box[3] if previous and previous.box else None
    if (abs(following.box[0] - line.box[0]) > body_size * 2.3 or
            not body_size * .12 <= gap <= body_size * 3.5 or
            above is not None and above < body_size * .25 or len(following.text) < 12):
        return False, False
    if line.spans:
        bold = all(re.search(r"bold|demi|black|heavy", span.get("font", ""), re.I)
                   or span.get("flags", 0) & 16 for span in line.spans if span["text"].strip())
    else:
        bold = line.bold
    if bold or line.size >= body_size * 1.14:
        return True, False
    # Without typography, report strong layout boundaries and retain their text.
    title_case = sum(token[:1].isupper() for token in tokens) >= max(2, len(tokens) - 1)
    suspicious = (bold is None and title_case and above is not None
                  and above >= body_size and gap >= body_size * .60)
    return False, suspicious


def split_inline_abstract(line, abstract):
    text = abstract.string
    boundary = abstract.start(2)

    def ranges(pieces, get_text):
        cursor = 0
        for piece in pieces:
            content = get_text(piece).strip()
            if not content:
                continue
            start = text.find(content, cursor)
            if start < 0:
                continue
            cursor = start + len(content)
            yield start, cursor, piece

    words = list(ranges(line.words, lambda word: word[0]))
    spans = list(ranges(line.spans, lambda span: span["text"]))

    def fragment(start, end):
        local_words = [piece for lo, hi, piece in words if start <= lo < hi <= end]
        local_spans = [piece for lo, hi, piece in spans if start <= lo < hi <= end]
        crossing = any(lo < start < hi or lo < end < hi for lo, hi, _ in words)
        bounds = union([piece[1] for piece in local_words] + [span["bbox"] for span in local_spans])
        # Keep the physical line's vertical extent for both fragments on a shared baseline.
        if line.box and bounds and not crossing:
            bounds = (bounds[0], line.box[1], bounds[2], line.box[3])
        else:
            bounds = line.box
        return replace(line, text=text[start:end].strip(), box=bounds,
                       words=local_words, spans=local_spans)

    return fragment(0, boundary), fragment(boundary, len(text))


def is_math(text):
    count = len(MATH.findall(text))
    density = count / max(1, len(text.replace(" ", "")))
    return (bool(OPERATORS.search(text)) and (count >= 2 or density > .07)) or (
        count >= 3 and density > .12
    )


def equation_fragment(line):
    fragment = line_record(line)
    words = []
    for text, bounds in line.words:
        token = {"text": text, "bbox": list(bounds)}
        if words and re.fullmatch(r"[\w+−-]{1,3}", text):
            prior = words[-1]
            base = prior["bbox"]
            height = base[3] - base[1]
            offset = midpoint(bounds) - midpoint(base)
            if (re.search(r"[\w)\]]$", prior["text"]) and
                    -1 <= bounds[0] - base[2] <= height * .43 and
                    bounds[3] - bounds[1] <= height * .82 and abs(offset) >= height * .28):
                token["possible_script"] = "superscript" if offset < 0 else "subscript"
        words.append(token)
    if words:
        fragment["words"] = words
    return fragment


def detect_equations(lines, body_size):
    candidates, used = [], set()
    for line, column, zone in lines:
        if not line.box or id(line) in used or ATTACHED_ABSTRACT.match(line.text.strip()):
            continue
        number_match = EQUATION_NUMBER.search(line.text)
        number = number_match[1] if number_match else None
        text = line.text[:number_match.start()].strip() if number_match else line.text
        own_math = is_math(text) and (
            len(text.split()) <= 22 or len(MATH.findall(text)) / max(1, len(text)) > .1
        ) and not re.match(r"^(?:Eq\.|Equation|Fig\.|Table)\b", text, re.I)
        if not number and not own_math:
            continue
        fragments = [line]
        if number and not own_math:
            if text:
                continue
            neighboring = [
                candidate for candidate, cand_column, cand_zone in lines
                if cand_zone == zone and cand_column == column and candidate is not line
                and candidate.box and id(candidate) not in used
                and 0 <= line.box[0] - candidate.box[2]
                and abs(midpoint(candidate.box) - midpoint(line.box)) <= body_size * .80
                and len(candidate.text.split()) <= 20 and is_math(candidate.text)
            ]
            if not neighboring:
                continue
            fragments.append(max(neighboring, key=lambda item: item.box[2]))
        if not number:
            if not OPERATORS.search(text) or re.search(r"(?:(?:[A-Za-z]{4,})\s+){3}", text):
                continue
            # An aligned tag often comes back as a separate native block.
            separate = [
                candidate for candidate, cand_column, cand_zone in lines
                if candidate.box and candidate is not line and cand_zone == zone and
                cand_column == column and id(candidate) not in used and
                abs(midpoint(candidate.box) - midpoint(line.box)) <= body_size * .80 and
                0 <= candidate.box[0] - line.box[2] and EQUATION_NUMBER.fullmatch(candidate.text)
            ]
            if separate:
                marker = min(separate, key=lambda item: item.box[0])
                number = EQUATION_NUMBER.fullmatch(marker.text)[1]
                fragments.append(marker)
            elif len(text.split()) >= 13:
                continue
        used.update(map(id, fragments))
        fragments.sort(key=lambda item: item.box[0])
        candidates.append((number, fragments, column, zone))
    return candidates, used


def find_plot_text(captions, lines, page):
    """Keep dense axis, tick and legend labels with the adjacent figure caption."""
    figures, used, barriers = {}, set(), []
    if not page.width:
        return figures, used, barriers
    for caption in (item for item in captions if item.kind == "figure" and item.box):
        x0, y0, x1, _ = caption.box
        available = [
            line for line in lines if line.box and id(line) not in used and
            y0 - min(270, page.height * .38) <= midpoint(line.box) < y0 and
            line.box[0] >= x0 - page.width * .11 and line.box[2] <= x1 + page.width * .11
        ]
        rows = group_rows(available, lambda line: line.box, 5)
        selected, dense_rows, prior_y = [], 0, y0
        for row in reversed(rows):
            height = max(midpoint(line.box) for line in row)
            if prior_y - height > 31 or any(len(line.text.split()) > 8 or
                    (len(line.text) > 50 and not line.sideways) for line in row):
                break
            selected.extend(row)
            dense_rows += len(row) >= 3
            prior_y = height
        if len(selected) >= 8 and (dense_rows >= 3 or (
            dense_rows >= 1 and any(line.sideways for line in selected)
        )):
            selected.sort(key=lambda line: (midpoint(line.box), line.box[0]))
            used.update(map(id, selected))
            figures[id(caption)] = selected
            barriers.append(Line("", union([caption.box, *(line.box for line in selected)]), "figure"))
    return figures, used, barriers


def abstract_info(page, source_id, paragraphs, sections, first_lines, vocabulary):
    if not first_lines:
        return {"title": None, "authors": [], "affiliations": [], "abstract": None}
    first_abstract = next((section for section in sections
                           if section["page"] == 1 and
                           section["title"].lower() in ("abstract", "摘要")), None)
    ahead = [line for line in first_lines if line.box and line.box[1] < (
        first_abstract["bbox"][1] if first_abstract and first_abstract["bbox"]
        else page.height * .37
    )] if page.height else []
    title = None
    authors, affiliations = [], []
    if ahead:
        eligible = [line for line in ahead if len(line.text) > 6 and
                    not FRONT_BREAK.match(line.text) and not COPYRIGHT.match(line.text)
                    and not AUTHOR_AFFILIATION.search(line.text)
                    and not re.match(r"^\w+@|^https?://", line.text)]
        if eligible:
            biggest = max(eligible, key=lambda line: line.size)
            biggest_index = ahead.index(biggest)
            size = max(biggest.size, 1)
            start = biggest_index
            while start and (ahead[start - 1].size >= size * .87 and
                             ahead[start].box[1] - ahead[start - 1].box[3] < size):
                start -= 1
            chosen = ahead[start:biggest_index + 1]
            cursor = biggest_index + 1
            while cursor < len(ahead):
                item = ahead[cursor]
                if (item.size < size * .87 or item.box[1] - chosen[-1].box[3] > size
                    or (item.block != biggest.block and item.size < size * .97)
                    or COPYRIGHT.match(item.text) or AUTHOR_AFFILIATION.search(item.text)):
                    break
                if item.block != biggest.block and size <= page_size(first_lines) * 1.13:
                    break
                chosen.append(item)
                cursor += 1
            title = unit_text(page, source_id, "metadata.title", chosen, vocabulary,
                              confidence=.90 if size >= page_size(first_lines) * 1.18 else .58)
            for idx, line in enumerate(ahead[cursor:], 1):
                if FRONT_BREAK.match(line.text) or COPYRIGHT.match(line.text):
                    break
                if AUTHOR_AFFILIATION.search(line.text) and len(line.text.split()) <= 23:
                    affiliations.append(unit_text(page, source_id, f"metadata.affiliation{idx}",
                                                  [line], vocabulary, confidence=.75))
                elif (len(line.text.split()) <= 22 and len(line.text) > 5 and
                      ("@" not in line.text and "://" not in line.text) and
                      sum(char.isupper() for char in line.text) >= 2
                      and not re.match(r"^\d", line.text)):
                    authors.append(unit_text(page, source_id, f"metadata.author{idx}", [line],
                                             vocabulary, confidence=.66))
    abstract = None
    if first_abstract:
        matching = [paragraph for paragraph in paragraphs
                    if paragraph.get("section_id") == first_abstract["block_id"]
                    and paragraph["page"] == 1]
        if matching:
            abstract = source_unit(page, source_id, "metadata.abstract",
                                   box=union(item["bbox"] for item in matching),
                                   column=matching[0]["column"], confidence=.88,
                                   text="\n\n".join(item["text"] for item in matching),
                                   paragraph_ids=[item["block_id"] for item in matching])
    return {"title": title, "authors": authors, "affiliations": affiliations, "abstract": abstract}


def should_merge(previous, current, size):
    if not previous.box or not current.box:
        return False
    ygap = current.box[1] - previous.box[3]
    if ygap < -size * .45 or ygap > max(4, size * .75):
        return False
    delta = current.box[0] - previous.box[0]
    if delta >= size * .80 and previous.text.rstrip().endswith((".", "!", "?", "。", "！", "？", ":")):
        return False
    if current.block == previous.block:
        return abs(delta) <= size * 3.2
    return (abs(delta) <= size * 1.9 and
            (previous.text.endswith(("-", "\u00ad")) or (
                delta < size * .65 and not previous.text.endswith((".", "!", "?", "。", "！", "？"))))
            and ygap <= max(2.5, size * .40))


def attach_reference(page, source_id, reference, lines, vocabulary, column):
    fragment = unit_text(page, source_id,
                         f"referencepart{reference['sequence']}.{len(reference['anchors']) + 1}", lines,
                         vocabulary, column=column)
    reference["anchors"].append(fragment)
    prior = reference["text"]
    reference["text"] = f"{prior}\n{fragment['text']}" if prior else fragment["text"]


def order_elements(document):
    by_page = {}
    for field in ("paragraphs", "sections", "tables", "figures", "equations"):
        for unit in document[field]:
            by_page.setdefault(unit["page"], []).append((field, unit))
    for page in document["pages"]:
        items = by_page.get(page["page"], [])
        by_id = {unit["block_id"]: (field, unit) for field, unit in items}
        body_ids = set(page["reading_order"])

        def order(item):
            field, unit = item
            box = unit["bbox"]
            if field == "tables" and unit.get("caption"):
                box = union([box, unit["caption"]["bbox"]])
            if field == "figures" and unit.get("associated_plot_text"):
                box = union([box, unit["associated_plot_text"]["bbox"]])
            if unit.get("raw_lines") and field in ("paragraphs", "sections"):
                box = unit["raw_lines"][0]["bbox"]
            column, zone = (unit["column"], unit["zone"]) if "zone" in unit else position(
                box, page["zones"])
            if box:
                return zone, column_rank(column), midpoint(box) if field in (
                    "paragraphs", "sections", "equations"
                ) else box[1], box[0]
            return zone, column_rank(column), float("inf"), 0

        floating = sorted((item for item in items if item[1]["block_id"] not in body_ids), key=order)
        element_order, index = [], 0
        for block_id in page["reading_order"]:
            body_position = order(by_id[block_id])
            while index < len(floating) and order(floating[index]) < body_position:
                element_order.append(floating[index][1]["block_id"])
                index += 1
            element_order.append(block_id)
        element_order.extend(unit["block_id"] for _, unit in floating[index:])
        page["element_order"] = element_order


def parse_structure(pages, source_id, outline=()):
    vocabulary = known_vocabulary(pages)
    labels_by_page = {}
    for number, title in outline:
        labels_by_page.setdefault(number, set()).add(heading_key(title))
    margins, lines_by_page = remove_margins(pages, source_id)
    doc = {key: [] for key in ("pages", "paragraphs", "sections", "tables", "equations",
                               "figures", "footnotes", "references", "table_groups")}
    doc["headers_footers"] = margins
    sections = doc["sections"]
    section_stack = []
    current_section, current_ref = None, None
    in_references = False
    first_lines = []
    for page in pages:
        raw = lines_by_page[page.number]
        captions, caption_ids = find_captions(raw)
        free = [line for line in raw if id(line) not in caption_ids]
        grids, cell_ids, barriers = tables_on_page(page, captions, free)
        free = [line for line in free if id(line) not in cell_ids]
        plots, plot_ids, plot_barriers = find_plot_text(captions, free, page)
        remaining = attach_labels([line for line in free if id(line) not in plot_ids])
        barriers.extend(plot_barriers)
        barriers.extend(Line("", caption.box, "caption") for caption in captions
                        if caption.box and id(caption) not in plots)
        strip_notes = not in_references and not any(REF_HEADING.fullmatch(line.text) for line in remaining)
        notes, main_lines = split_footnotes(page, remaining) if strip_notes else ([], remaining)
        non_margins = []
        if page.number == 1 and page.height:
            for idx, line in enumerate(main_lines):
                if line.box and line.box[1] > page.height * .83 and COPYRIGHT.match(line.text):
                    margins.append(source_unit(page, source_id, f"imprint{idx+1}", [line],
                                               text=line.text, kind="publication_imprint"))
                else:
                    non_margins.append(line)
            main_lines = non_margins
        ordered, zones = native_order(page, main_lines, barriers)
        size = page_size(main_lines)
        if page.number == 1:
            first_lines = [line for line, _, _ in ordered]
        math, math_ids = detect_equations(ordered, size)

        record = {"page": page.number, "printed_page": page.label, "width": page.width,
                  "height": page.height, "extraction_method": page.method, "zones": zones,
                  "garbled_ratio": garbled_ratio("".join(line.text for line in raw)),
                  "native_garbled_ratio": page.text_layer_ratio, "line_count": len(page.lines),
                  "image_regions": [list(image) for image in page.images],
                  "mean_line_confidence": round(sum(line.confidence for line in page.lines) /
                                                len(page.lines), 3) if page.lines else None,
                  "flags": list(page.flags), "reading_order": []}
        doc["pages"].append(record)
        for idx, parts in enumerate(notes, 1):
            column, _ = position(union(line.box for line in parts), zones)
            doc["footnotes"].append(unit_text(page, source_id, f"footnote{idx}", parts,
                                             vocabulary, column=column, confidence=.76))
        for idx, (number, lines, column, zone) in enumerate(math, 1):
            text = " ".join(line.text for line in lines)
            eq = source_unit(
                page, source_id, f"equation{idx}", lines, column=column, zone=zone,
                number=number, text=text, raw_fragments=[equation_fragment(line) for line in lines],
                garbled_ratio=garbled_ratio(text), review_required=True, confidence=.77 if number else .64,
            )
            doc["equations"].append(eq)
            # Equation extraction preserves source glyphs but cannot establish mathematical reading order.
            if eq["garbled_ratio"]:
                record["flags"].append(warning("EQUATION_GLYPHS_UNCERTAIN", eq["block_id"]))
        table_count = 0
        for idx, caption in enumerate(captions, 1):
            column, _ = position(caption.box, zones)
            unit = unit_text(page, source_id, f"caption{idx}", caption.lines, vocabulary, column=column,
                             kind=caption.kind, number=caption.number, continued=caption.continued,
                             confidence=.91)
            if caption.kind == "figure":
                if id(caption) in plots:
                    plot = plots[id(caption)]
                    unit["associated_plot_text"] = source_unit(
                        page, source_id, f"plot{idx}", plot, column=column, confidence=.74,
                        raw_lines=[line_record(line) for line in plot],
                        text="\n".join(line.text for line in plot),
                    )
                doc["figures"].append(unit)
                continue
            if not grids[id(caption)]:
                record["flags"].append(warning("IMAGE_OR_UNRESOLVED_TABLE", unit["block_id"]))
            for grid in grids[id(caption)] or [None]:
                table_count += 1
                doc["tables"].append(build_table(page, source_id, f"table{table_count}", grid, unit, zones))
        for grid in grids.get(None, []):
            table_count += 1
            doc["tables"].append(build_table(page, source_id, f"table{table_count}", grid, None, zones))
        if page.method == "tesseract_ocr" and record["mean_line_confidence"] is not None and (
            record["mean_line_confidence"] < .78 or any(line.confidence < .54 for line in main_lines)
        ):
            record["flags"].append(warning("LOW_OCR_CONFIDENCE", "Review low-confidence lines against the page image"))
        if record["garbled_ratio"] > 0:
            record["flags"].append(warning("GARBLED_GLYPHS", f"garbled_ratio={record['garbled_ratio']}"))
        if not page.lines:
            record["flags"].append(warning("NO_EXTRACTED_TEXT", "No readable text was extracted for this page"))

        paragraph_lines, reference_lines = [], []
        last_in_paragraph = None
        paragraph_ids, section_ids = 0, 0
        active_column, active_zone = "full", 0

        def finish_paragraph():
            nonlocal paragraph_ids
            if not paragraph_lines:
                return
            paragraph_ids += 1
            unit = unit_text(page, source_id, f"text{paragraph_ids}", paragraph_lines,
                             vocabulary, column=active_column, zone=active_zone,
                             section_id=current_section["block_id"] if current_section else None)
            if doc["paragraphs"]:
                prior = doc["paragraphs"][-1]
                if (prior["page"] + 1 == unit["page"] and prior["section_id"] == unit["section_id"]
                    and not prior["text"].endswith((".", "!", "?", "。", "！", "？"))
                    and (prior["text"].endswith(("-", "\u00ad")) or unit["text"][:1].islower())):
                    unit["possible_continuation_of"] = prior["block_id"]
            doc["paragraphs"].append(unit)
            record["reading_order"].append(unit["block_id"])
            paragraph_lines.clear()

        def finish_reference():
            if reference_lines and current_ref is not None:
                if current_ref["page"] == page.number and not current_ref["anchors"]:
                    box = union(line.box for line in reference_lines)
                    current_ref["bbox"] = [round(x, 3) for x in box] if box else None
                attach_reference(page, source_id, current_ref, reference_lines, vocabulary, active_column)
            reference_lines.clear()

        for index, (line, column, zone) in enumerate(ordered):
            if (column, zone) != (active_column, active_zone):
                finish_paragraph()
                finish_reference()
            active_column, active_zone = column, zone
            if id(line) in math_ids:
                finish_paragraph()
                continue
            title = heading(line, size, in_references)
            outline_match = heading_key(line.text) in labels_by_page.get(page.number, ())
            if not title and outline_match:
                title = (None, line.text.strip(), 1, .88, None)
            if not title and not in_references:
                previous = ordered[index - 1][0] if index and ordered[index - 1][1:] == (column, zone) else None
                following = (ordered[index + 1][0] if index + 1 < len(ordered)
                             and ordered[index + 1][1:] == (column, zone) else None)
                past_title = (previous and page.height and line.box and line.box[1] > page.height * .14
                              and line.size <= size * 1.4)
                recognized, ambiguous = standalone_heading(line, previous, following, size) if (
                    current_section or page.number > 1 or past_title) else (False, False)
                if recognized:
                    level = current_section["level"] if current_section else 1
                    title = (None, line.text.strip(), level, .84, None)
                elif ambiguous:
                    record["flags"].append({"code": "PDF_HEADING_CANDIDATE",
                                            "detail": f"Verify possible missed heading: {line.text}",
                                            "bbox": list(line.box)})
            if title:
                finish_paragraph()
                finish_reference()
                number, name, level, confidence, inline_abstract = title
                if re.match(r"^appendix\b|^附录", name, re.I):
                    section_stack.clear()
                while section_stack and section_stack[-1]["level"] >= level:
                    section_stack.pop()
                section_ids += 1
                section_line = line
                if inline_abstract:
                    section_line, abstract_line = split_inline_abstract(line, inline_abstract)
                current_section = unit_text(
                    page, source_id, f"section{section_ids}", [section_line], vocabulary,
                    column=column, zone=zone, title=name, number=number, level=level,
                    parent_id=section_stack[-1]["block_id"] if section_stack else None,
                    confidence=confidence,
                )
                sections.append(current_section)
                section_stack.append(current_section)
                record["reading_order"].append(current_section["block_id"])
                in_references = bool(REF_HEADING.fullmatch(name))
                current_ref = None
                if inline_abstract:
                    paragraph_lines.append(abstract_line)
                    last_in_paragraph = line
                continue
            if in_references:
                marker = REFERENCE_MARKER.match(line.text)
                if marker:
                    label = marker[1] or marker[2]
                    # A body line in an existing entry can also start with a year or number.
                    if (current_ref and current_ref["label"] and label.isdigit() and
                        abs(int(label) - int(current_ref["label"])) > 4):
                        marker = None
                spaced_entry = (not marker and reference_lines and not current_ref["label"]
                                and reference_lines[-1].box and line.box
                                and line.box[1] - reference_lines[-1].box[3] > size * .8)
                if marker or current_ref is None or spaced_entry:
                    finish_reference()
                    sequence = len(doc["references"]) + 1
                    current_ref = source_unit(
                        page, source_id, f"reference{sequence}", [line], column=column,
                        sequence=sequence, label=(marker[1] or marker[2]) if marker else None,
                        text="", anchors=[], confidence=.90 if marker else .61,
                    )
                    doc["references"].append(current_ref)
                reference_lines.append(line)
                continue
            if current_section and current_section["title"].lower() in ("abstract", "摘要") and (
                FRONT_BREAK.match(line.text)
            ):
                finish_paragraph()
                current_section = None
                section_stack.clear()
            if paragraph_lines and not should_merge(last_in_paragraph, line, size):
                finish_paragraph()
            paragraph_lines.append(line)
            last_in_paragraph = line
        finish_paragraph()
        finish_reference()

    doc["table_groups"] = link_table_fragments(doc["tables"])
    doc["metadata"] = abstract_info(pages[0], source_id, doc["paragraphs"], sections,
                                    first_lines, vocabulary) if pages else {}
    order_elements(doc)
    return doc
