"""Bounded, local-only first-sheet and PDF text readers for evidence lookup."""

import posixpath
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
import zipfile
import zlib

LIMIT = 24 << 20


def sheet_rows(path):
    with zipfile.ZipFile(path) as book:
        def xml(name):
            if book.getinfo(name).file_size > LIMIT:
                raise ValueError("Worksheet part exceeds size limit")
            data = book.read(name)
            if b"<!DOCTYPE" in data.upper():
                raise ValueError("Unexpected worksheet declaration")
            return ET.fromstring(data)

        sheet = "xl/worksheets/sheet1.xml"
        if "xl/_rels/workbook.xml.rels" in book.namelist():
            first = xml("xl/workbook.xml").find(".//{*}sheet")
            rid = next(v for k, v in first.items() if k.split("}")[-1] == "id")
            rel = next(r for r in xml("xl/_rels/workbook.xml.rels") if r.get("Id") == rid)
            sheet = posixpath.normpath(posixpath.join("xl", rel.attrib["Target"])).lstrip("/")
            if not sheet.startswith("xl/worksheets/"):
                raise ValueError("Unsupported first worksheet target")

        def string(node):
            return "".join(t.text or "" for t in node.findall(".//{*}t"))

        shared = []
        if "xl/sharedStrings.xml" in book.namelist():
            shared = [string(i) for i in xml("xl/sharedStrings.xml").findall("{*}si")]
        rows = {}
        budget = LIMIT
        for row in xml(sheet).findall(".//{*}sheetData/{*}row"):
            number = int(row.get("r", len(rows)+1))
            cells = {}
            for cell in row.findall("{*}c"):
                index = len(cells)+1
                if cell.get("r"):
                    index = 0
                    for c in re.match("[A-Z]+", cell.get("r")).group():
                        index = index*26 + ord(c)-64
                value = cell.findtext("{*}v", "")
                if cell.get("t") == "s":
                    if int(value) < 0:
                        raise ValueError("Negative shared string index")
                    value = shared[int(value)]
                elif cell.get("t") == "inlineStr":
                    value = string(cell)
                if not 1 <= index <= 16384 or index in cells:
                    raise ValueError("Invalid worksheet column")
                budget -= len(value)
                cells[index] = " ".join(value.splitlines())
            if cells:
                budget -= max(cells)
                if budget < 0 or number < 1 or number in rows:
                    raise ValueError("Oversize or invalid worksheet")
                rows[str(number)] = [cells.get(i, "") for i in range(1, max(cells)+1)]
        if not rows:
            raise ValueError("Empty first worksheet")
        return rows


def xlsx(path):
    try:
        return sheet_rows(path)
    except (zipfile.BadZipFile, ET.ParseError, RuntimeError, KeyError, StopIteration, AttributeError,
            IndexError, zlib.error, OverflowError) as exc:
        raise ValueError(f"Cannot read first worksheet: {exc}") from exc


_STRING = rb"\((?:\\[\s\S]|[^()\\])*\)|<[a-fA-F0-9\s]+>"
_SHOW = re.compile(rb"(" + _STRING + rb"|\[(?:[^\[\]]*)\])\s*T[jJ]\b")


def decode_string(token):
    if token.startswith(b"<"):
        digits = b"".join(token[1:-1].split())
        raw = bytes.fromhex((digits + b"0"*(len(digits)%2)).decode())
    else:
        def unescape(match):
            c = match[1]
            if c.isdigit():
                return bytes([int(c, 8) % 256])
            return {b"n":b"\n", b"r":b"\r", b"t":b"\t", b"b":b"\b", b"f":b"\f",
                    b"\n":b"", b"\r":b"", b"\r\n":b""}.get(c, c)
        raw = re.sub(rb"\\([0-7]{1,3}|\r\n|[\s\S])", unescape, token[1:-1])
    if raw.startswith((b"\xfe\xff", b"\xff\xfe")):
        return raw.decode("utf-16", "replace")
    try:
        return raw.decode()
    except UnicodeError:
        return raw.decode("cp1252", "replace")


