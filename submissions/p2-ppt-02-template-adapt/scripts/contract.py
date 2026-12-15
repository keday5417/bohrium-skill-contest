"""Normalize Harbor output declarations and validate concrete assertions using the standard library."""

import re


METADATA = {"description", "files", "artifacts", "artifact_paths", "required_artifacts", "format", "example", "examples",
            "schema_version", "title", "result_file", "notes", "result_json", "required_fields", "required_output_fields"}
REPORT_NAME = "adaptation_report.json"
RUNTIME_REQUIRED = {"case_id", "status", "sources", "uncertainty", "change_records"}
SCHEMA_TYPES = {"object", "array", "string", "integer", "number", "boolean", "null"}
WRAPPERS = ("result_schema", "json_schema", "schema", "result_fields", "result", "result.json", "result_json")
COUNTS = {"minItems", "maxItems", "minLength", "maxLength", "minProperties", "maxProperties"}
ANNOTATIONS = {"title", "description", "default", "examples", "example", "deprecated", "readOnly", "writeOnly",
               "$schema", "$id", "$defs", "definitions", "$comment", "format", "contentMediaType", "contentEncoding"}
RULES = ANNOTATIONS | COUNTS | {
    "type", "required", "properties", "patternProperties", "additionalProperties", "dependentRequired", "propertyNames",
    "items", "prefixItems", "additionalItems", "contains", "minContains", "maxContains", "uniqueItems", "pattern",
    "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf", "enum", "const",
    "$ref", "allOf", "anyOf", "oneOf", "not", "if", "then", "else", "nullable", "dependentSchemas", "dependencies",
}


def field_rule(value):
    if isinstance(value, str):
        names = {"list": "array", "dict": "object", "str": "string", "int": "integer", "bool": "boolean"}
        kind = names.get(value, value)
        return {"type": kind} if kind in SCHEMA_TYPES else {}
    if isinstance(value, (dict, bool)):
        return value
    return {}


def normalize(contract):
    if contract is None or contract == {} or contract == []:
        return {}
    if isinstance(contract, list):
        fields = {}
        required = []
        for field in contract:
            if isinstance(field, str):
                name, spec = field, {}
            elif isinstance(field, dict):
                name = field.get("name", field.get("field", field.get("key")))
                spec = {key: value for key, value in field.items() if key not in {"name", "field", "key", "required"}}
            else:
                raise ValueError("Malformed output field entry")
            if not isinstance(name, str) or not name.strip() or name in fields:
                raise ValueError("Missing or duplicate field name in output contract")
            fields[name] = field_rule(spec)
            if not isinstance(field, dict) or field.get("required") is not False:
                required.append(name)
        return {"type": "object", "properties": fields, "required": required}
    if not isinstance(contract, dict):
        raise ValueError("Unsupported output contract declaration")
    for key in WRAPPERS:
        if isinstance(contract.get(key), (dict, list)):
            return normalize(contract[key])
    required = contract.get("required_fields", contract.get("required_output_fields"))
    if "fields" in contract:
        fields = contract["fields"]
        if isinstance(fields, list):
            rule = normalize(fields)
        elif isinstance(fields, dict):
            rule = mapped_fields(fields)
        else:
            raise ValueError("Malformed output_contract.fields")
        if required is not None:
            rule["required"] = required
        return rule
    if {"properties", "$ref", "allOf", "oneOf", "anyOf", "type", "$schema"} & contract.keys():
        rule = {key: value for key, value in contract.items() if key not in METADATA}
    else:
        rule = mapped_fields({key: spec for key, spec in contract.items() if key not in METADATA | {"required"}})
    if "required" in contract or required is not None:
        rule["required"] = contract.get("required", required)
    return rule


def mapped_fields(fields):
    properties = {}
    keys = []
    for key, spec in fields.items():
        if isinstance(spec, dict) and isinstance(spec.get("required"), bool):
            if spec["required"]:
                keys.append(key)
            spec = {field: item for field, item in spec.items() if field != "required"}
        else:
            keys.append(key)
        properties[key] = field_rule(spec)
    return {"type": "object", "properties": properties, "required": keys}


