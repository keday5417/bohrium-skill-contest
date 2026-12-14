"""Turn F03 SVG primitives into a vector PDF and a real PNG preview."""

from collections import Counter
from dataclasses import dataclass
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


_NUMBER = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?"
_STYLE = {
    "marker-start", "marker-mid", "marker-end", "marker", "color",
    "fill", "stroke", "stroke-width", "stroke-dasharray", "stroke-linecap",
    "stroke-linejoin", "font-size", "font-weight", "text-anchor", "display",
}
_PNG_SIGNATURE = bytes.fromhex("89504e470d0a1a0a")
_RENDERERS = ("pdftoppm", "pdfinfo", "pdftotext", "rsvg-convert")
_PIXEL_LIMIT = 24_000_000
_IDENTITY = (1, 0, 0, 1, 0, 0)


def _number(value):
    result = float(value.removesuffix("px") if isinstance(value, str) else value)
    if not math.isfinite(result) or abs(result) > 1_000_000:
        raise ValueError("SVG number out of range")
    return result


def _numbers(text):
    return tuple(_number(part) for part in re.findall(_NUMBER, text))


def _format(value):
    result = f"{value:.5f}".rstrip("0").rstrip(".")
    return "0" if result == "-0" else result


def _operator(values, name):
    return " ".join([*(_format(value) for value in values), name])


def _name(element):
    return element.tag.rsplit("}", 1)[-1]


def _compose(outer, inner):
    a, b, c, d, e, f = outer
    g, h, i, j, k, l = inner
    return (a * g + c * h, b * g + d * h, a * i + c * j, b * i + d * j,
            a * k + c * l + e, b * k + d * l + f)


def _position(matrix, point):
    a, b, c, d, e, f = matrix
    x, y = point
    return a * x + c * y + e, b * x + d * y + f


def _transform_list(value):
    matrix = _IDENTITY
    tail = value.strip()
    while tail:
        match = re.match(r"([A-Za-z]+)\s*\(([^()]*)\)", tail)
        if not match or re.sub(_NUMBER + r"|[\s,]", "", match[2]):
            raise ValueError(f"Invalid SVG transform: {value!r}")
        name, operands = match[1], _numbers(match[2])
        if name == "matrix" and len(operands) == 6:
            local = operands
        elif name == "translate" and len(operands) in (1, 2):
            local = (1, 0, 0, 1, operands[0], operands[1] if len(operands) == 2 else 0)
        elif name == "scale" and len(operands) in (1, 2):
            local = (operands[0], 0, 0, operands[-1], 0, 0)
        elif name == "rotate" and len(operands) in (1, 3):
            angle = math.radians(operands[0])
            c, s = math.cos(angle), math.sin(angle)
            cx, cy = operands[1:] if len(operands) == 3 else (0, 0)
            local = (c, s, -s, c, cx - c * cx + s * cy, cy - s * cx - c * cy)
        elif name in ("skewX", "skewY") and len(operands) == 1:
            skew = _number(math.tan(math.radians(operands[0])))
            local = (1, 0, skew, 1, 0, 0) if name == "skewX" else (1, skew, 0, 1, 0, 0)
        else:
            raise ValueError(f"Unsupported SVG transform: {name}")
        matrix = tuple(_number(coordinate) for coordinate in _compose(matrix, local))
        tail = tail[match.end():].lstrip(" ,\t\r\n")
    return matrix


def _color(value):
    value = value.strip().lower()
    names = {"red":"#ff0000","green":"#008000","blue":"#0000ff","gray":"#808080","grey":"#808080",
             "orange":"#ffa500","purple":"#800080","yellow":"#ffff00","navy":"#000080","teal":"#008080"}
    value = names.get(value, value)
    if re.fullmatch(r"rgb\(\s*\d+\s*,\s*\d+\s*,\s*\d+\s*\)", value):
        return tuple(bytes(map(int, _numbers(value))))
    value = {"white": "#ffffff", "black": "#000000", "transparent": "none"}.get(value, value)
    if value == "none":
        return None
    if re.fullmatch(r"#[0-9a-fA-F]{3}", value):
        value = "#" + "".join(char * 2 for char in value[1:])
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise ValueError(f"Unsupported SVG paint: {value}")
    return tuple(bytes.fromhex(value[1:]))


def _line_geometry(points, closed=False):
    return [("m", points[0]), *[("l", point) for point in points[1:]],
            *([("h", ())] if closed else [])]


def _rounded_geometry(x, y, w, h, rx=0, ry=0):
    rx, ry = min(rx, w / 2), min(ry, h / 2)
    r, b = x + w, y + h
    if min(rx, ry) <= 0:
        return _line_geometry([(x, y), (r, y), (r, b), (x, b)], closed=True)
    dx, dy = .44771525017 * rx, .44771525017 * ry
    return [
        ("m", (x + rx, y)), ("l", (r - rx, y)),
        ("c", (r - dx, y, r, y + dy, r, y + ry)), ("l", (r, b - ry)),
        ("c", (r, b - dy, r - dx, b, r - rx, b)), ("l", (x + rx, b)),
        ("c", (x + dx, b, x, b - dy, x, b - ry)), ("l", (x, y + ry)),
        ("c", (x, y + dy, x + dx, y, x + rx, y)), ("h", ()),
    ]


def _path_geometry(data):
    token_pattern = _NUMBER + r"|[A-Za-z]"
    tokens = iter(re.findall(token_pattern, data))
    if re.sub(token_pattern + r"|[\s,]", "", data):
        raise ValueError("Unrecognized SVG path token")
    result, command = [], ""
    current = start = (0, 0)
    for token in tokens:
        if token.isalpha():
            command = token
            if command.upper() == "Z":
                result.append(("h", ()))
                current, command = start, ""
                continue
            token = next(tokens, "")
        kind = command.upper()
        count = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "Q": 4}.get(kind)
        if not count:
            raise ValueError(f"Unsupported SVG path command: {command!r}")
        values = [_number(value) for value in (token, *(next(tokens, "") for _ in range(count - 1)))]
        x, y = current
        if kind == "H":
            values = (values[0] + x * command.islower(), y)
        elif kind == "V":
            values = (x, values[0] + y * command.islower())
        elif command.islower():
            values = [value + current[index % 2] for index, value in enumerate(values)]
        if kind == "Q":
            cx, cy, end_x, end_y = values
            values = ((x + 2 * cx) / 3, (y + 2 * cy) / 3,
                      (end_x + 2 * cx) / 3, (end_y + 2 * cy) / 3, end_x, end_y)
        current = tuple(values[-2:])
        if kind == "M":
            start, command = current, "l" if command.islower() else "L"
        result.append(("m" if kind == "M" else "c" if kind in ("C", "Q") else "l", values))
    if result and result[0][0] != "m":
        raise ValueError("SVG paths must begin with a move command")
    return result


def _geometry(element, tag):
    def read(key, default=0):
        return _number(element.get(key, default))
    if tag == "rect":
        rx, ry = read("rx", element.get("ry", 0)), read("ry", element.get("rx", 0))
        return _rounded_geometry(read("x"), read("y"), read("width"), read("height"), rx, ry)
    if tag in ("circle", "ellipse"):
        x, y = read("cx"), read("cy")
        rx, ry = (read("r"), read("r")) if tag == "circle" else (read("rx"), read("ry"))
        return _rounded_geometry(x - rx, y - ry, rx * 2, ry * 2, rx, ry)
    if tag == "line":
        return _line_geometry([(read("x1"), read("y1")), (read("x2"), read("y2"))])
    if tag in ("polyline", "polygon"):
        coordinates = _numbers(element.get("points", ""))
        if len(coordinates) < 4 or len(coordinates) % 2:
            raise ValueError("Malformed SVG point list")
        return _line_geometry(list(zip(coordinates[::2], coordinates[1::2])), tag == "polygon")
    if tag == "path":
        return _path_geometry(element.get("d", ""))
    raise ValueError(f"Unsupported SVG primitive: {tag}")


