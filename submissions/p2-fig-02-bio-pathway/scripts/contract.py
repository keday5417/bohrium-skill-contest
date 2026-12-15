"""UTF-8 file I/O, Harbor contract checks, and SVG source locations."""

from collections import defaultdict
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
import xml.etree.ElementTree as ET
from xml.parsers import expat


CORE = {"case_id", "status", "sources", "uncertainty", "change_records"}
FIELD_MAPS = ("fields", "direct_fields", "output_fields", "required_fields", "required_keys")
SCHEMA_KEYS = set((
    "$schema $id $defs definitions $ref title description default examples type properties required "
    "items prefixItems additionalProperties enum const pattern format minimum maximum exclusiveMinimum "
    "exclusiveMaximum multipleOf minItems maxItems uniqueItems minLength maxLength minProperties "
    "maxProperties allOf anyOf oneOf not if then else dependentRequired nullable"
).split())
TYPES = {"object": dict, "array": list, "string": str, "integer": int,
         "number": (int, float), "boolean": bool, "null": type(None)}
ID = re.compile(r"^[A-Za-z0-9_.:-]+$")


def text_ok(value):
    return not any(ord(char) == 0xFFFD or 0xD800 <= ord(char) <= 0xF8FF
                   or (ord(char) < 32 and char not in "\t\r\n") for char in value)


