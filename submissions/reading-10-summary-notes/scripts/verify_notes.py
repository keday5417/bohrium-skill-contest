#!/usr/bin/env python3
"""Check saved Markdown and result.json without rewriting either deliverable."""
import argparse
import json
from pathlib import Path
import re
import sys
from urllib.parse import unquote

from extract_paper_skeleton import CASE, OUT, WORK, issue, read_json, write_json

CORE = {"case_id", "status", "sources", "uncertainty", "change_records"}
TYPES = {"object": (dict,), "array": (list,), "string": (str,), "boolean": (bool,),
         "null": (type(None),), "integer": (int,), "number": (int, float)}
RULES = {"type", "properties", "required", "items", "minItems", "additionalProperties",
         "const", "enum", "allOf"}
ALIASES = {"fields", "direct_fields", "output_fields", "required_fields", "required_keys"}
SCHEMAS = {"schema", "json_schema", "result_schema"}
ANNOTATIONS = {"title", "description", "default", "examples", "$schema", "$id", "$defs",
               "definitions", "$comment", "deprecated", "readOnly", "writeOnly"}
ADVANCED = {"$ref", "oneOf", "anyOf", "not", "if", "then", "else", "pattern", "patternProperties",
            "minimum", "maximum", "minLength", "maxLength", "maxItems", "uniqueItems",
            "contains", "prefixItems", "minProperties", "maxProperties", "dependentRequired",
            "dependentSchemas", "unevaluatedProperties", "format", "nullable"}
ENVELOPE = {"format", "output_path", "result_path", "file", "files", "filename",
            "artifacts", "notes", "instructions", "constraints"}
BAD_TEXT = re.compile(r"[\ufffd\uE000-\uF8FF\U000F0000-\U000FFFFD\U00100000-\U0010FFFD]|"
                      r"\(cid\s*:\s*\d+\)", re.I)
PAGE = re.compile(
    r"(?:(?P<source>[\w.-]+)\s+)?\b(?:pp?\.|pages?\s+)\s*(?P<first>\d+)"
    r"(?:\s*[-–—到至]\s*(?P<last>\d+))?|"
    r"(?:(?P<cn_source>[\w.-]+)\s+)?第\s*(?P<cn>\d+)"
    r"(?:\s*[-–—到至]\s*(?P<cn_last>\d+))?\s*页", re.I,
)
FENCE = re.compile(r"^(`{3,}|~{3,})(.*)$")
SECTION_ID = re.compile(r"<!--\s*section:\s*([\w.-]+:s\d+)\s*-->")
MARKERS = (
    ("CARD_MISSING", r"五问|论文卡片|paper card"),
    ("CARD_QUESTION_MISSING", r"研究问题|问题是什么|research question"),
    ("CARD_PRIOR_MISSING", r"已有方法|前人方法|prior (?:method|work)|why.*insufficient"),
    ("CARD_CHANGE_MISSING", r"核心改动|作者改|新增机制|沿用组件|what.*changed|core change"),
    ("CARD_EVIDENCE_MISSING", r"关键证据|关键论证|关键实验|最有说服力|strongest (?:experiment|evidence)"),
    ("LIMIT_AUTHOR_MISSING", r"\bauthor_acknowledged\b|作者(?:承认|自述|明示)"),
    ("LIMIT_READER_MISSING", r"\breader_observed\b|读者(?:观察|发现)"),
    ("LIMIT_HYPOTHESIS_MISSING", r"\bunverified_hypothesis\b|未验证假设|尚未验证"),
    ("QUESTIONS_MISSING", r"\bopen_verification_questions\b|待核查问题|open verification questions"),
    ("KNOWLEDGE_MISSING", r"可检索知识点|知识点(?:库|清单)?|knowledge points"),
)


def same_json(left, right):
    if type(left) is bool or type(right) is bool:
        return type(left) is type(right) and left == right
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(same_json(a, b) for a, b in zip(left, right))
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(same_json(left[k], right[k]) for k in left)
    return left == right


