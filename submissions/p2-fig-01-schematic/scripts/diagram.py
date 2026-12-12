"""Deterministic, editable scientific diagrams and geometric validation."""
from __future__ import annotations

import heapq
import math
import re
import unicodedata
from collections import defaultdict
from functools import lru_cache
from xml.etree import ElementTree as ET

SVG_NS = "http://www.w3.org/2000/svg"
INKSCAPE_NS = "http://www.inkscape.org/namespaces/inkscape"
ET.register_namespace("", SVG_NS)
ET.register_namespace("inkscape", INKSCAPE_NS)

LAYERS = ("background", "groups", "edges", "nodes", "legend", "sources")
INK = "#192D3A"
MUTED = "#506371"
LINE = "#A7B6BF"
PAPER = "#FFFFFF"
EDGE_STYLES = {
    "activation": ("arrow", "#246844", "solid", "Activation"),
    "inhibition": ("bar", "#A83242", "solid", "Inhibition"),
    "causal": ("arrow", "#244D73", "solid", "Causal"),
    "containment": ("arrow", "#5A547F", "dotted", "Containment"),
    "parallel": ("", "#5F6873", "dotted", "Parallel"),
    "sequence": ("arrow", "#244D73", "dashed", "Sequence"),
    "directed": ("arrow", "#34576D", "solid", "Directed relationship"),
    "uncertain": ("", "#8D551F", "dotted", "Unresolved relationship"),
}
DASHES = {"solid": "none", "dashed": "8 5", "dotted": "2 5"}
FONT = "Arial, Noto Sans CJK SC, sans-serif"
MARGIN = 34
NODE_GAP = 96
ROW_GAP = 68
GROUP_GAP = 32
PANEL_PADDING = 22
HEADER_HEIGHT = 55
LEGEND_STEP = 60
SOURCE_STEP = 46


def key(item, kind):
    return f"{kind}-{item}"


def s(tag):
    return f"{{{SVG_NS}}}{tag}"


def svg_element(parent, tag, **attributes):
    attributes = {
        name.rstrip("_").replace("_", "-"): str(value)
        for name, value in attributes.items() if value is not None
    }
    return ET.SubElement(parent, s(tag), attributes)


def color(value, default=LINE):
    named = {
        "red": "#CD3443", "blue": "#2869A0", "green": "#2A785B",
        "orange": "#B76A26", "purple": "#76558F", "gray": "#6A7580",
        "grey": "#6A7580", "black": "#000000", "white": "#FFFFFF",
        "yellow": "#AF8010", "teal": "#268080", "pink": "#BB5578",
    }
    value = str(value or "")
    if re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        return value.upper()
    if re.fullmatch(r"#[0-9a-fA-F]{3}", value):
        return "#" + "".join(char * 2 for char in value[1:].upper())
    return named.get(value.casefold(), default)


def tint(hex_value, strength=0.09):
    return "#" + "".join(
        f"{round(255 + (int(hex_value[index:index + 2], 16) - 255) * strength):02X}"
        for index in (1, 3, 5)
    )


def advance(value, size, bold=False):
    """Conservative typographic width estimate, including wide CJK glyphs."""
    total = 0.0
    for char in str(value):
        if unicodedata.combining(char) or unicodedata.category(char) == "Cf":
            continue
        if unicodedata.east_asian_width(char) in ("F", "W"):
            total += 1.03
        elif char in "MW@%&":
            total += 0.94
        elif char in "ijlI.,:;!|' `":
            total += 0.34
        elif char.isupper():
            total += 0.74
        else:
            total += 0.64
    return total * size * (1.07 if bold else 1.0)


def wrap(text, width, size, bold=False):
    lines = []
    for line in str(text).splitlines() or [""]:
        current = ""
        for token in re.findall(r"[^\s\u2e80-\uffef]+|[\u2e80-\uffef]|\s+", line):
            if token.isspace():
                if current and not current.endswith(" "):
                    current += " "
                continue
            if current and advance(current + token, size, bold) > width:
                lines.append(current.rstrip())
                current = ""
            if advance(token, size, bold) <= width:
                current += token
                continue
            for char in token:
                if current and advance(current + char, size, bold) > width:
                    lines.append(current)
                    current = ""
                current += char
        if current.rstrip():
            lines.append(current.rstrip())
    return lines


def text_record(text, x, y, size, weight="normal", align="start", fill=INK):
    return {"text": str(text), "x": x, "y": y, "size": size,
            "weight": weight, "align": align, "fill": fill}


def text_box(record):
    width = advance(record["text"], record["size"], record["weight"] == "bold")
    x, y, size = record["x"], record["y"], record["size"]
    if record["align"] == "middle":
        x -= width / 2
    elif record["align"] == "end":
        x -= width
    return x, y - size, x + width, y + 0.27 * size


def labeled_rows(label, extra, width):
    rows = [(line, 15, "bold", INK) for line in wrap(label, width, 15, True)]
    rows.extend((line, 12, "normal", MUTED) for line in wrap(extra, width, 12))
    return rows


def node_extra(node):
    value = node.get("value")
    if value is None or value == "":
        return ""
    unit = str(node.get("unit") or "")
    return f"{value} {unit}".strip()


def node_size(node):
    label = str(node["label"])
    extra = node_extra(node)
    width = math.ceil(min(310, max(162, max(map(lambda line: advance(line, 15, True),
                                               label.splitlines() or [""])) + 37,
                                   advance(extra, 12) + 37)))
    rows = labeled_rows(label, extra, width - 34)
    height = max(66, 27 + sum(size + 6 for _, size, _, _ in rows))
    return width, height


def node_text(node, box, errors):
    width, height = box["w"], box["h"]
    rows = labeled_rows(node["label"], node_extra(node), width - 34)
    while rows and sum(size + 6 for _, size, _, _ in rows) + 18 > height:
        label_size, value_size = rows[0][1] - 1, max(9, rows[-1][1] - 1)
        if label_size < 10:
            errors.append(f"Label cannot fit source node {node['node_id']}")
            break
        rows = [(line, label_size, "bold", INK)
                for line in wrap(node["label"], width - 34, label_size, True)]
        rows.extend((line, value_size, "normal", MUTED)
                    for line in wrap(node_extra(node), width - 34, value_size))
    y = box["y"] + (height - sum(size + 6 for _, size, _, _ in rows)) / 2
    texts = []
    for text, size, weight, fill in rows:
        texts.append(text_record(text, box["x"] + width / 2, y + size, size,
                                 weight, "middle", fill))
        y += size + 6
    return texts


def rectangle(x, y, width, height):
    return {"x": x, "y": y, "w": width, "h": height}


def bounds(box, pad=0):
    return (box["x"] - pad, box["y"] - pad,
            box["x"] + box["w"] + pad, box["y"] + box["h"] + pad)


def overlap(first, second, tolerance=0.01):
    return (max(first[0], second[0]) < min(first[2], second[2]) - tolerance
            and max(first[1], second[1]) < min(first[3], second[3]) - tolerance)


def inside(inner, outer, tolerance=0.01):
    return (inner[0] >= outer[0] - tolerance and inner[1] >= outer[1] - tolerance
            and inner[2] <= outer[2] + tolerance and inner[3] <= outer[3] + tolerance)


def expand(box, pad):
    return box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad


def segment_hits(start, end, box):
    left, top, right, bottom = box
    if start[0] == end[0]:
        lo, hi = sorted((start[1], end[1]))
        return left < start[0] < right and lo < bottom and hi > top
    if start[1] == end[1]:
        lo, hi = sorted((start[0], end[0]))
        return top < start[1] < bottom and lo < right and hi > left
    return True


def path_hits(points, box):
    return any(segment_hits(start, end, box) for start, end in zip(points, points[1:]))


def panel_letter(index):
    result = ""
    number = index + 1
    while number:
        number, digit = divmod(number - 1, 26)
        result = chr(65 + digit) + result
    return result


def columns_for(nodes, edges):
    ids = [node["node_id"] for node in nodes]
    children = {item: [] for item in ids}
    indegrees = dict.fromkeys(ids, 0)
    for edge in edges:
        source, target = edge["source"], edge["target"]
        if (source != target and source in children and target in children
                and edge.get("directed", edge["kind"] not in ("parallel", "uncertain"))):
            children[source].append(target)
            indegrees[target] += 1
    if not any(children.values()):
        count = min(3, math.ceil(math.sqrt(len(ids)))) if ids else 1
        return [[ids[index::count] for index in range(count)]]

    ranks = dict.fromkeys(ids, 0)
    ready = [item for item in ids if indegrees[item] == 0]
    consumed = set()
    for item in ready:
        consumed.add(item)
        for child in children[item]:
            ranks[child] = max(ranks[child], ranks[item] + 1)
            indegrees[child] -= 1
            if indegrees[child] == 0:
                ready.append(child)
    remaining = [item for item in ids if item not in consumed]
    for index, item in enumerate(remaining):
        ranks[item] = max(ranks[item], index % 4)
    columns = []
    for rank in sorted(set(ranks.values())):
        columns.append([item for item in ids if ranks[item] == rank])
    return [columns[index:index + 4] for index in range(0, len(columns), 4)]


