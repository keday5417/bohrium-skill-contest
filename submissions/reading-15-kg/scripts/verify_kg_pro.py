#!/usr/bin/env python3
"""Publish an explicit draft or verify a delivered result without writing any files."""

import argparse
from contextlib import contextmanager
import fcntl
from pathlib import Path
import os
import re
import shutil
import sys
import tempfile
from urllib.parse import unquote, urlsplit

sys.dont_write_bytecode = True

from audit_and_query_kg import Audit
from kg_workbench_pro import (INDEX_NAME, INPUT_ROOT, OUTPUT_ROOT, inside, json_text,
                              read_json, touches, write)


RUNTIME = ("status", "sources", "uncertainty", "change_records")
TYPES = {"object": (dict,), "array": (list,), "string": (str,), "integer": (int,),
         "number": (int, float), "boolean": (bool,), "null": (type(None),)}
WRAPPERS = {"fields", "direct_fields", "required_fields", "required_keys", "output_fields",
            "schema", "json_schema", "result_schema"}
ARTIFACT_GROUPS = {"artifacts", "files", "output_files", "output_artifacts", "required_artifacts",
                   "deliverables", "outputs"}
PATH_KEYS = ("path", "file", "filename", "file_path", "relative_path", "output_path", "uri")
ROLE_PATH = re.compile(r"(?:graph|kg|knowledge_graph|graphml|query_results|audit|analysis|report|artifact|preview|result)_(?:path|file)$")
PATH_LIKE = re.compile(r"[/\\]|\.[A-Za-z0-9]{1,10}$")
SCHEMA_KEYS = set(("type const enum required properties items allOf anyOf oneOf additionalProperties "
                   "not if then else pattern patternProperties minLength maxLength minProperties maxProperties "
                   "minimum maximum minItems maxItems uniqueItems contains prefixItems dependentRequired nullable").split())
ANNOTATIONS = ARTIFACT_GROUPS | set(PATH_KEYS) | {
    "format", "notes", "instructions", "constraints", "description", "title", "default", "examples"}
TEXT_ARTIFACTS = {".md", ".txt", ".xml", ".graphml", ".csv", ".tsv", ".ttl", ".svg", ".dot", ".bib"}
EXTRACTION_MARK = re.compile(r"[\uE000-\uF8FF\U000F0000-\U000FFFFD\U00100000-\U0010FFFD]|\(cid:\s*\d+\)", re.I)
FENCE = re.compile(r"^ {0,3}(\x60{3,}|~{3,})(.*)$")


def as_type(value, expected):
    return value if isinstance(value, expected) else expected()


