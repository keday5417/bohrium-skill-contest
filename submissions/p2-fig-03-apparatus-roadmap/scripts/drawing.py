"""Deterministic layout and editable drawing primitives for F03."""

from collections import defaultdict, deque
from copy import deepcopy
from heapq import heappop, heappush
import math
import re
import unicodedata
from urllib.parse import quote
import xml.etree.ElementTree as ET


CHANNELS = {
    "material": {"label": "Material flow", "color": "#18476f", "dash": ""},
    "energy": {"label": "Energy / heat", "color": "#b94928", "dash": "10 6"},
    "control_signal": {"label": "Signal / control", "color": "#655879", "dash": "10 4 2 4"},
}
LAYERS = {
    "background": "Canvas",
    "stages": "Stage lanes",
    "edges": "Connections",
    "nodes": "Components and steps",
    "insets": "Details",
    "legend": "Legend",
}
INK = "#182e42"
MUTED = "#49647a"
FRAME = "#b7cbd8"
PAPER = "#ffffff"
ACCENT = "#176674"
PALE = "#e7f2f5"
WARM = "#fdf2e8"
MARGIN = 46
PORT_VECTORS = {"left": (-1, 0), "right": (1, 0), "top": (0, -1), "bottom": (0, 1)}
PHASE_FIELDS = (("input", "Inputs"), ("method", "Methods"), ("output", "Outputs"))


def _num(value):
    value = round(float(value), 3)
    return str(int(value)) if value == int(value) else str(value)


def _text_value(value):
    if value is None:
        return ""
    if isinstance(value, (tuple, list)):
        return " · ".join(filter(None, map(_text_value, value)))
    if isinstance(value, dict):
        if "value" in value:
            return " ".join(filter(None, (_text_value(value["value"]), _text_value(value.get("unit")))))
        return " · ".join(f"{key} = {_text_value(item)}" for key, item in value.items())
    return " ".join(str(value).split())


def text_width(text, size):
    total = 0
    for char in text:
        if unicodedata.combining(char):
            continue
        if unicodedata.east_asian_width(char) in ("F", "W"):
            total += 1.0
        elif char in "MWmw@%":
            total += .87
        elif char in " ilI1.,:;!|'":
            total += .31
        else:
            total += .62
    return total * size


def _wrap(value, width, size):
    value = _text_value(value)
    if not value:
        return []
    lines, line = [], ""
    for word in value.split():
        candidate = (line + " " + word).strip()
        if text_width(candidate, size) <= width:
            line = candidate
            continue
        if line:
            lines.append(line)
            line = ""
        for char in word:
            if line and text_width(line + char, size) > width:
                lines.append(line)
                line = ""
            line += char
    return lines + [line]


def _box(item):
    return tuple(float(item[key]) for key in ("x", "y", "width", "height"))


def _label(node):
    label = _text_value(node.get("label") or node["id"])
    designator = node.get("display_identifier")
    if designator and not re.search(r"(?<![\w-])" + re.escape(designator) + r"(?![\w-])", label, re.I):
        return f"{label} {designator}"
    return label


def _parameters(node):
    value = node.get("parameters")
    if isinstance(value, dict):
        return [f"{key} = {_text_value(item) or 'unverified'}" for key, item in value.items()]
    if isinstance(value, list):
        return [_text_value(item) for item in value]
    return [_text_value(value)] if value else []


def _node_rows(node, diagram_kind):
    width = float(node["width"])
    reserve = 82 if diagram_kind == "apparatus" else 34
    title = _wrap(_label(node), max(40, width - reserve), 16)
    detail = []
    for value in _parameters(node) + [_text_value(node.get("note", node.get("notes")))]:
        detail.extend(_wrap(value, max(40, width - reserve), 12))
    if diagram_kind == "technical_route":
        for key, label in PHASE_FIELDS:
            if node.get(key):
                detail.extend(_wrap(f"{label} · {_text_value(node[key])}", max(40, width-reserve), 12))
    return title, detail


def _node_kind(node):
    raw = re.sub(r"[ -]+", "_", _text_value(node.get("kind")).lower())
    if raw in {"microscope", "laser", "incubator", "centrifuge", "microfluidic", "chamber",
               "spectrometer", "sequencer", "plate", "detector", "computer"}:
        return raw
    aliases = (
        ("flow_meter", ("meter", "flowmeter", "mfc", "流量计")),
        ("cylinder", ("gas_bottle", "gas_cylinder", "bottle", "cylinder", "气瓶")),
        ("reactor", ("reactor", "reaction", "vessel", "反应器", "反应釜")),
        ("pump", ("pump", "泵")),
        ("valve", ("valve", "阀")),
        ("sensor", ("sensor", "controller", "transmitter", "gauge", "传感器", "控制器")),
        ("heater", ("heater", "furnace", "oven", "加热", "炉")),
        ("condenser", ("condenser", "cooler", "冷凝")),
        ("filter", ("filter", "过滤")),
        ("collector", ("collector", "receiver", "collection", "收集")),
        ("electrode", ("electrode", "电极")),
    )
    title = _label(node).lower()
    for result, words in aliases:
        if any(word in raw or word in title for word in words):
            return result
    return raw or "component"


def _role(node):
    value = _text_value(node.get("role") or node.get("kind")).lower()
    if value in {"end", "terminal", "product", "waste", "outlet", "waste_outlet", "终态", "废液", "出口"}:
        return "terminal"
    if value in {"branch", "decision", "split", "merge", "junction", "分流", "合流", "判断"}:
        return "junction"
    if value in {"milestone", "gate", "checkpoint", "里程碑"}:
        return "milestone"
    return "standard"


def _node_size(node, diagram_kind):
    label_word_width = max((text_width(word, 16) for word in _label(node).split()), default=0)
    label_padding = 82 if diagram_kind == "apparatus" else 34
    base_width = 224 if diagram_kind == "technical_route" else 195
    node.setdefault("width", min(340, max(base_width, math.ceil(label_word_width + label_padding))))
    title, detail = _node_rows(node, diagram_kind)
    left_right = defaultdict(int)
    for port in node.get("ports", []):
        left_right[_port_side(port)] += 1
    needed = 25 + len(title) * 20 + len(detail) * 16
    if diagram_kind != "apparatus":
        needed += 20
    needed = max(needed, 20 * max(left_right["left"], left_right["right"]) + 14)
    node.setdefault("height", max(90, needed))


