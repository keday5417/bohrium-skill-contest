"""Validate the saved result, evidence joins, strict budgets and declared output contract."""

from __future__ import annotations

import re
from pathlib import Path

from inputs import ROLES, STRENGTHS, TOPICS, fingerprint, normalize, numbers
from planning import claim_errors


COMMON_FIELDS = {"case_id", "status", "sources", "uncertainty", "change_records"}
SCHEMA_TYPES = {
    "object": lambda value: isinstance(value, dict),
    "array": lambda value: isinstance(value, list),
    "string": lambda value: isinstance(value, str),
    "integer": lambda value: type(value) is int,
    "number": lambda value: type(value) in (int, float),
    "boolean": lambda value: type(value) is bool,
    "null": lambda value: value is None,
}
ARTIFACT_GROUPS = ("required_artifacts", "output_artifacts", "output_files", "files")


def _definition(value):
    if isinstance(value, list):
        return {"type": "array", "items": value[0]} if len(value) == 1 and isinstance(value[0], dict) else {}
    if isinstance(value, str):
        kind = value.strip().lower().split("<")[0].replace("[]", "array")
        return {"type": kind} if kind in SCHEMA_TYPES else {}
    if isinstance(value, bool):
        return value
    if not isinstance(value, dict):
        return {}
    if not any(key in value for key in ("type", "properties", "$ref", "oneOf", "anyOf", "allOf", "items", "enum",
                                         "required", "minItems", "const", "minLength", "additionalProperties")):
        return {}
    return {key: data for key, data in value.items() if not (key == "required" and isinstance(data, bool))}


def contract_schema(contract):
    if contract in (None, {}):
        return {}
    if isinstance(contract, list):
        if not all(isinstance(value, str) for value in contract):
            raise ValueError("Output contract list must contain field names")
        return {"type": "object", "required": contract}
    if not isinstance(contract, dict):
        raise ValueError("Output contract must be an object or list of field names")
    wrappers = {"schema", "json_schema", "result_schema", "result_json", "result", "output_schema", "result_fields",
                "required_fields", "required_output_fields", "fields", "output_fields", "direct_fields", "required_keys",
                *ARTIFACT_GROUPS, "artifacts", "description", "notes", "format", "result_path"}
    canonical = {"type", "required", "properties", "$ref", "$defs", "definitions", "$schema", "additionalProperties",
                 "allOf", "oneOf", "anyOf", "minProperties", "maxProperties", "patternProperties", "dependentRequired"}
    inner = next((contract[key] for key in ("schema", "json_schema", "result_schema", "result_json",
                                          "result", "output_schema") if isinstance(contract.get(key), dict)), None)
    schema = contract_schema(inner) if inner is not None else {}
    schema.update({key: value for key, value in contract.items() if key in canonical})
    props = dict(schema.get("properties", {}))
    required = set(schema.get("required", []))
    for key in ("fields", "output_fields", "result_fields", "direct_fields", "required_fields", "required_output_fields", "required_keys"):
        fields = contract.get(key, [])
        if isinstance(fields, dict):
            for name, definition in fields.items():
                props.setdefault(name, _definition(definition))
                if not isinstance(definition, dict) or definition.get("required") is not False:
                    required.add(name)
        elif isinstance(fields, list):
            for field in fields:
                if isinstance(field, str):
                    required.add(field)
                elif isinstance(field, dict):
                    name = field.get("name") or field.get("field") or field.get("key")
                    if name:
                        props.setdefault(name, _definition(field))
                        if field.get("required") is not False:
                            required.add(name)
    for key, value in contract.items():
        if key in canonical | wrappers or key.startswith("$"):
            continue
        props.setdefault(key, _definition(value))
        if not isinstance(value, dict) or value.get("required") is not False:
            required.add(key)
    if props:
        schema["properties"] = props
    if required:
        schema["required"] = sorted(required)
    return schema


