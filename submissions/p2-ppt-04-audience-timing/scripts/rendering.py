"""Render the saved PPTX, with an Office exporter and an independent OOXML renderer."""

from bisect import bisect_left
from dataclasses import dataclass
from hashlib import sha256
from itertools import groupby
from pathlib import Path, PurePosixPath
import math
import os
import posixpath
import re
import shutil
import struct
import subprocess
import tempfile
import unicodedata
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile
from urllib.parse import unquote
import zlib

from raster import RasterCanvas, inspect_png, glyph_contours, decoded_image


NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "c": "http://schemas.openxmlformats.org/drawingml/2006/chart",
}
EMU = 12700
RGB = tuple[float, float, float]
WHITE = (1., 1., 1.)
INK = (.12, .16, .22)
TRACK = (.83, .87, .91)
ACCENTS = ["4472C4", "ED7D31", "70AD47", "8064A2", "5B9BD5", "A5A5A5"]
DEFAULT_THEME = {"dk1": "172433", "dk2": "46576B", "lt1": "FFFFFF", "lt2": "EFF4FA",
                 **{f"accent{i}": color for i, color in enumerate(ACCENTS, 1)}}
COLOR_MAP = {"tx1": "dk1", "tx2": "dk2", "bg1": "lt1", "bg2": "lt2"}
PNG = b"\x89PNG\r\n\x1a\n"
PDF_MAGIC = b"%PDF-"


def probe_renderers():
    tools = {key: shutil.which(key) for key in ("soffice", "libreoffice", "pdftoppm", "pdfinfo", "pdftotext", "pdffonts")}
    if os.environ.get("PATH") and not tools["soffice"] and not tools["libreoffice"]:
        tools["soffice"] = shutil.which("/Applications/LibreOffice.app/Contents/MacOS/soffice")
    return {"tools": tools, "stdlib_pdf": True, "stdlib_png": True}


def _digest(path):
    digest = sha256()
    with Path(path).open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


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


class Package:
    def __init__(self, archive):
        self.archive = archive
        self.roots = {}
        self.edges = {}
        self.presentation = next((target for role, target in self.rels("").values()
                                  if role == "officeDocument"), "ppt/presentation.xml")
        presentation = self.xml(self.presentation)
        size = _first(presentation, "p:sldSz")
        self.width = _measure(size, "cx")
        self.height = _measure(size, "cy")
        if not (0 < self.width <= 4000 and 0 < self.height <= 4000):
            raise ValueError("invalid slide canvas")
        self.slides = [self.rels(self.presentation)[node.attrib[f"{{{NS['r']}}}id"]][1]
                       for node in _all(presentation, "p:sldIdLst/p:sldId")]
        if not self.slides:
            raise ValueError("deck has no slides")

    def read(self, part, limit=32 * 1024 * 1024):
        if self.archive.getinfo(part).file_size > limit:
            raise ValueError(f"part exceeds preview size limit: {part}")
        return self.archive.read(part)

    def xml(self, part):
        if not part:
            return None
        if part not in self.roots:
            self.roots[part] = ET.fromstring(self.read(part, 8 * 1024 * 1024))
        return self.roots[part]

    def rels(self, part):
        if part not in self.edges:
            directory, filename = posixpath.split(part)
            sidecar = posixpath.join(directory, "_rels", filename + ".rels")
            links = {}
            if sidecar in self.archive.namelist():
                for edge in self.xml(sidecar):
                    target = edge.get("Target", "")
                    if edge.get("TargetMode", "").casefold() == "external":
                        continue
                    target = unquote(target)
                    resolved = posixpath.normpath(posixpath.join(directory, target)).lstrip("/")
                    links[edge.get("Id")] = (edge.get("Type", "").rsplit("/", 1)[-1], resolved)
            self.edges[part] = links
        return self.edges[part]

    def linked(self, part, kind):
        return next((target for role, target in self.rels(part).values() if role == kind), "")

    def by_id(self, part, relation):
        return self.rels(part).get(relation, ("", ""))[1]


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
        base = f"/PFOURA+{self.name}"
        descriptor = pdf.add(f"<< /Type /FontDescriptor /FontName {base} /Flags 32 /FontBBox [{box}] "
                             f"/ItalicAngle 0 /Ascent {ascent} /Descent {descent} /CapHeight {round(ascent*.8)} "
                             f"/StemV 80 /FontFile2 {font} 0 R >>")
        cids = b"\0\0" + b"".join(struct.pack(">H", glyph) for _, glyph in self.used.values())
        cid_map = pdf.stream(zlib.compress(cids), "/Filter /FlateDecode")
        widths = " ".join(str(self.width(glyph)) for _, glyph in self.used.values())
        descendant = pdf.add(f"<< /Type /Font /Subtype /CIDFontType2 /BaseFont {base} "
                             f"/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> "
                             f"/FontDescriptor {descriptor} 0 R /CIDToGIDMap {cid_map} 0 R /W [1 [{widths}]] >>")
        mapping = [f"<{code:04X}> <{symbol.encode('utf-16-be').hex().upper()}>" for symbol, (code, _) in self.used.items()]
        cmap = ["/CIDInit /ProcSet findresource begin", "12 dict begin", "begincmap",
                "/CIDSystemInfo << /Registry (Adobe) /Ordering (Identity) /Supplement 0 >> def",
                "/CMapName /PFourUnicode def /CMapType 2 def",
                "1 begincodespacerange <0000> <FFFF> endcodespacerange"]
        for offset in range(0, len(mapping), 100):
            segment = mapping[offset:offset + 100]
            cmap.extend([f"{len(segment)} beginbfchar", *segment, "endbfchar"])
        cmap += ["endcmap", "CMapName currentdict /CMap defineresource pop", "end", "end"]
        unicode_map = pdf.stream("\n".join(cmap).encode("ascii"))
        return pdf.add(f"<< /Type /Font /Subtype /Type0 /BaseFont {base} /Encoding /Identity-H "
                       f"/DescendantFonts [{descendant} 0 R] /ToUnicode {unicode_map} 0 R >>")


