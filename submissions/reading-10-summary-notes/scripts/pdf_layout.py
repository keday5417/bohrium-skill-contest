"""Recover reading order and retain physical evidence for each layout unit."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
import re
from statistics import median

from pdf_engines import Line, garbled_ratio, group_rows, midpoint, union

PAGE_LABEL = re.compile(
    r"^(?:page\s+|p\.\s*)?(\d{1,4}:\d{1,4}|[A-Z]?[-–]?\d{1,4}|[ivxlcdm]{1,7})"
    r"(?:\s*(?:/|of)\s*\d{1,4})?$", re.I
)
CAPTION = re.compile(
    r"^(?:(?P<prefix>续表)\s*(?P<continuation>[A-Z]?\d+(?:[-.]\d+)*[a-z]?)?"
    r"|(?P<kind>figure|fig\.?|table|tab\.?|图|表)\s*"
    r"(?P<number>[A-Z]?\d+(?:[-.]\d+)*[a-z]?))(?![\w-])\s*(?P<rest>.*)$", re.I
)
CAPTION_REF = re.compile(
    r"^(?:\)|\band\b|[,;]|(?:shows?|summari[sz]es?|presents?|provides?|illustrates?|"
    r"reports?|compares?|lists?|contains?|demonstrates?|indicates?|depicts?|gives?|"
    r"is|are|was|were|can|has|have|corresponds?|suggests?)\b|显示|给出|列出|总结)", re.I
)
DETACHED_MARK = re.compile(r"^(?:\d{1,3}(?:\.\d+){0,4}\.?|[IVX]{1,5}\.|[A-Z]\.|\[\d{1,3}\]|[*†‡])$")
FOOT_MARK = re.compile(r"^(\d{1,3}|[*†‡])(?:[.)])?(?:\s+|(?=[\u3400-\u9fff]))(.+)$")
CJK = re.compile(r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]")


def caption_match(text):
    match = CAPTION.match(text.strip())
    # Chinese captions can have no space between the number and a Han character.
    if match is None and text.startswith(("图", "表", "续表")):
        match = CAPTION.match(re.sub(r"(?<=\d)(?=[\u3400-\u9fff])", " ", text, count=1))
    if match is None:
        return None
    rest = match["rest"]
    if CAPTION_REF.match(rest) or re.match(r"^\s*\d\s*[:：]\d", rest):
        return None
    label = match["prefix"] or match["kind"]
    kind = "table" if label.lower().startswith(("tab", "表", "续表")) else "figure"
    number = match["continuation"] or match["number"]
    continued = bool(match["prefix"] or re.search(
        r"\bcontinu(?:ed|ation)\b|续表|（续）|\(续\)", rest[:55], re.I))
    return kind, number, continued


def lines_text(lines, known_words):
    """Return reading text plus an audit trail for line-end normalization."""
    if not lines:
        return "", []
    text, normalizations = lines[0].text, []
    for before, after in zip(lines, lines[1:]):
        continuation = after.text
        match = re.search(r"([^\W\d_]+)([-\u00ad])$", text)
        right = re.match(r"([^\W\d_]+)", continuation)
        if match and right and right[1][0].islower():
            left, tail = match[1], right[1]
            hyphenated = f"{left}-{tail}".casefold()
            combined = f"{left}{tail}".casefold()
            if match[2] == "\u00ad" or combined in known_words or (
                hyphenated not in known_words and left.islower()
                and len(left) >= 2 and len(tail) >= 2
                and not re.search(r"\w-\w+$", text[:-1])
                and before.box and after.box and before.box[2] - after.box[0] > 30
            ):
                normalizations.append({"kind": "line_end_hyphen", "raw": f"{left}{match[2]}\n{tail}",
                                       "text": left + tail,
                                       "confidence": 0.95 if match[2] == "\u00ad" or combined in known_words
                                       else 0.64})
                text = text[:-1] + continuation
                continue
            text += continuation
        elif (text and CJK.fullmatch(text[-1]) and continuation
              and (CJK.fullmatch(continuation[0]) or continuation[0] in "，。；、）】")):
            text += continuation
        else:
            text += " " + continuation
    return text, normalizations


def known_vocabulary(pages):
    return {
        match[0].casefold() for page in pages for line in page.lines
        for match in re.finditer(r"[^\W\d_]+(?:-[^\W\d_]+)*", line.text)
    }


def source_unit(page, source_id, local_id, lines=(), box=None, column="full", confidence=None,
                method=None, **data):
    if box is None:
        box = union(line.box for line in lines)
    if confidence is None:
        confidence = min((line.confidence for line in lines), default=0.8)
    return {
        "source_id": source_id, "page": page.number, "printed_page": page.label,
        "column": column, "bbox": [round(x, 3) for x in box] if box else None,
        "block_id": f"{source_id}:p{page.number:04d}:{local_id}",
        "extraction_method": method or page.method, "confidence": round(confidence, 3),
        **data,
    }


def line_record(line):
    data = {"text": line.text, "bbox": list(line.box) if line.box else None,
            "native_block": line.block}
    if line.spans:
        data["spans"] = line.spans
    return data


def margin_kind(page, line):
    if not line.box or not page.height:
        return None
    x0, y0, x1, y1 = line.box
    if line.sideways:
        return "side_note" if x1 < page.width * 0.14 or x0 > page.width * 0.86 else None
    if y1 < page.height * 0.105:
        return "header"
    if y0 > page.height * 0.90:
        return "footer"
    return None


def remove_margins(pages, source_id):
    groups = defaultdict(list)
    for page in pages:
        for line in page.lines:
            edge = margin_kind(page, line)
            if edge in ("header", "footer") and not PAGE_LABEL.fullmatch(line.text.strip()):
                text = re.sub(r"\d+", "#", " ".join(line.text.casefold().split()))
                groups[(edge, text)].append((page, line))
    repeated = set()
    for matches in groups.values():
        for page, line in matches:
            neighbors = {
                other.number for other, candidate in matches
                if abs(midpoint(line.box) / page.height - midpoint(candidate.box) / other.height) < 0.018
                and (abs(line.box[0] / page.width - candidate.box[0] / other.width) < 0.11
                     or abs(line.box[2] / page.width - candidate.box[2] / other.width) < 0.11)
                and 0.76 <= line.size / max(candidate.size, 0.1) <= 1.32
            }
            if len(neighbors) >= (2 if len(pages) <= 5 else 3):
                repeated.add(id(line))
    markers = []
    for page in pages:
        for line in page.lines:
            edge = margin_kind(page, line)
            label = PAGE_LABEL.fullmatch(line.text.strip())
            if edge in ("header", "footer") and label:
                if label[1].isdigit():
                    markers.append((page, line, edge, int(label[1]) - page.number, label[1]))
                elif re.search(r"\d", label[1]) or edge == "footer":
                    markers.append((page, line, edge, None, label[1]))
    offsets = Counter((edge, offset) for _, _, edge, offset, _ in markers if offset is not None)
    labels = {}
    by_page = defaultdict(list)
    for page, line, edge, offset, label in markers:
        if offset is None or offsets[(edge, offset)] >= 2 or (edge == "footer" and len(pages) == 1):
            by_page[page.number].append((line, label))
    output, bodies = [], {}
    for page in pages:
        candidates = by_page[page.number]
        if len(candidates) == 1:
            labels[id(candidates[0][0])] = candidates[0][1]
            page.label = page.label or candidates[0][1]
        body = []
        for idx, line in enumerate(page.lines):
            edge = margin_kind(page, line)
            if id(line) in repeated or id(line) in labels or edge == "side_note":
                output.append(source_unit(page, source_id, f"margin{idx + 1}", [line],
                                          kind="page_label" if id(line) in labels else edge,
                                          text=line.text))
            else:
                body.append(line)
        bodies[page.number] = body
    return output, bodies


def attach_labels(lines):
    """Attach separated short numbering glyphs to their same-baseline content."""
    labels = [line for line in lines if line.box and DETACHED_MARK.fullmatch(line.text)]
    geometry = sorted((line for line in lines if line.box), key=lambda line: midpoint(line.box))
    centers = [midpoint(line.box) for line in geometry]
    replacements, used = {}, set()
    for label in labels:
        y = midpoint(label.box)
        nearby = geometry[bisect_left(centers, y - 5):bisect_right(centers, y + 5)]
        matching = [line for line in nearby if line is not label and id(line) not in replacements
                    and not DETACHED_MARK.fullmatch(line.text)
                    and 0 <= line.box[0] - label.box[2] <= max(28, label.size * 2.9)
                    and (abs(y - midpoint(line.box)) <= 0.48 * max(label.size, line.size)
                         or line.box[1] <= label.box[3] <= line.box[3] + 1)]
        if matching:
            following = min(matching, key=lambda line: line.box[0])
            replacements[id(following)] = Line(
                f"{label.text} {following.text}", union([label.box, following.box]),
                following.block, following.size, label.words + following.words,
                label.spans + following.spans, min(label.confidence, following.confidence))
            used.add(id(label))
    return [replacements.get(id(line), line) for line in lines if id(line) not in used]


def spans_cut(box, cut, tolerance=4):
    return box[0] + tolerance < cut < box[2] - tolerance


def gutter_candidates(lines, width, size):
    """Collect continuous empty vertical strips supported by prose on both sides."""
    eligible = [line for line in lines if not line.sideways and line.box and
                line.box[2] - line.box[0] >= width * 0.135
                and line.box[2] - line.box[0] < width * 0.57
                and (len(line.text.split()) >= 4 or len(CJK.findall(line.text)) >= 12)]
    rows = group_rows(eligible, lambda line: line.box, max(3, size * 0.74))
    evidence = []
    for row in rows:
        for left, right in zip(row, row[1:]):
            lbox, rbox = left.box, right.box
            if max(8, width * 0.013) <= rbox[0] - lbox[2] <= width * 0.27:
                evidence.append((lbox[2], rbox[0], (midpoint(lbox) + midpoint(rbox)) / 2))
    candidates = []
    if not evidence:
        return candidates
    for step in range(19, 82):
        x = width * step / 100
        matching = [(lo, hi, y) for lo, hi, y in evidence if lo + 2 < x < hi - 2]
        by_y = sorted(matching, key=lambda item: item[2])
        if len(by_y) < 4:
            continue
        blockers = sorted(midpoint(line.box) for line in lines
                          if line.box and spans_cut(line.box, x))
        runs = []
        for item in by_y:
            prior = runs[-1][-1][2] if runs else None
            if (prior is None or item[2] - prior > max(24, size * 2.8)
                    or bisect_right(blockers, prior + 1) < bisect_left(blockers, item[2] - 1)):
                runs.append([])
            runs[-1].append(item)
        for run in runs:
            start, end = run[0][2], run[-1][2]
            if len(run) < 4 or end - start < size * 2.2:
                continue
            lo, hi = max(item[0] for item in run), min(item[1] for item in run)
            center = (lo + hi) / 2
            if any(spans_cut(line.box, center) and start + size * .6 < midpoint(line.box) <
                   end - size * .6 for line in lines if line.box):
                continue
            candidates.append((len(run), hi - lo, center, start, end))
    selected = []
    for count, gap, x, start, end in sorted(candidates, reverse=True):
        if any(abs(x - cut) < width * 0.105 and start < bottom + size and end > top - size
               for cut, top, bottom in selected):
            continue
        selected.append((x, start, end))
    return selected


def column_name(index, count):
    if count == 2:
        return ("left", "right")[index]
    return f"col_{index + 1}"


def column_rank(column):
    if column in ("full", "left"):
        return 0
    if column == "right":
        return 1
    return int(column.split("_")[-1]) - 1


def native_order(page, lines, barriers=()):
    """Apply local gutter evidence, with spanning content as a zone boundary."""
    if not page.width or not lines:
        return [(line, "full", 0) for line in lines], []
    size = median([line.size for line in lines if 3 < line.size < 28] or [10])
    candidates = gutter_candidates(lines, page.width, size)
    # Spanning tables participate as separators even though their raw lines are excluded.
    terminals = sorted([line for line in lines if line.box] + list(barriers),
                       key=lambda line: (midpoint(line.box), line.box[0]))
    zone_items = []
    for line in terminals:
        y = midpoint(line.box)
        cuts = []
        for cut, start, end in candidates:
            # A column heading may sit above the first row used to detect the gutter.
            if not start - size * 4.4 <= y <= end + size * 2.7 or spans_cut(line.box, cut):
                continue
            if any(spans_cut(other.box, cut) and min(y, (start + end) / 2) + 1 <
                   midpoint(other.box) < max(y, (start + end) / 2) - 1
                   for other in terminals if other is not line
                   and (abs(y - midpoint(other.box)) > size * .4)):
                continue
            centered = (abs((line.box[0] + line.box[2]) / 2 - cut) < size and
                        abs(line.box[0] - cut) < size * 1.5)
            if not centered:
                cuts.append(cut)
        cuts = tuple(sorted(set(cuts)))
        if not zone_items or cuts != zone_items[-1][0]:
            zone_items.append((cuts, []))
        zone_items[-1][1].append(line)
    ordered, zones = [], []
    barrier_ids = {id(line) for line in barriers}
    for idx, (cuts, items) in enumerate(zone_items):
        if cuts and len({sum((item.box[0] + item.box[2]) / 2 > cut for cut in cuts)
                         for item in items}) < 2:
            cuts = ()
        zones.append({"zone": idx, "gutters": [round(cut, 3) for cut in cuts],
                      "bbox": list(union(item.box for item in items))})
        if cuts:
            def rank(line):
                return sum((line.box[0] + line.box[2]) / 2 > cut for cut in cuts)
            items.sort(key=lambda line: (rank(line), midpoint(line.box), line.box[0]))
            ordered.extend((line, column_name(rank(line), len(cuts) + 1), idx) for line in items
                           if id(line) not in barrier_ids)
        else:
            ordered.extend((line, "full", idx) for line in items if id(line) not in barrier_ids)
    ordered.extend((line, "full", len(zones)) for line in lines if not line.box)
    return ordered, zones


def position(box, zones):
    if not box:
        return "full", 0
    candidates = [zone for zone in zones if zone["bbox"][1] - 2 <= midpoint(box)
                  <= zone["bbox"][3] + 2]
    if not candidates:
        return "full", 0
    # A table barrier can overlap neighboring zone rectangles by a few points.
    zone = min(candidates, key=lambda item: abs(midpoint(item["bbox"]) - midpoint(box)))
    cuts = zone["gutters"]
    if not cuts or any(spans_cut(box, cut) for cut in cuts):
        return "full", zone["zone"]
    index = sum((box[0] + box[2]) / 2 > cut for cut in cuts)
    return column_name(index, len(cuts) + 1), zone["zone"]


def page_size(lines):
    values = [line.size for line in lines if 3 <= line.size <= 26 and len(line.text) > 28]
    return median(values or [10])


def split_footnotes(page, lines):
    if not page.height:
        return [], lines
    size = page_size(lines)
    start, notes, body = None, [], []
    for line in sorted(lines, key=lambda item: (midpoint(item.box) if item.box else 0,
                                                item.box[0] if item.box else 0)):
        if not line.box or line.box[1] < page.height * 0.78:
            body.append(line)
            continue
        small = line.size <= size * 0.93
        under_rule = any(0 <= line.box[1] - rule[3] < size * 2.3 and
                         0 <= line.box[0] - rule[0] < size * 3 and rule[2] - rule[0] < page.width * 0.65
                         for rule in page.rules)
        marker = FOOT_MARK.match(line.text)
        if marker and (small or under_rule):
            notes.append([line])
            start = line
        elif start and small and -2 <= line.box[1] - notes[-1][-1].box[3] <= size * 1.5 and (
            abs(line.box[0] - start.box[0]) < size * 3
        ):
            notes[-1].append(line)
        else:
            body.append(line)
    body_ids = {id(line) for line in body}
    return notes, [line for line in lines if id(line) in body_ids]


def unit_text(page, source_id, local_id, lines, vocabulary, column="full", **data):
    text, changes = lines_text(lines, vocabulary)
    return source_unit(page, source_id, local_id, lines, column=column,
                       raw_lines=[line_record(line) for line in lines], text=text,
                       normalizations=changes, garbled_ratio=garbled_ratio(text), **data)
