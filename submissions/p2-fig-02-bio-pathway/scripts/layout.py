"""Stable compartment geometry, topology, and visual data mappings."""

from collections import defaultdict, deque
from copy import deepcopy
import heapq
import itertools
import math
import unicodedata


COMPARTMENT_ORDER = (
    "extracellular", "plasma_membrane", "cytoplasm", "mitochondria",
    "endoplasmic_reticulum", "unspecified", "nucleus",
)
INK = "#172b39"
MUTED = "#49616d"
PAPER = "#ffffff"
EDGE_RULES = {
    "activation": ("#22564f", "triangle", "none", "", ""),
    "inhibition": ("#9b3b39", "bar", "none", "", ""),
    "modification": ("#805728", "modification", "none", "", ""),
    "binding": ("#415d79", "dot", "dot", "", ""),
    "transport": ("#345d96", "transport", "none", "", ""),
    "uncertain": ("#5c5766", "none", "none", "6 5", "?"),
}
COMPAINT = {
    "extracellular": ("#edf6f9", "#afc9d6"),
    "plasma_membrane": ("#bcced1", "#446c75"),
    "cytoplasm": ("#f4f7f5", "#b5cec6"),
    "mitochondria": ("#faf1ea", "#d0af96"),
    "endoplasmic_reticulum": ("#eef2f9", "#a7bad3"),
    "nucleus": ("#f2eef9", "#a098bc"),
    "unspecified": ("#f6f5f3", "#c0bcb5"),
}
COLORS = ("#75aacf", "#fff0dc", "#e79a73")
FC_LIMIT = 2.0
P_THRESHOLD = 0.05
GEOMETRY = ("x", "y", "width", "height")


def n(value):
    number = round(float(value), 3)
    return str(int(number)) if number.is_integer() else str(number)


def text_width(value, size):
    widths = {"i": .26, "l": .26, "I": .3, "m": .89, "w": .78, "W": .95,
              "M": .85, " ": .3, ".": .29, ":": .3, "-": .36}
    return size * sum(1 if unicodedata.east_asian_width(char) in ("W", "F") else
                      widths.get(char, .66 if char.isupper() else .56) for char in value)


def wrap_text(value, size, max_width):
    words = str(value).split()
    result, line = [], ""
    for word in words:
        extension = (line + " " + word).strip()
        if text_width(extension, size) <= max_width:
            line = extension
            continue
        if line:
            result.append(line)
        line = ""
        for char in word:
            if line and text_width(line + char, size) > max_width:
                result.append(line)
                line = ""
            line += char
    if line:
        result.append(line)
    return result


def number(item, field):
    value = item.get(field)
    if isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value):
        return value
    return None


def fc_color(value):
    ratio = min(1, abs(value) / FC_LIMIT)
    end = COLORS[0] if value < 0 else COLORS[2]
    start_rgb, end_rgb = ([int(color[i:i+2], 16) for i in (1, 3, 5)] for color in (COLORS[1], end))
    return "#" + "".join(f"{round(a + (b-a) * ratio):02x}" for a, b in zip(start_rgb, end_rgb))


def node_visual(node):
    kind = node["kind"]
    fill, stroke, shape = {
        "gene": ("#ffffff", "#73588e", "gene"),
        "protein": ("#ffffff", "#31565a", "protein"),
        "complex": ("#ffffff", "#31565a", "complex"),
        "metabolite": ("#f8f5e9", "#756746", "small_molecule"),
        "small_molecule": ("#f8f5e9", "#756746", "small_molecule"),
        "cell_type": ("#edf5f9", "#496881", "cell_type"),
        "placeholder": ("#f4f2f5", "#797180", "placeholder"),
    }.get(kind, ("#ffffff", "#31565a", "protein"))
    if node.get("transmembrane"):
        shape = "receptor"
    value = number(node, "log2FC")
    p_value = number(node, "p_val")
    significant = p_value is not None and p_value < P_THRESHOLD
    return {"fill": fill if value is None else fc_color(value),
            "stroke": "#40306e" if significant else stroke,
            "shape": shape, "stroke_width": 2.7 if significant else 1.55,
            "significant": significant, "font_style": "italic" if kind == "gene" else "normal"}


