#!/usr/bin/env python3
"""Index independent papers and retrieve bounded, citable reading slices."""

import argparse
from collections import defaultdict
import hashlib
from itertools import chain
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

sys.dont_write_bytecode = True

MANIFEST = "corpus-manifest.json"
BUNDLE = (MANIFEST, "primary-material.json", "secondary-material.json",
          "secondary-publisher.xml", "material.json")
ROLES = dict(zip(BUNDLE[1:4], ("primary", "secondary", "secondary")))
FORMATS = {".json", ".xml", ".jats", ".nxml", ".pdf", ".md", ".txt"}
XML_FORMATS = {".xml", ".jats", ".nxml"}
PAPERS = ("papers", "articles", "documents", "sources", "materials")
PARAS = ("paragraphs", "body_paragraphs", "jats_paragraphs", "paragraph_index")
NESTED_TEXT = (*PARAS, "sections", "abstract", "body", "text", "content",
               "full_text", "fulltext", "data", "material")
IDS = ("source_id", "paper_id", "article_id", "document_id", "paper_source_id", "source")
META = {"doi": ("doi", "DOI", "article_doi"), "title": ("title", "article_title"),
        "authors": ("authors", "author_list"), "year": ("year", "publication_year"),
        "license": ("license", "licence", "license_id", "license_url"),
        "version": ("version", "article_type"),
        "source_sha256": ("source_sha256", "sha256", "source_hash", "original_sha256")}
INPUT_ROOT = Path("/input")
OUTPUT_ROOT = Path("/app/output")
INDEX_NAME, UNITS_NAME, CLOCK_NAME = "corpus_index.json", "paper_units.md", "kg_clock.json"
GATES = ((150, "probe_and_checkpoint"), (660, "extract_and_align"),
         (780, "query_and_audit"), (840, "deliver_and_verify"), (900, "reserve"))
CONTROL_NAMES = {"case.json", "task.md", "result.json", INDEX_NAME, UNITS_NAME, CLOCK_NAME}
ABBREVIATION = re.compile(r"(?P<words>(?:[^\W\d_][\w-]*[ \t]+){1,12})\((?P<short>[A-Z][A-Z0-9]{1,9})\)")


def decode_json(raw, location):
    def unique(pairs):
        record = {}
        for key, value in pairs:
            if key in record:
                raise ValueError(f"{location}: duplicate JSON key {key!r}")
            record[key] = value
        return record

    value = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
    # Reject non-JSON numbers and unpaired surrogate escapes as well.
    json_text(value).encode("utf-8")
    return value


def read_json(path):
    return decode_json(path.read_bytes(), path)


