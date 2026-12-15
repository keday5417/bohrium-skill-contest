"""Independent PDF and raster drawing of the saved PresentationML package.

The PDF, font and DrawingML primitives build on the contest's P04 preview renderer.
All parsing in this module uses the local P01 package reader and Python standard library.
"""

from bisect import bisect_left
from dataclasses import dataclass
from hashlib import sha256
from itertools import groupby
import math
from pathlib import Path
import re
import struct
import unicodedata
from xml.etree import ElementTree as ET
import zlib

from ooxml_engine import NS as PRESENTATION_NS, Package, PT as EMU, _inspect, _shown_shapes
from raster import IDENTITY, Raster, compose, png_pixels

NS = dict(PRESENTATION_NS, c="http://schemas.openxmlformats.org/drawingml/2006/chart")
RID = "{" + NS["r"] + "}id"


def shapes(root):
    return [shape for shape in _shown_shapes(root)
            if _local(shape) in {"sp", "pic", "graphicFrame", "cxnSp", "grpSp", "contentPart"}]


RGB = tuple[float, float, float]
WHITE = (1., 1., 1.)
INK = (.12, .16, .22)
TRACK = (.83, .87, .91)
ACCENTS = ["4472C4", "ED7D31", "70AD47", "8064A2", "5B9BD5", "A5A5A5"]
DEFAULT_THEME = {"dk1": "172433", "dk2": "46576B", "lt1": "FFFFFF", "lt2": "EFF4FA",
                 **{f"accent{i}": color for i, color in enumerate(ACCENTS, 1)}}
COLOR_MAP = {"tx1": "dk1", "tx2": "dk2", "bg1": "lt1", "bg2": "lt2"}
PNG = b"\x89PNG\r\n\x1a\n"


def _first(root, xpath):
    return root.find(xpath, NS) if root is not None else None


def _all(root, xpath):
    return root.findall(xpath, NS) if root is not None else []


def _attribute(node, attr, default=None):
    return node.get(attr, default) if node is not None else default


def _local(node):
    return node.tag.rsplit("}", 1)[-1]


def _markup(root):
    return "".join(node.text or "" for node in _all(root, ".//a:t"))


def _number(value, default=0):
    try:
        number = float(value)
        return number if math.isfinite(number) else default
    except (TypeError, ValueError, OverflowError):
        return default


def _measure(node, key, default=0):
    return _number(_attribute(node, key), default * EMU) / EMU


@dataclass(frozen=True)
class Box:
    x: float
    y: float
    w: float
    h: float


class PDF:
    def __init__(self):
        self.objects = [b"", b""]  # catalog and pages tree
        self.pages = []

    def add(self, payload):
        data = payload.encode("ascii") if isinstance(payload, str) else payload
        self.objects.append(data)
        return len(self.objects)

    def stream(self, data, extra=""):
        return self.add(f"<< /Length {len(data)} {extra} >>\nstream\n".encode("ascii") + data + b"\nendstream")

    def save(self, path):
        self.objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
        kids = " ".join(f"{page} 0 R" for page in self.pages)
        self.objects[1] = f"<< /Type /Pages /Count {len(self.pages)} /Kids [{kids}] >>".encode("ascii")
        with path.open("wb") as stream:
            stream.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
            offsets = [0]
            for index, obj in enumerate(self.objects, 1):
                offsets.append(stream.tell())
                stream.write(f"{index} 0 obj\n".encode("ascii") + obj + b"\nendobj\n")
            xref = stream.tell()
            stream.write(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("ascii"))
            for offset in offsets[1:]:
                stream.write(f"{offset:010d} 00000 n \n".encode("ascii"))
            stream.write(f"trailer\n<< /Root 1 0 R /Size {len(offsets)} >>\nstartxref\n{xref}\n%%EOF\n".encode("ascii"))


def _unpack(data, fmt, offset):
    return struct.unpack_from(">" + fmt, data, offset)


def _sum_words(data):
    return sum(tag[0] for tag in struct.iter_unpack(">I", data + b"\0" * (-len(data) % 4))) & 0xFFFFFFFF


class TrueType:
    """Read glyph IDs/widths and embed only the TrueType outlines used in the PDF."""

    def __init__(self, path):
        self.name = re.sub(r"[^a-zA-Z0-9]", "", path.stem)
        data = path.read_bytes()
        start = _unpack(data, "I", 12)[0] if data[:4] == b"ttcf" else 0
        if data[start:start + 4] != b"\0\1\0\0":
            raise ValueError("preview embeds TrueType outline fonts only")
        count, = _unpack(data, "H", start + 4)
        self.tables = {}
        for index in range(count):
            tag, _, offset, size = _unpack(data, "4sIII", start + 12 + index * 16)
            self.tables[tag] = data[offset:offset + size]
        self.scale = 1000 / _unpack(self.tables[b"head"], "H", 18)[0]
        self.glyph_count, = _unpack(self.tables[b"maxp"], "H", 4)
        self.long_metrics, = _unpack(self.tables[b"hhea"], "H", 34)
        self.long_loc = bool(_unpack(self.tables[b"head"], "h", 50)[0])
        self.used = {}
        cmap = self.tables[b"cmap"]
        maps = []
        for index in range(_unpack(cmap, "H", 2)[0]):
            platform, encoding, start = _unpack(cmap, "HHI", 4 + 8 * index)
            form = _unpack(cmap, "H", start)[0]
            if form in (4, 12) and (platform == 0 or (platform, encoding) in {(3, 1), (3, 10)}):
                maps.append((form, start))
        if not maps:
            raise ValueError("no supported Unicode character map")
        form, start = max(maps)
        self.cmap = cmap[start:]
        self.format = form
        if form == 4:
            count = _unpack(self.cmap, "H", 6)[0] // 2
            self.ends = _unpack(self.cmap, f"{count}H", 14)
            self.starts = _unpack(self.cmap, f"{count}H", 16 + 2 * count)
            self.deltas = _unpack(self.cmap, f"{count}h", 16 + 4 * count)
            self.offset_base = 16 + 6 * count
            self.offsets = _unpack(self.cmap, f"{count}H", self.offset_base)
        else:
            self.entries = tuple(struct.iter_unpack(">III", self.cmap[16:16 + _unpack(self.cmap, "I", 12)[0] * 12]))
            self.ends = tuple(entry[1] for entry in self.entries)

    def glyph(self, symbol):
        code = ord(symbol)
        index = bisect_left(self.ends, code)
        if index == len(self.ends):
            return 0
        if self.format == 12:
            begin, _, glyph = self.entries[index]
            return glyph + code - begin if code >= begin else 0
        begin = self.starts[index]
        if code < begin:
            return 0
        offset = self.offsets[index]
        if not offset:
            return (code + self.deltas[index]) & 0xFFFF
        glyph, = _unpack(self.cmap, "H", self.offset_base + 2 * index + offset + 2 * (code - begin))
        return (glyph + self.deltas[index]) & 0xFFFF if glyph else 0

    def width(self, glyph):
        result, = _unpack(self.tables[b"hmtx"], "H", 4 * min(glyph, self.long_metrics - 1))
        return round(result * self.scale)

    def code(self, symbol):
        if symbol not in self.used:
            self.used[symbol] = (len(self.used) + 1, self.glyph(symbol))
        return self.used[symbol][0]

    def subset(self):
        glyf = self.tables[b"glyf"]
        loc = self.tables[b"loca"]
        kind = "I" if self.long_loc else "H"
        offsets = [row[0] * (1 if self.long_loc else 2) for row in struct.iter_unpack(">" + kind, loc)]
        queue = [0] + [glyph for _, glyph in self.used.values()]
        outlines = {}
        while queue:
            glyph = queue.pop()
            if glyph in outlines:
                continue
            data = glyf[offsets[glyph]:offsets[glyph + 1]]
            outlines[glyph] = data
            if len(data) < 10 or _unpack(data, "h", 0)[0] >= 0:
                continue
            point = 10
            while True:
                flags, component = _unpack(data, "HH", point)
                queue.append(component)
                point += 4 + (4 if flags & 1 else 2)
                point += 8 if flags & 128 else 4 if flags & 64 else 2 if flags & 8 else 0
                if not flags & 32:
                    break
        location = bytearray()
        glyph_data = bytearray()
        for glyph in range(self.glyph_count + 1):
            location.extend(struct.pack(">I", len(glyph_data)))
            glyph_data.extend(outlines.get(glyph, b""))
            if len(glyph_data) % 2:
                glyph_data.append(0)
        header = bytearray(self.tables[b"head"])
        struct.pack_into(">I", header, 8, 0)
        struct.pack_into(">h", header, 50, 1)
        allowed = {b"cmap", b"cvt ", b"fpgm", b"hhea", b"hmtx", b"maxp", b"name", b"OS/2", b"post", b"prep"}
        tables = {tag: data for tag, data in self.tables.items() if tag in allowed}
        tables.update({b"glyf": glyph_data, b"head": header, b"loca": location})
        count = len(tables)
        largest_pow = 1 << (count.bit_length() - 1)
        directory = bytearray(struct.pack(">IHHHH", 0x10000, count, largest_pow * 16,
                                          largest_pow.bit_length() - 1, (count - largest_pow) * 16))
        body = bytearray()
        start = 12 + 16 * count
        head_at = None
        for tag, data in sorted(tables.items()):
            directory.extend(struct.pack(">4sIII", tag, _sum_words(data), start + len(body), len(data)))
            if tag == b"head":
                head_at = start + len(body)
            body.extend(data)
            body.extend(b"\0" * (-len(body) % 4))
        result = directory + body
        struct.pack_into(">I", result, head_at + 8, (0xB1B0AFBA - _sum_words(result)) & 0xFFFFFFFF)
        return bytes(result)

    def embed(self, pdf):
        subset = self.subset()
        font = pdf.stream(zlib.compress(subset), f"/Filter /FlateDecode /Length1 {len(subset)}")
        box = " ".join(str(round(value * self.scale)) for value in _unpack(self.tables[b"head"], "hhhh", 36))
        ascent, descent = [round(value * self.scale) for value in _unpack(self.tables[b"hhea"], "hh", 4)]
        base = f"/PONEAA+{self.name}"
        descriptor = pdf.add(f"<< /Type /FontDescriptor /FontName {base} /Flags 32 /FontBBox [{box}] "
                             f"/ItalicAngle 0 /Ascent {ascent} /Descent {descent} /CapHeight {round(ascent*.8)} "
                             f"/StemV 80 /FontFile2 {font} 0 R >>")
        cids = b"\0\0" + b"".join(struct.pack(">H", glyph) for _, glyph in self.used.values())
        cid_map = pdf.stream(zlib.compress(cids), "/Filter /FlateDecode")
        widths = " ".join(str(self.width(glyph)) for _, glyph in self.used.values())
        descendant = pdf.add(f"<< /Type /Font /Subtype /CIDFontType2 /BaseFont {base} "
                             f"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> "
                             f"/FontDescriptor {descriptor} 0 R /CIDToGIDMap {cid_map} 0 R /W [1 [{widths}]] >>")
        unicode_map = unicode_cmap({symbol: code for symbol, (code, _) in self.used.items()}, 4, pdf)
        return pdf.add(f"<< /Type /Font /Subtype /Type0 /BaseFont {base} /Encoding /Identity-H "
                       f"/DescendantFonts [{descendant} 0 R] /ToUnicode {unicode_map} 0 R >>")


