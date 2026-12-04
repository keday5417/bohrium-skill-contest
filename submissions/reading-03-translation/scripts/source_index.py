"""Build an evidence index from actual inputs. All source access is read-only."""
import bisect
import hashlib
import re
import shutil
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

SUFFIXES = {".md", ".txt", ".tex", ".pdf", ".json", ".xml", ".csv", ".tsv", ".bib"}
REFERENCE = re.compile(r"^(?:(?:\d+(?:\.\d+)*\.?|[IVX]+\.)\s+)?(?:references|bibliography|参考文献)\s*$", re.I)
CAPTION = re.compile(r"^(?:fig(?:ure)?\.?|table|图|表)\s*\d+[A-Za-z]?(?:[.:：]|\s)", re.I)
END_SECTION = re.compile(r"^(?:appendix\b|supplement\b|acknowledg[e]?ments?\b|附录|致谢)", re.I)
UNIT = re.compile(
    r"(?<![A-Za-zµμ])(?:mV|kV|µV|μV|V|mg|kg|ng|g|cm|mm|km|m|µm|μm|nm|mL|L|Pa|kPa|"
    r"MPa|ms|s|min|hours?|h|days?|Hz|kHz|K|°C|ppm|mol|mmol|W|J)(?:[/·][A-Za-z]+)?"
    r"(?:[⁻⁺]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+|\^[-+]?\d+|[-+−]\d+)?(?![A-Za-z0-9_µμ])|%"
)
STRUCT = re.compile(r"[A-Za-z\u3400-\u9fff]")
MATH_ENV = r"(?:equation|align|alignat|gather|multline|flalign|displaymath|math|split|aligned|eqnarray)\*?"


def material_specs(case, base):
    """Honor explicit paths, including ones for unavailable materials."""
    entries = {}
    aliases = ("materials", "source_files", "sources", "files", "documents", "attachments", "source",
               "source_path", "paper", "paper_path", "input_files")
    roles = {"previous_translation": "previous", "previous_translation_path": "previous",
             "glossary_path": "glossary"}

    def add(value, role):
        if isinstance(value, list):
            for item in value:
                add(item, role)
        if isinstance(value, str):
            value = {"path": value}
        if not isinstance(value, dict):
            return
        path = next((value[key] for key in ("path", "file", "filename", "file_path")
                     if isinstance(value.get(key), str)), None)
        if path:
            actual = Path(path)
            key = actual.relative_to(base) if actual.is_absolute() and base in actual.parents else actual
            entries[key] = {**value, "path": path, "role": value.get("role", role)}
        else:
            for key, item in value.items():
                if isinstance(item, (dict, list)) or (isinstance(item, str) and Path(item).suffix.lower() in SUFFIXES):
                    add(item, roles.get(key, role))

    for group in (case, case.get("input"), case.get("inputs")):
        if isinstance(group, list):
            add(group, "source")
        if isinstance(group, dict):
            for key in aliases:
                add(group.get(key), "source")
            for key, role in roles.items():
                item = group.get(key)
                if not isinstance(item, str) or Path(item).suffix.lower() in SUFFIXES:
                    add(item, role)
    if not any(entry["role"] == "source" for entry in entries.values()):
        for path in sorted(base.rglob("*")):
            relative = path.relative_to(base)
            if (relative not in entries and path.is_file() and path.suffix.lower() in SUFFIXES
                and path.name not in {"case.json", "task.md"} and not any(p.startswith(".") for p in relative.parts)):
                add(relative.as_posix(), "source")
    return list(entries.values())


def text_location(first, last=None, **extra):
    return {"line": first, "end_line": last if last is not None else first, **extra}


def unit(raw, locator, kind="paragraph", **extra):
    return {"raw": raw, "text": raw, "locator": locator, "kind": kind, **extra}


def cell_data(raw, locator, role, **extra):
    clean = raw.strip()
    return {"raw": clean, "locator": locator, "role": role,
            "unit": " ".join(UNIT.findall(clean)), **extra}


def table_unit(rows, locator, **extra):
    return unit("\n".join(" | ".join(cell["raw"] for cell in row) for row in rows),
                locator, "table", rows=rows, **extra)


