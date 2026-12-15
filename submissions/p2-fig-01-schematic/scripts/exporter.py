"""Vector PDF for the schematic SVG vocabulary, with optional raster inspection."""

from __future__ import annotations

from collections import Counter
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

from raster import compose, IDENTITY, _transform
from material import NAMED_COLORS
from contract import parse_xml_bytes


NUMBER = r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?"
FONT_ROOTS = (
    Path("/System/Library/Fonts"), Path("/Library/Fonts"),
    Path("/usr/share/fonts"), Path("/usr/local/share/fonts"),
)
SKIP_ELEMENTS = {"defs", "title", "desc", "metadata"}
STYLE_KEYS = (
    "fill", "stroke", "stroke-width", "stroke-dasharray", "stroke-linecap",
    "stroke-linejoin", "marker-start", "marker-end", "visibility", "font-size", "font-weight", "text-anchor", "display",
)


def _number(value):
    result = float(value.removesuffix("px") if isinstance(value, str) else value)
    if not math.isfinite(result) or abs(result) > 1e7:
        raise ValueError(f"Invalid SVG number {value!r}")
    return result


def _fmt(value):
    return f"{_number(value):.6f}".rstrip("0").rstrip(".") or "0"


def _nums(value):
    return [_number(number) for number in re.findall(NUMBER, value)]


def _tag(element):
    return element.tag.rsplit("}", 1)[-1]


def _fingerprint(path):
    digest = hashlib.sha256()
    count = 0
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            count += len(chunk)
            digest.update(chunk)
    return {"sha256": digest.hexdigest(), "bytes": count}


class PDF:
    def __init__(self):
        self.objects = []

    def add(self, value=b""):
        self.objects.append(value)
        return len(self.objects)

    def set(self, reference, value):
        self.objects[reference - 1] = value

    def stream(self, data, fields=""):
        compressed = zlib.compress(data, 8)
        header = f"<< /Length {len(compressed)} /Filter /FlateDecode {fields} >>\nstream\n"
        return self.add(header.encode("ascii") + compressed + b"\nendstream")

    def serialize(self, root):
        buffer = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
        offsets = [0]
        for index, value in enumerate(self.objects, 1):
            offsets.append(len(buffer))
            buffer.extend(f"{index} 0 obj\n".encode("ascii"))
            buffer.extend(value.encode("ascii") if isinstance(value, str) else value)
            buffer.extend(b"\nendobj\n")
        xref = len(buffer)
        buffer.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("ascii"))
        for offset in offsets[1:]:
            buffer.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
        buffer.extend(
            f"trailer\n<< /Size {len(offsets)} /Root {root} 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n".encode("ascii")
        )
        return buffer


def _cmap(pdf, mapping, width=4):
    data = [
        "/CIDInit /ProcSet findresource begin",
        "12 dict begin begincmap",
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
        "/CMapName /SchematicUnicode def /CMapType 2 def",
        f"1 begincodespacerange <{'0' * width}> <{'F' * width}> endcodespacerange",
    ]
    entries = sorted(mapping.items())
    for offset in range(0, len(entries), 100):
        batch = entries[offset:offset + 100]
        data.append(f"{len(batch)} beginbfchar")
        for key, char in batch:
            data.append(f"<{key:0{width}X}> <{char.encode('utf-16-be').hex().upper()}>")
        data.append("endbfchar")
    data.extend(("endcmap", "CMapName currentdict /CMap defineresource pop", "end end"))
    return pdf.stream("\n".join(data).encode("ascii"))


def _u16(data, offset):
    return struct.unpack_from(">H", data, offset)[0]


def _s16(data, offset):
    return struct.unpack_from(">h", data, offset)[0]


def _u32(data, offset):
    return struct.unpack_from(">I", data, offset)[0]


def _checksum(data):
    padded = data + b"\0" * (-len(data) % 4)
    return sum(entry[0] for entry in struct.iter_unpack(">I", padded)) & 0xFFFFFFFF


