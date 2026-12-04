#!/usr/bin/env python3
"""Read-only final verification and explicit, checked result publication."""

import argparse
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

sys.dont_write_bytecode = True
from audit_and_export_nanopub import (
    array, audit_records, check_rdf_file, issue, mapping, records, require, subject_hash,
)
from parse_nanopub_pro import (
    BAD_TEXT, INPUT_DIR, OUTPUT_DIR, WORK_DIR, digest, in_tree, json_text, load_outline,
    protect_tree, strict_json,
)

RUNTIME_FIELDS = {"status", "sources", "uncertainty", "change_records"}
TYPES = {"object": (dict,), "array": (list,), "string": (str,), "boolean": (bool,),
         "integer": (int,), "number": (int, float), "null": (type(None),)}
RULES = {"type", "const", "enum", "required", "properties", "items", "allOf", "additionalProperties",
         "patternProperties", "pattern", "minItems", "maxItems", "minLength", "maxLength", "minimum", "maximum"}
ANNOTATIONS = {"$id", "$schema", "$comment", "description", "title", "examples", "default"}
WRAPPERS = ("schema", "json_schema", "result_schema", "fields", "direct_fields",
            "required_fields", "required_keys", "required_top_level_fields", "output_fields")
ARTIFACT_KEYS = {"artifact", "artifacts", "artifact_paths", "output_artifacts", "output_files", "deliverables", "files"}
PATH_KEY = re.compile(r"(?:output|artifact|result|rdf|trig|jsonld|export|assertions?|claims?|records?|"
                      r"nanopublications?|report|preview|contract)_(?:path|file)s?")
PATH_FIELDS = {"path", "file", "filename", "file_path", "relative_path"}
ARTIFACT_METADATA = {"name", "kind", "role", "label", "title", "format", "description", "notes", "sha256", "media_type"}
EVIDENCE_KEYS = {"sources", "evidence", "provenance", "pubinfo", "uncertainty", "change_records", "self_check"}
FENCE = re.compile(r"^[ \t]*(?:>[ \t]*)*(?:(?:[-+*]|\d+[.)])[ \t]+)?(\x60{3,}|~{3,})(.*)$")
TEXT_TYPES = {".md", ".markdown", ".txt", ".json", ".jsonld", ".trig", ".ttl", ".nq", ".nt",
              ".yaml", ".yml", ".csv", ".tsv", ".xml", ".html", ".bib", ".svg", ".tex"}
JSON_TYPES = {".json", ".jsonld"}


def equal(left, right):
    if type(left) is bool or type(right) is bool:
        return type(left) is type(right) and left == right
    if isinstance(left, dict):
        return isinstance(right, dict) and left.keys() == right.keys() and all(equal(left[k], right[k]) for k in left)
    if isinstance(left, list):
        return isinstance(right, list) and len(left) == len(right) and all(equal(a, b) for a, b in zip(left, right))
    return left == right


def type_matches(value, name):
    return type(value) in TYPES.get(name, ()) or name == "integer" and type(value) is float and value.is_integer()


def claims_artifact(key):
    return key in ARTIFACT_KEYS or bool(PATH_KEY.fullmatch(key))


def looks_like_rule(value):
    return isinstance(value, str) and value in TYPES or isinstance(value, dict) and bool(value.keys() & RULES)


def envelope_key(key, value):
    if looks_like_rule(value) or type(value) is bool:
        return False
    return (key in {"format", "file", "filename", "notes"} or
            claims_artifact(key) and isinstance(value, (str, list, dict)))


def direct_rules(fields, required=None):
    rules, compulsory = {}, []
    for key, spec in fields.items():
        if mapping(spec).get("required") is not False:
            compulsory.append(key)
        if isinstance(spec, dict) and type(spec.get("required")) is bool:
            spec = {k: v for k, v in spec.items() if k != "required"}
        if isinstance(spec, dict) and "schema" in spec:
            spec = spec["schema"]
        rules[key] = spec
    return {"properties": rules, "required": compulsory if required is None else required}