def contract_check(value, spec, path, errors, warnings, envelope=False):
    def fail(detail, field=path):
        errors.append(issue("CONTRACT_VIOLATION", detail, path=field))

    def unsupported(detail):
        warnings.append(issue("CONTRACT_REVIEW", detail, path=path))

    def check(item, rule, where, root=False):
        contract_check(item, rule, where, errors, warnings, root)

    def names(raw):
        if isinstance(raw, list) and all(isinstance(name, str) for name in raw):
            return set(raw)
        unsupported("Expected a list of field names in the contract")
        return set()

    if isinstance(spec, bool):
        if not spec:
            fail("Boolean schema rejects this value")
        return
    if isinstance(spec, str):
        if spec not in TYPES:
            return  # Human-readable field description.
        spec = {"type": spec}
    if envelope and isinstance(spec, list):
        spec = {"required": spec}
    if not isinstance(spec, dict):
        unsupported("Inspect the original contract for this declaration")
        return

    properties = spec.get("properties", {})
    if not isinstance(properties, dict):
        unsupported("properties must be an object")
        properties = {}
    definitions = {name: [rule] for name, rule in properties.items()}
    required = names(spec.get("required", []))
    explicit_schema = "$schema" in spec or "type" in spec and not any(k in spec for k in ALIASES)
    for key, rule in spec.items():
        if envelope and key in ALIASES:
            if isinstance(rule, dict):
                for name, field in rule.items():
                    definitions.setdefault(name, []).append(field)
                required.update(rule)
            else:
                for name in names(rule):
                    definitions.setdefault(name, [])
                    required.add(name)
        elif envelope and key in SCHEMAS:
            check(value, rule, path, True)
        elif key not in RULES:
            typed = isinstance(rule, dict) or isinstance(rule, str) and rule in TYPES
            ordinary = key not in ANNOTATIONS | ADVANCED
            direct = envelope and (typed and (ordinary or key in ENVELOPE | {"title", "description"})
                                   or not explicit_schema and ordinary and key not in ENVELOPE)
            if direct:
                definitions.setdefault(key, []).append(rule)
                required.add(key)
            elif key not in ANNOTATIONS and not (envelope and key in ENVELOPE and not explicit_schema):
                unsupported(f"Review unsupported keyword {key!r} against the original contract")

    types = spec.get("type")
    if "type" in spec:
        types = types if isinstance(types, list) else [types]
        if not types or any(not isinstance(kind, str) or kind not in TYPES for kind in types):
            unsupported("Invalid type declaration")
        elif not any(type(value) in TYPES[kind] or
                     kind == "integer" and type(value) is float and value.is_integer() for kind in types):
            fail(f"Expected type {' or '.join(types)}")
            return
    if "const" in spec and not same_json(value, spec["const"]):
        fail("Value differs from const")
    if "enum" in spec:
        if not isinstance(spec["enum"], list) or not spec["enum"]:
            unsupported("enum must be a nonempty array")
        elif not any(same_json(value, item) for item in spec["enum"]):
            fail("Value is outside enum")

    if isinstance(value, dict):
        for name in sorted(required - value.keys()):
            fail("Required field is missing", f"{path}.{name}")
        for name, item in value.items():
            where = f"{path}.{name}"
            if name in definitions:
                for rule in definitions[name]:
                    check(item, rule, where)
            elif "additionalProperties" in spec:
                if spec["additionalProperties"] is False:
                    fail("Additional property is forbidden", where)
                else:
                    check(item, spec["additionalProperties"], where)
    if isinstance(value, list):
        minimum = spec.get("minItems", 0)
        if type(minimum) is not int or minimum < 0:
            unsupported("minItems must be a nonnegative integer")
        elif len(value) < minimum:
            fail(f"Expected at least {minimum} items")
        if "items" in spec:
            for index, item in enumerate(value):
                check(item, spec["items"], f"{path}[{index}]")
    if "allOf" in spec:
        clauses = spec["allOf"]
        if not isinstance(clauses, list) or not clauses:
            unsupported("allOf must be a nonempty array")
        else:
            for clause in clauses:
                check(value, clause, path)


def markdown_content(text, errors):
    content, fence = [], None
    for line_no, raw in enumerate(text.splitlines(), 1):
        line = re.sub(r"^\s*(?:>\s*)+", "", raw).lstrip()
        line = re.sub(r"^(?:[-+*]|\d+[.)])\s+(?=[`~]{3})", "", line)
        marker = FENCE.match(line)
        if fence:
            if marker and marker[1].startswith(fence[0]) and not marker[2].strip():
                fence = None
        elif marker:
            fence = (marker[1], line_no)
        else:
            content.append(line)
    if fence:
        errors.append(issue("UNCLOSED_FENCE", "Markdown code fence is unclosed", line=fence[1]))
    return content