class TrueType:
    """Read embedding rights, Unicode coverage, and metrics from a TrueType face."""

    def __init__(self, path, data, offset):
        if data[offset:offset + 4] not in (b"\0\1\0\0", b"true"):
            raise ValueError("Not a TrueType outline font")
        self.path = path
        self.tables = {}
        for index in range(_u16(data, offset + 4)):
            tag, _, start, length = struct.unpack_from(">4sIII", data, offset + 12 + index * 16)
            if start + length > len(data):
                raise ValueError("Truncated font table")
            self.tables[tag] = data[start:start + length]
        rights = _u16(self.tables.get(b"OS/2", b"\0" * 10), 8)
        if rights & 0x202:
            raise ValueError("Font does not allow outline embedding")
        self.full_embed = bool(rights & 0x100)
        self.units = _u16(self.tables[b"head"], 18)
        self.count = _u16(self.tables[b"maxp"], 4)
        self.metrics = _u16(self.tables[b"hhea"], 34)
        if not self.units or not self.metrics or b"glyf" not in self.tables:
            raise ValueError("Invalid TrueType metrics")
        self.bbox = [_s16(self.tables[b"head"], index) for index in (36, 38, 40, 42)]
        self.ascent = _s16(self.tables[b"hhea"], 4)
        self.descent = _s16(self.tables[b"hhea"], 6)
        self.name = self._name()
        self.unicode_maps = self._unicode_maps()
        self.cids = {}
        self.outline_bounds = {}

    def _name(self):
        names = self.tables.get(b"name", b"")
        if names:
            for index in range(_u16(names, 2)):
                plat, _, _, kind, length, rel = struct.unpack_from(">6H", names, 6 + index * 12)
                if kind == 6:
                    pos = _u16(names, 4) + rel
                    decoded = names[pos:pos + length].decode("utf-16-be" if plat in (0, 3) else "ascii",
                                                             errors="ignore")
                    safe = re.sub(r"[^A-Za-z0-9_-]", "", decoded)
                    if safe:
                        return safe
        return "SchematicTrueType"

    def _unicode_maps(self):
        maps = []
        data = self.tables[b"cmap"]
        for index in range(_u16(data, 2)):
            platform, encoding, offset = struct.unpack_from(">HHI", data, 4 + 8 * index)
            if platform != 0 and (platform, encoding) not in {(3, 1), (3, 10)}:
                continue
            kind = _u16(data, offset)
            if kind == 12:
                ranges = tuple(struct.unpack_from(">III", data, offset + 16 + run * 12)
                               for run in range(_u32(data, offset + 12)))
                maps.append((kind, ranges))
            elif kind == 4:
                maps.append((kind, offset))
        return sorted(maps, reverse=True)

    def glyph(self, char):
        point = ord(char)
        for kind, lookup in self.unicode_maps:
            if kind == 12:
                lo, hi = 0, len(lookup)
                while lo < hi:
                    mid = (lo + hi) // 2
                    start, end, glyph = lookup[mid]
                    if start <= point <= end:
                        return glyph + point - start
                    if point > end:
                        lo = mid + 1
                    else:
                        hi = mid
            elif point < 65536:
                data = self.tables[b"cmap"]
                count = _u16(data, lookup + 6) // 2
                ends = lookup + 14
                starts = ends + count * 2 + 2
                deltas = starts + count * 2
                ranges = deltas + count * 2
                lo, hi = 0, count
                while lo < hi:
                    mid = (lo + hi) // 2
                    if _u16(data, ends + 2 * mid) < point:
                        lo = mid + 1
                    else:
                        hi = mid
                if lo == count or point < _u16(data, starts + 2 * lo):
                    continue
                delta = _u16(data, deltas + 2 * lo)
                address = ranges + 2 * lo
                relative = _u16(data, address)
                if not relative:
                    return (point + delta) & 0xFFFF
                gid = _u16(data, address + relative + 2 * (point - _u16(data, starts + 2 * lo)))
                if gid:
                    return (gid + delta) & 0xFFFF
        return 0

    def metric(self, value):
        return round(1000 * value / self.units)

    def width(self, glyph):
        return self.metric(_u16(self.tables[b"hmtx"], 4 * min(glyph, self.metrics - 1)))

    def bounds(self, glyph):
        if glyph not in self.outline_bounds:
            loca = self.tables[b"loca"]
            if _s16(self.tables[b"head"], 50):
                start, end = struct.unpack_from(">II", loca, 4 * glyph)
            else:
                left, right = struct.unpack_from(">HH", loca, 2 * glyph)
                start, end = 2 * left, 2 * right
            if start == end:
                self.outline_bounds[glyph] = None
            else:
                bounds = struct.unpack_from(">4h", self.tables[b"glyf"], start + 2)
                self.outline_bounds[glyph] = tuple(self.metric(value) for value in bounds)
        return self.outline_bounds[glyph]

    def encode(self, char, glyph):
        if char not in self.cids:
            self.cids[char] = (len(self.cids) + 1, glyph)
        return self.cids[char][0]

    def _glyph_subset(self):
        head = self.tables[b"head"]
        glyf = self.tables[b"glyf"]
        loca = self.tables[b"loca"]
        long_format = bool(_s16(head, 50))
        offsets = [entry[0] * (1 if long_format else 2)
                   for entry in struct.iter_unpack(">I" if long_format else ">H", loca)]
        used = {0, *(glyph for _, glyph in self.cids.values())}
        pending = list(used)
        while pending:
            glyph = pending.pop()
            start, end = offsets[glyph:glyph + 2]
            if end - start < 10 or _s16(glyf, start) >= 0:
                continue
            cursor = start + 10
            while cursor + 4 <= end:
                flags, component = struct.unpack_from(">HH", glyf, cursor)
                if component not in used:
                    used.add(component)
                    pending.append(component)
                if not flags & 0x20:
                    break
                cursor += 4 + (4 if flags & 1 else 2)
                cursor += 2 if flags & 8 else 4 if flags & 0x40 else 8 if flags & 0x80 else 0
        subset = bytearray()
        new_offsets = []
        for glyph in range(self.count):
            new_offsets.append(len(subset))
            if glyph in used:
                subset.extend(glyf[offsets[glyph]:offsets[glyph + 1]])
        new_offsets.append(len(subset))
        return bytes(subset), b"".join(
            struct.pack(">I" if long_format else ">H", offset if long_format else offset // 2)
            for offset in new_offsets
        )

    def font_file(self):
        tables = self.tables.copy()
        if not self.full_embed:
            # Preserve glyph indices and metrics while retaining only the used outline programs.
            tables = {tag: value for tag, value in tables.items() if tag in {
                b"head", b"hhea", b"maxp", b"hmtx", b"loca", b"glyf", b"cmap",
                b"name", b"OS/2", b"post", b"cvt ", b"fpgm", b"prep", b"gasp",
            }}
            tables[b"glyf"], tables[b"loca"] = self._glyph_subset()
        tables.pop(b"DSIG", None)
        tables[b"head"] = tables[b"head"][:8] + b"\0" * 4 + tables[b"head"][12:]
        count = len(tables)
        selector = count.bit_length() - 1
        search = (1 << selector) * 16
        header = bytearray(struct.pack(">I4H", 0x00010000, count, search, selector,
                                       16 * count - search))
        body = bytearray()
        head_offset = 0
        for tag, table in sorted(tables.items()):
            offset = 12 + 16 * count + len(body)
            header.extend(struct.pack(">4sIII", tag, _checksum(table), offset, len(table)))
            body.extend(table + b"\0" * (-len(table) % 4))
            if tag == b"head":
                head_offset = offset
        program = header + body
        struct.pack_into(">I", program, head_offset + 8, (0xB1B0AFBA - _checksum(program)) & 0xFFFFFFFF)
        return bytes(program)

    def add_pdf(self, pdf):
        program = self.font_file()
        digest = hashlib.sha256(program).digest()
        prefix = "".join(chr(65 + byte % 26) for byte in digest[:6])
        name = self.name if self.full_embed else f"{prefix}+{self.name}"
        font = pdf.stream(program, f"/Length1 {len(program)}")
        bbox = " ".join(str(self.metric(value)) for value in self.bbox)
        descriptor = pdf.add(
            f"<< /Type /FontDescriptor /FontName /{name} /Flags 4 /FontBBox [{bbox}] "
            f"/ItalicAngle 0 /Ascent {self.metric(self.ascent)} /Descent {self.metric(self.descent)} "
            f"/CapHeight {self.metric(self.ascent)} /StemV 80 /FontFile2 {font} 0 R >>"
        )
        gids = pdf.stream(b"\0\0" + b"".join(struct.pack(">H", glyph) for _, glyph in self.cids.values()))
        widths = " ".join(str(self.width(glyph)) for _, glyph in self.cids.values())
        descendant = pdf.add(
            f"<< /Type /Font /Subtype /CIDFontType2 /BaseFont /{name} "
            f"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> "
            f"/FontDescriptor {descriptor} 0 R /CIDToGIDMap {gids} 0 R /W [1 [{widths}]] >>"
        )
        unicode = _cmap(pdf, {cid: char for char, (cid, _) in self.cids.items()})
        return pdf.add(
            f"<< /Type /Font /Subtype /Type0 /BaseFont /{name} /Encoding /Identity-H "
            f"/DescendantFonts [{descendant} 0 R] /ToUnicode {unicode} 0 R >>"
        ), {"name": self.name, "embedded": True, "subset": not self.full_embed,
             "source": self.path.name, "distinct_characters": len(self.cids)}


LATIN_WIDTHS = (
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278,
    556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556,
    1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778,
    667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556,
    333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556,
    556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584,
)


class FallbackFont:
    def __init__(self, name):
        self.name = name
        self.cids = {}

    def use(self, char):
        if self.name == "Helvetica":
            cid = char.encode("cp1252")[0]
            width = LATIN_WIDTHS[cid - 32] if 32 <= cid <= 126 else 600
        elif self.name == "STSong-Light":
            cid, width = ord(char), 1000
        else:
            if char not in self.cids and len(self.cids) == 255:
                raise ValueError("Too many distinct characters without an available outline font")
            cid, width = self.cids.get(char, len(self.cids) + 1), 600
        self.cids.setdefault(char, cid)
        return cid, width

    def add_pdf(self, pdf):
        info = {"name": self.name, "embedded": False, "distinct_characters": len(self.cids)}
        width = 4 if self.name == "STSong-Light" else 2
        unicode = _cmap(pdf, {cid: char for char, cid in self.cids.items()}, width)
        to_unicode = f"/ToUnicode {unicode} 0 R"
        if self.name == "Helvetica":
            return pdf.add(
                f"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
                f"/Encoding /WinAnsiEncoding {to_unicode} >>"
            ), info
        if self.name == "STSong-Light":
            asian = pdf.add(
                "<< /Type /Font /Subtype /CIDFontType0 /BaseFont /STSong-Light "
                "/CIDSystemInfo << /Registry (Adobe) /Ordering (GB1) /Supplement 4 >> /DW 1000 >>"
            )
            return pdf.add(
                f"<< /Type /Font /Subtype /Type0 /BaseFont /STSong-Light /Encoding /UniGB-UTF16-H "
                f"/DescendantFonts [{asian} 0 R] {to_unicode} >>"
            ), info
        box = pdf.stream(b"600 0 50 -30 550 730 d1 35 w 70 0 460 690 re S")
        last = len(self.cids)
        differences = " ".join(f"/g{index}" for index in range(1, last + 1))
        procedures = " ".join(f"/g{index} {box} 0 R" for index in range(1, last + 1))
        widths = " ".join(["600"] * last)
        return pdf.add(
            f"<< /Type /Font /Subtype /Type3 /Name /MissingOutline /FontBBox [50 -30 550 730] "
            f"/FontMatrix [0.001 0 0 0.001 0 0] /FirstChar 1 /LastChar {last} /Widths [{widths}] "
            f"/Encoding << /Type /Encoding /Differences [1 {differences}] >> "
            f"/CharProcs << {procedures} >> /Resources << >> {to_unicode} >>"
        ), info


class Fonts:
    def __init__(self):
        preferred = (
            "Arial.ttf", "Arial Bold.ttf", "LiberationSans-Regular.ttf", "LiberationSans-Bold.ttf",
            "DejaVuSans.ttf", "DejaVuSans-Bold.ttf", "STHeiti Light.ttc",
            "wqy-zenhei.ttc", "Apple Symbols.ttf", "NotoSans-Regular.ttf",
        )
        available = [path for root in FONT_ROOTS if root.is_dir() for path in root.rglob("*")
                     if path.suffix.lower() in (".ttf", ".ttc") and not path.name.startswith(".")]
        priorities = {name: index for index, name in enumerate(preferred)}
        self.paths = sorted(available, key=lambda path: (priorities.get(path.name, len(preferred)), str(path)))
        self.loaded = {}
        self.used = []
        self.lookup = {}
        self.fallback = {name: FallbackFont(name) for name in ("Helvetica", "STSong-Light", "MissingOutline")}

    def _load(self, path):
        if path not in self.loaded:
            self.loaded[path] = []
            try:
                if path.stat().st_size > 96 * 1024 * 1024:
                    return []
                data = path.read_bytes()
                offsets = [_u32(data, 12 + index * 4) for index in range(_u32(data, 8))] if data[:4] == b"ttcf" else [0]
                for offset in offsets[:8]:
                    try:
                        self.loaded[path].append(TrueType(path, data, offset))
                    except (ValueError, KeyError, struct.error):
                        continue
            except (OSError, struct.error):
                pass
        return self.loaded[path]

    def select(self, char, bold):
        key = (char, bold)
        if key in self.lookup:
            return self.lookup[key]
        is_han = 0x2E80 <= ord(char) <= 0x9FFF or 0xFF01 <= ord(char) <= 0xFF60
        preferred = [
            path for path in self.paths[:32]
            if not is_han or any(part in path.name.lower() for part in ("heiti", "wqy", "cjk", "han"))
        ]
        if bold:
            preferred.sort(key=lambda path: "bold" not in path.name.lower())
        for path in preferred:
            for font in self._load(path):
                try:
                    glyph = font.glyph(char)
                except (IndexError, struct.error):
                    continue
                if 0 < glyph < font.count:
                    self.lookup[key] = (font, glyph)
                    return font, glyph
        try:
            char.encode("cp1252")
            name = "Helvetica"
        except UnicodeEncodeError:
            name = "STSong-Light" if is_han else "MissingOutline"
        result = self.fallback[name], 0
        self.lookup[key] = result
        return result

    def runs(self, text, bold):
        runs = []
        for char in text:
            font, glyph = self.select(char, bold)
            if font not in self.used:
                self.used.append(font)
            if isinstance(font, TrueType):
                cid, width, digits = font.encode(char, glyph), font.width(glyph), 4
                bounds = font.bounds(glyph)
            else:
                cid, width = font.use(char)
                digits = 4 if font.name == "STSong-Light" else 2
                bounds = None if char.isspace() else (0, -220, width, 900)
            name = f"F{self.used.index(font) + 1}"
            if not runs or runs[-1][0] != name:
                runs.append([name, [], 0, None])
            if bounds:
                x0, y0, x1, y1 = bounds
                bounds = (x0 + runs[-1][2], y0, x1 + runs[-1][2], y1)
                earlier = runs[-1][3]
                if earlier:
                    bounds = (min(earlier[0], bounds[0]), min(earlier[1], bounds[1]),
                              max(earlier[2], bounds[2]), max(earlier[3], bounds[3]))
                runs[-1][3] = bounds
            runs[-1][1].append(f"{cid:0{digits}X}")
            runs[-1][2] += width
        return runs


def _paint(value, stroke=False):
    if value == "none":
        return ""
    color = NAMED_COLORS.get(value.lower(), value)
    if value.startswith("rgb("):
        channels = _nums(value)
        if len(channels) == 3:
            color = "#" + "".join(f"{round(max(0,min(255,c))):02x}" for c in channels)
    if re.fullmatch(r"#[\da-fA-F]{3}", color):
        color = "#" + "".join(char * 2 for char in color[1:])
    if not re.fullmatch(r"#[\da-fA-F]{6}", color):
        raise ValueError(f"Unsupported SVG paint {value!r}")
    channels = [_fmt(int(color[index:index + 2], 16) / 255) for index in (1, 3, 5)]
    return f"{' '.join(channels)} {'RG' if stroke else 'rg'}"


def _style(parent, element):
    props = dict(parent)
    props.update({key: element.attrib[key] for key in STYLE_KEYS if key in element.attrib})
    for declaration in element.get("style", "").split(";"):
        if declaration.strip():
            key, _, value = declaration.partition(":")
            if key.strip() in STYLE_KEYS:
                props[key.strip()] = value.strip()
    return props


def _xy(values):
    return " ".join(_fmt(value) for value in values)


def _pt(point, suffix):
    return f"{_xy(point)} {suffix}"


def _path(data):
    tokens = re.findall(NUMBER + r"|[A-Za-z]", data)
    if re.sub(NUMBER + r"|[A-Za-z]|[\s,]", "", data):
        raise ValueError("Unrecognized SVG path token")
    index, command, current, start = 0, "", (0, 0), (0, 0)
    commands, points = [], []
    while index < len(tokens):
        token = tokens[index]
        if token.isalpha():
            command = token
            index += 1
        kind = command.upper()
        if kind == "Z":
            commands.append("h")
            current = start
            points.append(current)
            command = ""
            continue
        count = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "Q": 4}.get(kind)
        if not count or index + count > len(tokens):
            raise ValueError(f"Unsupported or incomplete SVG path command {command!r}")
        values = [_number(token) for token in tokens[index:index + count]]
        index += count
        relative = command.islower()
        x, y = current
        if kind in ("H", "V"):
            values = (values[0] + x * relative, y) if kind == "H" else (x, values[0] + y * relative)
        elif relative:
            values = [value + current[axis % 2] for axis, value in enumerate(values)]
        if kind == "Q":
            cx, cy, end_x, end_y = values
            values = (x + 2 * (cx - x) / 3, y + 2 * (cy - y) / 3,
                      end_x + 2 * (cx - end_x) / 3, end_y + 2 * (cy - end_y) / 3, end_x, end_y)
        current = tuple(values[-2:])
        points.append(current)
        operator = "m" if kind == "M" else "c" if kind in ("C", "Q") else "l"
        commands.append(_pt(values, operator))
        if kind == "M":
            start = current
            command = "l" if relative else "L"
    return commands, points


