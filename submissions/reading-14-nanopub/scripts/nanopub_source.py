"""Index source text without rewriting the wording used for evidence."""
from collections import Counter
import json
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET

from nanopub_contract import issue, read_json
from pdf_engines import PDFUnavailable, extract_native, pdf_heading_evidence, recover_pages, union
from pdf_structure import parse_structure

METADATA = ("title", "authors", "year", "doi", "version", "publication_identity")
DOI = re.compile(r"10\.\d{4,9}/[-._;()/:\w]+", re.I)
END = re.compile(r"""[。！？]+[”’」』】）]*|[.!?]+["'”’)\]]*(?=\s|$)""")
ABBREVIATION = re.compile(
    r"(?:\b(?:e\.g|i\.e|et al|vs|cf|Fig|Figs|Eq|Sec|Ref|Dr|Prof|No|al)|\b[A-Z])\.$", re.I
)


def sentence_spans(text):
    """Return half-open offsets into the stored paragraph."""
    start = 0
    for match in END.finditer(text):
        if match[0] == "." and ABBREVIATION.search(text[start:match.end()]):
            continue
        end = match.end()
        if text[start:end].strip():
            left = start + len(text[start:end]) - len(text[start:end].lstrip())
            yield left, end
        start = end
    if text[start:].strip():
        yield start + len(text[start:]) - len(text[start:].lstrip()), len(text.rstrip())


def pointer(base, key):
    return f"{base}/{str(key).replace('~', '~0').replace('/', '~1')}"


def segment_path(base, start, end):
    return f"{base}#L{start}" + (f"-L{end}" if end != start else "")


def tidy_author(value):
    if isinstance(value, dict):
        value = value.get("name") or " ".join(str(value[key]) for key in ("given", "family") if value.get(key))
    return value.strip() if isinstance(value, str) else ""


class SourceIndex:
    def __init__(self, source_id):
        self.id = source_id
        self.sections = []
        self.paragraphs = []
        self.counts = Counter()
        self.metadata = dict.fromkeys(METADATA)
        self.metadata_basis = {}
        self.issues = []

    def set_meta(self, key, value, locator):
        if key == "authors":
            if isinstance(value, str):
                value = re.split(r"\s*;\s*|\s+and\s+|\s*,\s*\band\s+", value)
            value = [name for item in value if (name := tidy_author(item))] if isinstance(value, list) else None
        elif key == "year":
            value = int(value) if re.fullmatch(r"(?:1[4-9]|20|21)\d\d", str(value)) else None
        elif key == "doi" and isinstance(value, str):
            candidate = value.strip().removeprefix("https://doi.org/").rstrip(".,;")
            value = candidate if DOI.fullmatch(candidate) else None
        elif key != "year":
            value = value.strip() if isinstance(value, str) else None
        if value and "\ufffd" not in str(value) and self.metadata[key] is None:
            self.metadata[key] = value
            self.metadata_basis[key] = locator

    def section(self, title, locator, page=None):
        key = f"s{len(self.sections) + 1:03d}"
        if "\ufffd" in (title or "") or "\ufffd" in locator:
            self.issues.append(issue("REPLACEMENT_CHARACTER", "Unusable section label or locator",
                                     source_id=self.id, page=page, blocking=True))
            title = None
            locator = locator.replace("\ufffd", "[undecodable]")
        self.sections.append({"source_id": self.id, "section_id": key, "title": title,
                              "locator": locator, "page": page})
        return key

    def add(self, section, locator, text, *, page=None, bbox=None, raw_lines=(), kind="paragraph",
            method=None, label=None, table=None):
        if not text.strip():
            return
        if "\ufffd" in text or "\ufffd" in locator or any("\ufffd" in line["text"] for line in raw_lines):
            self.issues.append(issue("REPLACEMENT_CHARACTER", "Skipped text or locator containing U+FFFD",
                                     source_id=self.id, locator=locator.replace("\ufffd", "[undecodable]"),
                                     blocking=True))
            return
        text = text.strip()
        spans = []
        if raw_lines:
            parts, offset = [], 0
            for line in raw_lines:
                piece = line["text"].strip()
                if piece:
                    parts.append(piece)
                    spans.append((offset, offset + len(piece), line.get("bbox")))
                    offset += len(piece) + 1
            text = " ".join(parts) or text
        self.counts[section] += 1
        paragraph = {"source_id": self.id, "section_id": section, "paragraph_index": self.counts[section],
                     "sentence_index": None, "page": page, "bbox": bbox, "locator": locator,
                     "kind": kind, "label": label, "extraction_method": method, "text": text}
        if table is not None:
            paragraph["table"] = table
        sentence_base = f"json-sentence:{locator}" if method == "json_value" else locator
        sentences = []
        for number, (start, end) in enumerate(sentence_spans(text), 1):
            boxes = union(box for left, right, box in spans if left < end and right > start)
            sentences.append({"source_id": self.id, "section_id": section,
                              "paragraph_index": paragraph["paragraph_index"], "sentence_index": number,
                              "page": page, "bbox": list(boxes) if boxes else bbox,
                              "locator": f"{sentence_base}::s{number}", "char_start": start,
                              "char_end": end, "text": text[start:end]})
        if "\u0000" in text:
            raise ValueError("NUL character in material")
        paragraph["sentences"] = sentences
        self.paragraphs.append(paragraph)


