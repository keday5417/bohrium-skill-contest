#!/usr/bin/env python3
"""Verify saved case outputs and report scientific review prompts."""
import argparse
import json
from pathlib import Path
import re, sys
from urllib.parse import unquote

from parse_paper_pro import (
    ASSET_KEYS, CASE, CORE, CORRUPT, FIELD_MAPS, FILE_METADATA, OUT, WORK, WRAPPERS,
    contract_summary, direct_field, schema_style, write_work,
)

TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None),
         "integer": int, "number": (int, float)}
RULES = {"type", "required", "properties", "items", "minItems", "additionalProperties", "enum", "const", "allOf"}
ANNOTATIONS = {"description", "title", "$schema", "$id", "$comment", "default", "examples", "format"}
OTHER = {"$ref", "$defs", "definitions", "oneOf", "anyOf", "not", "if", "then", "else",
         "pattern", "patternProperties", "minimum", "maximum", "minLength", "maxLength",
         "maxItems", "uniqueItems", "contains", "prefixItems", "dependentRequired",
         "dependentSchemas", "minProperties", "maxProperties", "unevaluatedProperties"}
META = FILE_METADATA | {"format", "instructions", "notes", "constraints"}
ASSET_META = {"title", "name", "label", "description", "type", "format", "kind", "role", "status",
              "sha256", "mime_type", "media_type"}
PAGE = re.compile(r"(?:(?P<sid>[\w.-]+)\s+)?\bpp?\.\s*(?P<first>\d+)(?:\s*[-–—]\s*(?P<last>\d+))?", re.I)
FENCE = re.compile(r"^(`{3,}|~{3,})(.*)$")
TAG = re.compile(r"<!--\s*section:\s*([\w.-]+:s\d+)\s*-->")
MARKERS = {
    "PAPER_CARD": r"五问|论文卡片|paper card",
    "RESEARCH_QUESTION": r"研究问题|research question",
    "PRIOR_METHOD": r"已有方法|前人方法|prior (?:work|method)|existing methods?",
    "CORE_CHANGE": r"核心改动|新增机制|沿用组件|core change|what.*changed",
    "KEY_EVIDENCE": r"关键(?:证据|实验|论证)|最有说服力|(?:key|strongest) (?:evidence|experiment|argument)",
    "QUANTITATIVE_COMPARISON": r"定量(?:对照|比较)|quantitative comparison",
    "AUTHOR_LIMIT": r"\bauthor_acknowledged\b",
    "READER_LIMIT": r"\breader_observed\b",
    "HYPOTHESIS_LIMIT": r"\bunverified_hypothesis\b",
    "OPEN_QUESTIONS": r"\bopen_verification_questions\b|待核查问题|open verification questions",
    "KNOWLEDGE_POINTS": r"可检索知识点|knowledge (?:points|index)",
}

def strict_json(path):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(f"Duplicate JSON key {key!r}")
            result[key] = value
        return result
    data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=pairs)
    json.dumps(data, ensure_ascii=False, allow_nan=False).encode("utf-8")
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object")
    return data

def same_json(left, right):
    if type(left) is bool or type(right) is bool:
        return type(left) is type(right) and left == right
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(same_json(a, b) for a, b in zip(left, right))
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(same_json(left[k], right[k]) for k in left)
    return left == right

