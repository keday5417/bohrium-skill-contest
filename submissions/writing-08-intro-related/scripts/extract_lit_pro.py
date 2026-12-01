#!/usr/bin/env python3
"""Index actual W08 inputs, leaving scholarly interpretation to the writer."""

import argparse
import csv
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile

TEXT = {".md", ".markdown", ".qmd", ".txt", ".json", ".jsonl", ".bib", ".tex", ".csv", ".tsv",
        ".log", ".rst", ".yaml", ".yml"}
MATERIALS = TEXT | {".pdf"}
REFERENCE = re.compile(
    r"\\(?:cite[a-z]*|parencite|textcite|autocite|footcite|smartcite|supercite|nocite)\*?"
    r"(?:\s*\[[^\]\n]*\])*\s*\{([^{}\n]+)\}",
    re.I,
)
PANDOC_KEY = re.compile(r"(?<![\w/@])@([\w][\w:./+-]*)(?<![.:/])")
NUMERIC = re.compile(r"\[(\d+(?:\s*[,;–-]\s*\d+)*)\](?![(\[:])")
AUTHOR_YEAR = re.compile(r"\(([^()\n]{0,120}\b(?:19|20)\d{2}[a-z]?[^()\n]{0,35})\)")
DOI = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Z0-9]+", re.I)
ANCHOR = re.compile(
    r"\b(?:fig(?:ure)?\.?|tab(?:le)?\.?|experiment|section|appendix)\s*"
    r"(?:[A-Z]?\d+(?:\.\d+)*[a-z]?\b|[A-Z]\b)|(?:图|表|实验|附录)\s*[A-Z]?\d+(?:\.\d+)*"
    r"|\\label\s*\{[^{}\n]+\}",
    re.I,
)
BIB_ENTRY = re.compile(r"(?m)^[ \t]*@(\w+)\s*[({]\s*([^\s,{}()]+)\s*,")
BIB_FIELD = re.compile(
    r'\b(author|year|date|title|doi|journal|journaltitle|booktitle|eprint|'
    r'archiveprefix|eprinttype|howpublished|publisher|url|crossref|version)\s*=\s*'
    r'(\{(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*\}|"(?:[^"\\]|\\.)*"|[^,\s{}()]+)',
    re.I,
)
PATH_KEYS = ("path", "file_path", "relative_path", "local_path", "filepath", "input_path")
DISPLAY_KEYS = ("file", "filename", "name", "label", "display_name")
METADATA_KEYS = {"title", "author", "authors", "year", "date", "doi", "journal", "conference",
                 "booktitle", "type", "publication_type", "version", "arxiv", "venue", "key",
                 "citation_key", "citation_number", "url", "publisher", "archiveprefix"}
EVIDENCE = {
    "methods": r"\b(methods?|approach|algorithm|protocol|procedure|intervention)\b|方法|算法|流程",
    "data": r"\b(data(?:set)?s?|cohort|samples?|participants|corpus)\b|数据|样本|受试|语料",
    "metrics": r"\b(metrics?|accuracy|precision|recall|error rate|latency|confidence interval)\b|指标|误差|准确率|延迟|耗时",
    "limitations": r"\b(limitations?|caveats?|assumptions?|not evaluated|future work)\b|局限|假设|未测试|未报告|待验证",
    "experiments": r"\b(experiments?|baselines?|ablations?|results?|evaluat\w*)\b|实验|基线|消融|结果|评估",
}
EVIDENCE = {name: re.compile(pattern, re.I) for name, pattern in EVIDENCE.items()}


def read_json(path):
    def unique(pairs):
        result = {}
        for name, value in pairs:
            if name in result:
                raise ValueError(f"Duplicate JSON key: {name!r}")
            result[name] = value
        return result

    def finite(token):
        number = float(token)
        if not math.isfinite(number):
            raise ValueError(f"Non-finite JSON number: {token}")
        return number

    value = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique,
                       parse_float=finite, parse_constant=finite)
    json.dumps(value, ensure_ascii=False).encode("utf-8")
    return value