def equal(left, right):
    if type(left) is not type(right):
        return type(left) in (int, float) and type(right) in (int, float) and left == right
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(equal(left[key], right[key]) for key in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(equal(a, b) for a, b in zip(left, right))
    return left == right


def bool_as_one(value, expected):
    if isinstance(value, dict) and isinstance(expected, dict):
        return any(bool_as_one(value[key], expected[key]) for key in value.keys() & expected.keys())
    if isinstance(value, list) and isinstance(expected, list):
        return any(bool_as_one(a, b) for a, b in zip(value, expected))
    return type(value) is bool and type(expected) in (int, float) and expected == 1


def shape_for_fields(fields):
    return {"properties": fields,
            "required": [key for key, rule in fields.items() if rule is not False
                         and as_type(rule, dict).get("required") is not False]}


def schemas(spec, *, direct=False):
    if isinstance(spec, list):
        fields = {}
        for row in spec:
            if isinstance(row, str):
                fields[row] = fields.get(row, {})
            elif isinstance(row, dict):
                name = next((row[key] for key in ("name", "field", "key") if isinstance(row.get(key), str)), None)
                if name:
                    fields[name] = row.get("schema", {key: value for key, value in row.items() if key not in {"name", "field", "key"}})
                else:
                    yield from schemas(row)
        yield shape_for_fields(fields)
    elif isinstance(spec, dict):
        if direct:
            yield shape_for_fields(spec)
            return
        yield {key: value for key, value in spec.items() if key in SCHEMA_KEYS or key == "$ref"}
        for key in sorted(WRAPPERS & spec.keys()):
            yield from schemas(spec[key], direct=key in {"fields", "direct_fields", "output_fields",
                                                        "required_fields", "required_keys"})
        implicit = {key: rule for key, rule in spec.items() if key not in SCHEMA_KEYS | WRAPPERS | ANNOTATIONS
                    and not key.startswith("$") and (key != "result_path" or not isinstance(rule, str) or rule in TYPES)}
        if implicit:
            yield shape_for_fields(implicit)


def schema_check(value, rule, errors, warnings, where="$", depth=0, root=None, refs=()):
    if isinstance(rule, str):
        rule = {"type": rule}
    if not isinstance(rule, dict):
        return
    hard = errors if depth <= 1 else warnings
    types = rule.get("type", [])
    types = types if isinstance(types, list) else [types]
    allowed = [kind for name in types if isinstance(name, str) for kind in TYPES.get(name, ())]
    if allowed and type(value) not in allowed and not (value is None and rule.get("nullable") is True):
        hard.append(f"{where}: expected {types}")
    if "const" in rule and not equal(value, rule["const"]):
        (errors if bool_as_one(value, rule["const"]) else hard).append(f"{where}: differs from explicit const")
    if isinstance(rule.get("enum"), list) and not any(equal(value, option) for option in rule["enum"]):
        hard.append(f"{where}: outside explicit enum")
    for keyword, kind in (("minItems", list), ("minLength", str), ("minProperties", dict)):
        minimum = rule.get(keyword)
        if type(minimum) is int and isinstance(value, kind) and len(value) < minimum:
            warnings.append(f"{where}: below {keyword} {minimum}")
    if isinstance(value, list) and "items" in rule:
        for i, item in enumerate(value):
            schema_check(item, rule["items"], errors, warnings, f"{where}[{i}]", depth + 1, root, refs)
    if isinstance(value, dict):
        required = {key for key in as_type(rule.get("required"), list) if isinstance(key, str)}
        for key in sorted(required - value.keys()):
            (errors if depth == 0 else warnings).append(f"{where}.{key}: missing contract field")
        for key, field in as_type(rule.get("properties"), dict).items():
            if key in value:
                schema_check(value[key], field, errors, warnings, f"{where}.{key}", depth + 1, root, refs)
    for clause in as_type(rule.get("allOf"), list):
        schema_check(value, clause, errors, warnings, where, depth, root, refs)
    for keyword in ("anyOf", "oneOf"):
        clauses = as_type(rule.get(keyword), list)
        if clauses:
            passes = 0
            for clause in clauses:
                fail, advice = [], []
                schema_check(value, clause, fail, advice, where, depth, root, refs)
                passes += not fail
            if passes == 0 or keyword == "oneOf" and passes != 1:
                hard.append(f"{where}: does not match {keyword} alternatives")
    reference = rule.get("$ref")
    if isinstance(reference, str) and reference.startswith("#/") and (reference, depth) not in refs:
        target = root
        for token in reference[2:].split("/"):
            target = as_type(target, dict).get(token.replace("~1", "/").replace("~0", "~"))
        if isinstance(target, dict):
            schema_check(value, target, errors, warnings, where, depth, root, (*refs, (reference, depth)))
        else:
            warnings.append(f"{where}: unresolved local schema reference {reference}")


def schema_roots(contract):
    return next((contract[key] for key in ("schema", "json_schema", "result_schema")
                 if isinstance(contract, dict) and isinstance(contract.get(key), dict)), contract)


def field_rules(contract):
    pending = list(schemas(contract))
    rules = {}
    while pending:
        rule = pending.pop(0)
        pending.extend(clause for clause in as_type(rule.get("allOf"), list) if isinstance(clause, dict))
        for key, field in as_type(rule.get("properties"), dict).items():
            rules.setdefault(key, {}).update(as_type(field, dict))
    return rules


def closed_fences(text):
    opened = None
    for line in text.splitlines():
        match = FENCE.match(line)
        if not match:
            continue
        marks, suffix = match.groups()
        if opened is None:
            if marks.startswith("~") or "\x60" not in suffix:
                opened = marks
        elif marks.startswith(opened) and not suffix.strip():
            opened = None
    return opened is None


def inspect(value, where, errors, warnings):
    if isinstance(value, str):
        if "\ufffd" in value:
            errors.append(f"{where}: Unicode replacement character U+FFFD")
        if not closed_fences(value):
            errors.append(f"{where}: unclosed Markdown code fence")
        if EXTRACTION_MARK.search(value):
            warnings.append(f"{where}: possible PDF extraction marker or private-use character")
    elif isinstance(value, dict):
        for key, child in value.items():
            if "\ufffd" in key:
                errors.append(f"{where}: U+FFFD in JSON key")
            inspect(child, f"{where}.{key}", errors, warnings)
    elif isinstance(value, list):
        for i, child in enumerate(value):
            inspect(child, f"{where}[{i}]", errors, warnings)


def artifact_group(value, result, *, contract, explicit=False):
    if isinstance(value, str):
        if value and (explicit or PATH_LIKE.search(value)):
            yield value
    elif isinstance(value, list):
        for item in value:
            yield from artifact_group(item, result, contract=contract, explicit=not contract)
    elif isinstance(value, dict):
        if contract and value.get("required") is False:
            return
        field = value.get("field")
        if isinstance(field, str):
            if isinstance(result.get(field), (list, dict, str)) and result[field]:
                yield from artifact_group(result[field], result, contract=False, explicit=True)
            else:
                yield None, field
        found = [value[key] for key in PATH_KEYS if key in value]
        for child in found:
            if isinstance(child, str) and child.strip():
                yield child
            else:
                yield None, "path"
        if not found and not isinstance(field, str):
            for key, child in value.items():
                if key not in ANNOTATIONS | {"name", "label", "kind", "type", "status", "mime_type",
                                             "media_type", "sha256", "required", "version"}:
                    yield from artifact_group(child, result, contract=contract, explicit=explicit and not contract)


def declared_artifacts(result, contract):
    for key in sorted(ARTIFACT_GROUPS & result.keys()):
        yield from artifact_group(result[key], result, contract=False, explicit=True)
    for key, value in result.items():
        if ROLE_PATH.fullmatch(key) and isinstance(value, str) and value:
            yield value
    for key, rule in field_rules(contract).items():
        if rule.get("format") in ("artifact-path", "output-path", "file-path") and key in result:
            yield from artifact_group(result[key], result, contract=False, explicit=True)
    groups = (contract, schema_roots(contract)) if schema_roots(contract) is not contract else (contract,)
    for spec in groups:
        if not isinstance(spec, dict):
            continue
        for key in sorted(ARTIFACT_GROUPS & spec.keys()):
            yield from artifact_group(spec[key], result, contract=True)
        for key in (*PATH_KEYS, "result_path"):
            if isinstance(spec.get(key), str) and PATH_LIKE.search(spec[key]):
                yield spec[key]


def confined(raw, output):
    path = output / Path(raw)
    lexical = Path(os.path.abspath(path))
    resolved = path.resolve()
    if not inside(lexical, output) or not inside(resolved, output) or lexical == output or resolved == output:
        raise ValueError(f"Declared artifact missing inside output directory: {raw}")
    return resolved


def matching_case(result, case, errors):
    for record, name in ((result, "result"), (case, "case")):
        if record is None:
            continue
        cid = record.get("case_id")
        if type(cid) is not int and not (isinstance(cid, str) and cid.strip()):
            errors.append(f"{name}.case_id: missing or invalid identifier")
    if case is not None and not equal(case.get("case_id"), result.get("case_id")):
        errors.append("result.case_id differs from case.case_id")


def graph_qa(graphs, index, result, warnings):
    checks = []
    for name, graph in graphs.items():
        if graph.get("case_id") is not None and not equal(graph["case_id"], result.get("case_id")):
            warnings.append(f"{name}: graph names a different case_id")
        try:
            audit = Audit(graph, index).run()
            audit.audit_queries()
            report = audit.report()
            checks.append({"graph": name, **report["counts"]})
            for row in report["findings"]:
                warnings.append(f"{name} {row['code']} at {row['at']}: {row['message']}")
        except (TypeError, KeyError, ValueError, AttributeError) as exc:
            warnings.append(f"{name}: could not audit this graph shape ({exc})")
    if not graphs:
        warnings.append("No inline or explicitly supplied graph was located for domain review.")
    return checks


def read_case(path):
    case = read_json(path) if path is not None else None
    if case is not None and (not isinstance(case, dict) or not isinstance(case.get("output_contract", {}), (dict, list))):
        raise ValueError("case.json must be an object with an object or field-list output_contract")
    return case


def verify_payload(result, case, args, result_path, staged):
    errors, warnings, verified = [], [], []
    if not isinstance(result, dict):
        raise ValueError("result.json must contain a JSON object")
    matching_case(result, case, errors)
    for key in RUNTIME:
        if key not in result:
            errors.append(f"result.{key}: missing Harbor field")
    if "status" in result and not (isinstance(result["status"], str) and result["status"].strip()):
        errors.append("result.status: expected a nonempty string")
    contract = case.get("output_contract", {}) if case is not None else {}
    if case is not None:
        inspect(case, "case.json", errors, warnings)
    for schema in schemas(contract):
        schema_check(result, schema, errors, warnings, root=schema_roots(contract))
    inspect(result, "result.json", errors, warnings)
    output = args.output_dir.resolve()
    declared = {}
    for item in declared_artifacts(result, contract):
        if isinstance(item, tuple):
            errors.append(f"Explicit artifact declaration lacks a path in {item[1]!r}")
            continue
        if "://" in item or item.startswith("file:"):
            parsed = urlsplit(item)
            if parsed.scheme != "file" or parsed.netloc not in ("", "localhost"):
                warnings.append(f"Artifact URL cannot be verified as a local file: {item}")
                continue
            item = unquote(parsed.path)
        try:
            path = confined(item, output)
        except ValueError as exc:
            errors.append(str(exc))
        else:
            declared[path] = path.relative_to(output).as_posix()
    if args.graph:
        path = args.graph.resolve()
        declared.setdefault(path, path.name)
    graphs = {}
    if "nodes" in result or "edges" in result:
        graphs["result.json"] = result
    if isinstance(result.get("graph"), dict) and {"nodes", "edges"} & result["graph"].keys():
        graphs["result.graph"] = result["graph"]
    for path, label in sorted(declared.items()):
        if path == result_path.resolve():
            if inside(path, output):
                verified.append(label)
            continue
        actual = staged.get(path, path)
        if not actual.is_file():
            errors.append(f"Declared artifact missing: {label}")
            continue
        try:
            if path.suffix.lower() == ".json":
                payload = read_json(actual)
                inspect(payload, label, errors, warnings)
                if isinstance(payload, dict) and ({"nodes", "edges"} & payload.keys() or path == args.graph):
                    graphs[label] = payload
            elif path.suffix.lower() in TEXT_ARTIFACTS:
                inspect(actual.read_text(encoding="utf-8-sig"), label, errors, warnings)
            verified.append(label)
        except (OSError, ValueError) as exc:
            errors.append(f"{label}: {exc}")
    index = None
    index_path = args.index or args.work_dir / INDEX_NAME
    if args.index or index_path.is_file():
        try:
            index = read_json(index_path)
            if not isinstance(index, dict):
                raise ValueError("Expected a corpus index object")
            if index.get("case_id") is not None and not equal(index["case_id"], result.get("case_id")):
                raise ValueError("Corpus index belongs to a different case")
        except (OSError, ValueError) as exc:
            warnings.append(f"Index unavailable for evidence review: {exc}")
            index = None
    graph_checks = graph_qa(graphs, index, result, warnings)
    return {"status": "error" if errors else "success", "result_status": result.get("status"),
            "errors": list(dict.fromkeys(errors)), "warnings": list(dict.fromkeys(warnings)),
            "verified_artifacts": sorted(set(verified)), "graph_checks": graph_checks}


def fill_runtime(draft, case):
    if not isinstance(draft, dict):
        raise ValueError("Draft must contain a JSON object")
    fields = case.get("output_contract", {})
    rules = field_rules(fields)
    result = dict(draft)
    result.setdefault("case_id", case.get("case_id"))
    result.setdefault("status", "partial")
    for key, rule in rules.items():
        if "const" in rule:
            result.setdefault(key, rule["const"])
    if result["status"] == "partial":
        result.setdefault("uncertainty", ["Draft is partial; record the material or analysis still pending."])
    for key in RUNTIME[1:]:
        result.setdefault(key, [])
    if "output_contract" in rules:
        result.setdefault("output_contract", fields)
    check_rule = rules.get("self_check", {})
    if "self_check" not in result and check_rule.get("type", "object") == "object":
        result["self_check"] = {key: rule["const"] for key, rule in as_type(check_rule.get("properties"), dict).items()
                                if isinstance(rule, dict) and "const" in rule}
    return result


def attach_check(result, case, report):
    rule = field_rules(case.get("output_contract", {})).get("self_check", {})
    existing = result.get("self_check", {})
    types = rule.get("type", "object")
    if "const" in rule or "enum" in rule or "object" not in ([types] if isinstance(types, str) else as_type(types, list)):
        return
    if isinstance(existing, dict):
        reserved = as_type(rule.get("properties"), dict)
        summary = {key: report[key] for key in ("status", "warnings", "verified_artifacts", "graph_checks")}
        result["self_check"] = dict(existing)
        for key, value in summary.items():
            if key not in reserved:
                result["self_check"][key] = value
            elif key not in existing:
                errors, warnings = [], []
                schema_check(value, reserved[key], errors, warnings)
                if not (errors or warnings):
                    result["self_check"][key] = value


@contextmanager
def directory_lock(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def commit(prepared, scratch):
    replaced = []
    try:
        for position, (target, source) in enumerate(prepared):
            target.parent.mkdir(parents=True, exist_ok=True)
            backup = None
            if target.exists():
                backup = scratch / f"backup-{position}"
                os.link(target, backup)
            os.replace(source, target)
            replaced.append((target, backup))
    except BaseException:
        for target, backup in reversed(replaced):
            if backup:
                os.replace(backup, target)
            else:
                target.unlink()
        raise


def publish(args, case):
    if case is None:
        raise ValueError("A case file is required to publish a result")
    if touches(args.output_dir, INPUT_ROOT):
        raise ValueError("Delivery output points to the runtime input directory")
    output = args.output_dir.resolve()
    result_path = output / "result.json"
    if result_path.is_symlink():
        raise ValueError("The result destination is a symbolic link")
    output.mkdir(parents=True, exist_ok=True)
    with directory_lock(output), tempfile.TemporaryDirectory(prefix=".kg-delivery-", dir=output) as folder:
        scratch = Path(folder)
        result = fill_runtime(read_json(args.draft or result_path), case)
        staged = {}
        if args.case_json.resolve() == result_path:
            raise ValueError("Result destination aliases the case file")
        protected = {path.resolve() for path in (args.case_json, args.draft, args.graph, args.index) if path}
        for source, relative in args.copy:
            if Path(relative).is_absolute():
                raise ValueError(f"Use a relative --copy destination: {relative}")
            target = confined(relative, output)
            if (target == result_path or target in staged or (output / relative).is_symlink()
                    or target in protected and Path(source).resolve() != target):
                raise ValueError(f"Conflicting delivery destination: {relative}")
            copy = scratch / f"artifact-{len(staged)}"
            shutil.copyfile(source, copy)
            staged[target] = copy
        report = verify_payload(result, case, args, result_path, staged)
        if report["errors"]:
            return report
        attach_check(result, case, report)
        if "self_check" in field_rules(case.get("output_contract", {})):
            report = verify_payload(result, case, args, result_path, staged)
            if report["errors"]:
                return report
            attach_check(result, case, report)
        output_errors = []
        inspect(result.get("self_check"), "$.self_check", output_errors, [])
        contract = case.get("output_contract", {})
        for schema in schemas(contract):
            schema_check(result, schema, output_errors, [], root=schema_roots(contract))
        if output_errors:
            report.update(status="error", errors=list(dict.fromkeys(output_errors)))
            return report
        ready = scratch / "result-new"
        write(ready, json_text(result))
        commit([*staged.items(), (result_path, ready)], scratch)
        return {**report, "published": str(result_path)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    for mode in ("deliver", "finalize", "verify"):
        sub = commands.add_parser(mode)
        for flag in ("case-json", "output-dir", "work-dir", "index", "graph"):
            sub.add_argument("--" + flag, type=Path)
        if mode == "verify":
            sub.add_argument("--result", type=Path)
        else:
            sub.add_argument("--draft", type=Path, required=mode == "deliver")
            sub.add_argument("--copy", action="append", nargs=2, default=[], metavar=("SOURCE", "RELATIVE_OUTPUT"))
    raw = sys.argv[1:]
    args = parser.parse_args(["verify", *raw] if not raw or raw[0].startswith("--") else raw)
    local = any((args.case_json, args.output_dir, getattr(args, "result", None)))
    if args.case_json is None and (not local or args.mode != "verify"):
        args.case_json = INPUT_ROOT / "case.json"
    result_path = getattr(args, "result", None)
    args.output_dir = args.output_dir or (result_path.parent if result_path else OUTPUT_ROOT)
    args.work_dir = args.work_dir or Path("work" if local else "/app/work")
    args.graph = args.graph.resolve() if args.graph else None
    try:
        case = read_case(args.case_json)
        if args.mode == "verify":
            path = result_path or args.output_dir / "result.json"
            report = verify_payload(read_json(path), case, args, path, {})
        else:
            report = publish(args, case)
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        report = {"status": "error", "result_status": None, "errors": [str(exc)], "warnings": []}
    print(json_text(report), end="")
    return int(report["status"] == "error")


if __name__ == "__main__":
    sys.exit(main())
