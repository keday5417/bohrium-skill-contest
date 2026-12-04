"""Compile case contracts, validate deliverables, and publish explicit transactions."""
import base64
import hashlib
import json
import math
import os
import re
import stat
import tempfile
from pathlib import Path

from translation_batches import TOKEN_START

RUNTIME = ("case_id", "status", "sources", "uncertainty", "change_records")
TYPES = {"object", "array", "string", "integer", "number", "boolean", "null"}
ARTIFACT_GROUPS = ("output_files", "output_artifacts", "required_artifacts", "deliverables",
                   "required_files", "deliverable_files", "expected_files", "artifacts", "files", "outputs")
PATH_FIELD = re.compile(r"(?:translation|translated|alignment|aligned|bilingual|monolingual|glossary|"
                        r"manuscript|document|output|artifact|audit|report|preview|latex|fidelity|"
                        r"revision|editable)[\w]*_(?:path|file|filename)$", re.I)
TEXT_ARTIFACTS = {".md", ".txt", ".tex", ".json", ".csv", ".tsv", ".bib", ".xml", ".html", ".yaml", ".yml"}


def unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def load_json(text):
    def reject(value):
        raise ValueError(f"invalid JSON number {value}")

    def finite(value):
        result = float(value)
        if not math.isfinite(result):
            reject(value)
        return result

    return json.loads(text, object_pairs_hook=unique_pairs, parse_constant=reject, parse_float=finite)


