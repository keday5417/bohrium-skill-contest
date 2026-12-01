#!/usr/bin/env python3
"""Apply the structural W08 gate and report advisory manuscript findings."""

import argparse
import json
from pathlib import Path
import re
import sys

from inspect_sources import atomic_json, citation_mentions, read_json

ENVELOPE = {"case_id", "status", "sources", "uncertainty", "change_records", "output_contract"}
TYPES = {"object": (dict,), "array": (list,), "string": (str,), "integer": (int,),
         "number": (int, float), "boolean": (bool,), "null": (type(None),)}
WRAPPERS = ("direct_fields", "fields", "required_fields", "output_fields")
SCHEMA_WRAPPERS = ("schema", "json_schema", "result_schema")
ANNOTATIONS = {"$schema", "$id", "$comment", "title", "description", "default",
               "examples", "format", "notes"}
RULES = {"type", "properties", "required", "allOf", "items", "minItems", "maxItems",
         "minLength", "additionalProperties", "const", "enum"}
TEXT = {".md", ".markdown", ".txt", ".tex", ".bib", ".csv", ".tsv", ".json", ".jsonl",
        ".yaml", ".yml", ".html", ".xml", ".rst", ".qmd", ".svg"}
ARTIFACTS = {"artifact", "artifacts", "artifact_paths", "files", "output_files",
             "deliverables", "outputs", "path", "file", "filename", "manuscript",
             "draft", "preview", "evidence_table", "comparison_matrix", "bibliography"}
ARTIFACT_RECORD_KEYS = {"path", "file", "filename", "filepath", "relative_path",
                        "file_path", "output_path", "artifact_path"}
FILE_COLLECTIONS = {"artifacts", "artifact_paths", "files", "output_files", "deliverables", "outputs"}
ARTIFACT_SUFFIXES = TEXT | {".pdf", ".docx", ".odt", ".pptx", ".xlsx", ".png", ".jpg", ".jpeg",
                            ".zip"}
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
PANDOC_GROUP = re.compile(r"\[[^\]\n]*?@[^\]\n]+\]")
PANDOC_KEY = re.compile(r"@([\w][\w:./-]*)")
SECTIONS = {
    "background": r"引言|研究背景|问题背景|背景|\bintroduction\b|\bbackground\b",
    "related_work": r"相关工作|文献综述|技术路线|related work|prior work|literature review",
    "gap": r"研究空白|尚未|剩余困难|仍(?:需|缺|待|难)|remaining (?:gap|challenge)|research gap|unaddressed|remains?\b",
    "contributions": r"贡献|本文(?:提出|实现|构建|开展)|contribution|we (?:propose|develop|evaluate)",
    "comparison_matrix": r"矩阵|对比表|覆盖[对比比较]+表|comparison (?:matrix|table)|coverage matrix",
    "contribution_evidence": r"贡献.{0,12}(?:证据|对照)|contribution.{0,18}evidence|evidence.{0,18}contribution",
    "uncertainty": r"人工确认|待核|待验|未报告|材料缺口|待确认|needs? verification|"
                   r"not reported|to verify|unverified|uncertaint|limitations",
}
FILLER = re.compile(r"近年来.{0,35}(?:广泛|高度)关注|受到了越来越多的关注|"
                    r"in recent years.{0,70}(?:considerable|significant|widespread) attention", re.I)


