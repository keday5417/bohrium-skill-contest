"""Read case materials and project anchored values into the case's output contract."""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import unquote, urlsplit

MATERIAL_KEYS = {
    "pdf", "pdfs", "pdf_path", "pdf_paths", "input_file", "input_files", "input_artifacts",
    "materials", "documents", "document", "files", "artifacts", "attachments", "sources", "assets",
}
MATERIAL_LOCATORS = {"path", "file", "uri", "url", "filepath", "file_path", "local_path",
                     "relative_path", "absolute_path", "mount_path", "pdf_path", "pdf_paths"}
MATERIAL_LABELS = {"filename", "file_name", "name", "display_name", "display_filename", "title"}
CONTRACT_WRAPPERS = ("schema", "json_schema", "result_schema", "result", "fields",
                     "required_fields", "required_keys", "output_fields")
SCHEMA_ANNOTATIONS = {
    "$schema", "$id", "$defs", "definitions", "$comment", "title", "description", "examples",
    "default", "deprecated", "readOnly", "writeOnly",
}
VALUE_KEYWORDS = {"type", "enum", "const", "minItems"}
SCHEMA_MARKERS = VALUE_KEYWORDS | {
    "$schema", "$id", "$defs", "definitions", "properties", "items", "allOf", "anyOf",
    "oneOf", "not", "if", "then", "else", "additionalProperties", "patternProperties",
    "dependentSchemas", "dependentRequired", "unevaluatedProperties", "unevaluatedItems",
    "prefixItems", "contains", "propertyNames", "nullable", "maximum", "minimum",
    "maxItems", "minLength", "maxLength", "pattern", "uniqueItems", "maxProperties",
    "minProperties", "multipleOf", "exclusiveMinimum", "exclusiveMaximum",
}
TYPE_NAMES = {"object", "array", "string", "integer", "number", "boolean", "null"}
CONTRACT_WARNING_CODES = {"UNSUPPORTED_CONTRACT_SHAPE", "UNSUPPORTED_CONTRACT_NODE"}
FIELD_ISSUE_CODES = {"UNRESOLVED_CONTRACT_FIELD", "CONTRACT_TYPE_CONFLICT", "CONTRACT_CONSTRAINT_UNMET"}
ANCHOR_KEYS = ("source_id", "page", "printed_page", "column", "bbox", "block_id",
               "extraction_method", "confidence")
RESULT_LISTS = ("sections", "tables", "equations", "figures", "footnotes", "references", "headers_footers")
CORE = {"case_id", "status", "document_summary", *RESULT_LISTS, "sources", "uncertainty",
        "change_records", "handoff_points"}


def read_json(path):
    def invalid_constant(name):
        raise ValueError(f"Invalid JSON constant {name}")
    return json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=invalid_constant)


def atomic_write(path, value, is_json=True):
    payload = (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
               if is_json else value)
    handle, temp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(payload)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def issue(code, detail, **location):
    return {"code": code, "detail": detail, **location}