def _ranks(nodes, edges):
    ids = [node["id"] for node in nodes]
    by_id = {node["id"]: node for node in nodes}
    rank = dict.fromkeys(ids, 0)
    successor = defaultdict(list)
    indegree = dict.fromkeys(ids, 0)
    chain = set()
    for edge in edges:
        source, target = edge.get("source"), edge.get("target")
        if (edge.get("recycle") or edge.get("feedback") or edge.get("channel", "material") != "material"
                or source not in rank or target not in rank or source == target):
            continue
        successor[source].append(target)
        indegree[target] += 1
        chain.update((source, target))
    available = deque(key for key in ids if not indegree[key])
    while available:
        source = available.popleft()
        for target in successor[source]:
            rank[target] = max(rank[target], rank[source] + 1)
            indegree[target] -= 1
            if indegree[target] == 0:
                available.append(target)
    auxiliary_side = {}
    for edge in edges:
        channel = edge.get("channel")
        if channel not in ("energy", "control_signal"):
            continue
        for here, there in (("source", "target"), ("target", "source")):
            node, anchor = edge.get(here), edge.get(there)
            if node not in by_id or node in chain or node in auxiliary_side or anchor not in chain:
                continue
            anchor_port = next((port for port in by_id[anchor].get("ports", [])
                                if port["port_id"] == edge.get(there + "_port")), None)
            side = _port_side(anchor_port) if anchor_port else None
            rank[node] = rank[anchor]
            auxiliary_side[node] = {"top": -1, "bottom": 1}.get(side, 1 if channel == "energy" else -1)
    return rank, auxiliary_side


def _grid(nodes, edges, x, y, vertical=False):
    if not nodes:
        return x, y
    groups = defaultdict(list)
    rank, side = _ranks(nodes, edges)
    for node in nodes:
        groups[rank[node["id"]]].append(node)
    widest = max(node["width"] for node in nodes)
    tallest = max(node["height"] for node in nodes)
    dx, dy = widest + 96, tallest + 66
    count = max(len(group) for group in groups.values())
    xmax, ymax = x, y
    for level, group in sorted(groups.items()):
        group.sort(key=lambda node: side.get(node["id"], 0))
        for index, node in enumerate(group):
            branch = index + (count - len(group)) / 2
            node.setdefault("x", round(x + (branch if vertical else level) * dx, 2))
            node.setdefault("y", round(y + (level if vertical else branch) * dy, 2))
            nx, ny, nw, nh = _box(node)
            xmax, ymax = max(xmax, nx + nw), max(ymax, ny + nh)
    return xmax, ymax


def _phase_rows(stage, width):
    rows = []
    for key, label in PHASE_FIELDS:
        if not stage.get(key):
            continue
        rows.extend(_wrap(f"{label} · {_text_value(stage[key])}", max(100, width - 36), 12))
    return rows


def _phase_heading(stage, number, width):
    label = _text_value(stage.get("label") or stage["stage_id"])
    if re.match(r"^phase\s+\d+\b", label, re.I) is None:
        label = f"Phase {number} · {label}"
    return _wrap(label, width - 36, 17)


def _phase_barrier(stage, number):
    x, y, w, _ = _box(stage)
    heading = _phase_heading(stage, number, w)
    meta = _phase_rows(stage, w)
    title_width = 32 + max((text_width(line, 17) for line in heading), default=0)
    meta_width = 22 + max((text_width(line, 12) for line in meta), default=0)
    height = (45 if not meta else 48 + 16 * len(meta)) + 19 * max(0, len(heading) - 1)
    return x + 9, y + 7, x + max(meta_width, title_width) + 5, y + height


def _phase_layout(spec, top):
    nodes, stages = spec["nodes"], spec["stages"]
    vertical = spec.get("orientation") == "vertical"
    x, y = MARGIN, top
    max_right, max_bottom = x, y
    for number, stage in enumerate(stages, 1):
        stage_nodes = [node for node in nodes if node.get("stage_id") == stage["stage_id"]]
        stage.setdefault("x", x)
        stage.setdefault("y", y)
        sx, sy = float(stage["x"]), float(stage["y"])
        longest = max((node["width"] for node in stage_nodes), default=224)
        meta_width = float(stage.get("width", max(290, longest + 50)))
        heading = _phase_heading(stage, number, meta_width)
        header_height = (78 + 16 * len(_phase_rows(stage, meta_width))
                         + 19 * max(0, len(heading) - 1))
        right, bottom = _grid(stage_nodes, spec["edges"], sx + 25, sy + header_height, vertical)
        stage.setdefault("width", max(meta_width, right - sx + 25))
        stage.setdefault("height", max(header_height + 34, bottom - sy + 25))
        max_right = max(max_right, sx + stage["width"])
        max_bottom = max(max_bottom, sy + stage["height"])
        if vertical:
            y = max_bottom + 45
        else:
            x = max_right + 45
    if stages:
        if vertical:
            for stage in stages:
                if "width" not in stage.get("_fixed", []):
                    stage["width"] = max_right - stage["x"]
        else:
            for stage in stages:
                if "height" not in stage.get("_fixed", []):
                    stage["height"] = max_bottom - stage["y"]
    staged = {stage["stage_id"] for stage in stages}
    unassigned = [node for node in nodes if node.get("stage_id") not in staged]
    if unassigned:
        right, bottom = _grid(unassigned, spec["edges"], MARGIN, max_bottom + (52 if stages else 0), vertical)
        max_right, max_bottom = max(max_right, right), max(max_bottom, bottom)
    return max_right, max_bottom


def layout(spec):
    """Fill in only missing geometry. A second layout preserves all resolved positions."""
    spec = deepcopy(spec)
    for key in ("nodes", "edges", "stages", "insets"):
        spec.setdefault(key, [])
    diagram_kind = spec.get("diagram_kind", "apparatus")
    canvas = spec.get("canvas") or {}
    fixed_width = spec.get("width", canvas.get("width"))
    fixed_height = spec.get("height", canvas.get("height"))
    top = 112 + max(0, len(_wrap(spec.get("title"), (fixed_width or 752) - 2 * MARGIN, 31)) - 1) * 37
    if diagram_kind == "apparatus" and "legend_y" not in spec:
        labels, symbols = defaultdict(list), defaultdict(list)
        for node in spec["nodes"]:
            labels[_text_value(node.get("label") or node["id"]).casefold()].append(node)
            symbol = _node_kind(node)
            if symbol != "component":
                symbols[symbol].append(node)
        for peers in (*labels.values(), *symbols.values()):
            if len(peers) > 1:
                for node in peers:
                    node.setdefault("display_identifier", node.get("component_id") or node["id"])
    for node in spec["nodes"]:
        _node_size(node, diagram_kind)
    for stage in spec["stages"]:
        stage["_fixed"] = [key for key in ("width", "height") if key in stage]
    left_label = max((text_width(port.get("label") or port["port_id"], 10)
                      for node in spec["nodes"] for port in node.get("ports", [])
                      if _port_side(port) == "left"), default=0)
    right_label = max((text_width(port.get("label") or port["port_id"], 10)
                       for node in spec["nodes"] for port in node.get("ports", [])
                       if _port_side(port) == "right"), default=0)
    if diagram_kind == "technical_route":
        right, bottom = _phase_layout(spec, top)
    else:
        right, bottom = _grid(spec["nodes"], spec["edges"], max(MARGIN, math.ceil(left_label+17)), top,
                              spec.get("orientation") == "vertical")
    for stage in spec["stages"]:
        stage.pop("_fixed", None)
    right = max(right, 706)
    bottom = max(bottom, top + 78)
    inset_x = MARGIN
    inset_y = bottom + (112 if spec["insets"] else 72)
    for inset in spec["insets"]:
        inset.setdefault("width", 290)
        owner = next((node for node in spec["nodes"] if node["id"] == inset["target"]), {})
        ports = " · ".join(_text_value(port.get("label") or port["port_id"]) for port in owner.get("ports", []))
        facts = [_label(owner) if owner else "", _text_value(inset.get("note", inset.get("notes"))), ports]
        content_rows = sum(len(_wrap(fact, inset["width"] - 107, 11)) for fact in facts)
        heading_rows = len(_wrap(inset.get("label"), inset["width"] - 64, 14))
        inset.setdefault("height", max(140, 76 + 14 * content_rows + 17 * max(0, heading_rows-1)))
        inset.setdefault("x", inset_x)
        inset.setdefault("y", inset_y)
        ix, iy, iw, ih = _box(inset)
        inset_x = ix + iw + 28
        right, bottom = max(right, ix + iw), max(bottom, iy + ih)
    for edge in spec["edges"]:
        for point in edge.get("waypoints") or []:
            if isinstance(point, (list, tuple)) and len(point) == 2:
                right, bottom = max(right, float(point[0])), max(bottom, float(point[1]))
    spec["width"] = float(fixed_width) if fixed_width is not None else math.ceil(right + max(MARGIN, right_label+17))
    spec["legend_y"] = float(spec.get("legend_y", max(bottom + 80, (float(fixed_height) - 64)
                                                    if fixed_height is not None else 0)))
    spec["height"] = float(fixed_height) if fixed_height is not None else math.ceil(spec["legend_y"] + 64)
    return spec