def _rounded_rect(x, y, width, height, rx, ry):
    rx, ry = min(rx, width / 2), min(ry, height / 2)
    if rx <= 0 or ry <= 0:
        return [_pt((x, y, width, height), "re")]
    right, bottom = x + width, y + height
    dx, dy = rx * (1 - 0.5522847498), ry * (1 - 0.5522847498)
    return [
        _pt((x + rx, y), "m"), _pt((right - rx, y), "l"),
        _pt((right - dx, y, right, y + dy, right, y + ry), "c"),
        _pt((right, bottom - ry), "l"),
        _pt((right, bottom - dy, right - dx, bottom, right - rx, bottom), "c"),
        _pt((x + rx, bottom), "l"),
        _pt((x + dx, bottom, x, bottom - dy, x, bottom - ry), "c"),
        _pt((x, y + ry), "l"),
        _pt((x, y + dy, x + dx, y, x + rx, y), "c"), "h",
    ]


def _shape(element):
    kind = _tag(element)
    get = lambda key, fallback="0": _number(element.get(key, fallback))
    if kind == "rect":
        return _rounded_rect(get("x"), get("y"), get("width"), get("height"),
                             get("rx", element.get("ry", "0")), get("ry", element.get("rx", "0"))), []
    if kind == "path":
        return _path(element.get("d", ""))
    if kind == "line":
        points = [(get("x1"), get("y1")), (get("x2"), get("y2"))]
    elif kind in ("polyline", "polygon"):
        coords = _nums(element.get("points", ""))
        if len(coords) < 4 or len(coords) % 2:
            raise ValueError("Invalid SVG polyline/polygon points")
        points = list(zip(coords[::2], coords[1::2]))
    elif kind in ("ellipse", "circle"):
        x, y = get("cx"), get("cy")
        rx, ry = (get("r"), get("r")) if kind == "circle" else (get("rx"), get("ry"))
        return _rounded_rect(x - rx, y - ry, 2 * rx, 2 * ry, rx, ry), []
    else:
        raise ValueError(f"Unsupported SVG element {kind!r}")
    commands = [_pt(points[0], "m"), *(_pt(point, "l") for point in points[1:])]
    if kind == "polygon":
        commands.append("h")
    return commands, points