def confidence_width(value):
    return 1.4 + 2.2 * value


def edge_visual(edge):
    stroke, head, tail, dash, badge = EDGE_RULES[edge["kind"]]
    value = number(edge, "confidence")
    return {
        "stroke": stroke, "head": head, "tail": tail, "dash": dash,
        "stroke_width": 1.8 if value is None else confidence_width(value),
        "badge": badge or (edge.get("modification") if edge["kind"] == "modification" else "") or "",
    }


def compartment_kind(compartment):
    return compartment.get("kind") or compartment["compartment_id"]


def box(node):
    return tuple(node[key] for key in GEOMETRY)


def _metrics(node, entities):
    member_labels = [entities[item]["label"] for item in node.get("members", []) if item in entities]
    member_rows = wrap_text("  ·  ".join(member_labels), 11, 214)
    labels = wrap_text(node["label"], 16, 222)
    height = max(53, 23 + max(1, len(labels)) * 18 + (len(member_rows) * 15 + 6 if member_rows else 0))
    if node.get("transmembrane"):
        height = max(76, height)
    return max(146, math.ceil(max((text_width(label, 16) for label in labels), default=0) + 40),
               math.ceil(max((text_width(label, 11) for label in member_rows), default=0) + 38)), height


def _placed_rows(nodes, edges):
    order = {node["entity_id"]: index for index, node in enumerate(nodes)}
    outgoing = defaultdict(list)
    degree = dict.fromkeys(order, 0)
    rank = dict.fromkeys(order, 0)
    for edge in edges:
        source, target = edge["source"], edge["target"]
        if (source not in order or target not in order or source == target or edge.get("feedback")
                or edge["kind"] in ("binding", "uncertain")
                or edge.get("direction", "directed") != "directed"):
            continue
        if edge["kind"] == "inhibition" and order[source] > order[target]:
            continue
        outgoing[source].append(target)
        degree[target] += 1
    ready = deque(item for item in order if degree[item] == 0)
    placed = set()
    while ready or len(placed) < len(order):
        if not ready:
            ready.append(next(item for item in order if item not in placed))
        source = ready.popleft()
        if source in placed:
            continue
        placed.add(source)
        for target in outgoing[source]:
            if target in placed:
                continue
            rank[target] = max(rank[target], rank[source] + 1)
            degree[target] -= 1
            if degree[target] == 0:
                ready.append(target)
    rows = defaultdict(list)
    for node in nodes:
        rows[rank[node["entity_id"]]].append(node)
    return [row[index:index + 4] for level in sorted(rows) for row in [rows[level]]
            for index in range(0, len(row), 4)]


def _clean(points):
    output = []
    for point in points:
        if output and point == output[-1]:
            continue
        if len(output) >= 2:
            a, b = output[-2:]
            if (a[0] == b[0] == point[0] and (b[1] - a[1]) * (point[1] - b[1]) > 0
                    or a[1] == b[1] == point[1] and (b[0] - a[0]) * (point[0] - b[0]) > 0):
                output.pop()
        output.append(point)
    return [list(point) for point in output]


def _ports(node, distance, occupied):
    x, y, width, height = box(node)
    centers = {
        "top": ((x + width / 2, y), (0, -distance)),
        "right": ((x + width, y + height / 2), (distance, 0)),
        "bottom": ((x + width / 2, y + height), (0, distance)),
        "left": ((x, y + height / 2), (-distance, 0)),
    }
    ports = {}
    shape = node_visual(node)["shape"]
    for side, (anchor, (dx, dy)) in centers.items():
        horizontal = not dx
        flat = shape != "cell_type" and (horizontal or shape != "small_molecule")
        length = width if horizontal else height
        offsets = (0, -10, 10, -19, 19) if flat and anchor in occupied else (0,)
        options = []
        for offset in offsets:
            if abs(offset) > length * .31:
                continue
            px = anchor[0] + (offset if horizontal else 0)
            py = anchor[1] + (0 if horizontal else offset)
            point = (px, py)
            options.append((point, (px+dx, py+dy), (105 if point in occupied else 0) + abs(offset)))
        ports[side] = options
    return ports