def arrange_nodes(nodes, edges):
    placed = {}
    sizes = {node["node_id"]: node_size(node) for node in nodes}
    width, next_y = 0, 0
    for columns in columns_for(nodes, edges):
        next_x = 0
        block_height = 0
        for column in columns:
            if not column:
                continue
            column_width = max(sizes[item][0] for item in column)
            y = next_y
            for item in column:
                item_width, item_height = sizes[item]
                placed[item] = rectangle(next_x + (column_width - item_width) / 2,
                                          y, item_width, item_height)
                y += item_height + ROW_GAP
            block_height = max(block_height, y - next_y - ROW_GAP)
            next_x += column_width + NODE_GAP
        width = max(width, next_x - NODE_GAP)
        next_y += block_height + ROW_GAP
    return placed, width, max(0, next_y - ROW_GAP)


def move_boxes(source, dx, dy):
    return {item: dict(box, x=box["x"] + dx, y=box["y"] + dy)
            for item, box in source.items()}


def arrange_sections(spec):
    group_rows = {group["group_id"]: group for group in spec.get("groups", [])}
    children = defaultdict(list)
    for group_id, group in group_rows.items():
        children[group.get("parent_id") or None].append(group_id)
    by_group = defaultdict(list)
    for node in spec["nodes"]:
        by_group[node.get("group_id") or None].append(node)
    errors = []

    def section(group_id, letter, ancestors):
        if group_id in ancestors:
            errors.append(f"Cyclic group hierarchy at {group_id}")
            return {}, {}, 0, 0
        node_boxes, width, height = arrange_nodes(by_group[group_id], spec["edges"])
        group = group_rows.get(group_id, {})
        label = str(group.get("label") or "Relationships")
        width = max(246, width + PANEL_PADDING * 2,
                    math.ceil(min(640, advance(label, 17, True) + 88)))
        node_boxes = move_boxes(node_boxes, PANEL_PADDING, HEADER_HEIGHT)
        next_y = HEADER_HEIGHT + height + (GROUP_GAP if height else 0)
        group_boxes = {}
        for child_id in children[group_id] if group_id is not None else []:
            child_nodes, child_groups, child_width, child_height = section(
                child_id, "", ancestors | {group_id})
            node_boxes.update(move_boxes(child_nodes, PANEL_PADDING, next_y))
            group_boxes.update(move_boxes(child_groups, PANEL_PADDING, next_y))
            width = max(width, child_width + PANEL_PADDING * 2)
            next_y += child_height + GROUP_GAP
        height = max(125, next_y - (GROUP_GAP if next_y > HEADER_HEIGHT else 0)
                     + PANEL_PADDING)
        box_id = key(group_id, "group") if group_id is not None else "panel-main"
        group_boxes[box_id] = dict(rectangle(0, 0, width, height), label=label,
                                   group_id=group_id, letter=letter)
        return node_boxes, group_boxes, width, height

    root_ids = list(children[None])
    if by_group[None] or not root_ids:
        root_ids.insert(0, None)
    sections = [section(group_id, panel_letter(index), set())
                for index, group_id in enumerate(root_ids)]
    group_boxes, node_boxes = {}, {}
    next_x, next_y, row_height, width = MARGIN, 0, 0, 0
    target_width = max(1050, max(section[2] for section in sections) + MARGIN * 2)
    for local_nodes, local_groups, section_width, section_height in sections:
        if next_x > MARGIN and next_x + section_width + MARGIN > target_width:
            next_y += row_height + GROUP_GAP
            next_x, row_height = MARGIN, 0
        node_boxes.update(move_boxes(local_nodes, next_x, next_y))
        group_boxes.update(move_boxes(local_groups, next_x, next_y))
        row_height = max(row_height, section_height)
        width = max(width, next_x + section_width + MARGIN)
        next_x += section_width + GROUP_GAP
    if len(node_boxes) != len(spec["nodes"]):
        errors.append("At least one node belongs to an unknown or cyclic group")
    if {box["group_id"] for box in group_boxes.values() if box["group_id"] is not None} != set(group_rows):
        errors.append("At least one group has an unknown or cyclic parent")
    return node_boxes, group_boxes, width, next_y + row_height, errors


def header_texts(box, errors, item):
    records = []
    font_size = 17
    offset = 54 if box["letter"] else 17
    width = box["w"] - offset - 15
    label = str(box["label"]).replace("\n", " ")
    while advance(label, font_size, True) > width and font_size > 10:
        font_size -= 1
    if advance(label, font_size, True) > width:
        errors.append(f"Panel label cannot fit {item}")
    if box["letter"]:
        records.append(text_record(box["letter"], box["x"] + 28, box["y"] + 29, 13,
                                   "bold", "middle", PAPER))
    records.append(text_record(label, box["x"] + offset, box["y"] + 32, font_size, "bold"))
    return records


def ports(box, offset):
    x, y, width, height = box["x"], box["y"], box["w"], box["h"]
    cy = y + height / 2 + min(height / 3, max(-height / 3, offset))
    cx = x + width / 2 + min(width / 3, max(-width / 3, offset))
    gap = 16
    return [
        ((x + width, cy), (x + width + gap, cy), 0),
        ((x, cy), (x - gap, cy), 0),
        ((cx, y + height), (cx, y + height + gap), 1),
        ((cx, y), (cx, y - gap), 1),
    ]


def strip_collinear(points):
    cleaned = []
    for point in points:
        if cleaned and point == cleaned[-1]:
            continue
        if len(cleaned) >= 2:
            aa, bb = cleaned[-2:]
            if (aa[0] == bb[0] == point[0] and min(aa[1], point[1]) <= bb[1] <= max(aa[1], point[1])
                    or aa[1] == bb[1] == point[1] and min(aa[0], point[0]) <= bb[0] <= max(aa[0], point[0])):
                cleaned.pop()
        cleaned.append(point)
    return [list(point) for point in cleaned]


def distance(first, second):
    return abs(first[0] - second[0]) + abs(first[1] - second[1])


def route(source, target, obstacles, extent, source_offset, target_offset,
          existing_routes, loop=False):
    obstacle_starts = [box for box in obstacles if box != bounds(source, 7)]
    obstacle_goals = [box for box in obstacles if box != bounds(target, 7)]
    starts = [port for port in ports(source, source_offset)
              if not any(segment_hits(port[0], port[1], box) for box in obstacle_starts)]
    goals = [port for port in ports(target, target_offset)
             if not any(segment_hits(port[0], port[1], box) for box in obstacle_goals)]
    channels = (defaultdict(list), defaultdict(list))
    for points in existing_routes:
        for start, end in zip(points, points[1:]):
            axis = int(start[0] == end[0])
            low, high = sorted((start[axis], end[axis]))
            channels[axis][start[1 - axis]].append((low, high))

    def shared_length(first, second, axis):
        low, high = sorted((first[axis], second[axis]))
        return sum(max(0, min(high, stop) - max(low, start))
                   for start, stop in channels[axis].get(first[1 - axis], []))
    xs = sorted({extent[0], extent[2], *(point[0] for box in obstacles for point in (box[:2], box[2:])),
                 *(point[0] for pair in starts + goals for point in pair[:2])})
    ys = sorted({extent[1], extent[3], *(point[1] for box in obstacles for point in (box[:2], box[2:])),
                 *(point[1] for pair in starts + goals for point in pair[:2])})
    xs = [value for value in xs if extent[0] <= value <= extent[2]]
    ys = [value for value in ys if extent[1] <= value <= extent[3]]
    x_indexes = {value: index for index, value in enumerate(xs)}
    y_indexes = {value: index for index, value in enumerate(ys)}

    def indexes(point):
        return x_indexes.get(point[0]), y_indexes.get(point[1])

    @lru_cache(maxsize=None)
    def relevant(axis, coordinate):
        return tuple(box for box in obstacles if box[axis] < coordinate < box[axis + 2])

    def clear(first, second, axis):
        coordinate = first[1 - axis]
        return not any(segment_hits(first, second, box)
                       for box in relevant(1 - axis, coordinate))

    starts_by_state = {}
    goals_by_point = defaultdict(list)
    queue, came_from, costs = [], {}, {}
    for index, (endpoint, outside, axis) in enumerate(starts):
        x, y = indexes(outside)
        if x is None or y is None:
            continue
        if not inside((*outside, *outside), extent):
            continue
        state = (x, y, axis, index if loop else 0)
        cost = 16 + index * 0.1
        starts_by_state[state] = endpoint
        costs[state] = cost
        heapq.heappush(queue, (cost, state))
    for index, (endpoint, outside, axis) in enumerate(goals):
        x, y = indexes(outside)
        if x is not None and y is not None:
            goals_by_point[x, y].append((endpoint, axis, index))

    cheapest = math.inf
    winner = None
    while queue:
        cost, state = heapq.heappop(queue)
        if cost != costs.get(state) or cost >= cheapest:
            continue
        ix, iy, axis, start_side = state
        here = (xs[ix], ys[iy])
        for endpoint, terminal_axis, end_side in goals_by_point[ix, iy]:
            if loop and (starts[start_side][2] == terminal_axis or state not in came_from):
                continue
            prior = came_from.get(state)
            if prior and terminal_axis == axis:
                before = (xs[prior[0]], ys[prior[1]])
                if (before[axis] - here[axis]) * (endpoint[axis] - here[axis]) > 0:
                    continue
            total = cost + 16 + end_side * 0.1 + (24 if terminal_axis != axis else 0)
            if total < cheapest:
                winner, cheapest = (state, endpoint), total
        for dx, dy, next_axis in ((1, 0, 0), (-1, 0, 0), (0, 1, 1), (0, -1, 1)):
            nx, ny = ix + dx, iy + dy
            if not (0 <= nx < len(xs) and 0 <= ny < len(ys)):
                continue
            there = (xs[nx], ys[ny])
            if state in starts_by_state and axis == next_axis:
                endpoint = starts_by_state[state]
                if (endpoint[axis] - here[axis]) * (there[axis] - here[axis]) > 0:
                    continue
            if not clear(here, there, next_axis):
                continue
            next_state = (nx, ny, next_axis, start_side)
            total = cost + distance(here, there) + (24 if axis != next_axis else 0)
            total += 2.5 * shared_length(here, there, next_axis)
            if total < costs.get(next_state, math.inf):
                came_from[next_state] = state
                costs[next_state] = total
                heapq.heappush(queue, (total, next_state))
    if winner is None:
        return []
    state, endpoint = winner
    points = [endpoint]
    while state in came_from:
        points.append((xs[state[0]], ys[state[1]]))
        state = came_from[state]
    points.extend([(xs[state[0]], ys[state[1]]), starts_by_state[state]])
    return strip_collinear(reversed(points))