def validate(value, rule, path, error, warn, envelope=False, top_field=False):
    def fail(detail, location=path, review_only=False):
        if (envelope or top_field) and not review_only:
            error("CONTRACT_VIOLATION", detail, path=location)
        else:
            warn("CONTRACT_REVIEW", detail, path=location)
    def review(detail):
        warn("CONTRACT_REVIEW", detail, path=path)
    def names(items):
        if isinstance(items, list) and all(isinstance(key, str) for key in items):
            return set(items)
        review("Expected an array of field names")
        return set()
    if isinstance(rule, bool):
        if not rule:
            fail("Boolean schema rejects this value")
        return
    if isinstance(rule, str):
        if rule not in TYPES:
            return
        rule = {"type": rule}
    if envelope and isinstance(rule, list):
        rule = {"required": rule}
    if not isinstance(rule, dict):
        review("Inspect this declaration in the original contract")
        return

    props = rule.get("properties", {})
    if not isinstance(props, dict):
        review("properties must be an object")
        props = {}
    fields = {key: [spec] for key, spec in props.items()}
    required = names(rule.get("required", []))
    for key, spec in rule.items():
        if envelope and key in WRAPPERS:
            validate(value, spec, path, error, warn, envelope=True)
        elif envelope and key in FIELD_MAPS:
            for name in spec if isinstance(spec, dict) else names(spec):
                fields.setdefault(name, []).extend([spec[name]] if isinstance(spec, dict) else [])
                required.add(name)
        elif key not in RULES:
            if envelope and direct_field(key, spec, schema_style(rule)):
                required.add(key)
                fields.setdefault(key, []).append(spec)
            elif key in OTHER or key not in ANNOTATIONS and not (envelope and key in META):
                review(f"Review unsupported keyword {key!r}")

    if "type" in rule:
        kinds = rule["type"] if isinstance(rule["type"], list) else [rule["type"]]
        if not kinds or any(not isinstance(kind, str) or kind not in TYPES for kind in kinds):
            review("Invalid type declaration")
        elif not any(type(value) in (TYPES[k] if k == "number" else (TYPES[k],)) or
                     k == "integer" and type(value) is float and value.is_integer() for k in kinds):
            fail(f"Expected {' or '.join(kinds)}")
            return
    if "const" in rule and not same_json(value, rule["const"]):
        fail("Value differs from const")
    if "enum" in rule:
        if not isinstance(rule["enum"], list) or not rule["enum"]:
            review("enum must be a nonempty array")
        elif not any(same_json(value, option) for option in rule["enum"]):
            fail("Value is outside enum")
    if isinstance(value, dict):
        for key in sorted(required - value.keys()):
            fail("Required field is missing", f"{path}.{key}", review_only=not envelope)
        for key, item in value.items():
            where = f"{path}.{key}"
            if key in fields:
                for spec in fields[key]:
                    validate(item, spec, where, error, warn, top_field=envelope)
    if isinstance(value, list):
        minimum = rule.get("minItems", 0)
        if type(minimum) is not int or minimum < 0:
            review("minItems must be a nonnegative integer")
        elif len(value) < minimum:
            fail(f"Expected at least {minimum} items", review_only=True)
        if "items" in rule:
            for index, item in enumerate(value):
                validate(item, rule["items"], f"{path}[{index}]", error, warn)
    if "allOf" in rule:
        clauses = rule["allOf"]
        if isinstance(clauses, list) and clauses:
            for spec in clauses:
                validate(value, spec, path, error, warn, envelope, top_field)
        else:
            review("allOf must be a nonempty array")

def artifact_paths(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, list):
        for item in node:
            yield from artifact_paths(item)
    elif isinstance(node, dict):
        for key, item in node.items():
            if key.lower() not in ASSET_META:
                yield from artifact_paths(item)

def in_output(raw, parent, out, error, link=False):
    target = raw.strip().strip("<>")
    if link:
        if not target or target.startswith(("#", "//")) or re.match(r"^[\w+.-]+:", target):
            return None
        target = unquote(re.split(r"[#?]", target, 1)[0])
    try:
        declared = Path(target)
        if OUT in declared.parents:
            declared = out / declared.relative_to(OUT)
        path = (parent / declared).resolve()
        if not target or not path.is_file() or (not link and out not in path.parents):
            raise ValueError("Expected an existing link target" if link else "Expected an existing file under the output directory")
        return path
    except (ValueError, OSError, RuntimeError) as exc:
        error("ARTIFACT_UNAVAILABLE", str(exc), path=raw)
        return None

def markdown_body(text, notes, out, error):
    lines, open_fence = [], None
    for line_num, raw in enumerate(text.splitlines(), 1):
        line = re.sub(r"^(?:\s*>\s*)+|^\s*(?:[-+*]|\d+[.)])\s+(?=[`~]{3})", "", raw).lstrip()
        mark = FENCE.match(line)
        if open_fence:
            if mark and mark[1].startswith(open_fence[0]) and not mark[2].strip():
                open_fence = None
        elif mark:
            open_fence = mark[1], line_num
        else:
            lines.append(line)
            for hit in re.finditer(r"\]\(\s*(<[^>]+>|[^\s)]+)|^\[(?!\^)[^\]]+\]:\s*(<[^>]+>|\S+)", line):
                in_output(hit[1] or hit[2], notes.parent, out, error, link=True)
    if open_fence:
        error("UNCLOSED_FENCE", "Markdown code fence is unclosed", line=open_fence[1])
    return "\n".join(lines)

def section_key(title):
    title = TAG.sub("", title).rstrip().rstrip("#").strip()
    return " ".join(re.sub(r"^(?:\d+(?:\.\d+)*[.)、]?|[IVX]+\.)\s+", "", title).strip("*_").split()).casefold()