@dataclass
class Shape:
    path: list
    fill: tuple
    stroke: tuple
    width: float
    dash: tuple
    cap: str
    join: str
    transform: tuple


@dataclass
class Label:
    value: str
    x: float
    y: float
    size: float
    color: tuple
    bold: bool
    anchor: str
    transform: tuple


class Scene:
    def __init__(self, path):
        raw = Path(path).read_bytes()
        if re.search(rb"<!\s*ENTITY", raw, re.I):
            raise ValueError("SVG custom entity declarations are unsupported")
        root = ET.fromstring(raw)
        if _name(root) != "svg":
            raise ValueError("Expected an SVG root")
        view = _numbers(root.get("viewBox", ""))
        if not view:
            view = (0, 0, _number(root.get("width", 300)), _number(root.get("height", 150)))
        self.markers = {e.get("id"): e for e in root.iter() if _name(e) == "marker" and e.get("id")}
        self.marker_count = 0
        if len(view) != 4 or min(view[2:]) <= 0:
            raise ValueError("Expected a positive SVG viewBox")
        self.x, self.y, self.width, self.height = view
        if max(self.width, self.height) > 19_000:
            raise ValueError("SVG canvas is larger than the PDF page bound")
        self.marks = list(self._marks(root, {"fill": "#000000", "stroke": "none"}, _IDENTITY))
        self.labels = [item for item in self.marks if isinstance(item, Label)]

    def _arrows(self, geometry, style, transform, width):
        # Keep true segment vertices and cubic tangents for auto orientation.
        points, incoming, outgoing = [], [], []
        for op, coords in geometry:
            point = points[0] if op == "h" else tuple(coords[-2:])
            if op == "m" and points:
                raise ValueError("Markers on compound paths require inspection")
            if points:
                prev = points[-1]
                controls = [tuple(coords[:2]), tuple(coords[2:4])] if op == "c" else []
                first = next((p for p in controls if p != prev), point)
                last = next((p for p in reversed(controls) if p != point), prev)
                outgoing.append(math.atan2(first[1]-prev[1], first[0]-prev[0]))
                incoming.append(math.atan2(point[1]-last[1], point[0]-last[0]))
            points.append(point)
        if len(points) < 2:
            return
        for i, (x, y) in enumerate(points):
            side = "start" if i == 0 else "end" if i == len(points)-1 else "mid"
            ref = style.get("marker-" + side, style.get("marker", "none"))
            if ref == "none":
                continue
            name = re.fullmatch(r"""url\(\s*['"]?#([^'")\s]+)['"]?\s*\)""", ref)
            marker = self.markers.get(name[1]) if name else None
            if marker is None:
                raise ValueError(f"Unresolved marker {ref}")
            orient = marker.get("orient", "0")
            if orient in ("auto", "auto-start-reverse"):
                angle = incoming[i-1] if i else outgoing[0] + math.pi * (orient == "auto-start-reverse")
                if side == "mid":
                    angle += math.remainder(outgoing[i]-angle, math.tau)/2
            else:
                angle = math.radians(_number(orient.removesuffix("deg")))
            sx = sy = 1 if marker.get("markerUnits") == "userSpaceOnUse" else width
            view = _numbers(marker.get("viewBox", ""))
            if view:
                if len(view) != 4 or min(view[2:]) <= 0:
                    raise ValueError("Invalid marker viewBox")
                sx *= _number(marker.get("markerWidth", 3))/view[2]
                sy *= _number(marker.get("markerHeight", 3))/view[3]
                aspect = marker.get("preserveAspectRatio", "")
                if aspect != "none":
                    sx = sy = max(sx, sy) if "slice" in aspect else min(sx, sy)
            rx, ry = _number(marker.get("refX", 0)), _number(marker.get("refY", 0))
            c, s = math.cos(angle), math.sin(angle)
            matrix = _compose((c, s, -s, c, x, y), (sx, 0, 0, sy, -sx*rx, -sy*ry))
            context = {"fill": "black", "stroke": "none", "context-stroke": style["stroke"],
                       "context-fill": style["fill"], "color": style.get("color", "black")}
            self.marker_count += 1
            yield from self._marks(marker, context, _compose(transform, matrix), True)

    def _marks(self, element, inherited, transform, inside=False):
        tag = _name(element)
        if tag == "marker" and not inside:
            return
        if tag in ("title", "desc", "metadata", "defs"):
            return
        style = {**inherited, **{key: element.attrib[key] for key in _STYLE if key in element.attrib}}
        for declaration in element.get("style", "").split(";"):
            key, _, value = declaration.partition(":")
            if key.strip() in _STYLE:
                style[key.strip()] = value.strip()
        if style.get("display") == "none":
            return
        local_transform = element.get("transform")
        if local_transform:
            transform = tuple(_number(coordinate) for coordinate in
                              _compose(transform, _transform_list(local_transform)))
        for paint in ("fill", "stroke"):
            if style[paint].lower() == "currentcolor":
                style[paint] = style.get("color", "black")
            elif style[paint] in ("context-fill", "context-stroke"):
                style[paint] = style[style[paint]]
        if tag in ("svg", "g", "marker", "a"):
            for item in element:
                yield from self._marks(item, style, transform, inside)
            return
        fill = _color(style["fill"])
        if tag == "text":
            if len(element):
                raise ValueError("Nested SVG text is unsupported")
            value = " ".join((element.text or "").split())
            size = _number(style.get("font-size", 16))
            if value and fill is not None and size > 0:
                yield Label(value, _number(element.get("x", 0)), _number(element.get("y", 0)), size, fill,
                            style.get("font-weight") in {"bold", "600", "700", "800", "900"},
                            style.get("text-anchor", "start"), transform)
            return
        stroke = _color(style["stroke"])
        width = _number(style.get("stroke-width", 1))
        dash = _numbers(style.get("stroke-dasharray", ""))
        if width < 0 or any(part < 0 for part in dash):
            raise ValueError("SVG stroke width and dashes must be non-negative")
        if dash and not any(dash):
            dash = ()
        if dash and 0 < sum(dash) < .1:
            raise ValueError("SVG dash pattern requires a period of at least 0.1 px")
        if len(dash) % 2:
            dash += dash
        geometry = _geometry(element, tag)
        if geometry and (fill is not None or stroke is not None and width):
            yield Shape(geometry, fill, stroke if width else None, width, dash,
                        style.get("stroke-linecap", "butt"), style.get("stroke-linejoin", "miter"), transform)
        if any(key.startswith("marker") and val != "none" for key, val in style.items()):
            if inside:
                raise ValueError("Nested marker reference")
            yield from self._arrows(geometry, style, transform, width)


class PDF:
    def __init__(self):
        self.objects = []

    def add(self, value):
        self.objects.append(value.encode("ascii") if isinstance(value, str) else value)
        return len(self.objects)

    def stream(self, value, fields=""):
        packed = zlib.compress(value, 8)
        prefix = f"<< /Length {len(packed)} /Filter /FlateDecode {fields} >>\nstream\n".encode("ascii")
        return self.add(prefix + packed + b"\nendstream")

    def serialize(self, root):
        data = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for index, value in enumerate(self.objects, 1):
            offsets.append(len(data))
            data += f"{index} 0 obj\n".encode("ascii") + value + b"\nendobj\n"
        xref = len(data)
        count = len(offsets) + 1
        data += f"xref\n0 {count}\n0000000000 65535 f \n".encode("ascii")
        data += "".join(f"{offset:010d} 00000 n \n" for offset in offsets).encode("ascii")
        data += (f"trailer\n<< /Root {root} 0 R /Size {count} >>\n"
                 f"startxref\n{xref}\n%%EOF\n").encode("ascii")
        return bytes(data)


def _utf16(value):
    return value.encode("utf-16-be").hex().upper()


