"""Harbor result validation and bounded, atomic file operations."""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
import xml.etree.ElementTree as ET


FORBIDDEN_KEY = "unit" + "_id"
CORE_FIELDS = {"case_id", "status", "sources", "uncertainty", "change_records"}
FIELD_MAPS = {"fields", "direct_fields", "output_fields", "required_fields", "required_keys"}
SCHEMA_KEYS = set((
    "$schema $id $defs definitions $ref title description default examples type properties required "
    "items prefixItems additionalProperties enum const pattern format minimum maximum exclusiveMinimum "
    "exclusiveMaximum multipleOf minItems maxItems uniqueItems minLength maxLength minProperties "
    "maxProperties allOf anyOf oneOf not if then else dependentRequired nullable"
).split())
JSON_TYPES = {
    "object": dict, "array": list, "string": str, "integer": int,
    "number": (int, float), "boolean": bool, "null": type(None),
}


def read_json(path: Path):
    def invalid(value):
        raise ValueError(f"{path.name}: non-finite JSON number {value}")

    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"{path.name}: duplicate JSON key {key!r}")
            result[key] = value
        return result

    return json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=invalid, object_pairs_hook=unique)


def json_errors(value, at="$"):
    errors = []
    if isinstance(value, dict):
        for key, item in value.items():
            if key == FORBIDDEN_KEY:
                errors.append(f"{at}: prohibited field name")
            errors.extend(json_errors(key, at))
            errors.extend(json_errors(item, f"{at}.{key}" if key != FORBIDDEN_KEY else at))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            errors.extend(json_errors(item, f"{at}[{index}]"))
    elif isinstance(value, str):
        if any(ord(ch) == 0xFFFD or 0xD800 <= ord(ch) <= 0xDFFF
               or 0xE000 <= ord(ch) <= 0xF8FF or (ord(ch) < 32 and ch not in "\t\n\r") for ch in value):
            errors.append(f"{at}: invalid or private-use text character")
    elif isinstance(value, float) and not math.isfinite(value):
        errors.append(f"{at}: non-finite number")
    return errors