def edge_text(label, points, boxes, routes, extent):
    for size, width in ((12, 170), (12, 100), (12, 65), (11, 60), (10, 48)):
        rows = wrap(label, width, size)
        if rows and points:
            records = place_edge_text(rows, size, points, boxes, routes, extent)
            if records:
                return records
    return []


def place_edge_text(rows, size, points, boxes, routes, extent):
    width = max(advance(row, size) for row in rows)
    height = len(rows) * 17
    segments = sorted(zip(points, points[1:]), key=lambda pair: -distance(*pair))
    for start, end in segments:
        length = max(1, distance(start, end))
        intervals = max(4, math.ceil(length / 18))
        fractions = sorted((i / intervals for i in range(1, intervals)),
                           key=lambda item: abs(item - .5))
        for fraction in fractions:
            x = start[0] + (end[0] - start[0]) * fraction
            y = start[1] + (end[1] - start[1]) * fraction
            if start[1] == end[1]:
                places = [(x, top) for gap in (5, 14, 24, 38, 52)
                          for top in (y - height - gap, y + gap)]
            else:
                places = [(cx, y - height / 2) for gap in (8, 16, 27, 41, 55)
                          for cx in (x + width / 2 + gap, x - width / 2 - gap)]
            for cx, ty in places:
                box = (cx - width / 2 - 4, ty - 3, cx + width / 2 + 4, ty + height + 3)
                if not inside(box, extent):
                    continue
                if any(overlap(box, obstacle) for obstacle in boxes):
                    continue
                if any(path_hits(other, box) for other in (*routes, points)):
                    continue
                return [text_record(row, cx, ty + size + index * 17, size,
                                    align="middle", fill=MUTED)
                        for index, row in enumerate(rows)]
    return []


def same_connection(edge, previous):
    return all(edge.get(name) == previous.get(name) for name in ("source", "target"))


def edge_routes(spec, layout, previous, errors):
    nodes, groups = layout["nodes"], layout["groups"]
    extent = (14, layout["title_end"], layout["width"] - 14, layout["chart_end"] + 9)
    headers = [expand(text_box(text), 5) for group in groups.values() for text in group["texts"]]
    boxes = {node_id: bounds(box, 7) for node_id, box in nodes.items()}
    retained = {}
    all_edges = {edge["edge_id"]: edge for edge in spec["edges"]}
    for edge_id, old in (previous or {}).get("edges", {}).items():
        edge = all_edges.get(edge_id)
        if edge and same_connection(edge, old) and old["points"]:
            old_label = old.get("label") == edge.get("label")
            retained[edge_id] = dict(old, texts=old["texts"] if old_label else [])
    for edge_id, data in retained.items():
        endpoints = {all_edges[edge_id]["source"], all_edges[edge_id]["target"]}
        other_boxes = [box for node_id, box in boxes.items() if node_id not in endpoints]
        if any(path_hits(data["points"], box) for box in headers + other_boxes):
            data["points"] = []
            data["texts"] = []
    occupied = list(headers)
    occupied.extend(expand(text_box(text), 4) for data in retained.values()
                    for text in data["texts"])
    plotted = [data["points"] for data in retained.values() if data["points"]]
    result = {}
    per_node = defaultdict(int)
    offsets = (0, -9, 9, -18, 18, -22, 22)
    for edge in spec["edges"]:
        edge_id, start, end = edge["edge_id"], edge["source"], edge["target"]
        if start not in nodes or end not in nodes:
            errors.append(f"Unknown endpoint for {edge_id}")
            continue
        old = retained.get(edge_id, {})
        points = old.get("points")
        source_offset = offsets[per_node[start] % len(offsets)]
        per_node[start] += 1
        target_offset = offsets[per_node[end] % len(offsets)]
        per_node[end] += 1
        if not points:
            points = route(nodes[start], nodes[end], list(boxes.values()) + occupied,
                           extent, source_offset, target_offset, plotted, start == end)
            if len(points) < 2:
                errors.append(f"No obstacle-free route for {edge_id}")
            plotted.append(points)
        label = edge.get("label")
        records = old.get("texts", [])
        if label and not records:
            records = edge_text(label, points, list(boxes.values()) + occupied, plotted, extent)
            if not records:
                errors.append(f"Label cannot avoid obstacles for {edge_id}")
            occupied.extend(expand(text_box(text), 4) for text in records)
        result[edge_id] = {"points": points, "source": start, "target": end,
                           "kind": edge["kind"], "label": label, "texts": records}
    return result


def style_for_edge(edge, categories=None):
    marker, stroke, style, _ = EDGE_STYLES.get(str(edge["kind"]), EDGE_STYLES["directed"])
    if edge.get("directed") is False:
        marker = ""
    category = (categories or {}).get(edge.get("category"))
    if category:
        stroke = color(category.get("color"), stroke)
        style = category.get("linestyle", style)
    return marker, stroke, style


def legend_items(spec):
    items = []
    for category in spec.get("categories", []):
        label = str(category.get("label") or category["category_id"])
        values = ", ".join(str(value) for value in category.get("values", []))
        if values:
            label += "  ·  " + values
        items.append({"id": key(category["category_id"], "legend-category"),
                      "label": label, "category": category["category_id"],
                      "color": color(category.get("color")),
                      "linestyle": category.get("linestyle", "solid"), "marker": ""})
    # Include each actually rendered semantic stroke at least once.
    _, categories = references(spec)
    used = set()
    for edge in spec["edges"]:
        marker, stroke, style = style_for_edge(edge, categories)
        category = edge.get("category")
        style_key = (edge["kind"], marker, stroke, style, category)
        if style_key in used:
            continue
        used.add(style_key)
        label = EDGE_STYLES.get(edge["kind"], EDGE_STYLES["directed"])[3]
        item_id = key(edge["kind"], "legend-edge")
        if category:
            label = f"{label}  ·  {categories.get(category, {}).get('label', category)}"
            item_id += "-category-" + str(category)
        if any(item["id"] == item_id for item in items):
            item_id += "-undirected" if not marker else "-directed"
        items.append({"id": item_id, "label": label, "kind": edge["kind"], "color": stroke,
                      "edge_category": category, "linestyle": style, "marker": marker})
    return items


