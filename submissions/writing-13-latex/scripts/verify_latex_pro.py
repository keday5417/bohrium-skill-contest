#!/usr/bin/env python3
"""Read a saved Harbor result and check its contract and declared artifacts."""
import argparse
import hashlib
import json
import math
import re
from functools import partial
from pathlib import Path
from tempfile import NamedTemporaryFile

ENVELOPE = {"case_id", "status", "sources", "uncertainty", "change_records"}
TYPES = {"object": (dict,), "array": (list,), "string": (str,), "integer": (int,),
         "number": (int, float), "boolean": (bool,), "null": (type(None),)}
WRAPPERS = ("direct_fields", "fields", "output_fields", "required_fields")
SCHEMAS = ("schema", "json_schema", "result_schema")
COUNTS = {"minItems": list, "maxItems": list, "minLength": str, "maxLength": str}
RULES = set(COUNTS) | {"type", "properties", "required", "allOf", "items", "additionalProperties",
                       "const", "enum", "pattern", "minimum", "maximum", "uniqueItems"}
META = {"$schema", "$id", "$comment", "title", "format", "description", "default",
        "examples", "example", "deprecated", "readOnly", "writeOnly"}
UNSUPPORTED = set("$ref $defs definitions oneOf anyOf not if then else dependentRequired dependentSchemas contains "
                  "patternProperties unevaluatedProperties prefixItems minProperties maxProperties exclusiveMinimum "
                  "exclusiveMaximum multipleOf propertyNames".split())
INCLUDE = re.compile(r"\\(?:input|include)\s*(?:\{([^{}#\\]+)\}|[ \t]+([^\s{}%#\\]+))")
TEX_TOKENS = re.compile(r"\\(begin|end)\s*\{([\w*@.-]+)\}|" + INCLUDE.pattern + r"|([{}])")
LITERAL = re.compile(
    r"\\begin\s*\{(?P<env>verbatim\*?|Verbatim|BVerbatim|LVerbatim|lstlisting|minted|comment)\}.*?"
    r"^[ \t]*\\end\s*\{(?P=env)\}|\\verb\*?(?P<d>[^\w\s])[^\r\n]*?(?P=d)|\\[^\w\n]|%[^\n]*", re.S | re.M)
REF = re.compile(r"\\(label|ref|pageref|autoref|nameref|eqref|[cC](?:page)?ref(?:range)?)"
                 r"\*?\s*\{([^{}]+)\}(?:\s*\{([^{}]+)\})?")
CITE = re.compile(r"\\(?:[a-zA-Z]*[cC]ite[a-zA-Z]*|nocite)\*?"
                  r"\s*(?:\[[^\]]*\]\s*){0,2}\{([^{}]+)\}")
GARBLED = re.compile(r"\ufffd|[\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]|\(cid:\s*\d+\)", re.I)
FENCE = re.compile(r"^ {0,3}(?:> ?)*(\x60{3,}|~{3,})(.*)$")
TEXT_SUFFIXES = {".tex", ".bib", ".cls", ".sty", ".bst", ".bbx", ".cbx", ".lbx", ".md", ".txt"}
ARTIFACT_SUFFIXES = TEXT_SUFFIXES | {".pdf", ".png", ".svg", ".eps", ".jpg", ".jpeg", ".csv", ".json", ".zip", ".bbl"}
ARTIFACTS = {"artifact", "artifacts", "artifact_paths", "deliverables", "files", "outputs", "manuscript", "project", "main_tex",
             "tex", "latex", "latex_source", "editable_sources", "editable_artifacts", "preview", "previews"}

def read_json(path):
    def pairs(entries):
        result = {}
        for key, value in entries:
            if key in result:
                raise ValueError(f"Duplicate JSON key {key!r}")
            result[key] = value
        return result
    def finite(raw):
        value = float(raw)
        if math.isfinite(value):
            return value
        raise ValueError(f"Non-finite JSON number {raw!r}")
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=pairs, parse_float=finite, parse_constant=finite)