_FONT_PATHS = {
    "L": ("/System/Library/Fonts/Supplemental/Arial.ttf",
          "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf"),
    "B": ("/System/Library/Fonts/Supplemental/Arial Bold.ttf",
          "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf"),
    "X": ("/System/Library/Fonts/Supplemental/Arial Unicode.ttf", "/Library/Fonts/Arial Unicode.ttf",
          "/System/Library/Fonts/Hiragino Sans GB.ttc", "/System/Library/Fonts/STHeiti Light.ttc",
          "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
          "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf", "/usr/share/fonts/truetype/arphic/uming.ttc"),
}


class Fonts:
    def __init__(self, issues):
        self.issues = issues
        self.embedded = {}
        self.used = set()
        for key, paths in _FONT_PATHS.items():
            for path in map(Path, paths):
                if path.is_file():
                    try:
                        self.embedded[key] = TrueType(path)
                        break
                    except (OSError, ValueError, KeyError, struct.error):
                        continue

    def pick(self, symbol, bold):
        key = "B" if bold else "L"
        for candidate in (key, "L", "X"):
            font = self.embedded.get(candidate)
            if font is not None:
                glyph = font.glyph(symbol)
                if glyph:
                    return candidate, font.width(glyph)
        if ord(symbol) < 256 or symbol in "–—•…€":
            return ("Hb" if bold else "H"), 280 if symbol.isspace() else 540
        if ord(symbol) < 0x10000:
            if unicodedata.east_asian_width(symbol) in ("W", "F"):
                self.issues.add("CJK predefined PDF font requires a compatible viewer font.")
                return "C", 1000
        self.issues.add(f"Preview font lacks glyph U+{ord(symbol):04X}.")
        return "H", 540

    def encode(self, font, text):
        self.used.add(font)
        if font in self.embedded:
            return "".join(f"{self.embedded[font].code(symbol):04x}" for symbol in text)
        if font == "C":
            return text.encode("utf-16-be").hex()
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
            else:
                name = "Helvetica-Bold" if key == "Hb" else "Helvetica"
                refs[key] = pdf.add(f"<< /Type /Font /Subtype /Type1 /BaseFont /{name} /Encoding /WinAnsiEncoding >>")
        return refs

    def names(self):
        names = {"H": "Helvetica", "Hb": "Helvetica-Bold", "C": "STSong-Light"}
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
        scheme = _first(theme, "a:themeElements/a:clrScheme")
        for item in ([] if scheme is None else scheme):
            if len(item):
                self.colors[_local(item)] = item[0].get("lastClr") or item[0].get("val")
        for node in mappings:
            if node is not None:
                self.mapping.update(node.attrib)

    def paint(self, node, fallback=None):
        if node is None or _first(node, "a:noFill") is not None:
            return fallback
        fill = _first(node, "a:solidFill")
        fill = node if fill is None else fill
        for color in fill:
            name, val = _local(color), color.get("val", "")
            if name == "schemeClr":
                base = _rgb(self.colors.get(self.mapping.get(val, val)), fallback)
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
                if _local(effect) in {"tint", "lumOff"}:
                    base = tuple(min(1, item + (1 - item) * ratio) for item in base)
                if _local(effect) in {"shade", "lumMod"}:
                    base = tuple(max(0, item * ratio) for item in base)
            return base
        return fallback


@dataclass(frozen=True)
class Style:
    size: float
    bold: bool
    accent: RGB


