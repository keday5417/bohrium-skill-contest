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
import shutil
import subprocess
import tempfile

TEXT = {".md", ".txt", ".json", ".bib", ".tex", ".csv"}
MATERIALS = TEXT | {".pdf"}
REFERENCE = re.compile(
    r"\\(?:cite[a-z]*|parencite|textcite|autocite)\*?(?:\[[^\]\n]*\])*\{([^{}\n]+)\}",
    re.I,
)
NUMERIC = re.compile(r"\[((?:\d+\s*(?:[,;–-]\s*)?)+)\]")
AUTHOR_YEAR = re.compile(
    r"\(([^();\n]{1,120}?(?:19|20)\d{2}[a-z]?(?:[,，]\s*(?:p{1,2}\.\s*)?\d+)?"
    r"(?:\s*[;；][^();\n]{1,120}?(?:19|20)\d{2}[a-z]?)*)\)"
)
DOI = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Z0-9]+", re.I)
ANCHOR = re.compile(
    r"\b(?:fig(?:ure)?\.?|tab(?:le)?\.?|experiment|section|appendix)\s*"
    r"(?:[A-Z]?\d+(?:\.\d+)*[a-z]?\b|[A-Z]\b)|(?:图|表|实验|附录)\s*[A-Z]?\d+(?:\.\d+)*",
    re.I,
)
BIB_ENTRY = re.compile(r"(?m)^\s*@(\w+)\s*[({]\s*([^\s,{}()]+)\s*,")
BIB_FIELD = re.compile(
    r'\b(author|year|date|title|doi|journal|journaltitle|booktitle|eprint|'
    r'archiveprefix|eprinttype|howpublished|publisher|url)\s*=\s*'
    r'(?:\{((?:[^{}]|\{[^{}]*\})*)\}|"((?:[^"\\]|\\.)*)"|([^,\s{}()]+))',
    re.I,
)
PATH_KEYS = ("path", "file_path", "relative_path", "local_path", "filepath", "input_path")
DISPLAY_KEYS = ("file", "filename", "name", "label", "display_name")
METADATA_KEYS = {"title", "author", "authors", "year", "date", "doi", "journal", "conference",
                 "booktitle", "type", "publication_type", "version", "arxiv", "venue", "key",
                 "citation_key", "citation_number", "url", "publisher", "archiveprefix"}
META_LINE = re.compile(
    r"(?im)^[ \t]*(?:#{1,6}\s+|[-*]\s+)?"
    r"(title|authors?|year|date|doi|journal|conference|venue|booktitle|"
    r"type|publication_type|version|arxiv|作者|标题|年份|期刊|会议|版本)\s*[:：]\s*(.+)$"
)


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


def atomic_json(path, value, create_only=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
        if create_only:
            try:
                os.link(name, path)
            except FileExistsError:
                return False
        else:
            os.replace(name, path)
        return True
    finally:
        Path(name).unlink(missing_ok=True)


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
    if not paths:
        spelled = re.findall(r"`([^\n`]+)`|\]\(([^)\n]+)\)", task)
        paths = [left or right for left, right in spelled
                 if path_literal(left or right) and (left or right).startswith("/input/")]
    selected, issues = set(), []
    for raw in dict.fromkeys(paths):
        path = resolve_input(raw, root)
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
    if re.search(r"thesis|dissertation|学位论文", kind):
        return "thesis"
    if re.search(r"preprint|arxiv|预印本", kind + " " + version) or fields.get("arxiv"):
        return "preprint"
    if re.search(r"documentation|engineering|software|工程文档|技术文档", kind):
        return "engineering_document"
    if fields.get("journal") or fields.get("journaltitle") or fields.get("期刊") or "journal" in kind:
        return "journal"
    if (fields.get("booktitle") or fields.get("conference") or fields.get("会议")
            or re.search(r"inproceedings|conference", kind)):
        return "conference"
    return "unconfirmed"


def bibliography(text):
    entries = list(BIB_ENTRY.finditer(text))
    for index, entry in enumerate(entries):
        kind, key = entry.groups()
        if kind.lower() in {"string", "comment", "preamble"}:
            continue
        end = entries[index + 1].start() if index + 1 < len(entries) else len(text)
        fields = {match[0].lower(): next(val for val in match[1:] if val is not None)
                  for match in BIB_FIELD.findall(text[entry.end():end])}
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
            if key.strip():
                yield "key", key.strip()
    for match in NUMERIC.finditer(line):
        if not line[match.end():].startswith(("(", "[", ":")):
            yield "numeric", match[1]
    for match in AUTHOR_YEAR.finditer(line):
        for entry in re.split(r"[;；]", match[1]):
            if re.search(r"[^\W\d_]", re.sub(r"\b\d{4}[a-z]?\b", "", entry), re.UNICODE):
                yield "author_year", " ".join(entry.strip().split())


def scan(text, pdf=False, suffix=""):
    records = list(bibliography(text)) if suffix == ".bib" else []
    if suffix == ".json":
        try:
            records = list(structured_metadata(json.loads(text)))
        except ValueError:
            pass
    elif suffix == ".csv":
        reader = csv.DictReader(io.StringIO(text))
        for row in reader:
            for record in structured_metadata(row):
                record["locator"] = {"record_ends_on_line": reader.line_num}
                records.append(record)
    if not records and suffix not in {".json", ".bib"}:
        fields = {}
        for match in META_LINE.finditer(text[:6000]):
            if match[1].lower() in fields:
                break
            fields[match[1].lower()] = match[2].strip()
        if fields:
            records.append({"metadata": fields, "publication_candidate": publication(fields),
                            "locator": {"region": "source header candidate"}})

    mentions, anchors, dois = {}, {}, {}
    for page, block in enumerate(text.split("\f") if pdf else [text], 1):
        for number, line in enumerate(block.splitlines(), 1):
            locator = {"page": page, "extracted_line": number} if pdf else {"line": number}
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
            "anchors": [{"label": val, **loc} for val, loc in anchors.items()]}