def contract_schemas(spec):
    if isinstance(spec, list):
        fields = {}
        for row in spec:
            if isinstance(row, str):
                fields[row] = {}
            elif isinstance(row, dict):
                name = next((row[k] for k in ("name", "field", "key") if isinstance(row.get(k), str)), None)
                if name is not None:
                    fields[name] = {k: v for k, v in row.items() if k not in {"name", "field", "key"}}
        yield direct_rules(fields)
        return
    if not isinstance(spec, dict):
        yield spec
        return
    wrapped = [rule for wrapper in WRAPPERS if wrapper in spec for rule in contract_schemas(spec[wrapper])]
    yield from wrapped
    body = {k: v for k, v in spec.items() if k not in WRAPPERS and not envelope_key(k, v)}
    if not body:
        return
    if body.keys() & (RULES - {"required", "additionalProperties"}) or "$schema" in body:
        rule = body
    else:
        fields = {k: v for k, v in body.items() if k not in RULES | ANNOTATIONS}
        extra = {k: v for k, v in body.items() if k in RULES}
        rule = {**direct_rules(fields, extra.get("required")), **extra}
    if wrapped and "additionalProperties" in rule:
        properties = {name: schema for child in wrapped for name, schema in mapping(mapping(child).get("properties")).items()}
        rule = {**rule, "properties": {**properties, **mapping(rule.get("properties"))}}
    yield rule


def schema_errors(value, rule, report, path="$"):
    def fail(code, detail):
        issue(report, "errors", code, path, detail)

    if isinstance(rule, str):
        if rule in TYPES:
            rule = {"type": rule}
        else:
            return
    if type(rule) is bool:
        if not rule:
            fail("contract_disallowed", "Disallowed by the declared schema")
        return
    if not isinstance(rule, dict):
        issue(report, "warnings", "contract_rule_unchecked", path, "This contract descriptor is not machine-checkable")
        return
    unknown = rule.keys() - RULES - ANNOTATIONS
    if unknown:
        issue(report, "warnings", "contract_keyword_unchecked", path, "Review " + ", ".join(sorted(unknown)))
    if "type" in rule:
        names = rule["type"] if isinstance(rule["type"], list) else [rule["type"]]
        names = [name for name in names if isinstance(name, str) and name in TYPES]
        if names and not any(type_matches(value, name) for name in names):
            fail("contract_type", "Expected " + " or ".join(names))
    if "const" in rule and not equal(value, rule["const"]):
        fail("contract_const", "Does not equal the declared constant with its JSON type")
    if isinstance(rule.get("enum"), list) and not any(equal(value, entry) for entry in rule["enum"]):
        fail("contract_enum", "Value outside the declared enumeration")
    for child in array(rule.get("allOf")):
        schema_errors(value, child, report, path)
    measures = {"minItems": list, "maxItems": list, "minLength": str, "maxLength": str,
                "minimum": (int, float), "maximum": (int, float)}
    for key, kind in measures.items():
        limit = rule.get(key)
        if isinstance(value, kind) and type(value) is not bool and type(limit) in (int, float):
            actual = len(value) if kind in (list, str) else value
            if not (actual >= limit if key.startswith("min") else actual <= limit):
                fail("contract_bounds", f"Violates {key} {limit}")
    if isinstance(value, str) and isinstance(rule.get("pattern"), str):
        try:
            if not re.search(rule["pattern"], value):
                fail("contract_pattern", "Does not match the declared pattern")
        except re.error:
            issue(report, "warnings", "contract_pattern_unchecked", path, "Inspect the case's regex manually")
    if isinstance(value, list) and "items" in rule:
        for i, entry in enumerate(value):
            schema_errors(entry, rule["items"], report, f"{path}[{i}]")
    if isinstance(value, dict):
        for name in array(rule.get("required")):
            if isinstance(name, str) and name not in value:
                issue(report, "errors", "contract_required", f"{path}.{name}", "Missing required field")
        properties = mapping(rule.get("properties"))
        for name, entry in value.items():
            children = [properties[name]] if name in properties else []
            for pattern, child in mapping(rule.get("patternProperties")).items():
                try:
                    if re.search(pattern, name):
                        children.append(child)
                except re.error:
                    issue(report, "warnings", "contract_pattern_unchecked", path, f"Inspect patternProperties rule {pattern!r}")
            for child in children or [rule.get("additionalProperties", True)]:
                schema_errors(entry, child, report, f"{path}.{name}")


def text_issues(value, report, path):
    if isinstance(value, dict):
        for key, child in value.items():
            if "\ufffd" in key:
                issue(report, "errors", "replacement_character", path, "Object key contains U+FFFD")
            text_issues(child, report, f"{path}.{key}")
        return
    if isinstance(value, list):
        for number, child in enumerate(value):
            text_issues(child, report, f"{path}[{number}]")
        return
    if not isinstance(value, str):
        return
    if "\ufffd" in value:
        issue(report, "errors", "replacement_character", path, "Text contains U+FFFD")
    elif BAD_TEXT.search(value):
        issue(report, "warnings", "text_encoding_review", path, "Inspect a private-use or CID glyph against the source")
    enclosing = ""
    for line in value.splitlines():
        match = FENCE.match(line)
        if not match:
            continue
        marker, tail = match.groups()
        if enclosing:
            if marker[0] == enclosing[0] and len(marker) >= len(enclosing) and not tail.strip():
                enclosing = ""
        elif marker[0] != "\x60" or "\x60" not in tail:
            enclosing = marker
    if enclosing:
        issue(report, "errors", "unclosed_fence", path, "Markdown code fence is unclosed")