def split_pipe(line):
    cells = []
    begin = 0
    code = None
    for match in re.finditer(r"`+|\|", line):
        position = match.start()
        backslashes = len(line[:position]) - len(line[:position].rstrip("\\"))
        if backslashes % 2:
            continue
        mark = match.group()
        if mark.startswith("`"):
            if code is None or code == mark:
                code = mark if code is None else None
        elif code is None:
            cells.append(line[begin:position].strip())
            begin = position + 1
    cells.append(line[begin:].strip())
    if line.lstrip().startswith("|") and len(cells) > 1:
        cells.pop(0)
    if line.rstrip().endswith("|") and len(cells) > 1 and not cells[-1]:
        cells.pop()
    return cells


def markdown(text):
    lines = text.splitlines()
    position = 0
    section = ""
    references = False
    ref_level = 6
    fenced = re.compile(r"^ {0,3}(`{3,}|~{3,})")
    heading = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)\s*#*\s*$")
    while position < len(lines):
        line = lines[position]
        start = position
        position += 1
        if not line.strip():
            continue
        match = heading.match(line)
        setext = position < len(lines) and re.fullmatch(r" {0,3}(?:=+|-+)\s*", lines[position])
        if match or setext or REFERENCE.fullmatch(line.strip()):
            level = len(match[1]) if match else (1 if setext and "=" in lines[position] else 2)
            title = match[2] if match else line.strip()
            if setext and not match:
                position += 1
            if REFERENCE.fullmatch(title):
                references, ref_level = True, level
            elif level <= ref_level or END_SECTION.match(title):
                references = False
            section = title
            yield unit(title, text_location(start + 1, position), "heading", level=level,
                       section=section, reference=references, evidence=line)
            continue
        fence = fenced.match(line)
        if fence:
            mark = fence[1]
            while position < len(lines):
                closing = re.fullmatch(r" {0,3}" + mark[0] + "{" + str(len(mark)) + r",}\s*",
                                       lines[position])
                position += 1
                if closing:
                    break
            yield unit("\n".join(lines[start:position]), text_location(start + 1, position),
                       "verbatim", section=section)
            continue
        if position < len(lines) and "|" in line:
            divider = split_pipe(lines[position])
            if len(divider) >= 2 and all(re.fullmatch(r":?-{3,}:?", value) for value in divider):
                rows = [[cell_data(value, text_location(start + 1, column=index + 1), "header")
                         for index, value in enumerate(split_pipe(line))]]
                position += 1
                while position < len(lines) and "|" in lines[position] and lines[position].strip():
                    rows.append([cell_data(value, text_location(position + 1, column=index + 1),
                                           "row_label" if index == 0 else "data")
                                 for index, value in enumerate(split_pipe(lines[position]))])
                    position += 1
                yield table_unit(rows, text_location(start + 1, position), section=section,
                                 reference=references)
                continue
        kind = "caption" if CAPTION.match(line) else "paragraph"
        if not references and not re.match(r"^\s*(?:[-*+] |\d+[.)] )", line):
            while position < len(lines) and lines[position].strip():
                following = lines[position]
                if (heading.match(following) or fenced.match(following) or CAPTION.match(following)
                    or REFERENCE.fullmatch(following.strip()) or "|" in following
                    or re.match(r"^\s*(?:[-*+] |\d+[.)] )", following)):
                    break
                position += 1
        raw = "\n".join(lines[start:position])
        yield unit(raw, text_location(start + 1, position), kind, section=section, reference=references)


def row_cells(rows, locate):
    return [[cell_data("" if x is None else str(x), locate(r, c), "header" if r == 0
                       else "row_label" if c == 0 else "data")
             for c, x in enumerate(row)] for r, row in enumerate(rows)]