def json_equal(left, right):
    """JSON equality with booleans distinct from numbers, including inside containers."""
    if type(left) in (int, float) and type(right) in (int, float):
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(json_equal(left[k], right[k]) for k in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(json_equal(a, b) for a, b in zip(left, right))
    return left == right


def direct_fields(spec):
    """Read the Harbor field-map/field-list dialect without filtering literal field names."""
    if isinstance(spec, dict):
        return [(key, rule, not (isinstance(rule, dict) and rule.get("required") is False))
                for key, rule in spec.items()]
    fields = []
    if isinstance(spec, list):
        for row in spec:
            if isinstance(row, str):
                fields.append((row, {}, True))
            elif isinstance(row, dict):
                key = row.get("name", row.get("field", row.get("key")))
                if isinstance(key, str):
                    rule = row.get("schema", {k: v for k, v in row.items()
                                              if k not in {"name", "field", "key", "required"}})
                    fields.append((key, rule, row.get("required") is not False))
                else:
                    fields.extend(direct_fields(row))
    return fields


def object_rules(spec, schema):
    properties = spec.get("properties", {})
    required = spec.get("required", [])
    required = [key for key in required if isinstance(key, str)] if isinstance(required, list) else []
    fields = [(key, rule, key in required) for key, rule in properties.items()] if isinstance(properties, dict) else []
    names = {key for key, _, _ in fields}
    fields.extend((key, {}, True) for key in required if key not in names)
    for wrapper in WRAPPERS:
        fields.extend(direct_fields(spec.get(wrapper)))
    if not schema:
        reserved = RULES | set(WRAPPERS) | set(SCHEMA_WRAPPERS)
        fields.extend(direct_fields({k: v for k, v in spec.items()
                                     if k not in reserved and not k.startswith("$")}))
    else:
        # In a hybrid contract a schema object under title/format declares a field.
        fields.extend(direct_fields({key: spec[key] for key in ("title", "format")
                                     if isinstance(spec.get(key), dict) and RULES & spec[key].keys()}))
    return fields


def declared_names(spec, schema=False):
    if isinstance(spec, list):
        return {key for key, _, _ in direct_fields(spec)}
    if not isinstance(spec, dict):
        return set()
    names = {key for key, _, _ in object_rules(spec, schema)}
    for wrapper in SCHEMA_WRAPPERS:
        names.update(declared_names(spec.get(wrapper), True))
    if isinstance(spec.get("allOf"), list):
        for rule in spec["allOf"]:
            names.update(declared_names(rule, True))
    return names


def validate(value, spec, add, warn, where="$", schema=True):
    if spec is False:
        add("CONTRACT", where, "Value rejected by false schema")
    if isinstance(spec, str) and spec in TYPES:
        spec = {"type": spec}
    if isinstance(spec, list) and not schema:
        spec = {"direct_fields": spec}
    if not isinstance(spec, dict):
        return
    if schema:
        unknown = spec.keys() - RULES - ANNOTATIONS - set(WRAPPERS) - set(SCHEMA_WRAPPERS)
        # A boolean 'required' is Harbor field-map metadata.
        if unknown:
            warn("CONTRACT_REVIEW", where, "Review unsupported keywords: " + ", ".join(sorted(unknown)))
    kind = spec.get("type")
    kinds = [kind] if isinstance(kind, str) else kind
    if kinds is not None:
        if not isinstance(kinds, list) or not kinds or any(not isinstance(k, str) or k not in TYPES for k in kinds):
            warn("CONTRACT_REVIEW", where, "Unrecognized type declaration")
        elif not any(type(value) in TYPES[k] for k in kinds):
            add("CONTRACT_TYPE", where, f"Expected type {kind!r}")
    if "const" in spec and not json_equal(value, spec["const"]):
        add("CONTRACT_CONST", where, f"Expected const {spec['const']!r}")
    if isinstance(spec.get("enum"), list) and not any(json_equal(value, item) for item in spec["enum"]):
        add("CONTRACT_ENUM", where, "Value is outside the declared enum")
    for keyword, data_type in (("minItems", list), ("maxItems", list), ("minLength", str)):
        limit = spec.get(keyword)
        if type(limit) is int and isinstance(value, data_type):
            if (len(value) > limit if keyword == "maxItems" else len(value) < limit):
                add("CONTRACT_" + keyword.upper(), where, f"{keyword} {limit}, got {len(value)}")
        elif keyword == "minItems" and type(limit) is int and not isinstance(value, list):
            add("CONTRACT_MINITEMS", where, "Expected an array to satisfy minItems")
    if isinstance(value, list) and isinstance(spec.get("items"), (dict, bool)):
        for number, item in enumerate(value):
            validate(item, spec["items"], add, warn, f"{where}[{number}]")
    if isinstance(value, dict):
        fields = object_rules(spec, schema)
        for key, rule, required in fields:
            child = f"{where}.{key}"
            if key in value:
                validate(value[key], rule, add, warn, child)
            elif required:
                add("CONTRACT_REQUIRED", child, "Missing output_contract field")
        if spec.get("additionalProperties") is False:
            allowed = {key for key, _, _ in fields}
            for key in sorted(value.keys() - allowed):
                add("CONTRACT_EXTRA", f"{where}.{key}", "Field prohibited by additionalProperties: false")
    if isinstance(spec.get("allOf"), list):
        for rule in spec["allOf"]:
            validate(value, rule, add, warn, where)
    for wrapper in SCHEMA_WRAPPERS:
        if wrapper in spec:
            validate(value, spec[wrapper], add, warn, where)


def check_contract(case, result, add, warn):
    case_id = result.get("case_id")
    if not (type(case_id) is int or isinstance(case_id, str) and case_id.strip()):
        add("CASE_ID", "$.case_id", "Missing or invalid case identifier")
    elif not json_equal(case_id, case.get("case_id")):
        add("CASE_ID", "$.case_id", "Identifier differs from case.json")
    for field in sorted((ENVELOPE - {"case_id", "output_contract"}) - result.keys()):
        add("CONTRACT_REQUIRED", f"$.{field}", "Missing Harbor runtime field")
    if "status" in result and not (isinstance(result["status"], str) and result["status"].strip()):
        add("CONTRACT_TYPE", "$.status", "Harbor status requires a nonempty string")
    spec = case.get("output_contract", {})
    # The platform envelope is mandatory even when the payload schema is closed.
    # An explicitly declared envelope field still participates in schema validation.
    schema = bool(isinstance(spec, dict) and (RULES & spec.keys() or set(SCHEMA_WRAPPERS) & spec.keys()))
    names = declared_names(spec, schema)
    if "output_contract" in result and "output_contract" not in names and not json_equal(result["output_contract"], spec):
        add("CONTRACT", "$.output_contract", "Contract snapshot differs from case.json")
    envelope_only = ENVELOPE - names
    payload = {k: v for k, v in result.items() if k not in envelope_only}
    validate(payload, spec, add, warn, schema=schema)


def looks_like_path(value):
    return (isinstance(value, str) and 0 < len(value) <= 1024 and not re.search(r"[\r\n\0]", value)
            and "://" not in value and Path(value).suffix.lower() in ARTIFACT_SUFFIXES)


def artifact_paths(value, declared=False, file_collection=False):
    if isinstance(value, dict):
        exact = next((value[k] for k in ("path", "output_path", "artifact_path", "filepath",
                                        "file_path", "relative_path", "file", "filename")
                      if isinstance(value.get(k), str) and value[k].strip()), None) if declared else None
        if exact is not None:
            yield exact
        for key, item in value.items():
            if key in ENVELOPE or (exact is not None and key in ARTIFACT_RECORD_KEYS | {"name", "label"}):
                continue
            if declared and key in {"name", "label", "description", "format", "type", "mime_type", "role"}:
                continue
            is_file = key in ARTIFACTS or key.endswith(("_file", "_files", "_path", "_paths"))
            if (key in ARTIFACT_RECORD_KEYS or key.endswith(("_path", "_file"))) and isinstance(item, str) and item.strip():
                yield item
            elif declared or is_file:
                yield from artifact_paths(item, True, key in FILE_COLLECTIONS or file_collection and exact is None)
            elif key in {"result", "payload", "main_result", "deliverable"}:
                yield from artifact_paths(item)
    elif isinstance(value, list) and declared:
        for item in value:
            yield from artifact_paths(item, True, file_collection)
    elif declared and (looks_like_path(value) or file_collection and isinstance(value, str) and value.strip()):
        yield value


def fence_lines(text):
    opened = None
    for number, line in enumerate(text.splitlines(), 1):
        # Fences may be inside a Markdown blockquote or a list.
        line = re.sub(r"^(?: {0,3}> ?)+", "", line)
        prefix = re.match(r"^ {0,3}(?:[-+*]|\d+[.)]) +(?=[`~])", line) if opened is None else None
        indent = prefix.end() if prefix else 0
        if opened:
            indent = opened[2]
        if indent and (prefix or line.startswith(" " * indent)):
            line = line[indent:]
        match = FENCE.match(line)
        if not match:
            continue
        marker, tail = match.groups()
        if opened is None and (marker[0] == "~" or "`" not in tail):
            opened = (marker, number, indent)
        elif opened and marker[0] == opened[0][0] and len(marker) >= len(opened[0]) and not tail.strip():
            opened = None
    return opened[1] if opened else None


def check_text(text, where, markdown, add):
    if "\ufffd" in text:
        add("REPLACEMENT_CHAR", where, "Contains U+FFFD")
    if markdown:
        line = fence_lines(text)
        if line is not None:
            add("UNCLOSED_FENCE", where, f"Markdown fence opened on line {line} is unclosed")


def read_artifacts(result, root, manuscript, add):
    declared = set(artifact_paths(result))
    explicit_manuscript = None
    if manuscript is not None:
        declared.add(str(manuscript))
        explicit_manuscript = root / manuscript
    for name in ("intro_related.md", "intro_related.tex"):
        if (root / name).is_file():
            declared.add(name)
    texts, checked = {}, set()
    for raw in sorted(declared):
        where = f"artifact:{raw}"
        try:
            path = (root / raw).resolve()
            if not path.is_relative_to(root) or not path.is_file():
                add("ARTIFACT_UNAVAILABLE", where, "Expected an existing file under output-dir")
                continue
            if path in checked or path.name == "result.json" and path.parent == root:
                continue
            checked.add(path)
            suffix = path.suffix.lower()
            if suffix in TEXT or path == explicit_manuscript:
                text = path.read_text(encoding="utf-8-sig")
                if suffix == ".json":
                    text = json.dumps(read_json(path), ensure_ascii=False)
                check_text(text, where, suffix in {".md", ".markdown", ".qmd"}, add)
                texts[path] = text
        except UnicodeError:
            add("ARTIFACT_ENCODING", where, "Output text is not valid UTF-8")
        except (OSError, ValueError, RuntimeError) as error:
            add("ARTIFACT_UNAVAILABLE", where, str(error))
    return texts, len(checked)


def manuscript_warnings(text, audit, index_path, case_id, result, warn):
    if not text.strip():
        warn("NO_MANUSCRIPT", "$", "No editable draft available for advisory checks")
        return 0
    citations = {value for line in text.splitlines() for style, value in citation_mentions(line) if style == "key"}
    citations.update(key for group in PANDOC_GROUP.findall(text) for key in PANDOC_KEY.findall(group))
    try:
        index = read_json(index_path)
        if not isinstance(index, dict) or not json_equal(index.get("case_id"), case_id):
            raise ValueError("Source index is stale or malformed")
        known = {row["key"] for source in index.get("sources", [])
                 for row in source.get("bibliography_candidates", [])
                 if isinstance(row.get("key"), str)}
        for key in sorted(citations - known):
            warn("UNKNOWN_CITATION_KEY", "manuscript", f"{key!r} has no metadata candidate in source_index.json")
    except (OSError, ValueError, TypeError, AttributeError) as error:
        warn("SOURCE_INDEX_UNAVAILABLE", str(index_path), str(error))
    for element, pattern in SECTIONS.items():
        region = text if element in {"background", "related_work", "gap", "contributions"} else audit
        if element == "uncertainty" and result.get("uncertainty"):
            continue
        present = re.search(pattern, region, re.I)
        if element == "comparison_matrix":
            rows = re.findall(r"(?m)^\s*\|[^\n]+\|\s*$", region)
            table = len(rows) >= 3 or re.search(r"\\begin\{(?:tabular\*?|tabularx|longtable)\}", region)
            present = result.get("comparison_matrix") or present and table
        if not present:
            warn("REVIEW_" + element.upper(), "manuscript", f"Review coverage of {element}")
    if FILLER.search(text):
        warn("GENERIC_BACKGROUND", "manuscript", "Replace generic opening with a concrete constraint")
    return len(citations)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case-json", type=Path, default=Path("/input/case.json"))
    parser.add_argument("--work-dir", type=Path, default=Path("/app/work"))
    parser.add_argument("--output-dir", type=Path, default=Path("/app/output"))
    parser.add_argument("--manuscript", type=Path)
    args = parser.parse_args()
    root = args.output_dir.resolve()
    report = {"case_id": None, "errors": [], "warnings": [], "files_checked": 0, "citation_keys": 0}

    def record(bucket, code, where, detail):
        issue = {"code": code, "location": where, "detail": detail}
        if issue not in report[bucket]:
            report[bucket].append(issue)

    def add(*issue):
        record("errors", *issue)

    def warn(*issue):
        record("warnings", *issue)

    try:
        case, result = read_json(args.case_json), read_json(root / "result.json")
        if not isinstance(case, dict) or not isinstance(result, dict):
            raise ValueError("case.json and result.json must both contain objects")
    except (OSError, ValueError) as error:
        add("JSON_INPUT", "$", str(error))
    else:
        report["case_id"] = result.get("case_id")
        check_text(json.dumps(result, ensure_ascii=False), "result.json", False, add)
        check_contract(case, result, add, warn)
        texts, report["files_checked"] = read_artifacts(result, root, args.manuscript, add)
        draft_parts = [body for path, body in texts.items() if path.suffix.lower() in {".md", ".tex", ".txt", ".markdown", ".qmd"}]
        inline = [result[k] for k in ("manuscript", "draft", "intro_related")
                  if isinstance(result.get(k), str) and not looks_like_path(result[k])]
        for body in inline:
            check_text(body, "inline manuscript", True, add)
        if args.manuscript is not None:
            draft_parts = [texts.get((root / args.manuscript).resolve(), "")]
        text = "\n".join(draft_parts + inline)
        audit = "\n".join(dict.fromkeys([text, *texts.values()]))
        report["citation_keys"] = manuscript_warnings(text, audit, args.work_dir / "source_index.json",
                                                       case.get("case_id"), result, warn)

    report["passed"] = not report["errors"]
    try:
        atomic_json(args.work_dir / "verify_report.json", report)
    except OSError as error:
        print(f"Cannot write verify_report.json: {error}", file=sys.stderr)
        return 2
    print(f"{'PASS' if report['passed'] else 'FAIL'} | {len(report['errors'])} error(s), "
          f"{len(report['warnings'])} warning(s) | {args.work_dir / 'verify_report.json'}")
    for issue in (report["errors"] + report["warnings"])[:20]:
        print(f"  {issue['code']} {issue['location']} — {issue['detail']}")
    return int(not report["passed"])


if __name__ == "__main__":
    sys.exit(main())