def review_notes(body, result, outline, warn):
    headings = re.findall(r"^#{1,6}\s+(.+)$", body, re.M)
    keys = [set([section_key(s)] + TAG.findall(s)) for s in headings]
    counts = {}
    for source in outline.get("sources", []):
        sid = source["source_id"]
        if type(source.get("total_pages")) is int:
            counts[sid] = source["total_pages"]
        positions, missing = [], []
        for section in source.get("sections", []):
            tag = f"{sid}:{section['id']}"
            hits = [i for i, pair in enumerate(keys) if tag in pair or section_key(section["title"]) in pair]
            if hits:
                positions.append(hits[0])
            elif not section.get("parent_id"):
                missing.append(tag)
        if missing:
            warn("SECTION_COVERAGE", "Check candidate main sections against the requested scope", sections=missing)
        if any(a >= b for a, b in zip(positions, positions[1:])):
            warn("SECTION_ORDER", "Check section order and disambiguate repeated titles", source_id=sid)
    for name, pattern in MARKERS.items():
        if not re.search(pattern, body, re.I):
            warn(f"{name}_REVIEW", "Check whether the requested notes cover this topic")
    if any(source.get("evidence") for source in outline.get("sources", [])) and not re.search(
            r"\[[^\]\n]*(?:\bTable\s*\w+|表\s*\w+|#\w+|\bL\d+)[^\]\n]*\]", body, re.I):
        warn("TABLE_EVIDENCE_REVIEW", "Check quantitative claims against the relevant source cells and notes")
    seen = set()
    def page(sid, first, last):
        if sid not in counts and len(counts) == 1:
            sid = next(iter(counts))
        key = (sid, first, last)
        if sid in counts and key not in seen and not 1 <= first <= last <= counts[sid]:
            warn("PAGE_OUT_OF_RANGE", "Check physical PDF page or range", source_id=sid,
                 first=first, last=last, total_pages=counts[sid])
        seen.add(key)
    def anchors(node, sid=None):
        if isinstance(node, dict):
            current = node.get("source_id")
            sid = current if isinstance(current, str) else sid
            first = node.get("physical_page", node.get("page", node.get("page_start")))
            last = node.get("page_end", first)
            if type(first) is int and type(last) is int:
                page(sid, first, last)
            for item in node.values():
                anchors(item, sid)
        elif isinstance(node, list):
            for item in node:
                anchors(item, sid)
        elif isinstance(node, str):
            for hit in PAGE.finditer(node):
                page(hit["sid"] or sid, int(hit["first"]), int(hit["last"] or hit["first"]))
    anchors(body)
    anchors(result)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case-json", type=Path)
    parser.add_argument("--work-dir", type=Path, default=WORK)
    parser.add_argument("--output-dir", type=Path, default=OUT)
    parser.add_argument("--notes", type=Path, help="Editable Markdown path relative to output or absolute")
    args = parser.parse_args()
    out, work = args.output_dir.resolve(), args.work_dir
    errors, warnings = [], []
    def error(code, detail, **fields):
        errors.append(dict(code=code, detail=detail, **fields))
    def warn(code, detail, **fields):
        warnings.append(dict(code=code, detail=detail, **fields))
    def load(path, record):
        try:
            return strict_json(path)
        except (OSError, ValueError, RecursionError) as exc:
            record("JSON_UNAVAILABLE", str(exc), path=str(path))
            return None

    outline = load(work / "paper_outline.json", warn) or {}
    case_path = args.case_json or (Path(outline["case_path"]) if outline.get("case_path") else CASE)
    case = load(case_path, error)
    result_path = in_output("result.json", out, out, error)
    result = load(result_path, error) if result_path else None
    if result is not None:
        if case is not None:
            original_id = case.get("case_id")
            if original_id in (None, "") or not same_json(original_id, result.get("case_id")):
                error("CASE_ID_MISMATCH", "Preserve the original case_id")
            if (contract := case.get("output_contract")) is not None:
                validate(result, contract, "$", error, warn, envelope=True)
        for field in sorted(CORE - result.keys()):
            error("RUNTIME_FIELD_MISSING", "Required Harbor result field is missing", path=field)
        if "status" in result and not (isinstance(result["status"], str) and result["status"].strip()):
            error("CONTRACT_VIOLATION", "status must be a nonempty string", path="$.status")
        if CORRUPT.search(json.dumps(result, ensure_ascii=False)):
            error("TEXT_CORRUPTION", "result.json contains U+FFFD, PUA or a CID marker")
    artifacts = [item for key, item in (result or {}).items() if key in ASSET_KEYS or isinstance(item, str) and re.fullmatch(
        r"(?:output|result|notes|structured_notes|editable|evidence|preview|report)_(?:path|file|md)", key)]
    declared = dict.fromkeys([*artifact_paths(artifacts), *contract_summary(case or {})["explicit_file_literals"]])
    paths = [in_output(raw, out, out, error) for raw in declared]
    default = out / "structured_notes.md"
    candidate = next((p for p in paths if p and p.suffix.lower() in {".md", ".markdown"}), default)
    notes = in_output(str(args.notes or (default if default.is_file() else candidate)), out, out, error)
    body = ""
    if notes:
        try:
            text = notes.read_text(encoding="utf-8-sig")
            if CORRUPT.search(text):
                error("TEXT_CORRUPTION", "Editable notes contain U+FFFD, PUA or a CID marker")
            body = markdown_body(text, notes, out, error)
        except (OSError, ValueError) as exc:
            error("ARTIFACT_UNAVAILABLE", str(exc), path=str(notes))
    try:
        review_notes(body, result or {}, outline, warn)
    except (ValueError, KeyError, TypeError, RecursionError) as exc:
        warn("QA_REVIEW", str(exc))
    report = {"status": "failure" if errors else "success", "ok": not errors, "errors": errors, "warnings": warnings}
    try:
        write_work(work / "verify_report.json", json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    except (OSError, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 1
    print(json.dumps(report, ensure_ascii=False))
    return int(bool(errors))

if __name__ == "__main__":
    sys.exit(main())
