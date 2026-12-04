#!/usr/bin/env python3
"""Publish explicitly requested artifacts, finalize metadata, or read-only verify."""
from __future__ import annotations

import argparse
from contextlib import ExitStack, contextmanager
import fcntl
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import unicodedata

sys.dont_write_bytecode = True
from analyze_manuscript_pro import (
    ARTIFACT_KEYS, CONTRACT_META, INDEX, INLINE_CODE, PATH_KEYS, SCHEMA_KEYS, STYLE, TYPES,
    contract_schemas, emit, erase, fingerprint, fingerprint_json, json_equal, markdown_body, read_json,
    read_only_input, schema_declaration, tex_body, work_file, workspace, write_json,
)
from audit_polish_pro import Audit, compare_protections, protections, record_parts

OUTPUT = Path("/app/output")
CASE = Path("/input/case.json")
RUNTIME_FIELDS = ("case_id", "status", "sources", "uncertainty", "change_records")
TEXT_FILES = {".md", ".markdown", ".txt", ".tex", ".json", ".csv", ".tsv", ".bib"}
PATH_FORMATS = {"file", "artifact", "artifact-path", "output-path", "relative-path"}
MANUSCRIPT_PATHS = {"manuscript_path", "polished_path", "revised_path", "artifact_path", "output_path"}
ENV = re.compile(r"\\(begin|end)\s*\{([^{}\r\n]+)\}")
CID = re.compile(r"\(\s*cid\s*:\s*\d+\s*\)", re.I)
ARTIFACT_META = {"type", "kind", "role", "description", "name", "title", "format", "media_type", "mime_type",
                 "preview_type", "status", "required", "field", "fields", "extensions"}


def schema_type(value, name):
    if name == "integer":
        return type(value) is int or type(value) is float and value.is_integer()
    if name == "number":
        return type(value) in (int, float)
    return type(value) is {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}[name]


