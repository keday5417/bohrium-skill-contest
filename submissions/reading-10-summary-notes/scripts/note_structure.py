"""Convert original paper structure to a shared, source-bound anchor index."""
from __future__ import annotations

from collections import Counter
import re
import shutil
import subprocess
import unicodedata

from notes_contract import issue, read_json
from pdf_engines import PDFUnavailable, extract_native, garbled_ratio, pdf_heading_evidence, recover_pages, run_command
from pdf_layout import caption_match
from pdf_structure import EQUATION_NUMBER, FRONT_BREAK, HEADING_PREFIX, KNOWN, OPERATORS, heading_key, parse_structure

REFERENCES = re.compile(r"^(?:references|bibliography|works cited|literatur(?:verzeichnis)?|références|referencias|参考文献|参考資料|参考文献一覧)\s*[:：.]?$", re.I)
ABSTRACT = re.compile(r"^(?:abstract|摘要|résumé|resumen|zusammenfassung|要旨)\s*[:：.]?$", re.I)
BACK_MATTER = re.compile(r"^(?:acknowledg[e]?ments?|funding|author contributions|conflicts? of interest|致谢|基金项目)\s*[:：.]?$", re.I)
DOI = re.compile(r"\b10\.\d{4,9}/[-._;()/:\w]+", re.I)
ARXIV = re.compile(r"(?:\barXiv:\s*|arxiv\.org/(?:abs|pdf)/)([\w./-]+)", re.I)
BODY_KEYS = ("body", "sections", "sec", "subsections", "paragraphs", "p", "text", "content")
OBJECT_KEYS = {
    "figures": "figure", "fig": "figure", "tables": "table", "table-wrap": "table",
    "equations": "equation", "disp-formula": "equation", "references": "reference",
    "bibliography": "reference", "ref": "reference",
}