KEYS = {
    "title": ("title", "article-title"), "authors": ("authors", "author", "creator"),
    "year": ("year", "publication_year"), "doi": ("doi", "DOI"),
    "version": ("version", "document_version"),
    "publication_identity": ("publication_identity", "publication_type", "document_type"),
}
LABELS = {key.casefold(): field for field, names in KEYS.items() for key in names}


def text_material(path, index):
    text = path.read_bytes().decode("utf-8-sig")
    section = None
    lines = []
    fence = None
    markdown = path.suffix.lower() == ".md"
    for number, line in enumerate(text.splitlines() + [""], 1):
        heading = re.match(r"^ {0,3}#{1,6}\s+(.+?)\s*#*\s*$", line) if markdown and not fence else None
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line) if markdown else None
        if (heading or not line.strip() or marker) and lines and not fence:
            if section is None:
                section = index.section(None, "#L1")
            locator = segment_path("", lines[0][0], lines[-1][0])
            index.add(section, locator, "\n".join(value for _, value in lines), method="text")
            lines.clear()
        if marker and (not fence or (marker[1][0] == fence[0] and
                                      len(marker[1]) >= len(fence) and not marker[2].strip())):
            fence = None if fence else marker[1]
        elif heading:
            section = index.section(heading[1], f"#L{number}")
            if len(index.sections) == 1 and re.match(r"^ {0,3}# ", line):
                index.set_meta("title", heading[1], f"#L{number}")
        elif line.strip() and not fence:
            lines.append((number, line))
            label = re.match(r"^\s*([\w -]+)\s*[:：]\s*(\S.*)$", line)
            if label and number <= 25 and (key := LABELS.get(label[1].strip().lower().replace(" ", "_"))):
                index.set_meta(key, label[2], f"#L{number}")
    if fence:
        index.issues.append(issue("SOURCE_FENCE_UNCLOSED", "Source Markdown code fence is unclosed",
                                  source_id=index.id))
    if "\ufffd" in text and not any(item["code"] == "REPLACEMENT_CHARACTER" for item in index.issues):
        index.issues.append(issue("REPLACEMENT_CHARACTER", "Input contains U+FFFD",
                                  source_id=index.id, blocking=True))


def json_material(path, index):
    data = read_json(path)
    if "\ufffd" in repr(data):
        index.issues.append(issue("REPLACEMENT_CHARACTER", "JSON material contains U+FFFD",
                                  source_id=index.id, blocking=True))
    root = ""
    if isinstance(data, dict):
        for key in ("paper", "article", "document"):
            if isinstance(data.get(key), dict):
                data, root = data[key], pointer(root, key)
                break
    skipped_meta = set()
    if isinstance(data, dict):
        containers = [(root, data), *((pointer(root, key), data[key])
                      for key in ("metadata", "article-meta", "front") if isinstance(data.get(key), dict))]
        for base, values in containers:
            for field, aliases in KEYS.items():
                for key in aliases:
                    if key in values:
                        location = pointer(base, key)
                        index.set_meta(field, values[key], location)
                        skipped_meta.add(location)

    initial = index.section(None, root or "$")

    def walk(value, location, section, kind="paragraph"):
        if location in skipped_meta:
            return
        if isinstance(value, str):
            index.add(section, location or "$", value, method="json_value", kind=kind)
        elif isinstance(value, list):
            for position, item in enumerate(value):
                walk(item, pointer(location, position), section, kind)
        elif isinstance(value, dict):
            title = value.get("heading") or value.get("title")
            if location != root and isinstance(title, str):
                section = index.section(title, location)
            for key, item in value.items():
                child = {"figures": "figure", "tables": "table", "references": "reference",
                         "bibliography": "reference", "equations": "equation"}.get(key, kind)
                if key == "abstract" and location == root:
                    walk(item, pointer(location, key), index.section("Abstract", pointer(location, key)), child)
                else:
                    walk(item, pointer(location, key), section, child)
        elif value is not None:
            index.add(section, location or "$", json.dumps(value), method="json_value", kind=kind)

    walk(data, root, initial)