def _port_side(port):
    side = _text_value(port.get("side")).lower()
    if side in PORT_VECTORS:
        return side
    name = port["port_id"].lower()
    if name in {"exhaust", "vent", "probe", "sensor"}:
        return "top"
    return "left" if port.get("direction") == "in" else "right"


def _point_on_side(node, side, offset):
    x, y, w, h = _box(node)
    return {"left": (x, y + offset * h), "right": (x + w, y + offset * h),
            "top": (x + offset * w, y), "bottom": (x + offset * w, y + h)}[side]


def port_xy(node, port):
    side = _port_side(port)
    peers = [item["port_id"] for item in node.get("ports", []) if _port_side(item) == side]
    order = peers.index(port["port_id"]) + 1 if port["port_id"] in peers else 1
    default = order / (len(peers) + 1) if peers else .5
    point = _point_on_side(node, side, float(port.get("offset", default)))
    return tuple(round(value, 3) for value in point)


def _endpoint(node, edge, end, facing, vertical):
    port_name = edge.get(f"{end}_port")
    if port_name:
        for port in node.get("ports", []):
            if port["port_id"] == port_name:
                return port_xy(node, port), _port_side(port)
        return None
    side = facing
    if edge.get("recycle"):
        side = "right" if vertical else "bottom"
    fractions = {"material": .5, "energy": .34, "control_signal": .68}
    fraction = fractions.get(edge.get("channel"), .5)
    if edge.get("source") == edge.get("target"):
        fraction = .72 if end == "source" else .28
    return _point_on_side(node, side, fraction), side


def _shift(point, side, distance):
    vx, vy = PORT_VECTORS[side]
    return point[0] + vx * distance, point[1] + vy * distance


def _clear(a, b, barriers):
    if a[1] == b[1]:
        lo, hi = sorted((a[0], b[0]))
        return not any(y < a[1] < d and lo < r and hi > x for x, y, r, d in barriers)
    if a[0] == b[0]:
        lo, hi = sorted((a[1], b[1]))
        return not any(x < a[0] < r and lo < d and hi > y for x, y, r, d in barriers)
    return False


def _orthogonal(start, stop, barriers):
    if start == stop:
        return [start]
    middle_a = (stop[0], start[1])
    middle_b = (start[0], stop[1])
    for mid in (middle_a, middle_b):
        if _clear(start, mid, barriers) and _clear(mid, stop, barriers):
            return [start, mid, stop]
    xs = sorted({start[0], stop[0]} | {left for left, _, _, _ in barriers}
                | {right for _, _, right, _ in barriers})
    ys = sorted({start[1], stop[1]} | {top for _, top, _, _ in barriers}
                | {bottom for _, _, _, bottom in barriers})
    origin = (xs.index(start[0]), ys.index(start[1]), -1)
    end = (xs.index(stop[0]), ys.index(stop[1]))
    goal = None
    queue, cost, previous = [(0, 0, origin)], {origin: 0}, {}
    while queue:
        _, dist, state = heappop(queue)
        ix, iy, axis = state
        if (ix, iy) == end:
            goal = state
            break
        if dist != cost.get(state):
            continue
        here = xs[ix], ys[iy]
        for nx, ny, da in ((ix - 1, iy, 0), (ix + 1, iy, 0), (ix, iy - 1, 1), (ix, iy + 1, 1)):
            if not (0 <= nx < len(xs) and 0 <= ny < len(ys)):
                continue
            there = xs[nx], ys[ny]
            if not _clear(here, there, barriers):
                continue
            target = (nx, ny, da)
            new = dist + math.dist(here, there) + (13 if axis != -1 and axis != da else 0)
            if new < cost.get(target, math.inf):
                cost[target], previous[target] = new, state
                heuristic = abs(there[0] - stop[0]) + abs(there[1] - stop[1])
                heappush(queue, (new + heuristic, new, target))
    if goal is None:
        return [start, middle_a, stop]
    path = [stop]
    while goal != origin:
        goal = previous[goal]
        path.append((xs[goal[0]], ys[goal[1]]))
    return path[::-1]


def _condense(points):
    result = []
    for point in points:
        point = tuple(round(float(value), 3) for value in point)
        if result and result[-1] == point:
            continue
        if len(result) >= 2:
            a, b = result[-2:]
            if (a[0] == b[0] == point[0] and (b[1]-a[1]) * (point[1]-b[1]) >= 0
                    or a[1] == b[1] == point[1] and (b[0]-a[0]) * (point[0]-b[0]) >= 0):
                result[-1] = point
                continue
        result.append(point)
    return result


