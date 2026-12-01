#!/usr/bin/env python3
"""Validate a saved Harbor result and its editable LaTeX delivery."""
import argparse
import hashlib
import json
import math
import re
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

ENVELOPE = {"case_id", "status", "sources", "uncertainty", "change_records"}
TYPES = {"object": dict, "array": list, "string": str, "integer": int,
         "number": (int, float), "boolean": bool, "null": type(None)}
WRAPPERS = ("direct_fields", "fields", "output_fields", "required_fields")
SCHEMAS = ("schema", "json_schema", "result_schema")
RULES = {"type", "properties", "required", "allOf", "items", "additionalProperties",
         "const", "enum", "minItems", "maxItems", "minLength", "maxLength", "pattern",
         "minimum", "maximum", "uniqueItems"}
META = {"$schema", "$id", "$comment", "title", "format", "description", "default",
        "examples", "example", "deprecated", "readOnly", "writeOnly"}
UNSUPPORTED = {"$ref", "$defs", "definitions", "oneOf", "anyOf", "not", "if", "then", "else",
               "dependentRequired", "dependentSchemas", "contains", "patternProperties",
               "unevaluatedProperties", "prefixItems", "minProperties", "maxProperties",
               "minContains", "maxContains", "propertyNames", "exclusiveMinimum",
               "exclusiveMaximum", "multipleOf", "unevaluatedItems", "$dynamicRef"}
INCLUDE = re.compile(r"\\(?:input|include)\s*\{([^{}#\\]+)\}|\\input[ \t]+([^\s{}%#\\]+)")
TEX_TOKENS = re.compile(r"\\(?:begin|end)\s*\{[^{}]+\}|(?:" + INCLUDE.pattern + ")")
LITERAL = re.compile(
    r"\\begin\s*\{(?P<env>verbatim\*?|Verbatim|lstlisting|minted|comment)\}.*?"
    r"\\end\s*\{(?P=env)\}|\\verb\*?(?P<d>[^\w\s])[^\r\n]*?(?P=d)|\\[^\n]|%[^\n]*", re.S)
LABEL = re.compile(r"(?<!\\)\\(label|(?:page|auto|name|[cC])?ref|[cC]pageref|eqref|[cC]refrange)"
                   r"\*?\s*\{([^{}]+)\}(?:\s*\{([^{}]+)\})?")
CITE = re.compile(r"(?<!\\)\\(?:[a-zA-Z]*[cC]ite[a-zA-Z]*|nocite)\*?\s*"
                  r"(?:\[[^\]]*\]\s*){0,2}\{([^{}]+)\}")
PUA = re.compile(r"[\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]")
SOURCE_SUFFIXES = {".tex", ".bib", ".cls", ".sty", ".bst", ".bbx", ".cbx", ".lbx"}
ARTIFACT_KEYS = {"artifacts", "deliverables", "files", "outputs", "manuscript", "project",
                 "main_tex", "tex", "latex", "latex_source", "editable_sources", "editable_artifacts"}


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
        if not math.isfinite(value):
            raise ValueError(f"Non-finite JSON number {raw!r}")
        return value

    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=pairs,
                      parse_float=finite, parse_constant=finite)


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        stage = Path(handle.name)
        try:
            json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write("\n")
            handle.close()
            stage.replace(path)
        finally:
            stage.unlink(missing_ok=True)


def fingerprint(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1048576), b""):
            digest.update(chunk)
    return {"bytes": path.stat().st_size, "sha256": digest.hexdigest()}


def schema(spec):
    if isinstance(spec, str):
        return {"type": spec} if spec in TYPES else {}
    if isinstance(spec, list):
        return {"direct_fields": spec}
    return spec


def direct_fields(spec):
    if isinstance(spec, dict):
        for key, rule in spec.items():
            optional = isinstance(rule, dict) and rule.get("required") is False
            if isinstance(rule, dict) and type(rule.get("required")) is bool:
                rule = {k: v for k, v in rule.items() if k != "required"}
            yield key, rule, not optional
    elif isinstance(spec, list):
        for row in spec:
            if isinstance(row, str):
                yield row, True, True
            elif isinstance(row, dict):
                key = next((row[k] for k in ("name", "field", "key") if isinstance(row.get(k), str)), None)
                if key is None:
                    yield from direct_fields(row)
                else:
                    rules = {k: v for k, v in row.items() if k not in {"name", "field", "key", "required"}}
                    yield key, rules, row.get("required") is not False
            else:
                raise ValueError(f"Invalid direct field declaration {row!r}")
    else:
        raise ValueError("A field wrapper requires an object or list")


