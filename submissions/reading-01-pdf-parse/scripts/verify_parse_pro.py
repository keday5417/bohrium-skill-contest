#!/usr/bin/env python3
"""Check the saved case result and worksheet. Write only a work-area report."""
import argparse
from collections import Counter
import json
import math
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urlsplit

sys.dont_write_bytecode = True
from parse_pdf_pro import BAD_GLYPH, HARBOR, save, work_directory
ABSENT = object()
CORE = ("case_id", "status", "sources", "uncertainty", "change_records")
TYPES = {"object", "array", "string", "integer", "number", "boolean", "null"}
ENVELOPE = {"output_path", "result_path", "file", "files", "filename", "artifacts", "notes", "instructions"}
ANNOTATIONS = {"title", "description", "$comment", "$schema", "default", "examples", "format",
               "deprecated", "readOnly", "writeOnly", "example"}
RULES = {"properties", "required", "additionalProperties", "items", "type", "const", "enum",
         "minItems", "maxItems", "minLength", "maxLength", "minProperties", "maxProperties",
         "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "pattern", "uniqueItems",
         "anyOf", "oneOf", "allOf", "not"}
WRAPPERS = ("schema", "json_schema", "result_schema", "result", "fields",
            "required_fields", "required_keys", "output_fields")
def strict_json(text):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("Duplicate JSON key")
            result[key] = value
        return result

    def finite(number):
        value = float(number)
        if not math.isfinite(value):
            raise ValueError("Non-finite JSON number")
        return value
    return json.loads(text, object_pairs_hook=pairs, parse_float=finite, parse_constant=finite)