def edge_points(spec, edge):
    """Return the source-to-target centerline, or no route for an unresolved endpoint."""
    nodes = {node["id"]: node for node in spec["nodes"]}
    source, target = nodes.get(edge.get("source")), nodes.get(edge.get("target"))
    if source is None or target is None:
        return []
    sx, sy, sw, sh = _box(source)
    tx, ty, tw, th = _box(target)
    delta_x, delta_y = tx + tw / 2 - sx - sw / 2, ty + th / 2 - sy - sh / 2
    vertical = spec.get("orientation") == "vertical"
    kind = spec.get("diagram_kind")
    cross_stage = (kind == "technical_route" and source.get("stage_id") != target.get("stage_id"))
    use_vertical = vertical if cross_stage else abs(delta_y) > abs(delta_x) or delta_x == 0
    if use_vertical:
        facing = ("bottom", "top") if delta_y >= 0 else ("top", "bottom")
    else:
        facing = ("right", "left") if delta_x >= 0 else ("left", "right")
    a = _endpoint(source, edge, "source", facing[0], vertical)
    b = _endpoint(target, edge, "target", facing[1], vertical)
    if a is None or b is None:
        return []
    if edge.get("fixed_route"):
        points = [tuple(point) for point in edge["fixed_route"]]
        if math.dist(points[0], a[0]) > .002 or math.dist(points[-1], b[0]) > .002:
            raise ValueError("Preserved route is detached")
        return points
    start, stop = _shift(*a, 15), _shift(*b, 15)
    points = [a[0], start]
    if edge.get("waypoints"):
        points.extend(edge["waypoints"])
    else:
        barriers = []
        for node in nodes.values():
            x, y, w, h = _box(node)
            barriers.append((x - 7, y - 7, x + w + 7, y + h + 7))
        if kind == "technical_route":
            barriers.extend(_phase_barrier(stage, index) for index, stage in enumerate(spec["stages"], 1))
        if edge.get("recycle"):
            if vertical:
                right = min(spec["width"] - 18, max(box[2] for box in barriers) + 25)
                turn_in, turn_out = (right, start[1]), (right, stop[1])
                axis = 0
            else:
                floor = max(box[3] for box in barriers) + 35
                outside_x = min(spec["width"] - 18, max(box[2] for box in barriers) + 19)
                enter_x = start[0]
                if delta_x < 0 and not _clear(start, (start[0], floor), barriers):
                    enter_x = outside_x
                turn_in, turn_out = (enter_x, floor), (stop[0], floor)
                axis = 1
            into = _condense(_orthogonal(start, turn_in, barriers))
            out_of = _condense(_orthogonal(turn_out, stop, barriers))
            if len(into) > 1 and into[-2][axis] == into[-1][axis]:
                into.pop()
            if len(out_of) > 1 and out_of[0][axis] == out_of[1][axis]:
                out_of.pop(0)
            points.extend(into)
            points.extend(out_of)
        else:
            points.extend(_orthogonal(start, stop, barriers))
    points.extend((stop, b[0]))
    return _condense(points)


def _element(parent, tag, **attrs):
    attributes = {}
    for name, value in attrs.items():
        if value is None:
            continue
        name = name.removesuffix("_").replace("_", "-")
        if isinstance(value, (float, int)):
            value = _num(value)
        attributes[name] = str(value)
    return ET.SubElement(parent, tag, attributes)


def _rect(parent, x, y, w, h, **attrs):
    return _element(parent, "rect", x=x, y=y, width=w, height=h, **attrs)


def _line(parent, a, b, **attrs):
    return _element(parent, "line", x1=a[0], y1=a[1], x2=b[0], y2=b[1], **attrs)


def _text(parent, x, y, value, size=14, fill=INK, weight="normal", anchor="start", **attrs):
    element = _element(parent, "text", x=x, y=y, font_size=size, fill=fill,
                       font_weight=weight, text_anchor=anchor,
                       font_family="Arial, Helvetica, sans-serif", **attrs)
    element.text = str(value)
    return element


def _points(points):
    return " ".join(f"{_num(x)},{_num(y)}" for x, y in points)


def _safe(value):
    return quote(str(value), safe="-_.~") if value is not None else "unknown"


def _group(parent, role, key, item=None, **attrs):
    item = item or {}
    return _element(parent, "g", id=f"{role}-{_safe(key)}", data_role=role,
                    data_element_id=item.get("element_id", key),
                    data_source_id=item.get("source_id"), data_evidence_id=item.get("evidence_id"),
                    data_evidence_status=item.get("evidence_status"), **attrs)


def _glyph(parent, kind, x, y, size):
    """Draw a schematic component pictogram in a local 48-unit coordinate box."""
    s = size / 48
    style = {"stroke": ACCENT, "stroke_width": max(1.4, 1.7 * s)}
    line_style = {**style, "stroke_linecap": "round", "stroke_linejoin": "round"}

    def rect(a, b, w, h, fill="none", rx=0):
        _rect(parent, x + a * s, y + b * s, w * s, h * s, fill=fill, rx=rx * s, **style)

    def circle(a, b, r, fill="none"):
        _element(parent, "circle", cx=x + a * s, cy=y + b * s, r=r * s, fill=fill, **style)

    def ellipse(a, b, rx, ry, fill="none"):
        _element(parent, "ellipse", cx=x + a * s, cy=y + b * s,
                 rx=rx * s, ry=ry * s, fill=fill, **style)

    def path(*points, fill="none"):
        _element(parent, "polyline" if fill == "none" else "polygon",
                 points=_points((x + a * s, y + b * s) for a, b in points),
                 fill=fill, **line_style)

    if kind == "microscope":
        path((9, 41), (39, 41), (34, 36), (15, 36), (9, 41))
        path((31, 36), (37, 28), (37, 19), (30, 12), (23, 12))
        rect(15, 8, 8, 12, PAPER, 1)
        path((19, 5), (19, 8))
        path((19, 20), (19, 24))
        path((10, 29), (28, 29))
        circle(34, 22, 4, PALE)
    elif kind == "laser":
        rect(4, 16, 22, 16, PAPER, 3)
        rect(26, 20, 5, 8, PALE)
        path((31, 24), (45, 24))
        path((35, 19), (42, 15))
        path((35, 29), (42, 33))
        circle(11, 24, 2, WARM)
    elif kind == "incubator":
        rect(8, 5, 32, 38, PAPER, 3)
        rect(13, 16, 22, 21, PALE, 2)
        path((14, 11), (23, 11))
        circle(33, 11, 1.5)
        for row in (23, 30):
            path((14, row), (34, row))
    elif kind == "centrifuge":
        circle(24, 24, 19, PAPER)
        circle(24, 24, 5, PALE)
        for i in range(6):
            angle = i * math.pi / 3
            circle(24 + 12 * math.cos(angle), 24 + 12 * math.sin(angle), 3, PALE)
    elif kind == "microfluidic":
        rect(4, 9, 40, 30, PAPER, 4)
        path((10, 24), (17, 24), (17, 15), (24, 15), (24, 33), (31, 33), (31, 24), (38, 24))
        for col in (10, 38):
            circle(col, 24, 3, PALE)
    elif kind == "chamber":
        rect(9, 10, 30, 28, PAPER, 6)
        circle(24, 24, 9, PALE)
        path((3, 24), (9, 24))
        path((39, 24), (45, 24))
    elif kind == "spectrometer":
        rect(4, 8, 40, 32, PAPER, 4)
        path((10, 14), (10, 34), (38, 34))
        path((13, 30), (17, 30), (20, 21), (23, 30), (27, 30), (31, 13), (35, 30))
    elif kind == "sequencer":
        rect(7, 6, 34, 36, PAPER, 4)
        rect(13, 12, 22, 16, PALE, 2)
        for col, top in ((17, 18), (21, 21), (25, 15), (29, 19)):
            path((col, top), (col, 25))
        path((15, 35), (33, 35))
    elif kind == "plate":
        rect(3, 8, 42, 32, PAPER, 3)
        for col in (10.5, 19.5, 28.5, 37.5):
            for row in (15, 24, 33):
                circle(col, row, 2.6, PALE)
    elif kind == "detector":
        rect(9, 10, 12, 5, PALE, 1)
        rect(5, 15, 38, 24, PAPER, 4)
        circle(25, 27, 9, PALE)
        circle(25, 27, 5, PAPER)
        circle(11, 21, 1.5)
    elif kind == "computer":
        rect(4, 7, 40, 28, PAPER, 3)
        rect(9, 12, 30, 17, PALE)
        path((24, 35), (24, 41))
        path((14, 41), (34, 41))
    elif kind == "reactor":
        rect(11, 10, 26, 28, PAPER, 7)
        path((6, 25), (11, 25))
        path((37, 25), (42, 25))
        path((24, 5), (24, 27), (18, 31), (30, 31))
        path((17, 12), (31, 12))
    elif kind == "pump":
        circle(24, 24, 13, PAPER)
        path((3, 24), (11, 24))
        path((37, 24), (45, 24))
        path((20, 17), (30, 24), (20, 31), fill=PALE)
    elif kind == "flow_meter":
        rect(9, 9, 30, 30, PAPER, 4)
        path((3, 24), (9, 24))
        path((39, 24), (45, 24))
        path((15, 27), (20, 27), (23, 17), (27, 32), (31, 23), (34, 23))
    elif kind == "valve":
        path((3, 25), (10, 25))
        path((38, 25), (45, 25))
        path((10, 16), (24, 25), (10, 34), fill=PAPER)
        path((38, 16), (24, 25), (38, 34), fill=PAPER)
        path((24, 25), (24, 11), (30, 11), (18, 11))
    elif kind == "sensor":
        circle(24, 21, 13, PAPER)
        path((14, 22), (20, 22), (23, 16), (28, 26), (34, 24))
        path((24, 34), (24, 44))
    elif kind == "heater":
        rect(8, 10, 32, 28, PAPER, 4)
        path((13, 30), (17, 19), (22, 30), (26, 19), (31, 30), (35, 19))
    elif kind == "condenser":
        rect(12, 6, 24, 36, PAPER, 5)
        path((24, 2), (24, 9), (17, 14), (30, 20), (17, 26), (30, 32), (24, 38), (24, 46))
        path((6, 12), (12, 12))
        path((36, 35), (42, 35))
    elif kind == "filter":
        path((8, 11), (40, 11), (31, 24), (27, 27), (27, 38), (21, 38), (21, 27),
             (17, 24), fill=PAPER)
        path((15, 19), (33, 19))
        path((18, 22), (30, 22))
    elif kind == "collector":
        path((12, 13), (12, 36), (36, 36), (36, 13))
        path((15, 27), (20, 29), (24, 27), (29, 29), (34, 27))
        path((24, 7), (24, 20))
    elif kind == "cylinder":
        rect(15, 10, 18, 32, PAPER, 8)
        ellipse(24, 13, 7, 3)
        path((24, 9), (24, 5), (34, 5))
    elif kind == "electrode":
        path((10, 16), (10, 36), (38, 36), (38, 16))
        path((18, 8), (18, 28))
        path((30, 8), (30, 28))
        path((13, 31), (18, 33), (24, 31), (30, 33), (35, 31))
    else:
        rect(11, 11, 26, 26, PAPER, 5)
        path((5, 24), (15, 24))
        path((33, 24), (43, 24))
        circle(24, 24, 5, PALE)