def structured(value, pointer="", role=""):
    location = {"pointer": pointer}
    references = role in {"references", "bibliography"}
    if isinstance(value, str) and value.strip():
        kind = {"title": "heading", "heading": "heading", "caption": "caption"}.get(role, "paragraph")
        yield unit(value, location, kind, reference=references)
    elif isinstance(value, list):
        if value and all(isinstance(row, list) and all(not isinstance(x, (dict, list)) for x in row)
                         for row in value):
            rows = row_cells(value, lambda r, c: {"pointer": f"{pointer}/{r}/{c}"})
            yield table_unit(rows, location, reference=references)
        else:
            for n, entry in enumerate(value):
                yield from structured(entry, f"{pointer}/{n}", role)
    elif isinstance(value, dict):
        header, grid = value.get("headers"), value.get("rows")
        if isinstance(header, list) and isinstance(grid, list) and all(isinstance(row, list) for row in grid):
            rows = row_cells([header, *grid], lambda r, c: {"pointer": (
                f"{pointer}/headers/{c}" if not r else f"{pointer}/rows/{r - 1}/{c}")})
            yield table_unit(rows, location, reference=references)
            return
        for key, entry in value.items():
            if key not in {"id", "source_id", "language", "type"}:
                token = key.replace("~", "~0").replace("/", "~1")
                yield from structured(entry, f"{pointer}/{token}", role if references else key)


def xml_units(node, path="", xml_id=None, reference=False):
    name = node.tag.rsplit("}", 1)[-1]
    path = path or f"/{name}[1]"
    locator = {"xml_path": path}
    xml_id = node.get("{http://www.w3.org/XML/1998/namespace}id", node.get("id", xml_id))
    if xml_id is not None:
        locator["xml_id"] = xml_id
    reference = reference or name in {"references", "bibliography", "ref-list"}
    rows = []
    if name == "table":
        for row in node.iter():
            if row.tag.rsplit("}", 1)[-1] == "tr":
                rows.append([cell_data("".join(cell.itertext()), {**locator, "row": len(rows) + 1, "column": c + 1},
                                       "header" if cell.tag.endswith("th") else "row_label" if c == 0 else "data",
                                       colspan=cell.get("colspan", "1"), rowspan=cell.get("rowspan", "1"))
                             for c, cell in enumerate(row) if cell.tag.rsplit("}", 1)[-1] in {"td", "th"}])
    if rows:
        yield table_unit(rows, locator, reference=reference)
    elif name in {"p", "title", "article-title", "caption", "ref", "label", "disp-formula"} or not len(node):
        raw = "".join(node.itertext()).strip()
        kind = {"title": "heading", "article-title": "heading", "caption": "caption",
                "label": "verbatim", "disp-formula": "verbatim"}.get(name, "paragraph")
        if raw:
            yield unit(raw, locator, kind, reference=reference)
    else:
        positions = {}
        if node.text and node.text.strip():
            yield unit(node.text.strip(), {**locator, "text_node": 1}, reference=reference)
        for child in node:
            tag = child.tag.rsplit("}", 1)[-1]
            positions[tag] = positions.get(tag, 0) + 1
            segment = f"{tag}[{positions[tag]}]"
            yield from xml_units(child, f"{path}/{segment}", xml_id, reference)
            if child.tail and child.tail.strip():
                yield unit(child.tail.strip(), {**locator, "after": segment}, reference=reference)


def balanced_end(text, start):
    openings = {"{": "}", "[": "]"}
    pending = [openings[text[start]]]
    position = start + 1
    while position < len(text):
        char = text[position]
        if char == "\\":
            position += 2
            continue
        if char == "%":
            newline = text.find("\n", position)
            position = newline if newline >= 0 else len(text)
            continue
        if char == pending[-1]:
            pending.pop()
            if not pending:
                return position + 1
        elif char in openings and (char == "{" or pending[-1] == "]"):
            pending.append(openings[char])
        position += 1
    return None


TEX_EVENT = re.compile(r"(?<!\\)(?:%[^\r\n]*|\\[A-Za-z@]+\*?|\\[^\r\n]|\$\$?|\{|\}|\r?\n[ \t]*\r?\n)")
TEX_TEXT_COMMANDS = {"section", "subsection", "subsubsection", "chapter", "paragraph", "title",
                     "caption", "textbf", "textit", "emph", "texttt", "footnote", "textrm"}
TEX_INLINE = {"label", "ref", "eqref", "pageref", "autoref", "cref", "Cref", "url", "doi",
              "cite", "citep", "citet", "parencite", "textcite", "nocite", "mbox", "mathrm"}
TEX_LITERAL = {"verbatim", "verbatim*", "Verbatim", "lstlisting", "minted", "comment",
               "thebibliography", "filecontents", "filecontents*"}


