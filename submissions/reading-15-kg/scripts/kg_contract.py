"""JSON I/O and the Harbor result-contract dialect used by the graph tools."""

from contextlib import contextmanager
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile

WRAPPERS = {"fields", "direct_fields", "required_fields", "output_fields",
            "schema", "json_schema", "result_schema"}
ANNOTATIONS = {"$schema", "$id", "title", "description", "default", "examples", "$comment"}
KEYWORDS = {"type", "enum", "const", "properties", "required", "items", "allOf", "minItems"}
ENVELOPE = {"format", "file", "files", "filename", "output_path", "result_path",
            "artifacts", "notes", "instructions", "constraints"}
TYPES = {"object": dict, "array": list, "string": str, "integer": int,
         "boolean": bool, "number": (int, float), "null": type(None)}


def json_text(value, compact=False):
    options = {"separators": (",", ":")} if compact else {"indent": 2}
    return json.dumps(value, ensure_ascii=False, allow_nan=False, **options) + "\n"


def read_json(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate JSON key {key!r} in {path}")
            result[key] = value
        return result

    def number(value):
        parsed = float(value)
        if not math.isfinite(parsed):
            raise ValueError(f"Non-finite JSON number {value} in {path}")
        return parsed

    value = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique,
                       parse_constant=number, parse_float=number)
    json_text(value, compact=True).encode("utf-8")
    return value


def write(path, content):
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


@contextmanager
def runtime_lock(work, shared=False):
    with (work / ".r15.lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
        yield


def fingerprint(path):
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
            size += len(chunk)
    return {"bytes": size, "sha256": digest.hexdigest()}


def nonblank(value):
    return isinstance(value, str) and bool(value.strip())


def case_id_valid(value):
    return nonblank(value) or type(value) is int


def contains_replacement(value):
    if isinstance(value, str):
        return "\ufffd" in value
    if isinstance(value, dict):
        return any(contains_replacement(key) or contains_replacement(item)
                   for key, item in value.items())
    if isinstance(value, list):
        return any(map(contains_replacement, value))
    return False


def field_specs(spec):
    """Yield field declarations, requiredness and a schema for each declaration."""
    if isinstance(spec, list):
        for name in spec:
            if nonblank(name):
                yield name, True, {}
            elif isinstance(name, dict):
                yield from field_specs(name)
        return
    if not isinstance(spec, dict):
        return
    required = spec.get("required", [])
    required = required if isinstance(required, list) else []
    for name in required:
        if nonblank(name):
            yield name, True, {}
    properties = spec.get("properties", {})
    if isinstance(properties, dict):
        for name, rule in properties.items():
            yield name, name in required, rule
    for key, rule in spec.items():
        if key in WRAPPERS:
            yield from field_specs(rule)
        elif key == "allOf" and isinstance(rule, list):
            for clause in rule:
                yield from field_specs(clause)
        elif key not in KEYWORDS | ANNOTATIONS | ENVELOPE and not key.startswith("$"):
            # A direct field map can mix descriptions, type shorthands and schema objects.
            if isinstance(rule, (str, dict, bool)) and key not in {
                "anyOf", "oneOf", "not", "if", "then", "else", "additionalProperties",
                "patternProperties", "dependentRequired", "maxItems", "minLength",
                "maxLength", "minimum", "maximum", "uniqueItems", "pattern",
                "format", "nullable", "contains", "prefixItems",
            }:
                needed = not (rule is False or isinstance(rule, dict) and rule.get("required") is False)
                yield key, needed, rule
        elif key in ANNOTATIONS | ENVELOPE and isinstance(rule, dict) and rule.keys() & KEYWORDS:
            yield key, True, rule


def project_result(base, available, spec):
    """Copy declared values only when data exists. Missing values remain visible to verification."""
    result = dict(base)
    for name, _, _ in field_specs(spec):
        if name not in result and name in available:
            result[name] = available[name]
    return result


def contract_errors(value, spec, path="result"):
    errors = []

    def add(message):
        if message not in errors:
            errors.append(message)

    if isinstance(spec, str) and spec in TYPES:
        spec = {"type": spec}
    rules = spec if isinstance(spec, dict) else {}
    kind = rules.get("type")
    if isinstance(kind, str):
        kind = [kind]
    if isinstance(kind, list):
        permitted = [TYPES[name] for name in kind if isinstance(name, str) and name in TYPES]
        if permitted and not any(type(value) in (t if isinstance(t, tuple) else (t,))
                                 for t in permitted):
            add(f"{path} must have type {kind}")
    if isinstance(rules.get("enum"), list) and value not in rules["enum"]:
        add(f"{path} is outside the declared enum")
    if "const" in rules and value != rules["const"]:
        add(f"{path} differs from the declared const")
    minimum = rules.get("minItems")
    if type(minimum) is int and (not isinstance(value, list) or len(value) < minimum):
        add(f"{path} violates minItems {minimum}")
    if isinstance(value, list) and "items" in rules:
        for i, item in enumerate(value):
            for message in contract_errors(item, rules["items"], f"{path}[{i}]"):
                add(message)
    if isinstance(value, dict):
        for name, required, rule in field_specs(spec):
            child = f"{path}.{name}"
            if required and name not in value:
                add(f"{child} is required by output_contract")
            if name in value:
                for message in contract_errors(value[name], rule, child):
                    add(message)
    if isinstance(rules.get("allOf"), list):
        for clause in rules["allOf"]:
            for message in contract_errors(value, clause, path):
                add(message)
    for key in WRAPPERS:
        if key in rules and isinstance(rules[key], dict):
            for message in contract_errors(value, rules[key], path):
                add(message)
    return errors
