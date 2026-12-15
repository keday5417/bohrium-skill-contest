"""Validate Harbor output declarations with no schema package or network access."""

from decimal import Decimal, DecimalException
import re


TYPE_ALIASES = {"list": "array", "dict": "object", "str": "string", "int": "integer",
                "float": "number", "bool": "boolean"}


def _number(value):
    return type(value) in {int, float} or isinstance(value, Decimal)


def _integer(value):
    if not _number(value):
        return False
    number = Decimal(str(value))
    return number.is_finite() and number == number.to_integral_value()


TYPE_CHECKS = {"array": lambda v: isinstance(v, list), "object": lambda v: isinstance(v, dict),
               "string": lambda v: isinstance(v, str), "number": _number, "integer": _integer,
               "boolean": lambda v: type(v) is bool, "null": lambda v: v is None}
ENVELOPES = ("result_schema", "json_schema", "schema", "result_json", "result.json", "result",
             "result_fields", "output_fields")
ARTIFACT_FIELDS = ("required_artifacts", "artifacts", "files", "artifact_paths")
ROOT_META = {"description", "title", "format", "notes", "example", "examples", "schema_version",
             "result_file", "required_fields", "required_output_fields", "direct_fields",
             *ARTIFACT_FIELDS, *ENVELOPES}
SCHEMA_MARKERS = {"$schema", "$ref", "type", "properties", "patternProperties", "additionalProperties",
                  "allOf", "anyOf", "oneOf"}
ANNOTATIONS = {"$schema", "$id", "$anchor", "$defs", "definitions", "$comment", "description",
               "title", "format", "examples", "example", "default", "deprecated", "readOnly", "writeOnly",
               "contentMediaType", "contentEncoding", "contentSchema"}
SCHEMA_KEYS = ANNOTATIONS | {
    "type", "required", "properties", "patternProperties", "additionalProperties", "propertyNames",
    "dependentRequired", "dependentSchemas", "dependencies", "minProperties", "maxProperties",
    "items", "prefixItems", "additionalItems", "contains", "minContains", "maxContains", "uniqueItems",
    "minItems", "maxItems", "minLength", "maxLength", "pattern", "minimum", "maximum",
    "exclusiveMinimum", "exclusiveMaximum", "multipleOf", "nullable", "enum", "const", "$ref",
    "allOf", "anyOf", "oneOf", "not", "if", "then", "else",
}


def _rule(spec):
    if isinstance(spec, str):
        kind = TYPE_ALIASES.get(spec, spec)
        return {"type": kind} if kind in TYPE_CHECKS else {"description": spec}
    if isinstance(spec, dict):
        result = dict(spec)
        kind = result.get("type")
        if isinstance(kind, str):
            result["type"] = TYPE_ALIASES.get(kind, kind)
        return result
    if isinstance(spec, bool) or spec is None:
        return {}
    raise ValueError(f"Unsupported field descriptor: {type(spec).__name__}")


def _field_map(fields):
    properties = {}
    names = []
    if isinstance(fields, dict):
        entries = list(fields.items())
    elif isinstance(fields, list):
        entries = []
        for field in fields:
            if isinstance(field, str):
                entries.append((field, None))
            elif isinstance(field, dict):
                name = field.get("name", field.get("field", field.get("key")))
                entries.append((name, {key: value for key, value in field.items()
                                       if key not in {"name", "field", "key"}}))
            else:
                raise ValueError("Field declarations must have string names")
    else:
        raise ValueError("Field declarations must be a list or object")
    for name, spec in entries:
        if not isinstance(name, str) or not name.strip() or name in properties:
            raise ValueError("Missing or duplicate field name")
        optional = spec is False
        if isinstance(spec, dict) and isinstance(spec.get("required"), bool):
            optional = not spec["required"]
            spec = {key: value for key, value in spec.items() if key != "required"}
        properties[name] = _rule(spec)
        if not optional:
            names.append(name)
    return {"type": "object", "properties": properties, "required": names}


