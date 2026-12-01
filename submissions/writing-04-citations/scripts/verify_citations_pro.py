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
ARTIFACT_CONTAINERS = {"output", "outputs", "artifacts", "files", "artifact_manifest", "output_files", "deliverables"}
PATH_FIELDS = {"path", "file", "filename", "relative_path", "artifact"}
ARTIFACT_METADATA = {"description", "media_type", "mime_type", "type", "role", "name", "title", "format", "sha256", "bytes", "status"}
PROTECTED = (Path("/input"), Path("/app/output"))
ENV = re.compile(r"\\(begin|end)\{([\w*.-]+)\}")
GARBLED = re.compile(r"[\x00\ufffd\ud800-\udfff\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]|\(cid:\d+\)", re.I)
def protected(path, roots=None):
    roots = PROTECTED if roots is None else roots
    return any(candidate.is_relative_to(root) for candidate in (path.absolute(), path.resolve()) for root in roots)

def safe_work(path):
    work = path.resolve()
    if protected(path):
        raise ValueError("work directory overlaps /input or /app/output")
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

def field_list(rule):
    if isinstance(rule, list):
        fields = {item: {} for item in rule if isinstance(item, str)}
        extra = []
        for item in (item for item in rule if isinstance(item, dict)):
            name = next((item[k] for k in ("name", "field", "key") if isinstance(item.get(k), str)), None)
            if name is None:
                extra.append(item)
            else:
                fields[name] = item.get("schema", {k: v for k, v in item.items() if k not in {"name", "field", "key"}})
        return {"fields": fields, "allOf": extra}
    return rule

def object_fields(rule, schema):
    if schema or RULES & rule.keys():
        fields = rule["properties"] if isinstance(rule.get("properties"), dict) else {}
        required = rule["required"] if isinstance(rule.get("required"), list) else []
    else:
        fields = {k: v for k, v in rule.items() if k not in WRAPPERS | (ANNOTATIONS - {"title", "format"})}
        required = [k for k, v in fields.items() if not isinstance(v, dict) or v.get("required") is not False]
    return fields, {k for k in required if isinstance(k, str)}

def contract_fragments(rule, schema=False):
    rule = field_list(rule)
    if isinstance(rule, dict):
        yield object_fields(rule, schema)
        for key in sorted(rule.keys() & WRAPPERS):
            yield from contract_fragments(rule[key], key.endswith("schema"))
        if isinstance(rule.get("allOf"), list):
            for child in rule["allOf"]:
                yield from contract_fragments(child, True)

def contract(value, rule, path, errors, warnings, schema=False, depth=0):
    def err(key, text):
        (errors if depth < 2 else warnings).append(f"{path}: {key}: {text}")
    if rule is False:
        return err("schema", "value forbidden")
    rule = {"type": rule} if isinstance(rule, str) and rule in TYPES else field_list(rule)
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
            contract(item, rule["items"], f"{path}[{i}]", errors, warnings, True, depth + 1)
    for key in sorted(rule.keys() & WRAPPERS):
        contract(value, rule[key], path, errors, warnings, key.endswith("schema"), depth)
    for subrule in rule["allOf"] if isinstance(rule.get("allOf"), list) else []:
        contract(value, subrule, path, errors, warnings, True, depth)
    if not isinstance(value, dict):
        return
    fields, required = object_fields(rule, schema)
    for key in sorted(required - value.keys()):
        (errors if depth == 0 else warnings).append(f"{path}: required: missing {key}")
    for key in sorted(fields.keys() & value.keys()):
        child = fields[key]
        if isinstance(child, dict) and type(child.get("required")) is bool:
            child = {k: v for k, v in child.items() if k != "required"}
        contract(value[key], child, f"{path}.{key}", errors, warnings, structure, depth + 1)
    if rule.get("additionalProperties") is False:
        extra = value.keys() - fields.keys() - (set(CORE) if depth == 0 else set())
        warnings.extend(f"{path}: additionalProperties: review extra field {key} against the input contract" for key in sorted(extra))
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
def artifact_values(value, role, container=False, path_string=False):
    if isinstance(value, str):
        if path_string or container or ("\n" not in value and (Path(value).suffix.lower() in EXT or value.startswith("/app/output/"))):
            yield role, value
    elif isinstance(value, list):
        for item in value:
            yield from artifact_values(item, role, container, path_string)
    elif isinstance(value, dict):
        descriptor = value.keys() & PATH_FIELDS
        if descriptor:
            for key in sorted(descriptor):
                yield from artifact_values(value[key], str(value.get("role", role)), path_string=True)
        elif container:
            for key, item in value.items():
                if key not in ARTIFACT_METADATA:
                    yield from artifact_values(item, key, container=True)

