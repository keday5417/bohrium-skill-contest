#!/usr/bin/env python3
"""Publish explicitly staged results, or inspect an output directory read-only."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import re
import shutil
import tempfile

from audit_intro_related import (DRAFT_SUFFIXES, PATH_NAMES, artifact_name, check_structure,
                                 document_specs, ledger_hash, manuscript_hashes, placed_file)
from extract_lit_pro import INPUT, OUTPUT, WORK, TEXT_SUFFIXES, json_object, json_text, read_json, work_directory

RUNTIME = ("case_id", "status", "sources", "uncertainty", "change_records")
TYPES = {"object": dict, "array": list, "string": str, "integer": int, "number": (int, float),
         "boolean": bool, "null": type(None)}
FILE_FIELDS = {"artifacts", "artifact", "artifact_paths", "files", "output_files", "deliverables"}
SCHEMA_WRAPPERS = ("schema", "json_schema", "result_schema", "output_schema")
FIELD_WRAPPERS = ("direct_fields", "fields", "required_fields", "output_fields")
SCHEMA_KEYS = {"properties", "required", "type", "const", "enum", "additionalProperties",
               "allOf", "anyOf", "oneOf", "$schema", "$ref", "$defs", "items"}
PATH_FORMATS = {"file", "file-path", "artifact-path", "path"}
FENCE_LINE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
LATEX_TOKEN = re.compile(r"\\(begin|end)\s*\{([^{}\n]+)\}|\\([\[\](){%}$\\])|([{}]|\2)")
LITERAL = {"verbatim", "verbatim*", "Verbatim", "lstlisting", "minted", "comment"}


def json_equal(left, right):
    if type(left) in (int, float) and type(right) in (int, float):
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(json_equal(left[key], right[key]) for key in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(json_equal(a, b) for a, b in zip(left, right))
    return left == right


def direct_rules(spec):
    if isinstance(spec, dict):
        for name, rule in spec.items():
            yield name, rule, not (isinstance(rule, dict) and rule.get("required") is False)
    elif isinstance(spec, list):
        for field in spec:
            if isinstance(field, str):
                yield field, {}, True
            elif isinstance(field, dict):
                name = next((field[k] for k in ("name", "field", "key") if isinstance(field.get(k), str)), None)
                if name:
                    yield name, field.get("schema", field), field.get("required") is not False
                else:
                    yield from direct_rules(field)


def schema_layers(contract):
    if isinstance(contract, dict):
        yield contract
        for key in SCHEMA_WRAPPERS:
            yield from schema_layers(contract.get(key))
        if isinstance(contract.get("allOf"), list):
            for item in contract["allOf"]:
                yield from schema_layers(item)


def field_rules(contract, direct=True):
    if isinstance(contract, list):
        yield from direct_rules(contract)
    for layer in schema_layers(contract):
        properties = layer.get("properties")
        properties = properties if isinstance(properties, dict) else {}
        required = {key for key in layer["required"] if isinstance(key, str)} if isinstance(layer.get("required"), list) else set()
        for field, rule in properties.items():
            yield field, rule, field in required
        for field in sorted(required - properties.keys()):
            yield field, {}, True
        for wrapper in FIELD_WRAPPERS:
            yield from direct_rules(layer.get(wrapper))
        if direct and not (SCHEMA_KEYS - {"type"}) & layer.keys() and layer.get("type") != "object":
            reserved = set(SCHEMA_WRAPPERS + FIELD_WRAPPERS) | {"description", "notes", "required_files"}
            yield from direct_rules({key: value for key, value in layer.items() if key not in reserved})


def accepted_type(value, names):
    kinds = [names] if isinstance(names, str) else names
    if not isinstance(kinds, list) or not kinds or any(not isinstance(n, str) or n not in TYPES for n in kinds):
        return True
    return any(type(value) in (TYPES[kind] if isinstance(TYPES[kind], tuple) else (TYPES[kind],))
               or kind == "integer" and type(value) is float and value.is_integer() for kind in kinds)


def rule_check(value, rule, at, hard, warn, deep=False):
    issue = warn if deep else hard
    if rule is False:
        issue("CONTRACT_VALUE", at, "Value rejected by the declared schema.")
        return
    if isinstance(rule, str):
        rule = {"type": rule}
    if not isinstance(rule, dict):
        return
    if "const" in rule and not json_equal(value, rule["const"]):
        const = rule["const"]
        sink = hard if type(value) is bool and type(const) in (int, float) else issue
        sink("CONTRACT_CONST", at, f"Expected {const!r}.")
    if not accepted_type(value, rule.get("type")):
        issue("CONTRACT_TYPE", at, f"Expected {rule['type']!r}.")
        return
    if isinstance(rule.get("enum"), list) and not any(json_equal(value, candidate) for candidate in rule["enum"]):
        issue("CONTRACT_ENUM", at, "Value is outside the declared choices.")
    if isinstance(value, dict):
        for key, child, required in field_rules(rule, direct=False):
            if key in value:
                rule_check(value[key], child, f"{at}.{key}", hard, warn, deep=True)
            elif required:
                warn("REVIEW_NESTED_REQUIRED", f"{at}.{key}", "Review the explicitly required nested field.")
    if isinstance(value, list) and isinstance(rule.get("items"), (dict, bool)):
        for i, item in enumerate(value):
            rule_check(item, rule["items"], f"{at}[{i}]", hard, warn, deep=True)
    if not isinstance(value, dict) and isinstance(rule.get("allOf"), list):
        for branch in rule["allOf"]:
            rule_check(value, branch, at, hard, warn, deep)
    if isinstance(value, (str, list, dict)):
        key = "Length" if isinstance(value, str) else "Items" if isinstance(value, list) else "Properties"
        for minimum, boundary in ((True, rule.get("min" + key)), (False, rule.get("max" + key))):
            if type(boundary) is int and (len(value) < boundary if minimum else len(value) > boundary):
                warn("REVIEW_CONTRACT_LENGTH", at, f"Review declared {'minimum' if minimum else 'maximum'} size {boundary}.")


def contract_check(result, contract, hard, warn):
    for key, rule, required in field_rules(contract):
        if key in result:
            rule_check(result[key], rule, f"$.{key}", hard, warn)
        elif required:
            hard("CONTRACT_REQUIRED", f"$.{key}", "Missing field declared by output_contract.")
    for layer in schema_layers(contract):
        if layer.get("additionalProperties") is False:
            known = {key for key, _, _ in field_rules(layer)}
            extra = sorted(result.keys() - known - set(RUNTIME))
            if extra:
                warn("REVIEW_CLOSED_CONTRACT", "$", f"Review fields outside the declared schema: {', '.join(extra)}.")


def file_values(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for entry in value:
            yield from file_values(entry)
    elif isinstance(value, dict):
        explicit = sorted(value.keys() & PATH_NAMES)
        for key in explicit or sorted(value.keys() - {"kind", "type", "role", "label", "description", "media_type", "title"}):
            yield from file_values(value[key])


def declared_artifacts(result, contract):
    for key in sorted(result.keys() & FILE_FIELDS):
        yield from file_values(result[key])
    for key, rule, _ in field_rules(contract):
        if isinstance(rule, dict) and rule.get("format") in PATH_FORMATS and key in result:
            yield from file_values(result[key])
    for layer in schema_layers(contract):
        yield from file_values(layer.get("required_files"))


def markdown_prose(text, at, hard):
    open_fence = None
    for line_number, raw in enumerate(text.splitlines(), 1):
        line = re.sub(r"^(?: {0,3}> ?)+", "", raw)
        list_marker = re.match(r"^ {0,3}(?:[-+*]|[0-9]+[.)])[ \t]+(?=[`~])", line)
        if open_fence is not None:
            indent = open_fence[2]
            if line.startswith(" " * indent):
                line = line[indent:]
        elif list_marker:
            line = line[list_marker.end():]
        match = FENCE_LINE.match(line)
        if open_fence is not None:
            if match and match[1][0] == open_fence[0][0] and len(match[1]) >= len(open_fence[0]) and not match[2].strip():
                open_fence = None
            yield ""
        elif match and (match[1][0] == "~" or "`" not in match[2]):
            open_fence = (match[1], line_number, list_marker.end() if list_marker else 0)
            yield ""
        else:
            yield re.sub(r"(?<!`)(`+).*?\1(?!`)", "", line)
    if open_fence is not None:
        hard("UNCLOSED_FENCE", at, f"Markdown fence opened on line {open_fence[1]}.")


def latex_check(lines, at, hard, full=False):
    groups, environments, math = [], [], []
    math_open = {"[": "]", "(": ")"}
    for number, raw in enumerate(lines, 1):
        if environments and environments[-1][0] in LITERAL:
            literal = environments[-1][0]
            marker = re.search(r"\\end\s*\{" + re.escape(literal) + r"\}", raw)
            if not marker:
                continue
            raw = raw[marker.start():]
        line = re.sub(r"\\(?:verb|lstinline)\*?([^ \t\w]).*?\1", "", raw)
        line = re.split(r"(?<!\\)(?:\\\\)*%", line, maxsplit=1)[0]
        for token in LATEX_TOKEN.finditer(line):
            command, name, escaped, plain = token.groups()
            if environments and environments[-1][0] in LITERAL and (command, name) != ("end", environments[-1][0]):
                continue
            if command == "begin":
                environments.append((name.strip(), number))
            elif command == "end":
                if not environments or environments[-1][0] != name.strip():
                    hard("LATEX_ENV", at, f"Unexpected end of {name!r} at line {number}.")
                    return
                environments.pop()
            elif plain == "{" and full:
                groups.append(number)
            elif plain == "}" and full:
                if not groups:
                    hard("LATEX_GROUP", at, f"Unexpected closing brace at line {number}.")
                    return
                groups.pop()
            elif escaped in math_open:
                math.append((math_open[escaped], number))
            elif escaped in ("]", ")"):
                if not math or math[-1][0] != escaped:
                    hard("LATEX_MATH", at, f"Unexpected math delimiter at line {number}.")
                    return
                math.pop()
            elif plain == "$$" or plain == "$" and full:
                if math and math[-1][0] == plain:
                    math.pop()
                else:
                    math.append((plain, number))
    if environments:
        name, number = environments[-1]
        hard("LATEX_ENV", at, f"Environment {name!r} opened on line {number}.")
    if groups:
        hard("LATEX_GROUP", at, f"Unclosed brace opened on line {groups[-1]}.")
    if math:
        hard("LATEX_MATH", at, f"Unclosed math opened on line {math[-1][1]}.")


def text_check(text, kind, at, hard):
    if "\ufffd" in text:
        hard("TEXT_CORRUPTION", at, "Found a Unicode replacement character.")
    if kind == "markdown":
        prose = "\n".join(markdown_prose(text, at, hard))
        prose = re.sub(r"<!--.*?-->", lambda m: "\n" * m[0].count("\n"), prose, flags=re.S)
        latex_check(prose.splitlines(), at, hard)
    elif kind == "latex":
        latex_check(text.splitlines(), at, hard, full=True)


def audit_match(path, case_id, result, manuscripts, warn):
    if not path.is_file():
        return "not_run", None
    try:
        data = json_object(path)
        agrees = (json_equal(data.get("case_id"), case_id) and data.get("evidence_sha256") == ledger_hash(result)
                  and data.get("manuscript_sha256") == manuscript_hashes(manuscripts))
        if agrees and isinstance(data.get("warnings"), list):
            return "review" if data["warnings"] else "passed", data
        warn("AUDIT_STALE", str(path), "Audit does not identify the current case, manuscript and evidence ledger.")
        return "stale", None
    except (OSError, ValueError) as error:
        warn("AUDIT_UNAVAILABLE", str(path), str(error))
        return "unavailable", None


def inspect(case, result, root, staged, explicit, audit_path):
    report = {"case_id": case.get("case_id"), "result_status": result.get("status"), "errors": [], "warnings": [],
              "files_checked": 0, "audit_status": "not_run"}

    def hard(code, location, detail):
        report["errors"].append({"code": code, "location": location, "detail": detail})

    def warn(code, location, detail, **context):
        report["warnings"].append({"code": code, "location": location, "detail": detail, **context})

    for name in RUNTIME:
        if name not in result:
            hard("RUNTIME_REQUIRED", f"$.{name}", "Missing Harbor runtime key.")
    case_id = result.get("case_id")
    if not ((type(case_id) is int or isinstance(case_id, str) and case_id.strip())
            and json_equal(case_id, case.get("case_id"))):
        hard("CASE_ID", "$.case_id", "Expected the unchanged identifier from case.json.")
    if "status" in result and not (isinstance(result["status"], str) and result["status"].strip()):
        hard("RUNTIME_TYPE", "$.status", "Expected a nonempty status string.")
    text_check(json_text(result), "", "result.json", hard)
    contract = case.get("output_contract")
    contract_check(result, contract, hard, warn)
    names, manuscripts, manuscript_names = {}, [], set()

    def register(raw, is_manuscript=False):
        try:
            name = artifact_name(raw, root)
        except (OSError, ValueError) as error:
            hard("ARTIFACT_UNAVAILABLE", str(raw), str(error))
            return
        if name == "result.json":
            # The main result has already been parsed and checked.
            return
        suffix = Path(name).suffix.lower()
        names[name] = names.get(name, False) or is_manuscript or suffix in {".md", ".tex", ".markdown", ".qmd"}
        if is_manuscript:
            manuscript_names.add(name)

    for raw in declared_artifacts(result, contract):
        register(raw)
    for kind, label, value in document_specs(result, explicit):
        if kind == "file":
            register(value, True)
        else:
            text_check(value, kind, label, hard)
            manuscripts.append((label, value))
    if not manuscript_names and not manuscripts:
        for name in ("intro_related.md", "intro_related.tex"):
            if name in staged or (root / name).is_file():
                register(name, True)

    for name in sorted(names):
        try:
            path = staged[name] if name in staged else placed_file(name, root)
            suffix = Path(name).suffix.lower()
            if suffix in TEXT_SUFFIXES or suffix in {".jsonl", ".html", ".xml", ".svg"} or names[name]:
                text = json_text(read_json(path)) if suffix == ".json" else path.read_text(encoding="utf-8-sig")
                kind = "latex" if suffix == ".tex" else "markdown" if names[name] or suffix in DRAFT_SUFFIXES else ""
                text_check(text, kind, name, hard)
                if name in manuscript_names:
                    manuscripts.append((name, text))
            report["files_checked"] += 1
        except (OSError, ValueError, RuntimeError) as error:
            hard("ARTIFACT_UNAVAILABLE", name, str(error))

    if not manuscripts:
        warn("REVIEW_MANUSCRIPT", "$", "No recognized manuscript field. Pass --manuscript when the contract uses a custom path.")
    state, audit = audit_match(audit_path, case_id, result, manuscripts, warn)
    report["audit_status"] = state
    if audit is not None:
        report["warnings"].extend(warning for warning in audit["warnings"] if isinstance(warning, dict))
        report["coverage"] = audit.get("coverage")
        report["audit_counts"] = audit.get("counts")
    elif manuscripts:
        report["coverage"] = check_structure(manuscripts, warn)
    report["status"] = "failed" if report["errors"] else "success"
    return report


def allows_field(contract, name):
    for layer in schema_layers(contract):
        if layer.get("additionalProperties") is False and not any(key == name for key, _, _ in field_rules(layer)):
            return False
    return True


def attach_self_check(result, contract, report):
    if not allows_field(contract, "self_check") or not isinstance(result.get("self_check", {}), dict):
        return
    rules = [rule for key, rule, _ in field_rules(contract) if key == "self_check"]
    if any(isinstance(rule, str) and rule in TYPES and rule != "object" or
           isinstance(rule, dict) and (not accepted_type({}, rule.get("type")) or "const" in rule or "enum" in rule)
           for rule in rules):
        return
    summary = {"verification": report["status"], "audit_status": report["audit_status"],
               "warning_count": len(report["warnings"]), "files_checked": report["files_checked"]}
    if isinstance(report.get("coverage"), dict):
        summary["sections_covered"] = [name for name, section in report["coverage"].get("sections", {}).items()
                                       if section.get("detected")]
    if isinstance(report.get("audit_counts"), dict):
        summary["audit_counts"] = report["audit_counts"]
    summary = {key: value for key, value in summary.items() if all(allows_field(rule, key) for rule in rules)}
    previous = dict(result.get("self_check", {}))
    declared = {key for rule in rules for key, _, _ in field_rules(rule, direct=False)}
    for key in {"audit_counts", "sections_covered"} - summary.keys() - declared:
        previous.pop(key, None)
    result["self_check"] = {**previous, **summary}


def stage_map(specs, root, work):
    staged = {}
    for spec in specs:
        source, _, destination = spec.partition("=")
        path = Path(source)
        path = (work / path).resolve() if not path.is_absolute() else path.resolve()
        if not path.is_relative_to(work) or not path.is_file():
            raise ValueError(f"staged source must be an existing file in work-dir: {source}")
        name = artifact_name(destination or path.name, root)
        if name == "result.json" or name in staged:
            raise ValueError(f"artifact has a reserved or duplicate destination: {name}")
        staged[name] = path
    return staged


def register_staged(result, contract, staged, root):
    existing = [*declared_artifacts(result, contract)]
    existing.extend(value for kind, _, value in document_specs(result) if kind == "file")
    registered = {artifact_name(value, root) for value in existing}
    missing = sorted(staged.keys() - registered)
    if not missing:
        return
    artifacts = result.get("artifacts", [])
    rules = [rule for field, rule, _ in field_rules(contract) if field == "artifacts"]
    compatible = allows_field(contract, "artifacts") and isinstance(artifacts, list) and all(
        (isinstance(rule, str) and rule not in TYPES or accepted_type([], rule if isinstance(rule, str) else rule.get("type")))
        for rule in rules if isinstance(rule, (str, dict))
    )
    item_rules = [rule["items"] for rule in rules if isinstance(rule, dict) and isinstance(rule.get("items"), dict)]
    if not compatible or any(rule.get("const") is not None or "enum" in rule for rule in rules if isinstance(rule, dict)):
        raise ValueError(f"declare staged artifacts in the case's own output fields: {', '.join(missing)}")
    as_objects = bool(artifacts and all(isinstance(item, dict) for item in artifacts)) or any(
        rule.get("type") == "object" for rule in item_rules
    )
    result["artifacts"] = [*artifacts, *([{"path": name} for name in missing] if as_objects else missing)]


@contextmanager
def output_lock(root, exclusive=False):
    if not root.is_dir():
        yield
        return
    fd = os.open(root, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
        yield
    finally:
        os.close(fd)


def writer_path(root, name):
    path = root / name
    if path.resolve() != path:
        raise ValueError(f"artifact destination crosses a symbolic link: {name}")
    return path


def publish(root, result, staged):
    # Prepare every replacement and backup before committing result.json last.
    with tempfile.TemporaryDirectory(prefix=".publish-", dir=root) as temp:
        directory = Path(temp)
        replacements, backups = {}, {}
        for index, (name, source) in enumerate([*staged.items(), ("result.json", None)]):
            target = writer_path(root, name)
            target.parent.mkdir(parents=True, exist_ok=True)
            candidate = directory / f"new-{index}"
            if source is None:
                candidate.write_text(json_text(result), encoding="utf-8")
            else:
                shutil.copyfile(source, candidate)
            if target.exists():
                previous = directory / f"old-{index}"
                shutil.copyfile(target, previous)
                backups[target] = previous
            replacements[target] = candidate
        changed = []
        try:
            for target, candidate in replacements.items():
                os.replace(candidate, target)
                changed.append(target)
        except OSError:
            for target in reversed(changed):
                if target in backups:
                    os.replace(backups[target], target)
                else:
                    target.unlink()
            raise


def existing_result(path, payload):
    if not path.is_file():
        if payload is None:
            raise ValueError(f"no result at {path}; provide --payload")
        return {}
    try:
        return json_object(path)
    except (OSError, ValueError):
        if payload is None:
            raise
        return {}


def run(args):
    case_path = args.case_json or (args.input_dir or INPUT) / "case.json"
    case = json_object(case_path)
    root = args.output_dir.resolve()
    audit_path = args.audit_report or args.work_dir / "intro_audit.json"
    result_path = root / "result.json"
    if args.mode == "verify":
        with output_lock(root):
            placed_file("result.json", root)
            return inspect(case, json_object(result_path), root, {}, args.manuscript, audit_path)

    work = work_directory(args.work_dir, args.input_dir or case_path.parent, args.output_dir)
    input_dir = (args.input_dir or case_path.parent).resolve()
    if root.is_relative_to(input_dir):
        raise ValueError("output-dir must be outside input-dir")
    payload = json_object(args.payload) if args.payload else None
    changes = stage_map(args.artifact, root, work)
    root.mkdir(parents=True, exist_ok=True)
    with output_lock(root, exclusive=True):
        previous = existing_result(writer_path(root, "result.json"), payload)
        if "case_id" in previous and not json_equal(previous["case_id"], case.get("case_id")):
            raise ValueError("output-dir contains a result for a different case")
        result = {**previous, **(payload or {})}
        result.setdefault("case_id", case.get("case_id"))
        register_staged(result, case.get("output_contract"), changes, root)
        report = inspect(case, result, root, changes, args.manuscript, audit_path)
        attach_self_check(result, case.get("output_contract"), report)
        report = inspect(case, result, root, changes, args.manuscript, audit_path)
        if not report["errors"]:
            attach_self_check(result, case.get("output_contract"), report)
            publish(root, result, changes)
            report["published"] = sorted([*changes, "result.json"])
    return report


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", nargs="?", choices=("deliver", "finalize", "verify"), default="verify")
    parser.add_argument("--case-json", type=Path)
    parser.add_argument("--input-dir", type=Path)
    parser.add_argument("--work-dir", type=Path, default=WORK)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT)
    parser.add_argument("--manuscript", action="append", default=[], help="check an additional output manuscript")
    parser.add_argument("--payload", "--result-draft", type=Path, help="merge explicit result fields into the delivery")
    parser.add_argument("--artifact", action="append", default=[], metavar="SOURCE[=DESTINATION]")
    parser.add_argument("--audit-report", type=Path)
    args = parser.parse_args()
    if args.mode == "verify" and (args.payload or args.artifact):
        parser.error("--payload and --artifact require deliver or finalize")
    try:
        report = run(args)
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
        report = {"status": "failed", "errors": [{"code": "JSON_OR_IO", "location": args.mode,
                                                  "detail": str(error)}], "warnings": []}
    print(json_text(report), end="")
    return int(bool(report["errors"]))


if __name__ == "__main__":
    raise SystemExit(cli())