def css_length(value, default):
    if value is None:
        return default
    factors = {"%": default/100, "pt": 4/3, "mm": 96/25.4, "cm": 96/2.54, "in": 96, "pc": 16}
    for suffix, factor in factors.items():
        if value.endswith(suffix):
            return _number(value[:-len(suffix)]) * factor
    return _number(value)


def svg_transform(value):
    matrix = IDENTITY
    for op, args in re.findall(r"([a-zA-Z]+)\s*\(([^()]*)\)", value):
        v = _nums(args)
        if op == "matrix" and len(v) == 6:
            part = v
        elif op == "translate" and len(v) in (1, 2):
            part = (1, 0, 0, 1, v[0], v[1] if len(v) == 2 else 0)
        elif op == "scale" and len(v) in (1, 2):
            part = (v[0], 0, 0, v[-1], 0, 0)
        elif op == "rotate" and len(v) in (1, 3):
            a = math.radians(v[0])
            c, s = math.cos(a), math.sin(a)
            x, y = v[1:] if len(v) == 3 else (0, 0)
            part = (c, s, -s, c, x-c*x+s*y, y-s*x-c*y)
        elif op in ("skewX", "skewY") and len(v) == 1:
            k = math.tan(math.radians(v[0]))
            part = (1, k if op == "skewY" else 0, k if op == "skewX" else 0, 1, 0, 0)
        else:
            raise ValueError(f"Unsupported SVG transform {value!r}")
        matrix = compose(matrix, part)
    return matrix


