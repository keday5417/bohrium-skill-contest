"""Standard-library raster drawing for the same scene used by the PDF exporter."""

from functools import lru_cache
from math import ceil, cos, floor, hypot, pi, sin
from pathlib import Path
import struct
import zlib


PNG = b"\x89PNG\r\n\x1a\n"
IDENTITY = (1, 0, 0, 1, 0, 0)


def _unpack(data, fmt, offset):
    return struct.unpack_from(">" + fmt, data, offset)


def _chunk(name, data):
    return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))


def _transform(matrix, x, y):
    a, b, c, d, e, f = matrix
    return a * x + c * y + e, b * x + d * y + f


def compose(outer, inner):
    a, b, c, d, e, f = inner
    u, v = _transform(outer, e, f)
    p, q, r, s, _, _ = outer
    return p*a+r*b, q*a+s*b, p*c+r*d, q*c+s*d, u, v


def _rgb(color):
    return bytes(max(0, min(255, round(value * 255))) for value in color)


class Raster:
    def __init__(self, width, height):
        self.width, self.height = width, height
        self.pixels = bytearray(b"\xff") * (self.width * self.height * 3)

    def _span(self, y, left, right, color):
        left, right = max(0, ceil(left - .5)), min(self.width, ceil(right - .5))
        if right > left:
            start = (y * self.width + left) * 3
            self.pixels[start:start + (right-left) * 3] = color * (right-left)

    def fill(self, contours, color, matrix):
        self._fill([[_transform(matrix, x, y) for x, y in part] for part in contours], color)

    def _fill(self, contours, color):
        edges = [(ax, ay, bx, by) for path in contours if len(path) > 2
                 for (ax, ay), (bx, by) in zip(path, path[1:] + path[:1]) if ay != by]
        if not edges:
            return
        first = max(0, floor(min(min(ay, by) for _, ay, _, by in edges)))
        last = min(self.height, ceil(max(max(ay, by) for _, ay, _, by in edges)))
        ink = _rgb(color)
        for y in range(first, last):
            row = y + .5
            cuts = sorted(ax + (row-ay)*(bx-ax)/(by-ay) for ax, ay, bx, by in edges
                          if min(ay, by) <= row < max(ay, by))
            for left, right in zip(cuts[::2], cuts[1::2]):
                self._span(y, left, right, ink)

    def stroke(self, points, color, width, matrix, close=False):
        if close:
            points = points + points[:1]
        for (ax, ay), (bx, by) in zip(points, points[1:]):
            length = hypot(bx-ax, by-ay)
            if length:
                dx = (by-ay) * width / (2*length)
                dy = (ax-bx) * width / (2*length)
                self.fill([[(ax+dx, ay+dy), (bx+dx, by+dy), (bx-dx, by-dy), (ax-dx, ay-dy)]], color, matrix)

    def glyph(self, font, symbol, x, y, size, color, matrix):
        if symbol.isspace():
            return True
        if font is not None:
            outlines = glyph_contours(font, font.glyph(symbol))
            factor = size / font.units
            self.fill(outlines, color, compose(matrix, (factor, 0, 0, factor, x, y)))
            return True
        code = _BITMAP.get(symbol if symbol in _BITMAP else symbol.upper())
        if code is None:
            self.stroke([(x, y), (x + .72*size, y), (x + .72*size, y + .77*size),
                         (x, y + .77*size)], color, max(.3, size*.05), matrix, close=True)
            return False
        unit = size * .102
        for row, pattern in enumerate(code):
            bits = int(pattern, 32)
            for col in range(5):
                if bits & (16 >> col):
                    u, v = x + col*unit, y + (6-row)*unit
                    self.fill([[(u, v), (u+unit, v), (u+unit, v+unit), (u, v+unit)]], color, matrix)
        return True

    def downsample(self):
        """Average each 2x2 block in independent 16-bit lanes."""
        stride = self.width*3
        mask = int.from_bytes(b"\xff\x00"*(stride//2), "little")
        bias = int.from_bytes(b"\x02\x00"*(stride//2), "little")
        output = bytearray()
        for y in range(0,self.height,2):
            total = bias
            for j in (y,y+1):
                row = self.pixels[j*stride:(j+1)*stride]
                for offset in (0,3):
                    packed = bytearray(stride)
                    for i in range(3):
                        packed[2*i::6] = row[offset+i::6]
                    total += int.from_bytes(packed,"little")
            output.extend(((total>>2)&mask).to_bytes(stride,"little")[::2])
        self.width //= 2
        self.height //= 2
        self.pixels = output

    def write(self, path):
        stride = self.width * 3
        rows = (b"\0" + self.pixels[i:i + stride] for i in range(0, len(self.pixels), stride))
        header = struct.pack(">IIBBBBB", self.width, self.height, 8, 2, 0, 0, 0)
        Path(path).write_bytes(PNG + _chunk(b"IHDR", header) + _chunk(b"IDAT", zlib.compress(b"".join(rows), 6))
                               + _chunk(b"IEND", b""))


# Visual ASCII fallback when the environment has no readable TrueType face.
_BITMAP = dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.,:;!?-+/%()[]=<>_'\"#&*",
                   ("ehhvhhh uhhuhhu ehggghe uhhhhhu vgguggv vgguggg ehgnhhe hhhvhhh  e44444e 72222ic"
                    " hikokih ggggggv hrlhhhh hpljhhh ehhhhhe uhhuggg ehhhlid uhhukih fgge11u"
                    " v444444 hhhhhhe hhhhaa4 hhhhlla hhaaahh hhhaa44 v1248gv ehhjphe 4c4444e eh1248v u11211u"
                    " 26aiv22 vggu11u eguhhhe v124888 ehhehhe ehhe11e 0000044 0000448 0440440 0440448"
                    " 4444404 eh12404 000v000 004v400 11248gg pp248jj 2488842 8422248 e88888e e22222e"
                    " 00v0v00 2488421 842248g 000000v 4400000 aa00000 aavavaa cii4lin 04leul4").split() ))


_BITMAP.update({"•": "000eee0", "·": "0004400", "–": "000v000", "—": "000v000", "−": "000v000"})


def _short_coordinate(data, position, flags, short, repeat):
    value = 0
    values = []
    for flag in flags:
        if flag & short:
            value += data[position] * (1 if flag & repeat else -1)
            position += 1
        elif not flag & repeat:
            value += _unpack(data, "h", position)[0]
            position += 2
        values.append(value)
    return values, position


def _mid(left, right):
    return (left[0]+right[0])/2, (left[1]+right[1])/2, True


def _flatten(points):
    count = len(points)
    if count < 2:
        return []
    first, last = points[0], points[-1]
    start = first if first[2] else last if last[2] else _mid(last, first)
    path = [start[:2]]
    pending = None
    for point in points + [start]:
        if not point[2] and pending is None:
            pending = point
            continue
        end = point if point[2] else _mid(pending, point)
        if pending is None:
            path.append(end[:2])
        else:
            x, y = path[-1]
            for step in range(1, 7):
                t = step / 6
                s = 1 - t
                path.append((s*s*x + 2*s*t*pending[0] + t*t*end[0],
                             s*s*y + 2*s*t*pending[1] + t*t*end[1]))
        pending = None if point[2] else point
    return path


@lru_cache(maxsize=8192)
def glyph_contours(font, glyph, depth=0):
    if depth > 12:
        raise ValueError("font glyph components exceed preview recursion limit")
    loc = font.tables[b"loca"]
    long_loc = _unpack(font.tables[b"head"], "h", 50)[0]
    size, fmt = (4, "II") if long_loc else (2, "HH")
    start, end = _unpack(loc, fmt, size * glyph)
    factor = 1 if long_loc else 2
    data = font.tables[b"glyf"][start*factor:end*factor]
    if not data:
        return []
    count, = _unpack(data, "h", 0)
    if count < 0:
        cursor = 10
        contours = []
        while True:
            flags, component = _unpack(data, "HH", cursor)
            cursor += 4
            xy = bool(flags & 2)
            fmt = ("hh" if xy else "HH") if flags & 1 else ("bb" if xy else "BB")
            px, py = _unpack(data, fmt, cursor)
            cursor += 4 if flags & 1 else 2
            a, b, c, d = 1, 0, 0, 1
            if flags & 8:
                a = d = _unpack(data, "h", cursor)[0] / 16384
                cursor += 2
            elif flags & 64:
                a, d = (n/16384 for n in _unpack(data, "hh", cursor))
                cursor += 4
            elif flags & 128:
                a, b, c, d = (n/16384 for n in _unpack(data, "hhhh", cursor))
                cursor += 8
            if not xy:
                px = py = 0
            contours.extend([[_transform((a,b,c,d,px,py), x, y) for x, y in path]
                             for path in glyph_contours(font, component, depth+1)])
            if not flags & 32:
                return contours
    if not count:
        return []
    ends = _unpack(data, f"{count}H", 10)
    cursor = 12 + count*2 + _unpack(data, "H", 10 + count*2)[0]
    flags = []
    while len(flags) <= ends[-1]:
        flag = data[cursor]
        cursor += 1
        repeat = data[cursor] + 1 if flag & 8 else 1
        cursor += bool(flag & 8)
        flags.extend([flag] * repeat)
    xs, cursor = _short_coordinate(data, cursor, flags, 2, 16)
    ys, _ = _short_coordinate(data, cursor, flags, 4, 32)
    points = [(x, y, bool(flag & 1)) for x, y, flag in zip(xs, ys, flags)]
    return [_flatten(points[a:b+1]) for a, b in zip((0, *(end+1 for end in ends)), ends)]


def dashed(points, pattern):
    """Split in SVG user space, carrying dash phase across vertices."""
    if not pattern or not any(pattern):
        yield points
        return
    if min(pattern) < 0 or sum(pattern) < .01:
        raise ValueError("Invalid dash pattern")
    if len(pattern) % 2:
        pattern *= 2
    i, left = 0, pattern[0]
    for (x, y), (u, v) in zip(points, points[1:]):
        length = hypot(u-x, v-y)
        if not length:
            continue
        dx, dy = (u-x)/length, (v-y)/length
        while length > 1e-8:
            step = min(length, left)
            end = x + dx*step, y + dy*step
            if i % 2 == 0:
                yield [(x, y), end]
            length -= step
            left -= step
            x, y = end
            if left < 1e-8:
                i = (i+1) % len(pattern)
                left = pattern[i]


def cubic(path, controls):
    a, b = path[-1]
    c, d, e, f, g, h = controls
    count = min(160, max(8, ceil(2*(hypot(c-a,d-b)+hypot(e-c,f-d)+hypot(g-e,h-f))**.5)))
    for i in range(1, count+1):
        t = i/count
        s = 1-t
        path.append((s**3*a + 3*s*s*t*c + 3*s*t*t*e + t**3*g,
                     s**3*b + 3*s*s*t*d + 3*s*t*t*f + t**3*h))



class Face:
    def __init__(self, path):
        data = path.read_bytes()
        self.tables = {}
        for i in range(_unpack(data, "H", 4)[0]):
            tag, _, offset, size = _unpack(data, "4sIII", 12+16*i)
            self.tables[tag] = data[offset:offset+size]
        self.units = _unpack(self.tables[b"head"], "H", 18)[0]
        cmap = self.tables[b"cmap"]
        for i in range(_unpack(cmap, "H", 2)[0]):
            platform, code, pos = _unpack(cmap, "HHI", 4+8*i)
            if platform in (0, 3) and _unpack(cmap, "H", pos)[0] == 4:
                self.map = cmap[pos:]
                return
        raise ValueError("No BMP mapping")

    @lru_cache(maxsize=4096)
    def glyph(self, symbol):
        data, code = self.map, ord(symbol)
        count = _unpack(data, "H", 6)[0]//2
        for i in range(count):
            if code <= _unpack(data, "H", 14+2*i)[0]:
                pos = 16+2*count+2*i
                start = _unpack(data, "H", pos)[0]
                if code < start:
                    return 0
                delta = _unpack(data, "h", pos+2*count)[0]
                pos += 4*count
                offset = _unpack(data, "H", pos)[0]
                if offset:
                    code = _unpack(data, "H", pos+offset+2*(code-start))[0]
                return (code+delta) % 65536 if code else 0
        return 0


@lru_cache(maxsize=2)
def faces(bold):
    options = [("/System/Library/Fonts/Supplemental/Arial", " Bold"),
               ("/usr/share/fonts/truetype/liberation2/LiberationSans", "-Bold"),
               ("/usr/share/fonts/truetype/liberation/LiberationSans", "-Bold"),
               ("/usr/share/fonts/truetype/dejavu/DejaVuSans", "-Bold")]
    paths = [base+(suffix if bold else "-Regular" if "Liberation" in base else "")+".ttf"
             for base, suffix in options]
    paths.append("/System/Library/Fonts/Supplemental/Arial Unicode.ttf")
    result = []
    for path in paths:
        try:
            result.append(Face(Path(path)))
        except (OSError, KeyError, ValueError, struct.error):
            continue
    return result


_BITMAP.update(dict(zip("abcdefghijklmnopqrstuvwxyz",
    ("00e1fhf gguhhhu 00ehghe 11fhhhf 00ehvge 34e4444 0fhhf1e gguhhhh 40c444e "
     "202222c gghkoki c44444e 00qllll 00uhhhh 00ehhhe 0uhhugg 0fhhf11 00mpggg "
     "00fge1u 44e4443 00hhhhf 00hhha4 00hhhla 00ha4ah 0hhhf1e 00v248v").split())))
_BITMAP.update({"≤":"124840v", "≥":"g84240v", "|":"4444444", "$":"4fke5u4",
                "@":"ehnllge", "\\":"gg84211", "^":"4ah0000", "`":"8400000",
                "{":"3448443", "}":"o44244o", "~":"000di00"})


def render_svg(source, target, dpi=144):
    """Consume the SVG parser's drawing instructions directly, before PDF serialization."""
    from drawing import _export_element, _xml_svg, _numeric_list, _font_run
    root = _xml_svg(Path(source).read_bytes())
    x, y, w, h = _numeric_list(root.get("viewBox"))
    factor = dpi/96
    width_px,height_px = ceil(w*factor),ceil(h*factor)
    samples = 2 if width_px*height_px <= 6000000 else 1
    canvas = Raster(width_px*samples,height_px*samples)
    factor *= samples
    matrix = (factor, 0, 0, factor, -x*factor, -y*factor)
    fonts, missing = {}, set()
    commands = _export_element(root, {"fill": "black", "stroke": "none"}, fonts)
    stack, paths = [], []
    fill = stroke = (0, 0, 0)
    width, pattern, cap, join = 1, [], 0, 0
    for command in commands:
        *args, op = command.split()
        if op == "q":
            stack.append((matrix, fill, stroke, width, pattern, cap, join))
        elif op == "Q":
            matrix, fill, stroke, width, pattern, cap, join = stack.pop()
        elif op == "cm":
            matrix = compose(matrix, map(float, args))
        elif op == "rg":
            fill = tuple(map(float, args))
        elif op == "RG":
            stroke = tuple(map(float, args))
        elif op == "w":
            width = float(args[0])
        elif op == "d":
            pattern = list(map(float, command.split("]")[0][1:].split()))
        elif op == "J":
            cap = int(args[0])
        elif op == "j":
            join = int(args[0])
        elif op == "m":
            paths.append([tuple(map(float, args))])
        elif op == "l":
            paths[-1].append(tuple(map(float, args)))
        elif op == "c":
            cubic(paths[-1], list(map(float, args)))
        elif op == "h":
            paths[-1].append(paths[-1][0])
        elif op == "re":
            x, y, w, h = map(float, args)
            paths.append([(x,y), (x+w,y), (x+w,y+h), (x,y+h), (x,y)])
        elif op in ("B", "f", "S"):
            if op != "S":
                canvas.fill(paths, fill, matrix)
            if op != "f" and width:
                for path in paths:
                    for part in dashed(path, pattern):
                        canvas.stroke(part, stroke, width, matrix)
                        dots = part if cap == 1 else part[1:-1] if join == 1 else []
                        for a, b in dots:
                            canvas.fill([[(a+cos(i*pi/8)*width/2, b+sin(i*pi/8)*width/2)
                                          for i in range(16)]], stroke, matrix)
            paths.clear()
        elif op == "Tf":
            key, size = args[0][1:], float(args[1])
            bold = key == "F2"
            digits = 4 if key == "F6" else 2
            chars = fonts[key]
        elif op == "Tm":
            text_matrix = compose(matrix, map(float, args))
        elif op == "Tj":
            encoded, cursor = args[0][1:-1], 0
            for i in range(0, len(encoded), digits):
                symbol = chars[int(encoded[i:i+digits], 16)]
                font = next((face for face in faces(bold) if face.glyph(symbol)), None)
                advance = size * _font_run(symbol, bold)[2]/1000
                if font:
                    glyph = font.glyph(symbol)
                    metrics = min(glyph, _unpack(font.tables[b"hhea"], "H", 34)[0]-1)
                    native = _unpack(font.tables[b"hmtx"], "H", 4*metrics)[0]
                    scale = advance * font.units / (native * size) if native and size else 1
                else:
                    scale = advance / (.59 * size) if size else 1
                position = compose(text_matrix, (scale, 0, 0, 1, cursor, 0))
                if not canvas.glyph(font, symbol, 0, 0, size, fill, position):
                    missing.add(symbol)
                cursor += advance
        elif op not in ("BT", "ET", "BDC", "EMC"):
            raise ValueError(f"Unknown SVG drawing operation {op}")
    if samples == 2:
        canvas.downsample()
    canvas.write(target)
    glyph_contours.cache_clear()
    return sorted(missing)