def unicode_cmap(codes, digits, pdf):
    mapping = [f"<{code:0{digits}X}> <{symbol.encode('utf-16-be').hex().upper()}>" for symbol, code in codes.items()]
    cmap = ["/CIDInit /ProcSet findresource begin", "12 dict begin", "begincmap",
            "/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> def",
            "/CMapName /PTwoUnicode def /CMapType 2 def",
            f"1 begincodespacerange <{'0' * digits}> <{'F' * digits}> endcodespacerange"]
    for offset in range(0, len(mapping), 100):
        segment = mapping[offset:offset + 100]
        cmap.extend([f"{len(segment)} beginbfchar", *segment, "endbfchar"])
    cmap += ["endcmap", "CMapName currentdict /CMap defineresource pop", "end", "end"]
    return pdf.stream("\n".join(cmap).encode("ascii"))


_FONT_PATHS = {
    "L": ("/System/Library/Fonts/Supplemental/Arial.ttf",
          "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"),
    "B": ("/System/Library/Fonts/Supplemental/Arial Bold.ttf",
          "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"),
    "X": ("/System/Library/Fonts/Supplemental/Arial Unicode.ttf", "/Library/Fonts/Arial Unicode.ttf",
          "/System/Library/Fonts/STHeiti Light.ttc", "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
          "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc", "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
}


class Fonts:
    def __init__(self, issues):
        self.issues = issues
        self.embedded = {}
        self.used = set()
        self.unmapped = {}
        self.families = {}
        self._font_paths = None
        for key, paths in _FONT_PATHS.items():
            for path in map(Path, paths):
                if path.is_file():
                    try:
                        self.embedded[key] = TrueType(path)
                        break
                    except (OSError, ValueError, KeyError, struct.error):
                        continue

    def family(self, name, bold):
        normalized = "".join(symbol.casefold() for symbol in name if symbol.isalnum())
        query = normalized, bold
        if not normalized:
            return None
        if query in self.families:
            return self.families[query]
        if self._font_paths is None:
            self._font_paths = {}
            for directory in ("/System/Library/Fonts", "/Library/Fonts", "/usr/share/fonts", "/usr/local/share/fonts"):
                for path in sorted(Path(directory).rglob("*")):
                    if path.suffix.casefold() in {".ttf", ".ttc"} and path.is_file():
                        family = "".join(symbol.casefold() for symbol in path.stem if symbol.isalnum())
                        self._font_paths.setdefault(family, path)
        suffixes = ("bold", "semibold", "", "regular", "book") if bold else ("", "regular", "book")
        found = None
        for suffix in suffixes:
            path = self._font_paths.get(normalized + suffix)
            if path is None:
                continue
            try:
                font = TrueType(path)
            except (OSError, ValueError, KeyError, struct.error):
                continue
            found = next((key for key, old in self.embedded.items() if old.name == font.name), f"T{len(self.embedded)}")
            self.embedded.setdefault(found, font)
            break
        self.families[query] = found
        return found

    def pick(self, symbol, bold, name):
        key = "B" if bold else "L"
        for candidate in (self.family(name, bold), key, "L", "X"):
            font = self.embedded.get(candidate)
            if font is not None:
                glyph = font.glyph(symbol)
                if glyph:
                    return candidate, font.width(glyph)
        if symbol.isspace():
            return "H", 280
        try:
            symbol.encode("cp1252")
        except UnicodeEncodeError:
            pass
        else:
            return ("Hb" if bold else "H"), 540
        if ord(symbol) < 0x10000 and unicodedata.east_asian_width(symbol) in {"W", "F"}:
            self.issues.add("CJK predefined PDF font requires a compatible viewer font.")
            return "C", 1000
        self.issues.add(f"Preview font lacks glyph U+{ord(symbol):04X}.")
        return "U", 540

    def encode(self, font, text):
        self.used.add(font)
        if font in self.embedded:
            return "".join(f"{self.embedded[font].code(symbol):04x}" for symbol in text)
        if font == "C":
            return text.encode("utf-16-be").hex()
        if font == "U":
            codes = []
            for symbol in text:
                if symbol not in self.unmapped:
                    if len(self.unmapped) >= 250:
                        raise ValueError("too many unresolved Unicode glyphs for preview")
                    self.unmapped[symbol] = len(self.unmapped) + 1
                codes.append(f"{self.unmapped[symbol]:02x}")
            return "".join(codes)
        return text.encode("cp1252", errors="replace").hex()

    def resources(self, pdf):
        refs = {}
        for key in sorted(self.used):
            if key in self.embedded:
                refs[key] = self.embedded[key].embed(pdf)
            elif key == "C":
                child = pdf.add("<< /Type /Font /Subtype /CIDFontType0 /BaseFont /STSong-Light "
                                "/CIDSystemInfo << /Registry (Adobe) /Ordering (GB1) /Supplement 4 >> /DW 1000 >>")
                refs[key] = pdf.add(f"<< /Type /Font /Subtype /Type0 /BaseFont /STSong-Light /Encoding /UniGB-UCS2-H "
                                    f"/DescendantFonts [{child} 0 R] >>")
            elif key == "U":
                box = pdf.stream(b"540 0 d0 45 0 450 650 re S")
                glyphs = " ".join(f"/u{code} {box} 0 R" for code in self.unmapped.values())
                encoding = " ".join(f"/u{code}" for code in self.unmapped.values())
                widths = "540 " * len(self.unmapped)
                cmap = unicode_cmap(self.unmapped, 2, pdf)
                refs[key] = pdf.add(f"<< /Type /Font /Subtype /Type3 /Name /UnicodeFallback "
                                    f"/FontBBox [0 0 540 700] /FontMatrix [.001 0 0 .001 0 0] /CharProcs << {glyphs} >> "
                                    f"/Encoding << /Type /Encoding /Differences [1 {encoding}] >> /FirstChar 1 "
                                    f"/LastChar {len(self.unmapped)} /Widths [{widths}] /Resources << >> /ToUnicode {cmap} 0 R >>")
            else:
                name = "Helvetica-Bold" if key == "Hb" else "Helvetica"
                refs[key] = pdf.add(f"<< /Type /Font /Subtype /Type1 /BaseFont /{name} /Encoding /WinAnsiEncoding >>")
        return refs

    def names(self):
        names = {"H": "Helvetica", "Hb": "Helvetica-Bold", "C": "STSong-Light", "U": "UnicodeFallback"}
        names.update({key: font.name for key, font in self.embedded.items()})
        return [names[key] for key in sorted(self.used)]


def _rgb(value, fallback=None):
    if value and re.fullmatch("[0-9A-Fa-f]{6}", value):
        return tuple(int(value[part:part + 2], 16) / 255 for part in (0, 2, 4))
    return fallback


class Theme:
    def __init__(self, theme, *mappings):
        self.colors = dict(DEFAULT_THEME)
        self.mapping = dict(COLOR_MAP)
        self.fonts = {
            role: {font.get("script") or _local(font): font.get("typeface")
                   for font in _all(theme, f"a:themeElements/a:fontScheme/a:{role}/*") if font.get("typeface")}
            for role in ("majorFont", "minorFont")
        }
        self.styles = _first(theme, "a:themeElements/a:fmtScheme")
        scheme = _first(theme, "a:themeElements/a:clrScheme")
        for item in ([] if scheme is None else scheme):
            if len(item):
                self.colors[_local(item)] = item[0].get("lastClr") or item[0].get("val")
        for node in mappings:
            if node is not None:
                self.mapping.update(node.attrib)

    def face(self, name, script, category):
        family = self.fonts.get("majorFont" if (name.startswith("+mj") or not name and category == "title") else "minorFont", {})
        return name if name and not name.startswith("+") else (
            family.get(script) or (family.get("Hans") or family.get("Hant") if script == "ea" else "") or "")

    def paint(self, node, fallback=None, placeholder=None):
        if node is None or _first(node, "a:noFill") is not None:
            return fallback
        fill = _first(node, "a:solidFill")
        fill = node if fill is None else fill
        for color in fill:
            name, val = _local(color), color.get("val", "")
            if name == "schemeClr":
                base = placeholder if val == "phClr" else _rgb(self.colors.get(self.mapping.get(val, val)), fallback)
            elif name in ("srgbClr", "sysClr"):
                base = _rgb(color.get("lastClr") or val, fallback)
            elif name == "prstClr":
                base = {"black": (0., 0., 0.), "white": WHITE}.get(val, fallback)
            else:
                continue
            if base is None:
                return fallback
            for effect in color:
                ratio = _number(effect.get("val"), 100000) / 100000
                if _local(effect) == "tint":
                    base = tuple(min(1, item*ratio + 1-ratio) for item in base)
                if _local(effect) == "lumOff":
                    base = tuple(min(1, item + ratio) for item in base)
                if _local(effect) in {"shade", "lumMod"}:
                    base = tuple(max(0, item * ratio) for item in base)
            return base
        return fallback


@dataclass(frozen=True)
class Style:
    size: float
    bold: bool
    accent: RGB
    latin: str = ""
    east: str = ""
    category: str = ""


class Canvas:
    def __init__(self, pdf, fonts, width, height, problems, rasterize):
        self.pdf, self.fonts, self.width, self.height = pdf, fonts, width, height
        self.content, self.images = [], {}
        self.problems = problems
        self.raster = Raster(width, height) if rasterize else None
        self.matrices = [IDENTITY]
        self.text_runs = []
        self.text_outside = False

    def _append(self, content):
        self.content.append(content)

    def push(self, matrix):
        self.matrices.append(compose(self.matrices[-1], matrix))
        self._append("q " + " ".join(f"{value:.8f}" for value in matrix) + " cm")

    def pop(self):
        self.matrices.pop()
        self._append("Q")

    def _raster_path(self, points, fill, stroke, width):
        if self.raster:
            matrix = self.matrices[-1]
            if fill is not None:
                self.raster.fill([points], fill, matrix)
            if stroke is not None:
                self.raster.stroke(points, stroke, width, matrix, close=True)

    def rect(self, box, fill=None, stroke=None, width=0.6):
        if fill is None and stroke is None:
            return
        x, y, w, h = box.x, self.height - box.y - box.h, box.w, box.h
        self._raster_path([(x,y), (x+w,y), (x+w,y+h), (x,y+h)], fill, stroke, width)
        self._append("q " + _colors(fill, stroke, width) + f" {x:.3f} {y:.3f} {w:.3f} {h:.3f} re " +
                     _paint_op(fill, stroke) + " Q")

    def roundrect(self, box, fill, stroke, width):
        if fill is None and stroke is None:
            return
        x, y, w, h = box.x, self.height - box.y - box.h, box.w, box.h
        r = min(w, h) / 6
        a, b, k = x + w, y + h, r * .55228475
        limits = [(x+r, y), (a-r, y), (a, y+r), (a, b-r), (a-r, b), (x+r, b), (x, b-r), (x, y+r)]
        turns = [(a-r+k,y,a,y+r-k), (a,b-r+k,a-r+k,b), (x+r-k,b,x,b-r+k), (x,y+r-k,x+r-k,y)]
        path = f"{limits[0][0]:.3f} {limits[0][1]:.3f} m"
        for index, (u, v) in enumerate(limits[1:] + limits[:1]):
            if index % 2:
                path += " " + " ".join(f"{n:.3f}" for n in (*turns[index//2], u, v)) + " c"
            else:
                path += f" {u:.3f} {v:.3f} l"
        corners = [(a-r,y+r), (a-r,b-r), (x+r,b-r), (x+r,y+r)]
        outline = [(cx+r*math.cos(theta), cy+r*math.sin(theta))
                   for corner, (cx, cy) in enumerate(corners) for step in range(9)
                   for theta in ((corner-1+step/8)*math.pi/2,)]
        self._raster_path(outline, fill, stroke, width)
        self._append(f"q {_colors(fill, stroke, width)} {path} {_paint_op(fill, stroke)} Q")

    def ellipse(self, box, fill, stroke, width):
        if fill is None and stroke is None:
            return
        x, y, rx, ry = box.x + box.w / 2, self.height - box.y - box.h / 2, box.w / 2, box.h / 2
        if self.raster:
            outline = [(x + rx*math.cos(i*math.tau/48), y + ry*math.sin(i*math.tau/48)) for i in range(48)]
            self._raster_path(outline, fill, stroke, width)
        u, v = rx * .55228475, ry * .55228475
        path = f"{x+rx:.3f} {y:.3f} m "
        points = ((x+rx, y+v, x+u, y+ry, x, y+ry), (x-u,y+ry,x-rx,y+v,x-rx,y),
                  (x-rx,y-v,x-u,y-ry,x,y-ry), (x+u,y-ry,x+rx,y-v,x+rx,y))
        for coords in points:
            path += " ".join(f"{n:.3f}" for n in coords) + " c "
        self._append("q " + _colors(fill, stroke, width) + " " + path + _paint_op(fill, stroke) + " Q")

    def polygon(self, points, color):
        points = [(x, self.height-y) for x, y in points]
        self._raster_path(points, color, None, 0)
        path = " ".join(f"{x:.3f} {y:.3f} {'l' if index else 'm'}"
                        for index, (x, y) in enumerate(points))
        self._append(f"q {_colors(color, None)} {path} h f Q")

    def line(self, points, color=INK, width=0.7):
        if self.raster:
            self.raster.stroke([(x, self.height-y) for x, y in points], color, width, self.matrices[-1])
        path = " ".join(f"{x:.3f} {self.height - y:.3f} {'l' if index else 'm'}"
                        for index, (x, y) in enumerate(points))
        self._append(f"q {_colors(None, color, width)} {path} S Q")

    def char(self, symbol, style):
        east = unicodedata.east_asian_width(symbol) in {"W", "F"}
        font, width = self.fonts.pick(symbol, style.bold, style.east if east else style.latin)
        return symbol, style, font, width * style.size / 1000

    def line_text(self, chars, x, baseline):
        for (style, font), part in groupby(chars, lambda item: (item[1], item[2])):
            group = list(part)
            literal = "".join(item[0] for item in group)
            text = self.fonts.encode(font, literal)
            self.text_runs.append(literal)
            run_width = sum(item[3] for item in group)
            y = self.height - baseline
            a, b, c, d, e, f = self.matrices[-1]
            points = [(a*u+c*v+e, b*u+d*v+f) for u in (x, x + run_width) for v in (y - .2*style.size, y + .8*style.size)]
            if literal.strip() and any(not (-1 <= u <= self.width+1 and -1 <= v <= self.height+1) for u, v in points):
                self.text_outside = True
            if self.raster:
                at = x
                for symbol, _, _, advance in group:
                    if not self.raster.glyph(self.fonts.embedded.get(font), symbol, at, y, style.size,
                                             style.accent, self.matrices[-1]):
                        self.problems.add(f"PNG preview has no visible outline for U+{ord(symbol):04X}.")
                    at += advance
            self._append(f"BT /{font} {style.size:.3f} Tf {_colors(style.accent, None)} "
                         f"1 0 0 1 {x:.3f} {self.height - baseline:.3f} Tm <{text}> Tj ET")
            x += sum(item[3] for item in group)

    def text(self, text, x, baseline, size=9, color=INK, bold=False, align="l", width=0):
        chars = [self.char(symbol, Style(size, bold, color)) for symbol in text]
        length = sum(item[3] for item in chars)
        shift = max(0, width - length) * (1 if align == "r" else .5 if align == "ctr" else 0)
        self.line_text(chars, x + shift, baseline)

    def image(self, box, data, crop):
        fingerprint = sha256(data).hexdigest()
        if fingerprint in self.images:
            name, obj = self.images[fingerprint]
        else:
            name = "I" + str(len(self.images) + 1)
            obj = _image_object(self.pdf, data)
            self.images[fingerprint] = (name, obj)
        left, top, right, bottom = crop
        if left + right >= 1 or top + bottom >= 1:
            raise ValueError("invalid image crop")
        width, height = box.w / (1 - left - right), box.h / (1 - top - bottom)
        x, y = box.x - left * width, self.height - box.y - box.h - bottom * height
        clip_y = self.height - box.y - box.h
        if self.raster:
            try:
                self.raster.image(box.x, clip_y, box.w, box.h, data, crop, self.matrices[-1])
            except (ValueError, OverflowError, struct.error, zlib.error) as exc:
                self.problems.add(f"PNG preview could not draw an embedded picture: {exc}")
        self._append(f"q {box.x:.3f} {clip_y:.3f} {box.w:.3f} {box.h:.3f} re W n "
                     f"{width:.3f} 0 0 {height:.3f} {x:.3f} {y:.3f} cm /{name} Do Q")

    def finish(self, font_refs):
        stream = self.pdf.stream(zlib.compress("\n".join(self.content).encode("ascii")), "/Filter /FlateDecode")
        font = " ".join(f"/{name} {ref} 0 R" for name, ref in font_refs.items())
        image = " ".join(f"/{name} {ref} 0 R" for name, ref in self.images.values())
        self.pdf.pages.append(self.pdf.add(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {self.width:.3f} {self.height:.3f}] "
                                           f"/Resources << /Font << {font} >> /XObject << {image} >> >> /Contents {stream} 0 R >>"))


def _colors(fill, stroke, width=0.6):
    result = ""
    if fill is not None:
        result += " ".join(f"{value:.4f}" for value in fill) + " rg"
    if stroke is not None:
        result += " " + " ".join(f"{value:.4f}" for value in stroke) + f" RG {width:.3f} w"
    return result


def _paint_op(fill, stroke):
    return "B" if fill is not None and stroke is not None else "f" if fill is not None else "S"


def _png_image(pdf, data):
    width, height, rgba = png_pixels(data)
    rgb = bytearray(width * height * 3)
    for index in range(3):
        rgb[index::3] = rgba[index::4]
    alpha = rgba[3::4]
    extra = ""
    if alpha.count(255) != len(alpha):
        mask = pdf.stream(zlib.compress(alpha), f"/Type /XObject /Subtype /Image /Width {width} /Height {height} "
                          "/ColorSpace /DeviceGray /BitsPerComponent 8 /Filter /FlateDecode")
        extra = f"/SMask {mask} 0 R"
    return pdf.stream(zlib.compress(rgb), f"/Type /XObject /Subtype /Image /Width {width} /Height {height} "
                      f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /FlateDecode {extra}")


def _image_object(pdf, data):
    if data.startswith(PNG):
        return _png_image(pdf, data)
    if data[:2] == b"\xff\xd8":
        offset = 2
        while offset + 9 < len(data) and data[offset] == 255:
            marker = data[offset + 1]
            length, = _unpack(data, "H", offset + 2)
            if marker in (192, 193, 194):
                bits, height, width, count = _unpack(data, "BHHB", offset + 4)
                if count not in (1, 3) or bits != 8 or not width or not height:
                    break
                space = "/DeviceGray" if count == 1 else "/DeviceRGB"
                return pdf.stream(data, f"/Type /XObject /Subtype /Image /Width {width} /Height {height} "
                                  f"/ColorSpace {space} /BitsPerComponent 8 /Filter /DCTDecode")
            if length < 2:
                break
            offset += 2 + length
    raise ValueError("unsupported preview image encoding (expected 8-bit PNG or RGB/grayscale JPEG)")


def _position(node):
    transform = _first(node, "p:spPr/a:xfrm")
    if transform is None:
        transform = _first(node, "p:xfrm")
    if transform is None:
        transform = _first(node, "p:grpSpPr/a:xfrm")
    if transform is None:
        return None, None
    offset, extent = _first(transform, "a:off"), _first(transform, "a:ext")
    if offset is None or extent is None:
        return None, transform
    return Box(_measure(offset, "x"), _measure(offset, "y"), _measure(extent, "cx"), _measure(extent, "cy")), transform


def _role(shape):
    for child in shape:
        ph = _first(child, "p:nvPr/p:ph")
        if ph is not None:
            return ph.get("type", "body"), ph.get("idx")
    return None


def _match_placeholder(shape, parents, require_box=False):
    role = _role(shape)
    if role is None:
        return None
    kind, index = role
    matching = [candidate for candidate in parents if _role(candidate) is not None
                and (not require_box or _position(candidate)[0] is not None)]
    if index is not None:
        exact = next((candidate for candidate in matching if _role(candidate)[1] == index), None)
        if exact is not None:
            return exact
    return next((candidate for candidate in matching if _role(candidate)[0] == kind or
                 {_role(candidate)[0], kind} <= {"title", "ctrTitle"}), None)


def _style(theme, node, default):
    size = _number(_attribute(node, "sz"), default.size * 100) / 100
    bold = _attribute(node, "b")
    latin = _attribute(_first(node, "a:latin"), "typeface")
    east = _attribute(_first(node, "a:ea"), "typeface")
    return Style(min(200, max(5, size)), default.bold if bold is None else bold in ("1", "true"),
                 theme.paint(node, default.accent),
                 default.latin if latin is None else theme.face(latin, "latin", default.category),
                 default.east if east is None else theme.face(east, "ea", default.category), default.category)


def _wrap(tokens, width):
    row = []
    size = 0
    for token in tokens:
        if token is None:
            yield row
            row, size = [], 0
            continue
        total = sum(item[3] for item in token)
        if row and size + total > width and not token[0][0].isspace():
            while row and row[-1][0].isspace():
                row.pop()
            yield row
            row, size = [], 0
        if not row and token[0][0].isspace():
            continue
        for item in token:
            if row and size + item[3] > width:
                yield row
                row, size = [], 0
            row.append(item)
            size += item[3]
    if row:
        yield row


def _tokens(chars):
    token = []
    spacing = False
    for item in chars:
        symbol = item[0]
        if symbol == "\n":
            if token:
                yield token
            yield None
            token = []
            continue
        if unicodedata.east_asian_width(symbol) in {"W", "F"}:
            if token:
                yield token
            yield [item]
            token = []
            continue
        is_space = symbol.isspace()
        if token and spacing != is_space:
            yield token
            token = []
        spacing = is_space
        token.append(item)
    if token:
        yield token


def _body(canvas, node, box, theme, default, inherited=None, margins=None):
    body_props = _first(node, "a:bodyPr")
    if body_props is None:
        body_props = _first(inherited, "a:bodyPr")
    left, top = _measure(body_props, "lIns", 7.2), _measure(body_props, "tIns", 3.6)
    right, bottom = _measure(body_props, "rIns", 7.2), _measure(body_props, "bIns", 3.6)
    if margins is not None:
        left, top, right, bottom = margins
    usable = max(1, box.w - left - right)
    inherited_paragraph = _first(inherited, "a:p/a:pPr")
    default = _style(theme, _first(inherited_paragraph, "a:defRPr"), default)
    rows = []
    for paragraph in _all(node, "a:p"):
        prop = _first(paragraph, "a:pPr")
        p_style = _style(theme, _first(prop, "a:defRPr"), default)
        align = _attribute(prop, "algn", _attribute(inherited_paragraph, "algn", "l"))
        indent = _measure(prop, "marL")
        available = max(1, usable - indent)
        chars = []
        for run in paragraph:
            if _local(run) == "br":
                chars.append(("\n", p_style, "", 0))
                continue
            if _local(run) not in {"r", "fld"}:
                continue
            style = _style(theme, _first(run, "a:rPr"), p_style)
            chars.extend(canvas.char(symbol, style) for symbol in _markup(run))
        bullet = _first(prop, "a:buChar")
        if bullet is not None and chars:
            chars[:0] = [canvas.char(symbol, p_style) for symbol in bullet.get("char", "•") + " "]
        line_factor = _number(_attribute(_first(prop, "a:lnSpc/a:spcPct"), "val"), 118000) / 100000
        custom = _first(prop, "a:lnSpc/a:spcPts")
        lines = list(_wrap(_tokens(chars), float("inf") if _attribute(body_props, "wrap") == "none" else available))
        if not lines:
            lines = [[]]
        before = _number(_attribute(_first(prop, "a:spcBef/a:spcPts"), "val")) / 100
        after = _number(_attribute(_first(prop, "a:spcAft/a:spcPts"), "val")) / 100
        for index, row in enumerate(lines):
            height = max((item[1].size for item in row), default=p_style.size)
            line_height = _number(_attribute(custom, "val"), height * line_factor * 100) / 100
            length = sum(item[3] for item in row)
            shift = max(0, available - length) * (1 if align == "r" else .5 if align == "ctr" else 0)
            rows.append((row, box.x + left + indent + shift, height, line_height,
                         before if index == 0 else 0, after if index == len(lines) - 1 else 0, length))
    block = sum(row[3] + row[4] + row[5] for row in rows)
    free = max(0, box.h - top - bottom - block)
    anchor = _attribute(body_props, "anchor")
    y = box.y + top + free * (1 if anchor == "b" else .5 if anchor in {"ctr", "center"} else 0)
    if any(row[0] for row in rows) and (block > box.h - top - bottom + 3
            or any(row[1] + row[6] > box.x + box.w + 1 for row in rows)):
        canvas.problems.add("Preview text crosses a text-frame boundary.")
    for chars, x, height, line_height, before, after, _ in rows:
        y += before
        if chars:
            canvas.line_text(chars, x, y + height * .88)
        y += line_height + after


def _draw_shape(canvas, shape, box, theme, placeholder):
    props = _first(shape, "p:spPr")
    geometry = _attribute(_first(props, "a:prstGeom"), "prst", "rect")
    fill = theme.paint(props)
    if _first(props, "a:noFill") is not None:
        fill = None
    if fill is None and _first(props, "a:noFill") is None:
        fill = theme.paint(_first(shape, "p:style/a:fillRef"))
    line = _first(props, "a:ln")
    stroke = theme.paint(line)
    if stroke is None and _first(line, "a:noFill") is None:
        stroke = theme.paint(_first(shape, "p:style/a:lnRef"))
    thickness = _measure(line, "w", .7)
    if geometry in {"line", "straightConnector1"}:
        if stroke is not None:
            canvas.line([(box.x, box.y), (box.x + box.w, box.y + box.h)], stroke, thickness)
    elif geometry == "ellipse":
        canvas.ellipse(box, fill, stroke, thickness)
    elif geometry == "roundRect":
        canvas.roundrect(box, fill, stroke, thickness)
    else:
        if geometry != "rect" or _first(props, "a:custGeom") is not None:
            canvas.problems.add(f"Preview simplifies shape geometry {geometry}.")
        canvas.rect(box, fill, stroke, thickness)
    body = _first(shape, "p:txBody")
    if body is not None:
        kind = (_role(shape) or ("", None))[0]
        cover = kind in {"title", "ctrTitle"}
        category = "title" if cover else "body"
        default = Style(28 if cover else 18, cover, theme.paint(_first(shape, "p:style/a:fontRef"), INK),
                        theme.face("", "latin", category), theme.face("", "ea", category), category)
        _body(canvas, body, box, theme, default, _first(placeholder, "p:txBody"))


def _draw_table(canvas, table, box, theme):
    widths = [_measure(column, "w") for column in _all(table, "a:tblGrid/a:gridCol")]
    rows = _all(table, "a:tr")
    heights = [_measure(row, "h") for row in rows]
    if not sum(widths) or not sum(heights):
        raise ValueError("table grid has no visible dimensions")
    x_scale, y_scale = box.w / sum(widths), box.h / sum(heights)
    y = box.y
    for index, (row, raw_h) in enumerate(zip(rows, heights)):
        height = raw_h * y_scale
        x = box.x
        column = 0
        for cell in _all(row, "a:tc"):
            if column >= len(widths):
                break
            span = int(_number(cell.get("gridSpan"), 1))
            width = sum(widths[column:column + max(1, span)]) * x_scale
            cell_box = Box(x, y, width, height)
            props = _first(cell, "a:tcPr")
            background = theme.paint(props, _rgb(theme.colors.get("lt2"), WHITE) if index == 0 else WHITE)
            canvas.rect(cell_box, background, TRACK, .55)
            margins = tuple(_measure(props, part, default) for part, default in
                            (("marL", 7.2), ("marT", 3.6), ("marR", 7.2), ("marB", 3.6)))
            _body(canvas, _first(cell, "a:txBody"), cell_box, theme, Style(11, index == 0, INK), margins=margins)
            x += width
            column += max(1, span)
        y += height


def _cache_values(node, field):
    holder = _first(node, f"c:{field}")
    direct = _first(holder, "c:v")
    if direct is not None:
        return [direct.text]
    points = {}
    for item in _all(holder, ".//c:pt"):
        index = int(item.get("idx", "0"))
        if not 0 <= index < 5000:
            raise ValueError("chart cache index outside preview limits")
        value = _first(item, "c:v")
        if value is not None:
            points.setdefault(index, value.text)
    return [points.get(index) for index in range(max(points, default=-1)+1)]


def _label(value):
    return f"{value:.4g}"


def _number_list(series, field):
    return [_number(value, None) for value in _cache_values(series, field)]


def _draw_chart(canvas, chart, box, theme):
    plot = _first(chart, "c:chart/c:plotArea")
    supported = {"barChart", "lineChart", "scatterChart", "pieChart", "doughnutChart", "areaChart"}
    found = [] if plot is None else [node for node in plot if _local(node).endswith("Chart")]
    if len(found) != 1 or _local(found[0]) not in supported:
        raise ValueError("preview supports one standard column, bar, line, area, scatter, pie or doughnut plot at a time")
    found = found[0]
    kind = _local(found)
    series = _all(found, "c:ser")
    if not series:
        raise ValueError("chart has no series")
    horizontal = _attribute(_first(found, "c:barDir"), "val") == "bar"
    scatter = kind == "scatterChart"
    line = kind in {"lineChart", "areaChart", "scatterChart"}
    cats = _cache_values(series[0], "cat")
    values = [_number_list(item, "yVal" if scatter else "val") for item in series]
    names = [next(iter(_cache_values(item, "tx")), "") or "" for item in series]
    count = max((len(row) for row in values), default=0)
    flattened = [value for row in values for value in row if value is not None]
    if not count or not flattened:
        raise ValueError("chart caches have no numeric observations")
    if count > 48 or len(values) > 10:
        canvas.problems.add("Dense chart labels can require Office preview review.")
    title = _markup(_first(chart, "c:chart/c:title"))
    if title:
        canvas.text(title, box.x+4, box.y+14, 12, bold=True, align="ctr", width=box.w-8)
    palette = [theme.paint(_first(item, "c:spPr"), _rgb(theme.colors.get(f"accent{i%6+1}"), INK))
               for i, item in enumerate(series)]
    if kind in {"pieChart", "doughnutChart"}:
        if len(values) > 1:
            canvas.problems.add("Pie preview uses the first chart series.")
        _draw_pie(canvas, box, theme, cats, values[0], title, kind == "doughnutChart")
        return

    grouping = _attribute(_first(found, "c:grouping"), "val")
    stacked = grouping in {"stacked", "percentStacked"} and not scatter
    groups = _chart_bands(values, count, grouping) if stacked else [
        [(0, value) if value is not None else None for value in row] for row in values]
    limits = [bound for row in groups for item in row if item is not None for bound in (item if stacked else item[1:])]
    axes = _all(plot, "c:valAx/c:scaling")
    y_axis = axes[-1] if axes else None
    low, high = _axis_range(y_axis, limits, zero=not scatter)
    # Give data labels headroom and use round ticks only on automatically scaled axes.
    ticks = 4
    if (not scatter and not stacked and 1e-290 < high-low < 1e290
            and _first(y_axis, "c:min") is None and _first(y_axis, "c:max") is None):
        base = 10 ** math.floor(math.log10((high-low)/4))
        step_size = next(k*base for k in (1, 1.5, 2, 2.5, 3, 4, 5, 8, 10) if k*base >= (high-low)/4)
        first_tick, last_tick = math.floor(low/step_size), math.ceil(high/step_size)
        ticks = max(1, last_tick-first_tick)
        low, high = first_tick*step_size, last_tick*step_size
    xrows = [_number_list(item, "xVal") for item in series] if scatter else []
    xlim = (_axis_range(axes[0] if len(axes) > 1 else None, [v for row in xrows for v in row if v is not None])
            if scatter else (0, count))
    unit = _markup(_first(plot, "c:valAx/c:title"))
    if unit:
        canvas.text(unit, box.x+3, box.y+(25 if title else 10), 9, bold=True)
    legend_space = 17 if any(names) and _first(chart, "c:chart/c:legend") is not None else 0
    margin = max(54, min(100, box.w*.23)) if horizontal else 42
    inset = (25 if title else 9) + (11 if unit else 0)
    area = Box(box.x+margin, box.y+inset, box.w-margin-14, box.h-inset-28-legend_space)
    if min(area.h, area.w) < 15:
        raise ValueError("chart frame is too small to render")

    def scaled(value):
        return (max(low, min(high, value))-low)/(high-low)

    for tick in range(ticks+1):
        ratio = tick/ticks
        value = low + (high-low)*ratio
        if abs(value) < (high-low)*1e-12:
            value = 0
        label = f"{value:.0%}" if grouping == "percentStacked" else _label(value)
        if horizontal:
            x = area.x + area.w*ratio
            canvas.line([(x, area.y), (x, area.y+area.h)], TRACK)
            canvas.text(label, x-15, area.y+area.h+12, align="ctr", width=30)
        else:
            y = area.y + area.h*(1-ratio)
            canvas.line([(area.x, y), (area.x+area.w, y)], TRACK)
            canvas.text(label, area.x-39, y+3, align="r", width=33)
    step = (area.h if horizontal else area.w)/count
    if scatter:
        for tick in range(5):
            ratio = tick/4
            x = area.x+ratio*area.w
            canvas.text(_label(xlim[0]+ratio*(xlim[1]-xlim[0])), x-15, area.y+area.h+12, align="ctr", width=30)
    else:
        for i in range(count):
            caption = cats[i] if i < len(cats) and cats[i] else str(i+1)
            if horizontal:
                canvas.text(caption, box.x+2, area.y+(i+.5)*step+3, 8, align="r", width=margin-6)
            else:
                skip = max(1, math.ceil(sum(len(c) for c in cats if c)*4 / area.w))
                if i % skip == 0:
                    canvas.text(caption, area.x+i*step, area.y+area.h+12, 8, align="ctr", width=step)
    band = step*.73 / (1 if stacked else len(values))
    scatter_style = _attribute(_first(found, "c:scatterStyle"), "val", "marker")
    draw_line = not scatter or scatter_style in {"line", "lineMarker", "smooth", "smoothMarker"}
    for series_index, row in enumerate(groups):
        color = palette[series_index]
        raw_values = _cache_values(series[series_index], "yVal" if scatter else "val")
        path = []
        for i, pair in enumerate(row):
            if pair is None:
                if len(path) > 1 and draw_line:
                    canvas.line(path, color, 1.6)
                path = []
                continue
            first, second = pair
            # Preserve the exact cached lexeme on sparse labelled charts.
            label = raw_values[i] if (_attribute(_first(found, "c:dLbls/c:showVal"), "val") in {"1", "true"}
                                      and not stacked and len(values) == 1 and count <= 8) else None
            if line:
                xvalue = xrows[series_index][i] if scatter and i < len(xrows[series_index]) else None if scatter else i+.5
                if xvalue is None:
                    continue
                fraction = (max(xlim[0], min(xlim[1], xvalue))-xlim[0])/(xlim[1]-xlim[0])
                x, y = area.x+fraction*area.w, area.y+area.h*(1-scaled(second))
                if kind == "areaChart" and path:
                    px, py = path[-1]
                    baseline = area.y+area.h*(1-scaled(first))
                    canvas.polygon([(px, py), (x, y), (x, baseline), (px, baseline)], color)
                if label and len(label)*5 < step:
                    canvas.text(label, x-step/2, y+12 if y < area.y+12 else y-5, 8, align="ctr", width=step)
                path.append((x, y))
                if kind != "areaChart":
                    canvas.ellipse(Box(x-2.3, y-2.3, 4.6, 4.6), color, None, .5)
                continue
            start, end = sorted((scaled(first), scaled(second)))

            bar = i*step + step*.135 + (0 if stacked else series_index*band)
            rect = (Box(area.x+start*area.w, area.y+bar, (end-start)*area.w, max(.2, band-1))
                    if horizontal else Box(area.x+bar, area.y+(1-end)*area.h, max(.2, band-1), (end-start)*area.h))
            if start != end:
                canvas.rect(rect, color)
            if label and len(label)*5 < (area.w if horizontal else band):
                if horizontal:
                    at = min(area.x+area.w-len(label)*5, rect.x+rect.w+3)
                    canvas.text(label, at, rect.y+rect.h/2+3, 8, WHITE if at < rect.x+rect.w else INK)
                else:
                    inside = rect.y < area.y+10 and rect.h >= 14
                    canvas.text(label, rect.x, rect.y+13 if inside else rect.y-4, 10,
                                WHITE if inside else INK, align="ctr", width=rect.w)
        if len(path) > 1 and draw_line:
            canvas.line(path, color, 1.6)
    if legend_space:
        _draw_legend(canvas, area.x, box.y+box.h-12, area.w, palette, names)


def _chart_bands(rows, count, grouping):
    positive_totals = [sum(row[i] for row in rows if i < len(row) and row[i] is not None and row[i] > 0)
                       for i in range(count)]
    negative_totals = [sum(-row[i] for row in rows if i < len(row) and row[i] is not None and row[i] < 0)
                       for i in range(count)]
    pos, neg = [0]*count, [0]*count
    bands = []
    for row in rows:
        band = []
        for index, val in enumerate(row):
            if val is None:
                band.append(None)
                continue
            baseline, total = (pos, positive_totals) if val >= 0 else (neg, negative_totals)
            start = baseline[index]
            if grouping == "percentStacked" and total[index]:
                val /= total[index]
            baseline[index] += val
            band.append((start, baseline[index]))
        bands.append(band)
    return bands


def _axis_range(axis, values, zero=False):
    natural = values+[0] if zero else values
    low = _number(_attribute(_first(axis, "c:min"), "val"), min(natural, default=0))
    high = _number(_attribute(_first(axis, "c:max"), "val"), max(natural, default=1))
    if high <= low:
        return low-.5, low+.5
    return low, high


def _draw_legend(canvas, x, y, width, palette, names):
    step = width/len(names)
    for index, name in enumerate(names):
        if name:
            left = x + index*step
            canvas.rect(Box(left, y-7, 8, 8), palette[index])
            canvas.text(name, left+12, y, 8)


def _draw_pie(canvas, box, theme, cats, values, title, donut):
    total = sum(abs(value) for value in values if value is not None)
    if not total:
        raise ValueError("pie series has zero total")
    radius = min(box.w-22, box.h-(58 if title else 43))/2
    if radius <= 10:
        raise ValueError("pie frame is too small")
    x, y = box.x+box.w/2, box.y+(26 if title else 10)+radius
    palette, names = [], []
    angle = -math.pi/2
    for i, value in enumerate(values):
        if value is None or value == 0:
            continue
        span = math.tau*abs(value)/total
        color = _rgb(theme.colors.get(f"accent{i%6+1}"), INK)
        palette.append(color)
        names.append(cats[i] if i < len(cats) and cats[i] else str(i+1))
        steps = max(4, math.ceil(64*span/math.tau))
        angles = [angle+span*k/steps for k in range(steps+1)]
        outline = [(x+r*math.cos(theta), y+r*math.sin(theta))
                   for thetas, r in ((angles, radius), (reversed(angles), radius*.52 if donut else 0))
                   for theta in thetas]
        canvas.polygon(outline, color)
        angle += span
    _draw_legend(canvas, box.x+5, box.y+box.h-8, box.w-10, palette, names)


def _background(package, layers, theme, canvas):
    frame = Box(0, 0, canvas.width, canvas.height)
    canvas.rect(frame, WHITE)
    for part, root in layers:
        background = _first(root, "p:cSld/p:bg")
        if background is None:
            continue
        props = _first(background, "p:bgPr")
        reference = _first(background, "p:bgRef")
        base = theme.paint(reference, WHITE)
        if props is None and reference is not None:
            index = int(_attribute(reference, "idx", 0))
            entries = _all(theme.styles, "a:bgFillStyleLst/*" if index >= 1001 else "a:fillStyleLst/*")
            if entries:
                index = index - (1001 if index >= 1001 else 1)
                if 0 <= index < len(entries):
                    props = entries[index]
        kind = _local(props) if props is not None else ""
        picture = props if kind == "blipFill" else _first(props, "a:blipFill")
        gradient = props if kind == "gradFill" else _first(props, "a:gradFill")
        if picture is not None:
            relation = _attribute(_first(picture, "a:blip"), f"{{{NS['r']}}}embed")
            image = _rel_part(package, part, relation)
            try:
                src_rect = _first(picture, "a:srcRect")
                crop = [_number(_attribute(src_rect, side)) / 100000 for side in "ltrb"]
                canvas.image(frame, package.parts[image], crop)
            except (ValueError, KeyError, struct.error, zlib.error) as exc:
                canvas.problems.add(f"Preview could not fully render picture background: {exc}")
                canvas.rect(frame, base)
            continue
        if gradient is not None and _background_gradient(gradient, theme, canvas, base):
            continue
        if gradient is not None:
            canvas.problems.add("Preview uses a solid fallback for an unsupported gradient background.")
        canvas.rect(frame, theme.paint(props, base, base))


def _background_gradient(node, theme, canvas, base):
    axis = _first(node, "a:lin")
    if axis is None:
        return False
    angle = math.radians(_number(_attribute(axis, "ang")) / 60000)
    stops = sorted((_number(item.get("pos")) / 100000, theme.paint(item, base, base))
                   for item in _all(node, "a:gsLst/a:gs"))
    if not stops:
        return False
    w, h = canvas.width, canvas.height
    axis_x, axis_y = math.cos(angle), -math.sin(angle)
    corners = [(0,0), (w,0), (w,h), (0,h)]
    projection = [axis_x*x + axis_y*y for x, y in corners]
    start, end = min(projection), max(projection)
    radius = math.hypot(w, h) * 2
    for band in range(80):
        lo, hi = (start + (end-start)*part/80 for part in (band, band+1))
        lo -= .15
        hi += .15
        midpoint = (band+.5)/80
        before = max((stop for stop in stops if stop[0] <= midpoint), default=stops[0])
        after = min((stop for stop in stops if stop[0] >= midpoint), default=stops[-1])
        ratio = (midpoint-before[0])/(after[0]-before[0]) if after[0] > before[0] else 0
        color = tuple(a + (b-a)*ratio for a, b in zip(before[1], after[1]))
        polygon = [(axis_x*t-axis_y*u, axis_y*t+axis_x*u)
                   for t, u in ((lo,-radius), (hi,-radius), (hi,radius), (lo,radius))]
        canvas._raster_path(polygon, color, None, 0)
        path = " ".join(f"{x:.3f} {y:.3f} {'l' if index else 'm'}"
                        for index, (x, y) in enumerate(polygon))
        canvas._append(f"q {_colors(color, None)} {path} h f Q")
    return True


def _draw_group(package, canvas, part, node, box, transform, theme, inherited, depth):
    child_offset = _first(transform, "a:chOff")
    child_extent = _first(transform, "a:chExt")
    if min(_measure(child_extent, "cx"), _measure(child_extent, "cy")) <= 0:
        raise ValueError("invalid group coordinate frame")
    x, y = _measure(child_offset, "x"), _measure(child_offset, "y")
    w, h = _measure(child_extent, "cx"), _measure(child_extent, "cy")
    u, v = box.w/w, box.h/h
    shift_x = box.x - u*x
    shift_y = canvas.height - box.y - v*(canvas.height - y)
    children = [child for child in node if _local(child) not in {"nvGrpSpPr", "grpSpPr", "extLst"}]
    canvas.push((u, 0, 0, v, shift_x, shift_y))
    try:
        _draw_tree(package, canvas, part, children, theme, [], inherited, depth + 1)
    finally:
        canvas.pop()


def _draw_tree(package, canvas, part, shapes, theme, placeholders, inherited=False, depth=0):
    if depth > 12:
        raise ValueError("group nesting exceeds the preview limit")
    for node in shapes:
        kind = _local(node)
        role = _role(node)
        if inherited and role is not None:
            continue
        default = _match_placeholder(node, placeholders)
        box, change = _position(node)
        if box is None and default is not None:
            geometry = _match_placeholder(node, placeholders, require_box=True)
            if geometry is not None:
                box, change = _position(geometry)
        if box is None:
            canvas.problems.add(f"Preview omits a {kind} object without supported geometry.")
            continue
        rotation = _number(_attribute(change, "rot")) / 60000
        horizontal = -1 if _attribute(change, "flipH") in {"1", "true"} else 1
        vertical = -1 if _attribute(change, "flipV") in {"1", "true"} else 1
        flipped = horizontal == -1 or vertical == -1
        if rotation:
            theta = -math.radians(rotation)
            u, v = math.cos(theta), math.sin(theta)
            cx, cy = box.x + box.w / 2, canvas.height - box.y - box.h / 2
            canvas.push((u, v, -v, u, cx - u*cx + v*cy, cy - v*cx - u*cy))
        if flipped:
            canvas.push((horizontal, 0, 0, vertical, (1-horizontal)*(box.x + box.w/2),
                         (1-vertical)*(canvas.height - box.y - box.h/2)))
        try:
            if kind in {"sp", "cxnSp"}:
                _draw_shape(canvas, node, box, theme, default)
            elif kind == "pic":
                blip = _first(node, "p:blipFill/a:blip")
                relation = _attribute(blip, f"{{{NS['r']}}}embed")
                image_path = _rel_part(package, part, relation)
                if not image_path:
                    raise ValueError("picture has no embedded relationship")
                src_rect = _first(node, "p:blipFill/a:srcRect")
                crop = [_number(_attribute(src_rect, side)) / 100000 for side in "ltrb"]
                canvas.image(box, package.parts[image_path], crop)
            elif kind == "graphicFrame":
                contents = _first(node, "a:graphic/a:graphicData")
                chart = _first(contents, "c:chart")
                table = _first(contents, "a:tbl")
                if table is not None:
                    _draw_table(canvas, table, box, theme)
                elif chart is not None:
                    target = _rel_part(package, part, chart.get(RID))
                    _draw_chart(canvas, package.root(target), box, theme)
                else:
                    raise ValueError("unsupported graphic-frame payload")
            elif kind == "grpSp":
                _draw_group(package, canvas, part, node, box, change, theme, inherited, depth)
            else:
                raise ValueError(f"unsupported {kind} object")
        except (ValueError, KeyError, struct.error, zlib.error, ET.ParseError) as exc:
            canvas.problems.add(f"Preview could not fully render {kind}: {exc}")
        if flipped:
            canvas.pop()
        if rotation:
            canvas.pop()


def _rel_part(package, origin, identifier):
    return package.relationships(origin).get(identifier, {}).get("part")


def _anchor(text):
    return "".join(symbol.casefold() for symbol in text if symbol.isalnum())


def draw(deck_path, pdf_path, raster_dir=None, expected_titles=()):
    """Draw one scene from each saved slide and write true PDF and optional PNG."""
    package = Package.read(deck_path)
    deck = _inspect(package)
    size = tuple(deck["slide_size"][axis] / EMU for axis in ("cx", "cy"))
    if not all(0 < value <= 4032 for value in size):
        raise ValueError("invalid slide dimensions")
    if not deck["slides"]:
        raise ValueError("deck has no slides")
    pdf = PDF()
    problems = set()
    fonts = Fonts(problems)
    canvases, png_paths, missing_titles, outside = [], [], [], []
    valid_text = True
    for index, entry in enumerate(deck["slides"], 1):
        part, layout_part = entry["part"], entry["layout"]
        master_part, = package.linked(layout_part, "slideMaster")
        theme_part, = package.linked(master_part, "theme")
        slide, layout, master = map(package.root, (part, layout_part, master_part))
        theme = Theme(package.root(theme_part), _first(master, "p:clrMap"),
                      _first(layout, "p:clrMapOvr/a:overrideClrMapping"),
                      _first(slide, "p:clrMapOvr/a:overrideClrMapping"))
        canvas = Canvas(pdf, fonts, *size, problems, raster_dir is not None)
        _background(package, [(master_part, master), (layout_part, layout), (part, slide)], theme, canvas)
        base, arrangement = shapes(master), shapes(layout)
        if (_attribute(slide, "showMasterSp", "1") not in {"0", "false"}
                and _attribute(layout, "showMasterSp", "1") not in {"0", "false"}):
            _draw_tree(package, canvas, master_part, base, theme, [], inherited=True)
        _draw_tree(package, canvas, layout_part, arrangement, theme, base, inherited=True)
        _draw_tree(package, canvas, part, shapes(slide), theme, arrangement + base)
        joined = "".join(canvas.text_runs)
        if index <= len(expected_titles):
            title = _anchor(expected_titles[index-1])
            if title and title not in _anchor(joined):
                missing_titles.append(index)
        if canvas.text_outside:
            outside.append(index)
        valid_text = valid_text and not any(symbol == "\ufffd" or unicodedata.category(symbol) == "Co" for symbol in joined)
        if canvas.raster:
            path = raster_dir / f"page-{index:03d}.png"
            canvas.raster.write(path)
            canvas.raster = None
            png_paths.append(path)
        canvases.append(canvas)
    if pdf_path is not None:
        refs = fonts.resources(pdf)
        for canvas in canvases:
            canvas.finish(refs)
        pdf.save(pdf_path)
    return {"pages": len(canvases), "dimensions": list(size), "fonts": fonts.names(),
            "missing_titles": missing_titles, "outside": outside, "valid_text": valid_text,
            "page_text": ["".join(c.text_runs) for c in canvases],
            "limitations": sorted(problems), "previews": png_paths}


def inspect_pdf(path):
    """Check the classic xref, page tree and media boxes of this renderer's PDF."""
    data = Path(path).read_bytes()
    end = re.search(rb"startxref\s+(\d+)\s+%%EOF\s*\Z", data)
    if not data.startswith(b"%PDF-") or not end:
        raise ValueError("invalid PDF header or trailer")
    xref = int(end[1])
    index = re.match(rb"xref\s+0\s+(\d+)\s*\r?\n", data[xref:])
    if not index:
        raise ValueError("invalid PDF cross-reference table")
    count = int(index[1])
    entries = data[xref + index.end():].splitlines()
    if not 3 <= count <= 100_000 or count >= len(entries):
        raise ValueError("invalid PDF cross-reference count")
    offsets = []
    for number, entry in enumerate(entries[1:count], 1):
        if not re.fullmatch(rb"\d{10} 00000 n\s*", entry):
            raise ValueError("invalid PDF in-use cross-reference entry")
        offset = int(entry[:10])
        if offsets and offset <= offsets[-1] or not data.startswith(f"{number} 0 obj\n".encode(), offset):
            raise ValueError("PDF cross-reference does not name the recorded object")
        offsets.append(offset)

    def object_at(number):
        if not 0 < number <= len(offsets):
            raise ValueError("invalid PDF object reference")
        start = offsets[number-1]
        stop = offsets[number] if number < len(offsets) else xref
        if not start < stop <= xref or not data[start:stop].rstrip().endswith(b"endobj"):
            raise ValueError("invalid PDF object boundaries")
        return data[start:stop]

    if b"/Type /Catalog /Pages 2 0 R" not in object_at(1):
        raise ValueError("PDF does not have the expected page catalog")
    tree = object_at(2)
    declared = re.search(rb"/Count\s+(\d+)", tree)
    kids = re.search(rb"/Kids\s*\[([^]]*)\]", tree)
    pages = [int(number) for number in re.findall(rb"(\d+) 0 R", kids[1])] if kids else []
    if not declared or not pages or len(pages) != int(declared[1]) or len(set(pages)) != len(pages):
        raise ValueError("invalid PDF page tree")
    sizes = []
    for number in pages:
        page = object_at(number)
        dims = re.search(rb"/MediaBox \[0 0 ([\d.]+) ([\d.]+)\]", page)
        contents = re.search(rb"/Contents (\d+) 0 R", page)
        if not dims or not contents or b"/Type /Page /Parent 2 0 R" not in page:
            raise ValueError("invalid PDF page dictionary")
        stream = object_at(int(contents[1]))
        header = re.search(rb"/Length (\d+) /Filter /FlateDecode >>\nstream\n", stream)
        if not header:
            raise ValueError("invalid PDF page content stream")
        begin, length = header.end(), int(header[1])
        decoder = zlib.decompressobj()
        content = decoder.decompress(stream[begin:begin+length], 16 * 1024**2)
        if not content or not decoder.eof or stream[begin+length:begin+length+11] != b"\nendstream\n":
            raise ValueError("invalid PDF page drawing data")
        size = tuple(float(value) for value in dims.groups())
        if not all(0 < value <= 4032 for value in size):
            raise ValueError("invalid PDF page size")
        sizes.append(size)
    return sizes