def _inside(point, rect):
    x, y = point
    left, top, right, bottom = rect
    return left < x < right and top < y < bottom


def _hits(first, second, rect):
    x, y = first
    u, v = second
    left, top, right, bottom = rect
    if x == u:
        return left < x < right and min(y, v) < bottom and max(y, v) > top
    return top < y < bottom and min(x, u) < right and max(x, u) > left


def _movement(a, b):
    if a[0] != b[0]:
        return int(b[0] < a[0])
    return 2 + int(b[1] < a[1])


def _route(edge, source, target, obstacles, bounds, used, terminals):
    x, y, w, h = bounds
    source_ports, target_ports = (_ports(source, 16, terminals[source["entity_id"]]),
                                  _ports(target, 16, terminals[target["entity_id"]]))
    if source["entity_id"] == target["entity_id"]:
        a, b, _ = min(source_ports["right"], key=lambda port: port[2])
        d, c, _ = min(source_ports["top"], key=lambda port: port[2])
        return _clean([a, b, (b[0], c[1]), c, d])
    same_band = source["compartment_id"] == target["compartment_id"]
    forward = source["y"] + source["height"] / 2 < target["y"] + target["height"] / 2
    same_row = abs(source["y"] - target["y"]) < 12
    feedback = edge.get("feedback") or (edge["kind"] == "inhibition" and same_band and not forward and not same_row)
    cross = not same_band
    if cross and not feedback:
        entrances, exits = (("bottom",), ("top",)) if forward else (("top",), ("bottom",))
    elif same_row:
        entrances = ("right", "top", "bottom", "left") if source["x"] < target["x"] else (
            "left", "top", "bottom", "right")
        exits = ("left", "top", "bottom", "right") if source["x"] < target["x"] else (
            "right", "top", "bottom", "left")
    elif feedback:
        entrances = exits = ("right", "left", "bottom", "top")
    else:
        entrances, exits = (("bottom", "right", "left", "top"), ("top", "right", "left", "bottom"))
    perimeter = {x, w, *[coordinate for a, _, c, _ in obstacles for coordinate in (a, c)]}
    row_lines = {y, h, *[coordinate for _, a, _, c in obstacles for coordinate in (a, c)]}
    for options in (*source_ports.values(), *target_ports.values()):
        for _, stem, _ in options:
            perimeter.add(stem[0])
            row_lines.add(stem[1])
    xs = [value for value in sorted(perimeter) if x <= value <= w]
    ys = [value for value in sorted(row_lines) if y <= value <= h]
    valid = {(i, j) for i, candidate_x in enumerate(xs) for j, candidate_y in enumerate(ys)
             if not any(_inside((candidate_x, candidate_y), obstacle) for obstacle in obstacles)}
    goals = {}
    for pos, side in enumerate(exits):
        for end, stem, reuse_cost in target_ports[side]:
            if stem[0] in xs and stem[1] in ys:
                vertex = (xs.index(stem[0]), ys.index(stem[1]))
                if vertex in valid:
                    goals[vertex] = (end, side, reuse_cost + pos * 35)
    todo, cost, paths = [], {}, {}
    serial = itertools.count()
    for pos, side in enumerate(entrances):
        for start, stem, reuse_cost in source_ports[side]:
            if stem[0] not in xs or stem[1] not in ys:
                continue
            vertex = (xs.index(stem[0]), ys.index(stem[1]))
            if vertex not in valid:
                continue
            state = (*vertex, _movement(start, stem))
            charge = reuse_cost + pos * (48 if feedback else 35)
            cost[state] = charge
            paths[state] = (start, stem)
            heapq.heappush(todo, (charge, next(serial), state))
    if not goals:
        raise ValueError(f"Target ports blocked for edge {edge['edge_id']}")
    best, result = math.inf, None
    while todo:
        price, _, state = heapq.heappop(todo)
        if price != cost[state]:
            continue
        if price >= best:
            break
        i, j, last_move = state
        a = (xs[i], ys[j])
        if (i, j) in goals:
            end, _, penalty = goals[i, j]
            entry = _movement(a, end)
            trial = price + penalty + (16 if last_move != entry else 0)
            if last_move != (entry ^ 1) and trial < best:
                best, result = trial, (*paths[state], end)
        for ii, jj, move in ((i+1, j, 0), (i-1, j, 1), (i, j+1, 2), (i, j-1, 3)):
            vertex = (ii, jj, move)
            if (ii, jj) not in valid or move == (last_move ^ 1):
                continue
            b = (xs[ii], ys[jj])
            if any(_hits(a, b, obstacle) for obstacle in obstacles):
                continue
            direction = move // 2
            lo, hi = sorted((a[direction], b[direction]))
            overlap = sum(max(0, min(hi, last) - max(lo, first))
                          for first, last in used.get((direction, a[1-direction]), []))
            trial = price + hi - lo + (23 if last_move != move else 0) + overlap * .85
            if trial < cost.get(vertex, math.inf):
                cost[vertex] = trial
                paths[vertex] = (*paths[state], b)
                heapq.heappush(todo, (trial, next(serial), vertex))
    if result is None:
        raise ValueError(f"No unobstructed route for edge {edge['edge_id']}")
    return _clean(result)