def write_text(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        stage = Path(stream.name)
        try:
            stream.write(value)
            stream.close()
            stage.replace(path)
        finally:
            stage.unlink(missing_ok=True)
def write_json(path, value):
    write_text(path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
def fingerprint(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1048576), b""):
            digest.update(chunk)
        return {"bytes": stream.tell(), "sha256": digest.hexdigest()}
def strip_tex(text):
    return LITERAL.sub(lambda match: re.sub(r"[^\r\n]", " ", match[0]), text)
def input_path(root, parent, name):
    name = Path(name.strip())
    for base in (root, parent):
        for token in ([name, Path(str(name) + ".tex")] if not name.suffix else [name]):
            path = (base / token).resolve()
            if path.is_relative_to(root) and path.is_file():
                return path
    return None
def equal(left, right):
    if type(left) in TYPES["number"] and type(right) in TYPES["number"]:
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(equal(v, right[k]) for k, v in left.items())
    if isinstance(left, list):
        return len(left) == len(right) and all(equal(a, b) for a, b in zip(left, right))
    return left == right
def field_rules(spec):
    if isinstance(spec, list):
        for row in spec:
            if isinstance(row, str):
                yield row, True, True
            elif isinstance(row, dict):
                key = next((row[k] for k in ("name", "field", "key") if isinstance(row.get(k), str)), None)
                yield from field_rules({key: {k: v for k, v in row.items() if k not in ("name", "field", "key")}}
                                       if key else row)
            else:
                raise ValueError("A declared field must be a name or object.")
        return
    if not isinstance(spec, dict):
        raise ValueError("Field declarations must be a list or object.")
    for key, rule in spec.items():
        required = True
        if isinstance(rule, dict) and type(rule.get("required")) is bool:
            required = rule["required"]
            rule = {k: v for k, v in rule.items() if k != "required"}
        yield key, rule, required

def contract_fields(spec, bare):
    props, required = spec.get("properties", {}), spec.get("required", [])
    if not isinstance(props, dict) or not isinstance(required, list) or any(type(k) is not str for k in required):
        raise ValueError("Invalid properties or required declaration.")
    fields = [(k, props.get(k, True), k in required) for k in dict.fromkeys([*props, *required])]
    for wrapper in WRAPPERS:
        if wrapper in spec:
            fields.extend(field_rules(spec[wrapper]))
    if bare:
        # A flat contract can require fields literally named title or format.
        known = RULES | set(WRAPPERS) | set(SCHEMAS)
        flat = {k: v for k, v in spec.items() if k not in known and not k.startswith("$")
                and (not (spec.keys() & known) or k not in META or isinstance(v, dict)
                     or isinstance(v, str) and v in TYPES)}
        fields.extend(field_rules(flat))
    return fields

def contract_branches(spec):
    return [*(spec[k] for k in SCHEMAS if k in spec), *spec.get("allOf", [])]

def required_keys(spec, bare=True):
    if isinstance(spec, list):
        spec = {"fields": spec}
    if not isinstance(spec, dict):
        return set()
    keys = {key for key, _, needed in contract_fields(spec, bare) if needed}
    for branch in contract_branches(spec):
        keys.update(required_keys(branch, bare=False))
    return keys

def validate(value, spec, error, loc="$", bare=False, warn=None):
    if isinstance(spec, list):
        spec = {"fields": spec}
    elif isinstance(spec, str) and spec in TYPES:
        spec = {"type": spec}
    # Text descriptions are field declarations in a flat or wrapped contract.
    if not bare and (spec is True or isinstance(spec, str)):
        return
    if not isinstance(spec, dict):
        error("schema", loc, "Forbidden value or invalid schema.")
        return
    unsupported = spec.keys() & UNSUPPORTED
    known = RULES | set(WRAPPERS) | set(SCHEMAS)
    if unsupported or not bare and spec.keys() - known - META:
        (warn or error)("unsupported_schema", loc, f"Check these schema keys manually: {sorted(unsupported or spec.keys() - known - META)}")
    if "type" in spec:
        kinds = spec["type"] if isinstance(spec["type"], list) else [spec["type"]]
        if not kinds or any(not isinstance(k, str) or k not in TYPES for k in kinds):
            raise ValueError(f"Invalid type declaration at {loc}.")
        if not any(type(value) in TYPES[k] for k in kinds):
            error("type", loc, f"Expected {spec['type']!r}.")
    if "const" in spec and not equal(value, spec["const"]):
        error("const", loc, f"Expected {spec['const']!r}.")
    if "enum" in spec and (type(spec["enum"]) is not list or not any(equal(value, item) for item in spec["enum"])):
        error("enum", loc, "Value is outside the declared enum.")
    for key, kind in COUNTS.items():
        if key not in spec:
            continue
        limit = spec[key]
        if type(limit) is not int or limit < 0:
            raise ValueError(f"Invalid {key} at {loc}.")
        if not isinstance(value, kind) or (len(value) < limit if key.startswith("min") else len(value) > limit):
            error(key, loc, f"Expected {key} {limit}.")
    if isinstance(value, str) and "pattern" in spec and not re.search(spec["pattern"], value):
        error("pattern", loc, "String does not match the declared pattern.")
    if type(value) in TYPES["number"] and not spec.get("minimum", -math.inf) <= value <= spec.get("maximum", math.inf):
        error("range", loc, "Value is outside the declared numeric range.")
    if isinstance(value, list):
        for i, item in enumerate(value):
            item_loc = f"{loc}[{i}]"
            validate(item, spec.get("items", True), warn or error, item_loc, warn=warn)
            if spec.get("uniqueItems") and any(equal(item, other) for other in value[:i]):
                (warn or error)("uniqueItems", item_loc, "Repeated array item.")
    if isinstance(value, dict):
        fields = contract_fields(spec, bare)
        field_error = error if loc == "$" else warn or error
        for key, rule, needed in fields:
            if key in value:
                validate(value[key], rule, field_error, f"{loc}.{key}", warn=warn)
            elif needed:
                field_error("required", f"{loc}.{key}", "Missing output_contract field.")
        if loc != "$" and "additionalProperties" in spec:
            allowed = {key for key, _, _ in fields}
            for key in sorted(value.keys() - allowed):
                validate(value[key], spec["additionalProperties"], warn or error, f"{loc}.{key}", warn=warn)
    for branch in contract_branches(spec):
        validate(value, branch, error, loc, warn=warn)
def walk_json(value, loc="$", active=False, explicit=False):
    if isinstance(value, dict):
        for k, v in value.items():
            origin = active is None or k in ENVELOPE or k.startswith(("source_", "input_")) or k in {
                "url", "uri", "description", "title"}
            named = active and (k in {"path", "file"} or k.endswith(("_path", "_paths", "_file", "_files")))
            yield from walk_json(v, f"{loc}.{k}", None if origin else active or k in ARTIFACTS,
                                 not origin and (named or k in {"project", "main_tex", "artifact_paths"}))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from walk_json(item, f"{loc}[{i}]", active, explicit)
    elif isinstance(value, str):
        clean = bool(value and not re.search(r"[\x00\r\n\\{}]", value))
        suffix = Path(value).suffix.lower() if clean else ""
        path = explicit or clean and active is not None and (value.startswith("/app/output/") or
                active and (suffix in ARTIFACT_SUFFIXES or "/" in value and bool(suffix)))
        yield loc, value, path
def inspect_text(text, loc, error, markdown=False):
    if GARBLED.search(text):
        error("garbled_text", loc, "Contains U+FFFD, a private-use character or a CID placeholder.")
    if not markdown:
        return
    opened = ""
    for match in filter(None, map(FENCE.match, text.splitlines())):
        marker, rest = match.groups()
        if opened and marker.startswith(opened) and not rest.strip():
            opened = ""
        elif not opened and (marker[0] == "~" or chr(96) not in rest):
            opened = marker
    if opened:
        error("markdown_fence", loc, "Unclosed fenced code block.")

def source_structure(tex, root, error):
    parsed = {p: list(TEX_TOKENS.finditer(s)) for p, s in tex.items()}
    included = {input_path(root, p.parent, m[3] or m[4]) for p, matches in parsed.items()
                for m in matches if m[3] or m[4]}
    visited = set()
    def walk(p, stack, braces, trail):
        visited.add(p)
        for match in parsed[p]:
            kind, env, braced, bare, brace = match.groups()
            if braced or bare:
                target = input_path(root, p.parent, braced or bare)
                if target in tex and target not in trail:
                    walk(target, stack, braces, trail | {target})
                continue
            loc = f"{p.relative_to(root) if p.is_relative_to(root) else p.name}:{tex[p].count(chr(10), 0, match.start()) + 1}"
            if brace == "{":
                braces.append(loc)
            elif brace == "}":
                if braces:
                    braces.pop()
                else:
                    error("brace_mismatch", loc, "Unexpected closing brace.")
            elif kind == "begin":
                stack.append((env, loc))
            elif not stack or stack.pop()[0] != env:
                error("environment_mismatch", loc, f"Unexpected end of {env!r}.")
    for p in sorted(set(tex) - included) + sorted(tex):
        if p not in visited:
            stack, braces = [], []
            walk(p, stack, braces, {p})
            for env, loc in stack:
                error("environment_mismatch", loc, f"Unclosed environment {env!r}.")
            for loc in braces:
                error("brace_mismatch", loc, "Unclosed opening brace.")
def delivery(result, out, work, tex_dir, error, warn):
    if not tex_dir.is_relative_to(out):
        raise ValueError("Editable source scan must remain inside the output directory.")
    artifacts = set()
    for loc, value, is_path in walk_json(result):
        inspect_text(value, loc, error, markdown=not is_path)
        if is_path:
            path = (out / value).resolve() if value.strip() and not re.search(r"[\x00\r\n]", value) else None
            if path is None or not path.is_relative_to(out) or not path.exists():
                error("missing_artifact", loc, f"Declared artifact is absent or outside the output directory: {value!r}.")
            else:
                artifacts.add(path)
    files = {item for root in artifacts | {tex_dir} for item in (root.rglob("*") if root.is_dir() else [root])}
    texts = {}
    for path in sorted(p for p in files if p.suffix.lower() in TEXT_SUFFIXES and p.is_file()):
        loc = str(path.relative_to(out))
        if not path.resolve().is_relative_to(out):
            error("external_artifact", loc, "Artifact resolves outside the output directory.")
            continue
        raw = path.read_text(encoding="utf-8")
        inspect_text(raw, loc, error, markdown=path.suffix.lower() in {".md", ".txt"})
        texts[path] = strip_tex(raw)
    tex = {p: s for p, s in texts.items() if p.suffix.lower() == ".tex"}
    if not tex:
        warn("missing_editable_tex", "$", "No editable .tex delivery was found.")
    env_root = tex_dir if tex_dir.is_dir() and all(p.is_relative_to(tex_dir) for p in tex) else out
    source_structure(tex, env_root, error)
    combined = "\n".join(tex.values())
    labels = {m[2].strip() for m in REF.finditer(combined) if m[1] == "label"}
    refs = {k.strip() for m in REF.finditer(combined) if m[1] != "label"
            for group in (m[2], m[3] if m[1].endswith("range") else None) if group for k in group.split(",")}
    keys = set(re.findall(r"@\w+\s*[({]\s*([^,\s{}]+)\s*,", "\n".join(s for p, s in texts.items() if p.suffix == ".bib")))
    keys.update(re.findall(r"\\bibitem(?:\[[^\]]*\])?\s*\{([^{}]+)\}", combined))
    cites = {k.strip() for m in CITE.finditer(combined) for k in m[1].split(",")}
    for code, missing in (("undefined_reference", refs - labels), ("undefined_citation", cites - keys - {"*"})):
        for key in sorted(k for k in missing if k and "\\" not in k and "#" not in k):
            warn(code, key, "Missing from literal delivered definitions. Check the rendered build.")
    if re.search(r"\\resizebox\s*\{\s*\\textwidth\s*\}", combined):
        warn("resizebox_textwidth", "$", "Check actual column widths and effective text size.")
    try:
        manifest = read_json(work / "build_manifest.json")
        if not isinstance(manifest, dict):
            manifest = {}
    except (OSError, ValueError, AttributeError):
        manifest = {}
    status, qa = manifest.get("status"), manifest.get("pdf_qa")
    if result.get("status") == "success" and status != "compiled":
        warn("build_status_conflict", "$.status", "Success conflicts with missing or nonconverged build evidence.")
    qa = qa if isinstance(qa, dict) else {}
    previews = qa.get("previews")
    previews = previews if isinstance(previews, list) else []
    if status == "compiled" and qa.get("status") != "passed":
        warn("build_qa_incomplete", "$.status", "The build PDF has outstanding QA checks or findings.")
    if not (any(p.suffix.lower() == ".png" and p.is_file() for p in artifacts | files)
            or any(isinstance(p, str) and (work / p).is_file() for p in previews)):
        warn("missing_previews", "$", "No PNG preview was found for visual review.")
    diagnostics = manifest.get("diagnostics")
    for item in diagnostics if isinstance(diagnostics, list) else []:
        if isinstance(item, dict) and item.get("category") in {"overfull_hbox", "overfull_vbox", "font_warning"}:
            warn(item["category"], item.get("file", "$"), item.get("message", "Inspect the native log and preview."))

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key, default in (("case-json", "/input/case.json"), ("output-dir", "/app/output"),
                         ("work-dir", "/app/work"), ("tex-dir", None)):
        parser.add_argument("--" + key, type=Path, default=default)
    args = parser.parse_args()
    out, work = args.output_dir.resolve(), args.work_dir.resolve()
    report = {"errors": [], "warnings": []}
    def record(bucket, code, path, message):
        report[bucket].append({"code": code, "path": path, "message": message})
    error, warn = partial(record, "errors"), partial(record, "warnings")
    try:
        case, result = read_json(args.case_json), read_json(out / "result.json")
        if not isinstance(case, dict) or not isinstance(result, dict):
            raise ValueError("Case and result must be JSON objects.")
        validate(result, {"required": sorted(ENVELOPE)}, error)
        case_id, result_id = case.get("case_id"), result.get("case_id")
        if case_id is None or type(case_id) is not type(result_id) or not equal(result_id, case_id):
            error("case_id", "$.case_id", "Must match the actual case identifier.")
        if not isinstance(result.get("status"), str) or not result["status"].strip():
            error("status", "$.status", "Expected an explicit status string.")
        validate(result, case["output_contract"], error, bare=True, warn=warn)
        delivery(result, out, work, (args.tex_dir or out).resolve(), error, warn)
    except (OSError, ValueError, TypeError, AttributeError, KeyError, re.error, RecursionError) as exc:
        error("invalid_input", "$", str(exc))
    report["passed"] = not report["errors"]
    report["status"] = "success" if report["passed"] else "failed"
    write_json(work / "verify_report.json", report)
    print(json.dumps(report, ensure_ascii=False))
    return int(not report["passed"])
if __name__ == "__main__":
    raise SystemExit(main())