def _step_text(spec, node):
    explicit = node.get("step_number", node.get("number"))
    if explicit is not None:
        return "S" + str(explicit).removeprefix("S")
    order = spec.get("step_order") or [item["id"] for item in spec["nodes"]]
    if node["id"] in order:
        return f"S{order.index(node['id']) + 1}"
    return ""


def _node_group(parent, spec, node):
    diagram_kind = spec.get("diagram_kind")
    role = _role(node)
    render_kind = _node_kind(node)
    step = _step_text(spec, node) if diagram_kind == "process_flow" else ""
    group = _group(parent, "node", node["id"], node, data_node_id=node["id"],
                   data_kind=render_kind, data_stage_id=node.get("stage_id"), data_node_role=role,
                   data_step_number=step or None, data_x=node["x"], data_y=node["y"],
                   data_width=node["width"], data_height=node["height"])
    x, y, w, h = _box(node)
    fill, outline = {
        "terminal": ("#edf5f1", "#729b86"),
        "junction": ("#f0f5f8", "#7f9aaf"),
        "milestone": (WARM, "#b98a57"),
        "standard": (PAPER, FRAME),
    }[role]
    _rect(group, x, y, w, h, fill=fill, stroke=outline, stroke_width=1.4,
          rx=14 if role == "terminal" else 9, class_="node-outline")
    labels, details = _node_rows(node, diagram_kind)
    if diagram_kind == "apparatus":
        _rect(group, x + 13, y + 18, 52, 52, rx=10, fill=PALE)
        _glyph(group, render_kind, x + 17, y + 22, 44)
        left, ty = x + 75, y + 33
    else:
        left, ty = x + 16, y + 35
        if step:
            _rect(group, left, y + 12, max(31, text_width(step, 12) + 12), 21, fill=PALE, rx=5)
            _text(group, left + 6, y + 27, step, 12, ACCENT, "bold", class_="step-badge")
            ty += 20
            labels = _wrap(re.sub(r"^S\d+\b\s*[.:\-–—]?\s*", "", _label(node)) or _label(node),
                           max(40, w - 34), 16)
        elif role == "milestone":
            _element(group, "polygon", points=_points(((left + 6, y + 10), (left + 12, y + 16),
                                                       (left + 6, y + 22), (left, y + 16))),
                     fill="#a96e35", class_="milestone-mark")
            _text(group, left + 19, y + 20, "Milestone", 11, "#855a36", "bold")
            ty += 12
    for label in labels:
        _text(group, left, ty, label, 16, INK, "bold", class_="node-label")
        ty += 20
    for value in details:
        _text(group, left, ty, value, 12, MUTED, class_="node-detail")
        ty += 16
    for port in node.get("ports", []):
        px, py = port_xy(node, port)
        side = _port_side(port)
        _element(group, "circle", cx=px, cy=py, r=3.25, fill=PAPER, stroke=ACCENT,
                 stroke_width=1.4, class_="node-port", data_port_id=port["port_id"],
                 data_direction=port.get("direction"), data_side=side)
        placement = {"left": (px - 7, py - 5, "end"), "right": (px + 7, py - 5, "start"),
                     "top": (px + 7, py - 8, "start"), "bottom": (px + 7, py + 15, "start")}
        lx, ly, anchor = placement[side]
        _text(group, lx, ly, port.get("label") or port["port_id"], 10, MUTED,
              anchor=anchor, class_="port-label", data_port_id=port["port_id"])


def _edge_visual(group, route, channel):
    style = CHANNELS[channel]
    _element(group, "polyline", points=_points(route), fill="none", stroke=style["color"], stroke_width=2.3,
             stroke_dasharray=style["dash"] or "none", stroke_linecap="round", stroke_linejoin="round",
             class_="edge-line")
    prev, tip = route[-2:]
    length = math.dist(prev, tip)
    if length == 0:
        return
    ux, uy = (tip[0] - prev[0]) / length, (tip[1] - prev[1]) / length
    head = min(length, 10)
    base_x, base_y = tip[0] - head * ux, tip[1] - head * uy
    left = (base_x - uy * 4.1, base_y + ux * 4.1)
    right = (base_x + uy * 4.1, base_y - ux * 4.1)
    _element(group, "polygon", points=_points((tip, left, right)), fill=style["color"], class_="edge-head")


