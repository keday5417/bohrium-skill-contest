#!/usr/bin/env python3
"""Validate saved deliverables and report advisory manuscript differences."""
from __future__ import annotations
import argparse
from collections import Counter
import json
from operator import ge, gt, le, lt
from pathlib import Path
import re
import sys
import unicodedata

sys.dont_write_bytecode = True
from analyze_manuscript_pro import (FIRST_READ, HEADING, INLINE_CODE, erase, extract_locks, json_equal, markdown_body, read_json,
                                    tex_body, workspace, write_work)
TYPES = {"object": dict, "array": list, "string": str, "integer": int, "number": float,
         "boolean": bool, "null": type(None)}
WRAPPERS = {"schema", "json_schema", "result_schema"}
FIELD_LISTS = {"fields", "required_fields", "required_keys", "output_fields", "direct_fields"}
META = {"format", "output_path", "result_path", "filename", "file", "files", "artifacts", "notes",
        "instructions", "constraints", "$schema", "$id", "$defs", "definitions", "$comment", "title",
        "description", "examples", "default", "readOnly", "writeOnly", "deprecated"}
KEYWORDS = set("type required properties items additionalProperties patternProperties enum const minItems maxItems "
               "uniqueItems minLength maxLength pattern minimum maximum exclusiveMinimum exclusiveMaximum "
               "minProperties maxProperties allOf anyOf oneOf not if then else $ref".split())
PATH_KEYS = ("path", "file_path", "relative_path", "output_path", "file", "filename", "artifact_path")
ARTIFACT_FIELDS = {"artifacts", "output_artifacts", "deliverables", "files"}
CID = re.compile(r"\(\s*cid\s*:\s*\d+\s*\)", re.I)
ENV = re.compile(r"\\(?:[\\%]|(begin|end)\s*\{([^{}\r\n]+)\})")
PROSE_FIELDS = set("text body content markdown latex abstract polished polished_text polished_manuscript revised_text "
                   "revised_manuscript edited_manuscript final_text final_manuscript manuscript translation".split())

def schema_type(value, name):
    if name == "number":
        return type(value) in (int, float)
    if name == "integer":
        return type(value) is int or type(value) is float and value.is_integer()
    return type(value) is TYPES[name]

def field_schema(spec):
    if isinstance(spec, str):
        return {"type": spec} if spec in TYPES else {}
    if not isinstance(spec, dict):
        return {} if spec is None else spec
    return {key: value for key, value in spec.items() if key not in {"name", "field", "key"}
            and not (key == "required" and type(value) is bool)}

def contract_schemas(spec):
    """Adapt the supported direct-field and field-list forms to a schema."""
    if isinstance(spec, list):
        properties, required = {}, []
        for row in spec:
            name = row if isinstance(row, str) else next((row[k] for k in ("name", "field", "key") if isinstance(row, dict) and k in row), "")
            if not isinstance(name, str) or not name or name in properties:
                raise ValueError("missing or duplicate field declaration")
            properties[name] = field_schema(row.get("schema", row)) if isinstance(row, dict) else {}
            if not isinstance(row, dict) or row.get("required") is not False:
                required.append(name)
        return [{"type": "object", "properties": properties, "required": required}]
    if not isinstance(spec, dict):
        raise ValueError("output_contract must be an object or field list")
    branches = [spec[key] for key in sorted(spec.keys() & WRAPPERS)]
    branches += [branch for key in sorted(spec.keys() & FIELD_LISTS) for branch in contract_schemas(spec[key])]
    remaining = {key: value for key, value in spec.items() if key not in WRAPPERS | FIELD_LISTS
                 and (key not in META | ARTIFACT_FIELDS or key in {"$defs", "definitions"}
                      or key in ARTIFACT_FIELDS and artifact_schema(value))}
    known = {key: value for key, value in remaining.items() if key in KEYWORDS | {"$defs", "definitions"}}
    fields = {key: field_schema(value) for key, value in remaining.items() if key not in known}
    if fields:
        known["properties"] = {**fields, **known.get("properties", {})}
        if "required" not in known:
            known["required"] = [key for key in fields if not isinstance(spec[key], dict) or spec[key].get("required") is not False]
    return branches + ([known] if known else [])