def case_artifacts(case):
    for key in sorted(case.keys() & (ARTIFACT_CONTAINERS - {"files"})):
        yield from artifact_values(case[key], key, container=True)
    for key in ("deliverable_path", "deliverable_paths", "output_path", "output_paths"):
        yield from artifact_values(case.get(key), key, path_string=True)

def contract_artifacts(spec):
    for fields, _ in contract_fragments(spec):
        for role, rule in fields.items():
            if isinstance(rule, dict):
                for key in sorted(rule.keys() & PATH_FIELDS):
                    if isinstance(rule[key], str):
                        yield role, rule[key]
                if role in ARTIFACT or PATH_KEY.search(role):
                    for key in ("const", "default"):
                        yield from artifact_values(rule.get(key), role)
    if isinstance(spec, dict):
        for key in sorted(spec.keys() & ARTIFACT_CONTAINERS):
            yield from artifact_values(spec[key], key, container=True)

def artifacts(value, spec):
    contracted = {key for fields, required in contract_fragments(spec) for key in fields.keys() | required}
    for role, item in value.items():
        if role in ARTIFACT_CONTAINERS:
            yield from artifact_values(item, role, container=True)
        elif role in ARTIFACT or (role in contracted and PATH_KEY.search(role)):
            yield from artifact_values(item, role, path_string=bool(PATH_KEY.search(role)))
        elif role in contracted and isinstance(item, dict):
            yield from artifact_values(item, role)
def output_path(root, value):
    path = (root / value).resolve()
    if not str(value).strip() or not path.is_relative_to(root) or not path.is_file():
        raise ValueError(f"missing output file or path outside output directory: {value}")
    return path
def audit(body, tex, books, warnings):
    from parse_citations_pro import CITE, NEEDS_EVIDENCE, group_records, library_rows, markers, normalize, split_manuscript, text_records

    scan, embedded = split_manuscript(body, tex)
    hits = markers(body, tex, scan)
    cited_lines = {hit["line"] for hit in hits if hit["kind"] != "nocite" and hit["refs"]}
    review_lines = [n for n, line in enumerate(scan.splitlines(), 1)
                    if n not in cited_lines and not line.lstrip().startswith("#") and NEEDS_EVIDENCE.search(CITE.sub("", line))]
    if review_lines:
        warnings.append(f"CITATION_COVERAGE: review evidence cues without a recognized inline citation at lines {review_lines}")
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
        try:
            rows = [{**normalize(entry), "record_id": i} for i, (entry, _) in enumerate(raw, 1)]
        except (ValueError, KeyError, RecursionError) as error:
            warnings.append(f"REFERENCE_PARSE: {label}: {error}")
            continue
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
    if re.search(r"(?i)\b(?:doi\s*:|https?://doi\.org/)\s*10\.[^\s]+[.,;。](?:\s|$)", "\n".join(text for _, text in books)):
        warnings.append("REFERENCE_PUNCTUATION: check trailing punctuation and DOI link boundaries against the target style")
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
    declared = {}
    for role, value in dict.fromkeys([*contract_artifacts(spec), *case_artifacts(case), *artifacts(result, spec)]):
        try:
            path = output_path(root, value)
            inferred = re.sub(r"_(?:path|paths|file|files)$", "", role)
            if path not in declared or inferred in MANUSCRIPT | REFERENCES:
                declared[path] = inferred
        except (ValueError, OSError, RuntimeError) as error:
            errors.append(str(error))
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
        target = safe_work(args.work_dir) / "verify_report.json"
        if (protected(target) or target.resolve().is_relative_to(args.output_dir.resolve())
                or target.is_relative_to(args.output_dir.resolve()) or target.resolve() == args.case_json.resolve()):
            raise ValueError("verification report overlaps input or output")
        try:
            counts = run(args, errors, warnings)
        except (ValueError, OSError, RuntimeError, BadZipFile, ET.ParseError, KeyError) as error:
            errors.append(str(error))
        save(target, {"status": "error" if errors else "success", "ok": not errors,
                      "errors": errors, "warnings": list(dict.fromkeys(warnings)), **counts})
    except (OSError, RuntimeError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    print(f"status={'error' if errors else 'success'}; {len(errors)} error(s), {len(warnings)} warning(s); {target}")
    return int(bool(errors))
if __name__ == "__main__":
    raise SystemExit(main())
