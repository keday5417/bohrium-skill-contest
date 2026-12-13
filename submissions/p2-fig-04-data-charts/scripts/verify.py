"""Verify the final SVG's visible chart geometry against the original table cells."""

from __future__ import annotations

from bisect import bisect_left
import math
import re
import sys
import unicodedata
from xml.etree import ElementTree as ET


SVG = "{http://www.w3.org/2000/svg}"
ABS_TOL = 1e-3
REL_TOL = 1e-3
NUMERIC_ATTRIBUTES = frozenset({
    "x", "y", "x1", "x2", "y1", "y2", "width", "height", "cx", "cy", "r",
    "rx", "ry", "opacity", "fill-opacity", "stroke-opacity", "stroke-width", "font-size",
})
NUMBER_PATTERN = r"[-+]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][-+]?[0-9]+)?"
SVG_RGB = re.compile(r"rgb\((" + NUMBER_PATTERN + r")%,\s*(" + NUMBER_PATTERN + r")%,\s*(" + NUMBER_PATTERN + r")%\)")
STATISTICS = ("min", "q1", "median", "q3", "max")


def parse_svg(svg):
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", svg, flags=re.I):
        raise ValueError("DTD and entity declarations are unsupported")
    root = ET.fromstring(svg)
    if root.tag != SVG + "svg":
        raise ValueError("Expected an SVG root in the SVG namespace")
    return root


def number(value):
    if isinstance(value, bool):
        raise ValueError("Expected a finite number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Expected a finite number")
    return result


def nattr(element, name):
    return number(element.attrib[name])


def xy_pairs(points):
    pieces = re.split(r"[\s,]+", points.strip())
    if len(pieces) % 2:
        raise ValueError("Polygon coordinates must be x,y pairs")
    values = list(map(number, pieces))
    return list(zip(values[::2], values[1::2]))


def fitted_scale(samples):
    """Use two visible endpoints to calibrate an affine mapping."""
    samples = sorted(samples)
    if len(samples) < 2:
        raise ValueError("At least two visible calibration ticks or swatches are required")
    p0, v0 = samples[0]
    p1, v1 = samples[-1]
    if p0 == p1 or v0 == v1:
        raise ValueError("Calibration must have nonzero position and value spans")

    def evaluate(position):
        return v0 + ((position - p0) / (p1 - p0)) * (v1 - v0)

    limit = max(1e-10 * abs(v1 - v0), 2 * math.ulp(v0), 2 * math.ulp(v1), 1e-12)
    for position, value in samples:
        if abs(evaluate(position) - value) > limit:
            raise ValueError("Visible calibration ticks or swatches are not affine")
    return evaluate


def calibrate_axis(panel, axis):
    position = "x1" if axis == "x" else "y1"
    samples = [(nattr(node, position), nattr(node, "data-tick-value"))
               for node in panel.iter(SVG + "line")
               if node.get("data-axis") == axis and "data-tick-value" in node.attrib]
    return fitted_scale(samples) if samples else None


def category_ticks(panel, axis):
    if panel.get(f"data-{axis}-kind") != "category":
        return None
    position = "x1" if axis == "x" else "y1"
    return sorted((nattr(node, position), node.attrib["data-tick-category"])
                  for node in panel.iter(SVG + "line")
                  if node.get("data-axis") == axis and "data-tick-category" in node.attrib)


def color_components(element):
    match = SVG_RGB.fullmatch(element.attrib["fill"])
    if match is None:
        raise ValueError("Expected a numeric RGB percentage fill for continuous color")
    components = tuple(map(number, match.groups()))
    if not all(0 <= channel <= 100 for channel in components):
        raise ValueError("Heatmap color channel outside [0,100]")
    return components


def calibrate_color(panel, axis):
    if axis is None:
        raise ValueError("Missing visible colorbar ticks")
    samples = []
    for node in panel.iter(SVG + "rect"):
        if node.get("data-role") == "color-step":
            middle = nattr(node, "y") + nattr(node, "height") / 2
            samples.append((color_components(node)[0], middle))
    position_from_red = fitted_scale(samples)

    def evaluate(element):
        return axis(position_from_red(color_components(element)[0]))

    return evaluate