class Canvas:
    def __init__(self, pdf, fonts, width, height, problems):
        self.pdf, self.fonts, self.width, self.height = pdf, fonts, width, height
        self.content, self.images = [], {}
        self.problems = problems

    def _append(self, content):
        self.content.append(content)

    def push(self, matrix):
        self._append("q " + " ".join(f"{n:.8f}" for n in matrix) + " cm")

    def pop(self):
        self._append("Q")

    def rect(self, box, fill=None, stroke=None, width=0.6):
        if fill is None and stroke is None:
            return
        x, y, w, h = box.x, self.height - box.y - box.h, box.w, box.h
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
        self._append(f"q {_colors(fill, stroke, width)} {path} {_paint_op(fill, stroke)} Q")

    def ellipse(self, box, fill, stroke, width):
        if fill is None and stroke is None:
            return
        x, y, rx, ry = box.x + box.w / 2, self.height - box.y - box.h / 2, box.w / 2, box.h / 2
        u, v = rx * .55228475, ry * .55228475
        path = f"{x+rx:.3f} {y:.3f} m "
        points = ((x+rx, y+v, x+u, y+ry, x, y+ry), (x-u,y+ry,x-rx,y+v,x-rx,y),
                  (x-rx,y-v,x-u,y-ry,x,y-ry), (x+u,y-ry,x+rx,y-v,x+rx,y))
        for coords in points:
            path += " ".join(f"{n:.3f}" for n in coords) + " c "
        self._append("q " + _colors(fill, stroke, width) + " " + path + _paint_op(fill, stroke) + " Q")

    def line(self, points, color=INK, width=0.7):
        path = " ".join(f"{x:.3f} {self.height - y:.3f} {'l' if index else 'm'}"
                        for index, (x, y) in enumerate(points))
        self._append(f"q {_colors(None, color, width)} {path} S Q")

    def char(self, symbol, style):
        font, width = self.fonts.pick(symbol, style.bold)
        return symbol, style, font, width * style.size / 1000

    def line_text(self, chars, x, baseline):
        for (style, font), part in groupby(chars, lambda item: (item[1], item[2])):
            group = list(part)
            text = self.fonts.encode(font, "".join(item[0] for item in group))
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


def _png_chunks(data):
    point = len(PNG)
    while point + 12 <= len(data):
        size, name = _unpack(data, "I4s", point)
        payload = data[point + 8:point + 8 + size]
        if point + 12 + size > len(data):
            raise ValueError("truncated PNG chunk")
        expected, = _unpack(data, "I", point + 8 + size)
        if zlib.crc32(name + payload) != expected:
            raise ValueError("invalid PNG chunk checksum")
        yield name, payload
        point += 12 + size
        if name == b"IEND":
            return
    raise ValueError("PNG has no IEND chunk")


def _png_image(pdf, data):
    items = list(_png_chunks(data))
    header = items[0][1]
    width, height, depth, color, _, _, interlace = _unpack(header, "IIBBBBB", 0)
    if not 0 < width * height <= 20_000_000 or interlace or depth != 8:
        raise ValueError("PNG preview supports noninterlaced 8-bit images up to 20 megapixels")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color)
    if not channels:
        raise ValueError("unsupported PNG color type")
    body = b"".join(content for name, content in items if name == b"IDAT")
    indexed = next((content for name, content in items if name == b"PLTE"), b"")
    transparency = next((content for name, content in items if name == b"tRNS"), b"")
    space = "/DeviceGray" if color in (0, 4) else "/DeviceRGB"
    if color == 3:
        if not indexed:
            raise ValueError("PNG indexed colors require a palette")
        space = f"[/Indexed /DeviceRGB {len(indexed)//3 - 1} <{indexed.hex()}>]"
    params = f"/DecodeParms << /Predictor 15 /Colors {channels} /BitsPerComponent 8 /Columns {width} >>"
    extra = ""
    if color in (4, 6) or transparency:
        stride = width * channels
        decoder = zlib.decompressobj()
        raw = decoder.decompress(body, (stride + 1) * height + 1)
        if len(raw) != (stride + 1) * height or not decoder.eof:
            raise ValueError("PNG pixel data expands beyond its dimensions")
        payload, alpha = bytearray(), bytearray()
        up = bytearray(stride)
        for row in range(height):
            start = row * (stride + 1)
            kind = raw[start]
            current = bytearray(raw[start + 1:start + 1 + stride])
            for column in range(stride):
                left = current[column - channels] if column >= channels else 0
                top = up[column]
                corner = up[column - channels] if column >= channels else 0
                if kind == 1:
                    predictor = left
                elif kind == 2:
                    predictor = top
                elif kind == 3:
                    predictor = (left + top) // 2
                elif kind == 4:
                    base = left + top - corner
                    predictor = min((left, top, corner), key=lambda item: abs(base - item))
                else:
                    predictor = 0
                current[column] = (current[column] + predictor) % 256
            up = current
            for column in range(0, stride, channels):
                pixel = current[column:column + channels]
                if color in (4, 6):
                    payload.extend(pixel[:-1])
                    alpha.append(pixel[-1])
                else:
                    payload.extend(pixel)
                    if color == 3:
                        alpha.append(transparency[pixel[0]] if pixel[0] < len(transparency) else 255)
                    else:
                        key = bytes(transparency[1::2])
                        alpha.append(0 if bytes(pixel) == key else 255)
        body = zlib.compress(payload)
        params = ""
        mask = pdf.stream(zlib.compress(alpha), f"/Type /XObject /Subtype /Image /Width {width} /Height {height} "
                          "/ColorSpace /DeviceGray /BitsPerComponent 8 /Filter /FlateDecode")
        extra = f"/SMask {mask} 0 R"
    return pdf.stream(body, f"/Type /XObject /Subtype /Image /Width {width} /Height {height} /ColorSpace {space} "
                      f"/BitsPerComponent 8 /Filter /FlateDecode {params} {extra}")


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