def _edge_label(group, spec, label, points, channel):
    lines = _wrap(label, 155, 11)
    width = max(text_width(line, 11) for line in lines) + 12
    height = len(lines) * 13 + 5
    barriers = []
    for node in spec["nodes"]:
        x, y, w, h = _box(node)
        barriers.append((x-3, y-3, x+w+3, y+h+3))
    if spec.get("diagram_kind") == "technical_route":
        barriers.extend(_phase_barrier(stage, index) for index, stage in enumerate(spec["stages"], 1))
    candidates = []
    for index, (a, b) in enumerate(zip(points, points[1:])):
        x, y = (a[0]+b[0])/2, (a[1]+b[1])/2
        if abs(a[0]-b[0]) >= abs(a[1]-b[1]):
            positions = ((x-width/2, y-height-5), (x-width/2, y+5))
        else:
            positions = ((x+5, y-height/2), (x-width-5, y-height/2))
        for side, (left, top) in enumerate(positions):
            right, bottom = left + width, top + height
            outside = left < 3 or top < 3 or right > spec["width"]-3 or bottom > spec["height"]-3
            overlap = sum(max(0, min(right, r) - max(left, l)) * max(0, min(bottom, b) - max(top, t))
                          for l, t, r, b in barriers)
            candidates.append((outside, overlap, -math.dist(a, b), -index, side, left, top))
    _, _, _, _, _, x, y = min(candidates)
    _rect(group, x, y, width, height, rx=4, fill=PAPER, class_="edge-label-background")
    for index, line in enumerate(lines):
        _text(group, x + width/2, y + 12 + index * 13, line, 11, CHANNELS[channel]["color"],
              anchor="middle", class_="edge-label")


def _edge_group(parent, spec, edge):
    channel = edge.get("channel", "material")
    route = edge_points(spec, edge)
    if len(route) < 2 or channel not in CHANNELS:
        return
    group = _group(parent, "edge", edge["edge_id"], edge, data_edge_id=edge["edge_id"], data_channel=channel,
                   data_source=edge["source"], data_target=edge["target"], data_source_port=edge.get("source_port"),
                   data_target_port=edge.get("target_port"), data_recycle="true" if edge.get("recycle") else None)
    _edge_visual(group, route, channel)
    label = _text_value(edge.get("label") or edge.get("channel_label")) or ("Recycle" if edge.get("recycle") else "")
    if label:
        _edge_label(group, spec, label, route, channel)


def _stage_group(parent, stage, number):
    x, y, w, h = _box(stage)
    group = _group(parent, "stage", stage["stage_id"], stage, data_stage_id=stage["stage_id"])
    _rect(group, x, y, w, h, fill="#f1f6f8" if number % 2 else "#f5f8fa", stroke=FRAME, stroke_width=1, rx=12)
    lines = _phase_heading(stage, number, w)
    _rect(group, x + 17, y + 15, 3, 22 + 19 * (len(lines) - 1), fill=ACCENT, rx=1)
    for index, text in enumerate(lines):
        _text(group, x + 28, y + 31 + 19 * index, text, 17, INK, "bold")
    for index, text in enumerate(_phase_rows(stage, w)):
        _text(group, x + 18, y + 53 + 19 * (len(lines) - 1) + 16 * index, text, 12, MUTED)


def _inset_group(parent, spec, inset, index):
    node = next((item for item in spec["nodes"]
                 if item["id"] == inset["target"] or item.get("element_id") == inset["target"]), None)
    if node is None:
        return
    group = _group(parent, "inset", inset["element_id"], inset, data_target=inset["target"])
    bx, by, bw, bh = _box(node)
    x, y, w, h = _box(inset)
    badge = chr(65 + index) if index < 26 else str(index + 1)
    badge_x = bx + bw - 12 - 32 * (index % 3)
    _element(group, "circle", cx=badge_x, cy=by+3, r=11, fill=ACCENT)
    _text(group, badge_x, by+7, badge, 12, PAPER, "bold", "middle")
    _rect(group, x, y, w, h, fill="#f4f9fa", stroke=ACCENT, stroke_width=1.2, rx=9)
    _element(group, "circle", cx=x+23, cy=y+24, r=11, fill=ACCENT)
    _text(group, x+23, y+28, badge, 12, PAPER, "bold", "middle")
    headings = _wrap(inset.get("label") or f"Detail of {_label(node)}", w-64, 14)
    for row, value in enumerate(headings):
        _text(group, x+42, y+29+17*row, value, 14, INK, "bold")
    _glyph(group, _node_kind(node), x+14, y+54, min(69, h-62))
    ports = " · ".join(_text_value(port.get("label") or port["port_id"]) for port in node.get("ports", []))
    detail = [_label(node), _text_value(inset.get("note", inset.get("notes"))), ports]
    baseline = y+70+17*max(0, len(headings)-1)
    for value in detail:
        for text in _wrap(value, w-107, 11):
            _text(group, x+93, baseline, text, 11, MUTED)
            baseline += 14


def _heading(parent, spec):
    width, height = spec["width"], spec["height"]
    group = _group(parent, "background", "canvas")
    _rect(group, 0, 0, width, height, fill=PAPER)
    heading = _group(parent, "title", "heading")
    name = spec.get("title") or {"apparatus": "Experimental apparatus",
                                 "process_flow": "Process flow",
                                 "technical_route": "Technical route"}.get(spec.get("diagram_kind"), "Diagram")
    subtitle = {"apparatus": "EXPERIMENTAL APPARATUS", "process_flow": "PROCESS FLOW",
                "technical_route": "TECHNICAL ROUTE"}.get(spec.get("diagram_kind"), "")
    _text(heading, MARGIN, 34, subtitle, 12, ACCENT, "bold")
    for index, line in enumerate(_wrap(name, spec.get("heading_width", width) - 2*MARGIN, 31)):
        _text(heading, MARGIN, 75 + index * 37, line, 31, INK, "bold")


def _legend(parent, spec):
    w, y = spec.get("heading_width", spec["width"]), spec["legend_y"]
    group = _group(parent, "legend", "rule")
    _line(group, (MARGIN, y - 20), (w - MARGIN, y - 20), stroke=FRAME, stroke_width=1)
    for index, (channel, style) in enumerate(CHANNELS.items()):
        x = MARGIN + index * (w - 2*MARGIN) / 3
        group = _group(parent, "legend", channel, data_channel=channel)
        _edge_visual(group, [(x, y+7), (x+48, y+7)], channel)
        _text(group, x+62, y+12, style["label"], 13, INK)


