"""Page-oriented evidence extraction for text documents and simple PDFs."""

from pathlib import Path
import re
import shutil
import subprocess
import zlib

from inputs import TABLE_FORMATS, check_text, read_table, folded


# Read literal strings, including escaped delimiters and balanced parentheses.
TOKEN = re.compile(rb'\\(?:[0-7]{1,3}|\r\n|.)|[()]', re.S)
ESCAPES = {b'n': b'\n', b'r': b'\r', b't': b'\t', b'b': b'\b', b'f': b'\f',
           b'\n': b'', b'\r': b'', b'\r\n': b''}


def literal(data, start):
    value = bytearray()
    depth, last = 1, start
    for match in TOKEN.finditer(data, start):
        value.extend(data[last:match.start()])
        token, last = match[0], match.end()
        if token.startswith(b"\\"):
            code = token[1:]
            value.extend(bytes([int(code, 8) % 256]) if code.isdigit() else ESCAPES.get(code, code))
        else:
            depth += 1 if token == b"(" else -1
            if not depth:
                return bytes(value), last
            value.extend(token)
    raise ValueError("Unterminated PDF string")


def stream_text(data):
    lines, parts = [], []
    scanner = re.compile(rb'%[^\r\n]*|\(|<[0-9A-Fa-f\s]+>|\[|\bT[jJ]\b')
    pos = 0
    while True:
        match = scanner.search(data, pos)
        if not match:
            break
        token, pos = match[0], match.end()
        if token.startswith(b"%"):
            continue
        if token == b"[":
            parts.clear()
        elif token in (b"Tj", b"TJ"):
            lines.append("".join(parts if token == b"TJ" else parts[-1:]))
            parts.clear()
        else:
            if token == b"(":
                raw, pos = literal(data, pos)
            else:
                digits = b"".join(token[1:-1].split())
                raw = bytes.fromhex((digits + b"0" * (len(digits) % 2)).decode())
            try:
                parts.append(raw.decode("utf-16" if raw.startswith((b"\xfe\xff", b"\xff\xfe")) else "utf-8"))
            except UnicodeDecodeError:
                parts.append(raw.decode("cp1252", "replace"))
    return "\n".join(lines)


def simple_pdf(raw):
    objects = {m[1]: m[2] for m in re.finditer(rb"(\d+)\s+\d+\s+obj\b(.*?)endobj", raw, re.S)}
    refs = re.compile(rb"(\d+)\s+\d+\s+R")
    seen = set()

    def pages(key):
        if key in seen:
            raise ValueError("Repeated PDF page reference")
        seen.add(key)
        body = objects.get(key, b"")
        kids = re.search(rb"/Kids\s*\[(.*?)\]", body, re.S)
        if kids:
            for child in refs.findall(kids[1]):
                yield from pages(child)
        elif re.search(rb"/Type\s*/Page\b", body):
            contents = re.search(rb"/Contents\s*(\[.*?\]|\d+\s+\d+\s+R)", body, re.S)
            yield [objects.get(k, b"") for k in refs.findall(contents[1])] if contents else []

    root = re.search(rb"/Pages\s+(\d+)\s+\d+\s+R", raw)
    groups = list(pages(root[1])) if root else []
    if not groups:
        groups = [group for key, body in objects.items() if re.search(rb"/Type\s*/Page\b", body)
                  for group in pages(key)]
    if not groups:
        groups = [[body] for body in objects.values() if b"stream" in body] or [[raw]]

    def extract(body):
        match = re.search(rb"\bstream[ \t]*(?:\r\n?|\n)(.*?)\r?\n?endstream", body, re.S)
        if not match or b"/Subtype /Image" in body[:match.start()]:
            return ""
        header, data = body[:match.start()], match[1]
        if b"/FlateDecode" in header:
            decoder = zlib.decompressobj()
            try:
                data = decoder.decompress(data, 32_000_000)
            except zlib.error as exc:
                raise ValueError("Invalid PDF Flate stream") from exc
            if not decoder.eof:
                raise ValueError("Truncated or oversized PDF stream")
        elif b"/Filter" in header:
            return ""
        actual = re.findall(rb"/ActualText\s*<FEFF([0-9A-Fa-f]+)>", data)
        if actual:
            return "\n".join(bytes.fromhex(item.decode()).decode("utf-16-be") for item in actual)
        return stream_text(data)

    return ["\n".join(map(extract, group)) for group in groups]


def document_pages(raw, file):
    if Path(file).suffix.lower() != ".pdf":
        text = raw.decode("utf-8-sig")
        check_text(text, file)
        return [text]
    if not raw.startswith(b"%PDF-"):
        raise ValueError(f"{file}: invalid PDF header")
    tool = shutil.which("pdftotext")
    if tool:
        try:
            result = subprocess.run([tool, "-layout", "-enc", "UTF-8", "-", "-"],
                                    input=raw, capture_output=True, timeout=15)
            if result.returncode == 0 and result.stdout.strip():
                return result.stdout.decode("utf-8").removesuffix("\f").split("\f")
        except (OSError, subprocess.TimeoutExpired, UnicodeError):
            pass
    return simple_pdf(raw)


def ranked_rows(path, sheet, row_key, query):
    """Rank original cells and compact, page-local line spans. Never bind search text."""
    phrase = folded(query).casefold()
    terms = set(re.sub(r"(?<=\w)=(?=\d)", " ", phrase).split())
    if not terms:
        raise ValueError("Empty normalized query")

    def matches(value):
        text = folded(value).casefold()
        return {t for t in terms if (t in text if len(t) > 1 and not t.isdecimal()
                                    else re.search(r"(?<!\w)" + re.escape(t) + r"(?!\w)", text))}

    def score(value, coverage, width=1):
        text = folded(value).casefold()
        return (len(coverage), len(matches(value)), phrase in text, text == phrase, -width)

    raw, suffix = path.read_bytes(), path.suffix.lower()
    if suffix in TABLE_FORMATS:
        try:
            table = read_table(raw, str(path), suffix, row_key, sheet)
        except ValueError:
            if suffix != ".json":
                raise
        else:
            headers = {col: matches(col) for col in table["columns"]}
            header_terms = set().union(*headers.values())
            for col, found in headers.items():
                if found:
                    yield score(col, header_terms), {
                        "locator": f"header, col {col}", "excerpt": col, "columns": table["columns"]}
            for i, row in enumerate(table["rows"], 1):
                cells = {col: matches(v) for col, v in row.items()}
                coverage = set().union(*cells.values(), *(headers[c] for c in row))
                if not any(cells.values()):
                    continue
                for col, value in row.items():
                    if cells[col] or (len(terms) > 1 and headers[col]):
                        yield score(col + " " + value, coverage), {
                            "locator": f"row {i}, col {col}", "excerpt": value, "row_context": row}
            return
    for page, content in enumerate(document_pages(raw, path), 1):
        prefix = f"p. {page}, " if suffix == ".pdf" else ""
        lines = content.splitlines()
        for i, line in enumerate(lines):
            best = None
            for width in range(1, min(3, len(lines) - i) + 1):
                excerpt = "\n".join(lines[i:i + width])
                found = matches(excerpt)
                if not found or (width > 1 and found <= matches("\n".join(lines[i+1:i+width]))):
                    continue
                rank = score(excerpt, found, width)
                if best is None or rank > best[0]:
                    end = f"-{i + width}" if width > 1 else ""
                    best = rank, {"locator": f"{prefix}line {i + 1}{end}", "excerpt": excerpt}
            if best:
                yield best
