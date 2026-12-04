#!/usr/bin/env python3
"""Index the supplied corpus, report the wall clock, or read a bounded source slice."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
from pathlib import Path

INPUT = Path("/input")
WORK = Path("/app/work")
OUTPUT = Path("/app/output")
TEXT_SUFFIXES = set(".md .markdown .qmd .txt .bib .ris .tex .json .csv .tsv .log .rst .yaml .yml".split())
MATERIAL_SUFFIXES = TEXT_SUFFIXES | {".pdf"}
EPOCH_GATES = [(150, "read_and_plan"), (660, "draft_and_deliver"), (780, "audit_and_revise"),
               (840, "finalize_and_verify"), (900, "repair_and_preserve")]
YEAR = re.compile(r"(?<!\d)(?:18|19|20|21)\d{2}[a-z]?(?!\d)", re.I)
HEADING = re.compile(r"^\s*(?:(#{1,6})[ \t]+(.+?)\s*#*|\\((?:sub)*section)\*?\{(.+)\})\s*$")
FIELDS = {
    "method_route": re.compile(r"\b(?:we (?:use|apply|propose|develop|compare)|method(?:s|ology)?|approach|protocol)\b|采用|方法|路线|流程|机制", re.I),
    "metric_or_scope": re.compile(r"\b(?:evaluat\w*|measure\w*|dataset|sample(?:s)?|metric|latency|error|accuracy|only)\b|评估|指标|样本|数据集|范围|误差|延迟", re.I),
    "limitation": re.compile(r"\b(?:limit(?:ed|ation|ations)|not (?:test\w*|evaluat\w*|report\w*|cover\w*|consider\w*)|"
                             r"did not|does not|remain\w* untested|only tested|future work)\b|局限|限制|未(?:测试|验证|覆盖|报告|评估|考察|检查)|仅(?:在|限)", re.I),
}
OWN = re.compile(r"\b(?:our|this (?:paper|study|work))\b|本文|本研究|本稿|本论文", re.I)
RESULTS = re.compile(r"\b(?:results?|experiments?|evaluat\w*|ablation|benchmarks?)\b|结果|实验|指标|评估|消融", re.I)
LOCATOR = re.compile(r"\\label\{[^{}]+\}|\b(?:fig(?:ure)?\.?|tab(?:le)?\.?|appendix|section|experiment)\s+[A-Z]?\d+(?:\.\d+)*[a-z]?\b|(?:图|表|附录|实验)\s*[A-Z]?\d+(?:\.\d+)*", re.I)
BIB_HEAD = re.compile(r"(?<![\w@])@([a-z]+)\s*([({])", re.I)
RIS_TAG = re.compile(r"^([A-Z0-9]{2})\s{2,}-\s?(.*)$")
PATH_FIELDS = {"path", "file_path", "relative_path", "local_path", "filepath", "input_path", "file", "filename"}


def digest_bytes(data):
    return hashlib.sha256(data).hexdigest()


def json_digest(value):
    return digest_bytes(json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
                                   separators=(",", ":")).encode("utf-8"))


def read_json(path):
    def unique(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(f"duplicate JSON key {key!r}")
            obj[key] = value
        return obj

    def finite(token):
        value = float(token)
        if not math.isfinite(value):
            raise ValueError(f"non-finite JSON number {token}")
        return value

    value = json.loads(Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=unique,
                       parse_float=finite, parse_constant=finite)
    json.dumps(value, ensure_ascii=False).encode("utf-8")
    return value


def json_object(path):
    value = read_json(path)
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return value


def atomic_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def json_text(value):
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def work_directory(path, input_dir=INPUT, output_dir=OUTPUT):
    lexical, resolved = Path(os.path.abspath(path)), path.resolve()
    for reserved in (INPUT, OUTPUT, input_dir, output_dir):
        if lexical.is_relative_to(Path(os.path.abspath(reserved))) or resolved.is_relative_to(reserved.resolve()):
            raise ValueError(f"work-dir overlaps the protected input or output directory {reserved}")
    return resolved


def input_file(raw, root):
    path = Path(raw)
    if path.is_relative_to(INPUT):
        path = root / path.relative_to(INPUT)
    elif not path.is_absolute():
        path = root / path
    path = path.resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError(f"expected a real file inside input-dir: {raw}")
    return path


def anchor(name, line=None, page=None):
    where = {"path": name}
    if page is not None:
        where["page"] = page
    if line is not None:
        where["line"] = line
    return where


def pdf_pages(path, timeout=10):
    reasons, best = [], []

    def quality(pages):
        return sum(bool(page.strip()) and not re.search(r"\ufffd|\(cid:\d+\)", page) for page in pages)

    if shutil.which("pdftotext"):
        try:
            process = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", str(path), "-"],
                                     capture_output=True, timeout=timeout, check=True)
            best = process.stdout.decode("utf-8").removesuffix("\f").split("\f")
            if best and quality(best) == len(best):
                return best
        except (subprocess.SubprocessError, OSError, UnicodeError) as error:
            reasons.append(type(error).__name__)
    for backend in ("fitz", "pdfplumber"):
        try:
            if backend == "fitz":
                import fitz
                with fitz.open(path) as document:
                    candidate = [page.get_text(sort=True) for page in document]
            else:
                import pdfplumber
                with pdfplumber.open(path) as document:
                    candidate = [page.extract_text() or "" for page in document.pages]
        except Exception as error:
            # Optional readers have distinct parser and password errors.
            reasons.append(f"{backend}: {type(error).__name__}")
            continue
        if not best or quality(candidate) > quality(best):
            best = candidate
        if best and quality(best) == len(best):
            break
    if best:
        return best
    raise ValueError("PDF text unavailable (" + ", ".join(reasons) + "); inspect the original pages")


def file_blocks(path):
    if path.suffix.lower() == ".pdf":
        return pdf_pages(path)
    return [path.read_text(encoding="utf-8-sig")]


def top_parts(text, delimiter):
    """Split BibTeX fields without treating embedded punctuation as separators."""
    start, depth, quoted, escaped = 0, 0, False, False
    for offset, character in enumerate(text):
        if escaped:
            escaped = False
        elif character == "\\":
            escaped = True
        elif character == '"' and depth == 0:
            quoted = not quoted
        elif not quoted and character == "{":
            depth += 1
        elif not quoted and character == "}":
            depth -= 1
        elif not quoted and depth == 0 and character == delimiter:
            yield text[start:offset]
            start = offset + 1
    yield text[start:]


def bib_end(text, start, closer):
    depth, quoted, escaped = 0, False, False
    for offset in range(start, len(text)):
        char = text[offset]
        if escaped:
            escaped = False
        elif char == "\\":
            escaped = True
        elif char == '"' and not depth:
            quoted = not quoted
        elif not quoted and not depth and char == closer:
            return offset
        elif not quoted and char == "{":
            depth += 1
        elif not quoted and char == "}":
            depth -= 1
    return len(text)


def bib_value(raw, macros):
    values = []
    for part in top_parts(raw, "#"):
        part = part.strip()
        if part.startswith(("{", '"')) and part[-1:] in ('}', '"'):
            values.append(part[1:-1])
        else:
            values.append(macros.get(part.lower(), part))
    return "".join(values)


def author_names(raw):
    if isinstance(raw, list):
        return [text_value(item) for item in raw if text_value(item)]
    if not isinstance(raw, str):
        return []
    # Protect BibTeX corporate/group authors that contain the literal conjunction.
    pieces = re.findall(r"\{[^{}]+\}|[^{}]+", raw)
    marker = "\x1f"
    joined = "".join(re.sub(r"\s+and\s+", marker, piece, flags=re.I) if piece.startswith("{") else piece
                     for piece in pieces)
    return [item.strip().replace(marker, " and ") for item in re.split(r"\s+and\s+|\s*[;；]\s*", joined, flags=re.I)
            if item.strip()]


def text_value(value):
    if isinstance(value, dict):
        return " ".join(str(value[k]) for k in ("given", "family") if value.get(k))
    return str(value).strip() if type(value) in (str, int, float) else ""


def first_value(row, *keys):
    return next((row[key] for key in keys if key in row and row[key] not in (None, "", [], {})), None)


def core_flag(value):
    return value is True or (isinstance(value, str) and value.strip().casefold() in
                             {"yes", "true", "core", "required", "must-cite", "核心", "必引"})


def reference(row, where, kind):
    year = YEAR.search(text_value(first_value(row, "year", "date", "publication_year")))
    raw_number = text_value(first_value(row, "citation_number", "reference_number", "ref_number"))
    key = text_value(first_value(row, "cite_key", "citation_key", "bibtex_key", "key")) or None
    doi = text_value(row.get("doi")).removeprefix("https://doi.org/").strip().casefold()
    return {
        "cite_key": key,
        "title": text_value(row.get("title")) or None,
        "authors": author_names(first_value(row, "authors", "author")),
        "year": year[0].lower() if year else None,
        "venue": text_value(first_value(row, "venue", "journal", "journaltitle", "booktitle", "conference", "publisher")) or None,
        "doi": doi or None,
        "citation_number": int(raw_number) if re.fullmatch(r"[0-9]{1,7}", raw_number) else None,
        "core": any(core_flag(row.get(name)) for name in ("core", "required_citation", "must_cite", "priority"))
                or any(core_flag(word) for word in re.split(r"[,;]", text_value(row.get("keywords")))),
        "source_anchor": where,
        "origin": kind,
        **{field: text_value(row.get(field)) or None for field in FIELDS},
    }


def bibliography(text, name):
    records, macros, end = [], {}, 0
    for header in BIB_HEAD.finditer(text):
        if header.start() < end or text[text.rfind("\n", 0, header.start()) + 1:header.start()].lstrip().startswith("%"):
            continue
        entry_type, opener = header.groups()
        end = bib_end(text, header.end(), "}" if opener == "{" else ")")
        body = text[header.end():end]
        entry_type = entry_type.lower()
        if entry_type == "string":
            key, _, value = body.partition("=")
            macros[key.strip().lower()] = bib_value(value, macros)
            continue
        if entry_type in {"comment", "preamble"} or end == len(text):
            continue
        key, *pairs = top_parts(body, ",")
        if not key.strip() or not pairs:
            continue
        fields = {}
        for pair in pairs:
            field, sep, raw = pair.partition("=")
            if sep:
                fields[field.strip().lower()] = bib_value(raw, macros)
        fields["cite_key"] = key.strip()
        line = text.count("\n", 0, header.start(1)) + 1
        where = {**anchor(name, line), "end_line": line + text.count("\n", header.start(1), end)}
        record = reference(fields, where, "bib")
        enrich(record, fields.get("abstract", "") + "\n" + fields.get("note", ""), record["source_anchor"])
        records.append(record)
    return records


def ris_records(text, name):
    fields, first, last = {}, 1, None

    def pack():
        row = {key: values[0] for key, tags in {
            "cite_key": ("ID",), "title": ("TI", "T1", "CT"), "year": ("PY", "Y1", "DA"),
            "venue": ("JF", "JO", "T2", "PB"), "doi": ("DO",)
        }.items() if (values := next((fields[tag] for tag in tags if tag in fields), []))}
        row["authors"] = fields.get("AU", fields.get("A1", []))
        row["keywords"] = ", ".join(fields.get("KW", []))
        item = reference(row, anchor(name, first), "ris")
        abstract = "\n".join(value for tag in ("AB", "N2", "N1") for value in fields.get(tag, []))
        enrich(item, abstract, item["source_anchor"])
        return item

    for number, line in enumerate(text.splitlines(), 1):
        match = RIS_TAG.match(line)
        if match:
            tag, value = match.groups()
            if tag in {"ER", "TY"} and fields:
                yield pack()
                fields = {}
            if tag == "ER":
                last = None
                continue
            if not fields:
                first = number
            fields.setdefault(tag, []).append(value)
            last = tag
        elif last and line.strip():
            fields[last][-1] += "\n" + line.strip()
    if fields:
        yield pack()


def normalized(text):
    folded = unicodedata.normalize("NFKD", str(text or "")).casefold()
    return "".join(char for char in folded if char.isalnum())


def enrich(item, body, where, fragments=True):
    for field, signal in FIELDS.items():
        if item[field]:
            continue
        chunks = re.split(r"(?<=[.!?])\s+|(?<=[。！？])|\n", body) if fragments else [body]
        for chunk in chunks:
            chunk = chunk.strip()
            if 8 <= len(chunk) and signal.search(chunk):
                item[field] = chunk[:480]
                item.setdefault("field_anchors", {})[field] = where
                break


def structured_rows(value, name, pointer=""):
    if isinstance(value, list):
        for number, child in enumerate(value):
            yield from structured_rows(child, name, f"{pointer}/{number}")
    elif isinstance(value, dict):
        row = {str(key).strip().lower(): child for key, child in value.items()}
        identity = first_value(row, "cite_key", "citation_key", "bibtex_key", "doi")
        has_title = bool(row.get("title") and first_value(row, "authors", "author", "year", "venue", "journal"))
        if identity or has_title:
            where = {"path": name, "json_pointer": pointer}
            record = reference(row, where, "structured")
            enrich(record, text_value(row.get("abstract")), where)
            yield record
        for key, child in value.items():
            if key != "output_contract" and isinstance(child, (list, dict)):
                escaped = key.replace("~", "~0").replace("/", "~1")
                yield from structured_rows(child, name, f"{pointer}/{escaped}")


NOTE_FIELDS = {
    "cite key": "cite_key", "cite_key": "cite_key", "citation key": "cite_key", "引文键": "cite_key",
    "author": "authors", "authors": "authors", "作者": "authors", "year": "year", "年份": "year",
    "title": "title", "题名": "title", "venue": "venue", "journal": "venue", "来源": "venue",
    "doi": "doi", "number": "citation_number", "编号": "citation_number",
    "core": "core", "核心": "core", "method": "method_route", "method route": "method_route",
    "method_route": "method_route", "方法": "method_route", "scope": "metric_or_scope",
    "metrics": "metric_or_scope", "metric_or_scope": "metric_or_scope", "范围": "metric_or_scope",
    "指标": "metric_or_scope", "limitation": "limitation", "limitations": "limitation", "局限": "limitation",
}
NOTE_MARK = re.compile(r"^\s*(?:[-*]\s+)?([\w /-]{1,28})\s*[:：]\s*(.+)$")
KEYED_HEADING = re.compile(r"^\[([\w:./+-]+)\](?:\s+(.+))?$")


def note_records(blocks, name, descriptor, pdf):
    entries, lines = [], []
    initial_key = first_value(descriptor, "cite_key", "citation_key", "bibtex_key")
    fields, marks, where = {"cite_key": initial_key} if initial_key else {}, {}, anchor(name, 1, 1 if pdf else None)

    def save(last):
        if first_value(fields, "cite_key", "doi") or (fields.get("title") and fields.get("authors")):
            span = dict(where)
            if last and where.get("page") == last.get("page") and where["line"] <= last["line"]:
                span["end_line"] = last["line"]
            record = reference(fields, span, "note")
            if not entries and initial_key == record["cite_key"]:
                record["core"] |= any(core_flag(descriptor.get(k)) for k in ("core", "required_citation"))
            record["field_anchors"] = marks.copy()
            for line, at in lines:
                enrich(record, line, at)
            entries.append(record)

    previous = None
    for page, block in enumerate(blocks, 1):
        for number, line in enumerate(block.splitlines(), 1):
            at = anchor(name, number, page if pdf else None)
            heading = heading_name(line)
            keyed = KEYED_HEADING.fullmatch(heading[1]) if heading else None
            mark = NOTE_MARK.match(line)
            label = NOTE_FIELDS.get(mark[1].strip().casefold()) if mark else None
            if keyed or label == "cite_key" and fields.get("cite_key") not in (None, mark[2].strip()):
                save(previous)
                fields, marks, where, lines = {}, {}, at, []
            if keyed:
                if re.fullmatch(r"[0-9]{1,7}", keyed[1]):
                    fields.update(citation_number=keyed[1], title=keyed[2])
                else:
                    fields.update(cite_key=keyed[1], title=keyed[2])
            elif label:
                if not fields or label in {"cite_key", "title", "doi"} and not first_value(fields, "title", "doi", "cite_key"):
                    where = at
                fields[label] = mark[2].strip()
                if label in FIELDS:
                    marks[label] = at
            elif line.strip() and len(lines) < 120:
                lines.append((line, at))
            previous = at
    save(previous)
    if not entries and descriptor_role(descriptor) == "literature" and any(block.strip() for block in blocks):
        fallback = reference({**descriptor, **fields}, where, "note")
        for line, at in lines:
            enrich(fallback, line, at)
        entries.append(fallback)
    return entries


def heading_name(line):
    match = HEADING.fullmatch(line)
    if match and match[1]:
        return len(match[1]), match[2]
    if match:
        return 2 + match[3].count("sub"), match[4]
    return None


def descriptor_label(descriptor):
    return text_value(first_value(descriptor, "role", "kind", "type", "category")).casefold()


def descriptor_role(descriptor):
    role = descriptor_label(descriptor)
    if re.search(r"^(?:prior[_ -]work|reference|literature|bibliography|abstract|related[_ -]work|文献|他人工作)$", role):
        return "literature"
    if re.search(r"^(?:method(?:s)?|results?|experiment(?:s)?|manuscript|own[_ -](?:paper|study|method|results?)|"
                 r"study[_ -]notes|本文|本研究|本文方法|本文结果|实验结果)$", role):
        return "paper"
    return "unclassified"


def document_anchors(blocks, name, role, pdf, declared_kind=None):
    evidence, headings = [], []
    own_section, section_depth, section_kind = False, 0, None
    for page, block in enumerate(blocks, 1):
        for number, line in enumerate(block.splitlines(), 1):
            at = anchor(name, number, page if pdf else None)
            heading = heading_name(line)
            if heading:
                depth, label = heading
                if len(headings) < 80:
                    headings.append({"heading": label[:240], **at})
                if depth <= section_depth:
                    own_section, section_kind = False, None
                if OWN.search(label):
                    own_section, section_depth = True, depth
                if own_section or role == "paper":
                    if RESULTS.search(label):
                        section_kind = "result"
                    elif FIELDS["method_route"].search(label):
                        section_kind = "method"
                if role == "paper" and re.search(r"related work|prior work|相关工作|参考文献|^references$", label, re.I):
                    section_kind = "literature"
                continue
            if not line.strip() or role == "literature" or section_kind == "literature":
                continue
            explicit = role == "paper" or own_section or OWN.search(line)
            cue = LOCATOR.search(line)
            kind = section_kind
            if not kind and (RESULTS.search(line) or cue):
                kind = "result"
            if not kind and FIELDS["method_route"].search(line):
                kind = "method"
            kind = kind or declared_kind
            if explicit and kind:
                if sum(item["kind"] == kind for item in evidence) < 20:
                    evidence.append({"kind": kind, "label": cue[0] if cue else None,
                                     "quote": line.strip()[:480], "source_anchor": at})
    return evidence, headings


def declared_materials(value):
    if isinstance(value, dict):
        path_key = next((key for key in value if key in PATH_FIELDS and isinstance(value[key], str)
                         and (key not in {"file", "filename"} or Path(value[key]).suffix)), None)
        if path_key:
            yield value[path_key], value
        for key, item in value.items():
            if key not in PATH_FIELDS | {"output_contract", "case_id"} and (not path_key or key != "name"):
                yield from declared_materials(item)
    elif isinstance(value, list):
        for item in value:
            yield from declared_materials(item)
    elif isinstance(value, str) and 0 < len(value) <= 500 and not re.search(r"[\r\n\0]|://", value):
        if Path(value).suffix.lower() in MATERIAL_SUFFIXES:
            yield value, {}


def enumerate_materials(case, task, root, exclude):
    selections = list(declared_materials(case))
    for left, right in re.findall(r"`([^\n`]+)`|\]\(([^\n)]+)\)", task):
        raw = left or right
        if Path(raw).suffix.lower() in MATERIAL_SUFFIXES and "://" not in raw:
            if raw.startswith("/input/") or not Path(raw).is_absolute() and (root / raw).is_file():
                selections.append((raw, {}))
    declared = bool(selections)
    if not declared:
        selections = [(path.relative_to(root).as_posix(), {}) for path in root.rglob("*")
                      if path.suffix.lower() in MATERIAL_SUFFIXES and path.is_file()]
    selected, issues = {}, []
    for raw, descriptor in selections:
        try:
            path = input_file(raw, root)
        except (OSError, ValueError, RuntimeError) as error:
            issues.append({"code": "MATERIAL_PATH", "path": raw, "detail": str(error)})
            continue
        if path not in exclude:
            selected.setdefault(path, {}).update(descriptor)
    return sorted(selected.items()), issues, "declared" if declared else "discovered"


def critical_keys(case, task):
    required = set()
    core_fields = {"core_citations", "required_citations", "must_cite", "core_keys", "required_citation_keys"}

    def collect(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key in core_fields:
                    values = re.split(r"[,;\s]+", value) if isinstance(value, str) else value
                    for item in values if isinstance(values, list) else []:
                        if isinstance(item, dict):
                            item = first_value(item, "cite_key", "key", "citation_key")
                        if isinstance(item, str) and item.strip():
                            required.add(item.strip())
                elif key != "output_contract":
                    collect(value)
        elif isinstance(node, list):
            for item in node:
                collect(item)

    collect(case)
    for line in task.splitlines():
        if re.search(r"必须引用|必引|核心文献|\bmust cite\b|\brequired citations?\b", line, re.I):
            required.update(key for key in re.findall(r"`([\w:./+-]+)`", line)
                            if not key.startswith("/") and Path(key).suffix.lower() not in MATERIAL_SUFFIXES)
    return sorted(required)


def cards_from_records(records, core_keys):
    groups, by_key, by_identity = [], {}, {}
    # Prefer supplied library metadata when constructing the display card. Keep competing records.
    for record in sorted(records, key=lambda item: ("bib", "ris", "structured", "note").index(item["origin"])):
        key = record["cite_key"]
        identities = [token for token in (
            ("doi", record["doi"]) if record["doi"] else None,
            ("title", normalized(record["title"]), record["year"]) if record["title"] and record["year"] else None
        ) if token]
        matches = {group for token in identities for group in by_identity.get(token, [])}
        # Conflicting identities stay separate unless the author supplied the same explicit key.
        group = by_key.get(key)
        if group is None and len(matches) == 1:
            group = next(iter(matches))
        if group is None:
            group = len(groups)
            groups.append([])
        groups[group].append(record)
        if key:
            by_key[key] = group
        for token in identities:
            by_identity.setdefault(token, set()).add(group)

    cards = []
    for group in groups:
        first = group[0]
        keys = list(dict.fromkeys(row["cite_key"] for row in group if row["cite_key"]))
        card = {**first, "cite_key": keys[0] if keys else None, "aliases": keys[1:],
                "core": any(row["core"] for row in group) or bool(set(keys) & set(core_keys)),
                "field_anchors": {}, "records": group}
        for field in ("title", "authors", "year", "venue", "doi", "citation_number", *FIELDS):
            source = next((row for row in group if row[field]), None)
            if source:
                card[field] = source[field]
                card["field_anchors"][field] = source.get("field_anchors", {}).get(field, source["source_anchor"])
        cards.append(card)
    return cards


def inspect_material(path, descriptor, root):
    name, suffix = path.relative_to(root).as_posix(), path.suffix.lower()
    role = descriptor_role(descriptor)
    if suffix in {".bib", ".ris"}:
        role = "literature"
    entry = {"path": name, "role": role, "issues": []}
    records, claims = [], []
    try:
        data = path.read_bytes()
        entry.update(bytes=len(data), sha256=digest_bytes(data))
        if suffix not in MATERIAL_SUFFIXES:
            raise ValueError("format has no automatic reader; open original with an available tool")
        pdf = suffix == ".pdf"
        blocks = pdf_pages(path) if pdf else [data.decode("utf-8-sig")]
        if pdf:
            entry["pages"] = len(blocks)
            entry["unreadable_pages"] = [i for i, block in enumerate(blocks, 1) if not block.strip()
                                         or re.search(r"\ufffd|\(cid:\d+\)", block)]
            if entry["unreadable_pages"]:
                entry["issues"].append("Inspect listed blank or garbled pages visually")
        if suffix == ".bib":
            records = bibliography(blocks[0], name)
        elif suffix == ".ris":
            records = list(ris_records(blocks[0], name))
        elif suffix == ".json" and role != "paper":
            records = list(structured_rows(read_json(path), name))
        elif suffix in {".csv", ".tsv"} and role != "paper":
            reader = csv.DictReader(io.StringIO(blocks[0]), delimiter="\t" if suffix == ".tsv" else ",")
            for row in reader:
                columns = {key: value for key, value in row.items() if isinstance(key, str)}
                for record in structured_rows(columns, name):
                    record["source_anchor"] = anchor(name, reader.line_num)
                    records.append(record)
        elif role != "paper":
            records = note_records(blocks, name, descriptor, pdf)
        label = descriptor_label(descriptor)
        declared_kind = None
        if role == "paper":
            if re.search(r"results?|experiments?|实验|结果", label):
                declared_kind = "result"
            elif re.search(r"methods?|方法", label):
                declared_kind = "method"
        claims, headings = document_anchors(blocks, name, role, pdf, declared_kind)
        entry["headings"] = headings
        if not claims and (not records or not any(record.get("cite_key") for record in records)):
            entry["samples"] = [{"quote": line.strip()[:260], "source_anchor": anchor(name, n, 1 if pdf else None)}
                                for n, line in enumerate(blocks[0].splitlines()[:20], 1) if line.strip()][:5]
    except (OSError, ValueError, csv.Error) as error:
        entry["issues"].append(str(error))
    return entry, records, claims


def wall_clock(started_at, now=None):
    now = time.time() if now is None else now
    elapsed = max(0, now - started_at)
    gate, phase = next(((limit, name) for limit, name in EPOCH_GATES if elapsed <= limit), (900, "expired"))
    return {"started_at": started_at, "elapsed_s": round(elapsed, 3), "phase": phase, "gate_s": gate,
            "remaining_s": max(0, round(900 - elapsed, 3)),
            "budget": {"requests": 64, "seconds": 900, "tokens_per_response": 16384},
            "gates_s": dict((name, limit) for limit, name in EPOCH_GATES)}


def format_hints(task, contract):
    text = task + "\n" + json.dumps(contract, ensure_ascii=False)
    formats = [name for name, pattern in (
        ("latex", r"\b(?:latex|tex)\b|\\section\{"),
        ("markdown", r"\b(?:markdown|commonmark)\b|_md\b|\.md\b"),
    ) if re.search(pattern, text, re.I)]
    styles = [name for name, pattern in (
        ("keyed", r"\\cite\b|\bbibtex\b|\bpandoc\b|引文键"),
        ("numeric", r"\[\d+\]|\bnumeric\b|编号制|顺序编码"),
        ("author_year", r"author[ -]year|\bapa\b|\bharvard\b|作者[—－ -]?年份|著者[—－ -]?出版年"),
    ) if re.search(pattern, text, re.I)]
    return {"formats": formats, "citation_styles": styles}


def locator_text(where):
    name = where["path"]
    if "json_pointer" in where:
        return f"{name}#{where['json_pointer']}"
    page = f":p{where['page']}" if "page" in where else ""
    return name + page + (f":L{where['line']}" if "line" in where else "")


def digest(index):
    lines = ["# Literature and paper evidence", "", "## Contract", "",
             f"- Case: {index['case_id']}", f"- Task: {index['task']}",
             f"- Phase: {index['clock']['phase']} ({index['clock']['elapsed_s']} s)",
             f"- Format hints: {', '.join(index['hints']['formats']) or 'review task'}",
             f"- Citation hints: {', '.join(index['hints']['citation_styles']) or 'review task'}",
             "  " + json.dumps(index["output_contract"], ensure_ascii=False), "", "## Literature"]
    for card in index["literature"]:
        label = card["cite_key"] or card["title"] or "(unkeyed)"
        headings = f"### {label}" + (" [core]" if card["core"] else "")
        lines.extend(["", headings, f"- Source: {locator_text(card['source_anchor'])}",
                      "- Metadata: " + " | ".join((", ".join(card["authors"]) or "unavailable",
                                                  card["year"] or "unavailable", card["venue"] or "unavailable"))])
        if card["title"]:
            lines.append(f"- Title: {card['title']}")
        for field in FIELDS:
            where = card["field_anchors"].get(field)
            value = card[field].replace("\n", " ") if card[field] else "unavailable"
            lines.append(f"- {field}: {value}" + (f" [{locator_text(where)}]" if where else ""))
    lines.extend(["", "## Paper"])
    for item in index["paper_anchors"]:
        lines.append(f"- {item['kind']} [{locator_text(item['source_anchor'])}]: {item['quote']}")
    lines.extend(["", "## Files"])
    for item in index["files"]:
        lines.append(f"- {item['path']} | {item['role']} | {item.get('bytes', '?')} bytes")
        lines.extend(f"  - L{heading['line']}: {heading['heading']}" for heading in item.get("headings", []))
        lines.extend(f"  - [{locator_text(example['source_anchor'])}] {example['quote']}"
                     for example in item.get("samples", []))
    lines.extend(["", "## Issues"])
    lines.extend(f"- {item['path']}: {item['detail']}" for item in index["issues"])
    for item in index["files"]:
        lines.extend(f"- {item['path']}: {issue}" for issue in item["issues"])
    return "\n".join(lines) + "\n"


def create_index(case_path, task_path, root, started_at):
    case = json_object(case_path)
    if "case_id" not in case:
        raise ValueError("case.json is missing case_id")
    task = task_path.read_text(encoding="utf-8-sig")
    inputs, issues, selection = enumerate_materials(case, task, root, {case_path.resolve(), task_path.resolve()})
    try:
        case_name = case_path.resolve().relative_to(root).as_posix()
    except ValueError:
        case_name = case_path.name
    records = list(structured_rows(case, case_name))
    files, own = [], []
    now = time.time()
    deadline = min(started_at + 840, now + 105)
    if now < started_at + 150:
        deadline = min(deadline, started_at + 140)
    for path, descriptor in inputs:
        if time.time() >= deadline:
            issues.append({"code": "TIME_GATE", "path": path.relative_to(root).as_posix(),
                           "detail": "Inspection deferred at this probe's time boundary; open the source directly as needed"})
            continue
        entry, found, claims = inspect_material(path, descriptor, root)
        files.append(entry)
        records.extend(found)
        own.extend(claims)
    core = critical_keys(case, task)
    contract = case.get("output_contract")
    return {"case_id": case["case_id"], "task": str(task_path), "selection": selection,
            "output_contract": contract, "hints": format_hints(task, contract), "clock": wall_clock(started_at),
            "core_keys": core, "literature": cards_from_records(records, core),
            "paper_anchors": own, "files": files, "issues": issues}


def select_lines(text, section, grep, span):
    rows = list(enumerate(text.splitlines(), 1))
    if section:
        matches, active = [], None
        for number, line in rows:
            heading = heading_name(line)
            if heading:
                depth, title = heading
                if active is not None and depth <= active:
                    active = None
                if section.casefold() in title.casefold():
                    active = depth
            if active is not None:
                matches.append((number, line))
        rows = matches
    if grep:
        pattern = re.compile(grep, re.I)
        rows = [(number, line) for number, line in rows if pattern.search(line)]
    start, stop = 1, 60
    if span:
        match = re.fullmatch(r"([1-9][0-9]*)(?::([1-9][0-9]*))?", span)
        if not match:
            raise ValueError("range uses positive integers in START:END form")
        start, stop = int(match[1]), int(match[2] or match[1])
        if stop < start:
            raise ValueError("range must end at or after its start")
    for number, line in rows[start - 1:stop]:
        print(f"{number:>5} | {line}")
    print(f"{len(rows)} matching lines; displayed matches {start}–{min(stop, len(rows))}"
          if start <= len(rows) else f"{len(rows)} matching lines; no lines in range", file=sys.stderr)


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", nargs="?", choices=("probe", "clock", "read"))
    parser.add_argument("--input-dir", type=Path, default=INPUT)
    parser.add_argument("--case-json", type=Path)
    parser.add_argument("--task-md", type=Path)
    parser.add_argument("--work-dir", type=Path, default=WORK)
    parser.add_argument("--output-dir", type=Path, help="also protect a custom local output directory")
    parser.add_argument("--started-at", type=float, help="Unix epoch at the start of the model run")
    parser.add_argument("--source", help="read an original input instead of the digest")
    parser.add_argument("--page", type=int, help="physical page number of a PDF source")
    parser.add_argument("--section", help="case-insensitive substring of a section heading")
    parser.add_argument("--grep", help="case-insensitive regular expression, applied after --section")
    parser.add_argument("--range", dest="span", help="1-based inclusive match range, default 1:60")
    args = parser.parse_args()
    root = args.input_dir.resolve()
    output = args.output_dir or (OUTPUT if args.input_dir == INPUT else args.input_dir.parent / "output")
    reading = any(value is not None for value in (args.source, args.page, args.section, args.grep, args.span))
    mode = args.mode or ("read" if reading else "probe")
    try:
        work = work_directory(args.work_dir, args.input_dir, output)
        case_path, task_path = args.case_json or root / "case.json", args.task_md or root / "task.md"
        index_path, digest_path = work / "source_index.json", work / "lit_digest.md"
        if args.page is not None and not args.source:
            raise ValueError("--page requires a PDF --source")
        if mode in {"probe", "clock"}:
            started_at = args.started_at
            if started_at is None and index_path.is_file():
                previous = json_object(index_path)
                if mode == "clock" or previous.get("case_id") == json_object(case_path).get("case_id"):
                    started_at = previous.get("clock", {}).get("started_at")
            started_at = time.time() if started_at is None else started_at
            if type(started_at) not in (int, float) or not math.isfinite(started_at) or started_at > time.time() + 5:
                raise ValueError("started-at must be a finite Unix epoch at or before the current time")
        if mode == "clock":
            print(json_text(wall_clock(started_at)), end="")
        if mode == "probe":
            index = create_index(case_path, task_path, root, started_at)
            atomic_text(index_path, json_text(index))
            atomic_text(digest_path, digest(index))
            if not reading:
                print(f"{index_path} | {digest_path} | {len(index['literature'])} card(s) | "
                      f"{len(index['paper_anchors'])} paper anchor(s) | {index['clock']['phase']}")
        if mode == "read" or mode == "probe" and reading:
            if args.source:
                path = input_file(args.source, root)
                pdf = path.suffix.lower() == ".pdf"
                if not pdf and args.page is not None:
                    raise ValueError("--page requires a PDF source")
                blocks = file_blocks(path)
                page = args.page if args.page is not None else 1
                if not 1 <= page <= len(blocks):
                    raise ValueError(f"physical page {page} outside 1:{len(blocks)}")
                body = blocks[page - 1]
            else:
                body = digest_path.read_text(encoding="utf-8")
            select_lines(body, args.section, args.grep, args.span)
    except (OSError, ValueError, RuntimeError, re.error) as error:
        parser.exit(1, f"{mode}: {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(cli())
