"""Conservative reader for simple PDF page trees and text-showing operators."""

import re
import zlib


REF = rb"(\d+)\s+\d+\s+R\b"
STRING = rb"\((?:\\.|[^()\\])*\)|<[0-9a-fA-F\s]+>"
SHOW = re.compile(rb"/([^\s/]+)\s+[-.\d]+\s+Tf\b|(" + STRING +
                  rb")\s*Tj\b|\[((?:" + STRING + rb"|[-+.\d\s])*)\]\s*TJ\b", re.S)


def _stream(obj):
    match = re.search(rb"\bstream\r?\n", obj)
    if not match or b"endstream" not in obj:
        return b""
    header = obj[:match.start()]
    data = obj[match.end():obj.rfind(b"endstream")]
    if b"/Filter" not in header:
        return data
    if b"/FlateDecode" not in header:
        return b""
    try:
        decoder = zlib.decompressobj()
        result = decoder.decompress(data, 16*1024*1024)
        return result if decoder.eof else b""
    except zlib.error:
        return b""


def _literal(token):
    if token.startswith(b"<"):
        digits = b"".join(token[1:-1].split())
        return bytes.fromhex((digits + b"0"*(len(digits)%2)).decode())
    def unescape(match):
        part = match[1]
        if part[:1] in b"01234567":
            return bytes([int(part, 8) % 256])
        return {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f",
                b"\r\n": b"", b"\n": b"", b"\r": b""}.get(part, part)
    return re.sub(rb"\\([0-7]{1,3}|\r\n|.)", unescape, token[1:-1], flags=re.S)


def _decode(token, mapping):
    data = _literal(token)
    if mapping:
        step = len(next(iter(mapping)))
        return "".join(mapping.get(data[i:i+step], "\ufffd") for i in range(0, len(data), step))
    if data.startswith((b"\xfe\xff", b"\xff\xfe")):
        return data.decode("utf-16", "replace")
    if b"\0" in data and len(data)%2 == 0:
        return data.decode("utf-16-be", "replace")
    try:
        return data.decode("utf-8")
    except UnicodeError:
        return data.decode("cp1252", "replace")


def _text(content, fonts):
    lines = []
    mapping = None
    for block in re.findall(rb"\bBT\b(.*?)\bET\b", content, re.S):
        line = []
        for name, single, array in SHOW.findall(block):
            if name:
                mapping = fonts.get(name)
            elif single:
                line.append(_decode(single, mapping))
            else:
                for token in re.findall(STRING + rb"|[-+]?(?:\d*\.)?\d+", array, re.S):
                    if token[:1] in (b"(", b"<"):
                        line.append(_decode(token, mapping))
                    elif float(token) <= -120:
                        line.append(" ")
        lines.append("".join(line))
    return "\n".join(lines)


def extract_pages(path):
    data = path.read_bytes()
    if not data.startswith(b"%PDF-") or b"/Encrypt " in data:
        raise ValueError("Unsupported or encrypted PDF")
    objects = dict(re.findall(rb"(\d+)\s+\d+\s+obj\b(.*?)\bendobj\b", data, re.S))
    headers = {key: obj.split(b"stream", 1)[0] for key, obj in objects.items()}
    pages = []
    seen = set()

    def visit(key):
        if key in seen:
            return
        seen.add(key)
        obj = headers.get(key, b"")
        if re.search(rb"/Type\s*/Page\b", obj):
            pages.append(obj)
        elif re.search(rb"/Type\s*/Pages\b", obj):
            kids = re.search(rb"/Kids\s*\[(.*?)\]", obj, re.S)
            for child in re.findall(REF, kids[1] if kids else b""):
                visit(child)

    root = re.search(rb"/Pages\s+" + REF, next((h for h in headers.values()
                     if re.search(rb"/Type\s*/Catalog\b", h)), b""))
    if root:
        visit(root[1])
    else:
        pages = [h for h in headers.values() if re.search(rb"/Type\s*/Page\b", h)]
    if not pages:
        raise ValueError("PDF page tree unavailable to standard-library reader")

    maps = {}
    for key, header in headers.items():
        ref = re.search(rb"/ToUnicode\s+" + REF, header)
        if ref:
            cmap = _stream(objects.get(ref[1], b""))
            maps[key] = {}
            for block in re.findall(rb"beginbfchar(.*?)endbfchar", cmap, re.S):
                for a, b in re.findall(rb"<([a-fA-F0-9]+)>\s*<([a-fA-F0-9]+)>", block):
                    maps[key][bytes.fromhex(a.decode())] = bytes.fromhex(b.decode()).decode("utf-16-be", "replace")
    result = []
    for page in pages:
        resources = re.search(rb"/Resources\s+" + REF, page)
        scope = headers.get(resources[1], b"") if resources else page
        fonts = {name: maps[key] for name, key in re.findall(rb"/([^\s/]+)\s+" + REF, scope) if key in maps}
        contents = re.search(rb"/Contents\s*(\[.*?\]|" + REF + rb")", page, re.S)
        refs = re.findall(REF, contents[1]) if contents else []
        result.append(_text(b"\n".join(_stream(objects.get(k, b"")) for k in refs), fonts))
    return result