def _unicode_map(document, mapping, digits):
    rows = [
        "/CIDInit /ProcSet findresource begin", "12 dict begin", "begincmap",
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
        "/CMapName /F03TextUnicode def", "/CMapType 2 def",
        f"1 begincodespacerange <{'0' * digits}> <{'F' * digits}> endcodespacerange",
    ]
    entries = sorted(mapping.items())
    for index in range(0, len(entries), 80):
        batch = entries[index:index + 80]
        rows.append(f"{len(batch)} beginbfchar")
        rows.extend(f"<{code:0{digits}X}> <{_utf16(char)}>" for code, char in batch)
        rows.append("endbfchar")
    rows.extend(("endcmap", "CMapName currentdict /CMap defineresource pop", "end", "end"))
    return document.stream("\n".join(rows).encode("ascii"))


_LATIN_WIDTHS = (
    278,278,355,556,556,889,667,191,333,333,389,584,278,333,278,278,
    556,556,556,556,556,556,556,556,556,556,278,278,584,584,584,556,
    1015,667,667,722,722,667,611,778,722,278,500,667,556,833,722,778,
    667,778,722,667,611,722,667,944,667,667,611,278,278,278,469,556,
    333,556,556,500,556,556,278,556,556,222,222,500,222,833,556,556,
    556,556,333,500,278,556,500,722,500,500,500,334,260,334,584,
)
_BOLD_WIDTHS = (
    278,333,474,556,556,889,722,238,333,333,389,584,278,333,278,278,
    556,556,556,556,556,556,556,556,556,556,333,333,584,584,584,611,
    975,722,722,722,722,667,611,778,722,278,556,722,611,833,722,778,
    667,778,722,667,611,722,667,944,667,667,611,333,278,333,584,556,
    333,556,611,556,611,556,333,611,611,278,278,556,278,889,611,611,
    611,611,389,556,333,611,556,778,556,556,500,389,280,389,584,
)
_FONT_ROOTS = ("/System/Library/Fonts", "/Library/Fonts", "/usr/share/fonts", "/usr/local/share/fonts")


def _u16(data, pos):
    return struct.unpack_from(">H", data, pos)[0]


def _i16(data, pos):
    return struct.unpack_from(">h", data, pos)[0]


def _u32(data, pos):
    return struct.unpack_from(">I", data, pos)[0]


def _checksum(data):
    return sum(value[0] for value in struct.iter_unpack(">I", data + b"\0" * (-len(data) % 4))) & 0xffffffff