def text_value(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(filter(None, map(text_value, value)))
    if isinstance(value, dict):
        for key in ("text", "#text", "value", "content", "paragraphs", "caption", "title"):
            text = text_value(value.get(key))
            if text:
                return text
    return ""


def pointer(path, key):
    return f"{path}/{str(key).replace('~', '~0').replace('/', '~1')}"


def anchor(node):
    keys = ("source_id", "section_id", "paragraph_index", "page", "locator", "bbox",
            "native_id", "kind", "label")
    return {key: node[key] for key in keys if key in node and node[key] is not None}


class Structure:
    def __init__(self, source_id):
        self.source_id = source_id
        self.sections = []
        self.units = []
        self.current = None
        self.counts = Counter()

    def section(self, title, level, number=None, role=None, **location):
        parent = None
        if level > 1:
            for previous in reversed(self.sections):
                if previous["level"] < level and previous["level"] > 0:
                    parent = previous["section_id"]
                    break
        role = role or ("references" if REFERENCES.fullmatch(title) else
                        "abstract" if ABSTRACT.fullmatch(title) else
                        "back_matter" if BACK_MATTER.fullmatch(title) else "body")
        self.current = {
            "source_id": self.source_id, "section_id": f"s{len(self.sections) + 1:03d}",
            "paragraph_index": 0, "title": title, "number": number, "level": level,
            "parent_id": parent, "kind": "heading", "role": role, **location,
        }
        self.sections.append(self.current)
        return self.current

    def add(self, text, kind="paragraph", section=None, **location):
        if not isinstance(text, str) or not text.strip():
            return None
        section = section or self.current
        if section is None:
            keys = ("page", "locator", "bbox")
            section = self.section("正文（原文未设标题）", 0, role="unheaded",
                                   **{key: location[key] for key in keys if key in location})
        section_id = section["section_id"]
        self.counts[section_id] += 1
        node = {"source_id": self.source_id, "section_id": section_id,
                "paragraph_index": self.counts[section_id], "kind": kind,
                "text": text.strip(), **location}
        self.units.append(node)
        return node

    def finalize(self):
        for section in self.sections:
            section["required_summary"] = section["role"] not in {"front_matter", "references", "back_matter"}
            section["paragraph_count"] = self.counts[section["section_id"]]


def location_pdf(unit):
    obj = {"page": unit["page"], "locator": unit["block_id"]}
    for key in ("bbox", "printed_page", "column", "extraction_method", "confidence"):
        if unit.get(key) is not None:
            obj[key] = unit[key]
    return obj


def pdf_metadata(path, remaining):
    command = shutil.which("pdfinfo")
    if command:
        try:
            proc = run_command([command, str(path)], timeout=remaining(10))
            info = {}
            for line in proc.stdout.decode("utf-8", "replace").splitlines():
                key, _, value = line.partition(":")
                if key in {"Title", "Subject", "Author", "Keywords"} and value.strip():
                    info[key.lower()] = value.strip()
            return info
        except (OSError, subprocess.SubprocessError):
            pass
    return {}


def pdf_structure(path, structure, work_dir, remaining, ocr_lang):
    def no_native_tables(_page):
        return False

    pages, diagnostics = extract_native(path, remaining, no_native_tables, lambda *_: None)
    recover_pages(path, pages, work_dir, remaining, ocr_lang)
    outline = pdf_heading_evidence(path, pages, remaining)
    paper = parse_structure(pages, structure.source_id, outline)
    meta = pdf_metadata(path, remaining)
    title_unit = paper.get("metadata", {}).get("title") or {}
    layout_title = title_unit.get("text") if title_unit.get("confidence", 0) >= .80 else None
    title = layout_title or meta.get("title")
    if title and layout_title and meta.get("title"):
        # Metadata can recover ligatures and title punctuation only when the title agrees.
        plain = lambda text: re.sub(r"[^\w]+", "", unicodedata.normalize("NFKC", text).casefold())
        if plain(title) == plain(meta["title"]):
            title = meta["title"]
    issues = []
    heading_pages = {(heading_key(section["title"]), section["page"]) for section in paper["sections"]}
    for page, name in outline:
        if not any((heading_key(name), candidate) in heading_pages for candidate in (page - 1, page, page + 1)):
            issues.append(issue("PDF_OUTLINE_HEADING_MISSING", f"PDF bookmark has no matching indexed heading: {name}",
                                source_id=structure.source_id, page=page, blocking=True))
    if layout_title and meta.get("title") and title == layout_title and layout_title != meta["title"]:
        issues.append(issue("TITLE_METADATA_DIFFERS", "Visible title and PDF title metadata differ",
                            source_id=structure.source_id))
    if not any(page.lines for page in pages):
        issues.append(issue("NO_DOCUMENT_TEXT", "No native or OCR text was recovered",
                            source_id=structure.source_id, blocking=True))
    by_id = {unit["block_id"]: (field, unit)
             for field in ("paragraphs", "sections", "tables", "figures", "equations")
             for unit in paper[field]}
    section_map = {}
    front = None
    active = None
    first_heading = paper["sections"][0] if paper["sections"] else None
    page_records = []
    registry = {page["page"]: page for page in paper["pages"]}
    for record in paper["pages"]:
        flags = record["flags"]
        for flag in flags:
            blocking = flag["code"] in {"TIME_BUDGET", "NO_EXTRACTED_TEXT", "PDF_HEADING_CANDIDATE"}
            issues.append({**flag, "source_id": structure.source_id, "page": record["page"],
                           "blocking": blocking})
        if any(zone["gutters"] for zone in record["zones"]):
            issues.append(issue("COLUMNS_DETECTED", "Check order near column and spanning-item transitions",
                                source_id=structure.source_id, page=record["page"]))
        page_records.append({key: record[key] for key in
                             ("page", "printed_page", "extraction_method", "line_count", "zones", "flags",
                              "mean_line_confidence")})
        for block_id in record["element_order"]:
            field, unit = by_id[block_id]
            if field == "sections":
                current = structure.section(unit["title"], unit["level"], unit["number"],
                                            **location_pdf(unit))
                section_map[block_id] = current
                active = current
                continue
            target = section_map.get(unit.get("section_id"))
            if field != "paragraphs":
                target = target or active
            if target is None and first_heading:
                if front is None:
                    front = structure.section("前置材料（定位区）", 0, role="front_matter",
                                              **location_pdf(unit))
                    structure.current = active or front
                target = front
            loc = location_pdf(unit)
            if field == "tables":
                caption = unit.get("caption")
                loc["label"] = f"Table {unit['number']}" if unit.get("number") else None
                if caption:
                    loc["bbox"] = caption["bbox"]
                    loc["locator"] = caption["block_id"]
                if unit.get("rows"):
                    loc["table_rows"] = unit["rows"]
                loc["review_required"] = True
                text = caption["text"] if caption else "表格版面候选，题注未定位"
                # Multiple table panels on the same page can share a caption locator.
                loc["locator"] = unit["block_id"]
                structure.add(text, "table", target, **loc)
            elif field == "figures":
                loc["label"] = f"Figure {unit['number']}" if unit.get("number") else None
                loc["review_required"] = True
                structure.add(unit["text"], "figure", target, **loc)
            elif field == "equations":
                loc["label"] = unit.get("number")
                loc["review_required"] = True
                structure.add(unit["text"], "equation", target, **loc)
            else:
                loc["raw_lines"] = [line["text"] for line in unit.get("raw_lines", [])]
                if unit.get("possible_continuation_of"):
                    loc["possible_continuation_of"] = unit["possible_continuation_of"]
                structure.add(unit["text"], "paragraph", target, **loc)

    references_by_page = {section["page"]: section for section in structure.sections
                          if section["role"] == "references"}
    if references_by_page:
        positions = sorted(references_by_page)
        for unit in paper["references"]:
            for fragment in unit["anchors"]:
                page = fragment["page"]
                reference_section = next((references_by_page[position] for position in reversed(positions)
                                          if position <= page), None)
                if reference_section is None:
                    continue
                loc = location_pdf(fragment)
                loc["label"] = unit.get("label")
                if not fragment.get("text"):
                    if page != unit["page"]:
                        continue
                    fragment = unit
                structure.add(fragment.get("text"), "reference", reference_section, **loc)

    def standalone_unit(unit, kind, target=None):
        loc = location_pdf(unit)
        return structure.add(unit["text"], kind, target, **loc)

    if title_unit and title:
        if front is None:
            original = structure.current
            front = structure.section("前置材料（定位区）", 0, role="front_matter",
                                      **location_pdf(title_unit))
            structure.current = original
        standalone_unit(title_unit, "title", front)
    identity_lines = [unit for unit in paper["headers_footers"]
                      if unit["page"] == 1 and unit.get("kind") == "publication_imprint"]
    # Some backends classify first-page imprint lines as footnotes.
    identity_lines += [unit for unit in paper["footnotes"]
                       if unit["page"] == 1 and unit["bbox"] and unit["bbox"][1] > registry[1]["height"] * .77]
    for unit in identity_lines:
        if front:
            standalone_unit(unit, "publication_imprint", front)
    for unit in paper["footnotes"]:
        if unit in identity_lines:
            continue
        earlier = [section for section in structure.sections
                   if section.get("page", 1) <= unit["page"] and section["role"] != "front_matter"]
        target = earlier[-1] if earlier else front
        standalone_unit(unit, "footnote", target)
    if not any(section["role"] == "body" for section in structure.sections) and any(page.lines for page in pages):
        issues.append(issue("NO_PDF_HEADINGS", "No headings recognized. Check the original PDF structure",
                            source_id=structure.source_id, blocking=True))
    abstract_ids = {section["section_id"] for section in structure.sections if section["role"] == "abstract"}
    abstract = "\n\n".join(unit["text"] for unit in structure.units
                           if unit["section_id"] in abstract_ids and unit["kind"] == "paragraph") or None
    return {"title": title, "abstract": abstract, "page_count": len(pages),
            "pdf_metadata": meta, "pages": page_records, "engine_diagnostics": diagnostics}, issues


def text_structure(text, structure, markdown=False, root_locator=""):
    lines = text.splitlines()
    title = None
    paragraph = []
    fence = None

    def flush():
        if paragraph:
            start, end = paragraph[0][0], paragraph[-1][0]
            loc = f"{root_locator}L{start}" + (f"-L{end}" if start != end else "")
            role = structure.current["role"] if structure.current else None
            joined = "\n".join(line for _, line in paragraph)
            caption = caption_match(paragraph[0][1])
            eq = EQUATION_NUMBER.search(joined)
            if caption:
                kind, number, _ = caption
                prefix = "Figure" if kind == "figure" else "Table"
                structure.add(joined, kind, locator=loc, label=f"{prefix} {number}")
            elif eq and OPERATORS.search(joined) and not joined.lstrip().startswith(("```", "~~~")):
                structure.add(joined, "equation", locator=loc, label=eq[1], review_required=True)
            else:
                structure.add(joined, "reference" if role == "references" else "paragraph", locator=loc)
            paragraph.clear()

    index = 0
    while index < len(lines):
        raw = lines[index]
        value = raw.strip()
        lineno = index + 1
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", raw) if markdown else None
        if fence or marker:
            if marker and fence is None:
                flush()
                fence = marker[1]
            paragraph.append((lineno, raw))
            if (marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence)
                    and not marker[2].strip() and len(paragraph) > 1):
                fence = None
                flush()
            index += 1
            continue
        heading = re.match(r"^ {0,3}(#{1,6})\s+(.+?)\s*#*\s*$", raw) if markdown else None
        at_boundary = index == 0 or not lines[index - 1].strip()
        setext = (markdown and value and at_boundary and index + 1 < len(lines) and
                  re.fullmatch(r"\s*(=+|-{2,})\s*", lines[index + 1]))
        numbered = HEADING_PREFIX.match(value)
        inline_abstract = re.match(r"^(Abstract|摘要)\s*[:：]\s*(\S.*)$", value, re.I)
        level = None
        number = None
        if heading or setext:
            level = len(heading[1]) if heading else (1 if setext[1][0] == "=" else 2)
            value = heading[2] if heading else value
            numbered = HEADING_PREFIX.match(value)
            if numbered:
                number, value = numbered.groups()
        elif inline_abstract and at_boundary:
            level, value = 1, inline_abstract[1]
        elif at_boundary and (KNOWN.fullmatch(value) or REFERENCES.fullmatch(value) or ABSTRACT.fullmatch(value)):
            level = 1
        elif (not markdown and at_boundary and numbered and not value.endswith((".", "。", ",")) and
              1 <= len(numbered[2].split()) <= 12 and
              (not structure.current or structure.current["role"] != "references")):
            number, value = numbered.groups()
            level = number.rstrip(".").count(".") + 1
        if level is not None:
            flush()
            loc = f"{root_locator}L{lineno}" + (f"-L{lineno+1}" if setext else "")
            is_title = ((heading or setext) and level == 1 and not structure.sections and not number
                        and not KNOWN.fullmatch(value) and not ABSTRACT.fullmatch(value)
                        and any(re.match(r"^ {0,3}#{2,6}\s", line) or
                                KNOWN.fullmatch(line.lstrip("# ").strip()) for line in lines[index+1:]))
            if is_title:
                title = value
                structure.section(value, level, role="front_matter", locator=loc)
                structure.add(value, "title", locator=loc)
            else:
                structure.section(value, level, number, locator=loc)
                if inline_abstract and not heading:
                    structure.add(inline_abstract[2], locator=loc)
            if setext:
                index += 1
        elif not value or (structure.current and structure.current["role"] == "abstract"
                           and FRONT_BREAK.match(value)):
            flush()
            if value:
                structure.section("前置材料（定位区）", 0, role="front_matter",
                                  locator=f"{root_locator}L{lineno}")
                paragraph.append((lineno, raw))
        else:
            paragraph.append((lineno, raw))
        index += 1
    flush()
    if (len(structure.sections) > 1 and structure.sections[0]["role"] == "unheaded"
            and structure.sections[1]["role"] == "abstract"):
        structure.sections[0].update(title="前置材料（定位区）", role="front_matter")
    return title


