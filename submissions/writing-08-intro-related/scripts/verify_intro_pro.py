#!/usr/bin/env python3
"""Check output integrity and give advisory W08 writing feedback."""

import argparse
import json
from pathlib import Path
import re

from extract_lit_pro import atomic_json, bibliography, citation_mentions, garbled, read_json, work_path

RUNTIME = ("case_id", "status", "sources", "uncertainty", "change_records")
TYPES = {"object": (dict,), "array": (list,), "string": (str,), "integer": (int,),
         "number": (int, float), "boolean": (bool,), "null": (type(None),)}
SCHEMA_KEYS = {"properties", "required", "type", "const", "enum", "additionalProperties",
               "$schema", "$defs", "allOf", "oneOf", "anyOf", "$ref", "items"}
SCHEMA_WRAPPERS = ("schema", "json_schema", "result_schema")
FIELD_WRAPPERS = ("direct_fields", "fields", "required_fields", "output_fields")
FILE_LISTS = {"artifacts", "artifact_paths", "files", "output_files", "required_files"}
PATH_KEYS = {"path", "file", "filename", "filepath", "relative_path", "file_path", "output_path", "artifact_path"}
DRAFT_KEYS = {"manuscript", "draft", "intro_related", "manuscript_text", "draft_text", "latex", "markdown"}
DRAFT_PATHS = {"manuscript_path", "manuscript_file", "draft_path", "draft_file", "preview_path", "preview_file"}
MARKDOWN = {".md", ".markdown", ".qmd"}
DRAFT_TEXT = MARKDOWN | {".txt", ".tex"}
TEXT = DRAFT_TEXT | {".bib", ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml", ".html", ".xml", ".svg", ".rst", ".log"}
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
ENV = re.compile(r"(?<!\\)(?:\\\\)*\\(begin|end)\s*\{([a-zA-Z0-9*@_.:-]+)\}")
LITERAL_ENV = {"verbatim", "verbatim*", "Verbatim", "lstlisting", "minted", "comment"}
SIGNALS = {
    "BACKGROUND": r"引言|背景|\b(?:introduction|background)\b",
    "RELATED_WORK": r"相关工作|文献综述|related work|prior work|literature review",
    "GAP": r"研究空白|尚未|剩余困难|仍[缺需待难]|research gap|unaddressed|remains?\b",
    "CONTRIBUTIONS": r"贡献|本文(?:提出|实现|构建)|contribution|we (?:propose|develop|evaluate)",
    "GAP_CHAIN": r"(?:来源|证据|source|citation).{0,100}(?:能力|capabilit).{0,100}(?:剩余|remain).{0,100}(?:收益|benefit)",
    "CONTRIBUTION_EVIDENCE": r"贡献.{0,12}(?:证据|对照)|contribution.{0,18}evidence|evidence.{0,18}contribution",
    "HUMAN_REVIEW": r"人工确认|待核|待验|未报告|材料缺口|待确认|needs? verification|not reported|unverified|limitations",
}
FILLER = r"近年来.{0,35}(?:广泛|高度)关注|in recent years.{0,70}(?:considerable|significant|widespread) attention"


def json_equal(left, right):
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
    if isinstance(spec, dict):
        for key, rule in spec.items():
            yield key, rule, not (isinstance(rule, dict) and rule.get("required") is False)
    elif isinstance(spec, list):
        for row in spec:
            if isinstance(row, str):
                yield row, {}, True
            elif isinstance(row, dict):
                name = next((row[k] for k in ("name", "field", "key") if isinstance(row.get(k), str)), None)
                if name is None:
                    yield from direct_fields(row)
                else:
                    yield name, row.get("schema", row), row.get("required") is not False


def field_rules(spec):
    if not isinstance(spec, dict):
        yield from direct_fields(spec)
        return
    properties = spec.get("properties")
    properties = properties if isinstance(properties, dict) else {}
    required = spec.get("required")
    required = {key for key in required if isinstance(key, str)} if isinstance(required, list) else set()
    yield from ((key, rule, key in required) for key, rule in properties.items())
    yield from ((key, {}, True) for key in sorted(required - properties.keys()))
    for key in FIELD_WRAPPERS:
        yield from direct_fields(spec.get(key))
    for key in SCHEMA_WRAPPERS:
        if key in spec:
            yield from field_rules(spec[key])
    for branch in spec["allOf"] if isinstance(spec.get("allOf"), list) else ():
        yield from field_rules(branch)
    metadata = {key for key in ("description", "notes") if not isinstance(spec.get(key), dict)}
    schema = any(key in spec and (key != "type" or spec[key] == "object") for key in SCHEMA_KEYS)
    if not schema:
        reserved = set(SCHEMA_WRAPPERS + FIELD_WRAPPERS) | metadata | FILE_LISTS
        yield from direct_fields({key: rule for key, rule in spec.items() if key not in reserved})


def check_rule(value, rule, at, issue, warn):
    if rule is False:
        issue("CONTRACT_VALUE", at, "Value rejected by an explicit false schema")
    if isinstance(rule, str) and rule in TYPES:
        rule = {"type": rule}
    if not isinstance(rule, dict):
        return
    kinds = rule.get("type")
    kinds = [kinds] if isinstance(kinds, str) else kinds
    if isinstance(kinds, list) and kinds and all(isinstance(k, str) and k in TYPES for k in kinds):
        allowed = tuple(dt for k in kinds for dt in TYPES[k])
        if type(value) not in allowed and not ("integer" in kinds and type(value) is float and value.is_integer()):
            issue("CONTRACT_TYPE", at, f"Expected {kinds!r}")
    if "const" in rule and not json_equal(value, rule["const"]):
        issue("CONTRACT_CONST", at, f"Expected {rule['const']!r}")
    if isinstance(rule.get("enum"), list) and not any(json_equal(value, option) for option in rule["enum"]):
        issue("CONTRACT_ENUM", at, "Value is outside the declared enum")
    if isinstance(value, list) and isinstance(rule.get("items"), (dict, bool)):
        for number, item in enumerate(value):
            check_rule(item, rule["items"], f"{at}[{number}]", warn, warn)
    if isinstance(value, dict) and any(k in rule for k in SCHEMA_KEYS | set(FIELD_WRAPPERS)):
        check_fields(value, rule, warn, warn, at)
    for branch in rule["allOf"] if isinstance(rule.get("allOf"), list) else ():
        check_rule(value, branch, at, issue, warn)
    if isinstance(value, (list, str)):
        minimum = rule.get("minItems" if isinstance(value, list) else "minLength")
        if type(minimum) is int and len(value) < minimum:
            warn("CONTRACT_REVIEW", at, f"Review declared minimum length {minimum}")


def check_fields(value, spec, issue, warn, at="$"):
    for key, rule, required in field_rules(spec):
        location = f"{at}.{key}"
        if key in value:
            check_rule(value[key], rule, location, issue, warn)
        elif required:
            issue("CONTRACT_REQUIRED", location, "Missing field declared by output_contract")


def file_refs(value):
    if isinstance(value, str) and value.strip():
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from file_refs(item)
    elif isinstance(value, dict):
        for key in PATH_KEYS | FILE_LISTS:
            if key in value:
                yield from file_refs(value[key])


def declared_files(result, spec):
    for key, value in result.items():
        if key in FILE_LISTS | DRAFT_PATHS | {"artifact"} or (
            key in DRAFT_KEYS and (isinstance(value, dict) or draft_path(value))
        ):
            yield from file_refs(value)
    for key, rule, _ in field_rules(spec):
        if isinstance(rule, dict) and rule.get("format") in ("file", "file-path", "path"):
            yield from file_refs(result.get(key))
    yield from file_refs(spec.get("required_files") if isinstance(spec, dict) else None)


def draft_path(value):
    return (isinstance(value, str) and len(value) < 1024 and not re.search(r"\s|://", value)
            and Path(value).suffix.lower() in DRAFT_TEXT)


def markdown_body(body, hard, at):
    kept, opened = [], None
    for number, raw in enumerate(body.splitlines(), 1):
        line = re.sub(r"^(?: {0,3}> ?)+", "", raw)
        prefix = re.match(r"^ {0,3}(?:[-+*]|\d+[.)]) +(?=[`~])", line) if opened is None else None
        indent = prefix.end() if prefix else (opened[2] if opened else 0)
        if prefix or indent and line.startswith(" " * indent):
            line = line[indent:]
        match = FENCE.match(line)
        if match:
            marker, tail = match.groups()
            if opened is None and (marker[0] == "~" or "`" not in tail):
                opened = (marker, number, indent)
                continue
            if opened and marker[0] == opened[0][0] and len(marker) >= len(opened[0]) and not tail.strip():
                opened = None
                continue
        if opened is None:
            kept.append(re.sub(r"(`+).*?\1(?!`)", "", line))
    if opened:
        hard("UNCLOSED_FENCE", at, f"Fence opened on line {opened[1]}")
    return "\n".join(kept)


def latex_structure(body, hard, at):
    stack = []
    for number, line in enumerate(body.splitlines(), 1):
        line = re.sub(r"\\verb\*?([^ \t]).*?\1", "", line)
        line = re.split(r"(?<!\\)(?:\\\\)*%", line, maxsplit=1)[0]
        for cmd, name in ENV.findall(line):
            if stack and stack[-1][0] in LITERAL_ENV and (cmd, name) != ("end", stack[-1][0]):
                continue
            if cmd == "begin":
                stack.append((name, number))
            elif not stack or stack.pop()[0] != name:
                hard("LATEX_ENV", at, f"Mispaired environment {name!r} at line {number}")
                return
    if stack:
        name, number = stack[-1]
        hard("LATEX_ENV", at, f"Environment {name!r} opened on line {number}")


def checked_text(body, at, suffix, hard):
    if (match := garbled(body)):
        hard("TEXT_CORRUPTION", at, f"Replacement/private-use/CID marker at offset {match.start()}")
    if suffix in MARKDOWN:
        body = markdown_body(body, hard, at)
    if suffix in MARKDOWN | {".tex"}:
        latex_structure(body, hard, at)
    return body


def artifacts(root, names, manuscript, hard):
    texts, checked = {}, set()
    for name in sorted(names):
        try:
            path = Path(name)
            if path.is_relative_to("/app/output"):
                path = path.relative_to("/app/output")
            path = (root / path).resolve()
            if not path.is_relative_to(root) or not path.is_file():
                raise ValueError("Expected an existing file under output-dir")
            suffix = path.suffix.lower()
            if path not in checked and (suffix in TEXT or name == manuscript):
                body = path.read_text(encoding="utf-8-sig")
                if suffix == ".json":
                    body = json.dumps(read_json(path), ensure_ascii=False)
                texts[path] = checked_text(body, name, suffix, hard)
            checked.add(path)
        except (OSError, ValueError, RuntimeError) as error:
            hard("ARTIFACT_UNAVAILABLE", name, str(error))
    return texts, len(checked)


def advisory(text, audit, texts, result, index_path, warn):
    if not text.strip():
        warn("NO_MANUSCRIPT", "$", "Supply --manuscript or review the draft manually")
        return 0
    keys = {key for style, key in citation_mentions(text) if style == "key"}
    if keys:
        try:
            index = read_json(index_path)
            if not json_equal(index["case_id"], result["case_id"]):
                raise ValueError("Source index belongs to a different case")
            known = {rec.get("key") for src in index["sources"] for rec in src.get("bibliography_candidates", [])}
            known.update(rec["key"] for path, body in texts.items() if path.suffix == ".bib" for rec in bibliography(body))
            known.update(re.findall(r"\\bibitem(?:\[[^\]]*\])?\s*\{([^{}]+)\}", text))
            for key in sorted(keys - known):
                warn("UNKNOWN_CITATION_KEY", "manuscript", f"Review metadata for {key!r}")
        except (OSError, ValueError, KeyError, AttributeError, TypeError) as error:
            warn("SOURCE_INDEX_UNAVAILABLE", str(index_path), str(error))
    for name, pattern in SIGNALS.items():
        if name == "HUMAN_REVIEW" and result.get("uncertainty"):
            continue
        region = audit if name in {"HUMAN_REVIEW", "GAP_CHAIN", "CONTRIBUTION_EVIDENCE"} else text
        if not re.search(pattern, region, re.I):
            warn("REVIEW_" + name, "manuscript", "Review evidence and coverage within the requested scope")
    if not re.search(r"(?m)^\s*\|[\s:|-]+\|\s*$|\\begin\{(?:tabular\*?|tabularx|longtable)\}", audit):
        warn("REVIEW_COMPARISON_MATRIX", "manuscript", "Review common comparison axes and source locators")
    if re.search(FILLER, text, re.I):
        warn("GENERIC_BACKGROUND", "manuscript", "Ground the opening in a concrete constraint")
    return len(keys)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case-json", type=Path, default=Path("/input/case.json"))
    parser.add_argument("--work-dir", type=Path, default=Path("/app/work"))
    parser.add_argument("--output-dir", type=Path, default=Path("/app/output"))
    parser.add_argument("--manuscript", help="Explicit editable manuscript path, relative to output-dir or absolute")
    args = parser.parse_args()
    report = {"case_id": None, "errors": [], "warnings": [], "files_checked": 0, "citation_keys": 0}

    def record(bucket, code, where, detail):
        report[bucket].append({"code": code, "location": where, "detail": detail})

    try:
        root, work = args.output_dir.resolve(), work_path(args.work_dir)
        case, result = read_json(args.case_json), read_json(root / "result.json")
        if not isinstance(case, dict) or not isinstance(result, dict):
            raise ValueError("case.json and result.json must both contain objects")
    except (OSError, ValueError, RuntimeError) as error:
        record("errors", "JSON_INPUT", "$", str(error))
    else:
        hard = lambda *issue: record("errors", *issue)
        warn = lambda *issue: record("warnings", *issue)
        report["case_id"] = result.get("case_id")
        for key in RUNTIME:
            if key not in result:
                hard("RUNTIME_REQUIRED", f"$.{key}", "Missing runtime key")
        identifier = result.get("case_id")
        valid_id = type(identifier) is int or isinstance(identifier, str) and identifier.strip()
        if not valid_id or not json_equal(identifier, case.get("case_id")):
            hard("CASE_ID", "$.case_id", "Expected the exact nonempty case identifier")
        if "status" in result and not (isinstance(result["status"], str) and result["status"].strip()):
            hard("RUNTIME_TYPE", "$.status", "Expected a nonempty string")
        checked_text(json.dumps(result, ensure_ascii=False), "result.json", ".json", hard)
        spec = case.get("output_contract")
        check_fields(result, spec, hard, warn)
        names = set(declared_files(result, spec))
        conventional = ("intro_related.md", "intro_related.tex")
        names.update([args.manuscript] if args.manuscript else (name for name in conventional if (root / name).is_file()))
        texts, report["files_checked"] = artifacts(root, names, args.manuscript, hard)
        inline = [checked_text(value, f"$.{key}", ".tex" if key == "latex" else ".md", hard)
                  for key in sorted(DRAFT_KEYS) if isinstance((value := result.get(key)), str) and not draft_path(value)]
        draft = "\n".join([*(body for path, body in texts.items() if path.suffix.lower() in DRAFT_TEXT), *inline])
        audit = "\n".join(dict.fromkeys([draft, *texts.values(), json.dumps(result, ensure_ascii=False)]))
        report["citation_keys"] = advisory(draft, audit, texts, result, work / "source_index.json", warn)
    report["passed"] = not report["errors"]
    report["status"] = "success" if report["passed"] else "failed"
    try:
        atomic_json(work_path(args.work_dir) / "verify_report.json", report)
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(2, f"Cannot write verify_report.json: {error}\n")
    print(f"{report['status']} | {len(report['errors'])} error(s), {len(report['warnings'])} warning(s)")
    return int(not report["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