def extract_pdf(path, work, source_id):
    tool = shutil.which("pdftotext")
    if not tool:
        return None, "pdftotext_unavailable"
    try:
        process = subprocess.run([tool, "-layout", "-enc", "UTF-8", str(path), "-"],
                                 capture_output=True, timeout=30, check=True)
        text = process.stdout.decode("utf-8")
    except (subprocess.SubprocessError, OSError, UnicodeError) as error:
        return None, f"pdf_extraction_failed: {error}"
    if not text.strip():
        return None, "pdf_text_empty"
    output = work / f"{source_id}.pdf.txt"
    output.write_text(text, encoding="utf-8")
    return text, str(output)


def index_file(path, work, role, source_id):
    record = {"source_id": source_id, "path": str(path), "role": role}
    try:
        data = path.read_bytes()
        record.update(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
        suffix = path.suffix.lower()
        if suffix == ".pdf":
            text, outcome = extract_pdf(path, work, source_id)
            record.update({"extracted_text": outcome} if text is not None else {"issue": outcome})
        elif suffix in TEXT or role != "material":
            text = data.decode("utf-8-sig")
        else:
            text = None
            record["issue"] = "unsupported_text_index_format"
        if role == "case":
            content = json.loads(text)
            record["bibliography_candidates"] = list(structured_metadata(
                {key: value for key, value in content.items() if key != "output_contract"}))
        elif text is not None:
            if "\ufffd" in text:
                record["issue"] = "source_contains_U+FFFD"
            record.update(scan(text, suffix == ".pdf", suffix))
    except (OSError, UnicodeError) as error:
        record["issue"] = str(error)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case-json", type=Path, default=Path("/input/case.json"))
    parser.add_argument("--task-md", type=Path, default=Path("/input/task.md"))
    parser.add_argument("--input-dir", type=Path, default=Path("/input"))
    parser.add_argument("--work-dir", type=Path, default=Path("/app/work"))
    parser.add_argument("--output-dir", type=Path, default=Path("/app/output"))
    parser.add_argument("--init-checkpoint", action="store_true")
    args = parser.parse_args()

    try:
        case = read_json(args.case_json)
        if not isinstance(case, dict):
            raise ValueError("case.json must contain an object")
        task = args.task_md.read_text(encoding="utf-8-sig")
        case_path, task_path = args.case_json.resolve(), args.task_md.resolve()
        if args.init_checkpoint:
            checkpoint = {"case_id": case.get("case_id"), "status": "partial", "sources": [],
                          "uncertainty": ["Source review and manuscript drafting pending."],
                          "change_records": [], "output_contract": case.get("output_contract", {})}
            saved = atomic_json(args.output_dir / "result.json", checkpoint, create_only=True)
            print("Checkpoint created." if saved else "Existing result.json preserved.")
        work = args.work_dir.resolve()
        work.mkdir(parents=True, exist_ok=True)
        paths, issues, mode = material_paths(case, task, args.input_dir.resolve(), {case_path, task_path})
        sources = [index_file(case_path, work, "case", "case"), index_file(task_path, work, "task", "task")]
        for path in paths:
            relative = path.relative_to(args.input_dir.resolve()).as_posix()
            source_id = "S-" + hashlib.sha256(relative.encode("utf-8")).hexdigest()[:12]
            sources.append(index_file(path, work, "material", source_id))
        index = {"case_id": case.get("case_id"), "selection": mode, "sources": sources, "issues": issues}
        atomic_json(work / "source_index.json", index)
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"Input inspection failed: {error}\n")

    print(f"{work / 'source_index.json'} | {len(paths)} material file(s) | {mode}")
    for source in sources[2:16]:
        count = len(source.get("bibliography_candidates", []))
        path = source["path"]
        note = source.get("issue", "")
        print(f"  {source['source_id']} {path} | {count} metadata candidate(s) {note}")
    for issue in issues[:8]:
        print(f"  unresolved: {issue['declared_path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