def _annotation_bounds(x, y, text, badge):
    width = max(19 if badge else 28, text_width(text, 12 if badge else 11) + (12 if badge else 9))
    return (x-width/2, y-10, x+width/2, y+10)


def _overlap(first, second):
    return min(first[2], second[2]) > max(first[0], second[0]) and min(first[3], second[3]) > max(first[1], second[1])


def _annotation_position(route, text, badge, boxes, segments, bounds):
    length_preference = sorted(zip(route, route[1:]), key=lambda pair: -math.dist(*pair))
    candidates = []
    for index, (a, b) in enumerate(length_preference):
        vertical = a[0] == b[0]
        for order, fraction in enumerate((.5, .35, .65, .22, .78)):
            x, y = (a[0] + fraction * (b[0] - a[0]), a[1] + fraction * (b[1] - a[1]))
            measured = _annotation_bounds(x, y, text, badge)
            offset = (measured[2] - measured[0]) / 2 + 6 if vertical else 15
            for distance in (offset, -offset, offset + 11, -offset - 11):
                xx, yy = (x + distance, y) if vertical else (x, y - distance)
                rect = _annotation_bounds(xx, yy, text, badge)
                if rect[0] < bounds[0] or rect[1] < bounds[1] or rect[2] > bounds[2] or rect[3] > bounds[3]:
                    continue
                penalty = sum(_overlap(rect, other) for other in boxes) * 1000
                penalty += sum(_hits(start, end, rect) for start, end in segments) * 100
                candidates.append((penalty + index*2 + abs(distance)*.12 + order*.3, xx, yy, rect))
    if not candidates:
        first, last = length_preference[0]
        x, y = (first[0]+last[0])/2, (first[1]+last[1])/2
        return [x, y], _annotation_bounds(x, y, text, badge)
    _, x, y, rect = min(candidates)
    return [x, y], rect