def _match_placeholder(shape, parents):
    role = _role(shape)
    if role is None:
        return None
    kind, index = role
    matching = [candidate for candidate in parents if _role(candidate) is not None]
    if index is not None:
        exact = next((candidate for candidate in matching if _role(candidate)[1] == index), None)
        if exact is not None:
            return exact
    return next((candidate for candidate in matching if _role(candidate)[0] == kind or
                 {_role(candidate)[0], kind} <= {"title", "ctrTitle"}), None)


def _style(theme, node, default):
    size = _number(_attribute(node, "sz"), default.size * 100) / 100
    bold = _attribute(node, "b")
    return Style(min(200, max(5, size)), default.bold if bold is None else bold in ("1", "true"),
                 theme.paint(node, default.accent))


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
                chars.append(canvas.char("\n", p_style))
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
        lines = [chars] if _attribute(body_props, "wrap") == "none" else list(_wrap(_tokens(chars), available))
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
        default = Style(28 if kind in {"title", "ctrTitle"} else 18, kind in {"title", "ctrTitle"},
                        theme.paint(_first(shape, "p:style/a:fontRef"), INK))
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
    if holder is None:
        return []
    points = _all(holder, ".//c:pt")
    return [(_first(point, "c:v").text or "") for point in sorted(points, key=lambda item: int(item.get("idx", "0")))
            if _first(point, "c:v") is not None]


def _label(value):
    return f"{value:.4g}"


def _draw_chart(canvas, chart, box, theme):
    plot = _first(chart, "c:chart/c:plotArea")
    found = None if plot is None else next((node for node in plot if _local(node) in {"barChart", "lineChart"}), None)
    if found is None:
        raise ValueError("preview supports native bar, column and line chart objects")
    horizontal = _attribute(_first(found, "c:barDir"), "val") == "bar"
    line = _local(found) == "lineChart"
    if _attribute(_first(found, "c:grouping"), "val") in {"stacked", "percentStacked"}:
        canvas.problems.add("Preview displays stacked chart series as grouped series.")
    series = _all(found, "c:ser")
    cats = _cache_values(series[0], "cat") if series else []
    values = [[_number(value) for value in _cache_values(item, "val")] for item in series]
    names = [next(iter(_cache_values(item, "tx")), "") for item in series]
    count = max((len(row) for row in values), default=0)
    flattened = [value for row in values for value in row]
    if not count or not flattened:
        raise ValueError("chart caches have no numeric observations")
    if count > 32 or len(values) > 8:
        canvas.problems.add("Dense chart labels can require Office preview review.")
    axis = _first(plot, "c:valAx/c:scaling")
    low = _number(_attribute(_first(axis, "c:min"), "val"), min([0, *flattened]))
    high = _number(_attribute(_first(axis, "c:max"), "val"), max([0, *flattened]))
    if high <= low:
        high = low + 1
    title = _markup(_first(chart, "c:chart/c:title"))
    if title:
        canvas.text(title, box.x + 4, box.y + 14, 12, bold=True, align="ctr", width=box.w - 8)
    legend_space = 17 if any(names) else 0
    area = Box(box.x + (max(54, min(100, box.w*.23)) if horizontal else 42),
               box.y + (25 if title else 7), box.w - (max(64, min(110, box.w*.25)) if horizontal else 54),
               box.h - (25 if title else 7) - 28 - legend_space)
    if min(area.h, area.w) < 15:
        raise ValueError("chart frame is too small to render")
    palette = [theme.paint(_first(node, "c:spPr"), _rgb(theme.colors.get(f"accent{i%6 + 1}"), INK))
               for i, node in enumerate(series)]

    def scaled(value):
        return (max(low, min(high, value)) - low)/(high - low)

    for tick in range(5):
        ratio = tick / 4
        value = _label(low + (high - low) * ratio)
        if horizontal:
            x = area.x + area.w * ratio
            canvas.line([(x, area.y), (x, area.y + area.h)], TRACK)
            canvas.text(value, x - 15, area.y + area.h + 12, align="ctr", width=30)
        else:
            y = area.y + area.h * (1 - ratio)
            canvas.line([(area.x, y), (area.x + area.w, y)], TRACK)
            canvas.text(value, area.x - 39, y + 3, align="r", width=33)

    step = (area.h if horizontal else area.w) / count
    band = step * .73 / len(values)
    for i in range(count):
        caption = cats[i] if i < len(cats) else str(i + 1)
        if horizontal:
            y = area.y + (i + .5) * step
            canvas.text(caption, box.x + 2, y + 3, 8, align="r", width=area.x - box.x - 6)
        else:
            x = area.x + i * step
            canvas.text(caption, x, area.y + area.h + 12, 8, align="ctr", width=step)
    for series_index, row in enumerate(values):
        color = palette[series_index]
        if line:
            path = [(area.x + (i+.5)*step, area.y + area.h*(1 - scaled(value))) for i, value in enumerate(row)]
            if len(path) > 1:
                canvas.line(path, color, 1.7)
            for x, y in path:
                canvas.ellipse(Box(x-2.4, y-2.4, 4.8, 4.8), color, None, .5)
            continue
        for i, value in enumerate(row):
            start, end = sorted((scaled(0), scaled(value)))
            bar = i * step + step * .135 + series_index * band
            rect = (Box(area.x + start*area.w, area.y + bar, max(.2, (end-start)*area.w), max(.2, band - 1))
                    if horizontal else Box(area.x + bar, area.y + (1-end)*area.h,
                                           max(.2, band - 1), max(.2, (end-start)*area.h)))
            canvas.rect(rect, color)
    if legend_space:
        item = area.w / len(values)
        for index, name in enumerate(names):
            if name:
                x = area.x + index * item
                y = box.y + box.h - 13
                canvas.rect(Box(x, y - 6, 8, 8), palette[index])
                canvas.text(name, x + 12, y + 1, 8)