def schema_errors(value, rules, warnings, at="$", root=None, depth=0):
    if type(rules) is bool:
        return [] if rules else [f"{at}: false schema"]
    if not isinstance(rules, dict) or depth > 48:
        raise ValueError("unsupported or recursive schema")
    root = rules if root is None else root
    errors = []
    unknown = rules.keys() - SCHEMA_KEYS - CONTRACT_META
    if unknown:
        warnings.append({"code": "SCHEMA_REVIEW", "at": at, "keywords": sorted(unknown)})

    def check(item, schema, anchor=at):
        try:
            return schema_errors(item, schema, warnings, anchor, root, depth + 1)
        except (ValueError, TypeError, KeyError, IndexError, AttributeError, re.error, RecursionError) as exc:
            warnings.append({"code": "SCHEMA_REVIEW", "at": anchor, "detail": str(exc)})
            return []

    if "$ref" in rules:
        ref = rules["$ref"]
        if not isinstance(ref, str) or not ref.startswith("#/"):
            raise ValueError("unsupported schema reference")
        target = root
        for key in ref[2:].split("/"):
            key = key.replace("~1", "/").replace("~0", "~")
            target = target[int(key)] if isinstance(target, list) else target[key]
        errors.extend(check(value, target))
    if "type" in rules:
        names = rules["type"] if isinstance(rules["type"], list) else [rules["type"]]
        if not names or any(name not in TYPES for name in names):
            raise ValueError("unknown JSON Schema type")
        if not any(schema_type(value, name) for name in names):
            return errors + [f"{at}: expected {' or '.join(names)}"]

    for key, options in (("const", [rules.get("const")]), ("enum", rules.get("enum"))):
        if key in rules and not any(json_equal(value, item) for item in options):
            errors.append(f"{at}: {key} mismatch")
    for key in ("allOf", "anyOf", "oneOf"):
        if key not in rules:
            continue
        branches = [check(value, branch) for branch in rules[key]]
        if key == "allOf":
            errors.extend(error for branch in branches for error in branch)
        elif (key == "anyOf" and all(branches)) or (key == "oneOf" and sum(not branch for branch in branches) != 1):
            errors.append(f"{at}: {key} mismatch")
    if "not" in rules and not check(value, rules["not"]):
        errors.append(f"{at}: not mismatch")
    if "if" in rules:
        branch = "else" if check(value, rules["if"]) else "then"
        if branch in rules:
            errors.extend(check(value, rules[branch]))

    for suffix, value_type in (("Length", str), ("Items", list), ("Properties", dict)):
        if isinstance(value, value_type):
            for key, compare in (("min" + suffix, int.__lt__), ("max" + suffix, int.__gt__)):
                if key in rules and compare(len(value), rules[key]):
                    errors.append(f"{at}: {key} limit")
    if type(value) in (int, float):
        for key, compare in (("minimum", lambda a, b: a < b), ("maximum", lambda a, b: a > b),
                             ("exclusiveMinimum", lambda a, b: a <= b), ("exclusiveMaximum", lambda a, b: a >= b)):
            if key in rules and compare(value, rules[key]):
                errors.append(f"{at}: {key} limit")
    if isinstance(value, dict):
        required = rules.get("required", [])
        if not isinstance(required, list) or any(not isinstance(key, str) for key in required):
            raise ValueError("required must be a list of strings")
        errors.extend(f"{at}.{key}: required field missing" for key in required if key not in value)
        props, patterns = rules.get("properties", {}), rules.get("patternProperties", {})
        for key, item in value.items():
            applicable = [props[key]] if key in props else []
            applicable.extend(rule for pattern, rule in patterns.items() if re.search(pattern, key))
            if not applicable and "additionalProperties" in rules:
                extra = rules["additionalProperties"]
                if at == "$" and extra is False and key not in RUNTIME_FIELDS:
                    warnings.append({"code": "CUSTOM_FIELD_REVIEW", "at": f"{at}.{key}"})
                elif at != "$" or extra is not False:
                    applicable = [extra]
            for rule in applicable:
                errors.extend(check(item, rule, f"{at}.{key}"))
    elif isinstance(value, list):
        if "items" in rules:
            for number, item in enumerate(value):
                errors.extend(check(item, rules["items"], f"{at}[{number}]"))
        if rules.get("uniqueItems") is True and any(json_equal(item, other)
                                                   for number, item in enumerate(value) for other in value[:number]):
            errors.append(f"{at}: uniqueItems violated")
    elif isinstance(value, str) and "pattern" in rules and not re.search(rules["pattern"], value):
        errors.append(f"{at}: pattern mismatch")
    return errors


def json_object(raw):
    value = read_json(raw)
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return value


def case_data(path, errors):
    if path is None:
        return {}
    try:
        case = json_object(path.read_bytes())
        if "case_id" not in case:
            raise ValueError("case_id missing from case")
        return case
    except (OSError, ValueError, RecursionError) as exc:
        errors.append({"code": "CASE_JSON_INVALID", "detail": str(exc)})
        return {}


def validate_contract(result, case, errors, warnings):
    missing = [key for key in RUNTIME_FIELDS if key not in result]
    for key in missing:
        errors.append({"code": "RUNTIME_FIELD_MISSING", "at": f"$.{key}"})
    if "case_id" in case and "case_id" in result and not json_equal(result["case_id"], case["case_id"]):
        errors.append({"code": "CASE_ID_MISMATCH", "at": "$.case_id"})
    if "status" in result and (not isinstance(result["status"], str) or not result["status"].strip()):
        errors.append({"code": "STATUS_INVALID", "at": "$.status"})
    contract = case.get("output_contract", {})
    if "output_contract" in result and "output_contract" in case and not json_equal(result["output_contract"], contract):
        warnings.append({"code": "CONTRACT_MIRROR_DIFFERS", "at": "$.output_contract"})
    try:
        schemas = contract_schemas(contract)
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        warnings.append({"code": "SCHEMA_REVIEW", "detail": str(exc)})
        return []
    for schema in schemas:
        # Enforce explicit top-level presence even if a separate schema keyword is unsupported.
        absent = set()
        if isinstance(schema, dict) and isinstance(schema.get("required"), list):
            for key in schema["required"]:
                if isinstance(key, str) and key not in result and key not in missing:
                    errors.append({"code": "CONTRACT_FIELD_MISSING", "at": f"$.{key}"})
                    absent.add(f"$.{key}: required field missing")
        try:
            failures = schema_errors(result, schema, warnings)
            errors.extend({"code": "CONTRACT_SCHEMA_MISMATCH", "detail": detail} for detail in failures
                          if detail not in absent and detail not in {f"$.{key}: required field missing" for key in missing})
        except (ValueError, TypeError, KeyError, IndexError, AttributeError, re.error, RecursionError) as exc:
            warnings.append({"code": "SCHEMA_REVIEW", "detail": str(exc)})
    return schemas