def equal(left, right):
    if type(left) in (int, float) and type(right) in (int, float):
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(equal(left[k], right[k]) for k in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(equal(a, b) for a, b in zip(left, right))
    return left == right
def declared_schema(spec, root=False):
    """Convert required-name lists and direct field maps. Preserve schema property names."""
    if isinstance(spec, list) and spec and all(isinstance(key, str) and key for key in spec):
        return {"type": "object", "required": spec}
    if not root and (spec is None or spec == {} or isinstance(spec, str)):
        return {"type": spec} if isinstance(spec, str) and spec in TYPES else True
    if type(spec) is bool or spec == {}:
        return spec
    if not isinstance(spec, dict):
        raise ValueError("Empty or unsupported output contract")
    if root:
        wrappers = [key for key in WRAPPERS if key in spec and isinstance(spec[key], (dict, list))]
        structural = spec.keys() & (RULES - {"required"})
        if wrappers and not structural:
            clauses = [declared_schema(spec[key], True) for key in wrappers]
            if "required" in spec:
                clauses.append({"required": spec["required"]})
            if set(spec) - set(wrappers) - ANNOTATIONS - ENVELOPE - {"required"}:
                raise ValueError("Unrecognized fields beside a contract wrapper")
            return {"type": "object", "allOf": clauses}
    if (spec.keys() & (RULES - {"required"}) or any(key.startswith("$") for key in spec) or
            isinstance(spec.get("required"), list) and set(spec) <= ANNOTATIONS | {"required"}
            and not any(name in spec for name in spec["required"] if isinstance(name, str))):
        return spec
    fields, required = {}, spec.get("required", []).copy() if isinstance(spec.get("required"), list) else []
    for name, field in spec.items():
        if name == "required" and isinstance(field, list):
            continue
        if isinstance(field, dict) and type(field.get("required")) is bool:
            if field["required"]:
                required.append(name)
            field = {key: val for key, val in field.items() if key != "required"}
            fields[name] = declared_schema(field)
        else:
            fields[name] = declared_schema(field)
            required += [name] if "required" not in spec else []
    return {"type": "object", "properties": fields, "required": required}
def is_type(value, kind):
    if kind == "integer":
        return type(value) is int or type(value) is float and value.is_integer()
    classes = {"object": (dict,), "array": (list,), "string": (str,), "number": (int, float),
               "boolean": (bool,), "null": (type(None),)}
    return type(value) in classes[kind]
def schema_check(schema, value, path="$"):
    """Return data failures. Invalid or unsupported schema syntax always raises."""
    if type(schema) is bool:
        return [f"{path}: disallowed by contract"] if not schema and value is not ABSENT else []
    if not isinstance(schema, dict) or set(schema) - RULES - ANNOTATIONS:
        raise ValueError(f"{path}: unsupported output_contract keyword or schema node")
    errors = []
    for key, option in schema.items():
        if key in ANNOTATIONS:
            continue
        if key == "type":
            types = option if isinstance(option, list) else [option]
            if not types or any(not isinstance(kind, str) or kind not in TYPES for kind in types):
                raise ValueError(f"{path}: invalid type declaration")
            if value is not ABSENT and not any(is_type(value, kind) for kind in types):
                errors.append(f"{path}: type must be {types}")
        elif key == "required":
            if not isinstance(option, list) or any(not isinstance(name, str) for name in option):
                raise ValueError(f"{path}: invalid required list")
            if isinstance(value, dict):
                errors.extend(f"{path}.{name}: required field missing" for name in option if name not in value)
        elif key == "properties":
            if not isinstance(option, dict):
                raise ValueError(f"{path}: invalid properties map")
            for name, child in option.items():
                actual = value.get(name, ABSENT) if isinstance(value, dict) else ABSENT
                errors.extend(schema_check(child, actual, f"{path}.{name}"))
        elif key in {"items", "additionalProperties"}:
            if key == "items":
                entries = enumerate(value) if isinstance(value, list) else ()
            else:
                declared = schema.get("properties", {})
                entries = ((name, item) for name, item in value.items() if name not in declared) if (
                    isinstance(value, dict) and isinstance(declared, dict)) else ()
            schema_check(option, ABSENT, path)
            for name, item in entries:
                errors.extend(schema_check(option, item, f"{path}[{name}]"))
        elif key in {"anyOf", "oneOf", "allOf", "not"}:
            clauses = [option] if key == "not" else option
            if not isinstance(clauses, list) or not clauses:
                raise ValueError(f"{path}: invalid {key} clauses")
            checks = [schema_check(child, value, path) for child in clauses]
            if value is ABSENT:
                continue
            if key == "allOf":
                errors.extend(error for check in checks for error in check)
            elif not {"anyOf": any(not check for check in checks),
                      "oneOf": sum(not check for check in checks) == 1,
                      "not": bool(checks[0])}[key]:
                errors.append(f"{path}: violates {key}")
        elif key in {"enum", "const"}:
            if key == "enum" and (not isinstance(option, list) or not option):
                raise ValueError(f"{path}: invalid enum")
            if value is not ABSENT and not any(equal(value, candidate) for candidate in (
                    option if key == "enum" else [option])):
                errors.append(f"{path}: violates {key}")
        elif key == "pattern":
            if not isinstance(option, str):
                raise ValueError(f"{path}: invalid pattern")
            pattern = re.compile(option)
            if isinstance(value, str) and not pattern.search(value):
                errors.append(f"{path}: violates pattern")
        elif key == "uniqueItems":
            if type(option) is not bool:
                raise ValueError(f"{path}: invalid uniqueItems")
            if option and isinstance(value, list) and any(equal(a, value[j]) for i, a in enumerate(value) for j in range(i)):
                errors.append(f"{path}: duplicate array item")
        else:
            groups = {"Items": list, "Length": str, "Properties": dict}
            shape = next((shape for suffix, shape in groups.items() if key.endswith(suffix)), None)
            if shape:
                if type(option) is not int or option < 0:
                    raise ValueError(f"{path}: invalid {key}")
                valid = not isinstance(value, shape) or (
                    len(value) >= option if key.startswith("min") else len(value) <= option)
            else:
                if type(option) not in (int, float):
                    raise ValueError(f"{path}: invalid {key}")
                valid = type(value) not in (int, float) or {
                    "minimum": lambda: value >= option, "maximum": lambda: value <= option,
                    "exclusiveMinimum": lambda: value > option, "exclusiveMaximum": lambda: value < option,
                }[key]()
            if not valid:
                errors.append(f"{path}: violates {key}")
    return errors
def text_checks(text, label, errors, markdown=False, link_root=None):
    if BAD_GLYPH.search(text):
        errors.append(f"{label}: replacement, private-use or CID glyph")
    if not markdown:
        return
    opened = None
    for row in text.splitlines():
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", row)
        if marker:
            run, rest = marker.groups()
            if opened is None and not (run[0] == "`" and "`" in rest):
                opened = run
            elif opened and run[0] == opened[0] and len(run) >= len(opened) and not rest.strip():
                opened = None
        elif opened is None and link_root is not None:
            for angle, plain in re.findall(r"\]\(\s*(?:<([^>]+)>|([^\s)]+))", row):
                link = urlsplit(angle or plain)
                if not link.scheme and not link.netloc and link.path:
                    base, root = link_root
                    target = (base / unquote(link.path)).resolve()
                    if root not in target.parents or not target.is_file():
                        errors.append(f"{label}: missing or out-of-directory Markdown link")
    if opened:
        errors.append(f"{label}: unclosed Markdown fence")
def artifact(root, name, errors):
    if not isinstance(name, str) or not name.strip():
        errors.append("Invalid artifact reference")
        return
    ref = Path(name)
    resolved = (root / ref).resolve()
    if root not in resolved.parents or not resolved.is_file():
        errors.append("Missing or out-of-directory artifact")
    elif resolved.suffix.lower() in {".md", ".txt", ".json", ".xml", ".csv", ".tsv", ".html"}:
        inspect(resolved, resolved.suffix.lower(), errors, output_root=root)
def inspect(path, kind, errors, content=True, output_root=None):
    try:
        text = path.read_text(encoding="utf-8-sig")
        if content:
            text_checks(text, path.name, errors, kind == ".md", (path.parent, output_root) if output_root else None)
        if kind == ".json":
            data = strict_json(text)
            # Decoding catches JSON-escaped bad glyphs and actual Markdown fences in values.
            def walk(value):
                if isinstance(value, str):
                    text_checks(value, path.name, errors, True)
                    if any(0xd800 <= ord(char) <= 0xdfff for char in value):
                        errors.append(f"{path.name}: unpaired Unicode surrogate")
                elif isinstance(value, dict):
                    for key, child in value.items():
                        walk(key)
                        walk(child)
                elif isinstance(value, list):
                    for child in value:
                        walk(child)
            if content:
                walk(data)
            return data
    except (OSError, ValueError, RecursionError) as exc:
        errors.append(f"{path.name}: missing or invalid {kind} ({str(exc) if isinstance(exc, ValueError) else type(exc).__name__})")
    return None

def quality(result, docs, work, errors):
    warnings, expected = [], Counter()
    totals = {doc["source_id"]: doc["total_pages"] for doc in docs}
    for doc in docs:
        source = doc["source_id"]
        for page in doc["pages"]:
            if "glyph_review_required" in page["flags"]:
                warnings.append(f"{source} p.{page['page']}: worksheet glyphs require review")
            if page.get("preview"):
                artifact(work, page["preview"], errors)
            expected.update(block["kind"] for block in page["blocks"])
        reviewed = result.get("reviewed_scan_pages", [])
        for number in doc["scanned_pages"]:
            match = isinstance(reviewed, list) and any(
                isinstance(entry, dict) and entry.get("source_id") == source and equal(entry.get("page"), number)
                or len(docs) == 1 and equal(entry, number) for entry in reviewed)
            if not match:
                warnings.append(f"{source} p.{number}: scan candidate has no review record")
    for count, field in ((expected["heading_candidate"], "sections"),
                         (max(expected["table"], expected["table_caption"]), "tables")):
        value = result.get(field)
        if count > (len(value) if isinstance(value, (list, dict)) else bool(value)):
            warnings.append(f"Worksheet has candidates to compare with final {field}")
    def anchors(value, source=None):
        if isinstance(value, dict):
            token = value.get("source_id", source)
            source = token if isinstance(token, str) else source
            bound = totals.get(source) if source else next(iter(totals.values()), None) if len(totals) == 1 else None
            if "page" in value and (type(value["page"]) is not int or value["page"] < 1 or
                                    bound is not None and value["page"] > bound):
                warnings.append("Physical page anchor is invalid or out of range")
            for child in value.values():
                anchors(child, source)
        elif isinstance(value, list):
            for child in value:
                anchors(child, source)
        elif isinstance(value, str):
            bound = totals.get(source) if source else next(iter(totals.values()), None) if len(totals) == 1 else None
            if bound is not None and any(not 1 <= int(n) <= bound for n in re.findall(r"\bp\.(\d{1,9})\b", value)):
                warnings.append("Physical p.N reference is out of range")
    anchors(result)
    return list(dict.fromkeys(warnings))
def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--case", type=Path, default=Path("/input/case.json"))
    cli.add_argument("--result", type=Path, default=Path("/app/output/result.json"))
    cli.add_argument("--work-dir", type=Path, default=HARBOR)
    cli.add_argument("--artifact", action="append", default=[], help="File named by the case, relative to the result directory.")
    args = cli.parse_args()
    try:
        work = work_directory(args.work_dir)
    except (ValueError, OSError):
        cli.exit(1, "Work directory invalid or unavailable\n")
    errors, warnings = [], []
    case = inspect(args.case, ".json", errors, content=False)
    result = inspect(args.result, ".json", errors)
    worksheet = inspect(work / "parsed_structure.json", ".json", errors, content=False)
    inspect(work / "parsed_document.md", ".md", errors, content=False)
    try:
        if not all(isinstance(node, dict) for node in (case, result, worksheet)):
            raise ValueError("Case, result and worksheet must be JSON objects")
        errors.extend(f"Missing result field: {key}" for key in CORE if key not in result)
        if case.get("case_id") is None or "case_id" not in result or not equal(case["case_id"], result["case_id"]):
            errors.append("case_id missing or does not match input")
        if not isinstance(result.get("status"), str) or not result["status"].strip():
            errors.append("Invalid result status")
        errors.extend(schema_check(declared_schema(case.get("output_contract"), True), result))
        if "output_contract" in result and not equal(result["output_contract"], case["output_contract"]):
            errors.append("Echoed output_contract differs from input")
        for item in args.artifact:
            artifact(args.result.parent.resolve(), item, errors)
        warnings = quality(result, worksheet["documents"], work, errors)
    except (ValueError, KeyError, TypeError, RecursionError, re.error) as exc:
        errors.append("Contract or worksheet invalid: " + str(exc))
    report = {"passed": not errors, "errors": list(dict.fromkeys(errors)), "warnings": warnings}
    save(work / "verify_report.json", report)
    print("PASS" if report["passed"] else "FAIL", f"({len(report['errors'])} errors, {len(warnings)} warnings)")
    return 0 if report["passed"] else 1

if __name__ == "__main__":
    raise SystemExit(main())