def contract_parts(spec, bare, validate=True):
    properties = spec.get("properties", {})
    required = spec.get("required", [])
    all_of = spec.get("allOf", [])
    if not isinstance(properties, dict) or not isinstance(all_of, list):
        raise ValueError("properties must be an object and allOf must be an array")
    if not isinstance(required, list) or any(not isinstance(k, str) for k in required):
        raise ValueError("required must be an array of field names")
    fields = [(key, rule, False) for key, rule in properties.items()]
    fields.extend((key, True, True) for key in required)
    for wrapper in WRAPPERS:
        if wrapper in spec:
            fields.extend(direct_fields(spec[wrapper]))
    reserved = RULES | set(WRAPPERS) | set(SCHEMAS) | UNSUPPORTED
    if bare:
        shaped = bool(spec.keys() & (RULES | set(SCHEMAS) | set(WRAPPERS)))
        for key, rule, needed in direct_fields({k: v for k, v in spec.items()
                                               if k not in reserved and not k.startswith("$")}):
            typed = isinstance(rule, str) and rule in TYPES
            if not shaped or key not in META or key in {"title", "format"} and (typed or isinstance(rule, dict)):
                fields.append((key, rule, needed))
    elif validate:
        unknown = spec.keys() - reserved - META
        if unknown:
            raise ValueError("Unknown schema keyword(s) " + ", ".join(sorted(unknown)))
    unsupported = spec.keys() & UNSUPPORTED
    if unsupported and validate:
        raise ValueError("Unsupported schema keyword(s) " + ", ".join(sorted(unsupported)))
    return fields, [*(spec[k] for k in SCHEMAS if k in spec), *all_of]


def declared(spec, bare=True):
    spec = schema(spec)
    if not isinstance(spec, dict):
        return set()
    fields, branches = contract_parts(spec, bare, validate=False)
    return {key for key, _, _ in fields}.union(*(declared(branch, bare=False) for branch in branches))


def equal(left, right):
    if type(left) in (int, float) and type(right) in (int, float):
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(equal(value, right[key]) for key, value in left.items())
    if isinstance(left, list):
        return len(left) == len(right) and all(equal(a, b) for a, b in zip(left, right))
    return left == right


def contract_check(value, spec, error, loc="$", bare=False):
    spec = schema(spec)
    if spec is False:
        error("schema", loc, "Value is forbidden by the schema.")
    if not isinstance(spec, dict):
        if spec is not True and spec is not False and spec is not None:
            error("schema", loc, "Invalid schema declaration.")
        return
    fields, branches = contract_parts(spec, bare)
    if "type" in spec:
        kinds = spec["type"] if isinstance(spec["type"], list) else [spec["type"]]
        if not kinds or any(not isinstance(k, str) or k not in TYPES for k in kinds):
            raise ValueError(f"{loc}: invalid type declaration")
        if not any(type(value) in (TYPES[k] if k == "number" else (TYPES[k],))
                   or k == "integer" and type(value) is float and value.is_integer() for k in kinds):
            error("type", loc, f"Expected {spec['type']!r}.")
    if "const" in spec and not equal(value, spec["const"]):
        error("const", loc, f"Expected {spec['const']!r}.")
    if "enum" in spec and (not isinstance(spec["enum"], list)
                           or not any(equal(value, item) for item in spec["enum"])):
        error("enum", loc, "Value is outside the declared enum.")
    for key, dtype in (("minItems", list), ("maxItems", list), ("minLength", str), ("maxLength", str)):
        if key in spec:
            limit = spec[key]
            if type(limit) is not int or limit < 0:
                raise ValueError(f"{loc}: invalid {key}")
            if not isinstance(value, dtype) or (len(value) < limit if key.startswith("min") else len(value) > limit):
                error(key, loc, f"Expected {key} {limit}.")
    if isinstance(value, str) and "pattern" in spec and not re.search(spec["pattern"], value):
        error("pattern", loc, f"Expected pattern {spec['pattern']!r}.")
    if type(value) in (int, float):
        if value < spec.get("minimum", -math.inf) or value > spec.get("maximum", math.inf):
            error("range", loc, "Outside the declared numeric range.")
    if isinstance(value, list):
        for i, item in enumerate(value):
            if "items" in spec:
                contract_check(item, spec["items"], error, f"{loc}[{i}]")
            if spec.get("uniqueItems") and any(equal(item, other) for other in value[:i]):
                error("uniqueItems", f"{loc}[{i}]", "Repeated array item.")
    if isinstance(value, dict):
        for key, rule, required in fields:
            target = f"{loc}.{key}"
            if key in value:
                contract_check(value[key], rule, error, target)
            elif required:
                error("required", target, "Missing output_contract field.")
        recognized = {key for key, _, _ in fields}
        if loc == "$":
            recognized |= ENVELOPE
        for key in sorted(value.keys() - recognized):
            if "additionalProperties" in spec:
                contract_check(value[key], spec["additionalProperties"], error, f"{loc}.{key}")
    for branch in branches:
        contract_check(value, branch, error, loc)