def center(node):
    if node.tag == SVG + "circle":
        return nattr(node, "cx"), nattr(node, "cy")
    if node.tag == SVG + "rect":
        return (nattr(node, "x") + nattr(node, "width") / 2,
                nattr(node, "y") + nattr(node, "height") / 2)
    if node.tag == SVG + "polygon":
        xs, ys = zip(*xy_pairs(node.attrib["points"]))
        return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    raise ValueError("Unsupported point shape")


def source_index(bindings):
    """Build a complete reverse index from mark fields and auxiliary row fields."""
    result = {}
    for record in bindings:
        row = result.setdefault(record["source_id"], {}).setdefault(str(record["row_index"]), {})
        columns = {record["column"]}
        columns.update(ref["column"] for ref in record["coordinates"].values())
        for column in sorted(columns):
            row.setdefault(column, []).append(record["element_id"])
    return result


def normalized_index(index):
    return {
        source_id: {
            row: {column: sorted(ids) for column, ids in fields.items()}
            for row, fields in rows.items()
        }
        for source_id, rows in index.items()
    }


class Geometry:
    def __init__(self, errors):
        self.errors = errors
        self.checked = 0
        self.categories = 0
        self.absolute = 0.0
        self.relative = 0.0

    def compare(self, identifier, field, actual, expected):
        difference = abs(number(actual) - number(expected))
        relative = difference / abs(expected) if expected else 0.0
        self.checked += 1
        self.absolute = max(self.absolute, min(difference, sys.float_info.max))
        self.relative = max(self.relative, min(relative, sys.float_info.max))
        if difference > ABS_TOL and (expected == 0 or relative > REL_TOL):
            self.errors.append(f"GEOMETRY {identifier} {field}: SVG gives {actual:.12g}, source gives {expected:.12g}")

    def mark(self, node, values, axes, color, identifier):
        x_axis, y_axis = axes
        kind = node.attrib["data-mark"]
        if kind == "bar":
            low = y_axis(nattr(node, "y"))
            high = y_axis(nattr(node, "y") + nattr(node, "height"))
            edge, base = sorted((low, high), key=abs, reverse=True)
            self.compare(identifier, "bar baseline", base, 0.0)
            height = math.copysign(abs(edge - base), edge)
            self.compare(identifier, "bar height", height, number(values["y"]))
        elif kind == "point":
            px, py = center(node)
            self.compare(identifier, "point y", y_axis(py), number(values["y"]))
            if x_axis:
                self.compare(identifier, "point x", x_axis(px), number(values["x"]))
        elif kind == "box":
            lines = {child.get("data-stat"): child for child in node.iter(SVG + "line")
                     if child.get("data-stat")}
            if set(lines) != set(STATISTICS):
                raise ValueError("Box must contain all five drawn summary lines")
            for stat in STATISTICS:
                line = lines[stat]
                self.compare(identifier, stat + " start", y_axis(nattr(line, "y1")), number(values[stat]))
                self.compare(identifier, stat + " end", y_axis(nattr(line, "y2")), number(values[stat]))
            rect = next(child for child in node.iter(SVG + "rect") if child.get("data-role") == "box-rectangle")
            self.compare(identifier, "box top", y_axis(nattr(rect, "y")), number(values["q3"]))
            self.compare(identifier, "box bottom", y_axis(nattr(rect, "y") + nattr(rect, "height")), number(values["q1"]))
        elif kind == "cell":
            self.compare(identifier, "heatmap fill", color(node), number(values["value"]))
        else:
            raise ValueError(f"Unknown plotted mark {kind!r}")

    def category(self, identifier, field, position, raw, ticks, centered):
        if not ticks:
            raise ValueError(f"Missing visible {field} category ticks")
        index = bisect_left(ticks, (position, ""))
        nearest = ticks[max(0, index - 1):index + 1]
        coordinate, label = min(nearest, key=lambda item: abs(item[0] - position))
        self.categories += 1
        if label != raw or centered and abs(coordinate - position) > 1e-6:
            self.errors.append(f"GEOMETRY {identifier} {field}: rendered category location disagrees with {raw!r}")

    def category_positions(self, node, values, categories, identifier):
        x_ticks, y_ticks = categories
        if x_ticks is None and y_ticks is None:
            return
        kind = node.attrib["data-mark"]
        positioned = node
        if kind == "box":
            positioned = next(child for child in node.iter(SVG + "rect") if child.get("data-role") == "box-rectangle")
        x, y = center(positioned)
        if x_ticks is not None:
            self.category(identifier, "x category", x, values["x"], x_ticks, kind in ("point", "cell"))
        if y_ticks is not None:
            self.category(identifier, "y category", y, values["y"], y_ticks, kind == "cell")

    def error_limits(self, identifier, values, y_axis, points):
        if "error" in values:
            middle, error = number(values["y"]), number(values["error"])
            lower, upper = middle - error, middle + error
        else:
            lower, upper = number(values["lower"]), number(values["upper"])
        actual_lower, actual_upper = sorted(y_axis(y) for y in points)
        self.compare(identifier, "error lower", actual_lower, lower)
        self.compare(identifier, "error upper", actual_upper, upper)