def auxiliary_layout(spec, layout, previous):
    width, chart_end = layout["width"], layout["chart_end"]
    cols = max(1, min(3, int((width - MARGIN * 2) / 245)))
    col_width = (width - MARGIN * 2) / cols
    legend_y = chart_end + 37
    items = legend_items(spec)
    old_slots = {item_id: item["slot"] for item_id, item in (previous or {}).get("legend", {}).items()}
    next_slots = {item["id"]: old_slots[item["id"]] for item in items if item["id"] in old_slots}
    reserved = set(next_slots.values())
    for item in items:
        if item["id"] not in next_slots:
            slot = next(slot for slot in range(len(reserved) + 1) if slot not in reserved)
            reserved.add(slot)
            next_slots[item["id"]] = slot
    legend = {}
    for item in items:
        item_id = item["id"]
        slot = next_slots[item_id]
        x, y = MARGIN + slot % cols * col_width, legend_y + 28 + slot // cols * LEGEND_STEP
        size = 13
        rows = wrap(item["label"], col_width - 60, size)
        while len(rows) > 3 and size > 9:
            size -= 1
            rows = wrap(item["label"], col_width - 60, size)
        if len(rows) > 3:
            layout["errors"].append(f"Legend item cannot fit {item_id}")
        legend[item_id] = dict(item, slot=slot, x=x, y=y, texts=[
            text_record(row, x + 39, y + size / 2 + index * (size + 4), size)
            for index, row in enumerate(rows)
        ])
    min_source_y = legend_y + 22 + (max(reserved, default=-1) // cols + 1) * LEGEND_STEP + 22
    source_y = (previous or {}).get("source_y", min_source_y + LEGEND_STEP)
    if min_source_y > source_y:
        source_y = min_source_y
    source_locations = {}
    source_slots = {}
    source_cols = 2 if width >= 680 else 1
    source_col_width = (width - MARGIN * 2) / source_cols
    source_labels = {}
    for source in spec.get("sources", []):
        path = source.get("name") or str(source.get("path") or source["source_id"]).rsplit("/", 1)[-1]
        source_labels[key(source["source_id"], "source")] = f"{source['source_id']}  {path}"
    if not source_labels:
        source_labels["source-unavailable"] = "No source file available"
    old_slots = (previous or {}).get("source_slots", {})
    source_slots.update({item: old_slots[item] for item in source_labels if item in old_slots})
    reserved = set(source_slots.values())
    for item_id, label in source_labels.items():
        if item_id not in source_slots:
            slot = next(slot for slot in range(len(reserved) + 1) if slot not in reserved)
            reserved.add(slot)
            source_slots[item_id] = slot
        slot = source_slots[item_id]
        x = MARGIN + slot % source_cols * source_col_width
        top = source_y + 25 + slot // source_cols * SOURCE_STEP
        size = 11
        rows = wrap(label, source_col_width - 18, size)
        while len(rows) > 3 and size > 9:
            size -= 1
            rows = wrap(label, source_col_width - 18, size)
        if len(rows) > 3:
            layout["errors"].append(f"Source label exceeds space for {item_id}")
        source_locations[item_id] = [
            text_record(row, x, top + index * (size + 4), size, fill=MUTED)
            for index, row in enumerate(rows)
        ]
    occupied_rows = max(reserved, default=0) // source_cols + 1
    source_end = source_y + 25 + occupied_rows * SOURCE_STEP
    layout.update(legend=legend, legend_y=legend_y, source_y=source_y, source_slots=source_slots,
                  source_texts=source_locations)
    natural_height = math.ceil(source_end + 14 + 2 * SOURCE_STEP)
    height = (previous or {}).get("height", natural_height)
    if height < source_end + 14:
        height = natural_height
    layout["height"] = height


def reserve_nodes(rows, nodes, groups, definitions, previous):
    """Try existing whitespace first, then extend a panel without moving old boxes."""
    width, bottom = previous["width"], previous["chart_end"]
    routes = list(previous["edges"].values())
    for identity, row in rows.items():
        group = row.get("group_id")
        panel = key(group, "group") if group else "panel-main"
        if panel not in groups:
            if group:
                raise ValueError("Missing group layout")
            groups[panel] = dict(rectangle(MARGIN, bottom+GROUP_GAP, 246, 143),
                                 group_id=None, letter=panel_letter(sum(bool(g["letter"]) for g in groups.values())),
                                 label="Relationships")
        box = groups[panel]
        ancestors = [panel]
        while group and definitions[group].get("parent_id"):
            group = definitions[group]["parent_id"]
            ancestors.append(key(group, "group"))
        if identity in nodes:
            if not inside(bounds(nodes[identity]), bounds(box)):
                raise ValueError(f"Group reassignment would move protected node {identity}")
            continue
        w, h = node_size(row)
        x0, y0 = box["x"] + PANEL_PADDING, box["y"] + HEADER_HEIGHT
        blocked = [bounds(b, 22) for b in nodes.values()]
        blocked.extend(bounds(b, 12) for k, b in groups.items() if k not in ancestors)
        blocked.extend(expand(text_box(t), 6) for r in routes for t in r["texts"])
        xs = sorted({x0, *(b[2]+12 for b in blocked if b[2] >= x0)})
        ys = sorted({y0, *(b[3]+12 for b in blocked if b[3] >= y0)})
        choices = sorted(((max(0, x+w+PANEL_PADDING-bounds(box)[2]) +
                           max(0, y+h+PANEL_PADDING-bounds(box)[3]), y, x) for x in xs for y in ys))
        for _, y, x in choices:
            candidate = rectangle(x, y, w, h)
            if any(overlap(bounds(candidate), b) for b in blocked):
                continue
            if any(path_hits(r["points"], bounds(candidate, 9)) for r in routes):
                continue
            changes = {}
            right, low = x+w, y+h
            for k in ancestors:
                old = groups[k]
                right = max(bounds(old)[2], right+PANEL_PADDING)
                low = max(bounds(old)[3], low+PANEL_PADDING)
                changes[k] = dict(old, w=right-old["x"], h=low-old["y"])
            if any(overlap(bounds(new), bounds(other)) and not overlap(bounds(groups[k]), bounds(other))
                   for k, new in changes.items() for name, other in groups.items() if name not in ancestors):
                continue
            groups.update(changes)
            nodes[identity] = candidate
            width, bottom = max(width, right+MARGIN), max(bottom, low)
            break
        else:
            raise ValueError(f"No collision-free slot for {identity} with locked nodes and groups")
    return width, bottom


def plan(spec, previous=None):
    """Plan stable SVG-pixel coordinates, preserving source boxes and valid routes."""
    node_rows = {node["node_id"]: node for node in spec["nodes"]}
    group_rows = {group["group_id"]: group for group in spec.get("groups", [])}
    if previous:
        width = previous["width"]
        nodes = {item: dict(box) for item, box in previous["nodes"].items() if item in node_rows}
        groups = {item: dict(box) for item, box in previous["groups"].items()
                  if box.get("group_id") is None or box["group_id"] in group_rows}
        chart_end = previous["chart_end"]
        errors = []
        width, chart_end = reserve_nodes(node_rows, nodes, groups, group_rows, previous)
    else:
        nodes, groups, width, body_height, errors = arrange_sections(spec)
        width = max(700, math.ceil(width))
        chart_end = body_height

    title = str(spec.get("title") or spec.get("case_id") or "Scientific schematic")
    title_rows = wrap(title, width - MARGIN * 2, 27, True)
    title_texts = [text_record(line, MARGIN, 48 + index * 36, 27, "bold")
                   for index, line in enumerate(title_rows)]
    title_end = 48 + (len(title_rows) - 1) * 36 + 31
    if previous:
        if title_end > previous["title_end"]:
            errors.append("Updated title exceeds reserved header space")
        title_end = previous["title_end"]
    else:
        nodes = move_boxes(nodes, 0, title_end + 17)
        groups = move_boxes(groups, 0, title_end + 17)
        chart_end += title_end + 17
    for node_id, box in nodes.items():
        box["texts"] = node_text(node_rows[node_id], box, errors)
    for item, box in groups.items():
        if box["group_id"] is not None:
            box["label"] = str(group_rows[box["group_id"]]["label"])
        box["texts"] = header_texts(box, errors, item)
    layout = {"width": width, "nodes": nodes, "groups": groups, "chart_end": chart_end,
              "title_texts": title_texts, "title_end": title_end, "errors": errors}
    auxiliary_layout(spec, layout, previous)
    layout["edges"] = edge_routes(spec, layout, previous, errors)
    return layout


def evidence_attrs(item):
    anchor = item.get("anchor")
    if isinstance(anchor, dict):
        anchor = (anchor.get("locator") or anchor.get("line") or anchor.get("page")
                  or anchor.get("quote"))
    return {
        "data_source_id": item.get("source_id"),
        "data_anchor": anchor,
        "data_evidence": item.get("evidence_status", item.get("evidence")),
    }


def attach_mx_evidence(cell, model):
    for name, value in evidence_attrs(model).items():
        if value is not None:
            cell.set(name.replace("_", "-"), str(value))


def rect(parent, box, **attrs):
    return svg_element(parent, "rect", x=box["x"], y=box["y"],
                       width=box["w"], height=box["h"], **attrs)


def svg_text(parent, record, **attrs):
    element = svg_element(
        parent, "text", x=record["x"], y=record["y"], font_size=record["size"],
        font_family=FONT, font_weight=record["weight"], text_anchor=record["align"],
        fill=record["fill"], **attrs)
    element.text = record["text"]
    return element


def svg_texts(parent, records):
    for record in records:
        svg_text(parent, record)


def marker_id(marker, stroke):
    return "marker-" + marker + "-" + stroke[1:].lower()


def add_marker(defs, kind, stroke):
    definition = svg_element(defs, "marker", id=marker_id(kind, stroke),
                             viewBox="0 -6 10 12", markerWidth=10, markerHeight=12,
                             refX=9, refY=0, orient="auto", markerUnits="userSpaceOnUse")
    if kind == "bar":
        svg_element(definition, "path", d="M 8 -5 L 8 5", stroke=stroke,
                    stroke_width=2, fill="none")
    elif kind == "diamond":
        svg_element(definition, "path", d="M 1 0 L 5 -4 L 9 0 L 5 4 Z",
                    stroke=stroke, stroke_width=1.25, fill=PAPER)
    else:
        svg_element(definition, "path", d="M 0 -4 L 9 0 L 0 4 Z", fill=stroke)


def references(spec):
    groups = {item["group_id"]: item for item in spec.get("groups", [])}
    categories = {item["category_id"]: item for item in spec.get("categories", [])}
    return groups, categories


def ordered_groups(spec, layout):
    groups, _ = references(spec)

    def depth(pair):
        item = pair[1]["group_id"]
        path = set()
        while item in groups and item not in path:
            path.add(item)
            item = groups[item].get("parent_id")
        return len(path)

    return sorted(layout["groups"].items(), key=depth)


def group_style(item):
    stroke = color(item.get("color"))
    return stroke, tint(stroke, 0.065)


def node_style(node, categories):
    category = categories.get(node.get("category"))
    if category:
        stroke = color(category.get("color"))
        return stroke, tint(stroke), category.get("linestyle", "solid")
    return "#7E99A8", PAPER, "solid"


def edge_line(parent, points, marker, stroke, linestyle, **attrs):
    marker_reference = f"url(#{marker_id(marker, stroke)})" if marker else None
    return svg_element(
        parent, "polyline", points=" ".join(f"{x},{y}" for x, y in points),
        fill="none", stroke=stroke, stroke_width=2, stroke_linejoin="round",
        stroke_dasharray=DASHES.get(linestyle, "none"), marker_end=marker_reference, **attrs)


def svg(spec, layout):
    """Render native SVG text, editable groups, and native marker definitions."""
    width, height = layout["width"], layout["height"]
    root = ET.Element(s("svg"), {"version": "1.1", "width": str(width), "height": str(height),
                                 "viewBox": f"0 0 {width} {height}", "role": "img",
                                 "data-case-id": str(spec.get("case_id") or "")})
    title = svg_element(root, "title")
    title.text = str(spec.get("title") or spec.get("case_id") or "Scientific schematic")
    defs = svg_element(root, "defs", id="marker-definitions")
    groups, categories = references(spec)
    markers = {(marker, stroke) for marker, stroke, _ in
               (style_for_edge(edge, categories) for edge in spec["edges"]) if marker}
    markers.update((item["marker"], item["color"]) for item in layout["legend"].values()
                   if item["marker"])
    for marker, stroke in sorted(markers):
        add_marker(defs, marker, stroke)
    layers = {}
    for name in LAYERS:
        layer = svg_element(root, "g", id=key(name, "layer"))
        layer.set(f"{{{INKSCAPE_NS}}}groupmode", "layer")
        layer.set(f"{{{INKSCAPE_NS}}}label", name.title())
        layers[name] = layer

    background = layers["background"]
    rect(background, rectangle(0, 0, width, height), id="canvas", fill=PAPER)
    rect(background, rectangle(MARGIN, 20, 30, 3), fill="#2A667C")
    heading = svg_element(background, "g", id="figure-title")
    svg_texts(heading, layout["title_texts"])

    for item, box in ordered_groups(spec, layout):
        group = groups.get(box["group_id"], {})
        outline, fill = group_style(group)
        element = svg_element(layers["groups"], "g", id=item, data_group_id=box["group_id"],
                              data_parent_id=group.get("parent_id"))
        rect(element, box, class_="group-outline", rx=11, fill=fill, stroke=outline,
             stroke_width=1.3)
        if box["letter"]:
            rect(element, rectangle(box["x"] + 15, box["y"] + 11, 26, 24),
                 rx=5, fill="#285A70")
        svg_texts(element, box["texts"])

    for edge in spec["edges"]:
        edge_id = edge["edge_id"]
        route_info = layout["edges"].get(edge_id)
        if route_info is None:
            continue
        marker, stroke, linestyle = style_for_edge(edge, categories)
        element = svg_element(layers["edges"], "g", id=key(edge_id, "edge"),
                              data_edge_id=edge_id, data_source=edge["source"],
                              data_target=edge["target"], data_kind=edge["kind"],
                              data_category=edge.get("category"), **evidence_attrs(edge))
        if route_info["points"]:
            edge_line(element, route_info["points"], marker, stroke, linestyle)
        svg_texts(element, route_info["texts"])

    for node in spec["nodes"]:
        node_id = node["node_id"]
        box = layout["nodes"].get(node_id)
        if box is None:
            continue
        element = svg_element(layers["nodes"], "g", id=key(node_id, "node"),
                              data_node_id=node_id, data_type=node.get("type"),
                              data_group_id=node.get("group_id"),
                              data_category=node.get("category"), **evidence_attrs(node))
        stroke, fill, linestyle = node_style(node, categories)
        rect(element, box, class_="node-outline", rx=9, fill=fill, stroke=stroke,
             stroke_width=1.7, stroke_dasharray=DASHES.get(linestyle, "none"))
        svg_texts(element, box["texts"])

    legend = layers["legend"]
    if layout["legend"]:
        svg_text(legend, text_record("Legend", MARGIN, layout["legend_y"], 15, "bold"),
                 id="legend-title")
    for item in layout["legend"].values():
        element = svg_element(legend, "g", id=item["id"], data_category=item.get("category") or item.get("edge_category"),
                              data_kind=item.get("kind"))
        x, y = item["x"], item["y"]
        if "category" in item:
            rect(element, rectangle(x, y - 6, 27, 12), rx=2,
                 fill=tint(item["color"]), stroke=item["color"], stroke_width=2,
                 stroke_dasharray=DASHES.get(item["linestyle"], "none"))
        else:
            edge_line(element, [(x, y), (x + 28, y)], item["marker"],
                      item["color"], item["linestyle"])
        svg_texts(element, item["texts"])

    sources = layers["sources"]
    divider = layout["source_y"] - 16
    svg_element(sources, "line", x1=MARGIN, x2=width - MARGIN, y1=divider, y2=divider,
                stroke="#D7E0E5", stroke_width=1)
    svg_text(sources, text_record("Source files", MARGIN, layout["source_y"], 13, "bold"),
             id="source-title")
    for source_id, records in layout["source_texts"].items():
        element = svg_element(sources, "g", id=source_id)
        svg_texts(element, records)
    return root


def mx_attrs(style):
    return ";".join(f"{name}={value}" for name, value in style.items()) + ";"


def mx_vertex(root, item, label, parent, box, style):
    cell = ET.SubElement(root, "mxCell", {"id": item, "value": str(label), "vertex": "1",
                        "parent": parent, "style": mx_attrs(style)})
    ET.SubElement(cell, "mxGeometry", {"x": str(box["x"]), "y": str(box["y"]),
                                       "width": str(box["w"]), "height": str(box["h"]),
                                       "as": "geometry"})
    return cell


def mx_text(root, item, parent, record):
    text_bounds = text_box(record)
    text_style = {"shape": "text", "strokeColor": "none", "fillColor": "none",
                  "fontFamily": "Arial", "fontSize": record["size"], "fontColor": record["fill"],
                  "fontStyle": 1 if record["weight"] == "bold" else 0,
                  "align": "left", "verticalAlign": "middle", "spacing": 0,
                  "whiteSpace": "wrap", "html": 0}
    box = rectangle(text_bounds[0], text_bounds[1], max(6, text_bounds[2] - text_bounds[0] + 3),
                    text_bounds[3] - text_bounds[1])
    return mx_vertex(root, item, record["text"], parent, box, text_style)


def relative_box(box, parent):
    return dict(box, x=box["x"] - parent["x"], y=box["y"] - parent["y"])


def mx_dash(style, linestyle):
    if linestyle != "solid":
        style.update(dashed=1, dashPattern=DASHES.get(linestyle, DASHES["dashed"]))


def drawio(spec, layout):
    """Render an uncompressed diagrams.net project with real graph connections."""
    root = ET.Element("mxfile", {"host": "app.diagrams.net", "type": "device", "compressed": "false"})
    diagram = ET.SubElement(root, "diagram", {"id": "f01-schematic", "name": "Schematic"})
    graph = ET.SubElement(diagram, "mxGraphModel", {
        "grid": "0", "guides": "1", "connect": "1", "arrows": "1", "fold": "1",
        "page": "1", "pageScale": "1", "pageWidth": str(layout["width"]),
        "pageHeight": str(layout["height"]), "background": PAPER,
    })
    layer_root = ET.SubElement(graph, "root")
    ET.SubElement(layer_root, "mxCell", {"id": "0"})
    for index, name in enumerate(LAYERS, 1):
        layer_id = "1" if index == 1 else key(name, "layer")
        ET.SubElement(layer_root, "mxCell", {"id": layer_id, "value": name.title(), "parent": "0"})
    groups, categories = references(spec)
    for index, record in enumerate(layout["title_texts"]):
        mx_text(layer_root, f"figure-title-{index}", "1", record)

    for item, box in ordered_groups(spec, layout):
        group = groups.get(box["group_id"], {})
        outline, fill = group_style(group)
        parent_id = group.get("parent_id")
        parent = key(parent_id, "group") if parent_id else "layer-groups"
        geometry = relative_box(box, layout["groups"][parent]) if parent_id else box
        mx_vertex(layer_root, item, "", parent, geometry,
                  {"rounded": 1, "arcSize": 9, "container": 1, "collapsible": 0,
                   "recursiveResize": 0, "strokeColor": outline, "fillColor": fill,
                   "strokeWidth": 1.3, "html": 0})
        for index, record in enumerate(box["texts"]):
            # Include white panel letters on a dark draw.io shape.
            box_row = dict(record, x=record["x"] - box["x"], y=record["y"] - box["y"])
            if index == 0 and box["letter"]:
                mx_vertex(layer_root, item + "-panel", record["text"], item,
                          rectangle(15, 11, 26, 24),
                          {"rounded": 1, "arcSize": 20, "fillColor": "#285A70",
                           "strokeColor": "none", "fontColor": PAPER, "fontSize": 13,
                           "fontStyle": 1, "html": 0})
            else:
                mx_text(layer_root, item + "-title", item, box_row)

    for edge in spec["edges"]:
        edge_id = edge["edge_id"]
        if edge_id not in layout["edges"]:
            continue
        data = layout["edges"][edge_id]
        points = data["points"]
        marker, stroke, linestyle = style_for_edge(edge, categories)
        arrow = {"arrow": "classic", "bar": "dash", "diamond": "diamond"}.get(marker, "none")
        style = {"noEdgeStyle": 1, "orthogonal": 1, "rounded": 0, "strokeWidth": 2,
                 "strokeColor": stroke, "endArrow": arrow, "endFill": 0 if marker == "diamond" else 1,
                 "fontFamily": "Arial", "html": 0, "fontSize": 12, "fontColor": MUTED}
        mx_dash(style, linestyle)
        if points:
            for prefix, point, member in (("exit", points[0], "source"), ("entry", points[-1], "target")):
                box = layout["nodes"][edge[member]]
                style[prefix + "X"] = round((point[0] - box["x"]) / box["w"], 8)
                style[prefix + "Y"] = round((point[1] - box["y"]) / box["h"], 8)
                style[prefix + "Perimeter"] = 0
        cell = ET.SubElement(layer_root, "mxCell", {
            "id": key(edge_id, "edge"), "value": "", "parent": "layer-edges",
            "source": key(edge["source"], "node"), "target": key(edge["target"], "node"),
            "edge": "1", "style": mx_attrs(style),
        })
        attach_mx_evidence(cell, edge)
        geometry = ET.SubElement(cell, "mxGeometry", {"relative": "1", "as": "geometry"})
        waypoints = ET.SubElement(geometry, "Array", {"as": "points"})
        for x, y in points[1:-1]:
            ET.SubElement(waypoints, "mxPoint", {"x": str(x), "y": str(y)})
        for index, record in enumerate(data["texts"]):
            mx_text(layer_root, key(edge_id, "edge") + f"-label-{index}", "layer-edges", record)

    for node in spec["nodes"]:
        node_id = node["node_id"]
        box = layout["nodes"].get(node_id)
        if box is None:
            continue
        group = node.get("group_id")
        parent = key(group, "group") if group else "layer-nodes"
        geometry = relative_box(box, layout["groups"][parent]) if group else box
        stroke, fill, linestyle = node_style(node, categories)
        style = {"rounded": 1, "arcSize": 13, "whiteSpace": "wrap", "html": 0,
                 "fontFamily": "Arial", "fontColor": INK, "fontSize": max(
                     (record["size"] for record in box["texts"]), default=15),
                 "align": "center", "verticalAlign": "middle", "spacing": 9,
                 "strokeWidth": 1.7, "strokeColor": stroke, "fillColor": fill}
        mx_dash(style, linestyle)
        cell = mx_vertex(layer_root, key(node_id, "node"),
                         "\n".join(record["text"] for record in box["texts"]), parent, geometry, style)
        if group:
            cell.set("data-group-id", str(group))
        attach_mx_evidence(cell, node)
    if layout["legend"]:
        mx_text(layer_root, "legend-title", "layer-legend",
                text_record("Legend", MARGIN, layout["legend_y"], 15, "bold"))
    for item in layout["legend"].values():
        x, y = item["x"], item["y"]
        if "category" in item:
            style = {"strokeColor": item["color"], "fillColor": tint(item["color"]),
                     "rounded": 1, "strokeWidth": 2}
            mx_dash(style, item["linestyle"])
            mx_vertex(layer_root, item["id"], "", "layer-legend", rectangle(x, y - 6, 27, 12), style)
        else:
            glyph = {"arrow": "→", "bar": "⊣", "diamond": "◇"}.get(item["marker"], "━")
            mx_text(layer_root, item["id"], "layer-legend",
                    text_record(glyph, x, y + 7, 22, "bold", fill=item["color"]))
        for index, record in enumerate(item["texts"]):
            mx_text(layer_root, item["id"] + f"-label-{index}", "layer-legend", record)

    mx_text(layer_root, "source-title", "layer-sources",
            text_record("Source files", MARGIN, layout["source_y"], 13, "bold"))
    for source_id, records in layout["source_texts"].items():
        for index, record in enumerate(records):
            mx_text(layer_root, source_id + f"-line-{index}", "layer-sources", record)
    return root


NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
TRANSLATE = re.compile(rf"translate\(\s*({NUMBER})(?:\s*,?\s+|\s*,\s*)?({NUMBER})?\s*\)")


def values(element, *names, default=None):
    output = []
    for name in names:
        value = element.get(name, default)
        number = float(str(value).removesuffix("px"))
        if not math.isfinite(number):
            raise ValueError(f"Non-finite coordinate {name}")
        output.append(number)
    return output


def presentation(element):
    style = dict(element.attrib)
    for item in element.attrib.get("style", "").split(";"):
        name, separator, value = item.partition(":")
        if separator:
            style[name.strip()] = value.strip()
    return style


def same_coords(first, second, tol=0.011):
    return len(first) == len(second) and all(abs(a - b) <= tol for a, b in zip(first, second))


def shape_box(element, tag):
    if tag == "rect":
        x, y, width, height = values(element, "x", "y", "width", "height", default="0")
        if width < 0 or height < 0:
            raise ValueError("Negative shape dimensions")
        return x, y, x + width, y + height
    if tag in ("circle", "ellipse"):
        rx, ry = (values(element, "r") * 2 if tag == "circle" else values(element, "rx", "ry"))
        x, y = values(element, "cx", "cy", default="0")
        return x - rx, y - ry, x + rx, y + ry
    if tag == "line":
        x1, y1, x2, y2 = values(element, "x1", "y1", "x2", "y2", default="0")
        return min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)
    points = points_from_svg(element)
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def points_from_svg(element):
    raw = re.findall(NUMBER, element.get("points", ""))
    if len(raw) < 4 or len(raw) % 2:
        raise ValueError("Invalid point list")
    numbers = [float(item) for item in raw]
    if not all(math.isfinite(item) for item in numbers):
        raise ValueError("Non-finite point coordinate")
    return list(zip(numbers[::2], numbers[1::2]))