def _scene(spec):
    scene = ET.Element("scene")
    layers = {layer: ET.SubElement(scene, "layer", id=f"layer-{layer}",
                                   label=label) for layer, label in LAYERS.items()}
    _heading(layers["background"], spec)
    for number, stage in enumerate(spec["stages"], 1):
        if all(key in stage for key in ("x", "y", "width", "height")):
            _stage_group(layers["stages"], stage, number)
    for edge in spec["edges"]:
        _edge_group(layers["edges"], spec, edge)
    for node in spec["nodes"]:
        _node_group(layers["nodes"], spec, node)
    for index, inset in enumerate(spec["insets"]):
        _inset_group(layers["insets"], spec, inset, index)
    _legend(layers["legend"], spec)
    return scene


def render_svg(spec):
    """Render named SVG layers with individually stable element groups."""
    width, height = _num(spec["width"]), _num(spec["height"])
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<svg xmlns="http://www.w3.org/2000/svg" xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape"'
             f' width="{width}" height="{height}" viewBox="0 0 {width} {height}" role="img" version="1.1">']
    title = ET.Element("title")
    title.text = _text_value(spec.get("title") or spec.get("diagram_kind"))
    lines.append("  " + ET.tostring(title, encoding="unicode"))
    for layer in _scene(spec):
        lines.append(f'  <g id="{layer.attrib["id"]}" inkscape:groupmode="layer" inkscape:label="{layer.attrib["label"]}">')
        lines.extend("    " + ET.tostring(group, encoding="unicode") for group in layer)
        lines.append("  </g>")
    lines.append("</svg>")
    return "\n".join(lines) + "\n"


def _style(**attrs):
    return "".join(f"{key}={value};" for key, value in attrs.items() if value is not None)


def _vertex(root, key, parent, box, style, value="", metadata=None, relative=False, offset=None):
    attrs = {"id": key, "parent": parent, "vertex": "1", "style": style, "value": value}
    attrs.update(metadata or {})
    cell = ET.SubElement(root, "mxCell", attrs)
    xywh = {name: _num(number) for name, number in zip(("x", "y", "width", "height"), box)}
    if relative:
        xywh["relative"] = "1"
    geometry = ET.SubElement(cell, "mxGeometry", xywh, **{"as": "geometry"})
    if offset:
        ET.SubElement(geometry, "mxPoint", x=_num(offset[0]), y=_num(offset[1]), **{"as": "offset"})
    return cell


def _mx_connection(root, key, parent, source, target, channel, points, value="", metadata=None,
                   anchors=(.5, .5, .5, .5)):
    style = CHANNELS[channel]
    ax, ay, bx, by = map(_num, anchors)
    geometry_style = _style(
        html=0, rounded=0, noEdgeStyle=1, strokeColor=style["color"], strokeWidth=2.3,
        startArrow="none", endArrow="block", endSize=8, endFill=1,
        dashed=int(bool(style["dash"])), dashPattern=style["dash"] or None, fixDash=1,
        exitX=ax, exitY=ay, exitPerimeter=0, entryX=bx, entryY=by, entryPerimeter=0,
        fontColor=style["color"], fontSize=11, labelBackgroundColor=PAPER)
    attrs = {"id": key, "parent": parent, "source": source, "target": target,
             "edge": "1", "style": geometry_style, "value": value, "data-channel": channel}
    attrs.update(metadata or {})
    cell = ET.SubElement(root, "mxCell", attrs)
    geometry = ET.SubElement(cell, "mxGeometry", relative="1", **{"as": "geometry"})
    if len(points) > 2:
        route = ET.SubElement(geometry, "Array", {"as": "points"})
        for x, y in points[1:-1]:
            ET.SubElement(route, "mxPoint", x=_num(x), y=_num(y))
    return cell


def _coordinates(item, *names):
    return [float(item.get(name, 0)) for name in names]


def _parse_points(value):
    return [tuple(map(float, point.split(","))) for point in value.split()]


def _primitive(root, item, key, parent, offset=(0, 0), metadata=None):
    ox, oy = offset
    stroke, fill = item.get("stroke", "none"), item.get("fill", INK)
    width = item.get("stroke-width", 1)
    dash = item.get("stroke-dasharray", "none")
    common = _style(fillColor=fill, strokeColor=stroke, strokeWidth=width, html=0,
                    dashed=int(dash != "none"), dashPattern=dash if dash != "none" else None)
    metadata = dict(metadata or {})
    metadata.update({name: value for name, value in item.attrib.items() if name.startswith("data-")})
    if item.tag == "text":
        x, y, size = _coordinates(item, "x", "y", "font-size")
        align = {"start": "left", "middle": "center", "end": "right"}.get(item.get("text-anchor"), "left")
        label_width = max(12, text_width(item.text or "", size) + 9)
        left = x - {"left": 0, "center": .5, "right": 1}[align] * label_width
        label_style = "text;" + _style(html=0, fontColor=fill, fontSize=_num(size), align=align,
                                       fontStyle=int(item.get("font-weight") == "bold"), verticalAlign="middle",
                                       whiteSpace="nowrap", spacing=0, strokeColor="none", fillColor="none")
        return _vertex(root, key, parent, (left-ox, y-size-oy, label_width, size+4), label_style,
                       item.text or "", metadata)
    if item.tag == "rect":
        x, y, w, h = _coordinates(item, "x", "y", "width", "height")
        radius = float(item.get("rx", 0))
        return _vertex(root, key, parent, (x-ox, y-oy, w, h),
                       common + _style(rounded=int(radius > 0), absoluteArcSize=1,
                                       arcSize=_num(2*radius)), metadata=metadata)
    if item.tag in {"circle", "ellipse"}:
        x, y = _coordinates(item, "cx", "cy")
        rx = float(item.get("r", item.get("rx", 0)))
        ry = float(item.get("r", item.get("ry", 0)))
        return _vertex(root, key, parent, (x-rx-ox, y-ry-oy, 2*rx, 2*ry),
                       "ellipse;" + common + "aspect=fixed;" * (rx == ry), metadata=metadata)
    if item.tag == "line":
        x1, y1, x2, y2 = _coordinates(item, "x1", "y1", "x2", "y2")
        points = [(x1, y1), (x2, y2)]
    else:
        points = _parse_points(item.attrib["points"])
    if item.tag == "polygon":
        x, y = min(point[0] for point in points), min(point[1] for point in points)
        w, h = max(point[0] for point in points)-x, max(point[1] for point in points)-y
        shape = "rhombus;" if len(points) == 4 else "triangle;"
        if len(points) == 3:
            tips = [point for point in points if sum(other[0] == point[0] for other in points) == 1]
            if tips and tips[0][0] == x:
                shape += "direction=west;"
        return _vertex(root, key, parent, (x-ox, y-oy, w, h), shape + common, metadata=metadata)
    for index, (a, b) in enumerate(zip(points, points[1:])):
        ax, ay, bx, by = a[0], a[1], b[0], b[1]
        length = math.dist(a, b)
        if length == 0:
            continue
        angle = math.degrees(math.atan2(by-ay, bx-ax))
        x, y = (ax+bx-length)/2, (ay+by)/2
        _vertex(root, f"{key}:{index}", parent, (x-ox, y-oy-.5, length, 1),
                "shape=line;" + common + _style(rotation=_num(angle)), metadata=metadata)
    return None


