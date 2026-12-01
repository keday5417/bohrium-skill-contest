#!/usr/bin/env python3
"""Validate saved outputs and report citation QA separately from hard errors."""
import argparse
from collections import Counter
from io import BytesIO
import json
import math
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile
from xml.etree import ElementTree as ET
from zipfile import ZipFile, BadZipFile

sys.dont_write_bytecode = True
CORE = ("case_id", "status", "sources", "uncertainty", "change_records")
TYPES = {"object": (dict,), "array": (list,), "string": (str,), "integer": (int,),
         "number": (int, float), "boolean": (bool,), "null": (type(None),)}
WRAPPERS = {"schema", "json_schema", "result_schema", "fields", "direct_fields", "required_fields", "required_keys", "output_fields"}
RULES = {"type", "required", "properties", "items", "minItems", "maxItems", "minLength", "maxLength",
         "additionalProperties", "enum", "const", "allOf"}
ANNOTATIONS = {"$schema", "$id", "$comment", "title", "description", "examples", "default", "format", "file", "artifact"}
TEXT = {".md", ".markdown", ".txt", ".tex"}
EXT = TEXT | {".bib", ".ris", ".csv", ".tsv", ".json", ".yaml", ".html", ".docx", ".odt", ".rtf", ".pdf", ".png", ".svg", ".xlsx", ".pptx"}
MANUSCRIPT = {"manuscript", "revised_manuscript", "revised_draft", "editable_manuscript"}
REFERENCES = {"references", "bibliography", "references_formatted", "reference_list", "formatted_references"}
ARTIFACT = MANUSCRIPT | REFERENCES | {"references_clean", "citation_audit", "preview", "bibtex", "bibliography_export"}
PATH_KEY = re.compile(r"(?:^|_)(?:path|paths|file|files|filename|filenames|artifact|artifacts)$")
ENV = re.compile(r"\\(begin|end)\{([\w*.-]+)\}")
GARBLED = re.compile(r"[\x00\ufffd\ud800-\udfff\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]|\(cid:\d+\)", re.I)
def safe_work(path, case):
    work = path.resolve()
    if (case.is_relative_to("/input") or work.is_relative_to("/app") or path.absolute().is_relative_to("/app")) and not work.is_relative_to("/app/work"):
        raise ValueError("Harbor work path must resolve inside /app/work")
    return work
def check_characters(text, name, errors):
    if hit := GARBLED.search(text):
        line = text.count("\n", 0, hit.start()) + 1
        errors.append(f"{name}:{line}: invalid text (U+{ord(hit[0][0]):04X} or CID placeholder)")
def read_json(raw):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("duplicate JSON key")
        return obj

    def number(token):
        value = float(token)
        if not math.isfinite(value):
            raise ValueError("non-finite JSON number: " + token)
        return value

    return json.loads(raw, object_pairs_hook=unique, parse_constant=number, parse_float=number)
def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
    try:
        temp.write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
def docx_text(data):
    # Reading supported OOXML parts directly preserves note anchors and table order.
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    lines, locations = [], []
    with ZipFile(BytesIO(data)) as archive:
        for part, owner in (("document", "body"), ("footnotes", "footnote"), ("endnotes", "endnote")):
            archive_path = f"word/{part}.xml"
            if part != "document" and archive_path not in archive.namelist():
                continue
            nodes = ET.fromstring(archive.read(archive_path)).iter(ns + owner)
            for node in (n for n in nodes if n.get(ns + "type", "normal") == "normal"):
                note = "" if part == "document" else part + "-" + node.get(ns + "id", "")
                for index, paragraph in enumerate(node.iter(ns + "p"), 1):
                    fragments = []
                    for item in paragraph.iter():
                        tag = item.tag.removeprefix(ns)
                        if tag in {"t", "tab", "br"}:
                            fragments.append((item.text or "") if tag == "t" else " ")
                        elif tag in {"footnoteReference", "endnoteReference"}:
                            fragments.append("[^" + tag.removesuffix("Reference") + "s-" + item.get(ns + "id", "") + "]")
                    style = paragraph.find("./" + ns + "pPr/" + ns + "pStyle")
                    label = style.get(ns + "val", "").lower() if style is not None else ""
                    prefix = ("[^" + note + "]: " if index == 1 else "    ") if note else "# " if label.startswith("heading") else ""
                    lines.append(prefix + "".join(fragments))
                    locations.append({"part": archive_path, "paragraph": index, "note": note or None})
    return "\n".join(lines), locations