def check_contract(result, case):
    report = {"errors": [], "warnings": []}
    if not isinstance(case, dict) or not isinstance(result, dict):
        issue(report, "errors", "json_root", "$", "Case and result must each be JSON objects")
        return report
    if "case_id" not in result or "case_id" not in case or not equal(result["case_id"], case["case_id"]):
        issue(report, "errors", "case_id", "$.case_id", "Preserve the case's original case_id")
    for name in sorted(RUNTIME_FIELDS - result.keys()):
        issue(report, "errors", "runtime_key_missing", f"$.{name}", "Missing Harbor runtime field")
    if "status" in result and (not isinstance(result["status"], str) or not result["status"].strip()):
        issue(report, "errors", "status_type", "$.status", "Runtime status must be a nonempty string")
    if "output_contract" not in case:
        issue(report, "errors", "output_contract_missing", "$", "Case is missing output_contract")
    else:
        for schema in contract_schemas(case["output_contract"]):
            schema_errors(result, schema, report)
    text_issues(result, report, "$")
    return report


def paths_in(value):
    if isinstance(value, str) and value.strip():
        yield value
    elif isinstance(value, list):
        for child in value:
            yield from paths_in(child)
    elif isinstance(value, dict):
        names = PATH_FIELDS & value.keys()
        for key, child in value.items():
            if key in names or not names and key not in ARTIFACT_METADATA:
                yield from paths_in(child)


def artifact_refs(document):
    if isinstance(document, dict):
        for key, child in document.items():
            if key in EVIDENCE_KEYS:
                continue
            if claims_artifact(key):
                yield from paths_in(child)
            elif isinstance(child, (list, dict)):
                yield from artifact_refs(child)
    elif isinstance(document, list):
        for child in document:
            yield from artifact_refs(child)


def declared_artifacts(result, case, registry=None):
    refs = list(artifact_refs(result))
    if registry and not claims_artifact(registry):
        refs.extend(paths_in(result.get(registry)))
    for key, value in mapping(case.get("output_contract")).items():
        if envelope_key(key, value) and (claims_artifact(key) or key in {"file", "filename"}):
            refs.extend(paths_in(value))
    return list(dict.fromkeys(refs))


def output_path(root, name, relative_only=False):
    reference = Path(name)
    require(name.strip() and not any(ord(ch) < 32 for ch in name) and ".." not in reference.parts,
            "Artifact path must name a file within the output directory")
    require(not (relative_only and reference.is_absolute()), "Artifact destination must be relative")
    destination = root / reference
    if reference.is_absolute() and not in_tree(destination, root) and in_tree(destination.resolve(), root):
        # Normalize the local /tmp alias without losing the path's directory entry.
        destination = destination.resolve()
    require(destination != root and in_tree(destination.resolve(), root) and in_tree(destination, root),
            "Declared artifact lies outside the output directory")
    return destination


def artifact_files(result, case, root, report, pending=None, registry=None):
    pending = pending or {}
    verified, documents = [], []
    for name in declared_artifacts(result, case, registry):
        try:
            target = output_path(root, name)
            if target == root / "result.json" and target in pending:
                verified.append(target.name)
                continue
            file = pending.get(target, target)
            require(file.is_file(), "Declared artifact is missing or is not a regular file")
            if target.suffix.lower() in TEXT_TYPES:
                data = file.read_bytes()
                if target.suffix.lower() in JSON_TYPES:
                    decoded = strict_json(data)
                    documents.append(decoded)
                else:
                    decoded = data.decode("utf-8-sig")
                text_issues(decoded, report, name)
            verified.append(target.relative_to(root).as_posix())
        except (ValueError, OSError, RuntimeError) as error:
            issue(report, "errors", "artifact_invalid", name, str(error))
    return list(dict.fromkeys(verified)), documents