def case_documents(case, root):
    paths = []
    def visit(node, material=False):
        if isinstance(node, dict):
            explicit = material and any(node.get(key) for key in MATERIAL_LOCATORS)
            for key, value in node.items():
                # Schema examples can include made-up PDF paths.
                if key in ("output_contract", "rubric", "expected_output", "example", "examples"):
                    continue
                if explicit and key in MATERIAL_LABELS:
                    continue
                visit(value, material or key in MATERIAL_KEYS)
        elif isinstance(node, list):
            for value in node:
                visit(value, material)
        elif material:
            add_path(node)

    def add_path(value):
        if not isinstance(value, str) or any(char in value for char in ("\n", "\r", "\x00")):
            return
        raw = value.strip()
        uri = urlsplit(raw) if re.match(r"^[a-z][a-z0-9+.-]*:(?://|/)", raw, re.I) else None
        name = unquote(uri.path) if uri else raw
        if name.lower().endswith(".pdf") and "\x00" not in name:
            paths.append((raw, name, bool(uri and (uri.scheme != "file" or
                                                   uri.netloc not in ("", "localhost")))))

    visit(case)
    if not paths:
        # Cases may wrap a direct path in an undocumented key. A scan is also
        # useful when materials are supplied solely by the runtime mount.
        for key, value in case.items():
            if key not in MATERIAL_LABELS | {"case_id", "description", "task"}:
                add_path(value)
    if not root or not root.is_dir():
        return [], [issue("PDF_NOT_FOUND", "Input directory is unavailable")]
    scanned = None

    def discover():
        nonlocal scanned
        if scanned is None:
            scanned = sorted(path.resolve() for path in root.rglob("*")
                             if path.suffix.lower() == ".pdf" and path.is_file())
        return scanned

    if not paths:
        found = discover()
        if found:
            return list(dict.fromkeys(found)), []
        return [], [issue("PDF_NOT_FOUND", "No declared or discoverable PDF in the input directory")]
    found, errors = [], []
    for raw, name, mounted_only in dict.fromkeys(paths):
        path = Path(name)
        candidates = [path] if path.is_absolute() else [root / path, root.parent / path]
        candidate = None if mounted_only else next((p.resolve() for p in candidates if p.is_file()), None)
        if candidate is None:
            same_name = [p for p in discover() if p.name == path.name]
            if len(same_name) == 1:
                candidate = same_name[0]
            elif len(same_name) > 1:
                errors.append(issue("PDF_AMBIGUOUS", f"Multiple input files named {path.name}"))
                continue
        if candidate is None:
            errors.append(issue("PDF_NOT_FOUND", raw))
        else:
            found.append(candidate)
    return list(dict.fromkeys(found)), errors


@dataclass
class ContractNode:
    fields: dict = field(default_factory=dict)
    required: set = field(default_factory=set)
    constraints: list = field(default_factory=list)
    items: ContractNode | None = None


def is_schema(spec):
    if set(spec) & SCHEMA_MARKERS or any(key.startswith("$") for key in spec):
        return True
    # With no structural schema keywords, an ordinary title/description remains
    # a direct field. A required-only JSON Schema can still include annotations.
    return ("required" in spec and set(spec) <= SCHEMA_ANNOTATIONS | {"required"}
            and isinstance(spec["required"], list)
            and not any(key in spec for key in spec["required"] if isinstance(key, str)))