def write_bytes(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as stream:
        try:
            stream.write(data)
            stream.close()
            os.replace(stream.name, path)
        finally:
            if os.path.exists(stream.name):
                os.unlink(stream.name)


def write_json(path: Path, value):
    issues = json_errors(value)
    if issues:
        raise ValueError("; ".join(issues))
    write_bytes(path, (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8"))


def xml_bytes(root):
    return ET.tostring(root, encoding="utf-8", xml_declaration=True) + b"\n"


def parse_xml(path: Path):
    return parse_xml_bytes(path.read_bytes())


def parse_xml_bytes(data):
    if len(data) > 16_000_000:
        raise ValueError("XML exceeds the 16 MB figure limit")
    text = data.decode("utf-8-sig")
    if "ï¿½" in text or "\ufffd" in text:
        raise ValueError("XML contains a replacement character")
    if re.search(r"<!\s*ENTITY\b|<!DOCTYPE[^>]*\[", text, re.I):
        raise ValueError("XML declarations for custom entities and DTDs are unsupported")
    return ET.fromstring(data)


def fingerprint(path: Path):
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        size = 0
        for block in iter(lambda: stream.read(65536), b""):
            digest.update(block)
            size += len(block)
    return {"sha256": digest.hexdigest(), "bytes": size}


def artifact_path(directory, relative):
    if not isinstance(relative, str) or not relative or "\\" in relative or "\x00" in relative:
        raise ValueError("artifact path must be a local relative path")
    path = Path(relative)
    if path.is_absolute():
        try:
            path = path.relative_to(directory.resolve())
        except ValueError:
            raise ValueError("artifact path leaves output directory") from None
    if ".." in path.parts or not path.parts:
        raise ValueError("artifact path leaves output directory")
    destination = directory.joinpath(path)
    if directory.resolve() not in destination.resolve().parents:
        raise ValueError("artifact path leaves output directory")
    return destination


def contract_schema(contract):
    if isinstance(contract, list):
        contract = {"direct_fields": contract}
    if not isinstance(contract, dict):
        raise ValueError("output_contract must be an object or field list")
    wrapped = contract.get("json_schema", contract.get("schema"))
    root = dict(wrapped) if isinstance(wrapped, dict) else {
        key: value for key, value in contract.items() if key in SCHEMA_KEYS
    }
    properties = dict(root.get("properties", {}))
    required = list(root.get("required", []))
    flat = {
        key: value for key, value in contract.items()
        if key not in SCHEMA_KEYS | FIELD_MAPS | {
            "artifacts", "schema", "json_schema", "version", "notes", "instructions", "file", "path",
        }
    }
    for group in [flat] + [contract[key] for key in contract if key in FIELD_MAPS]:
        if isinstance(group, dict):
            for field, rule in group.items():
                if field in properties and isinstance(properties[field], dict) and isinstance(rule, dict):
                    properties[field] = {**properties[field], **rule}
                else:
                    properties[field] = rule
                if not isinstance(rule, dict) or rule.get("required") is not False:
                    required.append(field)
        elif isinstance(group, list):
            for entry in group:
                if isinstance(entry, str):
                    required.append(entry)
                elif isinstance(entry, dict):
                    field = next((entry[key] for key in ("field", "name", "key", "field_name")
                                  if isinstance(entry.get(key), str)), None)
                    if not field:
                        raise ValueError("output_contract field descriptor has no field name")
                    properties[field] = {key: value for key, value in entry.items()
                                         if key not in {"field", "name", "key", "field_name"}}
                    if entry.get("required") is not False:
                        required.append(field)
                else:
                    raise ValueError("output_contract field names must be strings")
        else:
            raise ValueError("output_contract field group must be an object or array")
    if not all(isinstance(key, str) for key in required):
        raise ValueError("output_contract required fields must be strings")
    root.update(type="object", properties=properties, required=list(dict.fromkeys(required)))
    return root


def normalized_schema(rule):
    if isinstance(rule, str):
        if rule.endswith("[]") and rule[:-2] in JSON_TYPES:
            return {"type": "array", "items": rule[:-2]}
        return {"type": rule} if rule in JSON_TYPES else {}
    if isinstance(rule, list) and all(isinstance(key, str) for key in rule):
        return {"type": "object", "required": rule}
    if isinstance(rule, dict) and rule and not (rule.keys() & (SCHEMA_KEYS | {"field", "name", "key"})):
        return {"type": "object", "properties": rule, "required": list(rule)}
    return rule


def schema_errors(value, rule, at="$", root=None, depth=0):
    rule = normalized_schema(rule)
    if depth > 48:
        return [f"{at}: contract nesting limit exceeded"]
    if rule is False:
        return [f"{at}: contract disallows value"]
    if not isinstance(rule, dict):
        return []
    root = rule if root is None else root

    def check(item, requirement, location=at):
        return schema_errors(item, requirement, location, root, depth + 1)

    errors = []
    if "$ref" in rule:
        ref = rule["$ref"]
        if not isinstance(ref, str) or not (ref == "#" or ref.startswith("#/")):
            return [f"{at}: unsupported nonlocal schema reference"]
        definition = root
        try:
            if ref != "#":
                for token in ref[2:].split("/"):
                    definition = definition[token.replace("~1", "/").replace("~0", "~")]
        except (TypeError, KeyError):
            return [f"{at}: undefined contract reference {ref}"]
        errors.extend(check(value, definition))
    if value is None and rule.get("nullable"):
        return errors
    kinds = rule.get("type", [])
    kinds = [kinds] if isinstance(kinds, str) else kinds
    if kinds and not any(
        kind in JSON_TYPES and isinstance(value, JSON_TYPES[kind])
        and not (kind in {"number", "integer"} and isinstance(value, bool))
        for kind in kinds
    ):
        return [*errors, f"{at}: expected {kinds}, got {type(value).__name__}"]
    if "const" in rule and value != rule["const"]:
        errors.append(f"{at}: const mismatch")
    if "enum" in rule and value not in rule["enum"]:
        errors.append(f"{at}: value outside enum")
    for operator in ("allOf", "anyOf", "oneOf"):
        if operator in rule:
            options = [check(value, item) for item in rule[operator]]
            valid = sum(not item for item in options)
            if operator == "allOf":
                errors.extend(error for option in options for error in option)
            elif valid == 0 or (operator == "oneOf" and valid != 1):
                errors.append(f"{at}: {operator} mismatch")
    if "not" in rule and not check(value, rule["not"]):
        errors.append(f"{at}: prohibited value matched")
    if "if" in rule:
        branch = "else" if check(value, rule["if"]) else "then"
        errors.extend(check(value, rule.get(branch)))
    suffix = {list: "Items", dict: "Properties", str: "Length"}.get(type(value))
    if suffix:
        for prefix, predicate in (("min", lambda a, b: a < b), ("max", lambda a, b: a > b)):
            key = prefix + suffix
            if key in rule and predicate(len(value), rule[key]):
                errors.append(f"{at}: {key}={rule[key]} violated (got {len(value)})")
    if isinstance(value, dict):
        properties = rule.get("properties", {})
        for field in rule.get("required", []) if isinstance(rule.get("required", []), list) else []:
            if field not in value:
                errors.append(f"{at}.{field}: missing required field")
        for field, dependencies in rule.get("dependentRequired", {}).items():
            if field in value:
                errors.extend(f"{at}.{key}: required with {field}" for key in dependencies if key not in value)
        for field, item in value.items():
            errors.extend(check(item, properties.get(field, rule.get("additionalProperties")), f"{at}.{field}"))
    elif isinstance(value, list):
        leading = rule.get("prefixItems", [])
        for index, item in enumerate(value):
            spec = leading[index] if index < len(leading) else rule.get("items")
            errors.extend(check(item, spec, f"{at}[{index}]"))
        if rule.get("uniqueItems"):
            serialized = {json.dumps(item, sort_keys=True, ensure_ascii=False) for item in value}
            if len(serialized) != len(value):
                errors.append(f"{at}: uniqueItems violated")
    elif isinstance(value, str) and "pattern" in rule:
        if re.search(rule["pattern"], value) is None:
            errors.append(f"{at}: pattern mismatch")
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        for key, predicate in (
            ("minimum", lambda a, b: a < b), ("maximum", lambda a, b: a > b),
            ("exclusiveMinimum", lambda a, b: a <= b), ("exclusiveMaximum", lambda a, b: a >= b),
        ):
            if key in rule and predicate(value, rule[key]):
                errors.append(f"{at}: {key} violated")
        if "multipleOf" in rule:
            quotient = value / rule["multipleOf"]
            if not math.isclose(quotient, round(quotient), abs_tol=1e-10):
                errors.append(f"{at}: multipleOf violated")
    return errors


def contract_artifacts(contract, result, output):
    entries = contract.get("artifacts", []) if isinstance(contract, dict) else []
    if isinstance(entries, dict):
        if entries.keys() & {"field", "path", "file", "filename"}:
            entries = [entries]
        else:
            entries = [{"field": key, **(value if isinstance(value, dict) else {})}
                       for key, value in entries.items()]
    if not isinstance(entries, list):
        return ["output_contract.artifacts: expected artifact declarations"]
    errors = []
    for entry in entries:
        if isinstance(entry, str):
            entry = {"path": entry} if Path(entry).suffix else {"field": entry}
        if not isinstance(entry, dict):
            errors.append("output_contract.artifacts: invalid artifact descriptor")
            continue
        if entry.get("required") is False and entry.get("field") not in result:
            continue
        field = entry.get("field")
        value = entry.get("path") or entry.get("file") or entry.get("filename")
        if field:
            located = result
            for segment in field.strip("$.").split("."):
                located = located.get(segment) if isinstance(located, dict) else None
            if located is None and value is None:
                errors.append(f"output_contract.artifacts: missing {field}")
                continue
            if located is not None:
                if value is not None and located != value:
                    errors.append(f"output_contract.artifacts: {field} does not match declared path")
                value = located
        values = value if isinstance(value, list) else [value]
        if not values:
            errors.append(f"output_contract.artifacts: empty {field or 'artifact path'}")
        for item in values:
            if isinstance(item, dict):
                item = item.get("path")
            try:
                path = artifact_path(output, item)
                if not path.is_file() or not path.stat().st_size:
                    errors.append(f"output_contract.artifacts: missing or empty {item}")
            except (TypeError, ValueError):
                errors.append(f"output_contract.artifacts: invalid path for {field or item}")
    return errors


def result_errors(result, case, output):
    errors = json_errors(result)
    if not isinstance(result, dict):
        return [*errors, "result.json must contain an object"]
    expected_id = case.get("case_id")
    if not isinstance(expected_id, str) or not expected_id.strip() or result.get("case_id") != expected_id:
        errors.append("result.json: case_id is missing or does not match case.json")
    for key in sorted(CORE_FIELDS - result.keys()):
        errors.append(f"result.json: missing {key}")
    if result.get("status") not in {"success", "partial", "failed"}:
        errors.append("result.json: invalid status")
    for key in ("sources", "uncertainty", "change_records"):
        if not isinstance(result.get(key), list):
            errors.append(f"result.json: {key} must be an array")
    if result.get("status") in {"partial", "failed"} and not result.get("uncertainty"):
        errors.append("result.json: incomplete status requires uncertainty")
    contract = case.get("output_contract", {})
    errors.extend(json_errors(contract, "$.output_contract"))
    errors.extend(schema_errors(result, contract_schema(contract)))
    errors.extend(contract_artifacts(contract, result, output))
    return errors