def tex_args(text, end):
    args = []
    while (gap := re.match(r"[ \t]*([\[{])", text[end:])):
        start = end + gap.end() - 1
        finish = balanced_end(text, start)
        if finish is None:
            break
        args.append((text[start], start + 1, finish - 1))
        end = finish
    return end, args


def tex_grid(text, start, end, locate):
    rows, row = [], []
    header = bool(re.search(r"\\(?:midrule|hline)\b", text[start:end]))
    tokens = re.compile(r"(?<!\\)(?:\\\\(?:\[[^\]\r\n]*\])?|\\.|%[^\r\n]*|[{}&$])")
    depth = 0
    math = False

    def add(left, right):
        rules = re.match(r"(?:\s*\\(?:toprule|midrule|bottomrule|hline)\b)*", text[left:right])
        left += rules.end()
        raw = text[left:right]
        left += len(raw) - len(raw.lstrip())
        right = left + len(raw.strip())
        width = 1
        if text[left:right].startswith(r"\multicolumn"):
            end_args, args = tex_args(text, left + len(r"\multicolumn"))
            if end_args == right and len(args) == 3 and text[args[0][1]:args[0][2]].isdigit():
                width = int(text[args[0][1]:args[0][2]])
                left, right = args[-1][1:]
        role = "header" if not rows and header else "data" if row else "row_label"
        row.append(cell_data(text[left:right], locate(left, right), role, colspan=width, tex_span=[left, right]))

    for match in tokens.finditer(text, start, end):
        mark = match[0]
        if mark in "{}":
            depth += 1 if mark == "{" else -1
        elif mark in {r"\(", r"\[", r"\)", r"\]", "$"}:
            math = not math if mark == "$" else mark in {r"\(", r"\["}
        elif not depth and not math and (mark == "&" or mark.startswith("\\\\")):
            add(start, match.start())
            start = match.end()
            if mark != "&":
                rows.append(row)
                row = []
    add(start, end)
    if len(row) > 1 or row[0]["raw"]:
        rows.append(row)
    return rows


def latex(text):
    breaks = [m.start() for m in re.finditer("\n", text)]
    begin = re.search(r"(?m)^[^%\r\n]*?\\begin\s*\{document\}", text)
    end = re.search(r"(?m)^[^%\r\n]*?\\end\s*\{document\}", text)
    cursor = start = begin.end() if begin else 0
    limit = end.end() - len(end[0][end[0].rfind(r"\end"):]) if end else len(text)
    section = ""
    reference = False

    def locate(a, b):
        return text_location(bisect.bisect_left(breaks, a) + 1, bisect.bisect_left(breaks, max(a, b - 1)) + 1,
                             offset=a, end_offset=b)

    def prose(a, b, kind="paragraph", **kw):
        raw = text[a:b]
        if raw.strip() and STRUCT.search(raw):
            left = a + len(raw) - len(raw.lstrip())
            right = left + len(raw.strip())
            yield unit(text[left:right], locate(left, right), kind, tex_span=[left, right],
                       section=section, reference=reference, **kw)

    close_math = {"$": "$", "$$": "$$", r"\(": r"\)", r"\[": r"\]"}
    heading = {"chapter": 1, "title": 1, "section": 2, "subsection": 3, "subsubsection": 4, "paragraph": 5}
    while (match := TEX_EVENT.search(text, cursor, limit)):
        mark, cursor = match[0], match.end()
        command = mark[1:].rstrip("*") if mark.startswith("\\") else ""
        if mark in close_math:
            close = re.search(r"(?<!\\)" + re.escape(close_math[mark]), text[cursor:limit])
            if close:
                cursor += close.end()
                continue
        if mark in {r"\%", r"\&", r"\_", r"\#", r"\$", r"\{", r"\}"}:
            continue
        args = []
        if command:
            cursor, args = tex_args(text, cursor)
        if command in TEX_INLINE:
            continue
        if command == "begin" and args:
            env = text[args[0][1]:args[0][2]]
            close = re.search(r"\\end\s*\{" + re.escape(env) + r"\}", text[cursor:limit])
            if close and re.fullmatch(MATH_ENV, env):
                cursor += close.end()
                continue
            grid = env.rstrip("*") in {"tabular", "tabularx", "longtable", "array"}
            if close and (grid or env in TEX_LITERAL):
                yield from prose(start, match.start())
                if grid:
                    rows = tex_grid(text, cursor, cursor + close.start(), locate)
                    yield table_unit(rows, locate(match.start(), cursor + close.end()), tex=True, section=section)
                else:
                    yield unit(text[match.start():cursor + close.end()], locate(match.start(), cursor + close.end()),
                               "verbatim", reference=env == "thebibliography", section=section)
                cursor += close.end()
                start = cursor
                continue
        yield from prose(start, match.start())
        if command in TEX_TEXT_COMMANDS:
            for bracket, left, right in args:
                if command in heading:
                    if bracket == "{":
                        section = text[left:right]
                        reference = bool(REFERENCE.fullmatch(section))
                    yield from prose(left, right, "heading", level=heading[command])
                else:
                    yield from prose(left, right, "caption" if command == "caption" else "paragraph")
        start = cursor
    yield from prose(start, limit)