def strip_tex(text):
    def mask(match):
        value = match[0]
        if len(value) == 2 and value.startswith("\\"):
            return "  " if value == "\\\\" else value
        return re.sub(r"[^\r\n]", " ", value)
    return LITERAL.sub(mask, text)


def input_path(project, parent, value):
    path = Path(value.strip())
    choices = [path] if path.suffix else [path.with_suffix(".tex"), path]
    for base in (project, parent):
        for item in choices:
            candidate = (base / item).resolve()
            if candidate.is_relative_to(project) and candidate.is_file():
                return candidate
    return None


def artifact_paths(value, active=False):
    if isinstance(value, dict):
        for key, item in value.items():
            if key not in ENVELOPE and not key.startswith(("source_", "input_")):
                enabled = key in ARTIFACT_KEYS or key.endswith(("_path", "_paths", "_file", "_files", "_tex"))
                yield from artifact_paths(item, active or enabled)
    elif isinstance(value, list):
        for item in value:
            yield from artifact_paths(item, active)
    elif active and isinstance(value, str) and re.fullmatch(r"[^\x00\r\n\\{}]+\.tex", value, re.I):
        yield value


def environment_check(tex, root, error):
    includes = {input_path(root, path.parent, m[1] or m[2])
                for path, text in tex.items() for m in INCLUDE.finditer(text)}
    main = [path for path in tex if path not in includes or re.search(r"\\documentclass\b", tex[path])]
    visited = set()

    def walk(path, stack, trail):
        visited.add(path)
        text = tex[path]
        for match in TEX_TOKENS.finditer(text):
            if match[1] or match[2]:
                target = input_path(root, path.parent, match[1] or match[2])
                if target in tex and target not in trail:
                    walk(target, stack, trail | {target})
                continue
            kind, env = re.match(r"\\(begin|end)\s*\{([^{}]+)\}", match[0]).groups()
            loc = f"{path.relative_to(root)}:{text.count(chr(10), 0, match.start()) + 1}"
            if kind == "begin":
                stack.append((env, loc))
            elif stack and stack[-1][0] == env:
                stack.pop()
            else:
                expected = stack.pop() if stack else None
                error("environment_mismatch", loc, f"Unexpected end of {env!r}. Open environment: {expected!r}.")

    for path in main + list(tex):
        if path in visited:
            continue
        stack = []
        walk(path, stack, {path})
        for env, loc in stack:
            error("environment_mismatch", loc, f"Unclosed environment {env!r}.")