def schema_errors(value, schema, path="$", root=None, depth=0):
    root = schema if root is None else root
    if depth > 35:
        return [f"output_contract {path}: schema recursion limit"]
    if isinstance(schema, bool):
        return [] if schema else [f"output_contract {path}: schema forbids a value"]
    if not isinstance(schema, dict):
        return [f"output_contract {path}: invalid schema"]
    errors = []
    if "$ref" in schema:
        reference = schema["$ref"]
        target = root
        try:
            if not isinstance(reference, str) or not reference.startswith("#/"):
                raise KeyError(reference)
            for key in reference[2:].split("/"):
                target = target[key.replace("~1", "/").replace("~0", "~")]
        except (KeyError, TypeError):
            return [f"output_contract {path}: unresolved reference {reference}"]
        errors.extend(schema_errors(value, target, path, root, depth + 1))
    kind = schema.get("type")
    kinds = kind if isinstance(kind, list) else [kind] if kind else []
    if kinds and not any(name in SCHEMA_TYPES and SCHEMA_TYPES[name](value) for name in kinds):
        return [f"output_contract {path}: expected {kind}"]
    if ("enum" in schema and value not in schema["enum"]) or ("const" in schema and value != schema["const"]):
        errors.append(f"output_contract {path}: value outside allowed choices")
    for keyword in ("allOf", "oneOf", "anyOf"):
        if keyword in schema:
            checks = [schema_errors(value, sub, path, root, depth + 1) for sub in schema[keyword]]
            accepted = checks.count([])
            if keyword == "allOf":
                errors.extend(error for check in checks for error in check)
            elif (keyword == "oneOf" and accepted != 1) or (keyword == "anyOf" and not accepted):
                errors.append(f"output_contract {path}: {keyword} conditions failed")
    if "not" in schema and not schema_errors(value, schema["not"], path, root, depth + 1):
        errors.append(f"output_contract {path}: value matched forbidden schema")
    if "if" in schema:
        branch = "then" if not schema_errors(value, schema["if"], path, root, depth + 1) else "else"
        if branch in schema:
            errors.extend(schema_errors(value, schema[branch], path, root, depth + 1))
    if isinstance(value, dict):
        for field in schema.get("required", []):
            if field not in value:
                errors.append(f"output_contract {path}.{field}: missing required field")
        for field, dependents in schema.get("dependentRequired", {}).items():
            if field in value:
                errors.extend(f"output_contract {path}.{key}: required by {field}" for key in dependents if key not in value)
        properties = schema.get("properties", {})
        for key, child in value.items():
            child_schemas = [properties[key]] if key in properties else []
            child_schemas.extend(item for pattern, item in schema.get("patternProperties", {}).items() if re.search(pattern, key))
            if not child_schemas and "additionalProperties" in schema:
                child_schemas.append(schema["additionalProperties"])
            for child_schema in child_schemas:
                errors.extend(schema_errors(child, child_schema, f"{path}.{key}", root, depth + 1))
        limits = (("minProperties", len(value), int.__lt__), ("maxProperties", len(value), int.__gt__))
    elif isinstance(value, list):
        if schema.get("uniqueItems") and any(item in value[:index] for index, item in enumerate(value)):
            errors.append(f"output_contract {path}: duplicate items")
        if "items" in schema:
            for index, item in enumerate(value):
                errors.extend(schema_errors(item, schema["items"], f"{path}[{index}]", root, depth + 1))
        limits = (("minItems", len(value), int.__lt__), ("maxItems", len(value), int.__gt__))
    elif isinstance(value, str):
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"output_contract {path}: pattern did not match")
        limits = (("minLength", len(value), int.__lt__), ("maxLength", len(value), int.__gt__))
    elif type(value) in (int, float):
        limits = (("minimum", value, lambda left, right: left < right),
                  ("maximum", value, lambda left, right: left > right),
                  ("exclusiveMinimum", value, lambda left, right: left <= right),
                  ("exclusiveMaximum", value, lambda left, right: left >= right))
    else:
        limits = ()
    for key, measured, compare in limits:
        if key in schema and compare(measured, schema[key]):
            errors.append(f"output_contract {path}: {key} {schema[key]} not met")
    return errors