def quality(report, result, case_data, args, documents=(), raw=None):
    work = args.work_dir
    outline_path = args.source_outline or work / "source_outline.json"
    audit_path = args.audit_report or work / "nanopub_audit.json"
    checked_outline, outline_hash = None, None
    if outline_path.is_file() or args.source_outline:
        try:
            data = outline_path.read_bytes()
            checked_outline = load_outline(outline_path, data=data)
            if mapping(checked_outline.get("input_hashes")).get("case") != digest(case_data):
                raise ValueError("The source outline belongs to a different case snapshot")
            outline_hash = digest(data)
        except (OSError, ValueError) as error:
            checked_outline = None
            issue(report, "warnings", "source_outline_review", "$", str(error))
    reviewed = result
    if args.review_json:
        try:
            review = strict_json(args.review_json.read_bytes())
            require(raw is not None and mapping(review).get("result_sha256") == digest(raw)
                    and isinstance(review.get("assertions"), list), "Optional assertion review is stale or incomplete")
            reviewed = {**result, "assertions": review["assertions"], "sources": review.get("sources", result.get("sources"))}
        except (OSError, ValueError) as error:
            issue(report, "warnings", "assertion_review_unavailable", "$", str(error))
    key = args.assertions_key
    if not records(reviewed, key) and documents:
        rows = [row for doc in documents for row in records(doc, key)]
        if rows:
            reviewed, key = {**reviewed, "assertions": rows}, "assertions"
    audit = None
    if audit_path.is_file() or args.audit_report:
        try:
            candidate = mapping(strict_json(audit_path.read_bytes()))
            if (candidate.get("subject_sha256") == subject_hash(reviewed, key) and
                    candidate.get("case_sha256") == digest(case_data) and candidate.get("outline_sha256") == outline_hash):
                audit = candidate
            else:
                raise ValueError("The audit report does not match this result and case")
        except (OSError, ValueError) as error:
            issue(report, "warnings", "audit_report_stale", "$", str(error))
    if audit is None:
        audit = audit_records(reviewed, checked_outline, key)
    for level in ("warnings", "errors"):
        for finding in array(audit.get(level)):
            if isinstance(finding, dict) and not (level == "errors" and finding in report["errors"]):
                report["warnings"].append(finding)
    for path in args.rdf:
        try:
            report["rdf"].append({"file": path.name, **check_rdf_file(path)})
        except (OSError, ValueError) as error:
            issue(report, "warnings", "rdf_review", path.name, str(error))
    report["assertions"] = audit.get("assertions", 0)
    return {"contract": "passed" if not report["errors"] else "failed",
            "assertions": report["assertions"], "quotes_checked": audit.get("quotes_checked", 0),
            "quote_matches": audit.get("quote_matches", 0), "audit_errors": len(array(audit.get("errors"))),
            "audit_warnings": len(array(audit.get("warnings"))), "verified_artifacts": report["verified_artifacts"]}


def verify(args, case, case_data):
    path = args.result or (args.output_dir or OUTPUT_DIR) / "result.json"
    raw = path.read_bytes()
    result = strict_json(raw)
    report = check_contract(result, case)
    report.update(assertions=0, rdf=[], verified_artifacts=[], result_status=mapping(result).get("status"))
    if not report["errors"]:
        root = (args.output_dir or path.parent).resolve()
        report["verified_artifacts"], documents = artifact_files(result, case, root, report, registry=args.artifacts_key)
        report["self_check"] = quality(report, result, case_data, args, documents, raw)
    return report


def plan_artifacts(args, root, target, case, draft):
    todo = {}
    for argument in args.artifact:
        source, delimiter, label = argument.partition("=")
        require(delimiter and source and label, "Use --artifact SOURCE=RELATIVE_PATH")
        source = Path(source).resolve()
        require(source.is_file(), "Artifact source must be a readable file")
        path = output_path(root, label, relative_only=True)
        require(path not in todo and path != target, "Duplicate or reserved artifact destination")
        require(path not in {args.case_json.resolve(), draft.resolve()}, "Artifact destination would replace an input")
        todo[path] = source
    for path in todo:
        require(not any(parent in todo for parent in path.parents), "Artifact destinations must be separate files")
        require(not any(parent.is_symlink() for parent in (path, *path.parents) if in_tree(parent, root)),
                "Artifact publication cannot replace or traverse an output symlink")
    names = [path.relative_to(root).as_posix() for path in todo]
    return todo, names


def try_optional(result, key, value, case, relevant):
    proposal = {**result, key: value}
    trial = check_contract(proposal, case)
    if any(relevant(error.get("location")) for error in trial["errors"]):
        return result
    return proposal