def _shapes(root):
    tree = _first(root, "p:cSld/p:spTree")
    return [] if tree is None else [node for node in tree if _local(node) not in {"nvGrpSpPr", "grpSpPr", "extLst"}]


def _picture(package, canvas, part, fill, box):
    relation = _attribute(_first(fill, "a:blip"), f"{{{NS['r']}}}embed")
    image_path = package.by_id(part, relation)
    if not image_path:
        raise ValueError("picture has no embedded relationship")
    src_rect = _first(fill, "a:srcRect")
    crop = [_number(_attribute(src_rect, side)) / 100000 for side in "ltrb"]
    canvas.image(box, package.read(image_path), crop)


def _background(package, parts, theme, canvas):
    box = Box(0, 0, package.width, package.height)
    for part in parts:
        bg = _first(package.xml(part), "p:cSld/p:bg")
        if bg is None:
            continue
        props = _first(bg, "p:bgPr")
        fill = theme.paint(props, theme.paint(_first(bg, "p:bgRef"), WHITE))
        gradient = _first(props, "a:gradFill")
        if gradient is not None:
            canvas.problems.add("Preview simplifies gradient background to its first stop.")
            fill = theme.paint(_first(gradient, "a:gsLst/a:gs"), fill)
        canvas.rect(box, fill)
        image = _first(props, "a:blipFill")
        if image is not None:
            try:
                _picture(package, canvas, part, image, box)
            except (ValueError, KeyError, struct.error, zlib.error) as exc:
                canvas.problems.add(f"Preview could not render background image: {exc}")
        return
    canvas.rect(box, WHITE)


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
            box, change = _position(default)
        if box is None:
            canvas.problems.add(f"Preview omits a {kind} object without supported geometry.")
            continue
        rotation = _number(_attribute(change, "rot")) / 60000
        if rotation:
            theta = -math.radians(rotation)
            u, v = math.cos(theta), math.sin(theta)
            cx, cy = box.x + box.w / 2, canvas.height - box.y - box.h / 2
            canvas.push((u, v, -v, u, cx - u*cx + v*cy, cy - v*cx - u*cy))
        try:
            if kind in {"sp", "cxnSp"}:
                _draw_shape(canvas, node, box, theme, default)
            elif kind == "pic":
                _picture(package, canvas, part, _first(node, "p:blipFill"), box)
            elif kind == "graphicFrame":
                contents = _first(node, "a:graphic/a:graphicData")
                chart = _first(contents, "c:chart")
                table = _first(contents, "a:tbl")
                if table is not None:
                    _draw_table(canvas, table, box, theme)
                elif chart is not None:
                    target = package.by_id(part, chart.get(f"{{{NS['r']}}}id"))
                    _draw_chart(canvas, package.xml(target), box, theme)
                else:
                    raise ValueError("unsupported graphic-frame payload")
            elif kind == "grpSp":
                _draw_group(package, canvas, part, node, box, change, theme, inherited, depth)
            else:
                raise ValueError(f"unsupported {kind} object")
        except (ValueError, KeyError, struct.error, zlib.error, ET.ParseError) as exc:
            canvas.problems.add(f"Preview could not fully render {kind}: {exc}")
        if rotation:
            canvas.pop()


class PreviewCanvas(RasterCanvas, Canvas):
    """Share character metrics and paragraph layout with the PDF canvas."""


def _draw_slides(deck, path, raster=False):
    problems = set()
    with ZipFile(deck) as archive:
        package = Package(archive)
        pdf = PDF()
        fonts = Fonts(problems)
        canvases = []
        for number, part in enumerate(package.slides, 1):
            layout_part = package.linked(part, "slideLayout")
            master_part = package.linked(layout_part, "slideMaster")
            theme_part = package.linked(master_part, "theme")
            slide, layout, master = (package.xml(item) for item in (part, layout_part, master_part))
            theme = Theme(package.xml(theme_part), _first(master, "p:clrMap"),
                          _first(layout, "p:clrMapOvr/a:overrideClrMapping"),
                          _first(slide, "p:clrMapOvr/a:overrideClrMapping"))
            canvas = (PreviewCanvas(fonts, package.width, package.height, problems) if raster
                      else Canvas(pdf, fonts, package.width, package.height, problems))
            _background(package, (part, layout_part, master_part), theme, canvas)
            base, arrangement = _shapes(master), _shapes(layout)
            if (_attribute(slide, "showMasterSp", "1") not in {"0", "false"}
                    and _attribute(layout, "showMasterSp", "1") not in {"0", "false"}):
                _draw_tree(package, canvas, master_part, base, theme, [], inherited=True)
            _draw_tree(package, canvas, layout_part, arrangement, theme, base, inherited=True)
            _draw_tree(package, canvas, part, _shapes(slide), theme, arrangement + base)
            if raster:
                canvas.surface.write(path / f"slide-{number:03}.png")
            else:
                canvases.append(canvas)
        if raster:
            return len(package.slides), [], sorted(problems)
        refs = fonts.resources(pdf)
        for canvas in canvases:
            canvas.finish(refs)
        pdf.save(path)
        return len(package.slides), fonts.names(), sorted(problems)