def check_schema(value, spec, path="$", root=None, depth=0):
    root = spec if root is None else root
    if type(spec) is bool:
        return [] if spec else [f"{path}: rejected by false schema"]
    if depth > 80 or not isinstance(spec, dict):
        raise ValueError("unsupported or recursive schema")
    if spec.keys() - META - KEYWORDS:
        raise ValueError("unsupported schema keywords: " + ", ".join(sorted(spec.keys() - META - KEYWORDS)))
    issues = []
    def check(item, rules, anchor):
        return check_schema(item, rules, anchor, root, depth + 1)
    if "$ref" in spec:
        target, ref = root, spec["$ref"]
        if not isinstance(ref, str) or not (ref == "#" or ref.startswith("#/")):
            raise ValueError("only local JSON Schema references are supported")
        for key in ref[2:].split("/") if ref != "#" else ():
            target = target[key.replace("~1", "/").replace("~0", "~")]
        issues += check(value, target, path)
    if "type" in spec:
        names = spec["type"] if isinstance(spec["type"], list) else [spec["type"]]
        if not names or any(name not in TYPES for name in names):
            raise ValueError("unknown schema type")
        if not any(schema_type(value, name) for name in names):
            return issues + [f"{path}: expected {' or '.join(names)}"]
    for key, options in (("const", [spec.get("const")]), ("enum", spec.get("enum"))):
        if key in spec and (not isinstance(options, list) or not any(json_equal(value, item) for item in options)):
            issues.append(f"{path}: {key} mismatch")
    for key in ("allOf", "anyOf", "oneOf"):
        if key in spec:
            if not isinstance(spec[key], list) or not spec[key]:
                raise ValueError(f"{key} must be a nonempty array")
            outcomes = [check(value, branch, path) for branch in spec[key]]
            if key == "allOf":
                issues.extend(error for branch in outcomes for error in branch)
            elif (key == "anyOf" and all(outcomes)) or (key == "oneOf" and sum(not errors for errors in outcomes) != 1):
                issues.append(f"{path}: {key} mismatch")
    if not check(value, spec.get("not", False), path):
        issues.append(f"{path}: not mismatch")
    if "if" in spec:
        branch = "else" if check(value, spec["if"], path) else "then"
        issues += check(value, spec.get(branch, True), path)
    for suffix, compatible in (("Length", str), ("Items", list), ("Properties", dict)):
        for prefix, compare in (("min", int.__lt__), ("max", int.__gt__)):
            key = prefix + suffix
            if key in spec:
                limit = spec[key]
                if type(limit) is not int or limit < 0:
                    raise ValueError(f"{key} must be a nonnegative integer")
                if isinstance(value, compatible) and compare(len(value), limit):
                    issues.append(f"{path}: {key}={limit} violated")
    if isinstance(value, dict):
        required, props, patterns = spec.get("required", []), spec.get("properties", {}), spec.get("patternProperties", {})
        if not isinstance(required, list) or not all(isinstance(key, str) for key in required):
            raise ValueError("required must be an array of field names")
        issues += [f"{path}.{key}: required field missing" for key in required if key not in value]
        for key, item in value.items():
            applicable = [props[key]] if key in props else []
            applicable += [rule for pattern, rule in patterns.items() if re.search(pattern, key)]
            for rule in applicable or [spec.get("additionalProperties", True)]:
                issues += check(item, rule, f"{path}.{key}")
    if isinstance(value, list):
        issues += [issue for index, item in enumerate(value) for issue in check(item, spec.get("items", True), f"{path}[{index}]")]
        if spec.get("uniqueItems") is True and any(json_equal(item, earlier) for i, item in enumerate(value) for earlier in value[:i]):
            issues.append(f"{path}: uniqueItems violated")
    if isinstance(value, str) and "pattern" in spec and not re.search(spec["pattern"], value):
        issues.append(f"{path}: pattern mismatch")
    for key, compare in (("minimum", lt), ("maximum", gt), ("exclusiveMinimum", le), ("exclusiveMaximum", ge)):
        if type(value) in (int, float) and key in spec and (type(spec[key]) not in (int, float) or compare(value, spec[key])):
            issues.append(f"{path}: {key} violated")
    return issues

def leaves(value, path="$", prose=False):
    if isinstance(value, str):
        yield value, path, prose
    elif isinstance(value, dict):
        for key, item in value.items():
            yield key, f"{path}.<key>", False
            yield from leaves(item, f"{path}.{key}", (prose or key in PROSE_FIELDS) and key not in {
                "change_records", "sources", "uncertainty", "output_contract", "original", "reason", "before"})
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from leaves(item, f"{path}[{index}]", prose)