def json_structure(data, structure):
    title = None

    def visit(value, path="", level=1, kind=None, target=None):
        if isinstance(value, list):
            for index, item in enumerate(value):
                visit(item, pointer(path, index), level, kind, target)
            return
        if isinstance(value, str):
            if "\n" in value and not kind and not target:
                text_structure(value, structure, markdown=True, root_locator=f"{path}#")
            else:
                structure.add(value, kind or "paragraph", target, locator=path or "$")
            return
        if not isinstance(value, dict):
            if value is not None:
                structure.add(str(value), kind or "paragraph", target, locator=path or "$")
            return
        loc = {"locator": path or "$"}
        native_id = value.get("id") or value.get("paragraph_id") or value.get("section_id") or value.get("@id")
        if type(native_id) in (str, int):
            loc["native_id"] = native_id
        label = text_value(value.get("label")) or text_value(value.get("number"))
        if kind and kind != "paragraph":
            text = text_value(value) or "\n".join(f"{key}: {item}" for key, item in value.items())
            structure.add(text, kind, target, label=label or None, **loc)
            return
        name = text_value(value.get("title")) or text_value(value.get("heading"))
        parent = target
        if not name and not any(key in value for key in (*OBJECT_KEYS, "body", "sections", "sec",
                                                         "subsections", "paragraphs", "p")):
            for key in ("text", "#text", "value", "content"):
                if isinstance(value.get(key), str):
                    structure.add(value[key], "paragraph", parent,
                                  **{**loc, "locator": pointer(path, key)})
                    return
        if value.get("paragraph_id") is None and name and (level > 1 or path and not
                                                            any(key in value for key in ("abstract", "metadata"))):
            parent = structure.section(name, level, label or None, **loc)
        for key, item in value.items():
            if key in {"title", "heading", "label", "number", "id", "@id", "section_id", "paragraph_id"}:
                continue
            child_path = pointer(path, key)
            if key in BODY_KEYS:
                heading_child = key in {"sections", "sec", "subsections"}
                if heading_child:
                    visit(item, child_path, level + (1 if parent else 0))
                elif isinstance(item, str) and parent:
                    structure.add(item, "paragraph", parent, **{**loc, "locator": child_path})
                else:
                    visit(item, child_path, level, target=parent)
            elif key in OBJECT_KEYS:
                object_kind = OBJECT_KEYS[key]
                if object_kind == "reference" and not (parent and parent["role"] == "references"):
                    ref_title = "Bibliography" if key == "bibliography" else "References"
                    reference_section = structure.section(ref_title, level, locator=child_path,
                                                          role="references")
                    visit(item, child_path, level, object_kind, reference_section)
                else:
                    visit(item, child_path, level, object_kind, parent)
            elif isinstance(item, (str, int, float, bool)):
                structure.add(f"{key}: {item}", "paragraph", parent, locator=child_path)
            elif isinstance(item, (list, dict)):
                visit(item, child_path, level, target=parent)
        if parent:
            structure.current = parent

    root = data
    root_path = ""
    if isinstance(root, dict):
        for key in ("paper", "article", "document"):
            if isinstance(root.get(key), dict):
                root_path = pointer(root_path, key)
                root = root[key]
                break
    if isinstance(root, dict):
        metadata_sources = [(pointer(root_path, key), root[key]) for key in ("metadata", "article-meta", "front")
                            if isinstance(root.get(key), dict)]
        meta_path, metadata = metadata_sources[0] if metadata_sources else (root_path, {})
        title_sources = [(pointer(root_path, "title"), root.get("title"))]
        title_sources.extend((pointer(path, key), obj.get(key)) for path, obj in metadata_sources
                             for key in ("title", "article-title"))
        title_path, title = next(((path, text) for path, value in title_sources
                                  if (text := text_value(value).strip())), (root_path or "$", None))
        other_meta = ("authors", "author", "doi", "venue", "journal", "conference", "publication_type",
                      "document_type", "version", "year", "publisher", "arxiv", "type")
        if title or any(key in root or key in metadata for key in other_meta):
            structure.section("前置材料（定位区）", 0, role="front_matter", locator=title_path)
            if title:
                structure.add(title, "title", locator=title_path)
            for key in other_meta:
                if key in root:
                    structure.add(f"{key}: {root[key]}", "publication_imprint", locator=pointer(root_path, key))
                elif key in metadata:
                    structure.add(f"{key}: {metadata[key]}", "publication_imprint",
                                  locator=pointer(meta_path, key))
        abstract_key = next((key for key in ("abstract", "summary") if key in root), None)
        if abstract_key:
            abs_path = pointer(root_path, abstract_key)
            target = structure.section("Abstract" if abstract_key == "abstract" else "Summary",
                                       1, role="abstract", locator=abs_path)
            visit(root[abstract_key], abs_path, target=target)
        structure.current = None
        skip = {*other_meta, "title", "abstract", "summary", "metadata", "article-meta", "front"}
        for key, value in root.items():
            if key in skip:
                continue
            path = pointer(root_path, key)
            if key in OBJECT_KEYS:
                kind = OBJECT_KEYS[key]
                target = structure.section("Bibliography" if key == "bibliography" else "References",
                                           1, role="references", locator=path) if kind == "reference" else None
                visit(value, path, kind=kind, target=target)
            else:
                if key in BODY_KEYS or isinstance(value, (dict, list)):
                    visit(value, path)
                elif value is not None:
                    structure.add(f"{key}: {value}", locator=path)
    else:
        visit(root, root_path)
    return title


