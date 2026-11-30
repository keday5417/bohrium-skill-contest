"""I/O and common Harbor contract forms. Based on the W02 Skill."""
from __future__ import annotations

from collections import defaultdict
import json
import os
from pathlib import Path
import tempfile


def read_json(path):
    def unique(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(f"Duplicate JSON key: {key}")
            obj[key] = value
        return obj

    def invalid(name):
        raise ValueError(f"Invalid JSON constant: {name}")

    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique, parse_constant=invalid)


def atomic_write(path, value, is_json=True, compact=False):
    if is_json:
        value = json.dumps(value, ensure_ascii=False, indent=None if compact else 2,
                           separators=(",", ":") if compact else None, allow_nan=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(value)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def issue(code, detail, **location):
    return {"code": code, "detail": detail, **location}


TYPES = {"object": (dict,), "array": (list,), "string": (str,), "integer": (int,),
         "number": (int, float), "boolean": (bool,), "null": (type(None),)}
WRAPPERS = {"schema", "json_schema", "result_schema", "fields", "direct_fields",
            "required_fields", "required_keys", "output_fields"}
ANNOTATIONS = {"$schema", "$id", "examples", "default", "title", "description", "notes", "$comment"}
CONSTRAINTS = {"type", "enum", "const", "minItems", "minLength", "maxItems"}
STRUCTURE = {"required", "properties", "items", "allOf"} | CONSTRAINTS


def contract_fields(spec, schema=False):
    """Yield (field, definition, required) from wrappers, lists and schema properties."""
    if isinstance(spec, list):
        for row in spec:
            if isinstance(row, str):
                yield row, {}, True
            elif isinstance(row, dict):
                field = row.get("name", row.get("field", row.get("key")))
                if isinstance(field, str):
                    yield field, row.get("schema", {k: v for k, v in row.items()
                                                    if k not in {"name", "field", "key", "required"}}), row.get("required") is not False
                else:
                    yield from contract_fields(row)
    if not isinstance(spec, dict):
        return
    if STRUCTURE & spec.keys():
        required = spec.get("required", [])
        properties = spec.get("properties", {})
        if isinstance(required, list) and isinstance(properties, dict):
            for key in dict.fromkeys([*properties, *(k for k in required if isinstance(k, str))]):
                yield key, properties.get(key, {}), key in required
        if isinstance(spec.get("allOf"), list):
            for rule in spec["allOf"]:
                yield from contract_fields(rule, schema=True)
    for key, value in spec.items():
        if key in WRAPPERS:
            yield from contract_fields(value, key.endswith("schema"))
        elif (not schema and not STRUCTURE & spec.keys() and not WRAPPERS & spec.keys() and key not in ANNOTATIONS
              and not key.startswith("$")):
            yield key, value, not (isinstance(value, dict) and value.get("required") is False)


def inspect(value, spec, path, warnings, errors, schema=False):
    def reject(keyword, reason):
        errors.append(issue("CONTRACT_FIELD_INVALID", reason, path=path, keyword=keyword))

    def review(keyword):
        warnings.append(issue("CONTRACT_REVIEW", f"Inspect contract keyword {keyword}.", path=path))

    if spec is False:
        reject("schema", "Value rejected by false schema.")
    if isinstance(spec, str):
        spec = {"type": spec} if spec in TYPES else {}
    if isinstance(spec, dict):
        if schema or STRUCTURE & spec.keys():
            for key in spec.keys() - STRUCTURE - WRAPPERS - ANNOTATIONS:
                if key != "additionalProperties" or spec[key] is not True:
                    review(key)
        for key in ("required", "properties", "items", "allOf"):
            valid = {"required": (list, bool), "properties": (dict,), "items": (dict, bool), "allOf": (list,)}
            if key in spec and not isinstance(spec[key], valid[key]):
                review(key)
        declared = spec.get("type", [])
        kinds = [declared] if isinstance(declared, str) else declared
        if not isinstance(kinds, list) or any(not isinstance(t, str) or t not in TYPES for t in kinds):
            review("type")
        elif kinds and not any(type(value) in TYPES[kind] for kind in kinds):
            reject("type", f"Expected {'/'.join(kinds)}.")
        if isinstance(spec.get("enum"), list) and value not in spec["enum"]:
            reject("enum", "Value is outside the declared enum.")
        if "const" in spec and value != spec["const"]:
            reject("const", "Value differs from the declared constant.")
        for key, datatype, condition in (("minItems", list, lambda size, limit: size >= limit),
                                         ("maxItems", list, lambda size, limit: size <= limit),
                                         ("minLength", str, lambda size, limit: size >= limit)):
            if key in spec and (type(spec[key]) is not int or spec[key] < 0):
                review(key)
            elif key in spec and (not isinstance(value, datatype) or not condition(len(value), spec[key])):
                reject(key, f"Expected {key} of {spec[key]}.")
        if isinstance(value, list) and isinstance(spec.get("items"), (dict, bool)):
            for index, item in enumerate(value):
                inspect(item, spec["items"], f"{path}[{index}]", warnings, errors, schema=True)
        for key in WRAPPERS & spec.keys():
            inspect(value, spec[key], path, warnings, errors, schema=key.endswith("schema"))
        if isinstance(spec.get("allOf"), list):
            for rule in spec["allOf"]:
                inspect(value, rule, path, warnings, errors, schema=True)
        if WRAPPERS & spec.keys() or isinstance(spec.get("allOf"), list):
            spec = {k: v for k, v in spec.items() if k not in WRAPPERS | {"allOf"}}
            if not spec:
                return
    if isinstance(value, dict):
        for field, definition, required in contract_fields(spec, schema):
            child = f"{path}.{field}"
            if field not in value or value[field] is None or isinstance(value[field], str) and not value[field].strip():
                nullable = definition == "null" or isinstance(definition, dict) and (
                    definition.get("type") == "null" or isinstance(definition.get("type"), list) and "null" in definition["type"]
                    or "const" in definition and definition["const"] is None
                    or isinstance(definition.get("enum"), list) and None in definition["enum"])
                if required and (field not in value or not nullable or value[field] is not None):
                    errors.append(issue("CONTRACT_FIELD_INVALID", "Missing required value.", path=child, keyword="required"))
            if field in value and (definition or definition is False):
                properties = spec.get("properties") if isinstance(spec, dict) else None
                inspect(value[field], definition, child, warnings, errors,
                        schema=isinstance(properties, dict) and field in properties)


RUNTIME_FIELDS = {"case_id", "output_contract", "status", "sources", "uncertainty", "change_records",
                  "stage", "counts", "artifacts"}


def project_contract(result, spec, available):
    required = defaultdict(bool)
    for field, _, mandatory in contract_fields(spec):
        required[field] |= mandatory
    for field, mandatory in required.items():
        if field not in RUNTIME_FIELDS and (field in available or mandatory):
            result[field] = available.get(field)
    return result


def contract_problems(result, spec):
    warnings, errors = [], []
    inspect(result, spec, "$", warnings, errors)
    return warnings, errors