def pdf_metadata(path, pages, parsed, index, remaining):
    command = shutil.which("pdfinfo")
    if command:
        try:
            raw = subprocess.run([command, "-meta", str(path)], capture_output=True,
                                 check=True, timeout=remaining(8)).stdout.strip()
            if raw:
                xml = ET.fromstring(raw)
                ns = {"dc": "http://purl.org/dc/elements/1.1/",
                      "rdf": "http://www.w3.org/1999/02/22-rdf-syntax-ns#",
                      "prism": "http://prismstandard.org/namespaces/basic/3.0/"}
                title = xml.findtext(".//dc:title//rdf:li", namespaces=ns)
                authors = [row.text for row in xml.findall(".//dc:creator//rdf:li", ns)]
                doi = xml.findtext(".//prism:doi", namespaces=ns)
                for key, value, field in (("title", title, "dc:title"), ("authors", authors, "dc:creator"),
                                          ("doi", doi, "prism:doi")):
                    index.set_meta(key, value, f"PDF XMP {field}")
                date = xml.findtext(".//prism:publicationDate", namespaces=ns)
                index.set_meta("year", date[:4] if date else None, "PDF XMP prism:publicationDate")
            info = subprocess.run([command, "-enc", "UTF-8", str(path)], capture_output=True, check=True,
                                  timeout=remaining(8)).stdout.decode("utf-8")
            for label, key in (("Title", "title"), ("Author", "authors")):
                match = re.search(rf"^{label}:\s*(.+)$", info, re.M)
                if match and not (key == "authors" and match[1].strip().lower() in {"anonymous", "unknown"}):
                    index.set_meta(key, match[1], f"PDF Info /{label}")
        except (OSError, ValueError, ET.ParseError, subprocess.SubprocessError):
            pass
    title = parsed["metadata"].get("title") or {}
    if title.get("confidence", 0) >= 0.8:
        index.set_meta("title", title["text"], title["block_id"])
    identity_candidates = {}
    editions = {}
    visible_years = {}
    abstract = next((row for row in parsed["sections"]
                     if row["page"] == 1 and row["title"].lower() in {"abstract", "摘要"}), {})
    front_limit = (abstract.get("bbox") or [0, (pages[0].height or 800) * .30])[1]
    for line_number, line in enumerate(pages[0].lines, 1):
        loc = f"PDF physical page 1 extracted line {line_number}"
        text = line.text.strip()
        front = not line.box or line.box[1] < front_limit
        imprint = not line.box or line.box[1] > (pages[0].height or 800) * .69
        if (front or imprint or re.match(r"^Digital Object Identifier\b", text, re.I)) and (
                match := re.match(r"^(?:DOI|Digital Object Identifier|https?://doi\.org/)\s*[:：]?\s*(" +
                                  DOI.pattern + ")", text, re.I)):
            index.set_meta("doi", match[1], loc)

        if not (front or imprint):
            continue
        if re.match(r"^(?:(?:\d+(?:st|nd|rd|th)\s+)?(?:[A-Z]+\s+)?"
                    r"Conference on|Proceedings of|Leibniz International Proceedings|"
                    r"Schloss Dagstuhl|Published in\b|Article No\.\s*\d+\s*;\s*pp\.)", text, re.I):
            identity_candidates.setdefault("formal_publication", loc)
            if match := re.search(r"\b(20\d\d|19\d\d)\b", text):
                visible_years.setdefault("formal_publication", (match[1], loc))
            if re.match(r"^(?:(?:\d+(?:st|nd|rd|th)\s+)?(?:[A-Z]+\s+)?Conference on|"
                        r"Article No\.|Proceedings of|Leibniz International Proceedings|Schloss Dagstuhl)", text, re.I):
                editions.setdefault("formal_publication", ("proceedings_edition", loc))
        elif match := re.match(r"^(arXiv:\s*\d{4}\.\d{4,5})(v\d+)?", text, re.I):
            identity_candidates.setdefault("preprint", loc)
            if match[2]:
                editions.setdefault("preprint", (match[0], loc))
        elif re.match(r"^(?:Doctoral|Master.s|PhD) (?:thesis|dissertation)\b", text, re.I):
            identity_candidates.setdefault("thesis", loc)
        elif re.match(r"^Technical Report(?:\s+No\.|\s*[:#])", text, re.I):
            identity_candidates.setdefault("technical_report", loc)
        if match := re.match(r"^©\s*(.+?);", text):
            names = re.split(r"\s*,\s*(?:and\s+)?|\s+and\s+", match[1])
            visible_authors = [item["text"] for item in parsed["metadata"].get("authors", [])]
            if visible_authors and all(any(name in author for author in visible_authors) for name in names):
                index.set_meta("authors", names, loc)

    if len(identity_candidates) == 1:
        identity, loc = next(iter(identity_candidates.items()))
        index.set_meta("publication_identity", identity, loc)
        if identity in editions:
            index.set_meta("version", *editions[identity])
        if identity in visible_years:
            index.set_meta("year", *visible_years[identity])
    elif identity_candidates:
        index.issues.append(issue("PUBLICATION_IDENTITY_CONFLICT", "Competing publication identities",
                                  source_id=index.id, candidates=identity_candidates))