class SVGPage:
    def __init__(self, path):
        self.path = path
        data = path.read_bytes()
        self.root = parse_xml_bytes(data)
        if _tag(self.root) != "svg":
            raise ValueError(f"Expected SVG root in {path.name}")
        self.warnings = set()
        self.viewbox = _nums(self.root.get("viewBox", ""))
        valid = len(self.viewbox) == 4
        self.width = css_length(self.root.get("width"), self.viewbox[2] if valid else 300)
        self.height = css_length(self.root.get("height"), self.viewbox[3] if valid else 150)
        if not valid:
            self.viewbox = [0, 0, self.width, self.height]
        for el in self.root.iter():
            if any(k in el.attrib or k + ":" in el.get("style", "")
                   for k in ("opacity", "fill-opacity", "stroke-opacity", "clip-path", "mask", "filter")):
                self.warnings.add("SVG compositing or clipping needs visual review.")
            if _tag(el) == "rect":
                for attr, scale in zip(("width", "height", "x", "y"), self.viewbox[2:]*2):
                    if el.get(attr, "").endswith("%"):
                        el.set(attr, str(css_length(el.get(attr), scale)))
        if min(self.width, self.height, *self.viewbox[2:]) <= 0 or max(self.width, self.height) > 20000:
            raise ValueError("Unsupported SVG canvas dimensions")
        self.markers = {
            item.attrib["id"]: item for item in self.root.iter()
            if _tag(item) == "marker" and "id" in item.attrib
        }
        self.text = []
        self.errors = []
        self.font_bounds_issues = []
        self.font_bound_count = 0
        self.has_shaping_uncertainty = False
        self.stroke_widths = []

    def _text(self, element, style, fonts, offset):
        if len(element):
            self.warnings.add("Nested SVG text is flattened for export. Check span formatting and placement.")
        text = "".join(element.itertext())
        if "\ufffd" in text:
            self.errors.append("SVG text contains a Unicode replacement character")
        if not text.strip() or style["fill"] == "none":
            return []
        if any(unicodedata.bidirectional(char) in ("R", "AL", "AN") or unicodedata.combining(char)
               for char in text):
            self.has_shaping_uncertainty = True
        self.text.append(text)
        x, y = _number(element.get("x", 0)), _number(element.get("y", 0))
        size = _number(style.get("font-size", "16"))
        bold = style.get("font-weight", "normal") in {"bold", "600", "700", "800", "900"}
        runs = fonts.runs(text, bold)
        width = sum(run[2] for run in runs) * size / 1000
        anchor = style.get("text-anchor")
        x -= width / 2 if anchor == "middle" else width if anchor == "end" else 0
        commands = ["q", _paint(style["fill"]), "BT"]
        for name, encoded, advance, bounds in runs:
            if bounds:
                self.font_bound_count += 1
                x0, y0, x1, y1 = bounds
                corners = [_transform(offset, x+dx*size/1000, y-dy*size/1000)
                           for dx in (x0, x1) for dy in (y0, y1)]
                xs, ys = zip(*corners)
                box = min(xs), min(ys), max(xs), max(ys)
                left, top, width, height = self.viewbox
                if (box[0] < left - .25 or box[1] < top - .25
                        or box[2] > left + width + .25 or box[3] > top + height + .25):
                    self.font_bounds_issues.append({"text": text, "bounds_svg": list(box)})
            commands.extend((f"/{name} {_fmt(size)} Tf", f"1 0 0 -1 {_xy((x, y))} Tm",
                             f"<{''.join(encoded)}> Tj"))
            x += advance * size / 1000
        return commands + ["ET", "Q"]

    def _marker(self, element, side, points, style, fonts):
        reference = style.get("marker-" + side)
        if not reference or reference == "none":
            return []
        match = re.fullmatch(r"url\(#([^()]+)\)", reference)
        if not match or match[1] not in self.markers:
            raise ValueError(f"Unknown SVG marker {reference!r}")
        if len(points) < 2:
            return []
        marker = self.markers[match[1]]
        endpoints = points if side == "start" else list(reversed(points))
        endpoint = endpoints[0]
        adjacent = next((point for point in endpoints[1:] if point != endpoint), endpoint)
        dx = endpoint[0] - adjacent[0]
        dy = endpoint[1] - adjacent[1]
        orientation = marker.get("orient", "0")
        if orientation in ("auto", "auto-start-reverse"):
            angle = math.atan2(dy, dx)
            if side == "start" and orientation == "auto":
                angle += math.pi
        else:
            angle = math.radians(_number(orientation))
        scale = _number(style.get("stroke-width", "1")) if marker.get("markerUnits") != "userSpaceOnUse" else 1
        view = _nums(marker.get("viewBox", ""))
        if len(view) == 4 and min(view[2:]) > 0:
            scale *= min(_number(marker.get("markerWidth", "3")) / view[2],
                         _number(marker.get("markerHeight", "3")) / view[3])
        cosine, sine = scale * math.cos(angle), scale * math.sin(angle)
        rx, ry = _number(marker.get("refX", "0")), _number(marker.get("refY", "0"))
        transform = (cosine, sine, -sine, cosine,
                     endpoint[0] - cosine * rx + sine * ry, endpoint[1] - sine * rx - cosine * ry)
        commands = ["q", _pt(transform, "cm")]
        marker_style = _style({"fill": "black", "stroke": "none"}, marker)
        for child in marker:
            commands.extend(self._element(child, marker_style, fonts))
        return commands + ["Q"]

    def _element(self, element, inherited, fonts, offset=IDENTITY):
        kind = _tag(element)
        if kind in SKIP_ELEMENTS:
            return []
        style = _style(inherited, element)
        if style.get("display") == "none" or style.get("visibility") == "hidden":
            return []
        transform = element.get("transform", "")
        commands = []
        if transform:
            part = svg_transform(transform)
            offset = compose(offset, part)
            commands = ["q", _pt(part, "cm")]
        if kind in ("g", "svg", "a", "switch"):
            for child in element:
                try:
                    commands.extend(self._element(child, style, fonts, offset))
                except ValueError as exc:
                    if self.root.get("data-case-id") is not None:
                        raise
                    self.warnings.add(f"External SVG export omitted {_tag(child)} {child.get('id', '')}: {exc}")
        elif kind == "text":
            commands.extend(self._text(element, style, fonts, offset))
        else:
            shape, points = _shape(element)
            fill, stroke = _paint(style["fill"]), _paint(style["stroke"], True)
            if fill or stroke:
                commands.append("q")
                if fill:
                    commands.append(fill)
                if stroke:
                    width = _number(style.get("stroke-width", "1"))
                    if width < 0:
                        raise ValueError("An SVG stroke width cannot be negative")
                    self.stroke_widths.append(width)
                    dash = _nums(style.get("stroke-dasharray", ""))
                    cap = {"butt": 0, "round": 1, "square": 2}.get(style.get("stroke-linecap"), 0)
                    join = {"miter": 0, "round": 1, "bevel": 2}.get(style.get("stroke-linejoin"), 0)
                    commands.extend((stroke, f"{_fmt(width)} w", f"[{_xy(dash)}] 0 d", f"{cap} J", f"{join} j"))
                commands.extend(shape)
                commands.extend(("B" if fill and stroke else "f" if fill else "S", "Q"))
            for side in ("start", "end"):
                commands.extend(self._marker(element, side, points, style, fonts))
        if transform:
            commands.append("Q")
        return commands

    def stream(self, fonts):
        x, y, w, h = self.viewbox
        # CSS px use 96 per inch. PDF user space uses 72 points per inch.
        scale_x, scale_y = .75 * self.width / w, .75 * self.height / h
        transform = (scale_x, 0, 0, -scale_y, -x * scale_x, (y + h) * scale_y)
        commands = ["q", _pt(transform, "cm")]
        commands.extend(self._element(self.root, {"fill": "black", "stroke": "none"}, fonts))
        return "\n".join(commands + ["Q"]).encode("ascii")


