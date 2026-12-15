"""Render editable graphical-abstract SVG with Python standard-library primitives.

Adapted from the repository's F04 vector export and TrueType rasterizer.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import math
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import unicodedata
import xml.etree.ElementTree as ET
import zlib


NUMBER = r"[-+]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][-+]?[0-9]+)?"
IDENTITY = (1, 0, 0, 1, 0, 0)
PNG_HEADER = b"\x89PNG\r\n\x1a\n"
MAX_PIXELS = 20_000_000
TOOLS = ("pdftoppm", "pdfinfo", "pdftotext", "rsvg-convert")
STYLE_KEYS = (
    "fill", "stroke", "stroke-width", "stroke-dasharray", "stroke-dashoffset",
    "stroke-linecap", "stroke-linejoin", "fill-rule", "fill-opacity", "stroke-opacity",
    "marker-start", "marker-mid", "marker-end", "font-size", "font-weight", "font-family", "text-anchor", "visibility",
)


def number(value):
    if isinstance(value, str):
        value = value.strip().removesuffix("px")
    result = float(value)
    if not math.isfinite(result) or abs(result) > 1_000_000:
        raise ValueError(f"SVG number out of range: {value}")
    return result


def numbers(value):
    if re.sub(NUMBER + r"|[\s,]", "", value):
        raise ValueError(f"Invalid numeric sequence: {value}")
    return tuple(map(number, re.findall(NUMBER, value)))


def length_points(value, default):
    if value is None:
        return default * .75
    match = re.fullmatch(rf"\s*({NUMBER})(px|pt|mm|cm|in|pc)?\s*", value)
    if not match:
        raise ValueError(f"SVG page dimension has an unsupported unit: {value}")
    factor = {None: .75, "px": .75, "pt": 1, "mm": 72 / 25.4, "cm": 72 / 2.54,
              "in": 72, "pc": 12}[match[2]]
    return number(match[1]) * factor


def compose(outer, inner):
    a, b, c, d, e, f = outer
    g, h, i, j, k, l = inner
    return (a*g + c*h, b*g + d*h, a*i + c*j, b*i + d*j, a*k + c*l + e, b*k + d*l + f)


def position(matrix, point):
    a, b, c, d, e, f = matrix
    x, y = point
    return a*x + c*y + e, b*x + d*y + f


def transform(value):
    result = IDENTITY
    value = value.strip()
    while value:
        match = re.match(r"([A-Za-z]+)\(([^()]*)\)", value)
        if not match:
            raise ValueError(f"Malformed SVG transform: {value}")
        kind, args = match[1], numbers(match[2])
        if kind == "matrix" and len(args) == 6:
            local = args
        elif kind == "translate" and len(args) in (1, 2):
            local = (1, 0, 0, 1, args[0], args[1] if len(args) == 2 else 0)
        elif kind == "scale" and len(args) in (1, 2):
            local = (args[0], 0, 0, args[-1], 0, 0)
        elif kind == "rotate" and len(args) in (1, 3):
            angle = math.radians(args[0])
            cos, sin = math.cos(angle), math.sin(angle)
            x, y = args[1:] if len(args) == 3 else (0, 0)
            local = (cos, sin, -sin, cos, x - cos*x + sin*y, y - sin*x - cos*y)
        else:
            raise ValueError(f"Unsupported SVG transform: {kind}")
        result = tuple(number(part) for part in compose(result, local))
        value = value[match.end():].lstrip(" ,\t\n")
    return result


def opacity(value):
    if str(value).endswith("%"):
        value = number(value[:-1]) / 100
    return min(1, max(0, number(value)))


def color(paint, alpha):
    paint = paint.lower().strip()
    if paint in ("none", "transparent") or not alpha:
        return None
    paint = {"white": "#ffffff", "black": "#000000", "red": "#ff0000", "green": "#008000",
             "blue": "#0000ff", "grey": "#808080", "gray": "#808080", "orange": "#ffa500", "navy": "#000080"}.get(paint, paint)
    if re.fullmatch(r"#[0-9a-f]{3}", paint):
        paint = "#" + "".join(char * 2 for char in paint[1:])
    if re.fullmatch(r"#[0-9a-f]{6}", paint):
        return tuple(value / 255 for value in bytes.fromhex(paint[1:])) + (alpha,)
    if paint.startswith("rgb(") and paint.endswith(")"):
        parts = re.split(r"[\s,]+", paint[4:-1].strip())
        if len(parts) == 3:
            rgb = [number(part[:-1]) / 100 if part.endswith("%") else number(part) / 255
                   for part in parts]
            return tuple(min(1, max(0, channel)) for channel in rgb) + (alpha,)
    raise ValueError(f"Unsupported SVG paint: {paint}")


def line_path(points, closed=False):
    return [("m", points[0]), *(("l", point) for point in points[1:]),
            *([("h", ())] if closed else ())]


def rectangle(x, y, width, height, rx=0, ry=0):
    if min(width, height, rx, ry) < 0:
        raise ValueError("Negative SVG shape extent")
    r, b = x + width, y + height
    rx, ry = min(rx, width / 2), min(ry, height / 2)
    if not rx or not ry:
        return line_path([(x, y), (r, y), (r, b), (x, b)], True)
    dx, dy = .44771525*rx, .44771525*ry
    return [("m", (x + rx, y)), ("l", (r - rx, y)),
            ("c", (r - dx, y, r, y + dy, r, y + ry)), ("l", (r, b - ry)),
            ("c", (r, b - dy, r - dx, b, r - rx, b)), ("l", (x + rx, b)),
            ("c", (x + dx, b, x, b - dy, x, b - ry)), ("l", (x, y + ry)),
            ("c", (x, y + dy, x + dx, y, x + rx, y)), ("h", ())]


def cubic_from_quadratic(start, middle, end):
    return ((start[0] + 2*middle[0])/3, (start[1] + 2*middle[1])/3,
            (end[0] + 2*middle[0])/3, (end[1] + 2*middle[1])/3, *end)


def parse_path(value):
    pattern = NUMBER + r"|[A-Za-z]"
    tokens = re.findall(pattern, value)
    if re.sub(pattern + r"|[,\s]", "", value):
        raise ValueError(f"Malformed SVG path: {value[:80]}")
    result, command, index = [], "", 0
    current = start = (0, 0)
    while index < len(tokens):
        token = tokens[index]
        if token.isalpha():
            command = token
            index += 1
        op = command.upper()
        if op == "Z":
            result.append(("h", ()))
            current, command = start, ""
            continue
        count = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "Q": 4}.get(op, 0)
        if not count or index + count > len(tokens):
            raise ValueError(f"Unexpected SVG path command: {command!r}")
        args = tuple(number(token) for token in tokens[index:index + count])
        index += count
        relative = command.islower()
        if op == "H":
            args = (args[0] + relative * current[0], current[1])
        elif op == "V":
            args = (current[0], args[0] + relative * current[1])
        elif relative:
            args = tuple(value + current[axis % 2] for axis, value in enumerate(args))
        end = args[-2:]
        if op == "Q":
            args = cubic_from_quadratic(current, args[:2], end)
        current = end
        if op == "M":
            start, command = current, "l" if relative else "L"
        result.append(("m" if op == "M" else "c" if op in ("C", "Q") else "l", args))
    if result and result[0][0] != "m":
        raise ValueError("An SVG path must begin with a move")
    return result


def geometry(element, tag):
    def get(key, default=0):
        return number(element.get(key, default))

    if tag == "rect":
        rx, ry = get("rx", element.get("ry", 0)), get("ry", element.get("rx", 0))
        return rectangle(get("x"), get("y"), get("width"), get("height"), rx, ry)
    if tag in ("circle", "ellipse"):
        x, y = get("cx"), get("cy")
        rx, ry = (get("r"), get("r")) if tag == "circle" else (get("rx"), get("ry"))
        return rectangle(x - rx, y - ry, 2*rx, 2*ry, rx, ry)
    if tag == "line":
        return line_path([(get("x1"), get("y1")), (get("x2"), get("y2"))])
    if tag in ("polyline", "polygon"):
        coords = numbers(element.get("points", ""))
        if len(coords) % 2 or len(coords) < 4:
            raise ValueError("Malformed SVG points")
        return line_path(list(zip(coords[::2], coords[1::2])), tag == "polygon")
    if tag == "path":
        return parse_path(element.get("d", ""))
    raise ValueError(f"Unsupported SVG element: {tag}")


@dataclass(frozen=True)
class Shape:
    path: list
    matrix: tuple
    fill: tuple | None
    stroke: tuple | None
    width: float
    dash: tuple
    offset: float
    cap: str
    join: str
    rule: str


@dataclass(frozen=True)
class Label:
    value: str
    x: float
    y: float
    size: float
    color: tuple
    matrix: tuple
    anchor: str
    family: str
    bold: bool
    panel: tuple | None = None


def safe_svg(raw):
    text = raw.decode("utf-8-sig")
    if "\x00" in text or re.search(r"<!\s*ENTITY\b|<\?xml-stylesheet", text, re.I):
        raise ValueError("SVG entities and external stylesheets are unsupported")
    root = ET.fromstring(text)
    for node in root.iter():
        if node.tag.rsplit("}", 1)[-1] in ("script", "foreignObject") or any(
                key.lower().startswith("on") or key.endswith("href") and not val.startswith("#")
                for key, val in node.attrib.items()):
            raise ValueError("Active or external SVG content is unsupported")
    return root


class Scene:
    def __init__(self, path):
        raw = Path(path).read_bytes()
        self.source_sha256 = hashlib.sha256(raw).hexdigest()
        root = safe_svg(raw)
        self.markers = {n.get("id"): n for n in root.iter() if n.tag.rsplit("}", 1)[-1] == "marker"}
        self.active_markers = set()
        if root.tag.rsplit("}", 1)[-1] != "svg":
            raise ValueError("Expected an SVG document")
        view = numbers(root.get("viewBox", ""))
        if not view:
            view = (0, 0, length_points(root.get("width"), 300)/.75, length_points(root.get("height"), 150)/.75)
        if len(view) != 4 or min(view[2:]) <= 0:
            raise ValueError("An SVG must declare a positive viewBox")
        self.x, self.y, self.w, self.h = view
        self.width_pt = length_points(root.get("width"), self.w)
        self.height_pt = length_points(root.get("height"), self.h)
        if min(self.width_pt, self.height_pt) <= 0 or max(self.width_pt, self.height_pt) > 14_400:
            raise ValueError("Invalid or oversized PDF page")
        sx, sy = self.width_pt / self.w, self.height_pt / self.h
        aspect = root.get("preserveAspectRatio", "xMidYMid meet").split()
        if aspect == ["none"]:
            self.page = (sx, 0, 0, sy, -sx*self.x, -sy*self.y)
        else:
            if not aspect or aspect[0] not in ("xMidYMid", "xMinYMin") or "slice" in aspect:
                raise ValueError("Unsupported SVG page aspect alignment")
            scale = min(sx, sy)
            center = aspect[0] == "xMidYMid"
            dx = center * (self.width_pt - self.w*scale) / 2
            dy = center * (self.height_pt - self.h*scale) / 2
            self.page = (scale, 0, 0, scale, dx - scale*self.x, dy - scale*self.y)
        self.marks = list(self.walk(root, {"fill": "black", "stroke": "none"}, IDENTITY, 1, None))
        self.labels = [mark for mark in self.marks if isinstance(mark, Label)]
        if not self.marks:
            raise ValueError("SVG has no drawable marks")

    def walk(self, node, inherited, matrix, alpha, panel):
        tag = node.tag.rsplit("}", 1)[-1]
        if tag in ("title", "desc", "metadata", "defs", "marker"):
            return
        css = {}
        for declaration in node.get("style", "").split(";"):
            key, colon, value = declaration.partition(":")
            if colon:
                css[key.strip()] = value.strip()
        attrs = {**node.attrib, **css}
        if attrs.get("display") == "none":
            return
        if any(attrs.get(key, "none") != "none" for key in ("clip-path", "mask", "filter")):
            raise ValueError("SVG masks, filters and clipping require a separate renderer")
        if "marker" in attrs:
            for key in ("marker-start", "marker-mid", "marker-end"):
                attrs.setdefault(key, attrs["marker"])
        alpha *= opacity(attrs.get("opacity", 1))
        if not alpha:
            return
        style = {**inherited, **{key: attrs[key] for key in STYLE_KEYS if key in attrs}}
        matrix = compose(matrix, transform(attrs.get("transform", "")))
        if tag in ("svg", "g"):
            bounds = tuple(attrs.get("data-panel-" + key) for key in ("x", "y", "width", "height"))
            if attrs.get("data-panel-id") and all(bound is not None for bound in bounds):
                x, y, width, height = map(number, bounds)
                if min(width, height) <= 0:
                    raise ValueError("Invalid SVG panel bounds")
                points = tuple(position(matrix, point) for point in
                               ((x, y), (x + width, y), (x, y + height), (x + width, y + height)))
                xs, ys = zip(*points)
                panel = (attrs["data-panel-id"], (min(xs), min(ys), max(xs), max(ys)))
            for child in node:
                yield from self.walk(child, style, matrix, alpha, panel)
            return
        if style.get("visibility") in ("hidden", "collapse"):
            return
        fill = color(style["fill"], alpha * opacity(style.get("fill-opacity", 1)))
        if tag in ("text", "tspan"):
            if len(node):
                # Common editor export: individually positioned line spans.
                if (node.text or "").strip():
                    raise ValueError("Mixed inline text requires a shaping renderer")
                x, y = number(node.get("x", 0)), number(node.get("y", 0))
                for index, child in enumerate(node):
                    if child.tag.rsplit("}", 1)[-1] != "tspan" or (child.tail or "").strip():
                        raise ValueError("Unsupported SVG text content")
                    if index and "x" not in child.attrib:
                        raise ValueError("Each additional text span needs a line origin")
                    x = number(child.get("x", x)) + number(child.get("dx", 0))
                    y = number(child.get("y", y)) + number(child.get("dy", 0))
                    child.set("x", str(x))
                    child.set("y", str(y))
                    yield from self.walk(child, style, matrix, alpha, panel)
                return
            value = re.sub(r"[ \t\n\r]+", " ", (node.text or "")).strip(" ")
            size = style.get("font-size", "16")
            font_size = length_points(size, 16) / .75
            anchor = style.get("text-anchor", "start")
            if anchor not in ("start", "middle", "end") or font_size <= 0:
                raise ValueError("Invalid SVG text size or anchor")
            if value and fill:
                yield Label(value, number(node.get("x", 0)), number(node.get("y", 0)), font_size,
                            fill, matrix, anchor, style.get("font-family", "sans-serif"),
                            style.get("font-weight", "normal") in ("bold", "600", "700", "800", "900"), panel)
            return
        if tag == "line":
            fill = None
        stroke = color(style["stroke"], alpha * opacity(style.get("stroke-opacity", 1)))
        width = number(style.get("stroke-width", 1))
        if width < 0:
            raise ValueError("Negative SVG stroke width")
        dash = style.get("stroke-dasharray", "none")
        dash = numbers(dash) if dash != "none" else ()
        if any(value <= 0 for value in dash) or dash and sum(dash) < .1:
            raise ValueError("SVG dash lengths must be positive")
        if len(dash) % 2:
            dash *= 2
        path = geometry(node, tag)
        stroke = stroke if width else None
        if path and (fill or stroke):
            yield Shape(path, matrix, fill, stroke, width, dash, number(style.get("stroke-dashoffset", 0)),
                        style.get("stroke-linecap", "butt"), style.get("stroke-linejoin", "miter"),
                        style.get("fill-rule", "nonzero"))

        if path and any(style.get("marker-"+k, "none") != "none" for k in ("start", "mid", "end")):
            yield from self.arrows(path, style, width, matrix, alpha, panel)

    def arrows(self, path, style, width, matrix, alpha, panel):
        # Use segment tangents, never the vertices introduced by raster flattening.
        segments = []
        for op, coords in path:
            if op == "m":
                current = first = coords
                continue
            end = first if op == "h" else coords[-2:]
            points = [current, *zip(coords[::2], coords[1::2]), end]
            directions = [math.atan2(b[1]-a[1], b[0]-a[0]) for a, b in zip(points, points[1:]) if a != b]
            if directions:
                segments.append((current, end, directions[0], directions[-1]))
            current = end
        if not segments:
            return
        placements = [("start", segments[0][0], segments[0][2])]
        for left, right in zip(segments, segments[1:]):
            delta = math.remainder(right[2]-left[3], math.tau)
            placements.append(("mid", left[1], left[3]+delta/2))
        placements.append(("end", segments[-1][1], segments[-1][3]))
        for kind, (x, y), angle in placements:
            ref = style.get("marker-"+kind, "none")
            if ref == "none":
                continue
            match = re.fullmatch(r"""url\(\s*['"]?#([^'")\s]+)['"]?\s*\)""", ref)
            if not match or match[1] not in self.markers or match[1] in self.active_markers:
                raise ValueError(f"Missing or recursive SVG marker {ref}")
            marker = self.markers[match[1]]
            orient = marker.get("orient", "0")
            if orient == "auto-start-reverse" and kind == "start":
                angle += math.pi
            elif orient not in ("auto", "auto-start-reverse"):
                angle = math.radians(number(orient.removesuffix("deg")))
            scale = 1 if marker.get("markerUnits") == "userSpaceOnUse" else width
            sx = sy = scale
            mw, mh = (number(marker.get(key, 3)) for key in ("markerWidth", "markerHeight"))
            if min(mw, mh, scale) <= 0:
                continue
            if "viewBox" in marker.attrib:
                _, _, w, h = numbers(marker.get("viewBox"))
                if min(w, h) <= 0:
                    raise ValueError("Invalid marker viewBox")
                sx, sy = scale*mw/w, scale*mh/h
                if marker.get("preserveAspectRatio") != "none":
                    sx = sy = min(sx, sy)
            rx, ry = number(marker.get("refX", 0)), number(marker.get("refY", 0))
            c, s = math.cos(angle), math.sin(angle)
            local = compose((c, s, -s, c, x, y), (sx, 0, 0, sy, -sx*rx, -sy*ry))
            group = ET.Element("g", marker.attrib)
            group.extend(marker)
            if any("context-" in value for part in group.iter() for value in part.attrib.values()):
                from copy import deepcopy
                group = deepcopy(group)
                for part in group.iter():
                    for key, value in part.attrib.items():
                        part.set(key, value.replace("context-stroke", style["stroke"])
                                 .replace("context-fill", style["fill"]))
            self.active_markers.add(match[1])
            yield from self.walk(group, {"fill": "black", "stroke": "none"}, compose(matrix, local), alpha, panel)
            self.active_markers.remove(match[1])


def format_number(value):
    value = f"{value:.7f}".rstrip("0").rstrip(".")
    return "0" if value == "-0" else value


def pdf_operator(values, name):
    return " ".join([*(map(format_number, values)), name])


def map_path(path, matrix):
    result = []
    for operator, coords in path:
        mapped = [position(matrix, pair) for pair in zip(coords[::2], coords[1::2])]
        result.append((operator, tuple(number for point in mapped for number in point)))
    return result


# The built-in five-column face keeps previews readable when system fonts are absent.
_FALLBACK_BITMAP = {
    "A": "0e11111f111111", "B": "1e11111e11111e", "C": "0e11101010110e",
    "D": "1e11111111111e", "E": "1f10101e10101f", "F": "1f10101e101010",
    "G": "0e11101711110f", "H": "1111111f111111", "I": "0e04040404040e",
    "J": "0702020202120c", "K": "11121418141211", "L": "1010101010101f",
    "M": "111b1515111111", "N": "11191513111111", "O": "0e11111111110e",
    "P": "1e11111e101010", "Q": "0e11111115120d", "R": "1e11111e141211",
    "S": "0f10100e01011e", "T": "1f040404040404", "U": "1111111111110e",
    "V": "11111111110a04", "W": "11111115151b11", "X": "11110a040a1111",
    "Y": "11110a04040404", "Z": "1f01020408101f",
    "a": "00000e010f110f", "b": "1010161911111e", "c": "00000f1010100f",
    "d": "01010d1311110f", "e": "00000e111f100f", "f": "0608091c080808",
    "g": "00000f11110f010e", "h": "10101619111111", "i": "04000c0404040e",
    "j": "020006020202021c", "k": "10101214181412", "l": "0c04040404040e",
    "m": "00001a15151515", "n": "00001619111111", "o": "00000e1111110e",
    "p": "00001e11111e1010", "q": "00000f11110f0101", "r": "00001619101010",
    "s": "00000f100e011e", "t": "08081e08080906", "u": "0000111111130d",
    "v": "00001111110a04", "w": "0000111115150a", "x": "0000110a040a11",
    "y": "00001111110f010e", "z": "00001f0204081f",
    "0": "0e11131519110e", "1": "040c040404040e", "2": "0e11010204081f",
    "3": "1e01010601111e", "4": "02060a121f0202", "5": "1f10101e01111e",
    "6": "0608101e11110e", "7": "1f010204080808", "8": "0e11110e11110e",
    "9": "0e11110f01020c",
    "!": "04040404040004", '"': "0a0a0a00000000", "#": "0a0a1f0a1f0a0a",
    "$": "040f140e051e04", "%": "19190204081313", "&": "0c12140c15120d",
    "'": "04040800000000", "(": "02040808080402", ")": "08040202020408",
    "*": "00150e1f0e1500", "+": "0004041f040400", ",": "00000000000408",
    "-": "0000000e000000", ".": "00000000000004", "/": "01010204081010",
    ":": "00000400000400", ";": "00000400000408", "<": "02040810080402",
    "=": "00001f001f0000", ">": "08040201020408", "?": "0e110102040004",
    "@": "0e11171517100f", "[": "0e08080808080e", "\\": "10100804020101",
    "]": "0e02020202020e", "^": "040a1100000000", "_": "0000000000001f",
    "`": "08040000000000", "{": "02040408040402", "|": "04040404040404",
    "}": "08040402040408", "~": "0000000d120000", "×": "00110a040a1100",
    "±": "04041f0404001f", "°": "06090906000000", "·": "00000004000000",
    "µ": "00001111111e1010", "μ": "00001111111e1010", "α": "00000d1311130d",
    "β": "0c12121e11111e1010", "γ": "00001111110a0404", "Δ": "04040a0a11111f",
    "π": "00001f0a0a0a0a", "σ": "00001f1212120c", "Ω": "0e1111110a0a1b",
    "−": "0000001f000000", "–": "0000001f000000", "—": "0000001f000000",
    "≤": "0204081008041f", "≥": "0804020102041f", "…": "00000000000015",
    "⁻": "000e0000000000", "¹": "040c040e000000", "²": "0e02040e000000",
    "³": "0e0206020e0000", "’": "04040800000000", "‘": "02040400000000",
    "“": "050a0a00000000", "”": "0a0a1400000000", "□": "1f11111111111f",
    "•": "00000e1f0e0000", "→": "0004021f020400",
}
_FONT_ROUTES = ("/usr/share/fonts", "/usr/local/share/fonts", "/System/Library/Fonts", "/Library/Fonts")
_FONT_FAMILIES = ("arial", "liberationsans", "dejavusans", "notosans", "helvetica",
                  "stheiti", "hiraginosansgb", "wqyzenhei", "applesymbols")


def font_key(name):
    return re.sub("[^a-z0-9]", "", name.lower())


@lru_cache(maxsize=1)
def font_paths():
    paths = []
    for root in _FONT_ROUTES:
        for folder, dirs, files in os.walk(root):
            dirs[:] = sorted(item for item in dirs if not item.startswith("."))
            paths.extend(Path(folder) / file for file in sorted(files)
                         if file.lower().endswith((".ttf", ".ttc")))
    return paths


def midpoint(a, b):
    return ((a[0] + b[0])/2, (a[1] + b[1])/2)


def contours_path(contours, scale):
    """Walk TrueType off-curve points and insert the implied on-curve midpoints."""
    path = []
    for points in contours:
        expanded = []
        for index, (x, y, on_curve) in enumerate(points):
            point = (x * scale, y * scale)
            expanded.append((point, on_curve))
            nx, ny, next_on = points[(index + 1) % len(points)]
            if not on_curve and not next_on:
                expanded.append((midpoint(point, (nx * scale, ny * scale)), True))
        first = next(index for index, (_, on_curve) in enumerate(expanded) if on_curve)
        expanded = expanded[first:] + expanded[:first + 1]
        start = current = expanded[0][0]
        path.append(("m", start))
        index = 1
        while index < len(expanded):
            point, on_curve = expanded[index]
            if on_curve:
                if point != current:
                    path.append(("l", point))
            else:
                point = expanded[index + 1][0]
                path.append(("c", cubic_from_quadratic(current, expanded[index][0], point)))
                index += 1
            current = point
            index += 1
        path.append(("h", ()))
    return path


def unpack(fmt, data, offset):
    values = struct.unpack_from(">" + fmt, data, offset)
    return values[0] if len(values) == 1 else values


class TrueTypeFace:
    def __init__(self, data, start, name):
        if data[start:start+4] not in (b"\x00\x01\x00\x00", b"true"):
            raise ValueError("Expected a TrueType glyph table")
        tables = {}
        for index in range(unpack("H", data, start + 4)):
            tag, _, offset, size = unpack("4sIII", data, start + 12 + 16*index)
            if offset + size > len(data):
                raise ValueError("Incomplete font table")
            tables[tag] = memoryview(data)[offset:offset+size]
        rights = unpack("H", tables.get(b"OS/2", bytes(10)), 8)
        if rights & 0x0302:
            raise ValueError("Font does not permit these embedded vector subsets")
        self.name, self.tables = name, tables
        self.upem = unpack("H", tables[b"head"], 18)
        self.long_offsets = unpack("h", tables[b"head"], 50) == 1
        self.metrics = unpack("H", tables[b"hhea"], 34)
        self.glyph_count = unpack("H", tables[b"maxp"], 4)
        self.cmap = tables[b"cmap"]
        self.maps = []
        if min(self.upem, self.metrics, self.glyph_count) <= 0:
            raise ValueError("Invalid font metrics")
        for index in range(unpack("H", self.cmap, 2)):
            platform, encoding, offset = unpack("HHI", self.cmap, 4 + 8*index)
            kind = unpack("H", self.cmap, offset)
            if kind in (4, 12) and (platform == 0 or (platform == 3 and encoding in (1, 10))):
                self.maps.append((kind, offset))
        self.maps.sort(reverse=True)
        self.outlines = {}

    def glyph_index(self, code):
        for kind, offset in self.maps:
            if kind == 12:
                lo, hi = 0, unpack("I", self.cmap, offset + 12)
                while lo < hi:
                    middle = (lo + hi) // 2
                    start, end, gid = unpack("III", self.cmap, offset + 16 + 12*middle)
                    if code < start:
                        hi = middle
                    elif code > end:
                        lo = middle + 1
                    else:
                        return gid + code - start
            elif code < 65536:
                count = unpack("H", self.cmap, offset + 6) // 2
                end_codes = offset + 14
                start_codes = end_codes + 2*count + 2
                deltas = start_codes + 2*count
                ranges = deltas + 2*count
                lo, hi = 0, count
                while lo < hi:
                    middle = (lo + hi) // 2
                    if code > unpack("H", self.cmap, end_codes + 2*middle):
                        lo = middle + 1
                    else:
                        hi = middle
                if lo == count:
                    continue
                start = unpack("H", self.cmap, start_codes + 2*lo)
                if code < start:
                    continue
                delta = unpack("h", self.cmap, deltas + 2*lo)
                index = ranges + 2*lo
                distance = unpack("H", self.cmap, index)
                hit = unpack("H", self.cmap, index + distance + 2*(code-start)) if distance else code
                if hit:
                    return (hit + delta) & 65535
        return 0

    def contours(self, glyph, depth=0):
        if glyph in self.outlines:
            return self.outlines[glyph]
        if depth > 10 or not 0 <= glyph < self.glyph_count:
            raise ValueError("Invalid or recursive font composite")
        width = 4 if self.long_offsets else 2
        begin, end = unpack("II" if self.long_offsets else "HH", self.tables[b"loca"], width*glyph)
        scale = 1 if self.long_offsets else 2
        data = self.tables[b"glyf"][scale*begin:scale*end]
        result = []
        if data:
            count = unpack("h", data, 0)
            if count > 0:
                result = self.simple_contours(data, count)
            elif count < 0:
                result = self.composite_contours(data, depth)
        self.outlines[glyph] = result
        return result

    @staticmethod
    def simple_contours(data, count):
        ends = struct.unpack_from(f">{count}H", data, 10)
        offset = 10 + 2*count
        offset += 2 + unpack("H", data, offset)
        flags, point_count = [], ends[-1] + 1
        while len(flags) < point_count:
            flag = data[offset]
            offset += 1
            repeat = data[offset] if flag & 8 else 0
            offset += bool(flag & 8)
            flags.extend([flag] * (1 + repeat))
        if len(flags) != point_count:
            raise ValueError("Invalid TrueType outline flags")
        axes = []
        for short, same in ((2, 16), (4, 32)):
            coordinate, axis = 0, []
            for flag in flags:
                if flag & short:
                    coordinate += data[offset] if flag & same else -data[offset]
                    offset += 1
                elif not flag & same:
                    coordinate += unpack("h", data, offset)
                    offset += 2
                axis.append(coordinate)
            axes.append(axis)
        points = [(x, y, bool(flag & 1)) for x, y, flag in zip(*axes, flags)]
        return [points[start:end + 1] for start, end in zip((0, *(value + 1 for value in ends)), ends)]

    def composite_contours(self, data, depth):
        result, offset, flags = [], 10, 0x20
        while flags & 0x20:
            flags, glyph = unpack("HH", data, offset)
            offset += 4
            word, signed = bool(flags & 1), bool(flags & 2)
            fmt = ("hh" if signed else "HH") if word else ("bb" if signed else "BB")
            x, y = unpack(fmt, data, offset)
            offset += 4 if word else 2
            a, b, c, d = 1, 0, 0, 1
            if flags & 8:
                a = d = unpack("h", data, offset) / 16384
                offset += 2
            elif flags & 64:
                a, d = (value / 16384 for value in unpack("hh", data, offset))
                offset += 4
            elif flags & 128:
                a, b, c, d = (value / 16384 for value in unpack("hhhh", data, offset))
                offset += 8
            contours = [[(a*px + c*py, b*px + d*py, on) for px, py, on in contour]
                        for contour in self.contours(glyph, depth + 1)]
            if not signed:
                ax, ay, _ = [point for contour in result for point in contour][x]
                bx, by, _ = [point for contour in contours for point in contour][y]
                x, y = ax - bx, ay - by
            elif flags & 0x0800:
                x, y = a*x + c*y, b*x + d*y
            result.extend([[(px + x, py + y, on) for px, py, on in contour] for contour in contours])
        return result

    def glyph(self, char):
        index = self.glyph_index(ord(char))
        if not 0 < index < self.glyph_count:
            return None
        advance = unpack("H", self.tables[b"hmtx"], 4*min(index, self.metrics-1))
        path = contours_path(self.contours(index), 1000 / self.upem)
        return Glyph(char, self.name, advance * 1000 / self.upem, path)


@dataclass(frozen=True)
class Glyph:
    char: str
    face: str
    width: float
    path: list


def builtin_glyph(char, bold):
    face = "F05 builtin grid bold" if bold else "F05 builtin grid"
    if char.isspace():
        return Glyph(char, face, 320, []), False
    unsupported = char not in _FALLBACK_BITMAP
    bitmap = bytes.fromhex(_FALLBACK_BITMAP.get(char, _FALLBACK_BITMAP["□"]))
    columns = [index for row in bitmap for index in range(5) if row & (16 >> index)]
    left, right = min(columns), max(columns)
    path = []
    for row_index, row in enumerate(bitmap):
        active = sorted(index for index in range(5) if row & (16 >> index))
        until = -1
        for column in active:
            if column < until:
                continue
            until = column + 1
            while until in active:
                until += 1
            path.extend(rectangle(62 + (column - left)*110, 640 - row_index*104,
                                  (until - column)*110 - (2 if bold else 14), 104 if bold else 94))
    return Glyph(char, face, 106 + (right - left + 1)*110, path), unsupported


class FontResolver:
    def __init__(self):
        self.faces = {}
        self.cache = {}
        self.missing = set()
        self.builtin = set()
        self.requires_shaping = False

    def load(self, path):
        if path not in self.faces:
            self.faces[path] = []
            try:
                if path.stat().st_size > 45_000_000:
                    return []
                data = path.read_bytes()
                offsets = ([unpack("I", data, 12 + index*4) for index in range(min(4, unpack("I", data, 8)))]
                           if data.startswith(b"ttcf") else [0])
                for index, start in enumerate(offsets):
                    try:
                        label = path.name + (f"#{index+1}" if len(offsets) > 1 else "")
                        self.faces[path].append(TrueTypeFace(data, start, label))
                    except (ValueError, KeyError, struct.error):
                        continue
            except (OSError, struct.error):
                pass
        return self.faces[path]

    @staticmethod
    @lru_cache(maxsize=64)
    def candidates(family, bold, east_asian):
        requested = [font_key(item) for item in family.split(",")]
        requested = [item for item in requested if item and item not in ("sansserif", "serif", "monospace")]
        regional = ("notosanscjk", "notosanssc", "pingfang", "hiraginosansgb", "stheiti",
                    "wqyzenhei", "droidsansfallback", "unifont") if east_asian else ()
        ranking = [*regional, *requested, *_FONT_FAMILIES]
        paths = []
        for path in font_paths():
            key = font_key(path.stem)
            rank = next((index for index, name in enumerate(ranking) if key.startswith(name)), None)
            if rank is not None:
                mismatch = bold != ("bold" in key or "medium" in key)
                paths.append((rank, mismatch, "italic" in key or "oblique" in key, len(key), str(path), path))
        return [path for *_, path in sorted(paths)]

    def glyph(self, char, label):
        key = char, label.family, label.bold
        if key not in self.cache:
            self.cache[key] = self.choose(char, label)
        return self.cache[key]

    def choose(self, char, label):
        east_asian = unicodedata.east_asian_width(char) in ("W", "F")
        if unicodedata.combining(char) or unicodedata.bidirectional(char) in ("R", "AL", "AN"):
            self.requires_shaping = True
        for path in self.candidates(label.family, label.bold, east_asian):
            for face in self.load(path):
                try:
                    found = face.glyph(char)
                except (KeyError, struct.error, IndexError, ValueError):
                    continue
                if found:
                    return found
        found, missing = builtin_glyph(char, label.bold)
        self.builtin.add(char)
        if missing:
            self.missing.add(char)
        return found

    def layout(self, label):
        glyphs = [self.glyph(char, label) for char in label.value]
        widths = [glyph.width * label.size / 1000 for glyph in glyphs]
        offset = label.x - sum(widths) * {"start": 0, "middle": .5, "end": 1}[label.anchor]
        for glyph, width in zip(glyphs, widths):
            yield glyph, offset
            offset += width


class Pdf:
    def __init__(self):
        self.objects = []

    def add(self, value):
        self.objects.append(value.encode("ascii") if isinstance(value, str) else value)
        return len(self.objects)

    def stream(self, content):
        packed = zlib.compress(content.encode("ascii"), 8)
        return self.add(f"<< /Length {len(packed)} /Filter /FlateDecode >>\nstream\n".encode("ascii")
                        + packed + b"\nendstream")

    def bytes(self, root):
        output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for index, obj in enumerate(self.objects, 1):
            offsets.append(len(output))
            output.extend(f"{index} 0 obj\n".encode("ascii") + obj + b"\nendobj\n")
        xref = len(output)
        count = len(offsets) + 1
        output.extend(f"xref\n0 {count}\n0000000000 65535 f \n".encode("ascii"))
        for offset in offsets:
            output.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
        output.extend(f"trailer\n<< /Size {count} /Root {root} 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode("ascii"))
        return bytes(output)


def encoded_text(text):
    return text.encode("utf-16-be").hex().upper()


def text_cmap(glyphs):
    commands = [
        "/CIDInit /ProcSet findresource begin 12 dict begin begincmap",
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
        "/CMapName /F05Unicode def /CMapType 2 def",
        "1 begincodespacerange <00> <FF> endcodespacerange",
    ]
    for first in range(0, len(glyphs), 80):
        block = glyphs[first:first + 80]
        commands.append(f"{len(block)} beginbfchar")
        commands.extend(f"<{index:02X}> <{encoded_text(glyph.char)}>"
                        for index, glyph in enumerate(block, first + 1))
        commands.append("endbfchar")
    commands.append("endcmap CMapName currentdict /CMap defineresource pop end end")
    return "\n".join(commands)


def bbox(path):
    points = [point for _, coords in path for point in zip(coords[::2], coords[1::2])]
    if not points:
        return (0, 0, 0, 0)
    x, y = zip(*points)
    return min(x), min(y), max(x), max(y)


def type3_font(pdf, name, glyphs):
    procs, bounds = [], []
    for index, glyph in enumerate(glyphs, 1):
        box = bbox(glyph.path)
        bounds.append(box)
        command = [pdf_operator((glyph.width, 0, *box), "d1")]
        command.extend(pdf_operator(values, op) for op, values in glyph.path)
        if glyph.path:
            command.append("f")
        procs.append(f"/g{index} {pdf.stream(chr(10).join(command))} 0 R")
    overall = [min(box[0] for box in bounds), min(box[1] for box in bounds),
               max(box[2] for box in bounds), max(box[3] for box in bounds)]
    widths = " ".join(format_number(glyph.width) for glyph in glyphs)
    box = " ".join(map(format_number, overall))
    glyph_names = " ".join(f"/g{index}" for index in range(1, len(glyphs)+1))
    cmap = pdf.stream(text_cmap(glyphs))
    return pdf.add(f"<< /Type /Font /Subtype /Type3 /Name /{name} /FontBBox [{box}] "
                   "/FontMatrix [0.001 0 0 0.001 0 0] "
                   f"/CharProcs << {' '.join(procs)} >> "
                   f"/Encoding << /Type /Encoding /Differences [1 {glyph_names}] >> "
                   f"/FirstChar 1 /LastChar {len(glyphs)} /Widths [{widths}] "
                   f"/Resources << >> /ToUnicode {cmap} 0 R >>")


def pdf_page(scene, fonts):
    pdf = Pdf()
    glyph_refs, subsets, graphics_states = {}, [], {}
    page_matrix = compose((1, 0, 0, -1, 0, scene.height_pt), scene.page)
    commands = ["q", pdf_operator(page_matrix, "cm")]

    def set_alpha(fill, stroke):
        pair = (fill[-1] if fill else 1, stroke[-1] if stroke else 1)
        if pair != (1, 1):
            name = f"GS{len(graphics_states) + 1}"
            active = graphics_states.setdefault(pair, name)
            commands.append(f"/{active} gs")

    for mark in scene.marks:
        commands.append("q")
        if mark.matrix != IDENTITY:
            commands.append(pdf_operator(mark.matrix, "cm"))
        if isinstance(mark, Label):
            set_alpha(mark.color, None)
            commands.extend((pdf_operator(mark.color[:3], "rg"),
                             f"/Span << /ActualText <FEFF{encoded_text(mark.value)}> >> BDC", "BT"))
            codes, ref, start = [], None, mark.x
            for glyph, x in fonts.layout(mark):
                key = glyph.face, glyph.char
                if key not in glyph_refs:
                    subset = next((item for item in reversed(subsets)
                                   if item[1] == glyph.face and len(item[2]) < 250), None)
                    if subset is None:
                        subset = (f"F{len(subsets)+1}", glyph.face, [])
                        subsets.append(subset)
                    subset[2].append(glyph)
                    glyph_refs[key] = subset[0], len(subset[2])
                font, code = glyph_refs[key]
                if font != ref:
                    if codes:
                        commands.extend((pdf_operator((1, 0, 0, -1, start, mark.y), "Tm"),
                                         f"<{''.join(codes)}> Tj"))
                    commands.append(f"/{font} {format_number(mark.size)} Tf")
                    ref, start, codes = font, x, []
                codes.append(f"{code:02X}")
            if codes:
                commands.extend((pdf_operator((1, 0, 0, -1, start, mark.y), "Tm"), f"<{''.join(codes)}> Tj"))
            commands.extend(("ET", "EMC", "Q"))
            continue
        set_alpha(mark.fill, mark.stroke)
        if mark.fill:
            commands.append(pdf_operator(mark.fill[:3], "rg"))
        if mark.stroke:
            cap = {"butt": 0, "round": 1, "square": 2}.get(mark.cap, 0)
            join = {"miter": 0, "round": 1, "bevel": 2}.get(mark.join, 0)
            dash = " ".join(map(format_number, mark.dash))
            commands.extend((pdf_operator(mark.stroke[:3], "RG"), f"{format_number(mark.width)} w",
                             f"[{dash}] {format_number(mark.offset)} d", f"{cap} J", f"{join} j", "4 M"))
        commands.extend(pdf_operator(coords, op) for op, coords in mark.path)
        paint = "B" if mark.fill and mark.stroke else "f" if mark.fill else "S"
        commands.extend((paint + ("*" if mark.fill and mark.rule == "evenodd" else ""), "Q"))
    commands.append("Q")
    content = pdf.stream("\n".join(commands))
    font_entries, font_report = [], []
    for name, family, glyphs in subsets:
        font_entries.append(f"/{name} {type3_font(pdf, name, glyphs)} 0 R")
        font_report.append({"name": name, "source": family, "type": "Type3", "embedded": True,
                            "characters": len(glyphs), "unicode_mapping": True})
    state_entries = []
    for (fill, stroke), name in graphics_states.items():
        state = pdf.add(f"<< /Type /ExtGState /ca {format_number(fill)} /CA {format_number(stroke)} >>")
        state_entries.append(f"/{name} {state} 0 R")
    pages = len(pdf.objects) + 1
    pdf.add(f"<< /Type /Pages /Count 1 /Kids [{pages + 1} 0 R] >>")
    pdf.add(f"<< /Type /Page /Parent {pages} 0 R "
            f"/MediaBox [0 0 {format_number(scene.width_pt)} {format_number(scene.height_pt)}] "
            f"/Resources << /Font << {' '.join(font_entries)} >> /ExtGState << {' '.join(state_entries)} >> >> "
            f"/Group << /S /Transparency /CS /DeviceRGB >> /Contents {content} 0 R "
            f"/F05SourceSHA256 ({scene.source_sha256}) >>")
    root = pdf.add(f"<< /Type /Catalog /Pages {pages} 0 R >>")
    return pdf.bytes(root), font_report


def split_curve(start, a, b, end, tolerance, depth=0):
    if depth >= 10 or max(math.dist(a, ((2*start[0] + end[0])/3, (2*start[1] + end[1])/3)),
                          math.dist(b, ((start[0] + 2*end[0])/3, (start[1] + 2*end[1])/3))) <= tolerance:
        yield end
        return
    ab, bc, cd = midpoint(start, a), midpoint(a, b), midpoint(b, end)
    left, right = midpoint(ab, bc), midpoint(bc, cd)
    center = midpoint(left, right)
    yield from split_curve(start, ab, left, center, tolerance, depth + 1)
    yield from split_curve(center, right, cd, end, tolerance, depth + 1)


def flatten(path, tolerance):
    points = []
    for op, args in path:
        if op == "m":
            if points:
                yield points, False
            points = [args]
        elif op == "l":
            points.append(args)
        elif op == "c":
            points.extend(split_curve(points[-1], args[:2], args[2:4], args[4:], tolerance))
        elif op == "h" and points:
            if points[0] != points[-1]:
                points.append(points[0])
            yield points, True
            points = []
    if points:
        yield points, False


def dash_path(points, lengths, offset):
    if not lengths:
        yield points
        return
    offset %= sum(lengths)
    index = 0
    while offset >= lengths[index]:
        offset -= lengths[index]
        index += 1
    remaining = lengths[index] - offset
    active = []
    for start, end in zip(points, points[1:]):
        extent = math.dist(start, end)
        traversed = 0
        while traversed + 1e-10 < extent:
            span = min(extent - traversed, remaining)
            if not index % 2:
                p0, p1 = traversed / extent, (traversed + span) / extent
                if not active:
                    active.append((start[0] + p0*(end[0]-start[0]), start[1] + p0*(end[1]-start[1])))
                active.append((start[0] + p1*(end[0]-start[0]), start[1] + p1*(end[1]-start[1])))
            traversed += span
            remaining -= span
            if remaining <= 1e-10:
                if active:
                    yield active
                    active = []
                index = (index + 1) % len(lengths)
                remaining = lengths[index]
    if active:
        yield active


def disk(center, radius, sides=18):
    x, y = center
    return [(x + radius*math.cos(2*math.pi*side/sides), y + radius*math.sin(2*math.pi*side/sides))
            for side in range(sides)]


def subtract(a, b):
    return a[0] - b[0], a[1] - b[1]


def cross(a, b):
    return a[0]*b[1] - a[1]*b[0]


def stroke_contours(points, width, cap, join, closed):
    points = [point for i, point in enumerate(points) if not i or point != points[i-1]]
    if len(points) <= 1:
        return
    radius = width / 2
    tangents = []
    for p, q in zip(points, points[1:]):
        dx, dy = subtract(q, p)
        length = math.hypot(dx, dy)
        tangents.append((dx / length, dy / length))
    if not closed and cap == "round":
        yield disk(points[0], radius)
        yield disk(points[-1], radius)
    for index, ((x, y), (u, v), (dx, dy)) in enumerate(zip(points, points[1:], tangents)):
        if cap == "square" and not closed:
            if index == 0:
                x, y = x - radius*dx, y - radius*dy
            if index == len(tangents) - 1:
                u, v = u + radius*dx, v + radius*dy
        nx, ny = -radius*dy, radius*dx
        yield [(x + nx, y + ny), (x - nx, y - ny), (u - nx, v - ny), (u + nx, v + ny)]
    first = 0 if closed else 1
    for index in range(first, len(tangents)):
        a, b = tangents[index - 1], tangents[index]
        turn = cross(a, b)
        if abs(turn) < 1e-8:
            continue
        x, y = points[index]
        if join == "round":
            yield disk((x, y), radius)
            continue
        k = -math.copysign(radius, turn)
        p = (x - k*a[1], y + k*a[0])
        q = (x - k*b[1], y + k*b[0])
        outline = [(x, y), p, q]
        if join == "miter":
            travel = cross(subtract(q, p), b) / turn
            miter = (p[0] + travel*a[0], p[1] + travel*a[1])
            if math.dist(miter, (x, y)) <= 4*radius:
                outline.insert(2, miter)
        yield outline if turn > 0 else list(reversed(outline))


class Raster:
    def __init__(self, scene, width, height):
        self.width, self.height = width, height
        self.source_sha256 = scene.source_sha256
        self.rows = [bytearray(4*width) for _ in range(height)]
        scale = (width / scene.width_pt, 0, 0, height / scene.height_pt, 0, 0)
        self.canvas = compose(scale, scene.page)

    def span(self, row, x0, x1, color):
        left = max(0, math.ceil(x0 - .5))
        right = min(self.width, math.ceil(x1 - .5))
        if left >= right:
            return
        pixels = self.rows[row]
        if color[3] == 255:
            pixels[4*left:4*right] = bytes(color) * (right - left)
            return
        alpha = color[3]
        for pixel in range(4*left, 4*right, 4):
            base = (pixels[pixel+3] * (255 - alpha) + 127) // 255
            mix = alpha + base
            for channel in range(3):
                pixels[pixel+channel] = (color[channel] * alpha + pixels[pixel+channel] * base + mix//2) // mix
            pixels[pixel+3] = mix

    def fill(self, polygons, matrix, ink, even_odd=False):
        color = tuple(round(channel * 255) for channel in ink)
        if not color[-1]:
            return
        events = {}
        for polygon in polygons:
            points = [position(matrix, point) for point in polygon]
            for a, b in zip(points, points[1:] + points[:1]):
                if a[1] == b[1]:
                    continue
                direction = 1 if a[1] < b[1] else -1
                x0, y0 = a if direction == 1 else b
                x1, y1 = b if direction == 1 else a
                start = max(0, math.ceil(y0 - .5))
                stop = min(self.height, math.ceil(y1 - .5))
                if start < stop:
                    gradient = (x1 - x0) / (y1 - y0)
                    events.setdefault(start, []).append((stop, x0 - y0*gradient, gradient, direction))
        if not events:
            return
        active = []
        last = max(entry[0] for group in events.values() for entry in group)
        for row in range(min(events), last):
            active = [entry for entry in active if entry[0] > row]
            active.extend(events.get(row, ()))
            crossings = sorted((origin + gradient*(row + .5), direction)
                               for _, origin, gradient, direction in active)
            winding, left = 0, 0
            for x, direction in crossings:
                if winding:
                    self.span(row, left, x, color)
                winding = ((winding + 1) % 2) if even_odd else winding + direction
                left = x

    def shape(self, shape):
        matrix = compose(self.canvas, shape.matrix)
        scale = max(math.hypot(*matrix[:2]), math.hypot(*matrix[2:4]), .001)
        paths = list(flatten(shape.path, .24 / scale))
        if shape.fill:
            self.fill([points for points, _ in paths], matrix, shape.fill, shape.rule == "evenodd")
        if shape.stroke:
            contours = (contour for points, closed in paths
                        for dashed in dash_path(points, shape.dash, shape.offset)
                        for contour in stroke_contours(dashed, shape.width, shape.cap, shape.join,
                                                       closed and not shape.dash))
            self.fill(contours, matrix, shape.stroke)

    def label(self, label, fonts):
        matrix = compose(self.canvas, label.matrix)
        for glyph, x in fonts.layout(label):
            scale = label.size / 1000
            local = compose(matrix, (scale, 0, 0, -scale, x, label.y))
            extent = max(math.hypot(*local[:2]), math.hypot(*local[2:4]), .0001)
            self.fill((points for points, _ in flatten(glyph.path, .22 / extent)), local, label.color)

    def reduced_rows(self):
        # Average 2×2 samples, preserving the colour of partially covered transparent pixels.
        for top, bottom in zip(self.rows[::2], self.rows[1::2]):
            if top == bottom and top[4:] == top[:-4]:
                yield top[:4] * (self.width // 2)
                continue
            result = bytearray(2*self.width)
            for source in range(0, len(top), 8):
                output = source // 2
                first, second = top[source+3], top[source+7]
                third, fourth = bottom[source+3], bottom[source+7]
                total = first + second + third + fourth
                if not total:
                    continue
                result[output+3] = (total + 2) // 4
                for channel in range(3):
                    offset = source + channel
                    if total == 1020:
                        value = (top[offset] + top[offset+4] + bottom[offset] + bottom[offset+4] + 2) // 4
                    else:
                        value = (first*top[offset] + second*top[offset+4] + third*bottom[offset]
                                 + fourth*bottom[offset+4] + total//2) // total
                    result[output+channel] = value
            yield result

    def png(self, dpi, samples):
        header = struct.pack(">IIBBBBB", self.width // samples, self.height // samples, 8, 6, 0, 0, 0)
        resolution = round(dpi / .0254)
        compressor = zlib.compressobj(6)
        rows = self.reduced_rows() if samples == 2 else self.rows
        data = b"".join(compressor.compress(b"\x00" + row) for row in rows) + compressor.flush()
        return b"".join((PNG_HEADER, png_chunk(b"IHDR", header), png_chunk(b"sRGB", b"\x00"),
                        png_chunk(b"pHYs", struct.pack(">IIB", resolution, resolution, 1)),
                        png_chunk(b"tEXt", b"F05SourceSHA256\x00" + self.source_sha256.encode("ascii")),
                        png_chunk(b"IDAT", data), png_chunk(b"IEND", b"")))


def png_chunk(key, content):
    return (struct.pack(">I", len(content)) + key + content
            + struct.pack(">I", zlib.crc32(key + content)))


def decompressed(data, limit):
    decoder = zlib.decompressobj()
    try:
        result = decoder.decompress(data, limit + 1)
    except zlib.error as exc:
        raise ValueError("Invalid compressed export stream") from exc
    if len(result) > limit or not decoder.eof or decoder.unused_data:
        raise ValueError("Invalid or oversized compressed export stream")
    return result


def pdf_details(path, extracted=None):
    raw = Path(path).read_bytes()
    if not raw.startswith(b"%PDF-1.4\n") or not raw.rstrip().endswith(b"%%EOF"):
        raise ValueError("Invalid PDF header or trailer")
    start = re.search(rb"startxref\s+(\d+)\s+%%EOF\s*$", raw)
    if not start:
        raise ValueError("PDF has no startxref")
    boundary = int(start[1])
    xref = re.match(rb"xref\n0 (\d+)\n0000000000 65535 f \n", raw[boundary:])
    if not xref:
        raise ValueError("PDF cross-reference is invalid")
    objects, lines = [], raw[boundary + xref.end():].splitlines()
    count = int(xref[1]) - 1
    if count < 3 or count >= len(lines):
        raise ValueError("PDF cross-reference count is invalid")
    for index, line in enumerate(lines[:count], 1):
        entry = re.fullmatch(rb"(\d{10}) 00000 n ", line)
        if not entry:
            raise ValueError("PDF cross-reference entry is invalid")
        offset = int(entry[1])
        if offset >= boundary or not raw.startswith(f"{index} 0 obj\n".encode(), offset):
            raise ValueError("PDF object position does not match its cross-reference")
        if objects and offset <= objects[-1]:
            raise ValueError("PDF objects are out of order")
        objects.append(offset)
    records = [raw[offset:stop] for offset, stop in zip(objects, objects[1:] + [boundary])]
    pages = [record for record in records if re.match(rb"\d+ 0 obj\n<< /Type /Page\s", record)]
    if len(pages) != 1:
        raise ValueError("PDF must have exactly one page")
    media = re.search(rb"/MediaBox \[0 0 ([0-9.]+) ([0-9.]+)\]", pages[0])
    content = re.search(rb"/Contents (\d+) 0 R", pages[0])
    fingerprint = re.search(rb"/F05SourceSHA256 \(([a-f0-9]{64})\)", pages[0])
    if not media or not content or not 1 <= int(content[1]) <= len(records):
        raise ValueError("PDF page box or content is missing")
    dimensions = list(map(float, (media[1], media[2])))
    record = records[int(content[1]) - 1]
    stream = re.match(rb"\d+ 0 obj\n<< /Length (\d+) /Filter /FlateDecode >>\nstream\n", record)
    if not stream:
        raise ValueError("PDF page stream is invalid")
    end = stream.end() + int(stream[1])
    if record[end:] != b"\nendstream\nendobj\n":
        raise ValueError("PDF page stream length is invalid")
    commands = decompressed(record[stream.end():end], 32_000_000)
    marks = sum(line in (b"B", b"B*", b"f", b"f*", b"S") for line in commands.splitlines())
    encoded_labels = re.findall(rb"/ActualText <FEFF([0-9A-F]+)>", commands)
    labels = [bytes.fromhex(encoded.decode("ascii")).decode("utf-16-be") for encoded in encoded_labels]
    if len(labels) != commands.count(b"/ActualText "):
        raise ValueError("Invalid PDF text mapping")
    if extracted is not None:
        extracted.extend(labels)
    if not (marks or labels) or b"/Subtype /Image" in raw:
        raise ValueError("Expected vector marks on the PDF page")
    if labels and not (b"/ToUnicode" in raw and b"/Subtype /Type3" in raw):
        raise ValueError("PDF text lacks its embedded Unicode-mapped font")
    if min(dimensions) <= 0 or b"/CS /DeviceRGB" not in pages[0]:
        raise ValueError("Invalid PDF page size or color space")
    return {"pages": 1, "page_dimensions_pt": dimensions, "vector_marks": marks,
            "text_labels": len(labels), "color_space": "DeviceRGB",
            "source_svg_sha256": fingerprint[1].decode("ascii") if fingerprint else None,
            "label_sequence_sha256": label_fingerprint(labels)}


def label_fingerprint(labels):
    return hashlib.sha256("\x00".join(labels).encode("utf-8")).hexdigest()


def png_details(path, full=True):
    raw = Path(path).read_bytes()
    if not raw.startswith(PNG_HEADER):
        raise ValueError("Invalid PNG signature")
    offset, dimensions, dpi, packed = len(PNG_HEADER), None, None, []
    color_type, srgb, ended, fingerprint = None, False, False, None
    while offset + 12 <= len(raw):
        size, key = struct.unpack_from(">I4s", raw, offset)
        end = offset + 8 + size
        if end + 4 > len(raw) or zlib.crc32(raw[offset + 4:end]) != unpack("I", raw, end):
            raise ValueError("PNG chunk length or checksum is invalid")
        data = raw[offset + 8:end]
        if key == b"IHDR":
            if dimensions is not None or offset != 8 or size != 13:
                raise ValueError("PNG IHDR is invalid")
            width, height, depth, color_type, compression, filters, interlace = struct.unpack(">IIBBBBB", data)
            if min(width, height) < 1 or width*height > MAX_PIXELS:
                raise ValueError("PNG dimensions are outside the raster limit")
            if full and (depth, color_type, compression, filters, interlace) != (8, 6, 0, 0, 0):
                raise ValueError("Expected an 8-bit noninterlaced RGBA PNG")
            dimensions = [width, height]
        if key == b"sRGB":
            srgb = size == 1 and data[0] in range(4)
        if key == b"pHYs" and size == 9:
            x, y, unit = struct.unpack(">IIB", data)
            if unit == 1 and x == y:
                dpi = x * .0254
        if key == b"IDAT":
            packed.append(data)
        if key == b"tEXt":
            bound = re.fullmatch(rb"F05SourceSHA256\x00([a-f0-9]{64})", data)
            if bound:
                if fingerprint is not None:
                    raise ValueError("PNG has duplicate SVG fingerprint metadata")
                fingerprint = bound[1].decode("ascii")
        offset = end + 4
        if key == b"IEND":
            ended = size == 0 and offset == len(raw)
            break
    if not dimensions or not packed or not ended:
        raise ValueError("PNG has an incomplete chunk stream")
    alpha = None
    if full:
        width, height = dimensions
        stride = 4*width + 1
        pixels = decompressed(b"".join(packed), stride*height)
        if len(pixels) != stride*height or any(pixels[row*stride] for row in range(height)):
            raise ValueError("PNG decompressed rows are invalid")
        first = pixels[1:5]
        uniform_row = b"\x00" + first * width
        if all(pixels[row*stride:(row+1)*stride] == uniform_row for row in range(height)):
            raise ValueError("PNG is uniform and contains no visible figure variation")
        alpha = any(any(value != 255 for value in pixels[row*stride + 4:(row+1)*stride:4])
                    for row in range(height))
    return {"dimensions_px": dimensions, "dpi": dpi, "color_space": "sRGB" if srgb else "unspecified",
            "alpha_channel": color_type == 6, "has_transparent_pixels": alpha,
            "source_svg_sha256": fingerprint}


def pdf_dimensions(path):
    return tuple(pdf_details(path)["page_dimensions_pt"])


def png_dimensions(path):
    return tuple(png_details(path, full=False)["dimensions_px"])


def pixel_dimensions(scene, dpi):
    if not 24 <= dpi <= 600:
        raise ValueError("PNG DPI must be between 24 and 600")
    dimensions = [max(1, math.ceil(value*dpi/72 - 1e-8)) for value in (scene.width_pt, scene.height_pt)]
    if math.prod(dimensions) > MAX_PIXELS:
        raise ValueError(f"Requested PNG exceeds {MAX_PIXELS:,} pixels. Lower DPI or reduce the canvas size.")
    return dimensions


def inspect_exports(svg_path, pdf_path, png_path, dpi=96):
    """Check actual binary structures, vector/text content, and physical dimensions."""
    scene = Scene(svg_path)
    page = pdf_details(pdf_path)
    raster = png_details(png_path)
    if {page["source_svg_sha256"], raster["source_svg_sha256"]} != {scene.source_sha256}:
        raise ValueError("PDF or PNG source fingerprint does not match the current SVG")
    if any(abs(expected - measured) > .0001 for expected, measured in
           zip((scene.width_pt, scene.height_pt), page["page_dimensions_pt"])):
        raise ValueError("PDF page size does not match the SVG physical dimensions")
    if page["label_sequence_sha256"] != label_fingerprint(label.value for label in scene.labels):
        raise ValueError("PDF text sequence does not match the SVG")
    if page["vector_marks"] != len(scene.marks) - len(scene.labels):
        raise ValueError("PDF vector inventory does not match the SVG")
    if raster["dimensions_px"] != pixel_dimensions(scene, dpi):
        raise ValueError("PNG dimensions do not match the requested physical size and DPI")
    if raster["dpi"] is None or abs(raster["dpi"] - dpi) > .02 or raster["color_space"] != "sRGB":
        raise ValueError("PNG pHYs resolution or sRGB metadata is missing or inconsistent")
    return {"pdf": page, "png": raster}


def rendered_text_checks(scene, fonts):
    outside, outside_panel = [], []
    panel_labels = sum(mark.panel is not None for mark in scene.labels)
    invalid = set()
    for mark in scene.labels:
        page_matrix = compose(scene.page, mark.matrix)
        beyond_page, beyond_panel = False, False
        for glyph, x in fonts.layout(mark):
            if unicodedata.category(glyph.char) == "Co" or glyph.char == "\ufffd":
                invalid.add(f"U+{ord(glyph.char):04X}")
            if not glyph.path:
                continue
            scale = mark.size / 1000
            local = (scale, 0, 0, -scale, x, mark.y)
            page_bounds = bbox(map_path(glyph.path, compose(page_matrix, local)))
            beyond_page |= intersects_exterior(page_bounds, (0, 0, scene.width_pt, scene.height_pt))
            if mark.panel:
                source_bounds = bbox(map_path(glyph.path, compose(mark.matrix, local)))
                beyond_panel |= intersects_exterior(source_bounds, mark.panel[1])
        if beyond_page:
            outside.append(mark.value)
        if beyond_panel:
            outside_panel.append({"panel_id": mark.panel[0], "label": mark.value})
    return {"status": "failed" if outside or outside_panel or invalid else "passed",
            "outside_page_labels": outside, "outside_panel_labels": outside_panel,
            "panel_labels_checked": panel_labels, "replacement_or_private_use": sorted(invalid)}


def intersects_exterior(bounds, boundary, tolerance=.25):
    left, top, right, bottom = bounds
    min_x, min_y, max_x, max_y = boundary
    return (left < min_x - tolerance or top < min_y - tolerance
            or right > max_x + tolerance or bottom > max_y + tolerance)


def run_tool(executable, *args):
    completed = subprocess.run([executable, *map(str, args)], capture_output=True, check=False, timeout=12,
                               env={**os.environ, "LC_ALL": "C"})
    if completed.returncode:
        details = completed.stderr.decode("utf-8", errors="replace").strip()[:300]
        raise ValueError(f"exit {completed.returncode}: {details}")
    return completed.stdout


def informative_chars(text):
    return Counter(char for char in unicodedata.normalize("NFC", text) if not char.isspace())


def external_checks(scene, tool_locations, svg_path, pdf_path, tempdir, native):
    checks, notes = {}, []
    expected_chars = informative_chars("".join(label.value for label in scene.labels))
    for name, executable in tool_locations.items():
        if not executable or not native:
            checks[name] = {"status": "unavailable" if not executable else "disabled"}
            continue
        details = {}
        try:
            if name == "pdfinfo":
                info = run_tool(executable, pdf_path).decode("utf-8", errors="replace")
                size = re.search(r"Page size:\s+(\S+)\s+x\s+(\S+)\s+pts", info)
                if not re.search(r"(?m)^Pages:\s+1\s*$", info) or not size:
                    raise ValueError("could not read a single page and its dimensions")
                measured = [float(size[index]) for index in (1, 2)]
                if any(abs(actual - expected) > .06 for actual, expected in
                       zip(measured, (scene.width_pt, scene.height_pt))):
                    raise ValueError("page dimensions differ from the generated PDF")
                details = {"dimensions_pt": measured}
            elif name == "pdftotext":
                extracted = run_tool(executable, "-enc", "UTF-8", "-raw", pdf_path, "-").decode("utf-8")
                if informative_chars(extracted) != expected_chars:
                    raise ValueError("the extracted non-whitespace character inventory differs from SVG text")
                counts = informative_chars(extracted)
                details = {"unicode_characters": sum(counts.values()), "distinct_unicode_characters": len(counts)}
            elif name == "pdftoppm":
                prefix = tempdir / "poppler-probe"
                run_tool(executable, "-png", "-singlefile", "-r", 36, pdf_path, prefix)
                measured = png_dimensions(prefix.with_suffix(".png"))
                if any(abs(actual - expected) > 1 for actual, expected in
                       zip(measured, (scene.width_pt/2, scene.height_pt/2))):
                    raise ValueError("preview dimension is inconsistent with the PDF page")
                details = {"probe_dpi": 36, "dimensions_px": list(measured)}
            else:
                dest = tempdir / "svg-probe.png"
                run_tool(executable, "--width", 300, "--keep-aspect-ratio", "-o", dest, svg_path)
                measured = png_dimensions(dest)
                if abs(measured[0] - 300) > 1:
                    raise ValueError("preview width is inconsistent with the SVG")
                details = {"dimensions_px": list(measured)}
            checks[name] = {"status": "passed", **details}
        except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
            checks[name] = {"status": "failed", "diagnostic": str(exc)}
            notes.append(f"Optional {name} inspection failed ({exc}).")
    return checks, notes


def export_artifacts(svg_path, pdf_path, png_path, dpi=96, *, native=True):
    """Render the exact same SVG to independent vector and raster artifacts."""
    svg_path, pdf_path, png_path = map(Path, (svg_path, pdf_path, png_path))
    scene, fonts = Scene(svg_path), FontResolver()
    dpi = float(dpi)
    width, height = pixel_dimensions(scene, dpi)
    pdf, font_report = pdf_page(scene, fonts)
    samples = 2
    raster = Raster(scene, width*samples, height*samples)
    for mark in scene.marks:
        if isinstance(mark, Label):
            raster.label(mark, fonts)
        else:
            raster.shape(mark)
    layout = rendered_text_checks(scene, fonts)
    tool_locations = {name: shutil.which(name) for name in TOOLS}
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    png_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".f05-pdf-", dir=pdf_path.parent) as temp_pdf, \
         tempfile.TemporaryDirectory(prefix=".f05-png-", dir=png_path.parent) as temp_png:
        work = Path(temp_pdf)
        staged_pdf, staged_png = work / "figure.pdf", Path(temp_png) / "figure.png"
        staged_pdf.write_bytes(pdf)
        staged_png.write_bytes(raster.png(dpi, samples))
        details = inspect_exports(svg_path, staged_pdf, staged_png, dpi)
        external, uncertainty = external_checks(scene, tool_locations, svg_path, staged_pdf, work, native)
        staged_pdf.replace(pdf_path)
        staged_png.replace(png_path)
    if fonts.requires_shaping:
        uncertainty.append("Combining or bidirectional text requires shaping review in both exported previews.")
    missing = sorted(f"U+{ord(char):04X}" for char in fonts.missing)
    if fonts.builtin:
        uncertainty.append("The embedded grid face rendered characters lacking embeddable system glyphs.")
    if missing:
        uncertainty.append("Visible glyph substitutes were required in PDF and PNG: " + ", ".join(missing) + ".")
    if layout["status"] == "failed":
        uncertainty.append("Actual export glyph bounds or character checks failed. Inspect the reported labels.")
    partial = fonts.requires_shaping or fonts.builtin or any(item["status"] == "failed" for item in external.values())
    status = "failed" if layout["status"] == "failed" else "partial" if partial else "passed"
    return {
        "status": status, "renderer": "stdlib-svg", "pdf_renderer": "stdlib-vector",
        "png_renderer": "stdlib-scanline", "png_supersampling": samples,
        "dpi": dpi, "requested_dpi": dpi,
        "dimensions_px": details["png"]["dimensions_px"],
        "page_dimensions_pt": details["pdf"]["page_dimensions_pt"],
        "color_space": {"pdf": "DeviceRGB", "png": "sRGB"}, "external_checks": external,
        "tool_availability": {name: "available" if path else "unavailable" for name, path in tool_locations.items()},
        "font_report": {"fonts": font_report, "visual_substitutions": missing,
                        "font_stacks": sorted({label.family for label in scene.labels})},
        "checks": {"pdf_structure": details["pdf"], "png_structure": details["png"], "text_bounds": layout},
        "artifacts_sha256": {"svg": hashlib.sha256(svg_path.read_bytes()).hexdigest(),
                             "pdf": hashlib.sha256(pdf_path.read_bytes()).hexdigest(),
                             "png": hashlib.sha256(png_path.read_bytes()).hexdigest()},
        "uncertainty": uncertainty,
    }