def render_drawio(spec):
    """Render editable native draw.io layer, vertex, port and connected edge cells."""
    width, height = _num(spec["width"]), _num(spec["height"])
    doc = ET.Element("mxfile", host="app.diagrams.net", compressed="false")
    diagram = ET.SubElement(doc, "diagram", id="f03-diagram",
                            name=_text_value(spec.get("title") or spec.get("diagram_kind"))[:100])
    graph = ET.SubElement(diagram, "mxGraphModel", dx=width, dy=height, grid="0", page="1",
                          pageWidth=width, pageHeight=height, pageScale="1", math="0")
    root = ET.SubElement(graph, "root")
    ET.SubElement(root, "mxCell", id="0")
    nodes = {node["id"]: node for node in spec["nodes"]}
    edges = {edge["edge_id"]: edge for edge in spec["edges"]}
    for layer in _scene(spec):
        layer_id = layer.attrib["id"]
        ET.SubElement(root, "mxCell", id=layer_id, value=layer.attrib["label"], parent="0")
        for group in layer:
            role = group.attrib["data-role"]
            metadata = {key: value for key, value in group.attrib.items() if key.startswith("data-")}
            if role == "edge":
                edge = edges[metadata["data-edge-id"]]
                key = f"edge:{_safe(edge['edge_id'])}"
                points = _parse_points(group[0].attrib["points"])
                cells, anchors = [], []
                for end, point in (("source", points[0]), ("target", points[-1])):
                    node_key, port_key = edge[end], edge.get(f"{end}_port")
                    if port_key:
                        cells.append(f"port:{_safe(node_key)}:{_safe(port_key)}")
                        anchors.extend((.5, .5))
                    else:
                        cells.append(f"node:{_safe(node_key)}")
                        x, y, w, h = _box(nodes[node_key])
                        anchors.extend(((point[0]-x)/w, (point[1]-y)/h))
                label = _text_value(edge.get("label") or edge.get("channel_label")) or ("Recycle" if edge.get("recycle") else "")
                _mx_connection(root, key, layer_id, *cells, edge.get("channel", "material"),
                               points, label, metadata, anchors)
            elif role == "node":
                node = nodes[metadata["data-node-id"]]
                key = f"node:{_safe(node['id'])}"
                x, y, w, h = _box(node)
                _primitive(root, group[0], key, layer_id, metadata={**metadata, "data-label": _label(node)})
                for index, primitive in enumerate(group[1:]):
                    if primitive.get("class") == "node-port":
                        port_key = primitive.attrib["data-port-id"]
                        px, py, r = _coordinates(primitive, "cx", "cy", "r")
                        port_style = ("ellipse;perimeter=ellipsePerimeter;port=1;resizable=0;"
                                      + _style(fillColor=PAPER, strokeColor=ACCENT, strokeWidth=1.4))
                        _vertex(root, f"port:{_safe(node['id'])}:{_safe(port_key)}", key,
                                ((px-x)/w, (py-y)/h, 2*r, 2*r), port_style, metadata={
                                    "data-port-id": port_key, "data-node-id": node["id"],
                                    "data-direction": primitive.get("data-direction", "both"),
                                }, relative=True, offset=(-r, -r))
                    else:
                        _primitive(root, primitive, f"{key}:part:{index}", key, (x, y))
            elif role == "legend" and group.get("data-channel"):
                channel = group.attrib["data-channel"]
                points = _parse_points(group[0].attrib["points"])
                key = f"legend:{channel}"
                for suffix, point in zip(("source", "target"), points):
                    _vertex(root, f"{key}:{suffix}", layer_id, (*point, 0, 0), "opacity=0;")
                _mx_connection(root, key, layer_id, f"{key}:source", f"{key}:target",
                               channel, points, metadata=metadata)
                _primitive(root, group[-1], key + ":label", layer_id)
            else:
                entity = metadata.get("data-stage-id", metadata["data-element-id"])
                key = f"{role}:{_safe(entity)}"
                for index, primitive in enumerate(group):
                    part_key = f"{key}:part:{index}" if index else key
                    _primitive(root, primitive, part_key, layer_id, metadata=metadata if index == 0 else None)
    ET.indent(doc, space="  ")
    return ET.tostring(doc, encoding="unicode", xml_declaration=True) + "\n"


def place_added_nodes(spec, baseline):
    """Pack additions into unused space, leaving room for existing routes and captions."""
    existing = {node["id"]: node for node in baseline["nodes"]}
    occupied = []
    for node in spec["nodes"]:
        if node["id"] in existing:
            for key in ("x", "y", "width", "height"):
                node[key] = existing[node["id"]][key]
            occupied.append(_box(node))
    occupied.extend(map(_box, spec.get("insets", [])))
    for edge in baseline["edges"]:
        path = edge_points(baseline, edge)
        for a, b in zip(path, path[1:]):
            occupied.append((min(a[0], b[0]), min(a[1], b[1]), abs(a[0]-b[0]), abs(a[1]-b[1])))
    for node in spec["nodes"]:
        if node["id"] in existing:
            continue
        _node_size(node, spec["diagram_kind"])
        w, h = node["width"], node["height"]
        left, top = MARGIN, min((n["y"] for n in existing.values()), default=112)
        right, bottom = spec["width"] - MARGIN, spec["legend_y"] - 42
        stage = next((s for s in spec["stages"] if s["stage_id"] == node.get("stage_id")), None)
        if stage:
            left, top = stage["x"]+25, _phase_barrier(stage, spec["stages"].index(stage)+1)[3]+20
            right, bottom = stage["x"]+stage["width"]-25, stage["y"]+stage["height"]-20
        xs = sorted({left, *(x+width+70 for x, y, width, height in occupied)})
        ys = sorted({top, *(y+height+50 for x, y, width, height in occupied)})
        slot = next(((x, y) for y in ys for x in xs
                     if x >= left and y >= top and x+w <= right and y+h <= bottom
                     and all(x+w+40 <= a or a+c+40 <= x or y+h+25 <= b or b+d+25 <= y
                             for a, b, c, d in occupied)), None)
        if slot is None:
            if stage and spec.get("orientation") == "vertical" and top+h > bottom:
                raise ValueError("New activity is too tall for its fixed stage")
            if stage and spec.get("orientation") != "vertical":
                x, y = left, bottom+70
                if x+w > right:
                    raise ValueError("New activity is too wide for its fixed stage")
                stage["height"] = y+h+25-stage["y"]
                spec["legend_y"] = max(spec["legend_y"], y+h+105)
                spec["height"] = max(spec["height"], spec["legend_y"]+64)
            else:
                x, y = spec["width"]+50, top
                if stage:
                    stage["width"] = x+w+25-stage["x"]
                spec.setdefault("heading_width", spec["width"])
                spec["width"] = x+w+96
                spec["legend_y"] = max(spec["legend_y"], y+h+80)
                spec["height"] = max(spec["height"], spec["legend_y"]+64)
        else:
            x, y = slot
        node.update(x=x, y=y)
        occupied.append(_box(node))