def json_errors(value, location="$"):
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "unit" + "_id" or not text_ok(key):
                yield f"{location}: invalid field name"
            yield from json_errors(item, f"{location}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from json_errors(item, f"{location}[{index}]")
    elif isinstance(value, str) and not text_ok(value):
        yield f"{location}: invalid, replacement, or private-use character"
    elif isinstance(value, float) and not math.isfinite(value):
        yield f"{location}: non-finite number"


def read_json(path):
    def unique(pairs):
        data = {}
        for key, value in pairs:
            if key in data:
                raise ValueError(f"{path}: duplicate field {key}")
            data[key] = value
        return data

    data = json.loads(Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
    errors = list(json_errors(data))
    if errors:
        raise ValueError(f"{path}: {'; '.join(errors)}")
    return data


def write_bytes(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as stream:
        try:
            stream.write(data)
            stream.close()
            os.replace(stream.name, path)
        finally:
            Path(stream.name).unlink(missing_ok=True)


def write_json(path, data):
    errors = list(json_errors(data))
    if errors:
        raise ValueError("; ".join(errors))
    write_bytes(path, (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode())


@contextmanager
def writing(directory):
    directory.mkdir(parents=True, exist_ok=True)
    lock = directory / ".f02-writing"
    try:
        lock.mkdir()
    except FileExistsError as exc:
        raise ValueError(f"Output directory is being written: {directory}") from exc
    try:
        yield
    finally:
        lock.rmdir()


def fingerprint(path):
    digest, size = hashlib.sha256(), 0
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            size += len(block)
            digest.update(block)
    return {"bytes": size, "sha256": digest.hexdigest()}


def local_path(root, value):
    if not isinstance(value, str) or not value or "\\" in value:
        raise ValueError("Artifact path must be a local path")
    root = root.resolve()
    item = (root / value).resolve()
    if root not in item.parents:
        raise ValueError(f"Artifact path leaves output: {value}")
    return item


def as_schema(contract):
    if isinstance(contract, list):
        contract = {"fields": contract}
    if not isinstance(contract, dict):
        raise ValueError("output_contract must be an object or field list")
    wrapped = contract.get("json_schema", contract.get("schema"))
    schema = dict(wrapped) if isinstance(wrapped, dict) else {
        key: value for key, value in contract.items() if key in SCHEMA_KEYS
    }
    properties, required = dict(schema.get("properties", {})), list(schema.get("required", []))
    reserved = SCHEMA_KEYS | set(FIELD_MAPS) | {
        "artifacts", "schema", "json_schema", "notes", "instructions", "version", "file", "path"
    }
    groups = [{key: value for key, value in contract.items() if key not in reserved}]
    groups.extend(contract[key] for key in FIELD_MAPS if key in contract)
    for group in groups:
        if isinstance(group, dict):
            entries = group.items()
        elif isinstance(group, list):
            entries = []
            for entry in group:
                if isinstance(entry, str):
                    entries.append((entry, {}))
                elif isinstance(entry, dict):
                    name = next((entry[key] for key in ("field", "name", "key", "field_name")
                                 if isinstance(entry.get(key), str)), None)
                    if name is None:
                        raise ValueError("Contract field descriptor has no name")
                    entries.append((name, {k: v for k, v in entry.items()
                                           if k not in {"field", "name", "key", "field_name"}}))
                else:
                    raise ValueError("Invalid contract field descriptor")
        else:
            raise ValueError("Invalid contract field group")
        for name, rule in entries:
            if isinstance(rule, dict):
                if rule.get("required") is not False:
                    required.append(name)
                rule = {key: value for key, value in rule.items()
                        if key != "required" or not isinstance(value, bool)}
                if isinstance(properties.get(name), dict):
                    rule = dict(properties[name], **rule)
            else:
                required.append(name)
            properties[name] = rule
    if not all(isinstance(name, str) for name in required):
        raise ValueError("Invalid contract required field")
    return dict(schema, type="object", properties=properties, required=list(dict.fromkeys(required)))


def normalize_rule(rule):
    if isinstance(rule, str):
        if rule.endswith("[]") and rule[:-2] in TYPES:
            return {"type": "array", "items": rule[:-2]}
        return {"type": rule} if rule in TYPES else {}
    if isinstance(rule, list) and all(isinstance(name, str) for name in rule):
        return {"type": "object", "required": rule}
    if isinstance(rule, dict) and rule and not SCHEMA_KEYS.intersection(rule):
        return {"type": "object", "properties": rule, "required": list(rule)}
    return rule


def schema_errors(value, rule, path="$", root=None, depth=0):
    rule = normalize_rule(rule)
    if rule is False:
        return [f"{path}: disallowed by contract"]
    if not isinstance(rule, dict):
        return []
    if depth > 40:
        return [f"{path}: contract nesting exceeds 40"]
    root = rule if root is None else root

    def check(item, shape, place=path):
        return schema_errors(item, shape, place, root, depth + 1)

    issues = []
    if "$ref" in rule:
        ref = rule["$ref"]
        if not isinstance(ref, str) or not (ref == "#" or ref.startswith("#/")):
            return [f"{path}: unsupported contract reference {ref}"]
        target = root
        try:
            for name in ref[2:].split("/") if ref != "#" else ():
                target = target[name.replace("~1", "/").replace("~0", "~")]
        except (KeyError, TypeError):
            return [f"{path}: unknown contract reference {ref}"]
        issues.extend(check(value, target))
    if value is None and rule.get("nullable"):
        return issues
    kinds = rule.get("type", ())
    kinds = [kinds] if isinstance(kinds, str) else kinds
    if kinds and not any(kind in TYPES and isinstance(value, TYPES[kind])
                         and not (kind in {"integer", "number"} and isinstance(value, bool)) for kind in kinds):
        return issues + [f"{path}: expected {', '.join(kinds)}"]
    if "const" in rule and value != rule["const"]:
        issues.append(f"{path}: const mismatch")
    if "enum" in rule and value not in rule["enum"]:
        issues.append(f"{path}: value outside enum")
    for key in ("allOf", "anyOf", "oneOf"):
        if key in rule:
            choices = [check(value, item) for item in rule[key]]
            if key == "allOf":
                issues.extend(issue for choice in choices for issue in choice)
            elif not any(not choice for choice in choices) or (key == "oneOf" and choices.count([]) != 1):
                issues.append(f"{path}: {key} mismatch")
    if "not" in rule and not check(value, rule["not"]):
        issues.append(f"{path}: prohibited value")
    if "if" in rule:
        issues.extend(check(value, rule.get("else" if check(value, rule["if"]) else "then")))
    suffix = {dict: "Properties", list: "Items", str: "Length"}.get(type(value))
    if suffix:
        minimum, maximum = rule.get("min" + suffix), rule.get("max" + suffix)
        if minimum is not None and len(value) < minimum:
            issues.append(f"{path}: min{suffix}={minimum}, got {len(value)}")
        if maximum is not None and len(value) > maximum:
            issues.append(f"{path}: max{suffix}={maximum}, got {len(value)}")
    if isinstance(value, dict):
        for key in rule.get("required", ()):
            if key not in value:
                issues.append(f"{path}.{key}: missing required field")
        for key, dependencies in rule.get("dependentRequired", {}).items():
            if key in value:
                issues.extend(f"{path}.{name}: required with {key}" for name in dependencies if name not in value)
        properties = rule.get("properties", {})
        for name, item in value.items():
            issues.extend(check(item, properties.get(name, rule.get("additionalProperties")), f"{path}.{name}"))
    elif isinstance(value, list):
        prefix = rule.get("prefixItems", [])
        for index, item in enumerate(value):
            issues.extend(check(item, prefix[index] if index < len(prefix) else rule.get("items"), f"{path}[{index}]"))
        if rule.get("uniqueItems"):
            items = {json.dumps(item, sort_keys=True) for item in value}
            if len(items) != len(value):
                issues.append(f"{path}: duplicate item")
    elif isinstance(value, str) and "pattern" in rule and not re.search(rule["pattern"], value):
        issues.append(f"{path}: pattern mismatch")
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        for key, predicate in (
            ("minimum", lambda a, b: a < b), ("maximum", lambda a, b: a > b),
            ("exclusiveMinimum", lambda a, b: a <= b), ("exclusiveMaximum", lambda a, b: a >= b),
        ):
            if key in rule and predicate(value, rule[key]):
                issues.append(f"{path}: {key} violated")
        if "multipleOf" in rule:
            quotient = value / rule["multipleOf"]
            if not math.isclose(quotient, round(quotient), abs_tol=1e-10):
                issues.append(f"{path}: multipleOf violated")
    return issues


def artifact_rules(contract):
    rules = contract.get("artifacts", []) if isinstance(contract, dict) else []
    if isinstance(rules, dict):
        if rules.keys() & {"field", "path", "file", "filename"}:
            rules = [rules]
        else:
            rules = [{"field": name, **(value if isinstance(value, dict) else {"path": value})}
                     for name, value in rules.items()]
    if not isinstance(rules, list):
        raise ValueError("Contract artifacts must be a list or mapping")
    normalized = []
    for rule in rules:
        if isinstance(rule, str):
            rule = {"path": rule} if Path(rule).suffix else {"field": rule}
        if not isinstance(rule, dict):
            raise ValueError("Invalid artifact descriptor")
        normalized.append(rule)
    return normalized


def artifact_errors(contract, result, output):
    issues = []
    for rule in artifact_rules(contract):
        field = rule.get("field")
        expected = rule.get("path") or rule.get("file") or rule.get("filename")
        value = result
        if field:
            for key in field.strip("$.").split("."):
                value = value.get(key) if isinstance(value, dict) else None
        else:
            value = expected
        if value is None:
            if rule.get("required") is False:
                continue
            value = expected
        if expected and field and value != expected:
            issues.append(f"{field}: expected artifact path {expected}")
        for row in (value if isinstance(value, list) and value else [value]):
            try:
                path = local_path(output, row.get("path") if isinstance(row, dict) else row)
                if not path.is_file() or not path.stat().st_size:
                    issues.append(f"{field or expected}: artifact missing or empty")
            except (OSError, ValueError):
                issues.append(f"{field or expected}: invalid or missing artifact path")
    return issues


def svg_xml(data):
    decoded = data.decode("utf-8-sig")
    if not text_ok(decoded) or re.search(r"<!\s*(DOCTYPE|ENTITY)\b", decoded, re.I):
        raise ValueError("XML contains an invalid character or custom declaration")
    return ET.fromstring(data)


def svg_locations(data):
    """Get original byte ranges for XML elements with IDs."""
    svg_xml(data)
    parser = expat.ParserCreate()
    stack, spans = [], {}
    tags = re.compile(rb"""<(?:"[^"]*"|'[^']*'|[^>"'])*>""")

    def start(_tag, attrs):
        index = parser.CurrentByteIndex
        opening = tags.match(data, index)
        stack.append((attrs.get("id"), index, opening.end()))

    def end(_tag):
        identity, index, open_end = stack.pop()
        if identity is not None:
            if identity in spans:
                raise ValueError(f"Duplicate XML ID {identity}")
            end_index = open_end if data[open_end - 2:open_end] == b"/>" else data.index(b">", parser.CurrentByteIndex) + 1
            spans[identity] = (index, end_index)

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.Parse(data, True)
    return spans


def by_id(root):
    items = defaultdict(list)
    for element in root.iter():
        if element.get("id"):
            items[element.get("id")].append(element)
    return dict(items)