def artifact_schema(value):
    return isinstance(value, str) and value in TYPES or isinstance(value, dict) and bool(value.keys() & KEYWORDS)

def artifact_paths(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from artifact_paths(item)
    elif isinstance(value, dict):
        slots = [value[key] for key in PATH_KEYS if key in value and isinstance(value[key], str)]
        if slots:
            yield slots[0]
            return
        for key in sorted(value.keys() - {"description", "name", "role", "format", "media_type", "title", "status"} - KEYWORDS):
            yield from artifact_paths(value[key])

def structure(raw, suffix, location, errors):
    body, unclosed = markdown_body(raw) if suffix != ".tex" else (raw, None)
    if unclosed:
        errors.append({"code": "FENCE_MISMATCH", "at": location, "line": unclosed})
    body = tex_body(body if suffix == ".tex" else INLINE_CODE.sub(lambda m: erase(m[0]), body), comments=suffix == ".tex")
    stack = []
    for token in ENV.finditer(body):
        if token[1] == "begin":
            stack.append(token[2])
        elif token[1] == "end":
            if stack and stack[-1] == token[2]:
                stack.pop()
            else:
                errors.append({"code": "LATEX_ENV_MISMATCH", "at": location, "environment": token[2]})
    if stack:
        errors.append({"code": "LATEX_ENV_MISMATCH", "at": location, "unclosed": stack})

def scan(text, at, errors, warnings, prose=False, suffix=""):
    defects = (("U+FFFD", "\ufffd" in text), ("PUA", any(unicodedata.category(c) == "Co" for c in text)), ("CID", CID.search(text)))
    errors.extend({"code": code, "at": at} for code, found in defects if found)
    if prose:
        structure(text, suffix, at, errors)
        body = text if suffix == ".tex" else markdown_body(text)[0]
        for cue, code in (("meta_discourse", "META_DISCOURSE"), ("genre_review", "GENRE_REVIEW")):
            if FIRST_READ[cue].search(body):
                warnings.append({"code": code, "at": at, "detail": "Review this wording in its genre and evidence context."})

def counter(items, key):
    if key == "quantities":
        return Counter((row["written_value"], re.sub(r"\s+", "", row["unit"])) for row in items)
    if key in {"tentative", "assertive", "scope", "causality", "negation"}:
        return Counter(row["cue"].casefold() for row in items)
    return Counter(items) if key == "formulas" else Counter(re.sub(r"\s+", "", row) for row in items)

def compare(before, after, at, warnings):
    for key, items in before.items():
        old, new = counter(items, key), counter(after[key], key)
        if old != new:
            warnings.append({"code": "INVARIANT_DIFF" if key in {"quantities", "citations", "references", "formulas"}
                             else "QUALIFIER_DRIFT", "at": at, "kind": key,
                             "removed": list((old - new).items())[:16], "added": list((new - old).items())[:16]})

def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--case-json", type=Path)
    cli.add_argument("--work-dir", type=workspace, default="/app/work")
    cli.add_argument("--out-dir", type=Path, default=Path("/app/output"))
    cli.add_argument("--result", "--result-json", type=Path)
    cli.add_argument("--polished", action="append", type=Path, default=[], help="Saved manuscript in the result directory")
    args = cli.parse_args()
    work = args.work_dir
    result_path = args.result or args.out_dir / "result.json"
    case_path = args.case_json or (Path("/input/case.json") if args.out_dir == Path("/app/output") else None)
    if any(path and path.resolve() == work / "verify_report.json" for path in (result_path, case_path, *args.polished)):
        cli.error("the verifier report must be separate from its inputs")
    errors, warnings, scanned = [], [], {}
    contract = {}
    try:
        result = read_json(result_path.read_bytes())
        if not isinstance(result, dict):
            raise ValueError("result must be a JSON object")
    except (OSError, ValueError, RecursionError) as exc:
        errors.append({"code": "RESULT_JSON_INVALID", "detail": type(exc).__name__})
        result = {}
    if case_path:
        try:
            case = read_json(case_path.read_bytes())
            contract = case["output_contract"]
            if not json_equal(case["case_id"], result.get("case_id")) or "case_id" not in result:
                errors.append({"code": "CASE_ID_MISMATCH"})
        except (OSError, ValueError, TypeError, KeyError, RecursionError) as exc:
            errors.append({"code": "CASE_JSON_INVALID", "detail": type(exc).__name__})
    try:
        failures = [error for schema in contract_schemas(contract) for error in check_schema(result, schema)]
        if "output_contract" in result and case_path and not json_equal(contract, result["output_contract"]):
            failures.append("$.output_contract: differs from input")
        failures += [f"$.{key}: required runtime field missing" for key in
                     ("case_id", "status", "sources", "uncertainty", "change_records") if key not in result]
        if "status" in result and (not isinstance(result["status"], str) or not result["status"].strip()):
            failures.append("$.status: expected nonempty string")
        errors.extend({"code": "CONTRACT_INVALID", "detail": detail} for detail in failures)
    except (ValueError, TypeError, AttributeError, KeyError, re.error, RecursionError) as exc:
        errors.append({"code": "CONTRACT_INVALID", "detail": str(exc)})
    for raw, at, prose in leaves(result):
        scan(raw, at, errors, warnings, prose, ".tex" if at.endswith(".latex") else "")
    declarations = [result[key] for key in sorted(ARTIFACT_FIELDS & result.keys())]
    if isinstance(contract, dict):
        declarations.extend(contract[key] for key in sorted(ARTIFACT_FIELDS & contract.keys()) if not artifact_schema(contract[key]))
    out = result_path.parent.resolve()
    declarations.extend(str(path.absolute()) for path in args.polished)
    for candidate, declared in {(out / item).absolute(): item for item in artifact_paths(declarations)}.items():
        try:
            path = candidate.resolve()
            exists = declared.strip() and path.is_relative_to(out) and path.is_file()
        except (OSError, ValueError, RuntimeError):
            exists = False
        if not exists:
            errors.append({"code": "ARTIFACT_MISSING", "at": Path(declared).name})
            continue
        suffix = path.suffix.lower()
        if path not in scanned and suffix in {".md", ".markdown", ".txt", ".tex", ".json", ".csv", ".tsv", ".bib"}:
            try:
                raw = path.read_text(encoding="utf-8-sig")
                label = path.relative_to(out).as_posix()
                values = leaves(read_json(raw), label, True) if suffix == ".json" else [(raw, label, suffix in {".md", ".markdown", ".txt", ".tex"})]
                for text, at, prose in values:
                    scan(text, at, errors, warnings, prose, suffix)
                scanned[path] = raw
            except (OSError, ValueError, RecursionError):
                issues, code = (errors, "ARTIFACT_JSON_INVALID") if suffix == ".json" else (warnings, "ARTIFACT_UNREADABLE")
                issues.append({"code": code, "at": path.name})
    qa(result, args.polished, scanned, work, warnings)
    report = {"passed": not errors, "errors": errors, "warnings": warnings}
    write_work(work / "verify_report.json", json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"passed": report["passed"], "errors": len(errors), "warnings": len(warnings)}))
    return int(not report["passed"])