def normalize(contract):
    if contract is None or contract == {} or contract == []:
        return {}
    if isinstance(contract, list):
        return _field_map(contract)
    if not isinstance(contract, dict):
        raise ValueError("The output contract must be an object or field-name list")
    for key in ENVELOPES:
        if isinstance(contract.get(key), (dict, list, bool)):
            wrapped = contract[key]
            result = normalize(wrapped) if not isinstance(wrapped, bool) else wrapped
            break
    else:
        if "fields" in contract:
            result = _field_map(contract["fields"])
        elif set(contract) & SCHEMA_MARKERS:
            result = {key: value for key, value in contract.items() if key not in ROOT_META}
        else:
            result = _field_map({key: value for key, value in contract.items()
                                 if key not in ROOT_META | {"required"}})
    if "direct_fields" in contract and isinstance(result, dict):
        direct = _field_map(contract["direct_fields"])
        result = {**result, "type": result.get("type", "object"),
                  "properties": {**direct["properties"], **result.get("properties", {})},
                  "required": list(dict.fromkeys([*result.get("required", []), *direct["required"]]))}
    for field in ("required", "required_fields", "required_output_fields"):
        if field in contract and isinstance(result, dict):
            nested = result.get("required", [])
            requested = contract[field]
            if not isinstance(requested, list) or not all(isinstance(key, str) for key in requested):
                raise ValueError("Required field names must form an array of strings")
            if field != "required" or "fields" in contract:
                result = {**result, "required": list(dict.fromkeys(requested))}
            else:
                result = {**result, "required": list(dict.fromkeys([*nested, *requested]))}
    return result


def _pointer(schema, reference):
    if reference == "#":
        return schema
    if not isinstance(reference, str) or not reference.startswith("#/"):
        raise ValueError("Output schema references must be local JSON Pointers")
    for raw in reference[2:].split("/"):
        name = raw.replace("~1", "/").replace("~0", "~")
        schema = schema[int(name)] if isinstance(schema, list) else schema[name]
    return schema


def _equal(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if _number(a) and _number(b):
        return Decimal(str(a)) == Decimal(str(b))
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_equal(item, b[key]) for key, item in a.items())
    return a == b