def _place_annotations(spec, changed):
    boxes = [(x-3, y-3, x+w+3, y+h+3) for x, y, w, h in map(box, spec["entities"])]
    all_routes = [edge["route"] for edge in spec["edges"]]
    segments = [(a, b) for route in all_routes for a, b in zip(route, route[1:])]
    canvas = spec["canvas"]
    bounds = (183, canvas["body_y"], canvas["width"]-36, canvas["legend_y"]-23)
    for edge in spec["edges"]:
        if edge["edge_id"] in changed:
            continue
        for field, content in (("badge_position", edge_visual(edge)["badge"]), ("label_position", edge.get("label"))):
            if content and edge.get(field):
                boxes.append(_annotation_bounds(*edge[field], content, field == "badge_position"))
    for edge in spec["edges"]:
        if edge["edge_id"] not in changed:
            continue
        for field, content in (("badge_position", edge_visual(edge)["badge"]), ("label_position", edge.get("label"))):
            if content:
                edge[field], rect = _annotation_position(edge["route"], content, field == "badge_position",
                                                          boxes, segments, bounds)
                boxes.append(rect)
            else:
                edge.pop(field, None)


def reroute(spec, edge_ids=None, annotations=None):
    entities = {item["entity_id"]: item for item in spec["entities"]}
    edge_ids = None if edge_ids is None else set(edge_ids)
    canvas = spec["canvas"]
    occupied = defaultdict(list)
    terminals = defaultdict(set)
    to_calculate = []
    for edge in spec["edges"]:
        if edge_ids is None or edge["edge_id"] in edge_ids or not edge.get("route"):
            to_calculate.append(edge)
        else:
            _record_route(occupied, terminals, edge)
    for edge in to_calculate:
        source, target = entities[edge["source"]], entities[edge["target"]]
        obstacles = []
        for item in entities.values():
            x, y, w, h = box(item)
            padding = 0 if item["entity_id"] in (edge["source"], edge["target"]) else 9
            obstacles.append((x - padding, y - padding, x + w + padding, y + h + padding))
        bounds = (185, canvas["body_y"] + 3, canvas["width"] - 47, canvas["legend_y"] - 32)
        edge["route"] = _route(edge, source, target, obstacles, bounds, occupied, terminals)
        _record_route(occupied, terminals, edge)
    _place_annotations(spec, {edge["edge_id"] for edge in to_calculate} | set(annotations or []))
    return spec


def _record_route(used, terminals, edge):
    route = edge["route"]
    terminals[edge["source"]].add(tuple(route[0]))
    terminals[edge["target"]].add(tuple(route[-1]))
    for a, b in zip(route, route[1:]):
        axis = int(a[0] == b[0])
        lo, hi = sorted((a[axis], b[axis]))
        used[axis, a[1 - axis]].append((lo, hi))


def place_extra(item, entities, spec):
    band = next(b for b in spec["compartments"] if b["compartment_id"] == item["compartment_id"])
    w, h = _metrics(item, entities)
    occupied = [(x-22,y-22,x+a+22,y+b+22) for x,y,a,b in
                (box(node) for node in entities.values() if "x" in node)]
    segments = []
    for edge in spec["edges"]:
        route = edge.get("route", [])
        segments.extend(zip(route, route[1:]))
        for key, label in (("label_position",edge.get("label")), ("badge_position",edge_visual(edge)["badge"])):
            if key in edge and label:
                occupied.append(_annotation_bounds(*edge[key], label, key=="badge_position"))
    left, right = 204, int(band["x"] + band["width"] - w - 34)
    top, bottom = int(band["y"]+22), int(band["y"]+band["height"]-h-18)
    rows = ([band["boundary_y"]-h/2] if item.get("transmembrane") else
            sorted(range(top,bottom+1,4), key=lambda y:abs(y-(top+bottom)/2)))
    for y in rows:
        for x in range(left,right+1,4):
            rect = (x-6,y-6,x+w+6,y+h+6)
            if not any(_overlap(rect,b) for b in occupied) and not any(_hits(a,b,rect) for a,b in segments):
                item.update(x=x,y=y,width=w,height=h)
                return
    raise ValueError("No free slot in locked compartment for "+item["entity_id"])