def panel_error_geometry(panel):
    result = {}
    for node in panel.iter(SVG + "line"):
        identifier = node.get("data-error-for")
        if identifier:
            if identifier in result:
                raise ValueError(f"Duplicate error span for {identifier}")
            result[identifier] = nattr(node, "y1"), nattr(node, "y2")
    for band in panel.iter(SVG + "polygon"):
        if band.get("data-role") != "error-band":
            continue
        identifiers = band.attrib["data-elements"].split()
        points = xy_pairs(band.attrib["points"])
        if len(points) != 2 * len(identifiers):
            raise ValueError("Error-band polygon does not contain two vertices per point")
        for identifier, upper, lower in zip(identifiers, points[:len(identifiers)], reversed(points[len(identifiers):])):
            if identifier in result or abs(upper[0] - lower[0]) > 1e-6:
                raise ValueError(f"Duplicate or misaligned error-band span for {identifier}")
            result[identifier] = upper[1], lower[1]
    return result


def indexed(items, key, label, errors):
    result = {}
    for item in items:
        identifier = key(item)
        if not identifier or identifier in result:
            errors.append(f"{label}: missing or duplicate identifier {identifier!r}")
        result[identifier] = item
    return result


def verify_bindings(actual, expected, tables, errors):
    if not isinstance(actual, dict) or not isinstance(actual.get("elements"), list):
        errors.append("BINDINGS: expected an elements list and a by_source index")
        return {}
    records = indexed(actual["elements"], lambda row: row.get("element_id"), "BINDINGS", errors)
    target = {row["element_id"]: row for row in expected}
    if set(records) != set(target):
        errors.append("BINDINGS: plotted element inventory differs from source-derived inventory")
    for identifier in sorted(target.keys() & records.keys()):
        if type(records[identifier].get("row_index")) is not int:
            errors.append(f"BINDINGS {identifier}: source row must be an integer")
        n = records[identifier].get("sample_size_n")
        if n is not None and (type(n) is not int or n < 1):
            errors.append(f"BINDINGS {identifier}: sample size must be a positive integer or null")
        if records[identifier] != target[identifier]:
            differences = sorted(key for key in set(records[identifier]) | set(target[identifier])
                                 if records[identifier].get(key) != target[identifier].get(key))
            errors.append(f"BINDINGS {identifier}: source-derived fields differ: {', '.join(differences)}")
    try:
        if normalized_index(actual["by_source"]) != normalized_index(source_index(expected)):
            errors.append("BINDINGS: reverse source-cell index differs from the plotted element inventory")
    except (AttributeError, KeyError, TypeError, ValueError):
        errors.append("BINDINGS: reverse source-cell index is missing or malformed")
    values = {}
    for identifier, row in target.items():
        try:
            table = tables[row["source_id"]]
            index = row["row_index"]
            if not isinstance(index, int) or isinstance(index, bool) or not 1 <= index <= len(table["rows"]):
                raise ValueError("One-based source row out of range")
            fields = table["rows"][index - 1]
            if (row["file"] != table["file"] or fields[row["column"]] != row["raw_value_str"]):
                raise ValueError("Primary source path, column or raw cell differs")
            values[identifier] = {}
            for field, ref in row["coordinates"].items():
                if ref["column"] not in table["columns"]:
                    raise ValueError(f"Source column for {field} is absent")
                cell = fields.get(ref["column"], "")
                if cell != ref["raw_value_str"]:
                    raise ValueError(f"Raw source cell differs for {field}")
                values[identifier][field] = cell
        except (KeyError, TypeError, ValueError) as exc:
            errors.append(f"BINDINGS {identifier}: {exc}")
    return values