def path_bounds(element):
    tokens = re.findall(r"[A-Za-z]|" + NUMBER, element.get("d", ""))
    counts = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "Q": 4, "Z": 0}
    points = []
    cursor = start = (0.0, 0.0)
    index, command = 0, ""
    while index < len(tokens):
        if tokens[index].isalpha():
            command = tokens[index]
            index += 1
        kind = command.upper()
        if kind not in counts:
            raise ValueError(f"Unsupported path command {command}")
        count = counts[kind]
        if kind == "Z":
            points.extend((cursor, start))
            cursor, command = start, ""
            continue
        limit = index + count
        if limit > len(tokens):
            raise ValueError("Invalid path coordinates")
        numbers = [float(item) for item in tokens[index:limit]]
        dx, dy = cursor if command.islower() else (0, 0)
        if kind == "H":
            new_points = [(numbers[0] + dx, cursor[1])]
        elif kind == "V":
            new_points = [(cursor[0], numbers[0] + dy)]
        else:
            new_points = [(numbers[offset] + dx, numbers[offset + 1] + dy)
                          for offset in range(0, count, 2)]
        points.extend(new_points)
        cursor, index = new_points[-1], limit
        if kind == "M":
            start = cursor
            command = "l" if command.islower() else "L"
    if not points:
        raise ValueError("Empty path")
    if not all(math.isfinite(coordinate) for point in points for coordinate in point):
        raise ValueError("Non-finite path coordinate")
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def shift_bounds(box, dx, dy):
    return (box[0] + dx, box[1] + dy, box[2] + dx, box[3] + dy)