def _available(name, diagnostics):
    path = shutil.which(name)
    diagnostics[name] = {"status": "available" if path else "unavailable"}
    return path


def _command(executable, arguments):
    try:
        result = subprocess.run([executable, *map(str, arguments)], check=False, capture_output=True,
                                timeout=35, env={**os.environ, "LC_ALL": "C", "LANG": "C"})
        return result.returncode, result.stdout, result.stderr.decode("utf-8", errors="replace").strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, b"", str(exc)


def _png_size(path, validate=False):
    with path.open("rb") as stream:
        data = stream.read(24)
        if len(data) != 24 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[8:16] != b"\0\0\0\rIHDR":
            raise ValueError("Invalid PNG header")
        dimensions = struct.unpack_from(">II", data, 16)
        if not all(dimensions):
            raise ValueError("Empty PNG dimensions")
        if validate:
            stream.seek(8)
            has_pixels = False
            while True:
                header = stream.read(8)
                if len(header) != 8:
                    raise ValueError("Truncated PNG chunk header")
                length, chunk = struct.unpack(">I4s", header)
                checksum = zlib.crc32(chunk)
                remaining = length
                while remaining:
                    block = stream.read(min(remaining, 65536))
                    if not block:
                        raise ValueError("Truncated PNG chunk data")
                    checksum = zlib.crc32(block, checksum)
                    remaining -= len(block)
                stored = stream.read(4)
                if stored != struct.pack(">I", checksum):
                    raise ValueError("PNG chunk checksum mismatch")
                has_pixels |= chunk == b"IDAT" and length > 0
                if chunk == b"IEND":
                    if length or not has_pixels or stream.read(1):
                        raise ValueError("Invalid PNG end or missing image data")
                    break
    return dimensions