def verify_coordinates(root, records, values, geometry):
    errors = geometry.errors
    panels = indexed((p for p in root if p.get("data-panel-id")),
                     lambda node: node.get("data-panel-id"), "PANELS", errors)
    nodes = indexed((node for node in root.iter() if node.get("data-element-id")),
                    lambda node: node.get("data-element-id"), "SVG ELEMENTS", errors)
    if set(nodes) != set(records):
        errors.append("SVG ELEMENTS: plotted element inventory differs from the binding map")
    for panel_id, panel in panels.items():
        try:
            axes = calibrate_axis(panel, "x"), calibrate_axis(panel, "y")
            categories = category_ticks(panel, "x"), category_ticks(panel, "y")
            color = calibrate_color(panel, calibrate_axis(panel, "color")) if panel.get("data-chart-type") == "heatmap" else None
            error_geometry = panel_error_geometry(panel)
        except (KeyError, TypeError, ValueError) as exc:
            errors.append(f"CALIBRATION {panel_id}: {exc}")
            continue
        for node in panel.iter():
            identifier = node.get("data-element-id")
            if identifier not in values or identifier not in records:
                continue
            expected = records[identifier]
            attributes = {
                "data-source-row": str(expected["row_index"]), "data-source-col": expected["column"],
                "data-raw-value": expected["raw_value_str"], "data-series-id": expected["series_id"],
            }
            if expected["panel_id"] != panel_id or any(node.get(key) != value for key, value in attributes.items()):
                errors.append(f"BINDINGS {identifier}: SVG source-cell attributes disagree with the table")
            try:
                geometry.mark(node, values[identifier], axes, color, identifier)
                geometry.category_positions(node, values[identifier], categories, identifier)
                has_error = expected.get("error_rendered", False)
                if identifier in error_geometry:
                    if not has_error:
                        raise ValueError("Error mark lacks a source interval")
                    geometry.error_limits(identifier, values[identifier], axes[1], error_geometry.pop(identifier))
                elif has_error:
                    raise ValueError("Source-defined error interval has no visible bar or band")
            except (KeyError, TypeError, ValueError, StopIteration) as exc:
                errors.append(f"GEOMETRY {identifier}: {exc}")
        if error_geometry:
            errors.append(f"GEOMETRY {panel_id}: error bars or bands reference absent marks")
    return len(nodes)


def visual_section(node):
    role = node.get("data-role", "")
    if "legend" in role or node.get("data-layer") == "legend":
        return "LEGEND"
    if role == "axis-label":
        return "AXIS UNIT/LABEL"
    if "error" in role or node.get("data-layer") == "errors":
        return "ERROR DEFINITION/GEOMETRY"
    if "tick" in role or node.get("data-axis"):
        return "AXIS SCALE"
    if node.tag in (SVG + "text", SVG + "tspan"):
        return "TEXT"
    if node.get("data-element-id"):
        return "MARK"
    return ""


def matching_attribute(name, actual, expected):
    if actual == expected:
        return True
    if name in NUMERIC_ATTRIBUTES and actual is not None and expected is not None:
        try:
            return abs(number(actual) - number(expected)) <= 1e-7
        except (TypeError, ValueError):
            return False
    return False