def qa(result, polished, scanned, work, warnings):
    records = result.get("change_records")
    for index, row in enumerate(records if isinstance(records, list) else []):
        if isinstance(row, dict):
            before, after = row.get("original", row.get("before")), row.get("revised", row.get("after"))
            if isinstance(before, str) and isinstance(after, str):
                compare(extract_locks(before), extract_locks(after), f"change_records[{index}]", warnings)
    candidates = polished or [p for p in scanned if p.suffix.lower() in {".md", ".markdown", ".tex", ".txt"}
                              and not re.search(r"change|revision|glossary|log|audit|notes", p.stem, re.I)]
    if not candidates:
        return
    try:
        docs = read_json((work / "invariants.json").read_bytes())["documents"]
        if len(docs) != 1 or len(candidates) != 1:
            raise ValueError("whole-manuscript comparison requires one source and one candidate")
        path = candidates[0].resolve()
        raw = scanned[path] if path in scanned else path.read_text(encoding="utf-8-sig")
        body = tex_body(raw) if path.suffix.lower() == ".tex" else INLINE_CODE.sub(lambda m: erase(m[0]), markdown_body(raw)[0])
        before = {}
        for p in docs[0]["paragraphs"]:
            for key, values in p["locks"].items():
                before.setdefault(key, []).extend(values)
        compare(before, extract_locks(HEADING.sub("", body)), path.name, warnings)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RuntimeError):
        warnings.append({"code": "WHOLE_TEXT_QA_UNAVAILABLE", "at": "invariants.json",
                         "detail": "Check source and revision pairs manually when the index or one-to-one mapping is unavailable."})
if __name__ == "__main__":
    raise SystemExit(main())
