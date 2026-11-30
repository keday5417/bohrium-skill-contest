"""Extract caption-linked ruled grids or aligned text and preserve physical fragments."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import re
from statistics import median

from pdf_engines import Line, group_rows, midpoint, union
from pdf_layout import caption_match, gutter_candidates, page_size, position, source_unit, spans_cut

PANEL = re.compile(r"^\([a-z]\)\s+\S", re.I)
NUMERIC = re.compile(r"^(?:[-–—]|[<(~±−+]?\d[\d,.]*(?:[eE][-+]?\d+)?[%x×)]?)$")
NUMBERED_HEADING = re.compile(r"^\d{1,2}(?:\.\d{1,2})*\.?\s+[A-Za-z]")


@dataclass
class Caption:
    kind: str
    number: str | None
    continued: bool
    lines: list

    @property
    def box(self):
        return union(line.box for line in self.lines)


def is_line_after(previous, current, gap):
    return (previous.box and current.box and -1 <= current.box[1] - previous.box[3] <= gap
            and abs(previous.box[0] - current.box[0]) <= 30)


def find_captions(lines):
    visible = sorted((line for line in lines if line.box), key=lambda line: (line.box[1], line.box[0]))
    groups = {}
    for line in visible:
        groups.setdefault(line.block, []).append(line)
    captions, consumed = [], set()
    for line in visible:
        label = caption_match(line.text)
        if not label or id(line) in consumed:
            continue
        parts = [line]
        block = groups[line.block]
        for following in block[block.index(line) + 1:][:6]:
            if (caption_match(following.text) or PANEL.match(following.text)
                    or not is_line_after(parts[-1], following, max(5, line.size * 0.77))):
                break
            if (line.box[2] - line.box[0] < 65
                    or len(following.text.split()) < 2 and not parts[-1].text.endswith("-")):
                break
            parts.append(following)
        captions.append(Caption(*label, parts))
        consumed.update(map(id, parts))
    for line in lines:
        if not line.box and (label := caption_match(line.text)):
            captions.append(Caption(*label, [line]))
            consumed.add(id(line))
    return captions, consumed


def intersects_cells(line, bounds):
    if not line.box:
        return False
    x0, y0, x1, y1 = bounds
    center_x = (line.box[0] + line.box[2]) / 2
    return x0 - 1.5 <= center_x <= x1 + 1.5 and y0 - 1.5 <= midpoint(line.box) <= y1 + 1.5


def distance_to_caption(bounds, caption):
    x0, y0, x1, y1 = bounds
    cx0, cy0, cx1, cy1 = caption
    overlap = max(0, min(x1, cx1) - max(x0, cx0))
    if overlap < min(0.24 * (x1 - x0), 0.30 * (cx1 - cx0)):
        return float("inf")
    return max(y0 - cy1, cy0 - y1, 0)


def combine_words(parts):
    return " ".join(word[0] for word in parts), union(word[1] for word in parts)


def row_segments(row, word_height):
    groups = []
    for word in row:
        if groups:
            last = groups[-1][-1]
            gap = word[1][0] - last[1][2]
            both_numbers = NUMERIC.fullmatch(last[0]) and NUMERIC.fullmatch(word[0])
            allowed = max(2.0, word_height * 0.23) if both_numbers else max(4.2, word_height * 0.53)
        if not groups or gap > allowed:
            groups.append([])
        groups[-1].append(word)
    return [combine_words(group) for group in groups]


def cluster_rows(lines, panel, top, bottom):
    words = []
    for line in lines:
        for text, box in line.words:
            if top <= midpoint(box) <= bottom and panel[0] <= (box[0] + box[2]) / 2 < panel[1]:
                words.append((text, box))
    if not words:
        return [], 9
    font = median(word[1][3] - word[1][1] for word in words)
    return group_rows(words, lambda word: word[1], max(2, font * 0.42)), font


def find_column_template(segments, font, allow_two_rows):
    """Find consistent column edges in a contiguous group of data rows."""
    templates = []
    for i, row in enumerate(segments):
        if len(row) < 2 or len(row) > 35:
            continue
        numeric = sum(bool(NUMERIC.fullmatch(text)) for text, _ in row)
        if numeric == 0 and (len(row) < 2 or sum(len(text.split()) > 4 for text, _ in row)):
            continue
        # Labels are commonly left-aligned while numeric values are right-aligned.
        matches = [j for j in range(max(0, i - 18), min(len(segments), i + 19))
                   if len(segments[j]) == len(row)
                   and max(min(abs(cell[1][edge] - other[1][edge]) for edge in (0, 2))
                           for cell, other in zip(row, segments[j])) <= max(10, font * 1.12)]
        runs = []
        for j in matches:
            if not runs or j > runs[-1][-1] + 2:
                runs.append([])
            runs[-1].append(j)
        run = next(group for group in runs if i in group)
        minimum = 2 if (numeric or allow_two_rows) else 3
        if len(run) >= minimum:
            templates.append((len(run), len(row), numeric, i, run))
    if not templates:
        return None
    return max(templates, key=lambda item: (item[0] + min(item[1], 8) * .35 + bool(item[2]) * .5,
                                             item[2], -item[3]))


def sparse_tail(segments, last, columns, font):
    """Extend a confirmed grid into aligned rows with deliberately blank cells."""
    tail, pending_label, confirmations = last, False, 0
    for index in range(last + 1, len(segments)):
        row = segments[index]
        if not row:
            break
        if len(row) == 1 and row[0][0].endswith(":") and not pending_label:
            pending_label = True
            continue
        if not 2 <= len(row) < len(columns) or not any(NUMERIC.fullmatch(text) for text, _ in row):
            break
        matches = [
            min(range(len(columns)), key=lambda col: min(
                abs(box[0] - columns[col][0]), abs(box[2] - columns[col][1])))
            for _, box in row
        ]
        if sorted(set(matches)) != matches or matches[0] != 0:
            break
        if any(min(abs(box[0] - columns[col][0]), abs(box[2] - columns[col][1])) > max(8, font)
               for (_, box), col in zip(row, matches)):
            break
        tail = index
        pending_label = False
        confirmations += 1
    return tail if confirmations >= 2 else last


def enrich_spanning_headers(values, boxes, columns, candidates, indices, run, below):
    """Use a band of subheaders to recognize a centered group label above it."""
    for row in range(len(values) - 1):
        if not (indices[row] < run[0] if below else indices[row] > run[-1]):
            continue
        if not (indices[row + 1] < run[0] if below else indices[row + 1] > run[-1]):
            continue
        groups = []
        for col, box in enumerate(boxes[row + 1]):
            if box:
                if not groups or col != groups[-1][-1] + 1:
                    groups.append([])
                groups[-1].append(col)
        for group in groups:
            if len(group) < 2:
                continue
            lo, hi = group[0], group[-1]
            start, end = columns[lo][0], columns[hi][1]
            overlaps = [
                col for col, box in enumerate(boxes[row]) if box and
                start <= (box[0] + box[2]) / 2 <= end
            ]
            if len(overlaps) != 1 or (boxes[row][lo] and lo != overlaps[0]):
                continue
            col = overlaps[0]
            box = boxes[row][col]
            if abs((box[0] + box[2]) / 2 - (start + end) / 2) > (end - start) * .19:
                continue
            candidates[:] = [item for item in candidates
                             if (item["row"], item["column"]) != (row, col)]
            candidates.append({"row": row, "column": lo, "possible_colspan": hi - lo + 1,
                               "text": values[row][col], "bbox": list(box), "kind": "header"})
            if col != lo:
                values[row][lo], values[row][col] = values[row][col], None
                boxes[row][lo], boxes[row][col] = box, None


def coord_grid(lines, panel, caption, below=True, label=None):
    cy0, cy1 = caption.box[1], caption.box[3]
    if label:
        cy1 = label.box[3]
    top, bottom = (cy1, cy1 + 260) if below else (max(0, cy0 - 260), cy0)
    rows, font = cluster_rows(lines, panel, top, bottom)
    if len(rows) < 2:
        return None
    y_positions = [midpoint(union(word[1] for word in row)) for row in rows]
    if not below:
        rows.reverse()
        y_positions.reverse()
    selected = []
    for i, row in enumerate(rows):
        if selected and abs(y_positions[i] - y_positions[i - 1]) > max(20, font * 2.4):
            break
        segments = row_segments(row, font)
        if (len(segments) == 1 and (len(segments[0][0].split()) >= 10 or
                                   NUMBERED_HEADING.match(segments[0][0]))) or (
            len(row) >= 13 and len(segments) <= 2 and
            max(len(text.split()) for text, _ in segments) >= 9
        ):
            break
        selected.append(segments)
        if len(selected) >= 70:
            break
    template = find_column_template(selected, font, bool(label))
    if not template:
        return None
    _, count, numeric, _, run = template
    first, last = run[0], run[-1]
    if abs(y_positions[first] - (cy1 if below else cy0)) > max(88, font * 8):
        return None
    aligned = [selected[j] for j in run]
    columns = [
        (median(row[i][1][0] for row in aligned), median(row[i][1][2] for row in aligned))
        for i in range(count)
    ]
    last = sparse_tail(selected, last, columns, font)
    while first > 0 and run[0] - first < 4 and abs(y_positions[first] - y_positions[first - 1]) <= max(
        21, font * 2.7
    ):
        preceding = selected[first - 1]
        if len(preceding) == 1:
            text, box = preceding[0]
            if len(text.split()) > 7 or box[0] > columns[-1][1] + font * 2:
                break
        first -= 1
    if not below:
        indices = list(range(last, first - 1, -1))
    else:
        indices = list(range(first, last + 1))
    values, boxes, header_candidates = [], [], []
    for idx in indices:
        cells = [[] for _ in range(count)]
        if idx in run:
            for target, segment in zip(cells, selected[idx]):
                target.append(segment)
        else:
            is_header = idx < run[0] if below else idx > run[-1]
            for text, box in selected[idx]:
                middle = (box[0] + box[2]) / 2
                overlaps = [i for i, (start, end) in enumerate(columns)
                            if min(box[2], end) - max(box[0], start) > 0.5]
                if not overlaps:
                    overlaps = [min(range(count), key=lambda i: (
                        abs((columns[i][0] + columns[i][1]) / 2 - middle)
                    ))]
                col = overlaps[0]
                if len(overlaps) > 1:
                    header_candidates.append({"row": len(values), "column": col,
                                              "possible_colspan": overlaps[-1] - col + 1,
                                              "text": text, "bbox": list(box),
                                              "kind": "header" if is_header else "spanning_cell"})
                cells[col].append((text, box))
        values.append([" ".join(part[0] for part in cell) if cell else None for cell in cells])
        boxes.append([union(part[1] for part in cell) for cell in cells])
    enrich_spanning_headers(values, boxes, columns, header_candidates, indices, run, below)
    bbox = union(box for row in boxes for box in row)
    return {"bbox": bbox, "rows": values, "cell_boxes": boxes,
            "method": "coordinate_grid", "span_candidates": header_candidates,
            "column_extents": columns,
            "confidence": (0.78 if numeric else 0.65) - (0.05 if header_candidates else 0),
            "panel": label.text if label else None, "panel_bbox": list(label.box) if label else None}


def candidate_grids(page, caption, lines, gutters):
    if not caption.box or not page.width:
        return []
    cap = caption.box
    native = [table for table in page.native_tables if len(table["rows"]) >= 2 and
              max(map(len, table["rows"]), default=0) >= 2 and
              distance_to_caption(table["bbox"], cap) <= 55 and
              (table["bbox"][3] <= cap[1] + 2 or table["bbox"][1] >= cap[3] - 2)]
    if native:
        best = min(native, key=lambda table: distance_to_caption(table["bbox"], cap))
        return [table for table in native if abs(table["bbox"][1] - best["bbox"][1]) < 18 and
                table["bbox"][0] < cap[2] + 18 and table["bbox"][2] > cap[0] - 18]
    panel_labels = sorted(
        [line for line in lines if PANEL.match(line.text) and line.box and
         0 <= line.box[1] - cap[3] <= 30], key=lambda line: (line.box[1], line.box[0])
    )
    if len(panel_labels) >= 2:
        labels = sorted([line for line in panel_labels
                         if abs(line.box[1] - panel_labels[0].box[1]) <= 7],
                        key=lambda line: line.box[0])
        if len(labels) >= 2:
            cuts = [max(0, labels[0].box[0] - 10)]
            for line in labels[1:]:
                cuts.append(line.box[0] - 3)
            cuts.append(min(page.width, max(cap[2] + 35, labels[-1].box[2] + 70)))
            out = [coord_grid(lines, panel, caption, label=label)
                   for panel, label in zip(zip(cuts, cuts[1:]), labels)]
            if any(out):
                return [grid for grid in out if grid]
    # A short caption can head a full-width grid. Restrict it to a column only
    # when neighboring prose supports that gutter.
    cuts = [x for x, top, bottom in gutters if top - 65 <= midpoint(cap) <= bottom + 65
            and not spans_cut(cap, x)]
    panel = (max((x for x in cuts if x < cap[0]), default=0),
             min((x for x in cuts if x > cap[2]), default=page.width))
    grids = [grid for below in (True, False)
             if (grid := coord_grid(lines, panel, caption, below=below))]
    return [min(grids, key=lambda grid: distance_to_caption(grid["bbox"], cap))] if grids else []


def tables_on_page(page, captions, lines):
    """Associate grids with captions and remove only lines covered by accepted grids."""
    gridded, consumed, barriers = {}, set(), []
    table_captions = [item for item in captions if item.kind == "table"]
    gutters = gutter_candidates(lines, page.width, page_size(lines)) if table_captions and page.width else []
    for caption in table_captions:
        candidates = [line for line in lines if id(line) not in consumed]
        grids = candidate_grids(page, caption, candidates, gutters)
        for grid in grids:
            for line in candidates:
                if intersects_cells(line, grid["bbox"]) or (
                    grid.get("panel_bbox") and line.box == tuple(grid["panel_bbox"])
                ):
                    consumed.add(id(line))
            barriers.append(Line("", grid["bbox"], "table"))
        gridded[id(caption)] = grids
    if not any(caption.kind == "table" for caption in captions):
        # Uncaptioned ruled grids still carry location and an explicit missing-caption flag.
        for grid in page.native_tables:
            if len(grid["rows"]) < 2 or max(map(len, grid["rows"]), default=0) < 2:
                continue
            gridded.setdefault(None, []).append(grid)
            consumed.update(id(line) for line in lines if intersects_cells(line, grid["bbox"]))
            barriers.append(Line("", grid["bbox"], "table"))
    return gridded, consumed, barriers


def markdown_grid(rows):
    if not rows:
        return ""
    def render(row):
        return "| " + " | ".join((value or "").replace("|", "\\|").replace("\n", "<br>")
                                 for value in row) + " |"

    return "\n".join([render(rows[0]), render(["---"] * len(rows[0])), *map(render, rows[1:])])


def native_cell_spans(boxes, row_index, col_index):
    box = boxes[row_index][col_index]
    if not box:
        return {}
    vertical = sum(box[1] + 1 < y < box[3] - 1 for y in {
        round(cell[1], 1) for row in boxes for cell in row if cell
    })
    horizontal = sum(box[0] + 1 < x < box[2] - 1 for x in {
        round(cell[0], 1) for row in boxes for cell in row if cell
    })
    return {"rowspan": 1 + vertical, "colspan": 1 + horizontal}


def build_table(page, source_id, local_id, grid, caption_unit, zones):
    if not grid:
        if caption_unit is None:
            raise ValueError("A table needs a detected grid or an anchored caption")
        column = caption_unit["column"]
        return source_unit(page, source_id, local_id, box=caption_unit["bbox"], column=column,
                           method=page.method, confidence=.40, number=caption_unit["number"],
                           continued=caption_unit["continued"], caption=caption_unit,
                           rows=[], cells=[], markdown="", review_required=True,
                           status="caption_only")
    bounds, method = grid["bbox"], grid["method"]
    column, _ = position(bounds, zones)
    conf = grid.get("confidence", .92)
    width = max(map(len, grid["rows"]))
    values = [[(str(value).strip() or None) if value is not None else None for value in row] +
              [None] * (width - len(row)) for row in grid["rows"]]
    bounds_rows = [row + [None] * (width - len(row)) for row in grid["cell_boxes"]]
    cells = []
    for ridx, row in enumerate(values):
        cells.append([])
        for cidx, val in enumerate(row):
            box = bounds_rows[ridx][cidx]
            if val is None and not box:
                cells[-1].append(None)
                continue
            # Native cells may be empty or merged. Null coordinate slots carry no evidence.
            cell = source_unit(page, source_id, f"{local_id}.r{ridx+1}c{cidx+1}", box=box,
                               column=column, confidence=conf, method=method, text=val)
            if method.endswith("_grid") and method != "coordinate_grid":
                cell.update(native_cell_spans(bounds_rows, ridx, cidx))
            cells[-1].append(cell)
    return source_unit(
        page, source_id, local_id, box=bounds, column=column, confidence=conf, method=method,
        number=caption_unit["number"] if caption_unit else None,
        continued=caption_unit["continued"] if caption_unit else False, caption=caption_unit,
        panel=grid.get("panel"), panel_bbox=grid.get("panel_bbox"), rows=values, cells=cells,
        status="structured", markdown=markdown_grid(values),
        span_candidates=grid.get("span_candidates", []),
        review_required=method == "coordinate_grid" or caption_unit is None,
    )


def link_table_fragments(tables):
    groups, by_number = [], {}
    for item in tables:
        number = item["number"]
        key = number.lower() if number else None
        group = by_number.get(key) if key else None
        if group is None and key is None and item["continued"] and groups:
            prior = groups[-1]
            if prior["last_page"] == item["page"] - 1:
                group = prior
        if group is not None and group["last_page"] < item["page"] - 1:
            group = None
        # Repeated number on the same page may be sibling panels. Across pages require
        # an explicit continuation label before linking fragments.
        if group is not None and (group["last_page"] == item["page"] or item["continued"]):
            if item["continued"] and group["last_page"] != item["page"]:
                item["continuation_of"] = group["block_ids"][-1]
        else:
            group = {"table_group": item["block_id"], "number": number,
                     "block_ids": [], "first_page": item["page"], "last_page": item["page"]}
            groups.append(group)
        group["block_ids"].append(item["block_id"])
        group["last_page"] = item["page"]
        if key:
            by_number[key] = group
        item["table_group"] = group["table_group"]
    return groups