def json_text(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n"


def write(path, content, *, create=False):
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
        if create:
            os.link(name, path)
        else:
            os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def inside(path, root):
    return path == root or root in path.parents


def touches(path, root):
    return any(inside(candidate, base)
               for candidate in (Path(os.path.abspath(path)), path.resolve())
               for base in (root, root.resolve()))


def input_file(path):
    if touches(path, OUTPUT_ROOT):
        raise ValueError(f"Workbench/graph input points to the delivery directory: {path}")
    return path.resolve()


def work_directory(path):
    if any(touches(path, protected) for protected in (INPUT_ROOT, OUTPUT_ROOT)):
        raise ValueError(f"Protected work directory: {path}")
    return path.resolve()


def protect_targets(work, names, inputs):
    protected = {path.resolve() for path in inputs if path is not None}
    for name in names:
        target = work / name
        if target in protected or target.resolve() in protected or touches(target, OUTPUT_ROOT):
            raise ValueError(f"Working file aliases a protected path: {target}")


def first(row, keys):
    return next((row[key] for key in keys if row.get(key) not in (None, "")), None)


def flat(text):
    return " ".join(text.split())


def abbreviation_forms(text):
    for match in ABBREVIATION.finditer(text):
        short = match["short"]
        tokens = list(re.finditer(r"[^\s-]+", match["words"]))
        if len(tokens) < len(short):
            continue
        words = tokens[-len(short):]
        if "".join(token[0][0] for token in words).upper() == short:
            start = match.start("words") + words[0].start()
            yield short, text[start:match.end("words")].strip(), text[start:match.end()]


def canonical_doi(value):
    if not isinstance(value, str):
        return None
    value = re.sub(r"^(https?://(?:dx\.)?doi\.org/|doi:\s*)", "", value.strip(), flags=re.I)
    return value.casefold() if re.fullmatch(r"10\.\d{4,9}/\S+", value) else None


def identity(row, keys=IDS):
    value = first(row, keys)
    if isinstance(value, dict):
        value = first(value, (*IDS, "id", "doi"))
    return value.strip() if isinstance(value, str) and value.strip() else None


def metadata(row):
    if not isinstance(row, dict):
        return {}
    nested = first(row, ("metadata", "article_meta", "paper", "bibliographic"))
    row = {**nested, **row} if isinstance(nested, dict) else row
    result = {key: first(row, names) for key, names in META.items()}
    result["doi"] = canonical_doi(result["doi"])
    return {key: value for key, value in result.items() if value is not None}


def named_paths(value):
    if isinstance(value, dict):
        for key, child in value.items():
            if key not in {"metadata", "output_contract", "outputs", "output"}:
                yield from named_paths(child)
    elif isinstance(value, list):
        for child in value:
            yield from named_paths(child)
    elif isinstance(value, str) and "\n" not in value and "://" not in value:
        path = Path(value)
        if path.suffix.lower() in FORMATS:
            yield path


def json_rows(value, group="", context=(None, None, None), keyed_id=None, ignore_identity=False):
    if isinstance(value, list):
        for item in value:
            yield from json_rows(item, group, context)
        return
    sid, doi, heading = context
    if isinstance(value, str):
        if value.strip() and group not in PAPERS:
            yield sid, doi, heading, keyed_id, value.strip()
        return
    if not isinstance(value, dict):
        return
    if not ignore_identity:
        own_sid = identity(value, (*IDS, "id") if group in PAPERS else IDS)
        own_doi = metadata(value).get("doi")
        if (own_sid and own_sid != sid) or (own_doi and own_doi != doi):
            sid, doi = own_sid, own_doi
    section = first(value, ("section", "section_title", "section_path", "heading"))
    if section is None and group == "sections":
        section = value.get("title")
    if isinstance(section, list):
        section = " / ".join(map(str, section))
    if isinstance(section, str):
        heading = section
    ids = ("paragraph_id", "jats_paragraph_id", "jats_id", "para_id", "pid")
    if group in PARAS:
        ids += ("id", "@id")
    paragraph_id = first(value, ids) or keyed_id
    body = first(value, ("text", "paragraph_text", "content", "plain_text",
                         "verbatim_text", "value", "paragraph"))
    if isinstance(body, str) and body.strip() and (paragraph_id or group in PARAS):
        yield sid, doi, heading, str(paragraph_id) if paragraph_id else None, body.strip()
        return
    for key, child in value.items():
        if key in PAPERS and isinstance(child, (list, dict)):
            yield from json_rows(child, key, (None, None, None))
        elif key in NESTED_TEXT:
            yield from json_rows(child, key, (sid, doi, heading))
        elif group in PAPERS and isinstance(child, (list, dict)):
            yield from json_rows(child, group, (key, None, heading))
        elif group in PARAS and isinstance(child, (str, dict)):
            if key not in {*IDS, *ids, "section", "section_title", "section_path",
                           "title", "heading", *META, "metadata"}:
                yield from json_rows(child, group, (sid, doi, heading), key)
        elif group == "sections" and isinstance(child, (list, dict)):
            yield from json_rows(child, "sections", (sid, doi, key))


def xml_documents(raw):
    root = ET.fromstring(raw)
    for element in root.iter():
        element.tag = element.tag.rsplit("}", 1)[-1]
    articles = [root] if root.tag == "article" else root.findall("./article") or root.findall(".//article")
    if not articles:
        raise ValueError("No JATS article element")

    def paragraphs(element, section):
        if element.tag == "sec":
            title = element.find("title")
            if title is not None:
                section = " / ".join(filter(None, (section, flat("".join(title.itertext())))))
        if element.tag == "p":
            text = "".join(element.itertext()).strip()
            if text:
                yield (None, None, section, element.get("id") or
                       element.get("{http://www.w3.org/XML/1998/namespace}id"), text)
        elif element.tag not in {"sub-article", "response", "ref-list"}:
            for child in element:
                yield from paragraphs(child, section)

    front = "./front/article-meta"
    for article in articles:
        title = article.find(f"{front}/title-group/article-title")
        details = {"doi": canonical_doi(article.findtext(f"{front}/article-id[@pub-id-type='doi']")),
                   "title": flat("".join(title.itertext())) if title is not None else None}
        sid = article.get("id")
        rows = [row for element in article.findall(f"{front}/abstract") + article.findall("./body")
                for row in paragraphs(element, "Abstract" if element.tag == "abstract" else None)]
        yield sid, {key: value for key, value in details.items() if value}, rows


def pdf_pages(path):
    try:
        output = subprocess.check_output(
            ["pdftotext", "-layout", "-enc", "UTF-8", str(path), "-"],
            stderr=subprocess.PIPE, timeout=45)
        pages = output.decode("utf-8").split("\f")
        return pages[:-1] if pages[-1] == "" else pages
    except (OSError, subprocess.SubprocessError) as poppler_error:
        try:
            import fitz
            with fitz.open(path) as document:
                return [page.get_text() for page in document]
        except (ImportError, AttributeError, RuntimeError, ValueError, OSError) as fitz_error:
            raise ValueError(f"PDF text unavailable (pdftotext: {poppler_error}; PyMuPDF: {fitz_error})") from fitz_error


class Corpus:
    def __init__(self):
        self.sources = {}
        self.by_doi = {}
        self.by_id = defaultdict(set)
        self.by_file = defaultdict(set)
        self.by_slot = defaultdict(set)
        self.warnings = []

    def known(self, token, doi, path=None, slot=None):
        choices = []
        if doi in self.by_doi:
            choices.append(self.by_doi[doi])
        if path:
            choices.extend(sorted(self.by_file[path]))
        if slot:
            choices.extend(sorted(self.by_slot[slot]))
        if token and len(self.by_id[token]) == 1:
            choices.extend(self.by_id[token])
        return next((key for key in choices if not doi or self.sources[key].get("doi") in (None, doi)), None)

    def register(self, token, details, path, *, slot=None, declared=(), bind=True):
        doi = details.get("doi")
        bound_paths = list(dict.fromkeys([*declared, *([path] if bind else [])]))
        bound = {key for name in bound_paths for key in self.by_file[name]}
        bound.update(self.by_slot[slot] if slot else ())
        by_doi = self.by_doi.get(doi)
        compatible = {key for key in bound if not doi or self.sources[key].get("doi") in (None, doi)}
        key = by_doi or (next(iter(compatible)) if len(compatible) == 1 else None)
        if key is None and not bound:
            key = self.known(token, doi)
            if key and slot and any(other[0] == slot[0] and other != slot and key in members
                                    for other, members in self.by_slot.items()):
                self.warnings.append(f"{path.name}: reused paper identifier {token!r} across independent slots.")
                key = None
        if key is None:
            base = token or doi or (slot[1] if slot else path.stem)
            key, suffix = base, 2
            while key in self.sources:
                key = f"{base}-{suffix}"
                suffix += 1
            self.sources[key] = {"source_id": key, "files": [], "paragraphs": {}}
        if bound - {key}:
            self.warnings.append(f"{path.name}: competing identities {sorted(bound | {key})}; kept separate.")
        source = self.sources[key]
        for field, value in details.items():
            if source.setdefault(field, value) != value:
                self.warnings.append(f"{path.name}: conflicting {field} for {key}; retained first declaration.")
        if doi:
            self.by_doi[doi] = key
        for name in bound_paths:
            self.by_file[name].add(key)
        if slot:
            self.by_slot[slot].add(key)
        for label in (key, token):
            if label:
                self.by_id[label].add(key)
        return key

    def manifest(self, data, path):
        entries = first(data, (*PAPERS, "corpus", "entries")) if isinstance(data, dict) else data
        if entries is None and isinstance(data, dict):
            entries = [data] if identity(data, (*IDS, "id")) or metadata(data).get("doi") else data
        if isinstance(entries, dict):
            entries = [{"id": key, **row} for key, row in entries.items() if isinstance(row, dict)]
        if not isinstance(entries, list) or not entries:
            raise ValueError("No paper records in corpus manifest")
        result = []
        for row in entries:
            if not isinstance(row, dict):
                self.warnings.append(f"{path.name}: skipped a non-object paper record.")
                continue
            files = sorted({input_file(path.parent / name) for name in named_paths(row)
                            if name.name not in {MANIFEST, BUNDLE[-1], *CONTROL_NAMES}})
            role = next((ROLES[name.name] for name in files if name.name in ROLES),
                        first(row, ("role", "slot")))
            slot = (path.parent, role) if role in ("primary", "secondary") else None
            result.append(self.register(identity(row, (*IDS, "id")), metadata(row), path,
                                        slot=slot, declared=files, bind=False))
        return result

    def add(self, key, path, number, paragraph_id, section, text, anchor, page=None):
        unit = paragraph_id or (f"pdf-page-{page}" if page else f"text:{path.stem}:{number}")
        location = {"path": str(path), "anchor_type": anchor, "page": page}
        source = self.sources[key]
        paragraph = source["paragraphs"].setdefault(unit, {
            "unit_id": unit, "paragraph_id": paragraph_id, "section": section, "text": text,
            "locations": [], "variants": []})
        if text == paragraph["text"] and anchor == (paragraph["locations"] or [location])[0]["anchor_type"]:
            if location not in paragraph["locations"]:
                paragraph["locations"].append(location)
            if paragraph["section"] is None:
                paragraph["section"] = section
        else:
            variant = {**location, "text": text, "section": section}
            if variant not in paragraph["variants"]:
                paragraph["variants"].append(variant)
                if any(item["path"] == str(path) for item in paragraph["locations"]):
                    self.warnings.append(f"{key}/{unit}: repeated anchor with differing text in {path.name}.")

    def rows(self, path, rows, default, *, aggregate=False, identify=False, fixed=False):
        found = []
        for number, (token, doi, section, paragraph_id, text) in enumerate(rows, 1):
            key = default
            if token or doi:
                if default and (doi and self.sources[default].get("doi") == doi or
                                token and default in self.by_id[token] and not doi):
                    matched = default
                else:
                    matched = self.known(token, doi)
                by_token = self.by_id[token] if token else set()
                if matched and by_token and matched not in by_token:
                    matched = None
                if matched and default and fixed and matched != default:
                    matched = None
                if not matched and identify and not by_token:
                    matched = self.register(token, {"doi": doi} if doi else {}, path, bind=False)
                key = matched
            elif aggregate and paragraph_id:
                matches = {sid for sid, source in self.sources.items()
                           if paragraph_id in source["paragraphs"]
                           and any(flat(item["text"]) == flat(text)
                                   for item in snapshots(source["paragraphs"][paragraph_id])
                                   if item["anchor_type"] == "jats")}
                key = next(iter(matches)) if len(matches) == 1 else None
            if key is None:
                self.warnings.append(f"{path.name}/{paragraph_id or number}: unassigned or conflicting paragraph excluded.")
                continue
            anchor = "jats" if paragraph_id else "text"
            self.add(key, path, number, paragraph_id, section, text, anchor)
            found.append(key)
        return list(dict.fromkeys(found))


def snapshots(paragraph):
    common = {"text": paragraph["text"], "section": paragraph.get("section")}
    return [{**loc, **common, "page": loc.get("page")} for loc in paragraph["locations"]] + [
        {**variant, "page": variant.get("page")} for variant in paragraph.get("variants", [])]


def discover(case, controls, requested, work):
    found, missing = set(), []
    for path in requested:
        path = input_file(path)
        if path.is_dir():
            for item in path.rglob("*"):
                if item.suffix.lower() in FORMATS and item.name not in CONTROL_NAMES and item.is_file():
                    if not touches(item, OUTPUT_ROOT) and not inside(item.resolve(), work):
                        found.add(item.resolve())
        elif path.is_file() and path.name not in CONTROL_NAMES:
            found.add(path)
        elif not path.is_file():
            missing.append(str(path))
    bases = ([controls[0].parent] if controls[0] else []) + [
        item if item.is_dir() else item.parent for item in requested]
    declared = {key: value for key, value in case.items()
                if key in {*PAPERS, "input", "inputs", "material", "artifacts", "files",
                           "attachments", "resources", "input_artifacts"}
                or key.startswith(("input_", "material_")) or key.endswith(("_files", "_file", "_path"))}
    for path in named_paths(declared):
        candidates = [base / path for base in bases]
        match = next((base for base in candidates if not touches(base, OUTPUT_ROOT) and base.is_file()), None)
        if match and match.name not in CONTROL_NAMES:
            found.add(match.resolve())
        elif path.name not in CONTROL_NAMES:
            missing.append(str(path))
    for parent in sorted({path.parent for path in found if path.name in BUNDLE}):
        for name in BUNDLE:
            item = parent / name
            if not touches(item, OUTPUT_ROOT) and item.is_file():
                found.add(item.resolve())
    for manifest in sorted(path for path in found if path.name == MANIFEST):
        try:
            data = read_json(manifest)
        except (OSError, ValueError):
            continue  # Ingestion reports the original parse error.
        for path in named_paths(data):
            path = manifest.parent / path
            if path.name in CONTROL_NAMES or touches(path, OUTPUT_ROOT):
                continue
            if path.is_file():
                found.add(path.resolve())
            else:
                missing.append(str(path))
    found.difference_update(path for path in controls if path is not None)
    priority = {name: i for i, name in enumerate(BUNDLE)}
    return sorted(found, key=lambda path: (priority.get(path.name, len(BUNDLE) - 2)
                                           if path.name != BUNDLE[-1] else len(BUNDLE), path)), missing


def ingest(corpus, path, revised):
    raw = path.read_bytes()
    record = {"path": str(path), "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(), "source_ids": []}
    suffix, name = path.suffix.lower(), path.name
    role = ROLES.get(name)
    slot = (path.parent, role) if role else None
    try:
        if suffix == ".json":
            data = decode_json(raw, path)
            if name == MANIFEST:
                record["source_ids"] = corpus.manifest(data, path)
            else:
                aggregate = revised and name == BUNDLE[-1]
                partitioned = isinstance(data, dict) and any(isinstance(data.get(key), (dict, list)) for key in PAPERS)
                root = data if isinstance(data, dict) and not (aggregate or partitioned) else {}
                token, details = identity(root, (*IDS, "id")), metadata(root)
                rows = iter(json_rows(data, ignore_identity=aggregate or partitioned))
                first_row = next(rows, None)
                if first_row is None and not (slot or corpus.by_file[path] or details.get("doi")):
                    return record
                if first_row is not None:
                    rows = chain((first_row,), rows)
                default = None if aggregate or partitioned else corpus.register(token, details, path, slot=slot)
                record["source_ids"] = corpus.rows(path, rows, default,
                                                   aggregate=aggregate, identify=partitioned and not aggregate,
                                                   fixed=bool(slot or corpus.by_file[path]))
                if not record["source_ids"] and default:
                    record["source_ids"] = [default]
                    record["warning"] = "No readable text attributed to this paper in this file."
        elif suffix in XML_FORMATS:
            docs = list(xml_documents(raw))
            for token, details, rows in docs:
                key = corpus.register(token, details, path, slot=slot, bind=len(docs) == 1)
                record["source_ids"].extend(corpus.rows(path, rows, key) or [key])
            if not any(rows for _, _, rows in docs):
                record["warning"] = "JATS article has no readable paragraph text."
        elif suffix == ".pdf":
            key = corpus.register(None, {}, path)
            record["source_ids"] = [key]
            pages = pdf_pages(path)
            record["physical_pages"] = len(pages)
            record["empty_pages"] = []
            for page, text in enumerate(pages, 1):
                if text.strip():
                    corpus.add(key, path, page, None, None, text.strip(), "pdf_page", page)
                else:
                    record["empty_pages"].append(page)
            if not pages or len(record["empty_pages"]) == len(pages):
                record["warning"] = "PDF has no extractable text; inspect the rendered pages if available."
        else:
            key = corpus.register(None, {}, path)
            record["source_ids"] = [key]
            for number, text in enumerate(re.split(r"\n[ \t]*\n", raw.decode("utf-8-sig")), 1):
                if text.strip():
                    corpus.add(key, path, number, None, None, text.strip(), "text")
    except (ValueError, OSError, ET.ParseError) as exc:
        record["error"] = str(exc)
    record["source_ids"] = list(dict.fromkeys(record["source_ids"]))
    for key in record["source_ids"]:
        corpus.sources[key]["files"].append(str(path))
    return record


def index_corpus(args, work):
    case_path = input_file(args.case_json) if args.case_json else None
    task_path = input_file(args.task_md or case_path.parent / "task.md") if args.task_md or case_path else None
    case = read_json(case_path) if case_path else {}
    if not isinstance(case, dict) or not isinstance(case.get("output_contract", {}), (dict, list)):
        raise ValueError("case.json must be an object with an object or list output_contract")
    task = {"path": str(task_path), "available": task_path.is_file()} if task_path else None
    if task and task["available"]:
        raw = task_path.read_bytes()
        raw.decode("utf-8-sig")
        task.update(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
    requested = args.input or [case_path.parent if case_path else INPUT_ROOT]
    files, missing = discover(case, (case_path, task_path), requested, work)
    if task and not task["available"]:
        missing.append(str(task_path))
    protect_targets(work, (INDEX_NAME, UNITS_NAME, CLOCK_NAME), (case_path, task_path, *files))
    started = clock(work, args.started_at)
    corpus, records = Corpus(), []
    revised = any(path.name in BUNDLE[:-1] for path in files)
    for path in files:
        try:
            records.append(ingest(corpus, path, revised))
        except OSError as exc:
            records.append({"path": str(path), "source_ids": [], "error": str(exc)})
    sources = list(corpus.sources.values())
    if revised and sum(bool(source["paragraphs"]) for source in sources) < 2:
        corpus.warnings.append("Fewer than two independently identified papers contain readable text.")
    index = {"case_id": case.get("case_id"), "output_contract": case.get("output_contract", {}),
             "task": task, "revised_jats": revised,
             "status": "indexed" if any(source["paragraphs"] for source in sources) else "input_unavailable",
             "sources": sources, "files": records, "missing": sorted(set(missing)),
             "warnings": list(dict.fromkeys(corpus.warnings))}
    sections = ["# Reading units"]
    for source in sources:
        sections.append(f"## {source['source_id']} · {source.get('title', source['source_id'])}")
        for unit_id, row in source["paragraphs"].items():
            variant = snapshots(row)[0]
            location = f"physical PDF page {variant['page']}" if variant["page"] else variant["anchor_type"]
            sections.append(f"### {unit_id} · {row.get('section') or location}\n\n{row['text']}")
    write(work / UNITS_NAME, "\n\n".join(sections) + "\n")
    write(work / INDEX_NAME, json_text(index))
    contract = index["output_contract"]
    return {"case_id": index["case_id"], "status": index["status"], "task": task,
            "output_contract_keys": list(contract) if isinstance(contract, dict) else None,
            "index": str(work / INDEX_NAME), "reading_units": str(work / UNITS_NAME),
            "sources": [{key: source[key] for key in ("source_id", "doi", "title") if key in source}
                        | {"units": len(source["paragraphs"])} for source in sources],
            "missing": index["missing"], "warnings": index["warnings"][:12],
            "warning_count": len(index["warnings"]),
            "file_issues": [record for record in records if "error" in record or "warning" in record],
            "clock": clock_status(started)}


def clock(work, started_at=None):
    path = work / CLOCK_NAME
    protect_targets(work, (CLOCK_NAME,), ())
    if not path.exists():
        start = time.time() if started_at is None else started_at
        if not 0 < start <= time.time():
            raise ValueError("--started-at must be a past or current Unix timestamp")
        work.mkdir(parents=True, exist_ok=True)
        try:
            write(path, json_text({"started_at": start}), create=True)
        except FileExistsError:
            pass
    return read_json(input_file(path))["started_at"]


def clock_status(started):
    elapsed = max(0, time.time() - started)
    stage, deadline = next(((label, limit) for limit, label in GATES if elapsed <= limit),
                           ("budget_exhausted", 900))
    return {"elapsed_s": round(elapsed, 3), "stage": stage, "stage_deadline_s": deadline,
            "remaining_s": round(max(0, 900 - elapsed), 3),
            "gates_s": {label: limit for limit, label in GATES}}


def selected_units(index, args):
    for source in index["sources"]:
        sid = source["source_id"]
        if args.source and args.source != sid:
            continue
        for unit, row in source["paragraphs"].items():
            if args.get and (sid, unit) != tuple(args.get):
                continue
            yield sid, unit, row


def close_match(path, selected):
    return selected in (path, Path(path).name)


def bounds(value):
    match = re.fullmatch(r"([1-9]\d*)(?:[:-]([1-9]\d*))?", value)
    if not match:
        raise argparse.ArgumentTypeError("use a positive unit number or inclusive START:END")
    start, stop = int(match[1]), int(match[2] or match[1])
    if start > stop:
        raise argparse.ArgumentTypeError("range start must not exceed range end")
    return start, stop


def sliced(index, args):
    needle = re.compile(re.escape(args.grep), re.IGNORECASE) if args.grep else None
    matches = []
    for sid, unit, row in selected_units(index, args):
        versions = snapshots(row)
        for version, entry in enumerate(versions, 1):
            if args.section and args.section.casefold() not in (entry["section"] or "").casefold():
                continue
            if args.path and not close_match(entry["path"], args.path):
                continue
            if args.variant and version != args.variant:
                continue
            hit = needle.search(entry["text"]) if needle else None
            if needle and not hit:
                continue
            matches.append((sid, unit, entry, version, versions, hit.start() if hit else None))
            break
    start, stop = args.range or (1, 6)
    units, remaining = [], args.max_chars
    for sid, unit, entry, version, versions, hit in matches[start - 1:stop]:
        if remaining <= 0:
            break
        text = entry["text"]
        offset = args.offset if args.offset is not None else max(0, hit - min(160, remaining // 2)) if hit is not None else 0
        excerpt = text[offset:offset + remaining]
        units.append({"source_id": sid, "unit_id": unit,
                      "paragraph_id": unit if entry["anchor_type"] == "jats" else None,
                      "anchor_type": entry["anchor_type"], "page": entry["page"], "section": entry["section"],
                      "path": entry["path"], "variant": version, "variant_count": len(versions),
                      "text": excerpt, "offset": offset, "text_chars": len(text),
                      "next_text_offset": offset + len(excerpt) if offset + len(excerpt) < len(text) else None})
        remaining -= len(excerpt)
    if args.get and not matches:
        raise ValueError(f"No matching unit: {'/'.join(args.get)}")
    next_start = start + len(units)
    return {"matches": len(matches), "range": [start, stop], "units": units,
            "next_start": next_start if next_start <= len(matches) else None}


def alias_candidates(index, args):
    forms = defaultdict(dict)
    for sid, unit, row in selected_units(index, args):
        for entry in snapshots(row):
            for short, expansion, quote in abbreviation_forms(entry["text"]):
                citation = {"source_id": sid, "page": entry["page"], "path": entry["path"], "quote": quote}
                citation["paragraph_id" if entry["anchor_type"] == "jats" else "unit_id"] = unit
                forms[short].setdefault((sid, flat(expansion).casefold()), {"expansion": expansion, **citation})
    rows = []
    for short, found in sorted(forms.items()):
        source_ids = {key[0] for key in found}
        expansions = {key[1] for key in found}
        kind = "homonym_candidate" if len(expansions) > 1 else "shared_expansion_candidate" if len(source_ids) > 1 else "local_alias"
        if not args.grep or args.grep.casefold() in short.casefold() or any(
                args.grep.casefold() in key[1] for key in found):
            rows.append({"surface_form": short, "kind": kind, "occurrences": list(found.values())})
    start, stop = args.range or (1, 8)
    return {"matches": len(rows), "range": [start, stop], "candidates": rows[start - 1:stop]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", nargs="?", choices=("probe", "index", "clock", "read", "candidates"))
    for flag in ("work-dir", "case-json", "task-md", "index"):
        parser.add_argument("--" + flag, type=Path)
    parser.add_argument("--input", nargs="+", type=Path)
    parser.add_argument("--started-at", type=float)
    parser.add_argument("--get", nargs=2, metavar=("SOURCE_ID", "UNIT_ID"))
    parser.add_argument("--source")
    parser.add_argument("--section")
    parser.add_argument("--grep", help="Case-insensitive literal text")
    parser.add_argument("--range", type=bounds)
    parser.add_argument("--path", help="Select a textual rendition by source path or filename")
    parser.add_argument("--variant", type=int)
    parser.add_argument("--offset", type=int)
    parser.add_argument("--max-chars", type=int, default=8000)
    args = parser.parse_args()
    mode = args.mode or ("read" if args.get or args.index else "probe")
    local = bool(args.case_json or args.input or args.index)
    try:
        work = work_directory(args.work_dir or Path("work" if local else "/app/work"))
        if mode in {"probe", "index"}:
            if not local:
                args.case_json = INPUT_ROOT / "case.json"
            report = index_corpus(args, work)
        elif mode == "clock":
            report = clock_status(clock(work, args.started_at))
        else:
            if args.max_chars < 1 or args.offset is not None and args.offset < 0 or args.variant is not None and args.variant < 1:
                raise ValueError("Use positive --max-chars/--variant and nonnegative --offset")
            index = read_json(input_file(args.index or work / INDEX_NAME))
            report = sliced(index, args) if mode == "read" else alias_candidates(index, args)
        print(json_text(report), end="")
        return 0
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        print(json_text({"status": "error", "errors": [str(exc)]}), end="", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