def artifact_path(root, name):
    if not isinstance(name, str) or not name.strip():
        return None
    root = Path(root).resolve()
    candidate = Path(name)
    full = (root / candidate).resolve()
    return full if full != root and full.is_relative_to(root) else None


def required_artifacts(contract, result):
    if not isinstance(contract, dict):
        return []
    paths = []
    for group in ARTIFACT_GROUPS + ("artifacts",):
        values = contract.get(group)
        if isinstance(values, dict):
            if any(key in values for key in ("type", "properties", "items")):
                continue
            values = list(values.values())
        if not isinstance(values, list):
            continue
        for item in values:
            if isinstance(item, dict):
                if item.get("required") is False:
                    continue
                item = item.get("path") or item.get("filename") or item.get("field")
            if isinstance(item, str):
                paths.append(result.get(item, item))
    return paths


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for child in value:
            yield from _strings(child)
    elif isinstance(value, dict):
        for key, child in value.items():
            yield key
            yield from _strings(child)


def _ids(records, key):
    return [record.get(key) for record in records if isinstance(record, dict)]


def audit_model(context, profile, plan, questions, decisions, result, output):
    errors = []
    case = context["case"]
    case_id = case["case_id"]
    for name, value in (("result", result), ("slide plan", plan), ("audience brief", profile)):
        if value.get("case_id") != case_id:
            errors.append(f"{name}: case_id does not match input")
    for field in sorted(COMMON_FIELDS - result.keys()):
        errors.append(f"output_contract $.{field}: missing required field")
    if result.get("status") not in {"success", "partial", "failed", "blocked"}:
        errors.append("result.status is absent or unsupported")
    if not all(isinstance(result.get(key), list) for key in ("sources", "change_records", "uncertainty")):
        errors.append("sources, change_records and uncertainty must be arrays")
    if result.get("status") == "success" and result.get("uncertainty"):
        errors.append("success cannot hide unresolved uncertainty")
    contract = case.get("output_contract")
    errors.extend(schema_errors(result, contract_schema(contract)))
    for path in required_artifacts(contract, result):
        full = artifact_path(output, path)
        if full is None or not full.is_file():
            errors.append(f"output_contract: required artifact is missing or invalid: {path!r}")
    for text in _strings([profile, plan, questions, decisions, result]):
        if "\ufffd" in text or any(0xE000 <= ord(char) <= 0xF8FF or 0xF0000 <= ord(char) <= 0x10FFFD for char in text):
            errors.append("replacement or private-use glyph in output")
            break

    sources = {source["source_id"]: source for source in context["sources"]}
    if result.get("sources") != context["sources"]:
        errors.append("saved source provenance differs from current input fingerprints")
    evidence = {item["evidence_id"]: item for item in context["items"]}
    slides = plan.get("slides", [])
    if not isinstance(slides, list) or not slides or not all(isinstance(slide, dict) for slide in slides):
        return errors + ["slide plan has no valid slide list"]
    slide_id_list = _ids(slides, "slide_id")
    if any(not item for item in slide_id_list) or len(set(slide_id_list)) != len(slide_id_list):
        errors.append("slide identifiers are empty or duplicated")
    main = [slide for slide in slides if slide.get("is_backup") is False]
    backups = [slide for slide in slides if slide.get("is_backup") is True]
    if main + backups != slides or not main:
        errors.append("main and backup slide order or flags are invalid")
    budget = plan.get("budget", {})
    if budget != profile.get("budget"):
        errors.append("timing budget differs between plan and audience brief")
    cap = budget.get("max_slides", 0)
    low, high = budget.get("min_slide_seconds", 0), budget.get("max_slide_seconds", 0)
    requested = budget.get("duration_seconds", 0)
    exact = budget.get("exact_slide_count")
    if type(cap) is not int or len(slides) > cap or (exact is not None and len(slides) != exact):
        errors.append("slide count exceeds or does not meet the stated budget")
    total = 0
    arc_positions = []
    for slide in main:
        name = slide.get("slide_id")
        seconds = slide.get("seconds")
        if type(seconds) is not int or not low <= seconds <= high:
            errors.append(f"{name}: per-slide timing outside allowed limits")
        else:
            if slide.get("starts_at_seconds") != total or slide.get("ends_at_seconds") != total + seconds:
                errors.append(f"{name}: timing offsets are inconsistent")
            total += seconds
        arc = slide.get("arc_roles", [])
        if slide.get("role") not in ROLES or slide.get("role") not in arc or any(role not in ROLES for role in arc):
            errors.append(f"{name}: narrative role is invalid")
        else:
            arc_positions.extend(ROLES.index(role) for role in arc)
    if arc_positions != sorted(arc_positions) or set(arc_positions) != set(range(len(ROLES))):
        errors.append("narrative arc must cover the six ordered beats")
    metrics = plan.get("metrics", {})
    mathematical_max = ((exact or cap) - len(backups)) * high
    feasible = type(requested) is int and requested <= mathematical_max
    if total > requested or (feasible and total != requested) or (not feasible and total != mathematical_max):
        errors.append(f"total timing {total}s violates target budget {requested}s")
    if (metrics.get("scheduled_seconds") != total or metrics.get("unscheduled_seconds") != requested - total
            or metrics.get("total_slides") != len(slides) or metrics.get("main_slides") != len(main)
            or metrics.get("backup_slides") != len(backups)):
        errors.append("timing and slide count metrics do not match the saved slides")
    if not feasible and (result.get("status") != "partial"
                         or not any(item.get("kind") == "timing_infeasible" for item in plan.get("uncertainty", []))):
        errors.append("infeasible timing requires a partial result and explicit timing gap")
    for slide in backups:
        if slide.get("seconds") != 0 or slide.get("role") != "backup" or slide.get("arc_roles") != []:
            errors.append(f"{slide.get('slide_id')}: backup timing or role is invalid")

    slide_by_id = {item.get("slide_id"): item for item in slides}
    qa_by_id = {item.get("qa_id"): item for item in questions}
    main_ids = {item.get("slide_id") for item in main}
    backup_ids = {item.get("slide_id") for item in backups}
    if (len(qa_by_id) != len(questions) or len(questions) != len(TOPICS)
            or {item.get("topic") for item in questions} != set(TOPICS)):
        errors.append("Q&A must cover all five question classes exactly once")
    for slide in slides:
        name = slide.get("slide_id")
        claim, strength = slide.get("single_claim"), slide.get("evidence_strength")
        references = slide.get("evidence_ids", [])
        if not isinstance(claim, str) or not claim.strip() or "\n" in claim or strength not in STRENGTHS:
            errors.append(f"{name}: expected exactly one single_claim and a valid evidence strength")
        else:
            errors.extend(f"{name}: evidence strength: {error}" for error in claim_errors(claim, strength))
            support = [evidence[key] for key in references if key in evidence]
            if strength != "unverified_or_missing":
                anchor = support[:1] if slide.get("is_backup") is False else support
                if not any(item.get("anchor") and item["source_id"] in sources
                           and STRENGTHS.index(strength) <= STRENGTHS.index(item["strength"])
                           and not (numbers(claim) - numbers(item["quote"])) for item in anchor):
                    errors.append(f"{name}: claim exceeds the verified source strength or numeric scope")
        if any(key not in evidence for key in references):
            errors.append(f"{name}: unknown evidence mapping")
        allowed_numbers = set().union(*(numbers(evidence[key]["quote"]) for key in references if key in evidence))
        if any(numbers(line) - allowed_numbers for line in slide.get("body", [])):
            errors.append(f"{name}: body contains numeric wording absent from its source references")
        for visual in slide.get("visuals", []):
            if visual.get("evidence_id") not in references or visual not in evidence.get(visual.get("evidence_id"),{}).get("visuals",[]):
                errors.append(f"{name}: visual is missing a page evidence mapping")
        notes = slide.get("notes", [])
        body = {normalize(item).strip("。.!?") for item in slide.get("body", []) if isinstance(item, str)}
        body.add(normalize(claim or "").strip("。.!?"))
        if not notes or any(normalize(line).strip("。.!?") in body for line in notes):
            errors.append(f"{name}: speaker notes are absent or repeat the page")
        if not any(re.search(rf"(?<!\d){slide.get('seconds')}(?!\d)\s*(?:秒|s\b)", line) for line in notes):
            errors.append(f"{name}: speaker notes are missing timing")
        actual_links = slide.get("qa_ids", [])
        expected_links = [key for key, qa in qa_by_id.items() if name in qa.get("main_slide_ids", []) + qa.get("backup_slide_ids", [])]
        if not actual_links or actual_links != expected_links or any(not any(key in line for line in notes) for key in actual_links):
            errors.append(f"{name}: missing or inconsistent Q&A mapping in plan/notes")
    for key, qa in qa_by_id.items():
        main_links, backup_links = qa.get("main_slide_ids", []), qa.get("backup_slide_ids", [])
        citations = qa.get("evidence_ids", [])
        if not key or not main_links or not set(main_links) <= main_ids or not set(backup_links) <= backup_ids:
            errors.append(f"{key}: invalid Q&A main or backup slide mapping")
        if _ids(qa.get("sources", []), "evidence_id") != citations or not qa.get("answer_points"):
            errors.append(f"{key}: Q&A evidence mapping is absent or inconsistent")
        for source in qa.get("sources", []):
            mapped = evidence.get(source.get("evidence_id"), {})
            if not mapped or any(source.get(name) != mapped[name] for name in ("source_id", "locator", "strength")):
                errors.append(f"{key}: Q&A source or location differs from the evidence manifest")
        for answer in qa.get("answer_points", []):
            grade = answer.get("evidence_strength")
            message = answer.get("text", "")
            refs = answer.get("evidence_ids", [])
            if grade not in STRENGTHS or not message or claim_errors(message, grade):
                errors.append(f"{key}: Q&A answer overstates the evidence")
            elif not set(refs) <= set(citations) or any(ref not in evidence for ref in refs):
                errors.append(f"{key}: unsupported Q&A source reference")
            elif grade != "unverified_or_missing" and not any(
                    evidence[ref]["anchor"] and STRENGTHS.index(evidence[ref]["strength"]) >= STRENGTHS.index(grade)
                    and not numbers(message) - numbers(evidence[ref]["quote"]) for ref in refs):
                errors.append(f"{key}: Q&A number or grade differs from its source")
            for ref in refs:
                for name in main_links:
                    slide = slide_by_id[name] if name in slide_by_id else {}
                    if slide.get("evidence_ids", [])[:1] == [ref] and message != slide.get("single_claim"):
                        errors.append(f"{key}: Q&A wording disagrees with its main slide")
    tradeoff_ids = _ids(decisions, "tradeoff_id")
    if (not all(tradeoff_ids) or len(set(tradeoff_ids)) != len(tradeoff_ids)
            or {decision.get("evidence_id") for decision in decisions} != set(evidence)):
        errors.append("editorial tradeoffs do not cover every evidence item")
    for decision in decisions:
        identifier = decision.get("evidence_id")
        source = decision.get("source", {})
        if identifier not in evidence or source.get("evidence_id") != identifier:
            errors.append("editorial tradeoff is missing its source mapping")
        elif (source.get("source_id"), source.get("locator")) != (evidence[identifier]["source_id"], evidence[identifier]["locator"]):
            errors.append(f"{identifier}: editorial source location differs from input")
        if not (set(decision.get("main_slide_ids", [])) <= main_ids
                and set(decision.get("backup_slide_ids", [])) <= backup_ids
                and set(decision.get("qa_ids", [])) <= qa_by_id.keys()):
            errors.append(f"{identifier}: editorial mapping references an unknown slide/question")
    return errors


def audit_artifacts(root, artifacts):
    errors = []
    if not isinstance(artifacts, list):
        return ["artifact manifest is absent"]
    for item in artifacts:
        path = artifact_path(root, item.get("path"))
        if path is None or not path.is_file():
            errors.append(f"artifact missing or outside output: {item.get('path')}")
        elif any(item.get(key) != value for key, value in fingerprint(path).items()):
            errors.append(f"artifact fingerprint differs: {item['path']}")
    return errors