def _invoke(command, timeout):
    process = subprocess.run([str(argument) for argument in command], capture_output=True, check=False,
                             stdin=subprocess.DEVNULL, timeout=timeout, env={**os.environ, "LC_ALL": "C"})
    if process.returncode:
        detail = (process.stderr or process.stdout).decode("utf-8", errors="backslashreplace")
        raise ValueError(f"{Path(command[0]).name} exit {process.returncode}: {' '.join(detail.split())[:400]}")
    return process.stdout


def _signature(path, expected):
    with path.open("rb") as stream:
        return stream.read(len(expected)) == expected


def _pdf_pages(path):
    data = path.read_bytes()
    if not data.startswith(PDF_MAGIC) or not data.rstrip().endswith(b"%%EOF"):
        raise ValueError("invalid PDF envelope")
    xref = re.search(rb"startxref\s+(\d+)\s+%%EOF\s*$", data)
    if not xref or int(xref[1]) >= len(data):
        raise ValueError("invalid PDF cross-reference")
    # P04 emits ordinary page dictionaries. Ignore binary stream payloads.
    dictionaries = re.sub(rb"\bstream\r?\n.*?\bendstream\b", b"", data, flags=re.S)
    count = len(re.findall(rb"/Type\s*/Page\b", dictionaries))
    if not count:
        raise ValueError("no readable PDF pages")
    return count


def _inspect_pdf(pdf, package, tools, checks, issues):
    checks["pdf_pages"] = _pdf_pages(pdf)
    if checks["pdf_pages"] != len(package.slides):
        raise ValueError("PDF page count differs from PPTX")
    if tools["pdfinfo"]:
        try:
            stats = _invoke([tools["pdfinfo"], "-f", "1", "-l", len(package.slides), pdf], 20)
            dimensions = re.findall(rb"^Page\s+\d+\s+size:\s*([\d.]+)\s*x\s*([\d.]+)\s+pts", stats, re.M)
            if dimensions and any(abs(float(w) - package.width) > 1 or abs(float(h) - package.height) > 1
                                  for w, h in dimensions):
                issues.append(("render_page_size", "PDF page sizes differ from the PPTX slide canvas."))
            elif len(dimensions) == len(package.slides):
                checks["pdf_canvas_matches"] = True
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            issues.append(("render_pdfinfo", str(exc)))
    if tools["pdftotext"]:
        try:
            bbox = _invoke([tools["pdftotext"], "-enc", "UTF-8", "-bbox-layout", pdf, "-"], 35)
            root = ET.fromstring(bbox)
            outside = []
            words = 0
            missing = []
            title_failures = []
            pages = root.findall(".//{*}page")
            for number, page in enumerate(pages, 1):
                width, height = float(page.get("width")), float(page.get("height"))
                page_words = page.findall(".//{*}word")
                if number <= len(package.slides):
                    expected = _title(package.xml(package.slides[number - 1]))
                    if expected and expected not in _anchor("".join(word.text or "" for word in page_words)):
                        title_failures.append(number)
                for word in page_words:
                    words += 1
                    if any(unicodedata.category(ch) == "Co" or ch == "\ufffd" for ch in word.text or ""):
                        missing.append(number)
                    x1, x2, y1, y2 = [float(word.get(label)) for label in ("xMin", "xMax", "yMin", "yMax")]
                    if min(x1, y1) < -1 or x2 > width + 1 or y2 > height + 1:
                        outside.append(number)
            checks["pdf_words"] = words
            checks["pdf_words_outside_canvas"] = sorted(set(outside))
            checks["pdf_title_anchor_failures"] = title_failures
            if outside:
                issues.append(("render_text_outside", f"Rendered words exceed the slide canvas on pages {sorted(set(outside))}."))
            if missing:
                issues.append(("render_text_encoding", f"Rendered PDF contains unresolved characters on pages {sorted(set(missing))}."))
            if title_failures:
                issues.append(("render_title_anchor", f"Rendered PDF is missing slide title anchors on pages {title_failures}."))
            if len(pages) != len(package.slides):
                issues.append(("render_text_page_count", "PDF text inspection returned a different number of pages than the PPTX."))
            expected_text = any(_markup(package.xml(part)).strip() for part in package.slides)
            if not words and expected_text:
                issues.append(("render_empty_text", "The PDF has no extractable words despite visible PPTX text."))
        except (OSError, ValueError, TypeError, ET.ParseError, subprocess.TimeoutExpired) as exc:
            issues.append(("render_bounds_unverified", str(exc)))