def compare_scene(actual, expected, errors):
    """Check visible details whose semantics are not scalar source measurements."""
    before = len(errors)
    stack = [(actual, expected, "SVG", "root")]
    while stack and len(errors) - before < 35:
        actual, expected, context, panel = stack.pop()
        context = visual_section(expected) or context
        panel = expected.get("data-panel-id", panel)
        if actual.tag != expected.tag:
            errors.append(f"{context} {panel}: expected {expected.tag.rsplit('}', 1)[-1]}")
            continue
        changed = sorted(key for key in set(actual.attrib) | set(expected.attrib)
                         if not matching_attribute(key, actual.get(key), expected.get(key)))
        if changed:
            errors.append(f"{context} {panel}: visual or source attributes differ ({', '.join(changed)})")
        is_text = expected.tag in (SVG + "text", SVG + "tspan", SVG + "title", SVG + "desc")
        if is_text and (actual.text or "") != (expected.text or ""):
            errors.append(f"{context} {panel}: visible text or annotation differs from the source-derived chart")
        if expected.tag == SVG + "tspan" and (actual.tail or "") != (expected.tail or ""):
            errors.append(f"{context} {panel}: trailing label text differs")
        if len(actual) != len(expected):
            errors.append(f"{context} {panel}: expected {len(expected)} visual children, found {len(actual)}")
        stack.extend((left, right, context, panel) for left, right in zip(actual, expected))


def glyph_width(char):
    if unicodedata.combining(char):
        return 0
    if char.isspace():
        return .28
    if unicodedata.east_asian_width(char) in ("W", "F"):
        return 1
    if char in "ilI.,:;!|'":
        return .27
    if char in "mMW@%":
        return .86
    if char.isupper():
        return .66
    if char.isdigit():
        return .56
    return .53


def text_shape(node, label):
    x, y = nattr(node, "x"), nattr(node, "y")
    size = nattr(node, "font-size")
    width = sum(map(glyph_width, label)) * size
    weight = node.get("font-weight", "")
    if weight == "bold" or weight.isdecimal() and int(weight) >= 600:
        width *= 1.06
    anchor = node.get("text-anchor", "start")
    left = x - {"start": 0, "middle": .5, "end": 1}[anchor] * width
    above, below = .75, .18
    if node.get("dominant-baseline") in ("central", "middle"):
        above = below = .48
    points = [(left, y - size * above), (left + width, y - size * above),
              (left + width, y + size * below), (left, y + size * below)]
    transform = node.get("transform")
    if transform:
        match = re.fullmatch(r"rotate\(([^()]+)\)", transform.strip())
        if not match:
            raise ValueError("Unsupported label transform")
        fields = list(map(number, re.split(r"[\s,]+", match[1].strip())))
        if len(fields) not in (1, 3):
            raise ValueError("Rotation requires an angle and optional x,y pivot")
        angle = math.radians(fields[0])
        origin_x, origin_y = fields[1:] if len(fields) == 3 else (0, 0)
        cos, sin = math.cos(angle), math.sin(angle)
        points = [(origin_x + (px - origin_x) * cos - (py - origin_y) * sin,
                   origin_y + (px - origin_x) * sin + (py - origin_y) * cos) for px, py in points]
    xs, ys = zip(*points)
    return (min(xs), min(ys), max(xs), max(ys)), points


def collision(left, right):
    """Check oriented label boxes so rotated tick labels can sit side-by-side."""
    for box in (left, right):
        for start, end in zip(box[:2], box[1:3]):
            dx, dy = end[0] - start[0], end[1] - start[1]
            length = math.hypot(dx, dy)
            if not length:
                return False
            axis_x, axis_y = -dy / length, dx / length
            a = [x * axis_x + y * axis_y for x, y in left]
            b = [x * axis_x + y * axis_y for x, y in right]
            if min(max(a), max(b)) - max(min(a), min(b)) < 1.25:
                return False
    return True