def inspect_svg_geometry(svg_root, extent, errors):
    """Read actual graphics, including ordinary presentation attributes and translates."""
    texts, shapes, shifts, styles = [], {}, {}, {}
    inherited = {"font-family", "font-size", "font-weight", "stroke", "stroke-width", "fill",
                 "stroke-dasharray", "text-anchor", "marker-end", "visibility"}
    ignored = {"defs", "metadata", "desc", "title"}

    def visit(element, dx, dy, prior, owner):
        tag = element.tag.rsplit("}", 1)[-1]
        element_id = element.get("id")
        owner = element_id or owner
        if tag in ignored:
            return
        style = prior | presentation(element)
        if style.get("display") == "none" or style.get("visibility") in ("hidden", "collapse"):
            return
        try:
            transform = element.get("transform")
            if transform:
                match = TRANSLATE.fullmatch(transform.strip())
                if match is None:
                    raise ValueError(f"Unsupported transform {transform}")
                dx += float(match[1])
                dy += float(match[2] or 0)
            shifts[element] = (dx, dy)
            styles[element] = style
            if tag == "text":
                if list(element):
                    raise ValueError("Nested SVG text is unsupported")
                size = float(str(style.get("font-size", "16")).removesuffix("px"))
                if not math.isfinite(size) or size <= 0:
                    raise ValueError("Invalid text size")
                x, y = values(element, "x", "y", default=0)
                weight = style.get("font-weight", "normal")
                record = text_record(element.text or "", x + dx, y + dy, size,
                                     "bold" if weight in ("bold", "700", "800", "900") else "normal",
                                     style.get("text-anchor", "start"))
                box = text_box(record)
                texts.append((element, owner, box))
                if not inside(box, extent):
                    errors.append(f"Text outside canvas at {owner}")
            elif tag in ("rect", "circle", "ellipse", "line", "polyline", "polygon", "path"):
                box = path_bounds(element) if tag == "path" else shape_box(element, tag)
                box = shift_bounds(box, dx, dy)
                shapes[element] = box
                half_stroke = (float(str(style.get("stroke-width", 1)).removesuffix("px")) / 2
                               if style.get("stroke", "none") != "none" else 0)
                if not math.isfinite(half_stroke) or half_stroke < 0:
                    raise ValueError("Invalid stroke width")
                if not inside(expand(box, half_stroke), extent):
                    errors.append(f"Graphic outside canvas at {owner}")
            elif tag not in ("svg", "g", "a"):
                raise ValueError(f"Unsupported SVG element {tag}")
        except (TypeError, ValueError) as exc:
            errors.append(f"Invalid SVG geometry at {owner}. {exc}")
            return
        for child in element:
            visit(child, dx, dy, {name: value for name, value in style.items() if name in inherited}, owner)

    visit(svg_root, 0, 0, {}, "svg")
    ordered = sorted(texts, key=lambda item: item[2][1])
    for index, (_, owner, first) in enumerate(ordered):
        for _, other, second in ordered[index + 1:]:
            if second[1] >= first[3]:
                break
            if overlap(first, second):
                errors.append(f"Text overlap at {owner} and {other}")
    return texts, shapes, shifts, styles