def json_bytes(data):
    return (json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def safe_child(base, name):
    relative = Path(name)
    if relative.is_absolute() or not relative.parts or ".." in relative.parts or "\x00" in str(name):
        raise ValueError(f"path escapes its directory: {name!r}")
    path = base
    for position, part in enumerate(relative.parts):
        path = path / part
        try:
            metadata = path.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(metadata.st_mode):
            raise ValueError(f"symbolic link is outside the workspace boundary: {path}")
        if position + 1 < len(relative.parts):
            if not stat.S_ISDIR(metadata.st_mode):
                raise ValueError(f"path parent is not a directory: {path}")
        elif not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
            raise ValueError(f"expected a regular, unaliased file: {path}")
    return path


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        try:
            os.fsync(fd)
        except OSError as error:
            if error.errno not in {22, 45, 95}:
                raise
    finally:
        os.close(fd)


def atomic_bytes(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".r03-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        sync_dir(path.parent)
    finally:
        if os.path.lexists(temporary):
            os.unlink(temporary)


def atomic_json(path, data):
    atomic_bytes(path, json_bytes(data))


def json_equal(left, right):
    if isinstance(left, bool) or isinstance(right, bool):
        return type(left) is type(right) and left == right
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(json_equal(val, right[key]) for key, val in left.items())
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(json_equal(a, b) for a, b in zip(left, right))
    return ((type(left) is type(right) or type(left) in {int, float} and type(right) in {int, float})
            and left == right)


def pointer_get(document, pointer):
    if pointer == "":
        return document
    if not isinstance(pointer, str) or not pointer.startswith("/"):
        raise ValueError(f"invalid JSON Pointer {pointer!r}")
    for encoded in pointer[1:].split("/"):
        if re.search(r"~(?![01])", encoded):
            raise ValueError(f"invalid JSON Pointer escape {encoded!r}")
        key = encoded.replace("~1", "/").replace("~0", "~")
        if isinstance(document, dict) and key in document:
            document = document[key]
        elif isinstance(document, list) and re.fullmatch(r"0|[1-9]\d*", key) and int(key) < len(document):
            document = document[int(key)]
        else:
            raise ValueError(f"unresolved JSON Pointer {pointer!r}")
    return document


def schema_ref(schema, root):
    from urllib.parse import unquote

    ref = schema.get("$ref")
    if not isinstance(ref, str) or not ref.startswith("#"):
        raise ValueError(f"schema reference must be document-local: {ref!r}")
    return pointer_get(root, unquote(ref[1:]))


def descriptor(spec):
    if isinstance(spec, str):
        key = spec.lower().strip()
        return {"type": key} if key in TYPES else {}
    if isinstance(spec, bool):
        return spec
    if not isinstance(spec, dict):
        return {}
    if type(spec.get("required")) is bool:
        spec = {key: value for key, value in spec.items() if key != "required"}
    if isinstance(spec.get("schema"), (dict, bool)):
        return {"allOf": [spec["schema"], {k: v for k, v in spec.items() if k != "schema"}]}
    return spec


def artifacts_in(value):
    if isinstance(value, str):
        if Path(value).suffix or value.startswith(("/", "../")):
            yield value
    elif isinstance(value, list):
        for item in value:
            yield from artifacts_in(item)
    elif isinstance(value, dict) and value.get("required") is not False:
        for key, item in value.items():
            if key in {"path", "file", "filename", "relative_path", "artifact_path"} or PATH_FIELD.fullmatch(key):
                yield item
            elif key not in {"type", "description", "format", "role", "example", "name", "media_type"}:
                yield from artifacts_in(item)


def compile_contract(case):
    original = case.get("output_contract", {})
    if isinstance(original, list):
        original = {"required": original}
    if not isinstance(original, dict):
        raise ValueError("output_contract must be an object or list of required names")
    root = next((original[k] for k in ("json_schema", "result_schema", "schema")
                 if isinstance(original.get(k), dict)), original)
    layers = [root] if root is original else [root, original]
    fields, direct, field_files, declared = {}, {}, {}, []
    required = set(RUNTIME)
    for layer in layers:
        names = layer.get("required", [])
        if not isinstance(names, list) or any(not isinstance(key, str) for key in names):
            raise ValueError("contract required must list field names")
        required.update(names)
        for field, spec in layer.get("properties", {}).items():
            fields[field] = spec if field not in fields else {"allOf": [fields[field], spec]}
        for key in ("direct_fields", "fields", "output_fields"):
            entries = layer.get(key, {})
            if isinstance(entries, list):
                entries = {entry: {} for entry in entries}
            if not isinstance(entries, dict):
                raise ValueError(f"contract {key} must map field names to descriptors")
            for field, spec in entries.items():
                if not isinstance(spec, dict) or spec.get("required") is not False:
                    required.add(field)
                if isinstance(spec, dict):
                    path = next((spec[k] for k in ("path", "file", "filename", "relative_path") if k in spec), None)
                    if path is not None:
                        if field in field_files and field_files[field] != path:
                            raise ValueError(f"conflicting paths for {field}")
                        field_files[field] = path
                norm = descriptor(spec)
                direct.setdefault(field, []).append(norm)
                fields[field] = norm if field not in fields else {"allOf": [fields[field], norm]}
        for key in ARTIFACT_GROUPS:
            declared.extend(artifacts_in(layer.get(key)))
    for key in ARTIFACT_GROUPS:
        if key.startswith(("output_", "required_", "deliverable_", "expected_")):
            declared.extend(artifacts_in(case.get(key)))
    declared.extend(field_files.values())
    return {"root": root, "outer": layers, "direct": direct, "fields": fields, "required": required,
            "artifacts": list(dict.fromkeys(declared)), "field_files": field_files}


def type_matches(value, kind):
    if kind == "integer":
        return type(value) is int or (type(value) is float and math.isfinite(value) and value.is_integer())
    if kind == "number":
        return type(value) in {int, float}
    return {"object": dict, "array": list, "string": str, "boolean": bool, "null": type(None)}.get(kind) is type(value)


def schema_errors(value, schema, root, at="$", stack=()):
    if schema is True:
        return []
    point = (at, id(schema))
    if not isinstance(schema, dict) or point in stack or len(stack) > 96:
        return [f"{at}: forbidden, malformed or cyclic schema"]

    def walk(item, child, location=at):
        return schema_errors(item, child, root, location, (*stack, point))

    errors = []
    if "$ref" in schema:
        errors.extend(walk(value, schema_ref(schema, root)))
    if "type" in schema:
        kinds = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not kinds or any(kind not in TYPES for kind in kinds):
            return [f"{at}: invalid schema type {schema['type']!r}"]
        if not any(type_matches(value, kind) for kind in kinds):
            return [f"{at}: expected {schema['type']!r}"]
    if "const" in schema and not json_equal(value, schema["const"]):
        errors.append(f"{at}: must equal const {schema['const']!r}")
    if "enum" in schema and not any(json_equal(value, item) for item in schema["enum"]):
        errors.append(f"{at}: value is outside enum {schema['enum']!r}")
    for rule in ("allOf", "anyOf", "oneOf"):
        if rule not in schema:
            continue
        branches = [walk(value, child) for child in schema[rule]]
        matches = branches.count([])
        if rule == "allOf":
            errors.extend(error for branch in branches for error in branch)
        elif not matches or rule == "oneOf" and matches != 1:
            errors.append(f"{at}: {rule} matched {matches}/{len(branches)} branches")
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{at}/{key}: missing required field")
        for key, child in value.items():
            item = properties.get(key, schema.get("additionalProperties", True))
            errors.extend(walk(child, item, at + "/" + key.replace("~", "~0").replace("/", "~1")))
    elif isinstance(value, list) and "items" in schema:
        for number, child in enumerate(value):
            errors.extend(walk(child, schema["items"], f"{at}/{number}"))
    for label, kind in (("Length", str), ("Items", list), ("Properties", dict)):
        if isinstance(value, kind):
            if len(value) < schema.get("min" + label, 0):
                errors.append(f"{at}: violates min{label}={schema['min' + label]}")
            if len(value) > schema.get("max" + label, math.inf):
                errors.append(f"{at}: violates max{label}={schema['max' + label]}")
    if isinstance(value, str) and "pattern" in schema and not re.search(schema["pattern"], value):
        errors.append(f"{at}: pattern mismatch")
    unknown = {"if", "not", "patternProperties", "uniqueItems", "prefixItems", "contains",
               "unevaluatedProperties", "unevaluatedItems", "maximum", "minimum", "propertyNames",
               "dependentRequired", "exclusiveMinimum", "exclusiveMaximum", "multipleOf"} & schema.keys()
    if unknown:
        errors.append(f"{at}: unsupported schema keywords {sorted(unknown)}")
    return errors


def contract_errors(result, case_id, contract):
    if not isinstance(result, dict):
        return ["result must be a JSON object"]
    errors = [f"$/{key}: missing required field" for key in sorted(contract["required"]) if key not in result]
    if "case_id" in result and not json_equal(result["case_id"], case_id):
        errors.append("$/case_id: does not match original case ID")
    defaults = {"status": {"type": "string", "minLength": 1}, "sources": {"type": "array"},
                "uncertainty": {"type": "array"}, "change_records": {"type": "array"}}
    for key, spec in defaults.items():
        if key in result and key not in contract["fields"]:
            errors.extend(schema_errors(result[key], spec, contract["root"], f"$/{key}"))
    for schema in contract["outer"]:
        errors.extend(schema_errors(result, schema, contract["root"]))
    for key, definitions in contract["direct"].items():
        if key in result:
            for schema in definitions:
                errors.extend(schema_errors(result[key], schema, contract["root"], f"$/{key}"))
    return list(dict.fromkeys(errors))


def schema_components(schema, root, seen=()):
    if not isinstance(schema, dict) or id(schema) in seen:
        return
    seen = (*seen, id(schema))
    yield schema
    if "$ref" in schema:
        yield from schema_components(schema_ref(schema, root), root, seen)
    for child in schema.get("allOf", ()):
        yield from schema_components(child, root, seen)


def top_properties(schema, root):
    return {key: value for part in schema_components(schema, root)
            for key, value in part.get("properties", {}).items()}


def project(value, schema, root):
    parts = list(schema_components(schema, root))
    projected = value
    if isinstance(value, dict):
        props = top_properties(schema, root)
        closed = any(part.get("additionalProperties") is False for part in parts)
        projected = {key: project(child, props.get(key, {}), root) for key, child in value.items()
                     if not closed or key in props}
    elif isinstance(value, list):
        child = next((part["items"] for part in parts if "items" in part), {})
        projected = [project(item, child, root) for item in value]
    branches = [branch for part in parts for key in ("anyOf", "oneOf") for branch in part.get(key, ())]
    if branches and schema_errors(projected, schema, root):
        for branch in branches:
            if branch is schema or (isinstance(branch, dict) and "$ref" in branch
                                    and schema_ref(branch, root) is schema):
                continue
            alternative = project(value, branch, root)
            if not schema_errors(alternative, schema, root):
                return alternative
    return projected


def choose(values, schema, root):
    for value in values:
        cooked = project(value, schema, root)
        if not schema_errors(cooked, schema, root):
            return cooked
    return project(values[0], schema, root)


def set_pointer(result, path, value):
    if not path.startswith("/") or path == "/" or re.search(r"~(?![01])", path):
        raise ValueError(f"expected a field JSON Pointer: {path!r}")
    parts = [part.replace("~1", "/").replace("~0", "~") for part in path[1:].split("/")]
    if parts[0] in RUNTIME:
        raise ValueError(f"cannot override runtime provenance: {path}")
    for key in parts[:-1]:
        result = result[int(key)] if isinstance(result, list) else result.setdefault(key, {})
    result[int(parts[-1]) if isinstance(result, list) else parts[-1]] = value


def output_name(output, reference):
    if not isinstance(reference, str) or not reference.strip():
        raise ValueError("artifact path must be a nonempty string")
    if "\\" in reference or re.match(r"^[a-zA-Z][a-zA-Z+.-]*:", reference):
        raise ValueError(f"artifact must be a local output path: {reference!r}")
    path = Path(reference)
    if path.is_absolute():
        try:
            path = path.relative_to(output)
        except ValueError:
            raise ValueError(f"artifact path is outside output: {reference!r}") from None
    if ".." in path.parts or not path.parts or "\x00" in reference:
        raise ValueError(f"artifact path is outside output: {reference!r}")
    return path.as_posix()


def result_artifacts(result, contract):
    refs = list(contract["artifacts"])
    for key, value in result.items():
        if key in ARTIFACT_GROUPS:
            refs.extend(artifacts_in(value))
        if key in contract["field_files"] or PATH_FIELD.fullmatch(key):
            if value is not None:
                refs.append(value)
    return refs


def text_errors(text, label, latex=False):
    errors = []
    if TOKEN_START in text:
        errors.append(f"{label}: leaked internal protection token")
    if "\ufffd" in text or "\x00" in text:
        errors.append(f"{label}: invalid text character")
    if not latex and not re.search(r"\\(?:documentclass|begin\s*\{document\})", text):
        lines, fence = [], None
        for line in text.splitlines():
            match = re.match(r"^\s*(\x60{3,}|~{3,})(.*)$", line)
            if match:
                mark, info = match.groups()
                if not fence:
                    fence = (mark, info.strip().casefold() in {"latex", "tex"})
                elif mark.startswith(fence[0]) and not info.strip():
                    fence = None
                continue
            if not fence or fence[1]:
                lines.append(re.sub(r"\x60+[^\x60]*\x60+", "", line))
        if fence:
            errors.append(f"{label}: unclosed Markdown fence")
        text = "\n".join(lines)
    stack = []
    commands = re.compile(r"(?<!\\)%[^\n]*|(?<!\\)\\verb\*?(?P<delim>[^A-Za-z\s])[^\r\n]*?(?P=delim)"
                          r"|(?<!\\)\\(begin|end)\s*\{([^{}]+)\}")
    position = 0
    while (match := commands.search(text, position)):
        position = match.end()
        action, env = match[2], match[3]
        if action == "begin":
            if env in {"verbatim", "verbatim*", "Verbatim", "lstlisting", "minted", "comment"}:
                end = re.search(r"\\end\s*\{" + re.escape(env) + r"\}", text[position:])
                if end:
                    position += end.end()
                    continue
            stack.append(env)
        elif action == "end":
            if not stack or stack.pop() != env:
                errors.append(f"{label}: mismatched LaTeX environment {env!r}")
                break
    if stack:
        errors.append(f"{label}: unclosed LaTeX environment {stack[-1]!r}")
    return errors


def strings_in(value, path="$"):
    if isinstance(value, str):
        yield value, path
    elif isinstance(value, dict):
        for key, entry in value.items():
            yield key, path + " (key)"
            yield from strings_in(entry, path + "/" + key)
    elif isinstance(value, list):
        for i, entry in enumerate(value):
            yield from strings_in(entry, f"{path}/{i}")


def safe_text(text, label):
    if TOKEN_START in text or "\ufffd" in text or "\x00" in text:
        return text_errors(text, label)
    return []


def validate(result, case_id, contract, output, staged=None):
    errors = contract_errors(result, case_id, contract)
    if not isinstance(result, dict):
        return errors
    for value, label in strings_in(result):
        errors.extend(safe_text(value, label))
        # Evidence fragments can intentionally quote half an environment or fence.
        if (re.match(r"^\$/(?:translation(?:_markdown|_text)?|translated_(?:text|markdown)|"
                     r"bilingual_markdown|monolingual_markdown|manuscript|markdown|latex)(?:/|$)", label)
            or (re.search(r"(?m)^\s*(?:\x60{3,}|~{3,})", value) and not label.startswith("$/sources/"))):
            if not label.endswith(" (key)") and not re.search(r"/(?:source|quote|locator)(?:/|$)", label):
                errors.extend(text_errors(value, label, label == "$/latex"))
    for ref in result_artifacts(result, contract):
        try:
            name = output_name(output, ref)
            if name == "result.json":
                continue
            data = staged[name] if staged is not None and name in staged else safe_child(output, name).read_bytes()
            extension = Path(name).suffix.lower()
            if extension in TEXT_ARTIFACTS:
                decoded = data.decode("utf-8-sig")
                if extension == ".json":
                    parsed = load_json(decoded)
                    for value, label in strings_in(parsed):
                        errors.extend(safe_text(value, f"{name}{label}"))
                elif extension in {".md", ".txt", ".tex"}:
                    errors.extend(text_errors(decoded, name, extension == ".tex"))
                else:
                    errors.extend(safe_text(decoded, name))
        except (OSError, ValueError) as error:
            errors.append(f"artifact {ref!r}: {error}")
    return list(dict.fromkeys(errors))


def sources_for(rendered, quotes):
    translated = [
        {"source_id": row["source_id"], "path": row["path"], "locator": a["locator"],
         "unit_id": a["unit_id"]}
        for row in rendered["alignment"] for a in row["anchors"]
    ]
    retained = [{"source_id": row["source_id"], "path": row["path"],
                 "locator": row["locator"], "unit_id": row["id"]} for row in rendered.get("retained", [])]
    return (translated or retained) + quotes


def role_for(label):
    if re.search(r"align|paragraph|segment", label):
        return "alignment"
    if re.search(r"term|gloss", label):
        return "glossary"
    if re.search(r"audit|fidelity|check|report|qa", label):
        return "audit"
    if re.search(r"change|revision", label):
        return "change_records"
    return "translation"


def artifact_bytes(name, field, rendered, glossary, audit, work, manual):
    if name in manual:
        return safe_child(work, manual[name]).read_bytes()
    suffix = Path(name).suffix.lower()
    role = role_for((field or Path(name).stem).lower())
    if suffix == ".tex":
        docs = rendered["latex"]
        if len(docs) == 1:
            return next(iter(docs.values())).encode()
        match = [text for path, text in docs.items() if Path(path).name == Path(name).name]
        if len(match) == 1:
            return match[0].encode()
    if suffix == ".json":
        values = {"alignment": rendered["alignment"], "glossary": glossary, "audit": audit,
                  "change_records": rendered["change_records"],
                  "translation": {"translation": rendered["markdown"], "alignment": rendered["alignment"]}}
        return json_bytes(values[role])
    if suffix in {".md", ".txt"}:
        if role == "glossary":
            return ("\n".join(f"- {' / '.join(t['source_forms'])} → {t['target']}" for t in glossary) + "\n").encode()
        if role == "audit":
            return ("\n".join(f"- {f['code']} {f['detail']}" for f in audit["findings"]) + "\n").encode()
        return rendered["plain" if suffix == ".txt" else "markdown"].encode()
    raise ValueError(f"prepare {name!r} under work and register it in plan.artifacts")


def candidate(case, contract, rendered, audit, glossary, plan, output, work):
    root = contract["root"]
    fields = top_properties(root, root) | contract["fields"]
    summary = audit["self_check"]
    aligned, markup = rendered["alignment"], rendered["markdown"]
    tex = list(rendered["latex"].values())
    text = tex[0] if len(tex) == 1 else markup
    incomplete = [*audit["gaps"], *audit["pending"], *plan["uncertainty"],
                  *[entry for entry in audit["findings"] if entry["severity"] == "error"]]
    if not incomplete and not (aligned or summary["verbatim_units"]):
        incomplete.append({"code": "SCOPE_EMPTY", "detail": "no completed source content in scope"})
    status = "partial" if incomplete else "success"
    if status == "partial" and not aligned and schema_errors(status, fields.get("status", {}), root):
        for option in ("unable_to_determine", "unavailable", "failed", "error"):
            if not schema_errors(option, fields.get("status", {}), root):
                status = option
                break
    evidence = sources_for(rendered, audit["confirmed_quotes"])
    reasons = [format_gap(gap) for gap in incomplete]
    result = {"case_id": case["case_id"], "status": status,
              "sources": choose([evidence, [e["path"] for e in evidence]], fields.get("sources", {}), root),
              "uncertainty": choose([incomplete, reasons, "\n".join(reasons)],
                                    fields.get("uncertainty", {}), root),
              "change_records": project(rendered["change_records"], fields.get("change_records", {}), root)}
    bindings = plan["field_values"]
    if set(bindings) & set(RUNTIME):
        raise ValueError("field_values cannot override runtime provenance")
    reports = [entry for entry in audit["findings"] if entry["severity"] != "info"]
    alignment_options = [aligned, {row["unit_id"]: row for row in aligned}]
    translation_options = [text, aligned, {"text": text, "markdown": markup, "translation": text,
                           "alignment": aligned, "aligned_paragraphs": aligned, "paragraphs": aligned}]
    term_options = [glossary, {t["source_forms"][0]: t["target"] for t in glossary}]
    aliases = {"translation": translation_options, "manuscript": translation_options, "latex": tex,
               "fidelity_checks": [summary, reports, {"self_check": summary, "findings": reports}],
               "fidelity_report": [audit, reports, summary], "self_check": [summary],
               "warnings": [[entry for entry in reports if entry["severity"] == "warn"]]}
    for keys, values in (
        ("translation_markdown translated_markdown bilingual_markdown monolingual_markdown markdown", [markup]),
        ("translation_text translated_text", [rendered["plain"]]),
        ("alignment aligned_paragraphs aligned_segments paragraphs segments", alignment_options),
        ("glossary terminology term_glossary", term_options),
    ):
        aliases.update(dict.fromkeys(keys.split(), values))
    fixed = {output_name(output, ref) for ref in contract["artifacts"]}
    manual = {output_name(output, key): value for key, value in plan["artifacts"].items()}
    path_fields = {}
    for key in sorted((set(fields) | contract["required"] | set(bindings)) - set(RUNTIME)):
        schema = fields.get(key, {})
        is_path = key in contract["field_files"] or PATH_FIELD.fullmatch(key)
        if key in bindings:
            result[key] = bindings[key]
        elif is_path:
            result[key] = bind_path(key, schema, root, fixed, contract["field_files"], bool(tex))
        elif aliases.get(key):
            result[key] = choose(aliases[key], schema, root)
        elif key in ARTIFACT_GROUPS and fixed:
            names = sorted(fixed - {"result.json"})
            result[key] = choose([names, [{"path": name} for name in names]], schema, root)
        if is_path and result.get(key) is not None:
            path_fields[output_name(output, result[key])] = key
    closed = any(part.get("additionalProperties") is False for part in contract["outer"])
    closed = closed or any(part.get("additionalProperties") is False for part in schema_components(root, root))
    delivery = {key for key, values in aliases.items() if values in (translation_options, alignment_options, tex, [markup])
                or key in {"translation_text", "translated_text"}}
    if not closed:
        if not path_fields and not fixed - {"result.json"} and not delivery & result.keys():
            result["translation"] = text
        result.setdefault("self_check", summary)
    for key, value in plan["json_pointer_values"].items():
        set_pointer(result, key, value)
    expected = {output_name(output, name) for name in result_artifacts(result, contract)}
    if tex and len(tex) > 1 and not any(Path(name).suffix == ".tex" for name in expected):
        for n, doc in enumerate(tex, 1):
            name = f"translation-draft-{n}.tex"
            manual.setdefault(name, name)
    staged, errors = {}, []
    for name in sorted(expected | set(manual)):
        if name != "result.json":
            try:
                staged[name] = artifact_bytes(name, path_fields.get(name), rendered, glossary, audit, work, manual)
            except (OSError, ValueError) as error:
                errors.append(str(error))
        elif name in manual:
            errors.append("plan.artifacts cannot replace result.json")
    return result, staged, list(dict.fromkeys(errors + validate(result, case["case_id"], contract, output, staged)))


def format_gap(gap):
    if not isinstance(gap, dict):
        return str(gap)
    return " ".join(str(gap[key]) for key in ("path", "locator", "unit_id", "detail") if key in gap)


def bind_path(key, schema, root, fixed, declared, tex):
    label = re.sub(r"_(?:path|file|filename)$", "", key)
    role = role_for(label)
    default_suffix = ".json" if role in {"alignment", "glossary", "audit"} else ".tex" if tex else ".md"
    literal = [part["const"] for part in schema_components(schema, root) if isinstance(part.get("const"), str)]
    matches = sorted(name for name in fixed - {"result.json"}
                     if label in Path(name).stem or role_for(Path(name).stem) == role)
    return declared.get(key) or next(iter(literal or matches), label + default_suffix)


JOURNAL = "publish-transaction.json"


def recover(output, work):
    journal = safe_child(work, JOURNAL)
    if not journal.exists():
        return False
    manifest = load_json(journal.read_text(encoding="utf-8"))
    if manifest["output"] != str(output):
        raise ValueError("transaction belongs to a different output directory")
    entries = []
    for item in manifest["entries"]:
        target = safe_child(output, item["name"])
        actual = digest(target.read_bytes()) if target.exists() else None
        entries.append((item, target, actual))
    if not all(actual == item["after"] for item, _, actual in entries):
        for item, target, actual in reversed(entries):
            original = base64.b64decode(item["original"], validate=True) if item["original"] is not None else None
            before = digest(original) if original is not None else None
            if before == actual:
                continue
            if actual != item["after"]:
                raise ValueError(f"external change prevents recovery of {target.name}")
            if original is None:
                target.unlink()
                sync_dir(target.parent)
            else:
                atomic_bytes(target, original)
    journal.unlink()
    sync_dir(work)
    return True


def publish(result, staged, output, work):
    """Write artifacts first and commit by replacing result.json last."""
    recover(output, work)
    outputs = {**staged, "result.json": json_bytes(result)}
    entries = []
    for name, value in outputs.items():
        target = safe_child(output, name)
        previous = target.read_bytes() if target.exists() else None
        if previous != value:
            original = base64.b64encode(previous).decode() if previous is not None else None
            entries.append({"name": name, "original": original, "after": digest(value)})
    if not entries:
        return False
    atomic_json(safe_child(work, JOURNAL), {"output": str(output), "entries": entries})
    try:
        for item in entries:
            name = item["name"]
            atomic_bytes(safe_child(output, name), outputs[name])
    except (OSError, ValueError):
        recover(output, work)
        raise
    recover(output, work)
    return True


def verify(case, output, work):
    errors, warnings = [], []
    actual = None
    try:
        if safe_child(work, JOURNAL).exists():
            errors.append("unfinished publication; run finalize to recover")
        path = safe_child(output, "result.json")
        result = load_json(path.read_text(encoding="utf-8"))
        errors.extend(validate(result, case["case_id"], compile_contract(case), output))
        if isinstance(result, dict):
            actual = result.get("status")
            if actual == "partial" and not result.get("uncertainty"):
                warnings.append({"code": "PARTIAL_WITHOUT_LIMITS", "detail": "identify the incomplete scope"})
            if actual == "success" and not result.get("sources"):
                warnings.append({"code": "SOURCE_EVIDENCE_THIN", "detail": "include actual source anchors"})
    except (OSError, ValueError, TypeError, KeyError, RecursionError, re.error) as error:
        errors.append(str(error))
    return {"status": "error" if errors else "success", "result_status": actual, "errors": errors,
            "warnings": warnings}