def _check_pngs(paths, package):
    if len(paths) != len(package.slides):
        raise ValueError("PNG count differs from PPTX")
    for path in paths:
        w, h = inspect_png(path)
        if min(w, h) < 160 or abs(w * package.height / (h * package.width) - 1) > .025:
            raise ValueError(f"unexpected preview dimensions {w}x{h}")


def _anchor(text):
    return "".join(symbol.casefold() for symbol in text if symbol.isalnum())


def _title(root):
    for shape in _shapes(root):
        name = _attribute(_first(shape, "p:nvSpPr/p:cNvPr"), "name")
        role = _role(shape)
        if name == "P04 title" or role and role[0] in {"title", "ctrTitle"}:
            return _anchor(_markup(shape))[:48]
    return ""


def render_deck(deck, out, mode="auto", timeout=100):
    """Export PDF and per-slide PNG from the actual PPTX bytes and bind them by hash."""
    deck, out = Path(deck).resolve(), Path(out).resolve()
    probe = probe_renderers()
    tools = probe["tools"]
    native = tools["soffice"] or tools["libreoffice"]
    result = {"status": "unavailable", "engine": None, "mode": mode, "tools": tools, "pdf": None,
              "pngs": [], "page_count": None, "deck_sha256": None, "artifacts": [], "checks": {},
              "uncertainty": [], "engine_notes": [], "font_families": [], "fidelity": None}

    def issue(code, detail):
        result["uncertainty"].append({"code": code, "message": str(detail).replace("\ufffd", "[U+FFFD]"),
                                      "evidence_strength": "unverified_or_missing"})

    try:
        result["deck_sha256"] = _digest(deck)
        if mode not in {"auto", "native", "stdlib", "off"}:
            raise ValueError(f"unknown renderer selection {mode}")
        if mode == "off":
            issue("render_disabled", "Render was explicitly disabled.")
            return result
        if not native and mode == "native":
            issue("office_renderer_missing", "LibreOffice/soffice is unavailable.")
            return result
        out.mkdir(parents=True, exist_ok=True)
        with ZipFile(deck) as archive, tempfile.TemporaryDirectory(prefix=".p04-render-", dir=out) as temp:
            package = Package(archive)
            result["page_count"] = len(package.slides)
            stage = Path(temp)
            pdf = stage / "export.pdf"
            warnings = []
            notes = result["engine_notes"]
            if native and mode != "stdlib" and (tools["pdftoppm"] or mode == "native"):
                try:
                    profile = (stage / "office-profile").as_uri()
                    settings = 'pdf:impress_pdf_Export:{"ExportHiddenSlides":{"type":"boolean","value":"true"}}'
                    _invoke([native, f"-env:UserInstallation={profile}", "--headless", "--convert-to",
                             settings, "--outdir", stage, deck], timeout)
                    created = stage / (deck.stem + ".pdf")
                    if not created.is_file() or not _signature(created, PDF_MAGIC):
                        raise ValueError("Office exporter did not create a valid PDF header")
                    if created != pdf:
                        created.replace(pdf)
                    if _pdf_pages(pdf) != len(package.slides):
                        raise ValueError("Office PDF page count mismatch")
                    result["engine"] = "libreoffice"
                    result["fidelity"] = "office_export"
                    if tools["pdffonts"]:
                        try:
                            font_data = _invoke([tools["pdffonts"], pdf], 20).decode("utf-8", errors="backslashreplace")
                            result["font_families"] = [line.split()[0] for line in font_data.splitlines()[2:] if line.split()]
                        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                            warnings.append(("render_font_probe", str(exc)))
                except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
                    if mode == "native":
                        raise
                    warnings.append(("office_export_failed", str(exc)))

            def standard_pdf():
                pages, fonts, problems = _draw_slides(deck, pdf)
                result.update(engine="stdlib-ooxml-pdf", font_families=fonts,
                              fidelity="OOXML preview with available fonts and simplified Office effects.")
                notes.append(result["fidelity"])
                result["checks"]["stdlib_pages"] = pages
                for problem in problems:
                    if problem.startswith(("Preview simplifies", "Dense chart", "CJK predefined")):
                        notes.append(problem)
                    else:
                        warnings.append(("stdlib_render_limitation", problem))

            if result["engine"] is None:
                standard_pdf()
            pngs = []
            if tools["pdftoppm"]:
                try:
                    _invoke([tools["pdftoppm"], "-r", "105", "-png", pdf, stage / "slide"], 55)
                    candidates = sorted(stage.glob("slide-*.png"), key=lambda f: int(f.stem.split("-")[-1]))
                    _check_pngs(candidates, package)
                    pngs = candidates
                    result["png_engine"] = "pdftoppm"
                except (OSError, ValueError, struct.error, zlib.error, subprocess.TimeoutExpired) as exc:
                    notes.append(f"pdftoppm fallback: {exc}")
            if not pngs:
                if result["engine"] == "libreoffice" and mode == "auto":
                    standard_pdf()
                folder = stage / "raster"
                folder.mkdir()
                try:
                    count, _, problems = _draw_slides(deck, folder, raster=True)
                    candidates = [folder / f"slide-{i+1:03}.png" for i in range(count)]
                    _check_pngs(candidates, package)
                    pngs = candidates
                    result["png_engine"] = "stdlib_png"
                    notes.append("PNG drawn directly from saved PPTX using system TrueType outlines.")
                    for problem in problems:
                        if problem not in notes and ("stdlib_render_limitation", problem) not in warnings:
                            warnings.append(("stdlib_render_limitation", problem))
                except (OSError, ValueError, IndexError, struct.error, zlib.error) as exc:
                    warnings.append(("render_png_failed", str(exc)))
                finally:
                    glyph_contours.cache_clear()
                    decoded_image.cache_clear()
            result["checks"]["png_pages"] = len(pngs)
            _inspect_pdf(pdf, package, tools, result["checks"], warnings)
            if _digest(deck) != result["deck_sha256"]:
                raise ValueError("PPTX changed during export")
            destination = out / "presentation.pdf"
            pdf.replace(destination)
            result["pdf"] = destination.name
            result["artifacts"].append({"path": destination.name, "sha256": _digest(destination)})
            if pngs:
                preview_dir = out / "previews"
                preview_dir.mkdir(exist_ok=True)
                for index, source in enumerate(pngs, 1):
                    image = preview_dir / f"slide-{index:03}.png"
                    source.replace(image)
                    relative = image.relative_to(out).as_posix()
                    result["pngs"].append(relative)
                    result["artifacts"].append({"path": relative, "sha256": _digest(image)})
                for stale in preview_dir.glob("slide-*.png"):
                    if stale.relative_to(out).as_posix() not in result["pngs"]:
                        stale.unlink()
            for code, detail in warnings:
                if code in {"office_export_failed", "render_font_probe", "render_pdfinfo", "render_bounds_unverified"}:
                    notes.append(f"{code}: {detail}")
                else:
                    issue(code, detail)
            result["status"] = "partial" if result["uncertainty"] else "complete"
    except (OSError, ValueError, KeyError, ET.ParseError, BadZipFile, struct.error, zlib.error, subprocess.TimeoutExpired) as exc:
        result["status"] = "partial" if result["pdf"] else "failed"
        issue("render_failed", str(exc))
    return result