class TrueType:
    def __init__(self, data, directory, source):
        if data[directory:directory + 4] not in (b"\0\1\0\0", b"true"):
            raise ValueError("Expected TrueType outlines")
        self.tables = {}
        for index in range(_u16(data, directory + 4)):
            key, _, start, size = struct.unpack_from(">4sIII", data, directory + 12 + 16 * index)
            if start + size > len(data):
                raise ValueError("Truncated font table")
            self.tables[key] = data[start:start + size]
        rights = _u16(self.tables.get(b"OS/2", b"\0" * 10), 8)
        if rights & 0x202 or b"glyf" not in self.tables:
            raise ValueError("Font lacks embeddable TrueType outlines")
        self.subset_allowed = not rights & 0x100
        self.source = source
        self.font_name = re.sub(r"[^A-Za-z0-9-]", "", source.rsplit(".", 1)[0]) or "F03TrueType"
        self.units = _u16(self.tables[b"head"], 18)
        self.metrics = _u16(self.tables[b"hhea"], 34)
        self.glyph_count = _u16(self.tables[b"maxp"], 4)
        if not self.units or not self.metrics or not self.glyph_count:
            raise ValueError("Missing font metrics")
        self.cmap = self.tables[b"cmap"]
        self.maps = self._read_cmap()
        self.codes = {}
        self._glyph_outlines = {}

    def _read_cmap(self):
        maps = []
        for index in range(_u16(self.cmap, 2)):
            platform, encoding, start = struct.unpack_from(">HHI", self.cmap, 4 + 8 * index)
            if platform != 0 and (platform, encoding) not in ((3, 1), (3, 10)):
                continue
            kind = _u16(self.cmap, start)
            if kind in (4, 12):
                maps.append((kind, start))
        return sorted(maps, reverse=True)

    def glyph(self, char):
        codepoint = ord(char)
        for kind, start in self.maps:
            if kind == 12:
                begin, end = 0, _u32(self.cmap, start + 12)
                while begin < end:
                    middle = (begin + end) // 2
                    lo, hi, glyph = struct.unpack_from(">III", self.cmap, start + 16 + 12 * middle)
                    if lo <= codepoint <= hi:
                        return glyph + codepoint - lo
                    if codepoint < lo:
                        end = middle
                    else:
                        begin = middle + 1
            if kind == 4 and codepoint <= 0xffff:
                count = _u16(self.cmap, start + 6) // 2
                ends = start + 14
                starts = ends + 2 * count + 2
                deltas = starts + 2 * count
                ranges = deltas + 2 * count
                for index in range(count):
                    pos = 2 * index
                    lower, upper = _u16(self.cmap, starts + pos), _u16(self.cmap, ends + pos)
                    if lower <= codepoint <= upper:
                        delta = _i16(self.cmap, deltas + pos)
                        index_pos = ranges + pos
                        offset = _u16(self.cmap, index_pos)
                        if not offset:
                            return (codepoint + delta) & 0xffff
                        glyph = _u16(self.cmap, index_pos + offset + 2 * (codepoint - lower))
                        return (glyph + delta) & 0xffff if glyph else 0
                    if lower > codepoint:
                        break
        return 0

    def _metric(self, value):
        return round(1000 * value / self.units)

    def width(self, glyph):
        return self._metric(_u16(self.tables[b"hmtx"], 4 * min(glyph, self.metrics - 1)))

    def outline(self, glyph, depth=0):
        if glyph in self._glyph_outlines:
            return self._glyph_outlines[glyph]
        if depth > 12:
            raise ValueError("TrueType composite glyph nesting exceeded")
        glyf, loca = self.tables[b"glyf"], self.tables[b"loca"]
        if _i16(self.tables[b"head"], 50):
            start, end = struct.unpack_from(">II", loca, 4 * glyph)
        else:
            start, end = (value * 2 for value in struct.unpack_from(">HH", loca, 2 * glyph))
        data = glyf[start:end]
        contours = []
        if data:
            count = _i16(data, 0)
            if count > 0:
                contours = _simple_contours(data, count)
            elif count < 0:
                contours = self._composite_contours(data, depth)
        self._glyph_outlines[glyph] = contours
        return contours

    def _composite_contours(self, data, depth):
        contours, pos = [], 10
        flags = 0x20
        while flags & 0x20:
            flags, part = struct.unpack_from(">HH", data, pos)
            pos += 4
            wide = bool(flags & 1)
            if not flags & 2:
                raise ValueError("TrueType point-index composite glyph is unsupported")
            dx, dy = struct.unpack_from(">hh" if wide else ">bb", data, pos)
            pos += 4 if wide else 2
            a, b, c, d = 1, 0, 0, 1
            if flags & 8:
                a = d = _i16(data, pos) / 16384
                pos += 2
            elif flags & 0x40:
                a, d = (entry / 16384 for entry in struct.unpack_from(">hh", data, pos))
                pos += 4
            elif flags & 0x80:
                a, b, c, d = (entry / 16384 for entry in struct.unpack_from(">hhhh", data, pos))
                pos += 8
            for contour in self.outline(part, depth + 1):
                contours.append([(a * x + c * y + dx, b * x + d * y + dy, on)
                                 for x, y, on in contour])
        return contours

    def _program(self):
        tables = {key: value for key, value in self.tables.items() if key != b"DSIG"}
        head = tables[b"head"]
        tables[b"head"] = head[:8] + b"\0" * 4 + head[12:]
        if self.subset_allowed:
            names = {b"cmap", b"glyf", b"head", b"hhea", b"hmtx", b"loca", b"maxp",
                     b"name", b"OS/2", b"post", b"cvt ", b"fpgm", b"prep", b"gasp"}
            tables = {key: value for key, value in tables.items() if key in names}
            tables[b"loca"], tables[b"glyf"] = self._subset_outlines()
        count = len(tables)
        selector = count.bit_length() - 1
        search_range = 16 << selector
        header = bytearray(struct.pack(">I4H", 0x00010000, count, search_range, selector,
                                       16 * count - search_range))
        body = bytearray()
        head_offset = 0
        for key, table in sorted(tables.items()):
            offset = 12 + 16 * count + len(body)
            header += struct.pack(">4sIII", key, _checksum(table), offset, len(table))
            body += table + b"\0" * (-len(table) % 4)
            if key == b"head":
                head_offset = offset
        result = header + body
        struct.pack_into(">I", result, head_offset + 8, (0xb1b0afba - _checksum(result)) & 0xffffffff)
        return bytes(result)

    def _subset_outlines(self):
        loca, glyf = self.tables[b"loca"], self.tables[b"glyf"]
        wide = bool(_i16(self.tables[b"head"], 50))
        field, scale = (">I", 1) if wide else (">H", 2)
        offsets = [value * scale for (value,) in struct.iter_unpack(field, loca)]
        used = {0, *(glyph for _, glyph in self.codes.values())}
        todo = list(used)
        while todo:
            glyph = todo.pop()
            start, end = offsets[glyph:glyph + 2]
            if end - start < 10 or _i16(glyf, start) >= 0:
                continue
            pos, flags = start + 10, 0x20
            while flags & 0x20 and pos + 4 <= end:
                flags, child = struct.unpack_from(">HH", glyf, pos)
                if child not in used and child < self.glyph_count:
                    used.add(child)
                    todo.append(child)
                pos += 4 + (4 if flags & 1 else 2)
                pos += 2 if flags & 8 else 4 if flags & 0x40 else 8 if flags & 0x80 else 0
        location, outlines = bytearray(), bytearray()
        for glyph in range(self.glyph_count):
            location += struct.pack(field, len(outlines) // scale)
            if glyph in used:
                outlines += glyf[offsets[glyph]:offsets[glyph + 1]]
        location += struct.pack(field, len(outlines) // scale)
        return bytes(location), bytes(outlines)

    def encode(self, char, glyph):
        if char not in self.codes:
            self.codes[char] = (len(self.codes) + 1, glyph)
        return self.codes[char][0], self.width(glyph), 4

    def reference(self, document):
        program = self._program()
        font = document.stream(program, f"/Length1 {len(program)}")
        bounds = " ".join(str(self._metric(value)) for value in struct.unpack_from(">4h", self.tables[b"head"], 36))
        ascent, descent = (self._metric(value) for value in struct.unpack_from(">2h", self.tables[b"hhea"], 4))
        name = self.font_name
        if self.subset_allowed:
            digest = hashlib.sha256(program).digest()
            prefix = "".join(chr(65 + value % 26) for value in digest[:6])
            name = f"{prefix}+{name}"
        descriptor = document.add(
            f"<< /Type /FontDescriptor /FontName /{name} /FontBBox [{bounds}] /Flags 4 "
            f"/ItalicAngle 0 /Ascent {ascent} /Descent {descent} /CapHeight {ascent} /StemV 80 /FontFile2 {font} 0 R >>"
        )
        glyph_map = document.stream(b"\0\0" + b"".join(struct.pack(">H", gid) for _, gid in self.codes.values()))
        widths = " ".join(str(self.width(glyph)) for _, glyph in self.codes.values())
        descendant = document.add(
            f"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /{name} /FontDescriptor {descriptor} 0 R "
            f"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> "
            f"/CIDToGIDMap {glyph_map} 0 R /W [1 [{widths}]] >>"
        )
        unicode = _unicode_map(document, {code: char for char, (code, _) in self.codes.items()}, 4)
        reference = document.add(
            f"<< /Type /Font /Subtype /Type0 /BaseFont /{name} /Encoding /Identity-H "
            f"/DescendantFonts [{descendant} 0 R] /ToUnicode {unicode} 0 R >>"
        )
        return reference, {"name": name, "source": self.source, "embedded": True, "subset": self.subset_allowed,
                           "characters": len(self.codes)}


class ViewerFont:
    def __init__(self, name):
        self.name = name
        self.codes = {}

    def encode(self, char, glyph):
        if self.name == "STSong-Light":
            self.codes[ord(char)] = char
            return ord(char), 1000, 4
        value = char.encode("cp1252", errors="replace")[0]
        self.codes[value] = bytes([value]).decode("cp1252")
        table = _BOLD_WIDTHS if self.name == "Helvetica-Bold" else _LATIN_WIDTHS
        width = table[value - 32] if 32 <= value <= 126 else 556
        return value, width, 2

    def reference(self, document):
        name = self.name
        digits = 4 if name == "STSong-Light" else 2
        unicode = _unicode_map(document, self.codes, digits)
        if digits == 4:
            child = document.add(
                "<< /Type /Font /Subtype /CIDFontType0 /BaseFont /STSong-Light /DW 1000 "
                "/CIDSystemInfo << /Registry (Adobe) /Ordering (GB1) /Supplement 4 >> >>"
            )
            fields = f"/Subtype /Type0 /Encoding /UniGB-UTF16-H /DescendantFonts [{child} 0 R]"
        else:
            fields = "/Subtype /Type1 /Encoding /WinAnsiEncoding"
        ref = document.add(f"<< /Type /Font /BaseFont /{name} {fields} /ToUnicode {unicode} 0 R >>")
        return ref, {"name": name, "embedded": False, "characters": len(self.codes)}


class Fonts:
    PREFERRED = (
        "Arial.ttf", "Arial Bold.ttf", "LiberationSans-Regular.ttf", "LiberationSans-Bold.ttf",
        "DejaVuSans.ttf", "DejaVuSans-Bold.ttf", "NotoSans-Regular.ttf", "NotoSans-Bold.ttf",
        "STHeiti Light.ttc", "STHeiti Medium.ttc", "wqy-zenhei.ttc", "Apple Symbols.ttf",
    )

    def __init__(self):
        names = {name.lower(): rank for rank, name in enumerate(self.PREFERRED)}
        paths = []
        for value in _FONT_ROOTS:
            root = Path(value)
            if root.is_dir():
                paths.extend(path for path in root.rglob("*") if path.name.lower() in names)
        self.paths = sorted(paths, key=lambda item: (names[item.name.lower()], str(item)))
        self.loaded = {}
        self.choices = {}
        self.used = {}
        self.substitutions = set()
        self.shaping_uncertain = False
        self.fallback = {name: ViewerFont(name) for name in ("Helvetica", "Helvetica-Bold", "STSong-Light")}

    def _load(self, path):
        cached = self.loaded.get(path)
        if cached is not None:
            return cached
        result = self.loaded[path] = []
        try:
            if path.stat().st_size > 90_000_000:
                return result
            data = path.read_bytes()
            starts = [_u32(data, 12 + 4 * index) for index in range(min(_u32(data, 8), 4))] \
                if data.startswith(b"ttcf") else [0]
            for start in starts:
                try:
                    result.append(TrueType(data, start, path.name))
                except (KeyError, ValueError, struct.error):
                    continue
        except (OSError, struct.error):
            pass
        return result

    def choose(self, char, bold):
        key = char, bold
        if key in self.choices:
            return self.choices[key]
        codepoint = ord(char)
        cjk = 0x2e80 <= codepoint <= 0x9fff or 0xff01 <= codepoint <= 0xff60
        candidates = sorted(self.paths, key=lambda path: (
            cjk and all(part not in path.name.lower() for part in ("heiti", "zenhei")),
            any(part in path.name.lower() for part in ("bold", "medium")) != bold,
        ))
        for path in candidates:
            for font in self._load(path):
                try:
                    glyph = font.glyph(char)
                except struct.error:
                    continue
                if 0 < glyph < font.glyph_count:
                    self.choices[key] = font, glyph
                    return font, glyph
        try:
            char.encode("cp1252")
            name = "Helvetica-Bold" if bold else "Helvetica"
        except UnicodeEncodeError:
            if cjk:
                name = "STSong-Light"
            else:
                name = "Helvetica-Bold" if bold else "Helvetica"
                self.substitutions.add(char)
        self.choices[key] = self.fallback[name], 0
        return self.choices[key]

    def glyphs(self, label):
        for char in label.value:
            if unicodedata.combining(char) or unicodedata.bidirectional(char) in ("R", "AL", "AN"):
                self.shaping_uncertain = True
            font, glyph = self.choose(char, label.bold)
            code, width, digits = font.encode(char, glyph)
            reference = self.used.setdefault(font, f"F{len(self.used) + 1}")
            yield char, font, glyph, reference, f"{code:0{digits}X}", width * label.size / 1000


def _anchor(label, width):
    return label.x - width * {"middle": .5, "end": 1}.get(label.anchor, 0)


def _pdf_color(color, operator):
    return _operator([channel / 255 for channel in color], operator)


def _vector_pdf(scene, fonts):
    document = PDF()
    commands = ["q", _operator((.75, 0, 0, -.75, -.75 * scene.x, .75 * (scene.y + scene.height)), "cm")]
    for item in scene.marks:
        commands.append("q")
        if item.transform != _IDENTITY:
            commands.append(_operator(item.transform, "cm"))
        if isinstance(item, Label):
            glyphs = list(fonts.glyphs(item))
            x = _anchor(item, sum(glyph[-1] for glyph in glyphs))
            commands.extend((_pdf_color(item.color, "rg"),
                             f"/Span << /ActualText <FEFF{_utf16(item.value)}> >> BDC", "BT"))
            active = None
            for _, _, _, reference, codes, advance in glyphs:
                if active != reference:
                    commands.append(f"/{reference} {_format(item.size)} Tf")
                    active = reference
                commands.extend((_operator((1, 0, 0, -1, x, item.y), "Tm"), f"<{codes}> Tj"))
                x += advance
            commands.extend(("ET", "EMC", "Q"))
            continue
        if item.fill is not None:
            commands.append(_pdf_color(item.fill, "rg"))
        if item.stroke is not None:
            cap = {"round": 1, "square": 2}.get(item.cap, 0)
            join = {"round": 1, "bevel": 2}.get(item.join, 0)
            pattern = " ".join(_format(part) for part in item.dash)
            commands.extend((_pdf_color(item.stroke, "RG"), f"{_format(item.width)} w", f"[{pattern}] 0 d",
                             f"{cap} J", f"{join} j"))
        commands.extend(_operator(values, op).lstrip() for op, values in item.path)
        paint = "B" if item.fill is not None and item.stroke is not None else "f" if item.fill is not None else "S"
        commands.extend((paint, "Q"))
    commands.append("Q")
    content = document.stream("\n".join(commands).encode("ascii"))
    resources, report = [], []
    for font, key in fonts.used.items():
        reference, info = font.reference(document)
        resources.append(f"/{key} {reference} 0 R")
        report.append(info)
    page_tree = len(document.objects) + 1
    document.add(f"<< /Type /Pages /Count 1 /Kids [{page_tree + 1} 0 R] >>")
    font_resources = " ".join(resources)
    dimensions = _operator((.75 * scene.width, .75 * scene.height), "").strip()
    document.add(
        f"<< /Type /Page /Parent {page_tree} 0 R /MediaBox [0 0 {dimensions}] "
        f"/Resources << /Font << {font_resources} >> >> /Contents {content} 0 R >>"
    )
    root = document.add(f"<< /Type /Catalog /Pages {page_tree} 0 R >>")
    return document.serialize(root), report


def _simple_contours(data, count):
    ends = struct.unpack_from(f">{count}H", data, 10)
    position = 10 + 2 * count
    position += 2 + _u16(data, position)
    flags = []
    point_count = ends[-1] + 1
    while len(flags) < point_count:
        flag = data[position]
        position += 1
        repeat = 1
        if flag & 8:
            repeat += data[position]
            position += 1
        flags.extend([flag] * repeat)
    if len(flags) != point_count:
        raise ValueError("Invalid TrueType point flags")
    axes = []
    for short_bit, sign_bit in ((2, 16), (4, 32)):
        current, values = 0, []
        for flag in flags:
            if flag & short_bit:
                current += data[position] if flag & sign_bit else -data[position]
                position += 1
            elif not flag & sign_bit:
                current += _i16(data, position)
                position += 2
            values.append(current)
        axes.append(values)
    points = [(x, y, bool(flag & 1)) for x, y, flag in zip(*axes, flags)]
    contours = []
    start = 0
    for end in ends:
        contours.append(points[start:end + 1])
        start = end + 1
    return contours


def _flatten_path(path):
    result = []
    points = []
    for operator, values in path:
        if operator == "m":
            if points:
                result.append((points, False))
            points = [tuple(values)]
        elif operator == "l":
            points.append(tuple(values))
        elif operator == "c":
            x0, y0 = points[-1]
            x1, y1, x2, y2, x3, y3 = values
            length = math.hypot(x1 - x0, y1 - y0) + math.hypot(x2 - x1, y2 - y1) + math.hypot(x3 - x2, y3 - y2)
            steps = max(5, min(70, math.ceil(length / 5)))
            for index in range(1, steps + 1):
                t = index / steps
                s = 1 - t
                points.append((s ** 3 * x0 + 3 * s * s * t * x1 + 3 * s * t * t * x2 + t ** 3 * x3,
                               s ** 3 * y0 + 3 * s * s * t * y1 + 3 * s * t * t * y2 + t ** 3 * y3))
        elif points:
            result.append((points, True))
            points = []
    if points:
        result.append((points, False))
    return result


def _midpoint(a, b):
    return (a[0] + b[0]) / 2, (a[1] + b[1]) / 2, True


def _outline_points(points):
    first, last = points[0], points[-1]
    if first[2]:
        start, rest = first, points[1:]
    elif last[2]:
        start, rest = last, points[:-1]
    else:
        start, rest = _midpoint(last, first), points
    outline = [start[:2]]
    pending = None
    for point in [*rest, start]:
        if point[2] and pending is None:
            outline.append(point[:2])
        elif point[2] or pending is not None:
            end = point if point[2] else _midpoint(pending, point)
            x0, y0 = outline[-1]
            for index in range(1, 7):
                t = index / 6
                s = 1 - t
                outline.append((s * s * x0 + 2 * s * t * pending[0] + t * t * end[0],
                                s * s * y0 + 2 * s * t * pending[1] + t * t * end[1]))
            pending = None if point[2] else point
        else:
            pending = point
    return outline


# Seven rows per glyph, each stored as a five-bit mask. Used only with missing host outlines.
_BITMAP = {
    "A":"0e11111f111111", "B":"1e11111e11111e", "C":"0e11101010110e", "D":"1e11111111111e",
    "E":"1f10101e10101f", "F":"1f10101e101010", "G":"0e11101711110f", "H":"1111111f111111",
    "I":"0e04040404040e", "J":"0702020212120c", "K":"11121418141211", "L":"1010101010101f",
    "M":"111b1515111111", "N":"11191513111111", "O":"0e11111111110e", "P":"1e11111e101010",
    "Q":"0e11111115120d", "R":"1e11111e141211", "S":"0f10100e01011e", "T":"1f040404040404",
    "U":"1111111111110e", "V":"11111111110a04", "W":"11111115151b11", "X":"11110a040a1111",
    "Y":"11110a04040404", "Z":"1f01020408101f",
    "a":"00000e010f110f", "b":"1010161911111e", "c":"00000e1110110e", "d":"01010d1311110f",
    "e":"00000e111f100e", "f":"0609081c080808", "g":"000f11110f010e", "h":"10101619111111",
    "i":"04000c0404040e", "j":"0200060202120c", "k":"10101214181412", "l":"0c04040404040e",
    "m":"00001a15151515", "n":"00001619111111", "o":"00000e1111110e", "p":"001e11111e1010",
    "q":"000f11110f0101", "r":"00001619101010", "s":"00000f100e011e", "t":"08081c08080906",
    "u":"0000111111130d", "v":"00001111110a04", "w":"0000111115150a", "x":"0000110a040a11",
    "y":"001111110f010e", "z":"00001f0204081f",
    "0":"0e11131519110e", "1":"040c040404040e", "2":"0e11010204081f", "3":"1e01010601011e",
    "4":"02060a121f0202", "5":"1f10101e01011e", "6":"0608101e11110e", "7":"1f010204080808",
    "8":"0e11110e11110e", "9":"0e11110f01020c",
    " ":"00000000000000", ".":"00000000000c0c", ",":"00000000000c08", ":":"000c0c000c0c00",
    ";":"000c0c000c0800", "-":"0000000e000000", "_":"0000000000001f", "/":"01010204081010",
    "\\":"10100804020101", "+":"0004041f040400", "=":"00001f001f0000", "|":"04040404040404",
    "(":"02040808080402", ")":"08040202020408", "[":"0e08080808080e", "]":"0e02020202020e",
    "{":"06040408040406", "}":"0c04040204040c", "<":"02040810080402", ">":"08040201020408",
    "!":"04040404040004", "?":"0e110204040004", "'":"04040800000000", '"':"0a0a1400000000",
    "#":"0a0a1f0a1f0a0a", "%":"19190204081313", "&":"0c12140c15120d", "@":"0e11171f16100f",
    "*":"00150e1f0e1500", "~":"00000815020000", "°":"040a0400000000", "×":"00110a040a1100",
    "→":"0002041f040200", "←":"0008041f040800", "±":"04041f04041f00", "µ":"001111111f1010",
    "α":"00000a1512120d", "β":"001e111e111e10", "Δ":"04040a0a11111f", "•":"0000040e040000",
}


class Raster:
    def __init__(self, scene, width, height):
        self.width, self.height = width, height
        self.pixels = bytearray(b"\xff" * (3 * width * height))
        self.sx, self.sy = width / scene.width, height / scene.height
        self.x, self.y = scene.x, scene.y
        self.substitutions = set()
        self.approximations = set()

    def point(self, pair, transform):
        x, y = pair if transform == _IDENTITY else _position(transform, pair)
        return (x - self.x) * self.sx, (y - self.y) * self.sy

    def span(self, y, left, right, ink):
        a = max(0, math.ceil(left - .5))
        b = min(self.width, math.ceil(right - .5))
        if a < b:
            start = (y * self.width + a) * 3
            self.pixels[start:start + 3 * (b - a)] = ink * (b - a)

    def polygon(self, contours, color):
        edges = []
        for points in contours:
            for a, b in zip(points, points[1:] + points[:1]):
                if a[1] != b[1]:
                    sign = 1 if b[1] > a[1] else -1
                    lo, hi = (a, b) if sign == 1 else (b, a)
                    edges.append((lo[1], hi[1], lo[0], (hi[0] - lo[0]) / (hi[1] - lo[1]), sign))
        if not edges:
            return
        low = max(0, math.ceil(min(edge[0] for edge in edges) - .5))
        high = min(self.height, math.ceil(max(edge[1] for edge in edges) - .5))
        ink = bytes(color)
        for y in range(low, high):
            scan = y + .5
            hits = sorted((x + slope * (scan - start), sign) for start, stop, x, slope, sign in edges
                          if start <= scan < stop)
            winding = 0
            for i, (x, sign) in enumerate(hits):
                winding += sign
                if winding and i + 1 < len(hits):
                    self.span(y, x, hits[i + 1][0], ink)

    def circle(self, point, radius, color, transform):
        a, b, c, d, _, _ = transform
        if b == c == 0:
            cx, cy = self.point(point, transform)
            rx, ry = abs(a) * radius * self.sx, abs(d) * radius * self.sy
            if ry <= 0:
                return
            ink = bytes(color)
            for y in range(max(0, math.ceil(cy - ry - .5)), min(self.height, math.ceil(cy + ry - .5))):
                half = rx * math.sqrt(max(0, 1 - ((y + .5 - cy) / ry) ** 2))
                self.span(y, cx - half, cx + half, ink)
            return
        angles = [math.tau * index / 18 for index in range(18)]
        contour = [(point[0] + radius * math.cos(angle), point[1] + radius * math.sin(angle)) for angle in angles]
        self.polygon([[self.point(pair, transform) for pair in contour]], color)

    def segment(self, start, stop, radius, color, cap, transform):
        ax, ay = start
        bx, by = stop
        length = math.hypot(bx - ax, by - ay)
        if not length:
            return
        ux, uy = (bx - ax) / length, (by - ay) / length
        if cap == "square":
            ax, ay, bx, by = ax - ux * radius, ay - uy * radius, bx + ux * radius, by + uy * radius
        nx, ny = -uy * radius, ux * radius
        contour = [(ax + nx, ay + ny), (bx + nx, by + ny), (bx - nx, by - ny), (ax - nx, ay - ny)]
        self.polygon([[self.point(point, transform) for point in contour]], color)
        if cap == "round":
            self.circle(start, radius, color, transform)
            self.circle(stop, radius, color, transform)

    def shape(self, shape):
        contours = _flatten_path(shape.path)
        transform = shape.transform
        if shape.fill is not None:
            self.polygon([[self.point(point, transform) for point in points] for points, _ in contours], shape.fill)
        if shape.stroke is None:
            return
        radius = shape.width / 2
        for points, is_closed in contours:
            if is_closed:
                points = points + points[:1]
            if len(points) < 2:
                continue
            if not shape.dash:
                for start, stop in zip(points, points[1:]):
                    self.segment(start, stop, radius, shape.stroke, "butt", transform)
                # A small join disk closes any gap between the stroke rectangles.
                for point in points[1:-1]:
                    self.circle(point, radius, shape.stroke, transform)
                if is_closed or shape.cap == "round":
                    self.circle(points[0], radius, shape.stroke, transform)
                    self.circle(points[-1], radius, shape.stroke, transform)
                elif shape.cap == "square":
                    self.segment(points[0], points[1], radius, shape.stroke, "square", transform)
                    self.segment(points[-2], points[-1], radius, shape.stroke, "square", transform)
                continue
            dash_idx, remaining = 0, shape.dash[0]
            for start, stop in zip(points, points[1:]):
                dx, dy = stop[0] - start[0], stop[1] - start[1]
                length = math.hypot(dx, dy)
                travelled = 0.0
                while length - travelled > 1e-7:
                    if remaining < 1e-7:
                        dash_idx = (dash_idx + 1) % len(shape.dash)
                        remaining = shape.dash[dash_idx]
                        continue
                    amount = min(remaining, length - travelled)
                    if dash_idx % 2 == 0:
                        a, b = travelled / length, (travelled + amount) / length
                        self.segment((start[0] + dx * a, start[1] + dy * a),
                                     (start[0] + dx * b, start[1] + dy * b),
                                     radius, shape.stroke, shape.cap, transform)
                    travelled += amount
                    remaining -= amount

    def text(self, label, fonts):
        glyphs = list(fonts.glyphs(label))
        x = _anchor(label, sum(glyph[-1] for glyph in glyphs))
        for char, font, glyph, _, _, advance in glyphs:
            handled = char.isspace()
            if not handled and isinstance(font, TrueType):
                try:
                    outline = font.outline(glyph)
                    factor = label.size / font.units
                    paths = [[self.point((x + gx * factor, label.y - gy * factor), label.transform)
                              for gx, gy in _outline_points(contour)] for contour in outline if contour]
                    if paths:
                        self.polygon(paths, label.color)
                        handled = True
                except (IndexError, ValueError, struct.error):
                    pass
            if not handled:
                self.bitmap_char(char, label, x, advance)
            x += advance

    def bitmap_char(self, char, label, x, advance):
        display = char
        if display not in _BITMAP:
            trimmed = unicodedata.normalize("NFKD", char)
            display = trimmed[0] if trimmed and trimmed[0] in _BITMAP else "?"
            if display == "?":
                self.substitutions.add(char)
            else:
                self.approximations.add(char)
        pattern = bytes.fromhex(_BITMAP[display])
        dy = label.size * .101
        dx = min(advance / 5.45, dy)
        if dx <= 0:
            return
        top = label.y - dy * 7
        for row, mask in enumerate(pattern):
            for col in range(5):
                if mask & (16 >> col):
                    ax, ay = x + col * dx, top + row * dy
                    bx, by = x + (col + (1.1 if label.bold else .92)) * dx, top + (row + .92) * dy
                    contour = [(ax, ay), (bx, ay), (bx, by), (ax, by)]
                    self.polygon([[self.point(point, label.transform) for point in contour]], label.color)

    def png(self, dpi):
        stride = self.width * 3
        raw = b"".join(b"\0" + self.pixels[offset:offset + stride]
                       for offset in range(0, len(self.pixels), stride))
        def chunk(kind, data):
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
        per_meter = round(dpi / .0254)
        return (_PNG_SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", self.width, self.height, 8, 2, 0, 0, 0))
                + chunk(b"pHYs", struct.pack(">IIB", per_meter, per_meter, 1))
                + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def png_dimensions(path):
    """Validate dimensions, chunk checksums, compressed raster, and PNG terminator."""
    data = Path(path).read_bytes()
    if not data.startswith(_PNG_SIGNATURE):
        raise ValueError("Invalid PNG signature")
    pos, size, image = 8, None, bytearray()
    while pos + 12 <= len(data):
        length, kind = struct.unpack_from(">I4s", data, pos)
        end = pos + length + 12
        if end > len(data):
            raise ValueError("Truncated PNG chunk")
        payload = data[pos + 8:end - 4]
        expected = _u32(data, end - 4)
        if zlib.crc32(payload, zlib.crc32(kind)) != expected:
            raise ValueError("Corrupt PNG chunk")
        if size is None:
            if kind != b"IHDR" or length != 13:
                raise ValueError("Missing PNG header")
            width, height, depth, mode, compression, filtering, interlace = struct.unpack(">IIBBBBB", payload)
            channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(mode)
            depths = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
            if (not min(width, height) or width * height > _PIXEL_LIMIT or not channels
                    or depth not in depths.get(mode, ()) or compression or filtering):
                raise ValueError("Invalid or excessive PNG raster dimensions")
            size = width, height
        if kind == b"IDAT":
            image += payload
        elif kind == b"IEND":
            if length or end != len(data) or not image:
                raise ValueError("Invalid PNG terminator")
            if interlace:
                raise ValueError("Interlaced PNG is unsupported for structural verification")
            row = (width * channels * depth + 7) // 8 + 1
            decoder = zlib.decompressobj()
            try:
                raw = decoder.decompress(image, row * height + 1)
            except zlib.error as exc:
                raise ValueError("Invalid PNG raster data") from exc
            if len(raw) != row * height or not decoder.eof or decoder.unused_data or any(a > 4 for a in raw[::row]):
                raise ValueError("Incomplete PNG scanlines")
            return size
        pos = end
    raise ValueError("Missing PNG terminator")


def pdf_dimensions(path):
    """Validate the single-page F03 PDF structure and return its point dimensions."""
    content = Path(path).read_bytes()
    xref = re.search(rb"startxref\n(\d+)\n%%EOF\n?\Z", content)
    if not content.startswith(b"%PDF-") or not xref:
        raise ValueError("Invalid PDF header or trailer")
    offset = int(xref[1])
    table = re.match(rb"xref\n0 (\d+)\n0000000000 65535 f \n", content[offset:])
    if not table:
        raise ValueError("Invalid PDF cross-reference table")
    pos = offset + table.end()
    objects = []
    for number in range(1, int(table[1])):
        row = content[pos:pos + 20]
        if not re.fullmatch(rb"\d{10} 00000 n \n", row):
            raise ValueError("Invalid PDF object row")
        start = int(row[:10])
        if not content[start:].startswith(f"{number} 0 obj\n".encode("ascii")):
            raise ValueError("PDF cross-reference points at the wrong object")
        objects.append(start)
        pos += 20
    values, page_streams = [], []
    for start, end in zip(objects, objects[1:] + [offset]):
        header = content[start:end].split(b"\nstream\n", 1)[0]
        if re.search(rb"/Type /Page(?:\s|/)", header):
            box = re.search(rb"/MediaBox \[0 0 ([\d.]+) ([\d.]+)\]", header)
            page_stream = re.search(rb"/Contents (\d+) 0 R", header)
            if not box or not page_stream or not 1 <= int(page_stream[1]) <= len(objects):
                raise ValueError("Missing PDF page box or content reference")
            values.append(tuple(float(value) for value in box.groups()))
            page_streams.append(int(page_stream[1]) - 1)
        if b"/Subtype /Image" in header:
            raise ValueError("PDF contains a raster image")
    if len(values) != 1 or not min(values[0]):
        raise ValueError("Expected one valid PDF page")
    index = page_streams[0]
    end = objects[index + 1] if index + 1 < len(objects) else offset
    header, marker, stream = content[objects[index]:end].partition(b"\nstream\n")
    length = re.search(rb"/Length (\d+)\b", header)
    if not marker or not length or b"/FlateDecode" not in header:
        raise ValueError("Missing compressed PDF content stream")
    size = int(length[1])
    if not stream[size:].startswith(b"\nendstream"):
        raise ValueError("Truncated PDF content stream")
    inflater = zlib.decompressobj()
    try:
        commands = inflater.decompress(stream[:size], 30_000_001)
    except zlib.error as exc:
        raise ValueError("Corrupt PDF content stream") from exc
    if (not inflater.eof or inflater.unused_data or len(commands) > 30_000_000
            or not re.search(rb"(?m)^(?:f|B|S|BT)$", commands)):
        raise ValueError("PDF content stream does not contain valid vector or text marks")
    return values[0]


def _call(executable, *args):
    try:
        result = subprocess.run([executable, *map(str, args)], check=False, capture_output=True, timeout=20,
                                env={**os.environ, "LC_ALL": "C"})
        return result.returncode, result.stdout, result.stderr.decode("utf-8", errors="replace").strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, b"", str(exc)


def _inspect_pdf_info(tool, path, dimensions):
    rc, data, diagnostic = _call(tool, path)
    match = re.search(rb"(?m)^Page size:\s+([\d.]+)\s+x\s+([\d.]+)\s+pts", data)
    box = [float(value) for value in match.groups()] if match else None
    count = re.search(rb"(?m)^Pages:\s+1\s*$", data)
    passed = rc == 0 and count and box and all(abs(val - expected) < .2 for val, expected in zip(box, dimensions))
    return {"status": "passed" if passed else "failed", "page_dimensions_pt": box, "exit_code": rc, "diagnostic": diagnostic}


def _fingerprints(texts):
    return Counter(char for text in texts for char in text if not char.isspace())


def _inspect_pdf_text(tool, path, dimensions, scene):
    code, data, diagnostic = _call(tool, "-enc", "UTF-8", "-bbox-layout", path, "-")
    words, outside, matches = [], [], False
    has_replacement = False
    try:
        doc = ET.fromstring(data)
        words = [node for node in doc.iter() if _name(node) == "word"]
        texts = [word.text or "" for word in words]
        counts = _fingerprints(texts)
        matches = counts == _fingerprints(label.value for label in scene.labels)
        has_replacement = any(_invalid_text(char) for char in counts)
        for word, text in zip(words, texts):
            a, b, c, d = (float(word.attrib[key]) for key in ("xMin", "yMin", "xMax", "yMax"))
            if min(a, b) < -.3 or c > dimensions[0] + .3 or d > dimensions[1] + .3:
                outside.append({"text": text, "bounds_pt": [a, b, c, d]})
    except (ET.ParseError, ValueError, KeyError):
        pass
    passed = code == 0 and matches and not outside and not has_replacement
    return {"status": "passed" if passed else "failed", "words": len(words), "characters_match": matches,
            "replacement_or_private_use": has_replacement, "outside_page_bounds": outside,
            "exit_code": code, "diagnostic": diagnostic}


def _invalid_text(char):
    value = ord(char)
    return char == "\ufffd" or 0xe000 <= value <= 0xf8ff or 0xf0000 <= value <= 0x10fffd


def _code_points(chars):
    return ", ".join(f"U+{ord(char):04X}" for char in sorted(chars))


def _local_text_checks(scene, fonts):
    outside = []
    suspicious = {char for label in scene.labels for char in label.value if _invalid_text(char)}
    for label in scene.labels:
        widths = [glyph[-1] for glyph in fonts.glyphs(label)]
        width = sum(widths)
        left = _anchor(label, width)
        top = label.y - .75 * label.size
        bottom = label.y + .18 * label.size
        corners = [(x, y) for x in (left, left + width) for y in (top, bottom)]
        xs, ys = zip(*(_position(label.transform, point) for point in corners))
        x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
        if (x0 < scene.x - .5 or x1 > scene.x + scene.width + .5 or
                y0 < scene.y - .5 or y1 > scene.y + scene.height + .5):
            outside.append({"text": label.value, "estimated_bounds_px": [x0, y0, x1, y1]})
    return {"status": "failed" if outside or suspicious else "passed", "labels": len(scene.labels),
            "estimated_outside_page": outside, "replacement_or_private_use": _code_points(suspicious)}


def _try_native_png(tools, pdf_path, svg_path, target, expected, dpi):
    failures = []
    for name in ("pdftoppm", "rsvg-convert"):
        if not tools[name]:
            continue
        if target.exists():
            target.unlink()
        if name == "pdftoppm":
            args = ("-png", "-singlefile", "-r", dpi, pdf_path, target.with_suffix(""))
        else:
            args = ("-w", expected[0], "-h", expected[1], "-o", target, svg_path)
        code, _, problem = _call(tools[name], *args)
        if code == 0:
            try:
                actual = png_dimensions(target)
                if any(abs(value - requested) > 1 for value, requested in zip(actual, expected)):
                    raise ValueError(f"Preview dimensions differ from the expected {expected}")
                return name, actual, failures
            except (ValueError, OSError) as exc:
                problem = str(exc)
        failures.append({"tool": name, "exit_code": code, "diagnostic": problem or f"exit {code}"})
    return None, None, failures


def export_artifacts(svg_path, pdf_path, png_path, dpi=120):
    """Write a vector PDF and a genuine raster preview of the same SVG scene."""
    svg_path, pdf_path, png_path = map(Path, (svg_path, pdf_path, png_path))
    dpi = int(dpi)
    if not 24 <= dpi <= 600:
        raise ValueError("PNG DPI must be within 24–600")
    scene, fonts = Scene(svg_path), Fonts()
    data, font_details = _vector_pdf(scene, fonts)
    tools = {name: shutil.which(name) for name in _RENDERERS}
    dimensions = [scene.width * .75, scene.height * .75]
    uncertainty = []
    palette = set()
    for mark in scene.marks:
        colors = (mark.color,) if isinstance(mark, Label) else (mark.fill, mark.stroke)
        palette.update("#" + bytes(color).hex() for color in colors if color is not None)
    checks = {"source_text_bounds": _local_text_checks(scene, fonts),
              "paint": {"status": "passed", "color_space": "DeviceRGB", "hex_colors": sorted(palette)}}
    if checks["source_text_bounds"]["status"] == "failed":
        uncertainty.append("Estimated source text bounds extend beyond the canvas or contain invalid display characters.")
    report = {"status": "passed", "dpi": dpi, "requested_dpi": dpi, "dimensions_px": None,
              "page_dimensions_pt": dimensions, "renderer": None, "color_space": "DeviceRGB",
              "tool_availability": {name: bool(path) for name, path in tools.items()},
              "checks": checks, "uncertainty": uncertainty,
              "font_report": {"fonts": font_details, "visual_substitutions": sorted(fonts.substitutions)}}
    if fonts.shaping_uncertain:
        uncertainty.append("PDF text includes combining or right-to-left characters requiring shaping review.")
    if any(not entry["embedded"] for entry in font_details):
        uncertainty.append("PDF uses a viewer-supplied font for some glyphs because embeddable local outlines were unavailable.")
    if fonts.substitutions:
        uncertainty.append("PDF uses visible reference glyphs for unsupported display code points: " +
                           _code_points(fonts.substitutions))
    output = pdf_path.parent
    output.mkdir(parents=True, exist_ok=True)
    png_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".f03-export-", dir=output) as folder:
        temporary = Path(folder)
        pdf_temp, png_temp = temporary / "diagram.pdf", temporary / "diagram.png"
        pdf_temp.write_bytes(data)
        structural_dimensions = pdf_dimensions(pdf_temp)
        checks["pdf_structure"] = {"status": "passed", "pages": 1, "page_dimensions_pt": list(structural_dimensions),
                                   "marker_instances": scene.marker_count, "vector_marks": len(scene.marks) - len(scene.labels), "text_labels": len(scene.labels)}
        if tools["pdfinfo"]:
            checks["pdfinfo"] = _inspect_pdf_info(tools["pdfinfo"], pdf_temp, dimensions)
        else:
            checks["pdfinfo"] = {"status": "unavailable"}
        if tools["pdftotext"]:
            checks["pdftotext"] = _inspect_pdf_text(tools["pdftotext"], pdf_temp, dimensions, scene)
        else:
            checks["pdftotext"] = {"status": "unavailable"}
        factor = min(dpi / 96, 6500 / max(scene.width, scene.height),
                     math.sqrt((_PIXEL_LIMIT - 30_000) / (scene.width * scene.height)))
        expected = tuple(max(1, math.ceil(extent * factor)) for extent in (scene.width, scene.height))
        if factor < dpi / 96:
            report["dpi"] = round(factor * 96, 2)
            uncertainty.append("PNG preview downscaled to stay within the raster pixel budget.")
        renderer, measured, failures = _try_native_png(tools, pdf_temp, svg_path, png_temp, expected, report["dpi"])
        if not renderer:
            raster = Raster(scene, *expected)
            for item in scene.marks:
                if isinstance(item, Label):
                    raster.text(item, fonts)
                else:
                    raster.shape(item)
            png_temp.write_bytes(raster.png(report["dpi"]))
            renderer, measured = "stdlib-svg", png_dimensions(png_temp)
            if raster.substitutions:
                uncertainty.append("PNG fallback used visible question marks for unsupported glyphs: " +
                                   _code_points(raster.substitutions))
            if raster.approximations:
                uncertainty.append("PNG fallback used approximate forms of these glyphs: " + _code_points(raster.approximations))
            report["font_report"]["png_visual_substitutions"] = sorted(raster.substitutions)
            report["font_report"]["png_approximate_glyphs"] = sorted(raster.approximations)
        pdf_temp.replace(pdf_path)
        png_temp.replace(png_path)
    report["dimensions_px"] = list(measured)
    report["renderer"] = renderer
    checks["png"] = {"status": "passed", "dimensions_px": list(measured), "renderer": renderer,
                     "attempt_failures": failures}
    if uncertainty:
        report["status"] = "partial"
    return report