def role_geometry(root, layers, svg_ids, spec, layout, extent, errors):
    texts, shapes, shifts, styles = inspect_svg_geometry(root, extent, errors)
    actual_text_bounds = {element: box for element, _, box in texts}
    actual_nodes = {}
    groups, categories = references(spec)

    def group_on_layer(item_id, layer):
        element = svg_ids.get(item_id)
        if element is None or element.tag != s("g") or element not in list(layers[layer]):
            errors.append(f"Missing SVG {item_id} on layer-{layer}")
            return None
        return element

    def check_labels(element, expected):
        actual = [item.text or "" for item in element.findall(s("text"))]
        records = [item["text"] for item in expected]
        if actual != records:
            errors.append(f"Text content differs for {element.get('id')}")
        if any(item not in actual_text_bounds for item in element.findall(s("text"))):
            errors.append(f"Text is hidden or invalid for {element.get('id')}")

    def check_evidence(element, item):
        for name, value in evidence_attrs(item).items():
            expected = None if value is None else str(value)
            if element.get(name.replace("_", "-")) != expected:
                errors.append(f"SVG provenance mismatch for {element.get('id')}")
                return

    def check_style(shape, stroke, linestyle, fill=None):
        actual = styles.get(shape, {})
        expected_dash = DASHES.get(linestyle, "none")
        measured_dash = re.sub(r"[ ,]+", " ", actual.get("stroke-dasharray", "none").strip())
        return (color(actual.get("stroke"), "") == stroke and measured_dash == expected_dash
                and (fill is None or color(actual.get("fill"), "") == fill))

    for item, expected in layout["groups"].items():
        element = group_on_layer(item, "groups")
        if element is None:
            continue
        outline = element.find(s("rect"))
        got = shapes.get(outline)
        if got is None or not same_coords(got, bounds(expected)):
            errors.append(f"Group box differs for {item}")
        group = groups.get(expected.get("group_id"), {})
        group_stroke, group_fill = group_style(group)
        if group.get("color") and not check_style(outline, group_stroke, "solid", group_fill):
            errors.append(f"Group color mismatch for {item}")
        check_labels(element, expected["texts"])

    for node in spec["nodes"]:
        node_id = node["node_id"]
        item = key(node_id, "node")
        expected = layout["nodes"].get(node_id)
        element = group_on_layer(item, "nodes")
        if element is None or expected is None:
            continue
        outline = element.find(s("rect"))
        got = shapes.get(outline)
        if got is None or not same_coords(got, bounds(expected)):
            errors.append(f"Node box differs for {node_id}")
        if got is not None:
            actual_nodes[node_id] = got
        if element.get("data-node-id") != node_id or element.get("data-group-id") != node.get("group_id"):
            errors.append(f"Node identity or group mismatch for {node_id}")
        if node.get("group_id"):
            parent = layout["groups"].get(key(node["group_id"], "group"))
            if parent is None or not inside(bounds(expected), bounds(parent)):
                errors.append(f"Node {node_id} is outside its group")
        if node.get("category"):
            stroke, fill, linestyle = node_style(node, categories)
            if node.get("category") not in categories or not check_style(outline, stroke, linestyle, fill):
                errors.append(f"Node category style mismatch for {node_id}")
        if element.get("data-category") != node.get("category"):
            errors.append(f"Node category mismatch for {node_id}")
        check_evidence(element, node)
        check_labels(element, expected["texts"])
        for label in element.findall(s("text")):
            if got is not None and label in actual_text_bounds and not inside(actual_text_bounds[label], expand(got, -3)):
                errors.append(f"Label spills outside node {node_id}")

    node_pairs = list(actual_nodes.items())
    for index, (first_id, first) in enumerate(node_pairs):
        for second_id, second in node_pairs[index + 1:]:
            if overlap(first, second):
                errors.append(f"Node overlap between {first_id} and {second_id}")
        node_item = key(first_id, "node")
        for _, owner, text_bounds in texts:
            if owner != node_item and overlap(first, text_bounds):
                errors.append(f"Node {first_id} covers text at {owner}")

    def port_on_box(point, box):
        if box is None or not inside((*point, *point), box):
            return False
        return min(abs(point[0] - box[0]), abs(point[0] - box[2]),
                   abs(point[1] - box[1]), abs(point[1] - box[3])) <= 0.011

    for edge in spec["edges"]:
        edge_id = edge["edge_id"]
        expected = layout["edges"].get(edge_id)
        element = group_on_layer(key(edge_id, "edge"), "edges")
        if element is None or expected is None:
            continue
        for field in ("source", "target", "kind", "category"):
            if element.get("data-" + field) != edge.get(field):
                errors.append(f"Edge {field} mismatch for {edge_id}")
        polyline = element.find(s("polyline"))
        if polyline is None or polyline not in shifts:
            errors.append(f"Missing visible edge path for {edge_id}")
            continue
        try:
            dx, dy = shifts[polyline]
            points = [(x + dx, y + dy) for x, y in points_from_svg(polyline)]
        except ValueError as exc:
            errors.append(f"Invalid edge polyline for {edge_id}. {exc}")
            continue
        if len(points) != len(expected["points"]) or not all(
                same_coords(first, second) for first, second in zip(points, expected["points"])):
            errors.append(f"Edge path differs for {edge_id}")
        source, target = edge["source"], edge["target"]
        if not (port_on_box(points[0], actual_nodes.get(source))
                and port_on_box(points[-1], actual_nodes.get(target))):
            errors.append(f"Edge direction or endpoint geometry mismatch for {edge_id}")
        if any(first[0] != second[0] and first[1] != second[1]
               for first, second in zip(points, points[1:])):
            errors.append(f"Edge is not orthogonal for {edge_id}")
        for member, box in actual_nodes.items():
            if path_hits(points, box):
                errors.append(f"Edge {edge_id} crosses node {member}")
        for _, owner, box in texts:
            if path_hits(points, expand(box, 1)):
                errors.append(f"Edge {edge_id} crosses text at {owner}")
        marker, stroke, linestyle = style_for_edge(edge, categories)
        expected_marker = f"url(#{marker_id(marker, stroke)})" if marker else None
        actual_marker = styles[polyline].get("marker-end")
        if actual_marker == "none":
            actual_marker = None
        if actual_marker != expected_marker or styles[polyline].get("marker-start") not in (None, "none"):
            errors.append(f"Edge direction marker mismatch for {edge_id}")
        if marker and marker_id(marker, stroke) not in svg_ids:
            errors.append(f"Edge marker is undefined for {edge_id}")
        if not check_style(polyline, stroke, linestyle):
            errors.append(f"Edge stroke style mismatch for {edge_id}")
        check_evidence(element, edge)
        check_labels(element, expected["texts"])

    expected_items = {item["id"]: item for item in legend_items(spec)}
    slots = set(layout["legend"])
    dom_items = {item.get("id") for item in layers["legend"]
                 if str(item.get("id")).startswith(("legend-category-", "legend-edge-"))}
    if slots != set(expected_items) or dom_items != slots:
        errors.append("Legend entry count or identity differs from figure mapping")
    for item_id, model in expected_items.items():
        element = group_on_layer(item_id, "legend")
        if element is None or item_id not in layout["legend"]:
            continue
        for field in ("category", "kind"):
            expected = (model.get("category") or model.get("edge_category")) if field == "category" else model.get(field)
            if element.get("data-" + field) != expected:
                errors.append(f"Legend {field} mismatch for {item_id}")
        glyph = element.find(s("rect")) if "category" in model else element.find(s("polyline"))
        fill = tint(model["color"]) if "category" in model else None
        if glyph not in shapes or not check_style(glyph, model["color"], model["linestyle"], fill):
            errors.append(f"Legend color or line style mismatch for {item_id}")
        check_labels(element, layout["legend"][item_id]["texts"])

    for item, records in layout["source_texts"].items():
        element = group_on_layer(item, "sources")
        if element is not None:
            check_labels(element, records)