def strings(value, at="$", prose=True):
    if isinstance(value, str):
        yield value, at, prose
    elif isinstance(value, list):
        for number, item in enumerate(value):
            yield from strings(item, f"{at}[{number}]", prose)
    elif isinstance(value, dict):
        for key, item in value.items():
            yield key, f"{at}.<key>", False
            evidence = key in {"quote", "before", "after", "original", "revised", "output_contract"}
            yield from strings(item, f"{at}.{key}", prose and not evidence and key not in ARTIFACT_KEYS)


def scan(text, at, prose, suffix, errors, warnings):
    if "\ufffd" in text:
        errors.append({"code": "REPLACEMENT_CHARACTER", "at": at})
    if CID.search(text) or any(unicodedata.category(char) == "Co" for char in text):
        warnings.append({"code": "GLYPH_REVIEW", "at": at})
    if not prose:
        return
    body, unclosed = (text, None) if suffix == ".tex" else markdown_body(text)
    if unclosed:
        errors.append({"code": "UNCLOSED_FENCE", "at": at, "line": unclosed})
    for code, pattern in STYLE.items():
        if pattern.search(body):
            warnings.append({"code": code, "at": at})
    body = tex_body(body) if suffix == ".tex" else INLINE_CODE.sub(lambda m: erase(m[0]), body)
    stack = []
    for token in ENV.finditer(body):
        if token[1] == "begin":
            stack.append(token[2])
        elif stack and stack[-1] == token[2]:
            stack.pop()
        else:
            warnings.append({"code": "LATEX_ENV_REVIEW", "at": at, "unmatched": token[2]})
    if stack:
        warnings.append({"code": "LATEX_ENV_REVIEW", "at": at, "unclosed": stack})


def artifact_paths(value, result, at, contract=False):
    if isinstance(value, str):
        # A type-only contract declaration gives the editor a format, not a local pathname.
        path_like = bool(Path(value).suffix or "/" in value or "\\" in value)
        media_type = re.match(r"^(?:application|text|image|video|audio)/", value)
        if not contract or path_like and not media_type:
            yield value, at, False
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from artifact_paths(item, result, f"{at}[{i}]", contract)
    elif isinstance(value, dict):
        optional = contract and value.get("required") is False
        for key in PATH_KEYS:
            if key in value:
                yield value[key], at, optional
                return
        if contract and "field" in value:
            field = value["field"]
            if isinstance(field, str) and field in result:
                yield from artifact_paths(result[field], result, f"$.{field}")
            elif not optional:
                yield None, at, False
            return
        if not contract or not schema_declaration(value):
            for key, item in value.items():
                if key not in ARTIFACT_META:
                    yield from artifact_paths(item, result, f"{at}.{key}", contract)
    elif value is not None and not contract:
        yield value, at, False


def declared_artifacts(result, contract, schemas, polished):
    for key in sorted(ARTIFACT_KEYS & result.keys()):
        yield from artifact_paths(result[key], result, f"$.{key}")
    if isinstance(contract, dict):
        for key in sorted(ARTIFACT_KEYS & contract.keys()):
            yield from artifact_paths(contract[key], result, f"output_contract.{key}", contract=True)
    fields = set()
    for schema in schemas:
        if not isinstance(schema, dict) or not isinstance(schema.get("properties", {}), dict):
            continue
        for key, field in schema.get("properties", {}).items():
            if key in MANUSCRIPT_PATHS or isinstance(field, dict) and field.get("format") in PATH_FORMATS:
                fields.add(key)
        required = schema.get("required")
        if isinstance(required, list):
            fields.update(key for key in required if isinstance(key, str) and key in MANUSCRIPT_PATHS)
    for key in sorted(fields & result.keys()):
        yield from artifact_paths(result[key], result, f"$.{key}")
    for path in polished:
        yield str(path), "--polished", False