def equal(a, b):
    if type(a) is not type(b):
        return {type(a), type(b)} == {int, float} and a == b
    if isinstance(a, list):
        return len(a) == len(b) and all(equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(equal(a[k], b[k]) for k in a)
    return a == b

def contract(value, rule, path, errors, warnings, schema=False):
    def err(key, text):
        errors.append(f"{path}: {key}: {text}")
    if rule is False:
        return err("schema", "value forbidden")
    rule = {"type": rule} if isinstance(rule, str) and rule in TYPES else rule
    if isinstance(rule, list) and isinstance(value, dict):
        fields = {item: {} for item in rule if isinstance(item, str)}
        for item in rule:
            if isinstance(item, dict):
                name = next((item[k] for k in ("name", "field", "key") if isinstance(item.get(k), str)), None)
                if name is None:
                    contract(value, item, path, errors, warnings)
                else:
                    fields[name] = item.get("schema", {k: v for k, v in item.items() if k not in {"name", "field", "key"}})
        rule = {"fields": fields}
    if not isinstance(rule, dict):
        return
    structure = schema or bool(RULES & rule.keys())
    if structure:
        warnings.extend(f"{path}: manually review contract keyword {k}" for k in sorted(rule.keys() - RULES - ANNOTATIONS - WRAPPERS))
    if "type" in rule:
        types = rule["type"] if isinstance(rule["type"], list) else [rule["type"]]
        if not types or any(not isinstance(t, str) or t not in TYPES for t in types):
            warnings.append(f"{path}: unrecognized contract type")
        elif all(type(value) not in TYPES[t] for t in types):
            err("type", "expected " + " / ".join(types))
    if isinstance(rule.get("enum"), list) and not any(equal(value, item) for item in rule["enum"]):
        err("enum", "value outside declared set")
    if "const" in rule and not equal(value, rule["const"]):
        err("const", "value differs from declaration")
    for key, cls, minimum in (("minItems", list, True), ("maxItems", list, False),
                              ("minLength", str, True), ("maxLength", str, False)):
        bound = rule.get(key)
        if type(bound) is int and isinstance(value, cls) and (len(value) < bound if minimum else len(value) > bound):
            err(key, f"requires {bound}, found {len(value)}")
    if isinstance(value, list) and "items" in rule:
        for i, item in enumerate(value):
            contract(item, rule["items"], f"{path}[{i}]", errors, warnings, True)
    for key in sorted(rule.keys() & WRAPPERS):
        contract(value, rule[key], path, errors, warnings, key.endswith("schema"))
    for subrule in rule["allOf"] if isinstance(rule.get("allOf"), list) else []:
        contract(value, subrule, path, errors, warnings, True)
    if not isinstance(value, dict):
        return
    required = rule.get("required")
    fields = rule["properties"] if isinstance(rule.get("properties"), dict) else {}
    if not structure:
        fields = {k: v for k, v in rule.items() if k not in WRAPPERS | (ANNOTATIONS - {"title", "format"})}
        required = [k for k, v in fields.items() if not isinstance(v, dict) or v.get("required") is not False]
    if isinstance(required, list):
        errors.extend(f"{path}: required: missing {k}" for k in required if isinstance(k, str) and k not in value)
    for key in fields.keys() & value.keys():
        child = fields[key]
        if isinstance(child, dict) and type(child.get("required")) is bool:
            child = {k: v for k, v in child.items() if k != "required"}
        contract(value[key], child, f"{path}.{key}", errors, warnings, structure)
    if rule.get("additionalProperties") is False:
        errors.extend(f"{path}: additionalProperties: unexpected {key}" for key in sorted(value.keys() - fields.keys()))
def fenced_lines(text):
    fence = None
    for n, line in enumerate(text.splitlines(keepends=True), 1):
        match = re.match(r"^[ \t]{0,3}(`{3,}|~{3,})(.*)$", line.rstrip("\r\n"))
        covered = bool(match or fence)
        if match and not fence:
            fence = match[1], n
        elif match and match[1].startswith(fence[0]) and not match[2].strip():
            fence = None
        yield n, line, covered, fence
def output_text(path, errors):
    text = path.read_text(encoding="utf-8-sig")
    check_characters(json.dumps(read_json(text), ensure_ascii=False) if path.suffix.lower() == ".json" else text, path.name, errors)
    if path.suffix.lower() in {".md", ".markdown"}:
        fence = None
        for _, _, _, fence in fenced_lines(text):
            pass
        if fence:
            errors.append(f"{path.name}:{fence[1]}: unclosed Markdown fence")
    if path.suffix.lower() == ".tex":
        stack = []
        for line, value in enumerate(text.splitlines(), 1):
            for match in ENV.finditer(re.sub(r"(?<!\\)%.*|\\verb\*?([^\w\s]).*?\1", "", value)):
                cmd, name = match.groups()
                if stack and stack[-1][0] in {"verbatim", "verbatim*", "lstlisting", "minted"} and (cmd != "end" or name != stack[-1][0]):
                    continue
                if cmd == "begin":
                    stack.append((name, line))
                elif not stack or stack.pop()[0] != name:
                    errors.append(f"{path.name}:{line}: unmatched LaTeX end {{{name}}}")
        errors.extend(f"{path.name}:{line}: unclosed LaTeX environment {{{name}}}" for name, line in stack)
    return text
def artifacts(value, role="", declared=False):
    containers = {"output", "outputs", "artifacts", "files", "artifact_manifest", "output_files"}
    meta = {"description", "media_type", "type", "sha256", "bytes", "role", "name", "status", "id", "title", "format", "text", "content", "mime_type"}
    if isinstance(value, dict):
        for key, item in value.items():
            if key in {*CORE, "output_contract", "evidence", "metadata_checks", "claim_records"} or (declared and key in meta) or (not declared and key.lower().startswith(("source_", "input_", "evidence_"))):
                continue
            name = key.lower()
            yield from artifacts(item, str(value.get("role", role)) if name in {"path", "file", "filename", "relative_path"} and role else name,
                                 declared or name in containers or name in ARTIFACT and isinstance(item, dict) or bool(PATH_KEY.search(name)))
    elif isinstance(value, list):
        for item in value:
            yield from artifacts(item, role, declared)
    elif isinstance(value, str) and (declared or (role in ARTIFACT and "\n" not in value and Path(value).suffix.lower() in EXT)):
        yield role, value
def output_path(root, value):
    path = (root / value).resolve()
    if not str(value).strip() or not path.is_relative_to(root) or not path.is_file():
        raise ValueError(f"missing output file or path outside output directory: {value}")
    return path
def audit(body, tex, books, warnings):
    from parse_citations_pro import group_records, library_rows, markers, normalize, split_manuscript, text_records

    scan, embedded = split_manuscript(body, tex)
    hits = markers(body, tex, scan)
    sequence = list(dict.fromkeys(ref for hit in hits if hit["kind"] != "nocite" for ref in hit["refs"]))
    numbers = [ref for ref in sequence if type(ref) is int]
    if numbers and numbers != list(range(1, len(numbers) + 1)):
        warnings.append(f"NUMBER_ORDER: first appearances {numbers} are not continuous starting at 1")
    for hit in hits:
        if not hit["refs"]:
            warnings.append(f"CITATION_PARSE: line {hit['line']}: {hit['marker']}")
    lists = [(path.name, library_rows(path, data)) for path, data in books]
    lists.extend(("embedded bibliography", text_records(chunk)) for chunk, _ in embedded)
    available_numbers, available_keys, row_count = set(), set(), 0
    for label, raw in lists:
        rows = [{**normalize(entry), "record_id": i} for i, (entry, _) in enumerate(raw, 1)]
        row_count += len(rows)
        if not rows:
            warnings.append(f"REFERENCE_PARSE: no recognized rows in {label}")
        nums = [int(r["label"]) for r in rows if r["label"].isdigit()]
        keys = [r["key"] for r in rows if r["key"] and not r["key"].isdigit()]
        available_numbers.update(nums)
        available_keys.update(keys)
        for ref, count in Counter(nums + keys).items():
            if count > 1:
                warnings.append(f"DUPLICATE_LABEL: {label}: {ref} occurs {count} times")
        if nums and nums != list(range(1, len(nums) + 1)):
            warnings.append(f"REFERENCE_ORDER: {label}: labels {nums}")
        for decision in group_records(rows)[1]:
            code = "DUPLICATE_REFERENCE" if decision["action"] == "merge" else "VERSION_REVIEW"
            warnings.append(f"{code}: {label} rows {decision['records']}: {decision['reason']}")
        for row in rows:
            fields = ["year", "doi"] + (["volume", "issue", "pages"] if row["kind"] == "journal" else [])
            missing = [field for field in fields if not row[field] and not (field == "pages" and row["article"])]
            if missing:
                warnings.append(f"REFERENCE_FIELDS: {label} row {row['record_id']}: missing or unparsed {', '.join(missing)}")
            if row["publication_identity"] in {"preprint", "unknown"} and not re.search(
                    r"preprint|预印本", row["raw_text"] + " " + row["raw_type"], re.I):
                warnings.append(f"VERSION_LABEL: {label} row {row['record_id']}: check publication type and version label")
    key_refs = {ref for hit in hits if hit["kind"] in {"key", "nocite"} for ref in hit["refs"]}
    for observed, listed in ((set(numbers), available_numbers), (key_refs, available_keys)):
        if not observed and sequence:
            continue
        for ref in sorted(observed - listed - {"*"}):
            lines = [hit["line"] for hit in hits if ref in hit["refs"]]
            warnings.append(f"ORPHAN_CITATION: {ref} at lines {lines}")
        if "*" not in observed:
            warnings.extend(f"UNCITED_REFERENCE: {ref}" for ref in sorted(listed - observed))
    if any(hit["kind"] == "author_year" for hit in hits):
        warnings.append("AUTHOR_YEAR_REVIEW: check author order, suffixes and two-way matching in the target style")
    return {"markers": len(hits), "first_appearance": sequence, "bibliography_rows": row_count}
def run(args, errors, warnings):
    root = args.output_dir.resolve()
    result_file = output_path(root, "result.json")
    case, result = (read_json(p.read_text(encoding="utf-8-sig")) for p in (args.case_json, result_file))
    if not isinstance(case, dict) or not isinstance(result, dict):
        raise ValueError("case.json and result.json must be JSON objects")
    check_characters(json.dumps(result, ensure_ascii=False), "decoded result.json", errors)
    errors.extend(f"result.json: missing {key}" for key in CORE if key not in result)
    case_id = case.get("case_id")
    if type(case_id) not in (str, int) or not str(case_id).strip() or not equal(result.get("case_id"), case_id) or type(result.get("case_id")) is not type(case_id):
        errors.append("result.json: case_id must exactly match input case_id")
    if not isinstance(result.get("status"), str) or not result["status"].strip():
        errors.append("result.json: status must be a nonempty string")
    spec = case.get("output_contract")
    if not isinstance(spec, (dict, list)) or not spec:
        errors.append("case.json: missing output_contract")
    else:
        contract(result, spec, "$", errors, warnings)
        if "output_contract" in result and not equal(result["output_contract"], spec):
            errors.append("result.json: output_contract differs from input")
    declared = {output_path(root, value): role for role, value in artifacts(result)}
    drafts = [args.manuscript] if args.manuscript else [p for p, role in declared.items() if role in MANUSCRIPT]
    drafts = drafts or sorted(root.glob("revised_manuscript.*"))
    draft = output_path(root, drafts[0]) if len(drafts) == 1 else None
    refs = args.refs or [p for p, role in declared.items() if role in REFERENCES or p.suffix.lower() == ".bib"]
    refs = [output_path(root, p) for p in refs or sorted(root.glob("references_formatted.*"))]
    strings = {}
    for path in sorted(set(declared) | {p for p in [draft, *refs] if p}):
        if path.suffix.lower() == ".docx":
            strings[path], _ = docx_text(path.read_bytes())
            check_characters(strings[path], path.name, errors)
        elif path.suffix.lower() in TEXT | {".bib", ".json", ".ris", ".csv", ".tsv", ".html", ".xml", ".yaml", ".yml", ".svg"}:
            strings[path] = output_text(path, errors)
    if draft in strings:
        return audit(strings[draft], draft.suffix.lower() == ".tex", [(p, strings[p]) for p in refs if p in strings], warnings)
    warnings.append("TEXT_REVIEW: select a unique editable manuscript with --manuscript for citation QA")
    return {}
def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name, default in (("case-json", "/input/case.json"), ("output-dir", "/app/output"), ("work-dir", "/app/work"), ("manuscript", None)):
        cli.add_argument("--" + name, type=Path, default=default)
    cli.add_argument("--refs", type=Path, action="append", default=[])
    args = cli.parse_args()
    errors, warnings, counts = [], [], {}
    try:
        target = safe_work(args.work_dir, args.case_json.resolve()) / "verify_report.json"
        if target.is_relative_to(args.output_dir.resolve()) or target == args.case_json.resolve():
            raise ValueError("verification report overlaps input or output")
        try:
            counts = run(args, errors, warnings)
        except (ValueError, OSError, BadZipFile, ET.ParseError, KeyError, RecursionError) as error:
            errors.append(str(error))
        save(target, {"ok": not errors, "errors": errors, "warnings": list(dict.fromkeys(warnings)), **counts})
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    print(f"{len(errors)} error(s), {len(warnings)} warning(s); {target}")
    return int(bool(errors))
if __name__ == "__main__":
    raise SystemExit(main())