def inspect_delivery(out, root, result, error, warn):
    files = set(root.rglob("*")) if root.is_dir() else set()
    for name in sorted(set(artifact_paths(result))):
        path = (out / name).resolve()
        if not path.is_relative_to(out) or not path.is_file():
            error("missing_tex", name, "Declared .tex must exist inside the output directory.")
        else:
            files.add(path)
    texts = {}
    for path in sorted(files):
        if path.suffix.lower() not in SOURCE_SUFFIXES or not path.is_file():
            continue
        if not path.resolve().is_relative_to(out):
            error("external_source", str(path), "Source resolves outside the output directory.")
            continue
        raw = path.read_text(encoding="utf-8")
        if "\ufffd" in raw:
            error("replacement_character", str(path), "Source contains U+FFFD.")
        if PUA.search(raw):
            warn("private_use_character", str(path), "Review intentional glyph mappings or extraction damage.")
        texts[path] = strip_tex(raw)
    if not any(p.suffix.lower() == ".tex" for p in texts):
        error("missing_tex", str(root), "No editable .tex delivery was found.")
    tex = {p: s for p, s in texts.items() if p.suffix.lower() == ".tex"}
    environment_check({p: s for p, s in tex.items() if p.is_relative_to(root)}, root, error)
    environment_check({p: s for p, s in tex.items() if not p.is_relative_to(root)}, out, error)
    combined = "\n".join(texts.values())
    labels = {key.strip() for m in LABEL.finditer(combined) if m[1] == "label" for key in m[2].split(",")}
    refs = {key.strip() for m in LABEL.finditer(combined) if m[1] != "label"
            for group in m.groups()[1:3 if m[1].endswith("range") else 2] if group for key in group.split(",")}
    keys = set(re.findall(r"@\w+\s*[({]\s*([^,\s{}]+)\s*,", combined))
    keys.update(re.findall(r"\\bibitem(?:\[[^\]]*\])?\s*\{([^{}]+)\}", combined))
    citations = {key.strip() for match in CITE.finditer(combined) for key in match[1].split(",")}
    for code, missing in (("undefined_reference", refs - labels), ("undefined_citation", citations - keys - {"*"})):
        for key in sorted(k for k in missing if k and "\\" not in k and "#" not in k):
            warn(code, key, "Missing from literal delivered definitions. Review dynamic or external definitions.")
    if re.search(r"\\resizebox\s*\{\s*\\textwidth\s*\}\s*\{\s*!\s*\}", combined):
        warn("resizebox_textwidth", str(root), "Review text size and column widths in the rendered table.")
    manifest_path = out / "build_manifest.json"
    manifest = read_json(manifest_path) if manifest_path.is_file() else {}
    if not isinstance(manifest, dict):
        warn("invalid_build_manifest", str(manifest_path), "Expected a JSON object.")
        manifest = {}
    if not manifest:
        warn("missing_build_manifest", str(manifest_path), "No build evidence was found.")
    if result.get("status") == "success" and manifest.get("status") != "compiled":
        warn("build_status_conflict", "$.status", "Result says success without a converged recorded build.")
    previews = manifest.get("qa_summary", {}).get("preview_paths", [])
    if not any((out / path).is_file() for path in previews):
        warn("missing_previews", str(out), "No recorded PNG preview is available for visual review.")
    for record in manifest.get("project_files", []):
        path = root / record["path"]
        if not path.is_file() or fingerprint(path)["sha256"] != record["sha256"]:
            warn("stale_build", str(path), "Delivered file differs from the recorded build input.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key, default in (("case-json", "/input/case.json"), ("output-dir", "/app/output"),
                         ("work-dir", "/app/work"), ("tex-dir", None)):
        parser.add_argument("--" + key, type=Path, default=default)
    args = parser.parse_args()
    out = args.output_dir.resolve()
    report = {"errors": [], "warnings": []}

    def error(code, path, message):
        report["errors"].append({"code": code, "path": path, "message": message})

    def warn(code, path, message):
        report["warnings"].append({"code": code, "path": path, "message": message})

    try:
        case = read_json(args.case_json)
        result = read_json(out / "result.json")
        if not isinstance(case, dict) or not isinstance(result, dict):
            raise ValueError("Case and result must be JSON objects.")
        for field in sorted(ENVELOPE - result.keys()):
            error("required", f"$.{field}", "Harbor result field is missing.")
        if case.get("case_id") is None or not equal(result.get("case_id"), case["case_id"]):
            error("case_id", "$.case_id", "Must match the actual case identifier.")
        if not isinstance(result.get("status"), str) or not result["status"].strip():
            error("status", "$.status", "Expected an explicit status string.")
        contract_check(result, case.get("output_contract", {}), error, bare=True)
        inspect_delivery(out, (args.tex_dir or out / "project").resolve(), result, error, warn)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, re.error, RecursionError) as exc:
        error("invalid_input", "$", str(exc))
    report["passed"] = not report["errors"]
    write_json(args.work_dir / "verify_report.json", report)
    print(json.dumps(report, ensure_ascii=False))
    return int(not report["passed"])

if __name__ == "__main__":
    sys.exit(main())