def output_file(out, value):
    if not isinstance(value, str) or not value.strip() or "\x00" in value:
        raise ValueError("expected a nonempty artifact path")
    target = (out / value).resolve()
    if target == out or not target.is_relative_to(out):
        raise ValueError("artifact leaves the output directory")
    return target


def inspect_artifacts(out, declarations, errors, warnings):
    scanned = {}
    for value, at, optional in declarations:
        try:
            path = output_file(out, value)
        except (ValueError, OSError, RuntimeError) as exc:
            errors.append({"code": "ARTIFACT_PATH_INVALID", "at": at, "detail": str(exc)})
            continue
        if path in scanned:
            continue
        if not path.is_file():
            if not optional:
                errors.append({"code": "ARTIFACT_MISSING", "at": at, "path": path.relative_to(out).as_posix()})
            continue
        label = path.relative_to(out).as_posix()
        suffix = path.suffix.lower()
        try:
            raw = path.read_bytes()
            scanned[path] = fingerprint(raw)
            if suffix == ".json":
                for text, loc, prose in strings(read_json(raw), label):
                    scan(text, loc, prose, suffix, errors, warnings)
            elif suffix in TEXT_FILES:
                scan(raw.decode("utf-8-sig"), label, suffix in {".md", ".markdown", ".txt", ".tex"},
                     suffix, errors, warnings)
        except (OSError, ValueError, RecursionError) as exc:
            level = errors if suffix == ".json" else warnings
            level.append({"code": "ARTIFACT_JSON_INVALID" if level is errors else "ARTIFACT_READ_REVIEW",
                          "at": label, "detail": str(exc)})
    return scanned


def audit_summary(path, result, scanned, warnings):
    if path is None:
        records = result.get("change_records")
        review = Audit(20)
        for number, row in enumerate(records if isinstance(records, list) else []):
            if isinstance(row, dict):
                before, after = record_parts(row)
                if isinstance(before, str) and isinstance(after, str):
                    compare_protections(protections(before), protections(after), {"record": number}, review)
        warnings.extend({**row, "audit_severity": row["severity"], "severity": "warn"} for row in review.issues)
        return None

    try:
        audit = json_object(path.read_bytes())
        counts = audit["counts"]
        metrics = audit["metrics"]
        if not isinstance(counts, dict) or not isinstance(metrics, dict):
            raise ValueError("audit counts and metrics must be objects")
        issues = audit["issues"]
        if not isinstance(issues, list) or not all(isinstance(row, dict) for row in issues):
            raise ValueError("audit issues must be objects")
        warnings.extend({**row, "audit_severity": row["severity"], "severity": "warn"}
                        for row in issues if row.get("severity") in {"error", "warn"})
        if audit.get("omitted") and sum(counts.get(key, 0) for key in ("error", "warn")) > sum(
                row.get("severity") in {"error", "warn"} for row in issues):
            warnings.append({"code": "AUDIT_FINDINGS_OMITTED", "counts": counts})
        inputs = audit.get("inputs", {})
        available = {value["sha256"] for value in scanned.values()}
        for entry in inputs.get("revisions", []):
            field = entry.get("field")
            if field:
                text = result.get(field)
                matches = isinstance(text, str) and fingerprint(text.encode("utf-8"))["sha256"] == entry["sha256"]
            else:
                matches = entry["sha256"] in available
            if not matches:
                warnings.append({"code": "AUDIT_REVISION_REVIEW", "at": entry.get("name", field)})
        for key, expected in inputs.get("result_fields", {}).items():
            if key not in result or fingerprint_json(result[key]) != expected:
                warnings.append({"code": "AUDIT_RECORDS_REVIEW", "at": f"$.{key}"})
        return {"ok": audit.get("ok") is True, "counts": counts, "metrics": metrics, "by_code": audit.get("by_code", {})}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as exc:
        warnings.append({"code": "AUDIT_REPORT_REVIEW", "detail": str(exc)})
        return None