def publication_identity(structure, pdf_meta):
    front_ids = {section["section_id"] for section in structure.sections
                 if section["role"] == "front_matter"}
    candidates = [unit for unit in structure.units
                  if unit["kind"] == "publication_imprint" or unit["section_id"] in front_ids][:45]
    if not candidates:
        candidates = [unit for unit in structure.units[:6]
                      if unit["kind"] == "paragraph" and len(unit["text"]) < 600]
    evidence = []
    content = []
    version_patterns = {
        "formal_publication": re.compile(
            r"\b(?:Proceedings of|Leibniz International Proceedings|Dagstuhl Publishing|"
            r"ACM Transactions on|IEEE Transactions on|published in|"
            r"(?:(?:publication_type|document_type)\s*:\s*)?(?:journal|conference)[ _-]article)\b"
            r"|正式发表|期刊论文|会议论文", re.I),
        "preprint": re.compile(r"^\s*arXiv\s*:|\b(?:preprint|working paper|medRxiv|bioRxiv)\b|预印本", re.I),
        "thesis": re.compile(r"\b(?:thesis|dissertation)\b|学位论文|硕士论文|博士论文", re.I),
        "technical_report": re.compile(r"\btechnical[ _-]report\b|技术报告", re.I),
    }
    classifications = set()
    for text, loc in [*((unit["text"], anchor(unit)) for unit in candidates),
                      *((value, {"source_id": structure.source_id, "locator": f"PDF metadata /{key}"})
                        for key, value in pdf_meta.items() if key in ("subject", "keywords"))]:
        if garbled_ratio(text):
            continue
        content.append(text)
        line_types = {kind for kind, pattern in version_patterns.items() if pattern.search(text)}
        if "related version" in text.lower() or "full version" in text.lower():
            line_types.discard("preprint")
        classifications.update(line_types)
        if line_types or DOI.search(text) or ARXIV.search(text):
            evidence.append({"clue": text[:500], "location": loc})
    text = "\n".join(content)
    doi = DOI.search(text)
    related = list(dict.fromkeys(match[1].rstrip(".") for match in ARXIV.finditer(text)))
    kind = next(iter(classifications)) if len(classifications) == 1 else "unknown"
    return {"type": kind, "basis": "source_clues" if evidence else "not_reported",
            "doi": doi[0].rstrip(".,;") if doi else None, "arxiv_ids": related, "evidence": evidence[:20],
            "candidate_types": sorted(classifications)}