def run_tool(args, deadline, ceiling):
    remaining = min(ceiling, deadline - time.monotonic())
    if remaining <= 0:
        raise TimeoutError("extraction time window elapsed")
    return subprocess.run(args, capture_output=True, check=True, timeout=remaining).stdout


def box(node):
    return [float(node.get(key, "0")) for key in ("xMin", "yMin", "xMax", "yMax")]


def pdf_poppler(path, deadline):
    data = run_tool(["pdftotext", "-bbox-layout", str(path), "-"], deadline, 12)
    root = ET.fromstring(data)
    for page in root.iterfind(".//{*}page"):
        blocks = []
        for block in page.iterfind(".//{*}block"):
            lines = []
            for line in block.iterfind(".//{*}line"):
                words = [("".join(word.itertext()), box(word)) for word in line.iterfind("{*}word")]
                if words:
                    lines.append((" ".join(word for word, _ in words), box(line), words))
            if lines:
                blocks.append((box(block), lines))
        yield float(page.get("width", "0")), float(page.get("height", "0")), blocks


def pdf_fitz(path, deadline):
    import fitz

    with fitz.open(path) as document:
        for page in document:
            if time.monotonic() > deadline:
                raise TimeoutError("PDF extraction time window elapsed")
            blocks = []
            for block in page.get_text("dict", flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)["blocks"]:
                lines = []
                for line in block.get("lines", ()):
                    spans = [(span["text"], list(span["bbox"])) for span in line["spans"]]
                    raw = "".join(text for text, _ in spans)
                    if raw.strip():
                        lines.append((raw, list(line["bbox"]), spans))
                if lines:
                    blocks.append((list(block["bbox"]), lines))
            yield page.rect.width, page.rect.height, blocks


def band_order(blocks, width):
    by_height = sorted(enumerate(blocks, 1), key=lambda item: (item[1][0][1], item[1][0][0]))
    columns = {index: "left" if bounds[2] <= width * .52 else "right"
               for index, (bounds, _) in by_height if bounds[2] <= width * .52 or bounds[0] >= width * .48}
    if set(columns.values()) != {"left", "right"}:
        return [(entry, 1, "single") for entry in by_height]
    result, pending, band = [], [], 1
    for index, block in [*by_height, (None, None)]:
        if index in columns:
            pending.append(((index, block), band, columns[index]))
        else:
            result.extend(sorted(pending, key=lambda item: item[2]))
            pending.clear()
            if index is not None:
                result.append(((index, block), band, "span"))
            band += 1
    return result


def folded_lines(lines, complete_words):
    joined = lines[0]
    for line in lines[1:]:
        tail = re.search(r"\b([A-Za-z]{2,})([-\u00ad])$", joined)
        head = re.match(r"([a-z]{2,})\b", line)
        if tail and head:
            word = (tail[1] + head[1]).lower()
            if tail[2] == "\u00ad" or (word in complete_words and
                                       (tail[1] + "-" + head[1]).lower() not in complete_words):
                joined = joined[:-1] + line
            else:
                joined += line
        else:
            joined += ("" if re.search(r"[\u3400-\u9fff]$", joined) and
                        re.match(r"[\u3400-\u9fff]", line) else " ") + line
    return joined.replace("\u00ad", "")


def useful_chars(raw):
    return sum(char.isalnum() for char in raw)