def _check(value, rule, schema, where="$", depth=0, active=()):
    if rule is True:
        return []
    if rule is False:
        return [f"{where}: value is disallowed"]
    if not isinstance(rule, dict) or depth > 70:
        raise ValueError(f"Invalid or excessively nested schema at {where}")
    errors = []

    def report(message):
        errors.append(f"{where}: {message}")

    def check(item, subrule, path=where):
        return _check(item, subrule, schema, path, depth + 1, (*active, (id(rule), where)))

    unsupported = rule.keys() - SCHEMA_KEYS
    if unsupported:
        report("unsupported contract assertions " + ", ".join(sorted(unsupported)))
    if "$ref" in rule:
        target = _pointer(schema, rule["$ref"])
        if target is not rule and (id(target), where) not in active:
            errors.extend(check(value, target))
    if rule.get("nullable") is True and value is None:
        return errors
    if "type" in rule:
        kinds = rule["type"] if isinstance(rule["type"], list) else [rule["type"]]
        kinds = [TYPE_ALIASES.get(kind, kind) for kind in kinds]
        if not kinds or any(kind not in TYPE_CHECKS for kind in kinds):
            raise ValueError(f"Unknown schema type at {where}")
        if not any(TYPE_CHECKS[kind](value) for kind in kinds):
            report("expected " + " or ".join(kinds))
            return errors
    if "const" in rule and not _equal(value, rule["const"]):
        report("violates const")
    if "enum" in rule and not any(_equal(value, option) for option in rule["enum"]):
        report("violates enum")
    subtype = "Items" if isinstance(value, list) else "Properties" if isinstance(value, dict) else "Length"
    if isinstance(value, (list, dict, str)):
        for prefix in ("min", "max"):
            key = prefix + subtype
            if key in rule:
                limit = rule[key]
                if type(limit) is not int or limit < 0:
                    raise ValueError(f"Invalid {key} at {where}")
                if prefix == "min" and len(value) < limit or prefix == "max" and len(value) > limit:
                    report(f"violates {key}={limit}, actual {len(value)}")
    if isinstance(value, dict):
        required = rule.get("required", [])
        if not isinstance(required, list) or not all(isinstance(key, str) for key in required):
            raise ValueError(f"Invalid required array at {where}")
        for key in required:
            if key not in value:
                report(f"missing required field {key}")
        properties = rule.get("properties", {})
        patterns = rule.get("patternProperties", {})
        for name, item in value.items():
            path = f"{where}.{name}"
            matches = [spec for pattern, spec in patterns.items() if re.search(pattern, name)]
            if name in properties:
                matches.append(properties[name])
            for spec in matches or [rule.get("additionalProperties", True)]:
                errors.extend(check(item, spec, path))
            if "propertyNames" in rule:
                errors.extend(check(name, rule["propertyNames"], path))
        for kind in ("dependentRequired", "dependentSchemas", "dependencies"):
            for name, condition in rule.get(kind, {}).items():
                if name in value:
                    if isinstance(condition, list):
                        for field in condition:
                            if field not in value:
                                report(f"{name} also requires {field}")
                    else:
                        errors.extend(check(value, condition))
    elif isinstance(value, list):
        items = rule.get("items", True)
        prefix = rule.get("prefixItems", [])
        if isinstance(items, list):
            prefix, items = items, rule.get("additionalItems", True)
        for index, item in enumerate(value):
            errors.extend(check(item, prefix[index] if index < len(prefix) else items, f"{where}[{index}]"))
        if rule.get("uniqueItems") and any(_equal(item, other) for index, item in enumerate(value)
                                            for other in value[:index]):
            report("array entries are not unique")
        if "contains" in rule:
            count = sum(not check(item, rule["contains"], f"{where}[{index}]")
                        for index, item in enumerate(value))
            if not rule.get("minContains", 1) <= count <= rule.get("maxContains", len(value)):
                report("violates contains count")
    elif isinstance(value, str):
        if "pattern" in rule and not re.search(rule["pattern"], value):
            report("violates pattern")
    elif _number(value):
        number = Decimal(str(value))
        for key, failed in (("minimum", lambda bound: number < bound),
                            ("maximum", lambda bound: number > bound),
                            ("exclusiveMinimum", lambda bound: number <= bound),
                            ("exclusiveMaximum", lambda bound: number >= bound)):
            if key in rule and failed(Decimal(str(rule[key]))):
                report(f"violates {key}")
        if "multipleOf" in rule:
            divisor = Decimal(str(rule["multipleOf"]))
            if divisor <= 0:
                raise ValueError("multipleOf must be positive")
            if number % divisor:
                report("violates multipleOf")
    for clause in rule.get("allOf", []):
        errors.extend(check(value, clause))
    for keyword in ("anyOf", "oneOf"):
        if keyword in rule:
            count = sum(not check(value, clause) for clause in rule[keyword])
            if count == 0 or keyword == "oneOf" and count != 1:
                report(f"fails {keyword}")
    if "not" in rule and not check(value, rule["not"]):
        report("matches an excluded schema")
    if "if" in rule:
        branch = "else" if check(value, rule["if"]) else "then"
        if branch in rule:
            errors.extend(check(value, rule[branch]))
    return errors


def validate_contract(result, contract):
    try:
        rule = normalize(contract)
        return _check(result, rule, rule)
    except (ValueError, TypeError, KeyError, AttributeError, IndexError, OverflowError, RecursionError,
            DecimalException, re.error) as exc:
        return [f"$: invalid output_contract ({exc})"]


def required_artifacts(contract, result=None):
    if not isinstance(contract, dict):
        return []
    paths = []
    for field in ARTIFACT_FIELDS:
        declarations = contract.get(field, [])
        if isinstance(declarations, str):
            declarations = [declarations]
        if isinstance(declarations, dict):
            if declarations.keys() & {"path", "filename", "name", "field"}:
                declarations = [declarations]
            else:
                declarations = [
                    {"path": key if not isinstance(item, str) else item,
                     **(item if isinstance(item, dict) else {"required": item is not False})}
                    for key, item in declarations.items()
                ]
        if isinstance(declarations, list):
            for item in declarations:
                if isinstance(item, str):
                    path, required = item, field == "required_artifacts"
                elif isinstance(item, dict):
                    path = item.get("path", item.get("filename", item.get("name")))
                    required = item.get("required", field == "required_artifacts")
                    if path is None and "field" in item and isinstance(result, dict):
                        value = result.get(item["field"])
                        names = value if isinstance(value, list) else [value]
                        paths.extend(name for name in names if isinstance(name, str) and name)
                        if required and not value:
                            raise ValueError(f"Required artifact field {item['field']} has no file path")
                else:
                    continue
                if required and isinstance(path, str) and path:
                    paths.append(path)
    return list(dict.fromkeys(paths))