def validate(out, result, case, errors, polished, audit_path):
    warnings = []
    schemas = validate_contract(result, case, errors, warnings)
    for text, location, prose in strings(result):
        scan(text, location, prose, ".tex" if location.endswith((".latex", "_latex")) else "", errors, warnings)
    declarations = declared_artifacts(result, case.get("output_contract", {}), schemas, polished)
    scanned = inspect_artifacts(out, declarations, errors, warnings)
    audit = audit_summary(audit_path, result, scanned, warnings)
    if len(warnings) > 120:
        warnings = [*warnings[:120], {"code": "WARNINGS_OMITTED", "count": len(warnings) - 120}]
    report = {"status": "error" if errors else "success", "passed": not errors,
              "result_status": result.get("status"), "errors": errors, "warnings": warnings,
              "artifacts_checked": len(scanned)}
    return report, audit, tuple(scanned)


@contextmanager
def output_lock(out, writing):
    if writing:
        if read_only_input(out):
            raise ValueError("cannot publish into the Harbor input directory")
        out.mkdir(parents=True, exist_ok=True)
    if not out.is_dir():
        yield
        return
    descriptor = os.open(out, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX if writing else fcntl.LOCK_SH)
        yield
    finally:
        os.close(descriptor)


def publish(copies):
    """Prepare all files before replacing any. Replace result.json last."""
    with ExitStack() as stack:
        prepared = []
        for source, target, is_result in copies:
            target.parent.mkdir(parents=True, exist_ok=True)
            temp = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=target.parent, prefix=".polish-")))
            pending, backup = temp / "new", temp / "previous"
            shutil.copyfile(source, pending)
            if is_result:
                json_object(pending.read_bytes())
            if target.exists():
                if not target.is_file():
                    raise ValueError(f"destination is not a file: {target}")
                os.link(target, backup)
            prepared.append((pending, backup, target))
        committed = []
        try:
            for pending, backup, target in prepared:
                os.replace(pending, target)
                committed.append((backup, target))
        except OSError:
            for backup, target in reversed(committed):
                if backup.exists():
                    os.replace(backup, target)
                else:
                    target.unlink(missing_ok=True)
            raise


def deliver(args, out, case_path):
    if not args.artifact and args.result is None:
        raise ValueError("deliver requires --artifact or --result")
    copies, used = [], set()
    result_path = out / "result.json"
    output_file(out, "result.json")
    for entry in args.artifact:
        name, delimiter, relative = entry.partition("=")
        source = Path(name).resolve()
        target = output_file(out, relative if delimiter else source.name)
        if target == result_path.resolve() or target.name.casefold() == "result.json" or read_only_input(target):
            raise ValueError("use --result to publish result.json")
        if target in used:
            raise ValueError(f"duplicate artifact destination: {target}")
        copies.append((source, target, False))
        used.add(target)
    if args.result is not None:
        copies.append((args.result.resolve(), result_path, True))
    if any(case_path and target.resolve() == case_path.resolve() for _, target, _ in copies):
        raise ValueError("publishing would replace the case")
    source_paths = {source for source, _, _ in copies}
    if any(target in source_paths and source != target for source, target, _ in copies):
        raise ValueError("a delivery destination would replace a staged source")
    if any(not source.is_file() for source, _, _ in copies):
        raise ValueError("a staged delivery file does not exist")
    publish([(source, target, result) for source, target, result in copies if source != target])
    emit({"status": "success", "output_dir": str(out),
          "published": [target.relative_to(out).as_posix() for _, target, _ in copies]})
    return 0