def ocr_page(path, number, work, language, deadline):
    failures = []
    with tempfile.TemporaryDirectory(prefix="ocr-", dir=work) as staging:
        prefix = Path(staging) / "page"
        run_tool(["pdftoppm", "-f", str(number), "-l", str(number), "-r", "130", "-singlefile",
                  str(path), str(prefix)], deadline, 0.55)
        for lang in dict.fromkeys((language, "eng")):
            try:
                data = run_tool(["tesseract", str(prefix.with_suffix(".ppm")), "stdout", "-l", lang,
                                 "--psm", "3"], deadline, 1.2)
                return data.decode("utf-8"), lang, failures
            except subprocess.CalledProcessError:
                failures.append(lang)
    raise ValueError("OCR failed for " + ", ".join(failures))


def pdf_grid(lines, page, block):
    """Recognize a rectangular run with repeated wide inter-cell gaps."""
    groups = []
    for _, _, words in lines:
        cells = []
        prior = None
        for word, geom in words:
            if prior is None or geom[0] - prior > 14:
                cells.append((word, geom.copy()))
            else:
                raw, extent = cells[-1]
                cells[-1] = (raw + " " + word, [extent[0], min(extent[1], geom[1]),
                                              geom[2], max(extent[3], geom[3])])
            prior = geom[2]
        groups.append(cells)
    if len(groups) < 2 or len(groups[0]) < 2 or any(len(row) != len(groups[0]) for row in groups):
        return None
    if any(abs(cell[1][0] - groups[0][column][1][0]) > 12 and
           abs(cell[1][2] - groups[0][column][1][2]) > 12
           for row in groups[1:] for column, cell in enumerate(row)):
        return None
    has_measurement = any(re.search(r"\b\d|^(?:—|N/A|ND|NR)$", raw)
                          for row in groups[1:] for raw, _ in row[1:])
    if not has_measurement:
        return None
    return [[cell_data(raw, {"page": page, "block": block, "line": r + 1, "bbox": geom},
                       "header" if r == 0 else "row_label" if c == 0 else "data")
             for c, (raw, geom) in enumerate(row)] for r, row in enumerate(groups)]


def caption_grids(blocks, page):
    """Poppler may give each aligned table column its own block."""
    tables, used = {}, set()
    for box, lines in blocks:
        if not re.match(r"^(?:Table|表)\s*\d", lines[0][0], re.I):
            continue
        below = [(n, geom, column) for n, (geom, column) in enumerate(blocks, 1)
                 if n not in used and 0 <= geom[1] - box[3] < 48 and len(column) >= 2]
        if not below:
            continue
        first = min(below, key=lambda x: x[1][1])
        peers = sorted((entry for entry in below if len(entry[2]) == len(first[2]) and
                        all(abs(a[1][1] - b[1][1]) <= 3 for a, b in zip(first[2], entry[2]))),
                       key=lambda x: x[1][0])
        if len(peers) < 2 or any(b[1][0] - a[1][2] < 12 for a, b in zip(peers, peers[1:])):
            continue
        if not any(re.fullmatch(r"(?:[+\-]?\d[\d.,%]*|—|N/A|ND|NR)", line[0])
                   for _, _, column in peers[1:] for line in column[1:]):
            continue
        cells = [[cell_data(column[r][0], {"page": page, "block": n, "line": r + 1, "bbox": column[r][1]},
                            "header" if r == 0 else "row_label" if c == 0 else "data")
                  for c, (n, _, column) in enumerate(peers)] for r in range(len(first[2]))]
        tables[peers[0][0]] = cells
        used.update(n for n, _, _ in peers)
    return tables, used