def _inspect_pdf(path, pages, tools, report):
    errors = report["errors"]
    checks = report["checks"]
    if tools["pdfinfo"]:
        rc, data, error = _command(tools["pdfinfo"], ["-f", 1, "-l", len(pages), path])
        raw = data.decode("utf-8", errors="replace")
        count = re.search(r"^Pages:\s+(\d+)\s*$", raw, re.M)
        dimensions = re.findall(r"^Page\s*(?:\d+\s*)?size:\s*([\d.]+) x ([\d.]+) pts", raw, re.M)
        expected = [(page.width * .75, page.height * .75) for page in pages]
        sizes_match = len(dimensions) == len(expected) and all(
            abs(x - width) <= 0.1 and abs(y - height) <= 0.1
            for (x, y), (width, height) in zip(((float(a), float(b)) for a, b in dimensions), expected)
        )
        passed = rc == 0 and count is not None and int(count[1]) == len(pages) and sizes_match
        checks["pdfinfo"] = {"status": "passed" if passed else "failed", "pages": int(count[1]) if count else None,
                             "dimensions_pt": [[float(x), float(y)] for x, y in dimensions], "diagnostic": error}
        if not passed:
            errors.append("pdfinfo could not confirm the expected PDF page count and dimensions")
    else:
        checks["pdfinfo"] = {"status": "unavailable"}

    if not tools["pdftotext"]:
        checks["pdftotext"] = {"status": "unavailable"}
        return
    rc, data, error = _command(tools["pdftotext"], ["-enc", "UTF-8", "-bbox-layout", path, "-"])
    words = []
    outside = []
    counts_match = False
    page_counts_match = False
    replacement = "\ufffd" in data.decode("utf-8", errors="replace")
    try:
        tree = ET.fromstring(data)
        extracted_pages = [element for element in tree.iter() if _tag(element) == "page"]
        page_counts_match = len(extracted_pages) == len(pages)
        counts_match = page_counts_match
        for index, (page, extracted) in enumerate(zip(pages, extracted_pages), 1):
            page_words = []
            for word in extracted.iter():
                if _tag(word) != "word":
                    continue
                page_words.append(word.text or "")
                x0, y0, x1, y1 = (float(word.attrib[key]) for key in ("xMin", "yMin", "xMax", "yMax"))
                if x0 < -0.25 or y0 < -0.25 or x1 > page.width * .75 + 0.25 or y1 > page.height * .75 + 0.25:
                    outside.append({"page": index, "text": page_words[-1], "bounds_pt": [x0, y0, x1, y1]})
            expected = Counter(char for part in page.text for char in part if not char.isspace())
            observed = Counter(char for part in page_words for char in part if not char.isspace())
            counts_match &= observed == expected
            words.extend(page_words)
    except (ET.ParseError, ValueError, KeyError):
        counts_match = False
    passed = rc == 0 and page_counts_match and counts_match and not outside and not replacement
    checks["pdftotext"] = {"status": "passed" if passed else "failed", "words": len(words),
                            "text_character_counts_match": counts_match, "replacement_character": replacement,
                            "outside_page_bounds": outside, "diagnostic": error}
    if not passed:
        errors.append("pdftotext found a text extraction or page boundary mismatch")


def _render_pngs(svg_paths, pdf_path, pages, output_dir, dpi, tools, report):
    upper = max(max(page.width, page.height) * dpi / 96 for page in pages)
    pixels = sum(page.width * page.height * (dpi / 96) ** 2 for page in pages)
    if upper > 10000 or pixels > 48_000_000:
        dpi = max(1, math.floor(dpi * min(10000/upper, math.sqrt(48_000_000/pixels))))
        report["uncertainty"].append(f"Raster budget limited preview to {dpi} DPI.")
        report["dpi"] = dpi
    failures = []
    with tempfile.TemporaryDirectory(prefix=".f01-preview-", dir=output_dir) as directory:
        temporary = Path(directory)
        for method in ("pdftoppm", "rsvg-convert", "inkscape", "cairosvg", "stdlib_svg_png"):
            if method != "stdlib_svg_png" and not tools[method]:
                continue
            matches = []
            diagnostics = []
            if method == "pdftoppm":
                rc, _, problem = _command(tools[method], ["-png", "-r", dpi, pdf_path, temporary / "pdf"])
                if rc == 0:
                    matches = sorted(temporary.glob("pdf-*.png"),
                                     key=lambda item: int(item.stem.rsplit("-", 1)[-1]))
                    if problem:
                        diagnostics.append(problem)
                else:
                    failures.append({"tool": method, "diagnostic": problem})
            else:
                for index, (svg_path, page) in enumerate(zip(svg_paths, pages), 1):
                    target = temporary / f"{method}-{index}.png"
                    width, height = math.ceil(page.width * dpi / 96), math.ceil(page.height * dpi / 96)
                    if method == "stdlib_svg_png":
                        from raster import render_svg
                        render_svg(svg_path, target, dpi)
                        matches.append(target)
                        continue
                    if method == "rsvg-convert":
                        arguments = ["--width", width, "--height", height, "--output", target, svg_path]
                    elif method == "inkscape":
                        arguments = [svg_path, "--export-type=png", f"--export-filename={target}", f"--export-dpi={dpi}"]
                    else:
                        arguments = ["--output-width", width, "--output-height", height, "-o", target, svg_path]
                    rc, _, problem = _command(tools[method], arguments)
                    if rc != 0:
                        failures.append({"tool": method, "diagnostic": problem})
                        break
                    matches.append(target)
                    if problem:
                        diagnostics.append(problem)
            if len(matches) != len(pages):
                continue
            try:
                sizes = [_png_size(item, validate=True) for item in matches]
                expected_sizes = [(page.width * dpi / 96, page.height * dpi / 96) for page in pages]
                if any(abs(width - expected_w) > 1 or abs(height - expected_h) > 1
                       for (width, height), (expected_w, expected_h) in zip(sizes, expected_sizes)):
                    raise ValueError(f"PNG dimensions mismatch: {sizes!r}")
            except (OSError, ValueError) as exc:
                failures.append({"tool": method, "diagnostic": str(exc)})
                continue
            for index, item in enumerate(matches, 1):
                name = "preview.png" if len(matches) == 1 else f"preview-{index}.png"
                item.replace(output_dir / name)
                report["previews"].append(name)
            report["checks"]["png"] = {"status": "passed", "tool": method, "dpi": dpi,
                                        "dimensions_px": [list(size) for size in sizes],
                                        "diagnostics": diagnostics, "attempt_failures": failures}
            return
    why = "failed" if failures else "unavailable"
    report["checks"]["png"] = {"status": why, "attempt_failures": failures}
    report["uncertainty"].append(f"No real PNG preview was produced. Optional rasterization was {why}.")