def atomic_text(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(value)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def atomic_json(path, value):
    atomic_text(path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")


def work_path(path):
    lexical, resolved = Path(os.path.abspath(path)), path.resolve()
    for base in (Path("/app/output"), Path("/input")):
        if lexical.is_relative_to(base) or resolved.is_relative_to(base.resolve()):
            raise ValueError(f"work-dir cannot be under {base}")
    return resolved


def path_literal(value):
    return (isinstance(value, str) and len(value) <= 1024 and not re.search(r"[\n\r\0]", value)
            and "://" not in value and Path(value).suffix.lower() in MATERIALS)


def declared_paths(value):
    if isinstance(value, dict):
        explicit = next((value[key] for key in PATH_KEYS
                         if isinstance(value.get(key), str) and value[key].strip()), None)
        if explicit is not None:
            yield explicit
        for key, item in value.items():
            if key not in PATH_KEYS + ("output_contract",) and (
                explicit is None or key not in DISPLAY_KEYS
            ):
                yield from declared_paths(item)
    elif isinstance(value, list):
        for item in value:
            yield from declared_paths(item)
    elif path_literal(value):
        yield value


def resolve_input(raw, root):
    path = Path(raw)
    if path.is_absolute() and path.is_relative_to("/input"):
        path = root / path.relative_to("/input")
    elif not path.is_absolute():
        path = root / path
    return path.resolve()


def material_paths(case, task, root, control):
    paths = list(declared_paths({key: val for key, val in case.items()
                                 if key not in {"case_id", "output_contract"}}))
    spelled = re.findall(r"`([^\n`]+)`|\]\(([^)\n]+)\)", task)
    paths.extend(left or right for left, right in spelled if (left or right).startswith("/input/")
                 and path_literal(left or right))
    selected, issues = set(), []
    for raw in dict.fromkeys(paths):
        try:
            path = resolve_input(raw, root)
        except (OSError, ValueError, RuntimeError) as error:
            issues.append({"kind": "unresolvable_path", "declared_path": raw, "detail": str(error)})
            continue
        if not path.is_relative_to(root) or not path.is_file():
            issues.append({"kind": "missing_or_unavailable_path", "declared_path": raw,
                           "resolved_path": str(path)})
        else:
            selected.add(path)
    if not paths:
        selected = {path.resolve() for path in root.rglob("*")
                    if path.suffix.lower() in MATERIALS and path.is_file()
                    and path.resolve().is_relative_to(root)}
    return sorted(selected - control), issues, "explicit" if paths else "directory_scan"


def publication(fields, bib_type=""):
    # Publication identity applies to a record, not to a file mentioning that record.
    kind = f"{bib_type} {fields.get('type', '')} {fields.get('publication_type', '')}".lower()
    version = " ".join(str(fields.get(k, "")) for k in
                       ("version", "archiveprefix", "eprinttype", "howpublished", "版本")).lower()
    for pattern, label in ((r"thesis|dissertation|学位论文", "thesis"),
                           (r"documentation|engineering|software|工程文档|技术文档", "engineering_document")):
        if re.search(pattern, kind):
            return label
    if fields.get("journal") or fields.get("journaltitle") or fields.get("期刊") or "journal" in kind:
        return "journal"
    if (fields.get("booktitle") or fields.get("conference") or fields.get("会议")
            or re.search(r"inproceedings|conference", kind)):
        return "conference"
    if re.search(r"preprint|arxiv|预印本", kind + " " + version) or fields.get("arxiv"):
        return "preprint"
    return "unconfirmed"


def bibliography(text):
    entries = list(BIB_ENTRY.finditer(text))
    for index, entry in enumerate(entries):
        kind, key = entry.groups()
        if kind.lower() in {"string", "comment", "preamble"}:
            continue
        end = entries[index + 1].start() if index + 1 < len(entries) else len(text)
        fields = {name.lower(): token[1:-1] if token[0] in '{"' else token
                  for name, token in BIB_FIELD.findall(text[entry.end():end])}
        yield {"key": key, "metadata": fields, "publication_candidate": publication(fields, kind),
               "locator": {"line": text.count("\n", 0, entry.start(1)) + 1}}


def structured_metadata(value, pointer=""):
    if isinstance(value, list):
        for number, row in enumerate(value):
            yield from structured_metadata(row, f"{pointer}/{number}")
    elif isinstance(value, dict):
        fields = {k.strip().lower(): v for k, v in value.items() if k and k.strip().lower() in METADATA_KEYS}
        if fields.keys() & {"title", "doi", "citation_key", "citation_number"}:
            key = fields.get("citation_key", fields.get("key"))
            yield {"key": key if isinstance(key, str) else None,
                   "metadata": fields, "publication_candidate": publication(fields),
                   "locator": {"json_pointer": pointer}}
        for name, item in value.items():
            if name is None:  # csv.DictReader puts excess cells under None.
                continue
            escaped = name.replace("~", "~0").replace("/", "~1")
            yield from structured_metadata(item, f"{pointer}/{escaped}")


def citation_mentions(line):
    for match in REFERENCE.finditer(line):
        for key in match[1].split(","):
            if key.strip() and key.strip() != "*":
                yield "key", key.strip()
    yield from (("key", key) for key in PANDOC_KEY.findall(line))
    yield from (("numeric", citation) for citation in NUMERIC.findall(line))
    for group in AUTHOR_YEAR.findall(line):
        for entry in re.split(r"[;；]", group):
            if re.search(r"[^\W\d_]\D*\d{4}", entry):
                yield "author_year", " ".join(entry.split())


def scan(blocks, pdf=False, suffix=""):
    text = blocks[0]
    records = list(bibliography(text)) if suffix == ".bib" else []
    if suffix == ".json":
        records = list(structured_metadata(json.loads(text, parse_constant=lambda value: value)))
    elif suffix in {".csv", ".tsv"}:
        reader = csv.DictReader(io.StringIO(text), delimiter="\t" if suffix == ".tsv" else ",")
        for row in reader:
            for record in structured_metadata(row):
                record["locator"] = {"record_ends_on_line": reader.line_num}
                records.append(record)
    mentions, anchors, dois = {}, {}, {}
    excerpts = {kind: [] for kind in EVIDENCE}
    headings = []
    for page, block in enumerate(blocks, 1):
        for number, line in enumerate(block.splitlines(), 1):
            locator = {"page": page, "extracted_line": number} if pdf else {"line": number}
            if suffix in {".md", ".markdown", ".qmd", ".tex"} and re.match(
                r"^\s*(?:#{1,6}\s|\\(?:chapter|(?:sub)*section)\*?\{)", line
            ):
                headings.append({"text": line.strip()[:240], **locator})
            for kind, pattern in EVIDENCE.items():
                if len(excerpts[kind]) < 3 and (match := pattern.search(line)):
                    start = max(0, match.start() - 50)
                    excerpts[kind].append({"excerpt": line[start:start + 240].strip(), **locator})
            if suffix != ".bib":
                for style, label in citation_mentions(line):
                    mentions.setdefault((style, label), locator)
            for match in ANCHOR.finditer(line):
                anchors.setdefault(match[0], locator)
            for match in DOI.finditer(line):
                doi = match[0].rstrip(".,;:")
                while doi.endswith(")") and doi.count(")") > doi.count("("):
                    doi = doi[:-1]
                dois.setdefault(doi.lower(), locator)
    return {"bibliography_candidates": records,
            "citation_mentions": [{"style": style, "value": val, **loc}
                                  for (style, val), loc in mentions.items()],
            "doi_candidates": [{"doi": val, **loc} for val, loc in dois.items()],
            "anchors": [{"label": val, **loc} for val, loc in anchors.items()],
            "headings": headings, "evidence_candidates": excerpts}


def pdf_pages(path, backend):
    if backend == "fitz":
        import fitz
        with fitz.open(path) as document:
            return [page.get_text(sort=True) for page in document], document.metadata or {}
    if backend == "pdfplumber":
        import pdfplumber
        with pdfplumber.open(path) as document:
            return [page.extract_text() or "" for page in document.pages], document.metadata or {}
    process = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", str(path), "-"],
                             capture_output=True, timeout=25, check=True)
    text = process.stdout.decode("utf-8").removesuffix("\f")
    return text.split("\f"), {}


def extract_pdf(path, work, record):
    best = (0, 0)
    pages, metadata = [], {}
    record["pdf_attempts"] = []
    for backend in ("fitz", "pdfplumber", "pdftotext"):
        try:
            candidate, fields = pdf_pages(path, backend)
        except Exception as error:
            # Optional third-party PDF backends use different parser exceptions.
            record["pdf_attempts"].append({"backend": backend, "issue": str(error)[:250]})
            continue
        readable = sum(bool(page.strip()) and not garbled(page) for page in candidate)
        score = (readable, sum(bool(page.strip()) for page in candidate))
        record["pdf_attempts"].append({"backend": backend, "pages": len(candidate), "readable": readable})
        if score > best:
            best, pages, metadata = score, candidate, fields
            record["pdf_backend"] = backend
        if candidate and readable == len(candidate):
            break
    if not pages:
        record["issues"].append("PDF text unavailable; inspect/render/OCR the original")
        return []
    output = work / f"{record['source_id']}-{record['sha256'][:16]}.pdf.txt"
    atomic_text(output, "\f".join(pages))
    record.update(extracted_text=str(output), pages=len(pages),
                  questionable_pages=[n for n, value in enumerate(pages, 1) if not value.strip() or garbled(value)],
                  pdf_metadata={str(k).lower(): v for k, v in metadata.items()
                                if str(k).lower() in {"title", "author", "subject"} and isinstance(v, str) and v})
    if record["questionable_pages"]:
        record["issues"].append("Some pages need visual or OCR verification")
    return pages


def garbled(text):
    return re.search(r"\ufffd|[\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]|\(cid:\d+\)", text, re.I)


def index_file(path, work, role, source_id, case=None):
    record = {"source_id": source_id, "path": str(path), "role": role, "issues": []}
    try:
        data = path.read_bytes()
        record.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
        suffix = path.suffix.lower()
        if case is not None:
            record["bibliography_candidates"] = list(structured_metadata(
                {key: value for key, value in case.items() if key != "output_contract"}))
            return record
        if suffix == ".pdf":
            blocks = extract_pdf(path, work, record)
        elif suffix in TEXT or role != "material":
            blocks = [data.decode("utf-8-sig")]
        else:
            blocks = []
            record["issues"].append("Unsupported text-index format; inspect the original")
        if blocks:
            if any(garbled(block) for block in blocks):
                record["issues"].append("Possible decoding or font-map corruption")
            record.update(scan(blocks, suffix == ".pdf", suffix))
    except (OSError, ValueError, csv.Error) as error:
        record["issues"].append(str(error))
    return record


def digest(index):
    lines = ["# Corpus digest", "", f"Case ID: {index['case_id']}", "",
             "Verbatim candidate excerpts, metadata and locators. Inspect the originals before writing.", ""]
    lines.extend(f"- Unresolved input: {i['declared_path']} ({i['kind']})" for i in index["issues"])
    for source in index["sources"]:
        lines.extend(["", f"## {source['source_id']} — {source['path']}",
                      f"- SHA-256: {source.get('sha256', 'unavailable')}"])
        lines.extend(f"- Input issue: {issue}" for issue in source["issues"])
        if "extracted_text" in source:
            lines.append(f"- PDF via {source['pdf_backend']}: {source['extracted_text']}")
        for bib in source.get("bibliography_candidates", [])[:20]:
            metadata = ", ".join(f"{name}={value}" for name, value in bib["metadata"].items())
            lines.append(f"- Bibliography candidate: {bib.get('key') or 'unkeyed'} | "
                         f"{bib['publication_candidate']} | {metadata[:500]}")
        lines.extend(f"- Anchor: {i['label']} at {locator_text(i)}" for i in source.get("anchors", [])[:12])
        for kind, group in source.get("evidence_candidates", {}).items():
            for item in group:
                lines.append(f"- {kind} at {locator_text(item)}: {item['excerpt']}")
    return "\n".join(lines) + "\n"


def locator_text(item):
    return f"page {item['page']}, extracted line {item['extracted_line']}" if "page" in item else f"line {item['line']}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case-json", type=Path, default=Path("/input/case.json"))
    parser.add_argument("--task-md", type=Path, default=Path("/input/task.md"))
    parser.add_argument("--input-dir", type=Path, default=Path("/input"))
    parser.add_argument("--work-dir", type=Path, default=Path("/app/work"))
    args = parser.parse_args()

    try:
        case = read_json(args.case_json)
        if not isinstance(case, dict):
            raise ValueError("case.json must contain an object")
        task = args.task_md.read_text(encoding="utf-8-sig")
        case_path, task_path = args.case_json.resolve(), args.task_md.resolve()
        work = work_path(args.work_dir)
        root = args.input_dir.resolve()
        paths, issues, mode = material_paths(case, task, root, {case_path, task_path})
        sources = [index_file(case_path, work, "case", "case", case), index_file(task_path, work, "task", "task")]
        for path in paths:
            relative = path.relative_to(root).as_posix()
            source_id = "S-" + hashlib.sha256(relative.encode("utf-8")).hexdigest()[:12]
            sources.append(index_file(path, work, "material", source_id))
        index = {"case_id": case.get("case_id"), "selection": mode, "sources": sources, "issues": issues}
        atomic_json(work / "source_index.json", index)
        atomic_text(work / "lit_digest.md", digest(index))
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"Input inspection failed: {error}\n")

    print(f"{work / 'source_index.json'} | {work / 'lit_digest.md'} | {len(paths)} material file(s) | {mode}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