def resolve(root, path):
    if path == "#":
        return root
    if not isinstance(path, str) or not path.startswith("#/"):
        raise ValueError("Only local, JSON Pointer contract references are supported")
    rule = root
    for key in path[2:].split("/"):
        part = key.replace("~1", "/").replace("~0", "~")
        rule = rule[int(part)] if isinstance(rule, list) else rule[part]
    return rule


def value_type(value, type_id):
    return {"object": isinstance(value, dict), "array": isinstance(value, list),
            "string": isinstance(value, str), "integer": type(value) is int or type(value) is float and value.is_integer(),
            "number": type(value) in {float, int}, "boolean": type(value) is bool, "null": value is None}[type_id]


def equal(left, right):
    if type(left) is bool or type(right) is bool:
        return type(left) is type(right) and left == right
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(equal(left[key], right[key]) for key in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(equal(a, b) for a, b in zip(left, right))
    return left == right


def check(value, rule, root, where="$", active=()):
    if rule is True:
        return []
    if rule is False:
        return [f"{where}: value is disallowed"]
    if not isinstance(rule, dict) or len(active) > 90:
        raise ValueError(f"Invalid or excessively recursive schema at {where}")
    errors = []

    def reject(message):
        errors.append(f"{where}: {message}")

    def sub(item, spec, path=where):
        return check(item, spec, root, path, (*active, (id(rule), where)))

    unknown = set(rule) - RULES
    if unknown:
        reject(f"unsupported contract assertions {', '.join(sorted(unknown))}")
    if "$ref" in rule:
        target = resolve(root, rule["$ref"])
        if (id(target), where) not in active and target is not rule:
            errors.extend(sub(value, target))
    if value is None and rule.get("nullable") is True:
        return errors
    if "type" in rule:
        types = rule["type"] if isinstance(rule["type"], list) else [rule["type"]]
        if not types or not any(value_type(value, kind) for kind in types):
            return [*errors, f"{where}: expected {types}"]
    if "const" in rule and not equal(value, rule["const"]):
        reject("const mismatch")
    if "enum" in rule and not any(equal(value, item) for item in rule["enum"]):
        reject("not an allowed enum value")

    def limits(noun, amount):
        for prefix, predicate in (("min", lambda a, b: a < b), ("max", lambda a, b: a > b)):
            key = prefix + noun
            if key in rule:
                limit = rule[key]
                if type(limit) is not int or limit < 0:
                    raise ValueError(f"Invalid {key} assertion at {where}")
                if predicate(amount, limit):
                    reject(f"violates {key}={limit} (actual {amount})")

    if isinstance(value, dict):
        limits("Properties", len(value))
        required = rule.get("required", [])
        if not isinstance(required, list) or any(not isinstance(key, str) for key in required):
            raise ValueError(f"Invalid required field list at {where}")
        for key in required:
            if key not in value:
                reject(f"missing required field {key}")
        properties = rule.get("properties", {})
        patterns = rule.get("patternProperties", {})
        for key, item in value.items():
            path = f"{where}.{key}"
            handled = key in properties
            if handled:
                errors.extend(sub(item, properties[key], path))
            for pattern, spec in patterns.items():
                if re.search(pattern, key):
                    errors.extend(sub(item, spec, path))
                    handled = True
            if not handled:
                errors.extend(sub(item, rule.get("additionalProperties", True), path))
            if "propertyNames" in rule:
                errors.extend(sub(key, rule["propertyNames"], path))
        for field in ("dependencies", "dependentRequired", "dependentSchemas"):
            for key, dependent in rule.get(field, {}).items():
                if key in value:
                    if isinstance(dependent, list):
                        for name in dependent:
                            if name not in value:
                                reject(f"field {key} also requires {name}")
                    else:
                        errors.extend(sub(value, dependent))
    elif isinstance(value, list):
        limits("Items", len(value))
        if rule.get("uniqueItems") and any(equal(item, other) for index, item in enumerate(value) for other in value[:index]):
            reject("duplicate array entries")
        prefix = rule.get("prefixItems", [])
        items = rule.get("items", True)
        if isinstance(items, list):
            prefix, items = items, rule.get("additionalItems", True)
        for index, item in enumerate(value):
            errors.extend(sub(item, prefix[index] if index < len(prefix) else items, f"{where}[{index}]"))
        if "contains" in rule:
            count = sum(not sub(item, rule["contains"], f"{where}[{index}]") for index, item in enumerate(value))
            if count < rule.get("minContains", 1) or count > rule.get("maxContains", len(value)):
                reject("contains count outside contract bounds")
    elif isinstance(value, str):
        limits("Length", len(value))
        if "pattern" in rule and not re.search(rule["pattern"], value):
            reject("string pattern mismatch")
    elif type(value) in {int, float}:
        for key, fails in (("minimum", lambda x: value < x), ("maximum", lambda x: value > x),
                           ("exclusiveMinimum", lambda x: value <= x), ("exclusiveMaximum", lambda x: value >= x)):
            if key in rule and fails(rule[key]):
                reject(f"violates {key}")
        if "multipleOf" in rule:
            unit = rule["multipleOf"]
            if unit <= 0 or abs(value / unit - round(value / unit)) > 1e-9:
                reject("violates multipleOf")
    for item in rule.get("allOf", []):
        errors.extend(sub(value, item))
    for keyword in ("anyOf", "oneOf"):
        if keyword in rule:
            count = sum(not sub(value, item) for item in rule[keyword])
            if count == 0 or keyword == "oneOf" and count != 1:
                reject(f"fails {keyword}")
    if "not" in rule and not sub(value, rule["not"]):
        reject("matches prohibited schema")
    if "if" in rule:
        branch = "then" if not sub(value, rule["if"]) else "else"
        if branch in rule:
            errors.extend(sub(value, rule[branch]))
    return errors


def errors_for(result, contract):
    try:
        rule = normalize(contract)
        return check(result, rule, rule)
    except (ValueError, TypeError, KeyError, OverflowError, ZeroDivisionError, RecursionError, re.error) as exc:
        return [f"$: invalid output contract ({exc})"]


_ALIASES = {
    "slides": "slide_records", "pages": "slide_records", "deck_structure": "slide_records",
    "page_structure": "slide_records", "slide_structure": "slide_records", "slide_outline": "slide_records",
    "page_records": "slide_records", "slide_plan": "slide_records", "slides_detail": "slide_records",
    "page_evidence": "page_evidence_map", "slide_evidence_map": "page_evidence_map",
    "page_evidence_records": "page_evidence_map", "slide_evidence_records": "page_evidence_map",
    "evidence_mapping": "evidence_map", "evidence_records": "evidence_map", "evidence": "evidence_map",
    "layout_mapping": "layout_mapping_records", "template_mapping": "layout_mapping_records",
    "layout_map": "layout_mapping_records", "template_mapping_records": "layout_mapping_records",
    "layout_fallbacks": "layout_fallback_records", "template_adaptation": "template_report",
    "template_notes": "template_report", "template_application": "template_report",
    "template_check": "template_report", "template_checks": "template_report",
    "pdf": "pdf_path", "export_pdf": "pdf_path", "rendered_pdf": "pdf_path", "pdf_file": "pdf_path",
    "export_pdf_path": "pdf_path", "rendered_pdf_path": "pdf_path",
    "pptx": "pptx_path", "editable_pptx": "pptx_path", "editable_presentation": "pptx_path",
    "pptx_file": "pptx_path", "presentation_file": "pptx_path", "deck_path": "pptx_path",
    "presentation_path": "pptx_path", "output_pptx": "pptx_path", "deck_file": "pptx_path",
    "editable_pptx_path": "pptx_path", "presentation_pptx": "pptx_path",
    "previews": "preview_paths", "thumbnails": "preview_paths", "png_previews": "preview_paths",
    "slide_previews": "preview_paths", "preview_images": "preview_paths",
    "exports": "artifacts", "artifact_paths": "artifacts", "output_artifacts": "artifacts",
    "rendering": "render_report", "rendering_report": "render_report", "export_report": "render_report", "render_checks": "render_report",
    "visual_checks": "render_report", "version_log": "change_records", "changes": "change_records",
    "deviation_records": "page_deviation_records", "warnings": "uncertainty", "limitations": "uncertainty",
    "input_files": "sources", "source_files": "sources", "reference_sources": "sources",
    "talk_track": "speaker_notes", "notes": "speaker_notes", "notes_records": "speaker_notes",
    "figure_map": "figure_records", "figure_references": "figure_records", "figures": "figure_records",
    "layout_checks": "static_report", "validation": "static_report", "verification": "static_report",
    "font_check": "font_report", "font_audit": "font_report",
}


def canonical_name(name):
    return _ALIASES.get(name.casefold().replace("-", "_"), name)


def project(result, contract, extras):
    """Fill declared representation aliases and explicit agent fields from real run data."""
    rule = normalize(contract)
    filtered = {
        key: value for key, value in extras.items() if key not in result and canonical_name(key) == key
    }
    if not isinstance(rule, dict):
        return result
    if rule.get("additionalProperties") is False:
        filtered = {key: value for key, value in filtered.items() if key in rule.get("properties", {})}
    result.update(filtered)
    names = set(rule.get("properties", {})) | set(rule.get("required", []))
    for name in sorted(names):
        key = canonical_name(name)
        if key == name or key not in result:
            continue
        value = result[key]
        field = rule.get("properties", {}).get(name, {})
        required_type = field.get("type") if isinstance(field, dict) else None
        if required_type == "object" and (isinstance(value, str) or key in {"pptx_path", "pdf_path"} and value is None):
            artifacts = result.get("artifacts", {})
            value = artifacts.get("pptx" if key == "pptx_path" else "pdf")
        if required_type == "object" and isinstance(value, list):
            id_key = {"slide_records": "slide_id", "evidence_map": "evidence_id", "page_evidence_map": "slide_id",
                      "layout_mapping_records": "slide_id", "sources": "source_id", "speaker_notes": "slide_id"}.get(key)
            if id_key and all(isinstance(item, dict) and id_key in item for item in value):
                value = {item[id_key]: item for item in value}
        if required_type == "array" and isinstance(value, dict) and key == "artifacts":
            value = [{"kind": kind, **entry} for kind, data in value.items()
                     for entry in (data if isinstance(data, list) else [data]) if isinstance(entry, dict)]
        result[name] = value
    return result


def public_result(result, contract):
    rule = normalize(contract)
    if rule.get("additionalProperties") is not False:
        return result
    properties = set(rule.get("properties", {})) | RUNTIME_REQUIRED
    patterns = list(rule.get("patternProperties", {}))
    return {name: value for name, value in result.items()
            if name in properties or any(re.search(pattern, name) for pattern in patterns)}


def file_entries(contract):
    if not isinstance(contract, dict):
        return []
    entries = {}
    for field in ("files", "artifacts", "artifact_paths", "required_artifacts"):
        value = contract.get(field, [])
        if isinstance(value, dict):
            if {"path", "filename", "name"} & value.keys():
                value = [value]
            else:
                value = [entry if not isinstance(entry, bool) else {"path": name, "required": entry}
                         for name, entry in value.items()]
        if not isinstance(value, list):
            continue
        for item in value:
            name = item.get("path", item.get("filename", item.get("name"))) if isinstance(item, dict) else item
            if isinstance(name, str) and re.search(r"[^/\\]+\.[a-z0-9]+$", name, re.I):
                path = name.removeprefix("/app/output/")
                required = field == "required_artifacts" or isinstance(item, dict) and item.get("required") is True
                entries[path] = required or entries.get(path, False)
    return list(entries.items())


def required_name(contract, extension):
    """Pick an explicit artifact basename when the contract fixes one."""
    rule = normalize(contract)
    name_pattern = re.compile(r"[\w.-]+\." + re.escape(extension), re.I)
    options = []
    for field, spec in rule.get("properties", {}).items():
        if isinstance(spec, dict) and canonical_name(field) == f"{extension}_path":
            value = spec.get("const")
            if isinstance(value, str) and name_pattern.fullmatch(value):
                options.append(value)
    for name, _ in file_entries(contract):
        if name_pattern.fullmatch(name):
            options.append(name)
    return options[0] if options else None