def pdf_units(path, work, spec, deadline, gaps, notes):
    try:
        pages = list(pdf_poppler(path, deadline))
        if not pages:
            raise ValueError("Poppler returned no pages")
    except (OSError, ValueError, ET.ParseError, subprocess.SubprocessError) as error:
        notes.append({"code": "PDF_BACKEND_FALLBACK", "detail": str(error)})
        pages = list(pdf_fitz(path, deadline))
    requested = spec.get("pages", list(range(1, len(pages) + 1)))
    if not isinstance(requested, list) or any(type(n) is not int or n < 1 for n in requested):
        raise ValueError("pages must list positive physical page numbers")
    for page in sorted(set(requested) - set(range(1, len(pages) + 1))):
        gaps.append({"code": "PAGE_MISSING", "locator": {"page": page}, "detail": "physical page is absent"})
    whole = set(re.findall(r"[a-z]+(?:-[a-z]+)*", " ".join(
        text.lower() for _, _, blocks in pages for _, lines in blocks for text, _, _ in lines)))
    ocr_limit = min(deadline, time.monotonic() + 6)
    section, reference, result = "", False, []
    for page, (width, height, blocks) in enumerate(pages, 1):
        if page not in requested:
            continue
        usable = sum(useful_chars(text) for _, lines in blocks for text, _, _ in lines)
        info = {"locator": {"page": page}, "native_chars": usable}
        if usable < 20:
            try:
                if spec.get("ocr") is False:
                    raise ValueError("OCR disabled")
                text, language, fallback = ocr_page(path, page, work, spec.get("ocr_language", "eng+chi_sim"), ocr_limit)
                if useful_chars(text) < 20:
                    raise ValueError("OCR didn't recover a usable text layer")
                notes.append({**info, "code": "OCR_USED", "language": language, "fallback": fallback})
                for n, raw in enumerate(re.split(r"\n\s*\n", text.strip()), 1):
                    if REFERENCE.fullmatch(raw) or END_SECTION.match(raw):
                        section, reference = raw, bool(REFERENCE.fullmatch(raw))
                    result.append(unit(raw, {"page": page, "ocr_block": n}, section=section,
                                       reference=reference, transcription="ocr",
                                       text=folded_lines(raw.splitlines(), whole)))
                continue
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                gaps.append({**info, "code": "OCR_UNRESOLVED", "detail": str(error)})
        else:
            notes.append({**info, "code": "NATIVE_PAGE"})
        grids, consumed = caption_grids(blocks, page)
        for (block, (geom, lines)), band, column in band_order(blocks, width):
            if block in consumed and block not in grids:
                continue
            row_text = [line[0] for line in lines]
            raw = "\n".join(row_text)
            location = {"page": page, "block": block, "band": band, "column": column, "bbox": geom,
                        "line": 1, "end_line": len(lines)}
            if raw.strip().isdigit() and (geom[1] > height * .9 or geom[3] < height * .06):
                continue
            ref_title = REFERENCE.fullmatch(raw.strip())
            header = (len(lines) == 1 and len(raw) < 110 and not re.search(r"[.!?,;:。！？]$", raw)
                      and (geom[3] - geom[1] > 17 or re.match(r"^\d+(?:\.\d+)*\.?\s+[A-Z]", raw)))
            kind = "paragraph"
            if ref_title or END_SECTION.match(raw) or (header and not CAPTION.match(raw)):
                section, reference = raw, bool(ref_title)
                kind = "heading"
            elif CAPTION.match(raw):
                kind = "caption"
            grid = grids.get(block) or (pdf_grid(lines, page, block) if kind == "paragraph" else None)
            options = {"section": section, "reference": reference, "unresolved": usable < 20}
            if grid:
                result.append(table_unit(grid, location, **options))
            else:
                result.append(unit(raw, location, kind, text=folded_lines(row_text, whole), **options))
    for left, right in zip(result, result[1:]):
        a, b = left["locator"], right["locator"]
        if (left["kind"] != "paragraph" or right["kind"] != "paragraph" or left.get("reference")
            or left["section"] != right["section"] or any(x.get("unresolved") for x in (left, right))
            or "column" not in a or "column" not in b):
            continue
        crossing = (a["page"] + 1 == b["page"] or (a["page"] == b["page"] and a["band"] == b["band"]
                    and a["column"] == "left" and b["column"] == "right"))
        if crossing and re.match(r"^[a-z]", right["text"]) and not re.search(r"[.!?:;。；：！？][\]”’)]?$", left["text"]):
            left["continues_to"], right["continues_from"] = b, a
            right["join_previous"] = bool(re.search(r"(?:\b(?:the|a|an|to|with|of|by|in|for|and|from)|[-\u00ad,])$",
                                                     left["text"], re.I))
    return result