def plan(model, previous=None):
    spec = deepcopy(model)
    all_entities = {item["entity_id"]: item for item in spec["entities"]}
    if previous is not None:
        old = {item["entity_id"]: item for item in previous["entities"]}
        for item in spec["entities"]:
            if item["entity_id"] in old:
                item.update(zip(GEOMETRY, box(old[item["entity_id"]])))
            else:
                place_extra(item, all_entities, spec)
        spec["canvas"] = deepcopy(previous["canvas"])

        old_edges = {edge["edge_id"]: edge for edge in previous["edges"]}
        changed, annotations = set(), set()
        for edge in spec["edges"]:
            prior = old_edges.get(edge["edge_id"])
            if prior and all(edge.get(key) == prior.get(key) for key in ("source", "target", "feedback")):
                edge["route"] = deepcopy(prior["route"])
                for field in ("label_position", "badge_position"):
                    if field in prior:
                        edge[field] = list(prior[field])
                if any(edge.get(key) != prior.get(key) for key in ("label", "kind", "modification")):
                    annotations.add(edge["edge_id"])
            else:
                changed.add(edge["edge_id"])
        return reroute(spec, changed, annotations)

    by_compartment = defaultdict(list)
    for node in spec["entities"]:
        by_compartment[node["compartment_id"]].append(node)
    compartments = spec["compartments"]
    priorities = {name: index for index, name in enumerate(COMPARTMENT_ORDER)}
    compartments.sort(key=lambda band: priorities.get(compartment_kind(band), 5))
    sizes = {key: _metrics(node, all_entities) for key, node in all_entities.items()}
    rows = {band["compartment_id"]: _placed_rows(by_compartment[band["compartment_id"]], spec["edges"])
            for band in compartments}
    for band in compartments:
        if compartment_kind(band) == "plasma_membrane":
            residents = by_compartment[band["compartment_id"]]
            if residents:
                rows[band["compartment_id"]] = [residents]
    width = max(813, *(280 + sum(sizes[node["entity_id"]][0] + 44 for node in row)
                       for groups in rows.values() for row in groups), 0)
    title = str(spec.get("title") or "Biological mechanism")
    title_rows = wrap_text(title, 29, width - 68)
    body_y = 78 + 34 * len(title_rows)
    y = body_y
    for band in compartments:
        kind = compartment_kind(band)
        if kind == "plasma_membrane":
            y += 16
            band.update(x=32, y=y, width=width - 64, height=22,
                        boundary_y=y + 11, membrane_lines=[y + 2, y + 20])
            for row in rows[band["compartment_id"]]:
                _place_row(row, sizes, width, y + 11, centered=True)
            y += 38
            continue
        start = y
        if kind == "nucleus":
            band["boundary_y"] = y + 4
            band["membrane_lines"] = [y, y + 8]
        y += 67
        for row in rows[band["compartment_id"]]:
            if not row:
                continue
            row_height = max(sizes[node["entity_id"]][1] for node in row)
            _place_row(row, sizes, width, y + row_height / 2, centered=True)
            y += row_height + 60
        y = max(start + 111, y - 12)
        band.update(x=32, y=start, width=width - 64, height=y - start)
    legend_y = y + 46
    # Three legend rows have reserved data space, so edits do not resize the canvas.
    spec["canvas"] = {"width": width, "height": legend_y + 222, "legend_y": legend_y,
                      "body_y": body_y, "title_rows": title_rows}
    return reroute(spec)


def _place_row(row, sizes, canvas_width, y, centered=False):
    usable = canvas_width - 241
    row_width = sum(sizes[node["entity_id"]][0] for node in row) + (len(row)-1) * 44
    x = 191 + (usable - row_width) / 2
    for node in row:
        width, height = sizes[node["entity_id"]]
        node.update(x=x, y=y - height / 2 if centered else y, width=width, height=height)
        x += width + 44