def self_check(result, work, report, audit):
    existing = result.get("self_check", {})
    checks = dict(existing) if isinstance(existing, dict) else {}
    try:
        index = json_object((work / INDEX).read_bytes())
        if isinstance(index.get("counts"), dict) and (index.get("case_id") is None or
                                                      json_equal(index["case_id"], result.get("case_id"))):
            checks["analysis"] = index["counts"]
    except (OSError, ValueError, RecursionError):
        pass
    if audit is not None:
        checks["audit"] = audit
    # This candidate is published only if its final validation has no hard errors.
    checks["verify"] = {"status": "success", "errors": 0, "warnings": len(report["warnings"]),
                        "artifacts": report["artifacts_checked"]}
    return checks


def load_result(path, errors):
    try:
        return json_object(path.read_bytes())
    except (OSError, ValueError, RecursionError) as exc:
        errors.append({"code": "RESULT_JSON_INVALID", "detail": str(exc)})
        return {}


def verify_or_finalize(args, out, case_path, work):
    finalizing = args.command == "finalize"
    output_result = out / "result.json"
    read_path = args.result or output_result
    if finalizing and case_path is not None and case_path.resolve() == output_result.resolve():
        raise ValueError("finalize would replace the case")
    errors = []
    if not output_result.resolve().is_relative_to(out) or not finalizing and not read_path.resolve().is_relative_to(out):
        errors.append({"code": "RESULT_PATH_INVALID", "detail": "result must be inside the output directory"})
        result = {}
    else:
        result = load_result(read_path, errors)
    can_finalize = finalizing and not errors
    if args.status is not None and can_finalize:
        result["status"] = args.status
    case = case_data(case_path, errors)
    raw_polished = [path.absolute() if path.exists() or path.is_absolute() else path for path in args.polished]
    report, audit, scanned = validate(out, result, case, errors.copy(), raw_polished, args.audit)
    if can_finalize and not errors:
        result["self_check"] = self_check(result, work, report, audit)
        report, _, scanned = validate(out, result, case, [], raw_polished, args.audit)
        if report["passed"] and result["self_check"]["verify"]["warnings"] != len(report["warnings"]):
            result["self_check"]["verify"]["warnings"] = len(report["warnings"])
            report, _, scanned = validate(out, result, case, [], raw_polished, args.audit)
    report_path = work_file(work, args.report or work / "verify_report.json",
                            (read_path, output_result, case_path, args.audit, work / INDEX, *scanned))
    if report_path.is_relative_to(out):
        raise ValueError("verify report must be outside the output directory")
    if finalizing and report["passed"]:
        write_json(output_result, result)
    write_json(report_path, report)
    emit({"status": report["status"], "result_status": report["result_status"], "errors": len(report["errors"]),
          "warnings": len(report["warnings"]), "report": str(report_path)})
    return int(not report["passed"])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command", nargs="?", choices=("verify", "deliver", "finalize"), default="verify")
    cli.add_argument("--case-json", type=Path)
    cli.add_argument("--work-dir", type=Path, default=Path("/app/work"))
    cli.add_argument("--output-dir", "--out-dir", type=Path)
    cli.add_argument("--result", "--result-json", type=Path)
    cli.add_argument("--polished", action="append", type=Path, default=[])
    cli.add_argument("--report", type=Path)
    cli.add_argument("--audit", type=Path)
    cli.add_argument("--artifact", action="append", default=[], metavar="SOURCE[=DESTINATION]")
    cli.add_argument("--status", help="Explicit result.status for finalize")
    args = cli.parse_args()
    if args.status is not None and args.command != "finalize" or args.artifact and args.command != "deliver":
        cli.error("--status belongs to finalize; --artifact belongs to deliver")
    root = args.output_dir or (args.result.parent if args.command == "verify" and args.result else OUTPUT)
    try:
        if args.command != "verify" and read_only_input(root):
            raise ValueError("cannot publish into the Harbor input directory")
        out = root.resolve()
        case_path = args.case_json or (CASE if root.absolute() == OUTPUT or out == OUTPUT.resolve() else None)
        with output_lock(out, args.command != "verify"):
            if args.command == "deliver":
                return deliver(args, out, case_path)
            return verify_or_finalize(args, out, case_path, workspace(args.work_dir))
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