def check_file(raw, parent, out, errors, markdown=False):
    target = raw.strip().strip("<>")
    if markdown and (not target or target.startswith(("#", "//")) or re.match(r"^[\w+.-]+:", target)):
        return
    target = unquote(re.split(r"[#?]", target, 1)[0]) if markdown else target
    try:
        absolute = (parent / target).resolve()
        if not target or out not in absolute.parents or not absolute.is_file():
            raise ValueError("Expected an existing regular file under the output directory")
    except (OSError, ValueError, RuntimeError) as exc:
        errors.append(issue("ARTIFACT_UNAVAILABLE", str(exc), path=raw))


def artifact_targets(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, list):
        for item in node:
            yield from artifact_targets(item)
    elif isinstance(node, dict):
        for key, value in node.items():
            if key.lower() not in {"title", "name", "label", "description", "format", "type",
                                   "kind", "media_type", "mime_type", "sha256", "role", "status"}:
                yield from artifact_targets(value)


def section_name(raw):
    raw = SECTION_ID.sub("", raw).strip().rstrip("#").strip()
    return " ".join(re.sub(r"^\s*(?:\d+(?:\.\d+)*[.)、]?|[IVX]+\.)\s+", "", raw)
                    .strip("*_").split()).casefold()


def review_notes(content, result, result_text, skeleton, warnings):
    headings, in_sections = [], False
    for line in content:
        header = re.match(r"^(#{1,6})\s+(.+)", line)
        if not header:
            continue
        if len(header[1]) <= 2:
            in_sections = bool(re.search(r"章节笔记|逐节(?:笔记|摘要)|section notes", header[2], re.I))
        elif in_sections:
            tag = SECTION_ID.search(header[2])
            headings.append(tag[1] if tag else section_name(header[2]))
    for paper in skeleton.get("papers", []):
        positions, missing = [], []
        source = paper["source_id"]
        for section in paper["sections"]:
            key = f"{source}:{section['id']}"
            title = section_name(section["title"])
            match = [i for i, name in enumerate(headings) if name in (title, key)]
            if match:
                positions.append(match[0])
            else:
                missing.append(key)
        if missing:
            warnings.append(issue("SECTION_COVERAGE", "Check omissions against the task scope",
                                  source_id=source, sections=missing))
        if any(first >= second for first, second in zip(positions, positions[1:])):
            warnings.append(issue("SECTION_ORDER", "Check paper order or add section IDs for repeated headings",
                                  source_id=source))

    body = "\n".join(content)
    for code, pattern in MARKERS:
        if not re.search(pattern, body, re.I):
            warnings.append(issue(code, "Verify that the corresponding note content is covered"))
    counts = {s["source_id"]: s["page_count"] for s in skeleton.get("sources", []) if "page_count" in s}
    source_ids = {s["source_id"] for s in skeleton.get("sources", [])}
    seen = set()
    def check_page(source, first, last):
        if source not in source_ids and len(counts) == 1:
            source = next(iter(counts))
        if source not in counts:
            return
        key = source, first, last
        if key not in seen and not 1 <= first <= last <= counts[source]:
            warnings.append(issue("PAGE_OUT_OF_RANGE", "Check the physical PDF page or page range",
                                  source_id=source, first=first, last=last, page_count=counts[source]))
        seen.add(key)

    for hit in PAGE.finditer(body + "\n" + result_text):
        first = int(hit["first"] or hit["cn"])
        check_page(hit["source"] or hit["cn_source"], first, int(hit["last"] or hit["cn_last"] or first))

    def structured_pages(node, source=None):
        if isinstance(node, dict):
            if isinstance(node.get("source_id"), str):
                source = node["source_id"]
            first = node.get("physical_page", node.get("page", node.get("page_start")))
            last = node.get("page_end", first)
            if type(first) is int and type(last) is int:
                check_page(source, first, last)
            for item in node.values():
                structured_pages(item, source)
        elif isinstance(node, list):
            for item in node:
                structured_pages(item, source)

    structured_pages(result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case-json", type=Path)
    parser.add_argument("--work-dir", type=Path, default=WORK)
    parser.add_argument("--out-dir", type=Path, default=OUT)
    parser.add_argument("--notes", type=Path, help="Editable Markdown path, relative to --out-dir or absolute")
    args = parser.parse_args()
    errors, warnings = [], []
    out = args.out_dir.resolve()

    def load(path, findings):
        try:
            data = read_json(path)
            if not isinstance(data, dict):
                raise ValueError("Expected a JSON object")
            return data
        except (OSError, ValueError, RecursionError) as exc:
            findings.append(issue("JSON_UNAVAILABLE", str(exc), path=str(path)))
            return {}

    skeleton = load(args.work_dir / "paper_skeleton.json", warnings)
    case_path = args.case_json or (Path(skeleton["case_path"]) if skeleton.get("case_path") else CASE)
    standalone = bool(skeleton) and skeleton.get("case_path") is None and not args.case_json
    case = skeleton if standalone else load(case_path, errors)
    result = load(out / "result.json", errors)
    if "case_id" not in case or case["case_id"] in (None, "") or "case_id" not in result or not same_json(
            result.get("case_id"), case.get("case_id")):
        errors.append(issue("CASE_ID_MISMATCH", "result.json must preserve the original case_id"))
    for field in sorted(CORE - result.keys()):
        errors.append(issue("RUNTIME_FIELD_MISSING", "Required runtime field is missing", path=field))
    if "status" in result and (not isinstance(result["status"], str) or not result["status"].strip()):
        errors.append(issue("RUNTIME_STATUS_INVALID", "status must be a nonempty string"))
    if not standalone:
        if "output_contract" not in case:
            warnings.append(issue("CONTRACT_REVIEW", "No output_contract found in the case; review task.md"))
        else:
            contract_check(result, case["output_contract"], "$", errors, warnings, envelope=True)

    # Decoding the JSON first also exposes escaped forms of corrupted characters.
    result_text = json.dumps(result, ensure_ascii=False)
    if BAD_TEXT.search(result_text):
        errors.append(issue("TEXT_CORRUPTION", "result.json contains U+FFFD, PUA or a CID marker"))
    for key, value in result.items():
        if key in {"artifacts", "output_files", "deliverables", "artifact_paths"}:
            for target in artifact_targets(value):
                check_file(target, out, out, errors)
        elif isinstance(value, str) and re.fullmatch(
                r"(?:output|result|notes|structured_notes|editable|evidence|preview|report)_(?:path|file|md)", key):
            check_file(value, out, out, errors)

    notes = out / (args.notes or "structured_notes.md")
    content = []
    try:
        resolved_notes = notes.resolve()
        if out not in resolved_notes.parents or resolved_notes == (out / "result.json").resolve():
            raise ValueError("Editable notes require a separate file under the output directory")
        text = notes.read_text(encoding="utf-8-sig")
        if BAD_TEXT.search(text):
            errors.append(issue("TEXT_CORRUPTION", "Editable notes contain U+FFFD, PUA or a CID marker"))
        if not text.strip():
            warnings.append(issue("NOTES_EMPTY", "Fill the editable notes or explain the missing evidence"))
        content = markdown_content(text, errors)
        for line in content:
            for link in re.finditer(r"\]\(\s*(<[^>]+>|[^\s)]+)|^\[(?!\^)[^\]]+\]:\s*(<[^>]+>|\S+)", line):
                check_file(link[1] or link[2], notes.parent, out, errors, markdown=True)
    except (OSError, ValueError, RuntimeError) as exc:
        errors.append(issue("NOTES_UNAVAILABLE", str(exc), path=str(notes)))

    try:
        review_notes(content, result, result_text, skeleton, warnings)
    except (KeyError, TypeError, ValueError, RecursionError) as exc:
        warnings.append(issue("QA_REVIEW", f"Review evidence locations and the paper index manually: {exc}"))
    report = {"ok": not errors, "errors": errors, "warnings": warnings}
    try:
        write_json(args.work_dir / "verify_report.json", report)
    except OSError as exc:
        print(f"Could not write verify_report.json: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False))
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main())