def extract_text(suffix, raw, load_json):
    if suffix == ".tex":
        return latex(raw)
    if suffix == ".xml":
        return xml_units(ET.fromstring(raw))
    if suffix == ".json":
        return structured(load_json(raw))
    if suffix == ".bib":
        if raw.strip():
            return [unit(raw, text_location(1, len(raw.splitlines())), "verbatim", reference=True)]
        return []
    if suffix in {".csv", ".tsv"}:
        import csv
        import io

        delimiter = "," if suffix == ".csv" else "\t"
        reader = csv.reader(io.StringIO(raw), delimiter=delimiter, strict=True)
        grid, lines = [], []
        for values in reader:
            first = lines[-1][1] + 1 if lines else 1
            lines.append((first, reader.line_num))
            grid.append(values)
        cells = row_cells(grid, lambda r, c: text_location(*lines[r], column=c + 1))
        return [table_unit(cells, text_location(1, reader.line_num))] if cells else []
    return markdown(raw)


def index(specs, base, work, load_json, deadline):
    content = {"sources": [], "units": [], "tables": [], "gaps": [], "notes": [], "assets": {}}
    names = set()
    for n, spec in enumerate(specs, 1):
        serial = f"S{n:02d}"
        key, name = spec.get("source_id", serial), spec["path"]
        label = spec.get("role", "source")
        role = ({"old_translation": "previous", "previous_translation": "previous",
                 "terminology": "glossary"}.get(label, label)
                if label in {"old_translation", "previous_translation", "terminology", "glossary", "previous"}
                else "source")
        if not isinstance(key, str) or not key or key in names:
            raise ValueError(f"duplicate or invalid source_id {key!r}")
        names.add(key)
        info = {"source_id": key, "path": name}
        record = {**info, "role": role}
        content["sources"].append(record)
        gaps, notes = [], []
        try:
            path = (base / name).resolve(strict=True)
            if base not in path.parents or not path.is_file() or path.stat().st_nlink != 1:
                raise ValueError("source must be a regular unaliased file inside the input tree")
            suffix = path.suffix.lower()
            if suffix not in SUFFIXES or (suffix == ".pdf" and role != "source"):
                raise ValueError(f"unsupported source format {suffix}")
            data = path.read_bytes()
            info["path"] = path.relative_to(base).as_posix()
            record.update(info, format=suffix[1:], sha256=hashlib.sha256(data).hexdigest())
            if suffix == ".pdf":
                extracted = pdf_units(path, work, spec, deadline, gaps, notes)
            else:
                raw = data.decode("utf-8-sig")
                if "\\ufffd" in raw:
                    raise ValueError("source contains a replacement character")
                if role in {"previous", "glossary"}:
                    content["assets"][role] = {**info, "text": raw}
                    continue
                if suffix == ".tex":
                    record["template"] = raw
                extracted = list(extract_text(suffix, raw, load_json))
            if not extracted and not gaps:
                gaps.append({"code": "EMPTY_SOURCE", "detail": "no indexable source content"})
            for i, item in enumerate(extracted, 1):
                identifier = f"{serial}-U{i:04d}"
                if item["kind"] == "table":
                    cells = []
                    for r, row in enumerate(item.pop("rows"), 1):
                        for c, cell in enumerate(row, 1):
                            cells.append({**cell, **info, "table_id": identifier, "row": r, "col": c,
                                          "id": f"{identifier}:R{r:02d}:C{c:02d}"})
                    content["tables"].append({**info, "table_id": identifier, "locator": item["locator"], "cells": cells})
                content["units"].append({**item, **info, "id": identifier, "order": len(content["units"]) + 1})
        except FileNotFoundError:
            gap = {"code": "MATERIAL_MISSING", "detail": "declared file is absent"}
            if spec.get("pages"):
                gap["locator"] = {"pages": spec["pages"]}
            gaps.append(gap)
        except (OSError, ValueError, RuntimeError, ET.ParseError, ImportError, subprocess.SubprocessError) as error:
            gaps.append({"code": "EXTRACTION_FAILED", "detail": str(error)})
        finally:
            content["gaps"].extend({**info, **gap, "required": spec.get("required", True) is not False}
                                   for gap in gaps)
            content["notes"].extend({**info, **note} for note in notes)
    if not specs:
        content["gaps"].append({"code": "MATERIAL_MISSING", "path": ".", "required": True,
                                "detail": "no source material declared or found"})
    return content