def cell_style(cell):
    return dict(item.split("=", 1) for item in cell.get("style", "").split(";") if "=" in item)


def check_drawio(drawio_root, spec, layout, errors):
    if drawio_root.tag != "mxfile":
        errors.append("Missing draw.io mxfile root")
        return
    model = drawio_root.find("diagram/mxGraphModel")
    cells_root = drawio_root.find("diagram/mxGraphModel/root")
    if model is None or cells_root is None:
        errors.append("Missing uncompressed draw.io graph")
        return
    if model.get("pageWidth") != str(layout["width"]) or model.get("pageHeight") != str(layout["height"]):
        errors.append("Draw.io page geometry mismatch")
    cells = cells_root.findall("mxCell")
    actual = {cell.get("id"): cell for cell in cells}
    if None in actual or len(actual) != len(cells):
        errors.append("Draw.io graph has missing or duplicate cell IDs")
    node_ids = {key(item["node_id"], "node") for item in spec["nodes"]}
    edge_ids = {key(item["edge_id"], "edge") for item in spec["edges"]}
    for cell_id, cell in actual.items():
        parent = cell.get("parent")
        if cell_id != "0" and parent not in actual:
            errors.append(f"Draw.io parent reference is invalid for {cell_id}")
        if cell.get("edge") != "1":
            continue
        for endpoint in ("source", "target"):
            node = cell.get(endpoint)
            if node not in node_ids or node not in actual or actual[node].get("vertex") != "1":
                errors.append(f"Draw.io {endpoint} is dangling for {cell_id}")
        if cell_id not in edge_ids:
            errors.append(f"Unexpected draw.io edge {cell_id}")
    expected = drawio(spec, layout).findall("diagram/mxGraphModel/root/mxCell")
    mapped_nodes = {key(item["node_id"], "node") for item in spec["nodes"] if item.get("category")}
    mapped_groups = {key(item["group_id"], "group") for item in spec.get("groups", []) if item.get("color")}
    mapped_ids = mapped_nodes | mapped_groups | set(layout["legend"])
    for wanted in expected:
        cell_id = wanted.get("id")
        present = actual.get(cell_id)
        if present is None:
            errors.append(f"Draw.io cell is missing: {cell_id}")
            continue
        attributes = ("value", "parent", "edge", "vertex", "data-group-id",
                      "data-source-id", "data-anchor", "data-evidence")
        if any(present.get(name) != wanted.get(name) for name in attributes):
            errors.append(f"Draw.io cell content differs for {cell_id}")
        if any(present.get(name) != wanted.get(name) for name in ("source", "target")):
            errors.append(f"Draw.io source or target direction differs for {cell_id}")
        current, canonical = cell_style(present), cell_style(wanted)
        required_style = set()
        if cell_id in mapped_ids:
            required_style.update(("strokeColor", "fillColor", "dashPattern", "dashed", "fontColor"))
        if cell_id in edge_ids:
            required_style.update(("strokeColor", "dashed", "dashPattern", "startArrow",
                                   "endArrow", "endFill", "exitX", "exitY", "entryX", "entryY",
                                   "exitPerimeter", "entryPerimeter", "noEdgeStyle", "orthogonal"))
        defaults = {"startArrow": "none", "dashed": "0"}
        if any(current.get(name, defaults.get(name)) != canonical.get(name, defaults.get(name))
               for name in required_style):
            errors.append(f"Draw.io mapped or directional style differs for {cell_id}")
        geometry = present.find("mxGeometry")
        expectation = wanted.find("mxGeometry")
        if geometry is not None or expectation is not None:
            if (geometry is None or expectation is None or geometry.attrib != expectation.attrib
                    or [point.attrib for point in geometry.findall("Array/mxPoint")]
                    != [point.attrib for point in expectation.findall("Array/mxPoint")]):
                errors.append(f"Draw.io geometry differs for {cell_id}")


def element_fingerprint(element):
    return (element.tag, tuple(sorted(element.attrib.items())), (element.text or "").strip(),
            tuple(element_fingerprint(child) for child in element))


def verify_geometry(spec, layout, svg_root, drawio_root):
    """Validate live artwork and semantic mapping independently of file fingerprints."""
    errors = list(layout.get("errors", []))
    if svg_root.tag != s("svg"):
        errors.append("Missing editable SVG document root")
        return errors
    if svg_root.get("data-case-id") != str(spec.get("case_id") or ""):
        errors.append("SVG case identifier mismatch")
    width, height = layout["width"], layout["height"]
    extent = (0, 0, width, height)
    try:
        viewport = [float(value) for value in svg_root.get("viewBox", "").replace(",", " ").split()]
        if not same_coords(viewport, extent) or not same_coords(
                values(svg_root, "width", "height"), (width, height)):
            errors.append("SVG canvas geometry mismatch")
    except (ValueError, TypeError):
        errors.append("Invalid SVG canvas geometry")

    ids = [element.get("id") for element in svg_root.iter() if element.get("id") is not None]
    if len(ids) != len(set(ids)):
        errors.append("Duplicate SVG element IDs")
    layers = {layer: svg_root.find(f"./{s('g')}[@id='layer-{layer}']") for layer in LAYERS}
    for layer, element in layers.items():
        if element is None or element.get(f"{{{INKSCAPE_NS}}}groupmode") != "layer":
            errors.append(f"SVG editable layer is missing: {layer}")
    svg_ids = {element.get("id"): element for element in svg_root.iter() if element.get("id") is not None}
    if all(element is not None for element in layers.values()):
        expected_layers = [f"layer-{layer}" for layer in LAYERS]
        actual_layers = [element.get("id") for element in svg_root if element.get("id") in expected_layers]
        if actual_layers != expected_layers:
            errors.append("SVG editable layer order differs")
        for item_type in ("node", "edge"):
            expected_ids = {item[f"{item_type}_id"] for item in spec[item_type + "s"]}
            actual_ids = {item.get(f"data-{item_type}-id") for item in layers[item_type + "s"]
                          if item.get(f"data-{item_type}-id") is not None}
            if actual_ids != expected_ids:
                errors.append(f"SVG {item_type} count or identity differs")
        role_geometry(svg_root, layers, svg_ids, spec, layout, extent, errors)

    _, categories = references(spec)
    marker_styles = {(marker, stroke) for marker, stroke, _ in
                     (style_for_edge(edge, categories) for edge in spec["edges"]) if marker}
    marker_styles.update((item["marker"], item["color"]) for item in layout["legend"].values()
                         if item["marker"])
    for marker, stroke in marker_styles:
        item_id = marker_id(marker, stroke)
        reference = ET.Element(s("defs"))
        add_marker(reference, marker, stroke)
        actual = svg_ids.get(item_id)
        if actual is None or element_fingerprint(actual) != element_fingerprint(reference[0]):
            errors.append(f"SVG marker definition differs for {item_id}")
    if any("\ufffd" in content for content in svg_root.itertext()):
        errors.append("SVG contains unreadable replacement text")
    if any("\ufffd" in content for element in drawio_root.iter() for content in element.attrib.values()):
        errors.append("Draw.io contains unreadable replacement text")
    check_drawio(drawio_root, spec, layout, errors)
    return errors