def normalize_contract(contract):
    """Compile the supported contract dialects into conjunctive validation nodes."""
    warnings = []

    def unsupported(path, keyword, detail=None):
        warnings.append(issue("UNSUPPORTED_CONTRACT_NODE",
                              detail or f"Unsupported contract keyword {keyword}",
                              path=path, keyword=keyword))

    def declare(node, key, spec, path, required=False, schema=False):
        child = node.fields.setdefault(key, ContractNode())
        if required:
            node.required.add(key)
        visit(child, spec, f"{path}.{key}", schema=schema)

    def declare_required(node, keys, path):
        if not isinstance(keys, list) or any(not isinstance(key, str) for key in keys):
            unsupported(path, "required", "required must be an array of field names")
            return
        for key in keys:
            node.required.add(key)
            node.fields.setdefault(key, ContractNode())

    def visit_schema(node, spec, path):
        rules = {}
        for key, value in spec.items():
            if key in SCHEMA_ANNOTATIONS or (key == "additionalProperties" and value is True):
                continue
            if key in VALUE_KEYWORDS:
                valid = True
                if key == "type":
                    types = value if isinstance(value, list) else [value]
                    valid = bool(types) and all(isinstance(kind, str) and kind in TYPE_NAMES
                                                for kind in types)
                elif key == "enum":
                    valid = isinstance(value, list) and bool(value)
                elif key == "minItems":
                    valid = type(value) is int and value >= 0
                if valid:
                    rules[key] = value
                else:
                    unsupported(path, key, f"Invalid contract value for {key}")
            elif key == "properties" and isinstance(value, dict):
                for name, declaration in value.items():
                    declare(node, name, declaration, path, schema=True)
            elif key == "required":
                declare_required(node, value, path)
            elif key == "allOf" and isinstance(value, list) and value:
                for index, clause in enumerate(value):
                    visit(node, clause, f"{path}.allOf[{index}]", schema=True)
            elif key == "items" and isinstance(value, (dict, bool)):
                if node.items is None:
                    node.items = ContractNode()
                visit(node.items, value, f"{path}.items", schema=True)
            else:
                unsupported(path, key)
        if rules:
            node.constraints.append(rules)

    def visit(node, spec, path, schema=False, root=False):
        if type(spec) is bool and schema:
            if not spec:
                node.constraints.append({"reject": True})
        elif isinstance(spec, dict):
            if schema or is_schema(spec):
                visit_schema(node, spec, path)
                return
            wrappers = set(spec) & set(CONTRACT_WRAPPERS)
            for key in CONTRACT_WRAPPERS:
                if key in wrappers:
                    visit(node, spec[key], path, root=root)
            if "required" in spec:
                declare_required(node, spec["required"], path)
            # Envelope metadata is meaningful only around a named wrapper.
            envelope = {"format", "output_path", "result_path", "file", "files", "filename",
                        "artifacts", "notes", "instructions", "constraints"} if wrappers else set()
            for key, value in spec.items():
                if key not in wrappers | envelope | {"required"}:
                    declare(node, key, value, path, required="required" not in spec)
        elif isinstance(spec, list) and not schema:
            for index, item in enumerate(spec):
                if isinstance(item, str) and item and "\n" not in item:
                    declare(node, item, {}, path, required=True)
                elif isinstance(item, dict):
                    name = next((item[key] for key in ("name", "field", "key")
                                 if isinstance(item.get(key), str)), None)
                    if name:
                        declaration = item.get("schema", {
                            key: value for key, value in item.items()
                            if key not in {"name", "field", "key"}
                            and not (key == "required" and type(value) is bool)
                        })
                        declare(node, name, declaration, path, required=item.get("required") is not False)
                    else:
                        visit(node, item, path)
                else:
                    unsupported(f"{path}[{index}]", "field", "Invalid field descriptor")
        elif not root and isinstance(spec, str) and spec in TYPE_NAMES:
            node.constraints.append({"type": spec})
        elif root and spec is not None:
            warnings.append(issue("UNSUPPORTED_CONTRACT_SHAPE",
                                  "Expected a field list or an object contract", path=path))
        elif schema or (spec is not None and not isinstance(spec, str)):
            unsupported(path, "schema", "Expected an object or a supported type declaration")

    root = ContractNode()
    visit(root, contract, "$", root=True, schema=type(contract) is bool)
    return root, warnings


def matches_type(value, kind):
    if kind == "object":
        return isinstance(value, dict)
    if kind == "array":
        return isinstance(value, list)
    if kind == "string":
        return isinstance(value, str)
    if kind == "integer":
        return type(value) is int
    if kind == "number":
        return type(value) in (int, float) and (type(value) is int or math.isfinite(value))
    if kind == "boolean":
        return type(value) is bool
    return value is None


def declared_types(rules):
    types = rules.get("type", [])
    return [types] if isinstance(types, str) else types


def convert_to_string(node):
    types = [declared_types(rules) for rules in node.constraints if "type" in rules]
    return bool(types and all("string" in kinds for kinds in types)
                and any("object" not in kinds for kinds in types))


def adapt_value(value, node, path, unresolved, missing=False):
    if missing:
        unresolved.add(path)
        if node.fields:
            return {key: adapt_value(None, child, f"{path}.{key}", unresolved, missing=True)
                    for key, child in node.fields.items()}
        return None
    if isinstance(value, dict) and node.fields:
        value = value.copy()
        for key, child in node.fields.items():
            value[key] = adapt_value(value.get(key), child, f"{path}.{key}", unresolved,
                                     missing=key not in value)
    if isinstance(value, list) and node.items:
        value = [adapt_value(item, node.items, f"{path}[{index}]", unresolved)
                 for index, item in enumerate(value)]
    return value


def empty_required(value):
    return (value is None or isinstance(value, str) and not value.strip()
            or isinstance(value, (list, dict)) and not value)