@contextmanager
def locked_output(root):
    root.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(root, os.O_RDONLY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


def publish(root, stage, staged):
    applied, created = [], []
    try:
        for number, (path, source) in enumerate(staged.items()):
            replace = stage / f"previous-{number}"
            if path.exists():
                require(path.is_file(), "A publication destination is not a regular file")
                os.link(path, replace)
            else:
                replace = None
                new_dirs = [parent for parent in path.parents if in_tree(parent, root) and not parent.exists()]
                for parent in reversed(new_dirs):
                    parent.mkdir()
                    created.append(parent)
            source.replace(path)
            applied.append((path, replace))
    except (OSError, ValueError):
        for path, backup in reversed(applied):
            if backup is None:
                path.unlink()
            else:
                backup.replace(path)
        for directory in reversed(created):
            directory.rmdir()
        raise


def deliver(args, case, case_data):
    root = protect_tree(args.output_dir or OUTPUT_DIR, [INPUT_DIR])
    target = root / "result.json"
    original = args.draft or args.result or target
    require(args.command == "finalize" or args.draft is not None or args.result is not None, "deliver requires --draft")
    require(not target.is_symlink() and target != args.case_json.resolve(), "Output result overlaps an input or symlink")
    with locked_output(root):
        raw = original.read_bytes()
        draft = strict_json(raw)
        require(isinstance(draft, dict), "The draft must be a JSON object")
        todo, names = plan_artifacts(args, root, target, case, original)
        if names:
            registered = {output_path(root, name) for name in declared_artifacts(draft, case, args.artifacts_key)}
            new = [name for name in names if root / name not in registered]
            registry = args.artifacts_key
            if new:
                require(registry, "New artifacts need a registry field or an explicit reference in the draft")
                entries = draft.get(registry, [])
                require(isinstance(entries, list), "The artifact registry must be an array")
                draft = try_optional(draft, registry, [*entries, *new], case, lambda path: path.startswith("$." + registry))
                require(all(name in declared_artifacts(draft, case, registry) for name in new),
                        "The declared contract does not permit the artifact registry. Refer to artifacts in a permitted field")
        with tempfile.TemporaryDirectory(prefix=".nanopub-", dir=root) as temp:
            stage = Path(temp)
            staged = {}
            for number, (destination, source) in enumerate(todo.items()):
                scratch = stage / f"artifact-{number}"
                shutil.copyfile(source, scratch)
                staged[destination] = scratch
            staged[target] = stage / "result.json"
            report = {"errors": [], "warnings": [], "rdf": [], "result_status": draft.get("status")}
            report["verified_artifacts"], documents = artifact_files(draft, case, root, report, staged, args.artifacts_key)
            summary = quality(report, draft, case_data, args, documents, raw)
            existing = draft.get("self_check")
            if existing is None or isinstance(existing, dict):
                draft = try_optional(draft, "self_check", {**mapping(existing), **summary}, case,
                                     lambda path: bool(path and path.startswith("$.self_check")))
            checked = check_contract(draft, case)
            for level in ("errors", "warnings"):
                report[level].extend(checked[level])
            summary["contract"] = "failed" if report["errors"] else "passed"
            report.update(self_check=summary, self_check_in_result=draft.get("self_check") ==
                          {**mapping(existing), **summary}, published=False)
            if not report["errors"]:
                staged[target].write_text(json_text(draft), encoding="utf-8")
                publish(root, stage, staged)
                report["published"] = True
    return report


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command", nargs="?", default="verify", choices=("verify", "deliver", "finalize"))
    for flag in ("case-json", "result", "draft", "output-dir", "source-outline", "audit-report", "review-json"):
        cli.add_argument("--" + flag, type=Path)
    cli.add_argument("--work-dir", type=Path, default=WORK_DIR)
    cli.add_argument("--rdf", type=Path, action="append", default=[])
    cli.add_argument("--assertions-key")
    cli.add_argument("--artifact", action="append", default=[])
    cli.add_argument("--artifacts-key", default="artifacts")
    args = cli.parse_args()
    if args.command == "verify" and (args.draft or args.artifact):
        cli.error("Use deliver or finalize to publish a draft or artifact")
    args.case_json = args.case_json or INPUT_DIR / "case.json"
    try:
        case_data = args.case_json.read_bytes()
        case = strict_json(case_data)
        require(isinstance(case, dict), "The case must be a JSON object")
        report = verify(args, case, case_data) if args.command == "verify" else deliver(args, case, case_data)
    except (OSError, ValueError, RuntimeError) as error:
        report = {"errors": [], "warnings": []}
        issue(report, "errors", "execution_failed", "$", str(error))
    report["status"] = "error" if report["errors"] else "success"
    report["ok"] = not report["errors"]
    print(json_text(report), end="")
    return 1 if report["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