def extract_document(path, source_id, work_dir, remaining, ocr_lang):
    structure = Structure(source_id)
    if path.suffix.lower() == ".pdf":
        details, issues = pdf_structure(path, structure, work_dir, remaining, ocr_lang)
    else:
        if path.suffix.lower() == ".json":
            title = json_structure(read_json(path), structure)
        else:
            text = path.read_text(encoding="utf-8-sig")
            if "\x00" in text:
                raise ValueError("Input includes NUL characters")
            title = text_structure(text, structure, path.suffix.lower() == ".md")
        abstract_ids = {section["section_id"] for section in structure.sections if section["role"] == "abstract"}
        abstract = "\n\n".join(unit["text"] for unit in structure.units
                               if unit["section_id"] in abstract_ids) or None
        details, issues = {"title": title, "abstract": abstract}, []
    structure.finalize()
    details["publication_identity"] = publication_identity(structure, details.pop("pdf_metadata", {}))
    if not structure.units and not any(item["code"] == "NO_DOCUMENT_TEXT" for item in issues):
        issues.append(issue("NO_DOCUMENT_TEXT", "No anchorable text was extracted", source_id=source_id,
                            blocking=True))
    for unit in structure.units:
        if garbled_ratio(unit["text"]):
            issues.append(issue("SOURCE_GLYPHS_UNCERTAIN", "Check the original glyphs at this location",
                                **anchor(unit)))
    return structure, details, issues