def contract_violations(value, node, path="$"):
    for rules in node.constraints:
        kinds = declared_types(rules)
        if kinds and not any(matches_type(value, kind) for kind in kinds):
            yield path, "type", f"expected {'/'.join(kinds)}"
        if "enum" in rules and value not in rules["enum"]:
            yield path, "enum", "value outside declared enum"
        if "const" in rules and value != rules["const"]:
            yield path, "const", "differs from declared constant"
        if isinstance(value, list) and len(value) < rules.get("minItems", 0):
            yield path, "minItems", f"expected at least {rules['minItems']} item(s); got {len(value)}"
        if rules.get("reject"):
            yield path, "schema", "value rejected by false schema"
    if isinstance(value, dict):
        for key, child in node.fields.items():
            child_path = f"{path}.{key}" if path != "$" else key
            if key not in value:
                yield child_path, "missing", "missing declared field"
                continue
            if key in node.required and empty_required(value[key]):
                yield child_path, "required", "required field is empty"
            yield from contract_violations(value[key], child, child_path)
    if isinstance(value, list) and node.items:
        for index, item in enumerate(value):
            yield from contract_violations(item, node.items, f"{path}[{index}]")


def known_values(documents, result):
    main = documents[0] if len(documents) == 1 else {}
    metadata = main.get("metadata", {})
    unit = metadata.get("title")
    abstract = metadata.get("abstract")
    return {
        **result, "document": main or None, "parsed_document": "parsed_document.json",
        "documents": documents, "metadata": metadata or None,
        "document_metadata": metadata or None, "title": unit,
        "authors": metadata.get("authors"), "affiliations": metadata.get("affiliations"),
        "abstract": abstract, "paragraphs": [p for doc in documents for p in doc["paragraphs"]],
        "page_count": sum(len(doc["pages"]) for doc in documents),
        "pages": [{**p, "source_id": doc["source_id"]} for doc in documents for p in doc["pages"]],
        "table_groups": [group for doc in documents for group in doc["table_groups"]],
        "markdown_path": "parsed_document.md", "tables_path": "tables.json",
        "quality_report_path": "quality_report.json",
    }


def project_contract(result, spec, docs):
    root, warnings = normalize_contract(spec)
    if not (root.fields or root.constraints or warnings):
        return result
    available = known_values(docs, result)
    unresolved = set()
    for key, declaration in root.fields.items():
        if key in ("case_id", "status", "sources", "uncertainty", "change_records", "handoff_points"):
            continue  # The runtime fields are preserved and validated as written.
        value = available.get(key)
        if convert_to_string(declaration):
            if key in ("title", "abstract") and isinstance(value, dict):
                value = value["text"]
            if key == "document_summary" and isinstance(value, dict):
                parts = [document["title"]["text"] for document in value["documents"]
                         if document.get("title")]
                value = "\n".join(parts) if parts else None
        result[key] = adapt_value(value, declaration, key, unresolved, missing=value is None)
    if unresolved:
        result["uncertainty"].append(issue("UNRESOLVED_CONTRACT_FIELD",
                                           "Agent review required for these output fields",
                                           fields=sorted(unresolved)))
    result["uncertainty"].extend(warnings)

    violations = list(contract_violations(result, root))
    if result["status"] == "success" and (unresolved or warnings or violations):
        result["status"] = "partial"
        violations = list(contract_violations(result, root))
    for rule_is_type, code in ((True, "CONTRACT_TYPE_CONFLICT"), (False, "CONTRACT_CONSTRAINT_UNMET")):
        entries = [(path, message) for path, rule, message in violations
                   if (rule == "type") == rule_is_type]
        if entries:
            result["uncertainty"].append(issue(
                code, "Output contract requires review",
                fields=sorted({path for path, _ in entries}),
                violations=[f"{path}: {message}" for path, message in entries],
            ))
    return result


def contract_problems(result, root, warnings, allow_pending):
    problems, pending = [], []
    uncertainty = [item for item in result.get("uncertainty", []) if isinstance(item, dict)]
    reported = {message for item in uncertainty
                if item.get("code") in FIELD_ISSUE_CODES - {"UNRESOLVED_CONTRACT_FIELD"}
                for message in item.get("violations", []) if isinstance(message, str)}
    for path, rule, detail in contract_violations(result, root):
        message = f"{path}: {detail}"
        if allow_pending and rule != "missing" and message in reported:
            pending.append(path)
        else:
            problems.append(message)
    for warning in warnings:
        if not allow_pending or warning not in uncertainty:
            problems.append(f"{warning['path']}: {warning['detail']}")
    return list(dict.fromkeys(problems)), sorted(set(pending))


def fingerprint(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