def visible_text(node):
    parts = [node.text or ""]
    for child in node:
        if child.tag == SVG + "tspan":
            parts.append(visible_text(child))
        parts.append(child.tail or "")
    return " ".join("".join(parts).split())


def verify_text_layout(root, errors):
    boxes = []
    try:
        view_x, view_y, width, height = map(number, re.split(r"[\s,]+", root.attrib["viewBox"].strip()))
        if min(width, height) <= 0:
            raise ValueError("SVG viewBox has a nonpositive extent")
    except (KeyError, TypeError, ValueError) as exc:
        errors.append(f"TEXT LAYOUT: {exc}")
        return 0
    panel_bounds = {}
    for panel in root:
        panel_id = panel.get("data-panel-id")
        if not panel_id or "data-panel-width" not in panel.attrib:
            continue
        try:
            x, y, w, h = (nattr(panel, "data-panel-" + name) for name in ("x", "y", "width", "height"))
            panel_bounds.update((node, (panel_id, x, y, x + w, y + h))
                                for node in panel.iter(SVG + "text"))
        except (KeyError, TypeError, ValueError) as exc:
            errors.append(f"TEXT LAYOUT {panel_id}: {exc}")
    for node in root.iter(SVG + "text"):
        label = visible_text(node)
        if any(char == "\ufffd" or unicodedata.category(char) in ("Co", "Cs") for char in label):
            errors.append(f"TEXT LAYOUT: invalid display character in {label[:80]!r}")
        if not label.strip():
            continue
        try:
            bounds, points = text_shape(node, label)
        except (KeyError, TypeError, ValueError) as exc:
            errors.append(f"TEXT LAYOUT {label[:80]!r}: {exc}")
            continue
        x0, y0, x1, y1 = bounds
        if x0 < view_x - .75 or x1 > view_x + width + .75 or y0 < view_y - .75 or y1 > view_y + height + .75:
            errors.append(f"TEXT OVERFLOW {label[:80]!r}: estimated glyph bounds leave the SVG canvas")
        elif node in panel_bounds:
            panel_id, left, top, right, bottom = panel_bounds[node]
            if x0 < left - .75 or y0 < top - .75 or x1 > right + .75 or y1 > bottom + .75:
                errors.append(f"TEXT OVERFLOW {label[:80]!r}: estimated glyph bounds leave panel {panel_id}")
        boxes.append((bounds, points, label))
    active = []
    for current in sorted(boxes, key=lambda item: item[0][0]):
        (x0, y0, _, y1), points, label = current
        active = [other for other in active if other[0][2] - x0 >= 1.25]
        for (_, top, _, bottom), existing, other in active:
            if min(bottom, y1) - max(top, y0) >= 1.25 and collision(points, existing):
                errors.append(f"TEXT OVERLAP {label[:64]!r} with {other[:64]!r}: estimated glyph boxes intersect")
        active.append(current)
    return len(boxes)


def verify_chart(svg, binding_map, spec, tables):
    """Return source-value error statistics and fatal SVG gate diagnostics."""
    from chart import render

    errors = []
    geometry = Geometry(errors)
    checked_elements = checked_labels = 0
    try:
        actual = parse_svg(svg)
        regenerated = render(spec, tables)
        records = {row["element_id"]: row for row in regenerated["bindings"]}
        values = verify_bindings(binding_map, regenerated["bindings"], tables, errors)
        checked_elements = verify_coordinates(actual, records, values, geometry)
        checked_labels = verify_text_layout(actual, errors)
        compare_scene(actual, parse_svg(regenerated["svg"]), errors)
    except (ET.ParseError, AttributeError, KeyError, TypeError, ValueError, OverflowError) as exc:
        errors.append(f"SVG VERIFICATION: {exc}")
    return {"errors": errors, "checked_elements": checked_elements, "checked_values": geometry.checked,
            "checked_categories": geometry.categories,
            "checked_labels": checked_labels, "max_absolute_error": geometry.absolute,
            "max_relative_error": geometry.relative, "absolute_tolerance": ABS_TOL, "relative_tolerance": REL_TOL,
            "text_geometry": "estimated SVG glyph boxes, including rotations"}