def stream_text(obj):
    if b"/Subtype /Image" in obj:
        return ""
    parts = re.split(rb"\bstream[ \t]*(?:\r\n?|\n)", obj, maxsplit=1)
    if len(parts) < 2:
        return ""
    header, data = parts
    data = data.split(b"endstream", 1)[0]
    if b"FlateDecode" in header:
        try:
            decoder = zlib.decompressobj()
            data = decoder.decompress(data, LIMIT)
            if not decoder.eof:
                return ""
        except zlib.error:
            return ""
    actual = re.findall(rb"/ActualText\s*(<FEFF[0-9A-Fa-f]+>)", data)
    if actual:
        return "\n".join(map(decode_string, actual))
    return "\n".join("".join(decode_string(t) for t in re.findall(_STRING, m[1]))
                     for m in _SHOW.finditer(data))


def fallback_pages(data):
    objects = {m[1]: m[2] for m in re.finditer(rb"(\d+)\s+\d+\s+obj\b(.*?)endobj", data, re.S)}
    refs = rb"(\d+)\s+\d+\s+R"
    seen = set()

    def walk(key):
        if key in seen:
            raise ValueError("Repeated PDF page reference")
        seen.add(key)
        obj = objects.get(key, b"")
        children = re.search(rb"/Kids\s*\[(.*?)\]", obj, re.S)
        if children:
            for child in re.findall(refs, children[1]):
                yield from walk(child)
        else:
            contents = re.search(rb"/Contents\s*(\[.*?\]|\d+\s+\d+\s+R)", obj, re.S)
            yield "\n".join(stream_text(objects.get(i,b"")) for i in re.findall(refs, contents[1])) if contents else ""

    root = next((m[1] for obj in objects.values() if (m := re.search(rb"/Pages\s+"+refs, obj))), None)
    if root:
        pages = list(walk(root))
        if any(pages):
            return pages
        seen.clear()
    pages = [k for k,v in objects.items() if re.search(rb"/Type\s*/Page\b",v)]
    if pages:
        return [text for key in pages for text in walk(key)]
    return ["\n".join(stream_text(obj) for obj in objects.values()) if objects else stream_text(data)]


def pdf_pages(path):
    tool = shutil.which("pdftotext")
    if tool:
        try:
            proc = subprocess.run([tool, "-layout", "-enc", "UTF-8", str(path), "-"],
                                  capture_output=True, timeout=20)
            if not proc.returncode and proc.stdout.strip():
                return proc.stdout.decode("utf-8", "replace").split("\f"), "pdftotext"
        except (OSError, subprocess.TimeoutExpired):
            pass
    if path.stat().st_size > 4*LIMIT:
        raise ValueError("PDF exceeds fallback limit")
    return fallback_pages(path.read_bytes()), "stdlib_pdf"


def locate(inspection, query, limit):
    from model import pointer

    def leaves(data, anchor="#"):
        if isinstance(data, (dict, list)):
            for key, value in (data.items() if isinstance(data, dict) else enumerate(data)):
                yield from leaves(value, pointer(anchor, key))
        else:
            yield anchor, str(data)

    def lines(doc):
        fmt = doc["source"]["format"]
        if fmt == "json" and "json" in doc:
            yield from leaves(doc["json"])
        elif fmt == "xlsx":
            for index, cells in doc.get("rows", {}).items():
                yield "row:"+index, "\t".join(cells)
        elif fmt == "pdf":
            for index, page in enumerate(doc.get("pages", []), 1):
                yield f"page:{index}", " ".join(page.split())
        elif fmt in {"txt", "md", "markdown", "csv", "tsv"}:
            for index, line in enumerate(doc.get("text","").splitlines(), 1):
                yield f"line:{index}", line

    if not query.strip() or limit < 1:
        raise ValueError("Supply a nonempty query and positive limit")
    hits = []
    pattern = re.compile(re.escape(query.strip()), re.I)
    for doc in inspection["documents"]:
        source = doc["source"]
        for anchor, line in lines(doc):
            match = pattern.search(line)
            if match:
                hits.append(dict(source_id=source["source_id"], file=source["path"], locator=anchor,
                                 snippet=line[max(0,match.start()-120):match.end()+180]))
                if len(hits) >= limit:
                    return hits
    return hits