def export(svg_path, output_dir: Path, settings: dict | None = None) -> dict:
    """Export one SVG path or an ordered sequence, with optional 36–600 DPI preview."""
    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    svg_paths = [Path(svg_path).resolve()] if isinstance(svg_path, (str, os.PathLike)) else [
        Path(item).resolve() for item in svg_path
    ]
    if not svg_paths:
        raise ValueError("At least one SVG page is required")
    dpi = int((settings or {}).get("dpi", 144))
    if not 36 <= dpi <= 600:
        raise ValueError("Preview DPI must be an integer within 36–600")
    pages = [SVGPage(path) for path in svg_paths]
    report = {
        "status": "success", "pdf": "schematic.pdf", "previews": [], "pages": [
            {"source_svg": page.path.name, "width_px": page.width, "height_px": page.height,
             "width_pt": .75 * page.width, "height_pt": .75 * page.height,
             "source_sha256": _fingerprint(page.path)["sha256"]}
            for page in pages
        ],
        "dpi": dpi, "color_space": "DeviceRGB", "fonts": [], "checks": {},
        "tool_availability": {}, "uncertainty": [], "errors": [], "artifacts": {},
    }
    fonts = Fonts()
    pdf = PDF()
    catalog = pdf.add()
    page_tree = pdf.add()
    streams = [pdf.stream(page.stream(fonts)) for page in pages]
    outside_font_bounds = [{"page": index, **issue} for index, page in enumerate(pages, 1)
                           for issue in page.font_bounds_issues]
    report["checks"]["font_metrics"] = {
        "status": "failed" if outside_font_bounds else "passed",
        "glyph_runs": sum(page.font_bound_count for page in pages),
        "outside_page_bounds": outside_font_bounds,
    }
    if outside_font_bounds:
        report["errors"].append("PDF font metrics detected text outside SVG page bounds")
    if any(page.has_shaping_uncertainty for page in pages):
        report["uncertainty"].append("Text with combining marks or right-to-left characters requires shaping review.")
    stroke_widths_pt = [
        .75 * width * min(page.width / page.viewbox[2], page.height / page.viewbox[3])
        for page in pages for width in page.stroke_widths
    ]
    report["vector_geometry"] = {
        "stroke_count": len(stroke_widths_pt),
        "min_stroke_width_pt": round(min(stroke_widths_pt), 4) if stroke_widths_pt else None,
    }
    resources = []
    for index, font in enumerate(fonts.used, 1):
        ref, info = font.add_pdf(pdf)
        resources.append(f"/F{index} {ref} 0 R")
        report["fonts"].append(info)
        if not info["embedded"]:
            if font.name == "MissingOutline":
                report["uncertainty"].append("Some characters are searchable but have no available outline glyph. "
                                             "Affected code points: " + ", ".join(f"U+{ord(char):04X}" for char in font.cids))
            else:
                report["uncertainty"].append(f"{font.name} is a PDF viewer font fallback and is not embedded.")
    font_resources = " ".join(resources)
    page_refs = []
    for page, stream in zip(pages, streams):
        page_refs.append(pdf.add(
            f"<< /Type /Page /Parent {page_tree} 0 R /MediaBox [0 0 {_fmt(.75 * page.width)} "
            f"{_fmt(.75 * page.height)}] /Resources << /Font << {font_resources} >> >> /Contents {stream} 0 R >>"
        ))
        report["errors"].extend(page.errors)
        report["uncertainty"].extend(sorted(page.warnings))
    children = " ".join(f"{ref} 0 R" for ref in page_refs)
    pdf.set(page_tree, f"<< /Type /Pages /Kids [{children}] /Count {len(pages)} >>")
    pdf.set(catalog, f"<< /Type /Catalog /Pages {page_tree} 0 R >>")
    pdf_path = output_dir / report["pdf"]
    with tempfile.NamedTemporaryFile(dir=output_dir, prefix=".f01-pdf-", delete=False) as target:
        temp_path = Path(target.name)
        target.write(pdf.serialize(catalog))
    try:
        temp_path.replace(pdf_path)
    finally:
        if temp_path.exists():
            temp_path.unlink()
    tools = {name: _available(name, report["tool_availability"]) for name in (
        "pdfinfo", "pdftotext", "pdftoppm", "rsvg-convert", "inkscape", "cairosvg",
    )}
    _inspect_pdf(pdf_path, pages, tools, report)
    _render_pngs(svg_paths, pdf_path, pages, output_dir, dpi, tools, report)
    for path in output_dir.glob("preview*.png"):
        if path.name not in report["previews"] and re.fullmatch(r"preview(?:-[1-9]\d*)?\.png", path.name):
            path.unlink()
    report["artifacts"] = {name: _fingerprint(output_dir / name)
                           for name in [report["pdf"], *report["previews"]]}
    structural = check_export(output_dir, {**report, "errors": []})
    report["checks"]["structure"] = {"status": "failed" if structural else "passed",
                                      "checks": ["xref", "MediaBox", "PNG CRC", "SHA-256"]}
    report["errors"].extend(structural)
    if report["errors"] or report["uncertainty"]:
        report["status"] = "partial"
    return report


def check_export(output_dir: Path, report: dict) -> list[str]:
    """Check the reported export artifacts independently of optional system tools."""
    result = []
    pdf_name = report.get("pdf")
    previews = report.get("previews")
    fingerprints = report.get("artifacts")
    pages = report.get("pages")
    if pdf_name != "schematic.pdf" or not isinstance(previews, list) or not isinstance(fingerprints, dict):
        return ["Invalid PDF/PNG artifact manifest"]
    if not isinstance(pages, list) or not pages:
        return ["Missing PDF page geometry"]
    expected_names = (["preview.png"] if len(pages) == 1 else
                      [f"preview-{index}.png" for index in range(1, len(pages) + 1)])
    if previews != expected_names or report.get("checks", {}).get("png", {}).get("status") != "passed":
        return ["Invalid PNG preview names or page count"]
    if set(fingerprints) != {pdf_name, *previews}:
        result.append("Export artifact manifest coverage mismatch")
    for name in [pdf_name, *previews]:
        path = output_dir / name
        try:
            if path.is_symlink() or _fingerprint(path) != fingerprints.get(name):
                result.append(f"Export artifact fingerprint mismatch: {name}")
            if name == pdf_name:
                data = path.read_bytes()
                xref = re.search(rb"startxref\n(\d+)\n%%EOF\n?\Z", data)
                if not data.startswith(b"%PDF-") or xref is None or data[int(xref[1]):][:4] != b"xref":
                    result.append("Malformed PDF header or cross-reference")
                boxes = re.findall(rb"/MediaBox \[0 0 ([\d.]+) ([\d.]+)\]", data)
                expected = [(_fmt(page["width_pt"]).encode(), _fmt(page["height_pt"]).encode()) for page in pages]
                if boxes != expected:
                    result.append("PDF page bounds do not match the export report")
            else:
                size = list(_png_size(path, validate=True))
                manifest_sizes = report.get("checks", {}).get("png", {}).get("dimensions_px", [])
                index = previews.index(name)
                if index >= len(manifest_sizes) or size != manifest_sizes[index]:
                    result.append(f"PNG dimensions do not match the export report: {name}")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            result.append(f"Unable to validate {name}: {exc}")
    if report.get("errors"):
        result.extend(str(error) for error in report["errors"])
    return result
