"""Common JSON, material discovery and result contract handling for R14."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import fcntl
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
MATERIAL_LOCATORS = ("path", "file", "local_path", "absolute_path", "relative_path",
                     "filepath", "file_path", "mount_path", "pdf_path", "pdf_paths", "uri", "url")
PATH_LABELS = ("filename", "file_name", "name", "display_name", "display_filename", "title")
CONTRACT_WRAPPERS = ("schema", "json_schema", "result_schema", "fields", "direct_fields",
                     "required_fields", "required_keys", "output_fields")
CONTRACT_ENVELOPE = {"format", "output_path", "result_path", "file", "files", "filename",
                     "artifacts", "notes", "instructions", "constraints"}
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


def read_json(path):
    def invalid_constant(name):
        raise ValueError(f"Invalid JSON constant {name}")

    def finite_float(value):
        parsed = float(value)
        if not math.isfinite(parsed):
            raise ValueError("JSON number exceeds the supported finite range")
        return parsed

    def unique_fields(pairs):
        fields = {}
        for key, value in pairs:
            if key in fields:
                raise ValueError(f"Duplicate JSON field {key!r}")
            fields[key] = value
        return fields

    raw = path.read_text(encoding="utf-8-sig")
    value = json.loads(raw, object_pairs_hook=unique_fields,
                       parse_constant=invalid_constant, parse_float=finite_float)
    if re.search(r"\\u[dD][89a-fA-F][0-9a-fA-F]{2}", raw):
        # A valid surrogate pair is already combined by the JSON decoder.
        json.dumps(value, ensure_ascii=False).encode("utf-8")
    return value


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


@contextmanager
def directory_locks(*paths, shared=False):
    """Avoid mixing generations when readers and writers share runtime folders."""
    handles = []
    try:
        for path in sorted(set(paths)):
            handle = os.open(path, os.O_RDONLY)
            handles.append(handle)
            fcntl.flock(handle, fcntl.LOCK_SH if shared else fcntl.LOCK_EX)
        yield
    finally:
        for handle in reversed(handles):
            os.close(handle)


def issue(code, detail, **location):
    return {"code": code, "detail": detail, **location}


def file_fingerprint(path):
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
            size += len(block)
    return {"sha256": digest.hexdigest(), "bytes": size}


@dataclass
class ContractNode:
    fields: dict = field(default_factory=dict)
    required: set = field(default_factory=set)
    constraints: list = field(default_factory=list)
    items: ContractNode | None = None


def is_schema(spec):
    markers = set(spec) & SCHEMA_MARKERS
    return bool(markers or any(key.startswith("$") for key in spec))


def typed_field(value):
    return (isinstance(value, dict) and (is_schema(value) or bool(value) and all(map(typed_field, value.values()))) or
            isinstance(value, str) and value in TYPE_NAMES)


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

    def visit_schema(node, spec, path, allow_direct):
        rules = {}
        wrappers = set(spec) & set(CONTRACT_WRAPPERS)
        for key, value in spec.items():
            if key in wrappers:
                visit(node, value, f"{path}.{key}", root=True)
                continue
            field_declaration = typed_field(value)
            if wrappers and key in CONTRACT_ENVELOPE and not field_declaration:
                continue
            if key in SCHEMA_ANNOTATIONS:
                if (allow_direct and key in {"title", "description"} and field_declaration
                        and (wrappers or isinstance(value, dict) or "$schema" not in spec)):
                    declare(node, key, value, path, required="required" not in spec)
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
            elif key == "additionalProperties" and isinstance(value, (dict, bool)):
                extension = ContractNode()
                visit(extension, value, f"{path}.additionalProperties", schema=True)
                properties = spec.get("properties")
                rules[key] = (set(properties) if isinstance(properties, dict) else set(), extension, value is not False)
            elif key == "required":
                declare_required(node, value, path)
            elif key == "allOf" and isinstance(value, list) and value:
                for index, clause in enumerate(value):
                    visit(node, clause, f"{path}.allOf[{index}]", schema=True)
            elif key == "items" and isinstance(value, (dict, bool)):
                if node.items is None:
                    node.items = ContractNode()
                visit(node.items, value, f"{path}.items", schema=True)
            elif key not in SCHEMA_MARKERS and not key.startswith("$") and key != "required":
                # Mixed field maps can add properties/allOf constraints alongside direct fields.
                # Unknown JSON Schema keywords inside an explicit schema remain warnings.
                if allow_direct and field_declaration:
                    declare(node, key, value, path, required="required" not in spec)
                else:
                    unsupported(path, key)
            else:
                unsupported(path, key)
        if allow_direct and "additionalProperties" in rules:
            names = rules["additionalProperties"][0]
            for key in wrappers:
                names.update(normalize_contract(spec[key])[0].fields)
            names.update(key for key, value in spec.items() if typed_field(value)
                         and (key not in SCHEMA_MARKERS | SCHEMA_ANNOTATIONS | set(CONTRACT_WRAPPERS)
                              or key in {"title", "description"}) and not key.startswith("$"))
        if rules:
            node.constraints.append(rules)

    def visit(node, spec, path, schema=False, root=False):
        if type(spec) is bool and schema:
            if not spec:
                node.constraints.append({"reject": True})
        elif isinstance(spec, dict):
            if schema or is_schema(spec):
                visit_schema(node, spec, path, allow_direct=not schema)
                return
            wrappers = set(spec) & set(CONTRACT_WRAPPERS)
            for key in CONTRACT_WRAPPERS:
                if key in wrappers:
                    visit(node, spec[key], f"{path}.{key}", root=True)
            if "required" in spec:
                declare_required(node, spec["required"], path)
            # Envelope metadata is meaningful only around a named wrapper.
            envelope = CONTRACT_ENVELOPE if wrappers else set()
            for key, value in spec.items():
                if key not in wrappers | {"required"} and (key not in envelope or typed_field(value)):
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


def adapt_value(value, node):
    permitted = allowed_properties(node)
    fields = {key: child for key, child in node.fields.items()
              if permitted is None or key in permitted}
    if value is None and node.fields:
        return {key: adapt_value(None, child) for key, child in fields.items()}
    if isinstance(value, dict):
        return {**value, **{key: adapt_value(value.get(key), child)
                            for key, child in fields.items()}}
    if isinstance(value, list) and node.items:
        return [adapt_value(item, node.items) for item in value]
    return value


def empty_required(value, node):
    if value is None:
        return not any("null" in declared_types(rules) or
                       ("const" in rules and rules["const"] is None) or
                       any(option is None for option in rules.get("enum", ()))
                       for rules in node.constraints)
    return isinstance(value, str) and not value.strip()


def json_equal(left, right):
    """JSON numbers compare by value. Booleans are separate, including inside containers."""
    if type(left) is bool or type(right) is bool:
        return type(left) is type(right) and left == right
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(json_equal(value, right[key]) for key, value in left.items())
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(json_equal(a, b) for a, b in zip(left, right))
    return left == right


def declared_artifact_keys(spec, keys):
    """Additional artifact keys need a named declaration or an explicit open schema."""
    root, _ = normalize_contract(spec)
    node = root.fields.get("artifacts")
    if node is None:
        return set()
    extensions = [rule["additionalProperties"] for rule in node.constraints if "additionalProperties" in rule]
    if extensions and all(allowed for _, _, allowed in extensions):
        return set(keys)
    return node.fields.keys() & set(keys)


def allowed_properties(node):
    """Return the intersection of properties admitted by explicit closures."""
    closed = [names for rules in node.constraints if "additionalProperties" in rules
              for names, _, allowed in [rules["additionalProperties"]] if not allowed]
    return set.intersection(*closed) if closed else None


def contract_violations(value, node, path="$"):
    for rules in node.constraints:
        kinds = declared_types(rules)
        if kinds and not any(matches_type(value, kind) for kind in kinds):
            yield path, "type", f"expected {'/'.join(kinds)}"
        if "enum" in rules and not any(json_equal(value, option) for option in rules["enum"]):
            yield path, "enum", "value outside declared enum"
        if "const" in rules and not json_equal(value, rules["const"]):
            yield path, "const", "differs from declared constant"
        if "minItems" in rules and (not isinstance(value, list) or len(value) < rules["minItems"]):
            count = len(value) if isinstance(value, list) else "non-array"
            yield path, "minItems", f"expected at least {rules['minItems']} item(s); got {count}"
        if rules.get("reject"):
            yield path, "schema", "value rejected by false schema"
        if "additionalProperties" in rules and isinstance(value, dict):
            names, extension, allowed = rules["additionalProperties"]
            for key in sorted(value.keys() - names):
                child_path = f"{path}.{key}"
                if allowed:
                    yield from contract_violations(value[key], extension, child_path)
                else:
                    yield child_path, "additionalProperties", "undeclared property"
    if isinstance(value, dict):
        permitted = allowed_properties(node)
        for key, child in node.fields.items():
            child_path = f"{path}.{key}" if path != "$" else key
            if key not in value:
                if permitted is not None and key not in permitted and key not in node.required:
                    continue
                yield child_path, "missing", "missing declared field"
                continue
            if key in node.required and empty_required(value[key], child):
                yield child_path, "required", "required field is empty"
            yield from contract_violations(value[key], child, child_path)
    if isinstance(value, list) and node.items:
        for index, item in enumerate(value):
            yield from contract_violations(item, node.items, f"{path}[{index}]")


RUNTIME_FIELDS = {"case_id", "status", "sources", "uncertainty", "change_records"}
INDEX_BINDING = "source_index_binding.json"
STATUSES = {"success", "partial", "unverifiable", "refused"}
MATERIAL_SUFFIXES = {".pdf", ".md", ".txt", ".json"}


def case_documents(case, root, excluded, generated_dirs=()):
    """Resolve declared locators before considering labels or mounted files."""
    declarations = []
    uri_prefix = re.compile(r"^[a-z][a-z0-9+.-]*:(?://|/)", re.I)

    def path_like(value):
        return "/" in value or "\\" in value or bool(uri_prefix.match(value))

    def visit(node, material=False, explicit=False):
        if isinstance(node, dict):
            if material:
                identifier = node.get("source_id") or node.get("id")
                locators = [node[key] for key in MATERIAL_LOCATORS
                            if isinstance(node.get(key), (str, list))]
                if locators:
                    selected = next((value for value in locators if value), locators[0])
                    if isinstance(selected, list):
                        paths = [value for value in selected if isinstance(value, str)]
                        declarations.extend((value, identifier, True) for value in paths or [""])
                    else:
                        declarations.append((selected, identifier, True))
                    return
                for key in PATH_LABELS:
                    value = node.get(key)
                    if isinstance(value, str):
                        is_path = path_like(value)
                        if Path(value).suffix.lower() in MATERIAL_SUFFIXES or (
                            is_path and key in {"filename", "file_name", "name"}
                        ):
                            declarations.append((value, identifier, is_path))
                            return
            for key, value in node.items():
                if key not in {"output_contract", "rubric", "examples", "example", "expected_output"}:
                    locator = key in MATERIAL_LOCATORS
                    visit(value, material or key in MATERIAL_KEYS or locator, locator)
        elif isinstance(node, list):
            for value in node:
                visit(value, material, explicit)
        elif material and isinstance(node, str) and "\n" not in node:
            explicit = explicit or path_like(node)
            if explicit or Path(urlsplit(node).path).suffix.lower() in MATERIAL_SUFFIXES:
                declarations.append((node, None, explicit))

    visit(case)
    excluded = {path.resolve() for path in excluded}

    def allowed(path):
        return path.suffix.lower() in MATERIAL_SUFFIXES and path.resolve() not in excluded

    mounted = None

    def discover():
        nonlocal mounted
        if mounted is None:
            generated = {path.resolve() for path in generated_dirs if path.resolve() != root.resolve()}
            mounted = sorted({p.resolve() for p in root.rglob("*") if p.is_file() and allowed(p)
                              and not any(directory in p.resolve().parents for directory in generated)})
        return mounted

    if not declarations:
        documents = discover()
        return [(path, None) for path in documents], (
            [] if documents else [issue("MATERIAL_NOT_FOUND", "No material file in the case input directory")])

    documents, problems = {}, []
    for locator, identifier, explicit in declarations:
        matches = set()
        uri = urlsplit(locator) if uri_prefix.match(locator) else None
        name = unquote(uri.path) if uri else locator
        local = not uri or uri.scheme == "file" and uri.netloc in ("", "localhost")
        if local and name.strip() and "\x00" not in name:
            path = Path(name)
            candidate = path if path.is_absolute() else root / path
            if allowed(candidate) and candidate.is_file():
                matches = {candidate.resolve()}
            elif not explicit:
                matches = {p for p in discover() if p.name == path.name}
        if len(matches) == 1:
            path = next(iter(matches))
            documents.setdefault(path, identifier if isinstance(identifier, str) and identifier.strip() else None)
        else:
            code = "MATERIAL_AMBIGUOUS" if matches else "MATERIAL_NOT_FOUND"
            detail = ("Declared material path does not resolve to a local file" if explicit else
                      "No unique mounted file for declared material")
            problems.append(issue(code, detail, locators=[locator]))
    return list(documents.items()), problems


def contract_problems(result, spec):
    root, warnings = normalize_contract(spec)
    return warnings + [
        issue("CONTRACT_FIELD_INVALID", detail, path=path, keyword=keyword)
        for path, keyword, detail in contract_violations(result, root)
    ]


def project_contract(result, spec, available, protected=RUNTIME_FIELDS):
    """Preserve permitted fields, using null for values still awaiting evidence."""
    root, _ = normalize_contract(spec)
    permitted = allowed_properties(root)
    if permitted is not None:
        for key in result.keys() - permitted:
            del result[key]
    for key, declaration in root.fields.items():
        if key not in protected and (permitted is None or key in permitted):
            result[key] = adapt_value(available.get(key), declaration)
    return result