def verify_render(deck, out, report):
    """Verify the recorded render state, local artifact paths and file signatures."""
    errors = []
    if not isinstance(report, dict):
        return ["render report is missing or invalid"]
    if report.get("status") not in {"complete", "partial", "unavailable", "failed"}:
        errors.append("render report has an invalid status")
    try:
        if _digest(deck) != report.get("deck_sha256"):
            errors.append("render report deck fingerprint does not match")
    except OSError as exc:
        errors.append(f"render source deck cannot be read: {exc}")
    if report.get("status") in {"unavailable", "failed"}:
        if report.get("pdf") or report.get("pngs") or not report.get("uncertainty"):
            errors.append("unavailable or failed rendering requires a reason and no published preview")
        return errors
    try:
        with ZipFile(deck) as archive:
            if report.get("page_count") != len(Package(archive).slides):
                errors.append("render report page count does not match the PPTX")
    except (OSError, ValueError, KeyError, ET.ParseError, BadZipFile) as exc:
        errors.append(f"cannot independently count PPTX slides: {exc}")
    root = Path(out).resolve()
    items = report.get("artifacts")
    pngs = report.get("pngs")
    pdf = report.get("pdf")
    if not isinstance(items, list) or not isinstance(pngs, list) or not isinstance(pdf, str):
        return errors + ["render report artifact fields have the wrong types"]
    expected = [pdf, *pngs]
    paths = [item.get("path") for item in items if isinstance(item, dict)]
    if paths != expected or len(paths) != len(set(str(path) for path in paths)):
        errors.append("render report has inconsistent artifact paths")
    if report.get("status") == "complete" and (report.get("uncertainty")
            or len(pngs) != report.get("page_count")
            or pngs != [f"previews/slide-{i+1:03}.png" for i in range(len(pngs))]):
        errors.append("render marked complete with gaps in its checks")
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            continue
        relative = PurePosixPath(item["path"])
        if relative.is_absolute() or ".." in relative.parts:
            errors.append("render artifact path escapes the output directory")
            continue
        path = (root / relative).resolve()
        if not path.is_relative_to(root):
            errors.append("render artifact resolves outside the output directory")
            continue
        try:
            if _digest(path) != item.get("sha256"):
                errors.append(f"render artifact fingerprint differs: {relative}")
            if item["path"] == pdf and _pdf_pages(path) != report.get("page_count"):
                errors.append(f"rendered PDF page count mismatch: {relative}")
            elif item["path"] in pngs:
                inspect_png(path)
        except (OSError, ValueError, struct.error, zlib.error) as exc:
            errors.append(f"cannot verify render artifact {relative}: {exc}")
    return errors