def index_table_grid(unit, index, section, page):
    table = unit["block_id"]
    method = unit.get("extraction_method")
    label = unit.get("number")
    for row_number, row in enumerate(unit.get("cells", ()), 1):
        values = unit.get("rows", ())
        row_values = values[row_number - 1] if row_number <= len(values) else ()
        cells = []
        for column, cell in enumerate(row, 1):
            if not cell or not cell.get("bbox"):
                continue
            value = cell.get("text") or (row_values[column - 1] if column <= len(row_values) else None)
            if value:
                cells.append((column, cell, value))
        if not cells:
            continue
        row_locator = f"{table}.row{row_number}"
        slots = dict((column, value) for column, _, value in cells)
        row_text = "\t".join(slots.get(column, "") for column in range(1, len(row) + 1))
        row_box = union(cell["bbox"] for _, cell, _ in cells)
        locations = [cell["block_id"] for _, cell, _ in cells]
        index.add(section, row_locator, row_text, page=page, bbox=list(row_box), kind="table_row",
                  method=method, label=label, table={"locator": table, "row": row_number,
                                                     "cell_locators": locations})
        for column, cell, value in cells:
            index.add(section, cell["block_id"], value, page=page, bbox=cell["bbox"], kind="table_cell",
                      method=cell.get("extraction_method", method), label=label,
                      table={"locator": table, "row": row_number, "column": column, "row_locator": row_locator})


def pdf_material(path, index, work, remaining, ocr_lang):
    with path.open("rb") as stream:
        if b"%PDF-" not in stream.read(1024):
            raise PDFUnavailable("PDF_UNREADABLE", "Missing PDF header")
    pages, diagnostics = extract_native(path, remaining, lambda page: len(page.rules) >= 2, lambda *_: None)
    recover_pages(path, pages, work, remaining, ocr_lang)
    parsed = parse_structure(pages, index.id, pdf_heading_evidence(path, pages, remaining))
    pdf_metadata(path, pages, parsed, index, remaining)
    sections = {}
    active = None
    ordered = {unit["block_id"]: (field, unit) for field in
               ("paragraphs", "sections", "tables", "figures", "equations") for unit in parsed[field]}
    for page in parsed["pages"]:
        for flag in page["flags"]:
            index.issues.append({**flag, "source_id": index.id, "page": page["page"],
                                 "blocking": flag["code"] in {"TIME_BUDGET", "NO_EXTRACTED_TEXT"}})
        if not page["line_count"] and not any(item.get("page") == page["page"] and item.get("blocking")
                                              for item in index.issues):
            index.issues.append(issue("NO_PAGE_TEXT", "No text available for this physical page",
                                      source_id=index.id, page=page["page"], blocking=True))
        for locator in page["element_order"]:
            field, unit = ordered[locator]
            if field == "sections":
                active = index.section(unit["title"], locator, page["page"])
                sections[locator] = active
                continue
            target = sections.get(unit.get("section_id")) or active
            if target is None:
                active = target = index.section(None, locator, page["page"])
            content = (unit.get("caption") or unit) if field == "tables" else unit
            if content.get("text"):
                index.add(target, locator, content["text"], page=page["page"], bbox=content.get("bbox"),
                          raw_lines=content.get("raw_lines", ()), kind={"tables": "table", "figures": "figure",
                          "equations": "equation"}.get(field, "paragraph"),
                          method=content.get("extraction_method"), label=unit.get("number"))
            if field == "tables":
                index_table_grid(unit, index, target, page["page"])
    if parsed["references"] or parsed["footnotes"]:
        extra = index.section("References and footnotes", "PDF back matter / footnotes")
        fragments = [(unit, "footnote", None) for unit in parsed["footnotes"]]
        fragments.extend((anchor, "reference", unit.get("label")) for unit in parsed["references"]
                         for anchor in unit["anchors"])
        for item, kind, label in fragments:
            index.add(extra, item["block_id"], item.get("text") or "", page=item["page"],
                      bbox=item.get("bbox"), raw_lines=item.get("raw_lines", ()), kind=kind,
                      label=label, method=item.get("extraction_method"))
    return {"page_count": len(pages), "pages": [
        {key: page[key] for key in ("page", "printed_page", "width", "height", "extraction_method", "line_count")}
        for page in parsed["pages"]], "engine_diagnostics": diagnostics}
