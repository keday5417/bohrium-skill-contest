"""Standard-library raster drawing for the same scene used by the PDF exporter."""

from array import array
from functools import lru_cache
from math import ceil, cos, floor, hypot, pi, sin, sqrt
from pathlib import Path
import struct
import zlib

from deck import _image_geometry as image_dimensions


PNG = b"\x89PNG\r\n\x1a\n"
IDENTITY = (1, 0, 0, 1, 0, 0)


def _unpack(data, fmt, offset):
    return struct.unpack_from(">" + fmt, data, offset)


def _chunk(name, data):
    return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))


def _png_chunks(data):
    cursor = 8
    while cursor + 12 <= len(data):
        size, name = _unpack(data, "I4s", cursor)
        payload = data[cursor + 8:cursor + 8 + size]
        expected, = _unpack(data, "I", cursor + 8 + size)
        if zlib.crc32(name + payload) != expected:
            raise ValueError("invalid PNG chunk CRC")
        yield name, payload
        cursor += 12 + size
        if name == b"IEND":
            return
    raise ValueError("PNG has no IEND chunk")


def _paeth(left, up, corner):
    target = left + up - corner
    return min((left, up, corner), key=lambda value: abs(target - value))


def png_pixels(data):
    chunks = list(_png_chunks(data))
    if not chunks or chunks[0][0] != b"IHDR":
        raise ValueError("PNG has no image header")
    width, height, bits, color, compression, filtering, interlace = _unpack(chunks[0][1], "IIBBBBB", 0)
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color)
    if not (channels and bits in {1, 2, 4, 8, 16} and 0 < width * height <= 20_000_000):
        raise ValueError("unsupported PNG header or pixel limit")
    if compression or filtering or interlace or (bits < 8 and color not in {0, 3}):
        raise ValueError("unsupported PNG compression, depth or interlace")
    stride = (width * channels * bits + 7) // 8
    bpp = max(1, (bits * channels) // 8)
    body = b"".join(payload for name, payload in chunks if name == b"IDAT")
    palette = next((payload for name, payload in chunks if name == b"PLTE"), b"")
    alpha = next((payload for name, payload in chunks if name == b"tRNS"), b"")
    key = tuple(block[0] for block in struct.iter_unpack(">H", alpha)) if alpha and color in {0, 2} else None
    decoder = zlib.decompressobj()
    raw = decoder.decompress(body, (stride + 1) * height + 1)
    if len(raw) != (stride + 1) * height or not decoder.eof:
        raise ValueError("PNG scanline size mismatch")
    pixels = bytearray()
    prior = bytearray(stride)
    for offset in range(0, len(raw), stride + 1):
        kind = raw[offset]
        row = bytearray(raw[offset + 1:offset + 1 + stride])
        if kind > 4:
            raise ValueError("invalid PNG scanline filter")
        if kind:
            for i in range(stride):
                left, up, corner = (row[i-bpp] if i >= bpp else 0, prior[i], prior[i-bpp] if i >= bpp else 0)
                predictor = left if kind == 1 else up if kind == 2 else (left + up) // 2 if kind == 3 else _paeth(left, up, corner)
                row[i] = (row[i] + predictor) & 255
        prior = row
        if color == 6 and bits == 8:
            pixels.extend(row)
            continue
        if color == 2 and bits == 8 and not key:
            opaque = bytearray(b"\xff") * (width * 4)
            for c in range(3):
                opaque[c::4] = row[c::3]
            pixels.extend(opaque)
            continue
        if bits == 16:
            values = [n for (n,) in struct.iter_unpack(">H", row)]
        elif bits == 8:
            values = row
        else:
            mask = (1 << bits) - 1
            values = [(byte >> shift) & mask for byte in row for shift in range(8 - bits, -1, -bits)]
        maximum = (1 << bits) - 1
        for x in range(width):
            sample = values[x * channels:(x + 1) * channels]
            if color == 3:
                index = sample[0]
                if index * 3 + 3 > len(palette):
                    raise ValueError("invalid PNG palette index")
                pixels.extend(palette[index * 3:index * 3 + 3])
                pixels.append(alpha[index] if index < len(alpha) else 255)
                continue
            color_bytes = [n * 255 // maximum for n in sample]
            if color in {0, 4}:
                pixels.extend([color_bytes[0]] * 3)
            else:
                pixels.extend(color_bytes[:3])
            pixels.append(color_bytes[-1] if color in {4, 6} else 0 if tuple(sample) == key else 255)
    return width, height, bytes(pixels)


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
        self.scale = min(2, 2400 / max(width, height))
        self.width, self.height = ceil(width * self.scale), ceil(height * self.scale)
        self.matrix = (self.scale, 0, 0, -self.scale, 0, height * self.scale)
        self.pixels = bytearray(b"\xff") * (self.width * self.height * 3)

    def _span(self, y, left, right, color):
        left, right = max(0, ceil(left - .5)), min(self.width, ceil(right - .5))
        if right > left:
            start = (y * self.width + left) * 3
            self.pixels[start:start + (right-left) * 3] = color * (right-left)

    def fill(self, contours, color, matrix):
        matrix = compose(self.matrix, matrix)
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

    def image(self, x, y, w, h, data, crop, matrix):
        sw, sh, source = decoded_image(data)
        matrix = compose(self.matrix, matrix)
        corners = [_transform(matrix, u, v) for u in (x, x+w) for v in (y, y+h)]
        a, b, c, d, _, _ = matrix
        determinant = a*d - b*c
        if not determinant or not w or not h:
            return
        origin_x, origin_y = _transform(matrix, x, y+h)
        left, top, right, bottom = crop
        for py in range(max(0, floor(min(v for _, v in corners))), min(self.height, ceil(max(v for _, v in corners)))):
            for px in range(max(0, floor(min(u for u, _ in corners))), min(self.width, ceil(max(u for u, _ in corners)))):
                dx, dy = px + .5 - origin_x, py + .5 - origin_y
                u = (d*dx - c*dy) / (determinant*w)
                v = (b*dx - a*dy) / (determinant*h)
                if not 0 <= u < 1 or not 0 <= v < 1:
                    continue
                sx = min(sw-1, max(0, int((left + u*(1-left-right)) * sw)))
                sy = min(sh-1, max(0, int((top + v*(1-top-bottom)) * sh)))
                i, j = (sy * sw + sx) * 4, (py * self.width + px) * 3
                alpha = source[i+3]
                if alpha == 255:
                    self.pixels[j:j+3] = source[i:i+3]
                elif alpha:
                    for k in range(3):
                        self.pixels[j+k] = (alpha * source[i+k] + (255-alpha) * self.pixels[j+k] + 127) // 255

    def glyph(self, font, symbol, x, y, size, color, matrix):
        if symbol.isspace():
            return True
        if font is not None:
            outlines = glyph_contours(font, font.glyph(symbol))
            factor = size * font.scale / 1000
            self.fill(outlines, color, compose(matrix, (factor, 0, 0, factor, x, y)))
            return True
        code = _BITMAP.get(symbol.upper())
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
    size, fmt = (4, "II") if font.long_loc else (2, "HH")
    start, end = _unpack(loc, fmt, size * glyph)
    factor = 1 if font.long_loc else 2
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


# JPEG stores coefficients in zigzag order while the inverse transform uses row-major order.
_ZIGZAG = tuple(y*8+x for diag in range(15) for y in
                (range(min(diag, 7), max(-1, diag-8), -1) if diag % 2 == 0
                 else range(max(0, diag-7), min(diag, 7)+1)) for x in (diag-y,))
_DCT = tuple(tuple((1/sqrt(2) if k == 0 else 1)*cos((2*x+1)*k*pi/16)/2 for k in range(8)) for x in range(8))


class JPEGBits:
    def __init__(self, data):
        self.data, self.cursor = data, 0

    def get(self, count=1):
        value = 0
        for _ in range(count):
            value = (value << 1) | ((self.data[self.cursor // 8] >> (7-self.cursor % 8)) & 1)
            self.cursor += 1
        return value

    def signed(self, count):
        value = self.get(count)
        return value if not count or value >> (count-1) else value - (1 << count) + 1

    def symbol(self, book):
        code = 0
        for length in range(1, 17):
            code = (code << 1) | self.get()
            if (length, code) in book:
                return book[length, code]
        raise ValueError("invalid JPEG Huffman code")


def _scan_data(data, cursor):
    chunks, start = [], cursor
    while True:
        end = data.find(b"\xff", cursor)
        if end < 0:
            raise ValueError("JPEG has no end marker")
        cursor = end+1
        while data[cursor] == 255:
            cursor += 1
        tag = data[cursor]
        cursor += 1
        if tag == 0:
            continue
        chunks.append(data[start:end].replace(b"\xff\0", b"\xff"))
        if not 208 <= tag <= 215:
            return chunks, end
        start = cursor


def _read_codebooks(data, books):
    cursor = 0
    while cursor < len(data):
        key, = _unpack(data, "B", cursor)
        counts = data[cursor+1:cursor+17]
        book, code = {}, 0
        cursor += 17
        for length, count in enumerate(counts, 1):
            for _ in range(count):
                book[length, code] = data[cursor]
                cursor += 1
                code += 1
            code <<= 1
        books[key] = book


def _ac_block(coeffs, offset, bits, book, first, last, high, low, skip):
    if not high:
        if skip:
            return skip - 1
        index = first
        while index <= last:
            symbol = bits.symbol(book)
            run, size = divmod(symbol, 16)
            if size:
                index += run
                if index > last:
                    raise ValueError("JPEG AC run exceeds block")
                coeffs[offset+index] = bits.signed(size) << low
                index += 1
            elif run == 15:
                index += 16
            else:
                return (1 << run) + bits.get(run) - 1
        return 0
    increment = 1 << low
    index = first

    def refine(slot):
        coefficient = coeffs[slot]
        if bits.get() and not (abs(coefficient) & increment):
            coeffs[slot] += increment if coefficient > 0 else -increment

    if not skip:
        while index <= last:
            run, size = divmod(bits.symbol(book), 16)
            new = (increment if bits.get() else -increment) if size else 0
            if not size and run != 15:
                skip = (1 << run) + bits.get(run)
                break
            if not size:
                run = 16
            while index <= last:
                slot = offset + index
                if coeffs[slot]:
                    refine(slot)
                elif run == 0:
                    break
                else:
                    run -= 1
                index += 1
                if not new and not run:
                    break
            if new and index <= last:
                coeffs[offset+index] = new
                index += 1
    if skip:
        for index in range(index, last+1):
            if coeffs[offset+index]:
                refine(offset+index)
        skip -= 1
    return skip


def _decode_scan(scan, chunks, comps, books, restart, mcu_width, mcu_height, width, height, sampling, progressive):
    count = scan[0]
    selected = [(comps[scan[i]], scan[i+1] >> 4, 16 + (scan[i+1] & 15)) for i in range(1, 2*count, 2)]
    first, last, successive = scan[-3:]
    high, low = divmod(successive, 16)
    hs, vs = sampling
    across, down = mcu_width, mcu_height
    if count == 1:
        (h, v, _, _, _), _, _ = selected[0]
        across, down = ceil(width*h/(8*hs)), ceil(height*v/(8*vs))
    chunks = iter(chunks)
    bits, skip = None, 0
    for mcu in range(across*down):
        if mcu == 0 or (restart and mcu % restart == 0):
            bits = JPEGBits(next(chunks))
            predictors, skip = [0]*count, 0
        mx, my = mcu % across, mcu // across
        for i, ((h, v, _, stride, coeffs), dc_book, ac_book) in enumerate(selected):
            cols, rows = (h, v) if count != 1 else (1, 1)
            for by in range(rows):
                for bx in range(cols):
                    offset = ((my*rows+by)*stride + mx*cols+bx)*64
                    if first == 0:
                        if high:
                            coeffs[offset] |= bits.get() << low
                        else:
                            predictors[i] += bits.signed(bits.symbol(books[dc_book]))
                            coeffs[offset] = predictors[i] << low
                    if last:
                        start = max(1, first)
                        if not progressive:
                            # A baseline 0/0 symbol is the end-of-block code.
                            _baseline_ac(coeffs, offset, bits, books[ac_book])
                        else:
                            skip = _ac_block(coeffs, offset, bits, books[ac_book], start, last, high, low, skip)


def _baseline_ac(coeffs, offset, bits, book):
    index = 1
    while index < 64:
        run, size = divmod(bits.symbol(book), 16)
        if size:
            index += run
            if index >= 64:
                raise ValueError("JPEG AC run exceeds block")
            coeffs[offset+index] = bits.signed(size)
            index += 1
        elif run == 15:
            index += 16
        else:
            return
    return


def _clamp(value):
    return max(0, min(255, round(value)))


def _picture_plane(coeffs, stride, rows, quant):
    width = stride*8
    pixels = bytearray(width*8*rows)
    for block in range(stride*rows):
        content = coeffs[block*64:block*64+64]
        x0, y0 = (block % stride)*8, (block // stride)*8
        values = [0]*64
        for i, value in enumerate(content):
            values[_ZIGZAG[i]] = value * quant[i]
        if not any(content[1:]):
            scan = [bytes((_clamp(128+values[0]/8),))*8]*8
        else:
            half = [sum(values[row*8+f]*d[f] for f in range(8))
                    for row in range(8) for d in _DCT]
            scan = [bytes(_clamp(128+sum(half[f*8+col]*d[f] for f in range(8)))
                          for col in range(8)) for d in _DCT]
        for y, line in enumerate(scan):
            start = (y0+y)*width+x0
            pixels[start:start+8] = line
    return pixels


def _jpeg_pixels(data):
    _, (width, height) = image_dimensions(data)
    if width*height > 8_000_000:
        raise ValueError("JPEG exceeds standard-library raster pixel limit")
    cursor, restart, progressive = 2, 0, False
    quant, books, comps = {}, {}, {}
    while cursor < len(data):
        if data[cursor] != 255:
            raise ValueError("invalid JPEG segment")
        while data[cursor] == 255:
            cursor += 1
        marker = data[cursor]
        cursor += 1
        if marker == 217:
            break
        length, = _unpack(data, "H", cursor)
        body = data[cursor+2:cursor+length]
        cursor += length
        if length < 2:
            raise ValueError("invalid JPEG segment length")
        if marker in {192, 193, 194}:
            if body[0] != 8 or body[5] not in {1, 3}:
                raise ValueError("JPEG preview supports 8-bit gray and YCbCr images")
            definitions = [(ident, steps >> 4, steps & 15, q) for ident, steps, q in
                           struct.iter_unpack("BBB", body[6:])]
            hs, vs = max(row[1] for row in definitions), max(row[2] for row in definitions)
            if not all(1 <= min(row[1:3]) <= max(row[1:3]) <= 4 for row in definitions):
                raise ValueError("invalid JPEG component sampling")
            across, down = ceil(width/(8*hs)), ceil(height/(8*vs))
            comps = {key: (h, v, q, across*h, array("i", [0])*(across*h*down*v*64)) for key, h, v, q in definitions}
            progressive = marker == 194
        elif marker == 219:
            pos = 0
            while pos < len(body):
                precision, key = divmod(body[pos], 16)
                pos += 1
                quant[key] = _unpack(body, "64H" if precision else "64B", pos)
                pos += 128 if precision else 64
        elif marker == 196:
            _read_codebooks(body, books)
        elif marker == 221:
            restart, = _unpack(body, "H", 0)
        elif marker == 218:
            chunks, cursor = _scan_data(data, cursor)
            _decode_scan(body, chunks, comps, books, restart, across, down, width, height, (hs, vs), progressive)
    planes = [(h, v, stride*8, _picture_plane(coeffs, stride, down*v, quant[q]))
              for h, v, q, stride, coeffs in comps.values()]
    pixels = bytearray()
    for y in range(height):
        for x in range(width):
            values = [plane[(y*v//vs)*stride + x*h//hs] for h, v, stride, plane in planes]
            luma = values[0]
            if len(values) == 1:
                pixels.extend((luma, luma, luma, 255))
            else:
                cb, cr = values[1]-128, values[2]-128
                pixels.extend((_clamp(luma+1.402*cr), _clamp(luma-.344136*cb-.714136*cr), _clamp(luma+1.772*cb), 255))
    return width, height, bytes(pixels)


@lru_cache(maxsize=8)
def decoded_image(data):
    if data.startswith(PNG):
        return png_pixels(data)
    if data.startswith(b"\xff\xd8"):
        try:
            return _jpeg_pixels(data)
        except (IndexError, KeyError, StopIteration, UnboundLocalError, struct.error) as exc:
            raise ValueError("JPEG scan is malformed or unsupported in the raster preview") from exc
    raise ValueError("embedded standard-library preview supports PNG and JPEG")


def inspect_png(path):
    """Validate RGB preview scanlines without reconstructing millions of pixels.

    For a uniform image each PNG predictor has exactly one possible residual
    row given the first pixel. Compare those rows using native byte operations.
    """
    data = path.read_bytes()
    if not data.startswith(PNG) or not data.endswith(_chunk(b"IEND", b"")):
        raise ValueError("invalid PNG envelope")
    chunks = list(_png_chunks(data))
    if chunks[0][0] != b"IHDR" or len(chunks[0][1]) != 13:
        raise ValueError("invalid PNG header")
    w, h, depth, color, enc, filt, interlace = _unpack(chunks[0][1], "IIBBBBB", 0)
    if not 0 < w*h <= 20_000_000 or (depth, color, enc, filt, interlace) != (8, 2, 0, 0, 0):
        raise ValueError("expected a noninterlaced RGB preview")
    stride = 3*w + 1
    decoder = zlib.decompressobj()
    raw = decoder.decompress(b"".join(v for k, v in chunks if k == b"IDAT"), stride*h+1)
    if len(raw) != stride*h or not decoder.eof or decoder.unused_data:
        raise ValueError("invalid PNG pixel stream")
    rgb = raw[1:4]
    zero = bytes(3*w)
    half = bytes((v+1)//2 for v in rgb)
    full, sub = rgb*w, rgb + zero[3:]
    first = (full, sub, full, rgb + half*(w-1), sub)
    later = (full, sub, zero, half + zero[3:], zero)
    blank = True
    for i in range(0, len(raw), stride):
        kind = raw[i]
        if kind > 4:
            raise ValueError("invalid PNG filter")
        if blank and raw[i+1:i+stride] != (later if i else first)[kind]:
            blank = False
    if blank:
        raise ValueError("blank PNG preview")
    return w, h


class RasterCanvas:
    """Implement P04's slide drawing interface in PDF point coordinates."""

    def __init__(self, fonts, width, height, problems):
        self.fonts, self.width, self.height = fonts, width, height
        self.problems = problems
        self.surface = Raster(width, height)
        self.stack = [IDENTITY]

    def push(self, matrix):
        self.stack.append(compose(self.stack[-1], matrix))

    def pop(self):
        self.stack.pop()

    def _paint(self, points, fill, stroke, width):
        if fill is not None:
            self.surface.fill([points], fill, self.stack[-1])
        if stroke is not None:
            self.surface.stroke(points, stroke, width, self.stack[-1], close=True)

    def rect(self, box, fill=None, stroke=None, width=.6):
        x, y = box.x, self.height-box.y
        self._paint([(x,y), (x+box.w,y), (x+box.w,y-box.h), (x,y-box.h)], fill, stroke, width)

    def roundrect(self, box, fill, stroke, width):
        r = min(box.w, box.h)/6
        x, y = box.x, self.height-box.y-box.h
        corners = [(x+box.w-r,y+box.h-r), (x+r,y+box.h-r), (x+r,y+r), (x+box.w-r,y+r)]
        points = [(u+r*cos(t), v+r*sin(t)) for i, (u,v) in enumerate(corners)
                  for t in ((i*8+j)*pi/16 for j in range(9))]
        self._paint(points, fill, stroke, width)

    def ellipse(self, box, fill, stroke, width):
        points = [(box.x + box.w*(1+cos(t))/2, self.height-box.y-box.h*(1+sin(t))/2)
                  for t in (i*pi/32 for i in range(64))]
        self._paint(points, fill, stroke, width)

    def line(self, points, color, width=.7):
        self.surface.stroke([(x, self.height-y) for x,y in points], color, width, self.stack[-1])

    def line_text(self, chars, x, baseline):
        for symbol, style, key, advance in chars:
            if not self.surface.glyph(self.fonts.embedded.get(key), symbol, x, self.height-baseline,
                                      style.size, style.accent, self.stack[-1]):
                self.problems.add(f"PNG font lacks glyph U+{ord(symbol):04X}.")
            x += advance

    def image(self, box, data, crop):
        self.surface.image(box.x, self.height-box.y-box.h, box.w, box.h, data, crop, self.stack[-1])
