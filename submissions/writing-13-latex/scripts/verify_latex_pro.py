#!/usr/bin/env python3
"""Check the saved LaTeX result, explicit artifacts and advisory QA."""
import argparse
import hashlib
import json
import math
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

RUNTIME = ("status", "sources", "uncertainty", "change_records")
TYPES = {"object": (dict,), "array": (list,), "string": (str,), "integer": (int,),
         "number": (int, float), "boolean": (bool,), "null": (type(None),)}
FIELD_MAPS = ("direct_fields", "fields", "output_fields", "required_fields")
SCHEMAS = ("schema", "json_schema", "result_schema")
REVIEW = {"minItems", "maxItems", "minLength", "maxLength", "pattern", "minimum", "maximum",
          "uniqueItems", "anyOf", "oneOf", "if", "patternProperties", "dependentRequired", "not", "$ref"}
KEYWORDS = {*FIELD_MAPS, *SCHEMAS, *REVIEW, "type", "required", "properties", "allOf",
            "enum", "const", "items", "additionalProperties", "then", "else"}
ANNOTATIONS = {"description", "title", "format", "default", "example", "examples", "deprecated"}
INCLUDE = re.compile(r'\\(?:input|include)\s*(?:\{([^{}#\\]+)\}|"([^"\r\n]+)"|([^\s{}%#\\]+))')
TOKENS = re.compile(r"\\(begin|end)\s*\{([\w*@.-]+)\}|" + INCLUDE.pattern + r"|([{}])")
LITERAL = re.compile(
    r"\\begin\s*\{(?P<env>verbatim\*?|Verbatim|BVerbatim|LVerbatim|lstlisting|minted|comment)\}"
    r".*?^[ \t]*\\end\s*\{(?P=env)\}|\\iffalse\b.*?\\fi\b|"
    r"\\verb\*?(?P<d>[^\w\s])[^\r\n]*?(?P=d)|\\string\s*\\[a-zA-Z@]+|\\[^\w\n]|%[^\n]*",
    re.S | re.M,
)
REF = re.compile(r"\\(label|ref|pageref|autoref|nameref|eqref|[cC](?:page)?ref(?:range)?)"
                 r"\*?\s*\{([^{}]+)\}(?:\s*\{([^{}]+)\})?")
CITE = re.compile(r"\\(?:[a-zA-Z]*[cC]ite[a-zA-Z]*|nocite)\*?\s*(?:\[[^\]]*\]\s*){0,2}\{([^{}]+)\}")
SUSPECT_GLYPH = re.compile(r"[\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]|\(cid:\s*\d+\)", re.I)
FENCE = re.compile(r"^ {0,3}(\x60{3,}|~{3,})(.*)$")
TEX_SOURCE = {".tex", ".cls", ".sty", ".cfg", ".def", ".ltx"}
TEXT_SUFFIXES = TEX_SOURCE | {".bib", ".bst", ".bbl", ".bbx", ".cbx", ".lbx", ".md", ".txt", ".markdown"}
COLLECTIONS = {"artifacts", "artifact_paths", "deliverables", "files", "output_files", "outputs",
               "editable_artifacts", "editable_sources", "previews"}
FILE_KEYS = {"path", "file", "filename", "relative_path"}
FILE_ROLES = set("manuscript draft tex latex latex_source pdf compiled_pdf preview bib bibliography artifact output".split())
PATH_ENDINGS = ("_path", "_paths", "_file", "_files")
ARTIFACT_NAMES = {role + ending for role in FILE_ROLES for ending in PATH_ENDINGS}
ARTIFACT_EXTENSIONS = TEXT_SUFFIXES | set(".pdf .svg .png .jpg .jpeg .eps .zip .json .csv".split())


def read_json(path):
    def pairs(entries):
        result = dict(entries)
        if len(result) != len(entries):
            raise ValueError("Duplicate JSON key.")
        return result

    def finite(raw):
        value = float(raw)
        if not math.isfinite(value):
            raise ValueError(f"Non-finite JSON number {raw!r}")
        return value

    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=pairs,
                      parse_float=finite, parse_constant=finite)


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


def under(path, root):
    return (Path(os.path.abspath(path)).is_relative_to(root)
            or path.resolve().is_relative_to(root.resolve()))


def strip_tex(text):
    return LITERAL.sub(lambda match: re.sub(r"[^\r\n]", " ", match[0]), text)


def local_input(root, parent, name):
    name = Path(name.strip())
    names = [name, Path(str(name) + ".tex")] if not name.suffix else [name]
    for base in (root, parent):
        for token in names:
            path = (base / token).resolve()
            if path.is_relative_to(root) and path.is_file():
                return path
    return None


def location(path, root, text, offset):
    return f"{path.relative_to(root)}:{text.count(chr(10), 0, offset) + 1}"


def boolean_number_conflict(left, right):
    if isinstance(left, dict) and isinstance(right, dict):
        return any(boolean_number_conflict(left[k], right[k]) for k in left.keys() & right.keys())
    if isinstance(left, list) and isinstance(right, list):
        return any(boolean_number_conflict(a, b) for a, b in zip(left, right))
    return (type(left) is bool and type(right) in TYPES["number"]
            or type(right) is bool and type(left) in TYPES["number"])


def field_rules(spec):
    if isinstance(spec, dict):
        for key, rule in spec.items():
            yield key, rule, not (isinstance(rule, dict) and rule.get("required") is False)
        return
    if not isinstance(spec, list):
        raise ValueError("Field declarations must be an object or list.")
    for item in spec:
        if isinstance(item, str):
            yield item, True, True
        elif isinstance(item, dict):
            name = item.get("name") or item.get("key") or item.get("field")
            if isinstance(name, str):
                yield name, item.get("schema", item), item.get("required") is not False
            else:
                yield from field_rules(item)
        else:
            raise ValueError("Invalid field declaration.")


def contract_fields(spec, flat):
    props, required = spec.get("properties", {}), spec.get("required", [])
    if type(required) is bool and not flat:
        required = []
    if not isinstance(props, dict) or not isinstance(required, list) or not all(isinstance(k, str) for k in required):
        raise ValueError("Invalid properties or required declaration.")
    for key in dict.fromkeys([*props, *required]):
        yield key, props.get(key, True), key in required
    for name in FIELD_MAPS:
        if name in spec:
            yield from field_rules(spec[name])
    if flat:
        schema = bool(spec.keys() & KEYWORDS or "$schema" in spec)
        yield from field_rules({
            key: rule for key, rule in spec.items()
            if key not in KEYWORDS and not key.startswith("$")
            and (not schema or key not in ANNOTATIONS or isinstance(rule, dict)
                 or isinstance(rule, str) and rule in TYPES)
        })


def check_contract(value, spec, note, loc="$", depth=0, flat=True, names=None):
    if isinstance(spec, list):
        spec = {"fields": spec}
    elif isinstance(spec, str):
        spec = {"type": spec} if spec in TYPES else {}
    if not isinstance(spec, dict):
        if spec is not True:
            note("contract_schema", loc, "Review the schema.", hard=depth == 0 and spec is not False)
        return

    kinds = spec.get("type", [])
    kinds = [kinds] if isinstance(kinds, str) else kinds
    if isinstance(kinds, list) and kinds and not any(
        isinstance(k, str) and type(value) in TYPES.get(k, ()) for k in kinds
    ):
        note("contract_type", loc, f"Expected {spec['type']!r}.")
    if "const" in spec:
        constant = spec["const"]
        conflict = boolean_number_conflict(value, constant)
        if conflict or value != constant:
            note("const", loc, f"Expected {constant!r}.", hard=conflict)
    if isinstance(spec.get("enum"), list) and not any(
        value == item and not boolean_number_conflict(value, item) for item in spec["enum"]
    ):
        note("enum", loc, "Value is outside the declared enum.")
    if isinstance(value, list) and "items" in spec:
        for i, item in enumerate(value):
            check_contract(item, spec["items"], note, f"{loc}[{i}]", depth + 1, flat=False)
    if isinstance(value, dict):
        for key, rule, needed in contract_fields(spec, flat):
            if names is not None and depth == 0:
                names.add(key)
            child = f"{loc}.{key}"
            if key in value:
                check_contract(value[key], rule, note, child, depth + 1, flat=False)
            elif needed:
                note("contract_required", child, "Missing declared output field.", hard=depth == 0)
    branches = spec.get("allOf", [])
    if type(branches) is not list:
        raise ValueError("Expected an array for allOf.")
    for branch in (*branches, *(spec[k] for k in SCHEMAS if k in spec)):
        check_contract(value, branch, note, loc, depth, flat=False, names=names)
    if spec.keys() & REVIEW:
        note("contract_review", loc, "Review additional schema constraints.")


def artifact_values(value, names, loc="$", declared=False, explicit=False):
    if isinstance(value, dict):
        for key, item in value.items():
            child = f"{loc}.{key}"
            collection = key in COLLECTIONS
            known = key in ARTIFACT_NAMES or key in {"main_tex", "project"}
            named = (declared or key in names) and (key in FILE_KEYS or key.endswith(PATH_ENDINGS))
            role = key in FILE_ROLES
            path = (role or declared) and isinstance(item, str) and "\n" not in item and Path(item).suffix.lower() in ARTIFACT_EXTENSIONS
            origin = key in RUNTIME or key == "source" or key.startswith(("source_", "input_"))
            for label, text, artifact in artifact_values(item, names, child, declared or collection or role,
                                                         known or named or collection or path and key not in ANNOTATIONS):
                yield label, text, artifact and not origin
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from artifact_values(item, names, f"{loc}[{i}]", declared, explicit)
    elif isinstance(value, str):
        yield loc, value, explicit


def inspect_text(text, loc, note, markdown=False):
    if "\ufffd" in text:
        note("garbled_text", loc, "Contains U+FFFD.", hard=True)
    if SUSPECT_GLYPH.search(text):
        note("suspect_glyph", loc, "Review a private-use glyph or CID marker.")
    if not markdown:
        return
    opened, indent = None, 0
    for number, line in enumerate(text.splitlines(), 1):
        line = re.sub(r"^(?: {0,3}> ?)+", "", line)
        if not opened:
            item = re.match(r"^ {0,3}(?:[-+*]|\d+[.)]) +", line)
            indent = item.end() if item else 0
        if indent and (not opened or line.startswith(" " * indent)):
            line = line[indent:]
        match = FENCE.match(line)
        if match:
            marker, rest = match.groups()
            if opened and marker.startswith(opened[0]) and not rest.strip():
                opened = None
            elif not opened and (marker[0] == "~" or chr(96) not in rest):
                opened = marker, number
    if opened:
        note("markdown_fence", f"{loc}:{opened[1]}", "Unclosed fenced code block.", hard=True)


def source_structure(texts, root, note):
    parsed = {p: list(TOKENS.finditer(re.split(r"\\endinput\b", text, 1)[0])) for p, text in texts.items()}

    def target(path, match):
        name = match[3] or match[4] or match[5]
        return local_input(root, path.parent, name) if name else None

    included = {target(p, match) for p, matches in parsed.items() for match in matches if any(match.group(3, 4, 5))}
    visited = set()

    def walk(path, envs, braces, active):
        visited.add(path)
        for match in parsed[path]:
            if any(match.group(3, 4, 5)):
                item = target(path, match)
                if item in parsed and item not in active:
                    walk(item, envs, braces, active | {item})
                continue
            kind, env = match.group(1, 2)
            loc = location(path, root, texts[path], match.start())
            if match[6] == "{":
                braces.append(loc)
            elif match[6] == "}":
                if braces:
                    braces.pop()
                else:
                    note("brace_mismatch", loc, "Unexpected closing brace.", hard=True)
            elif kind == "begin":
                envs.append((env, loc))
            elif not envs or envs.pop()[0] != env:
                note("environment_mismatch", loc, f"Unexpected end of {env!r}.", hard=True)
            elif env == "document":
                break

    for path in sorted(set(parsed) - included) + sorted(parsed):
        if path in visited:
            continue
        envs, braces = [], []
        walk(path, envs, braces, {path})
        for env, loc in envs:
            note("environment_mismatch", loc, f"Unclosed environment {env!r}.", hard=True)
        for loc in braces:
            note("brace_mismatch", loc, "Unclosed opening brace.", hard=True)


def reference_scan(texts, root, note):
    labels, uses, keys = set(), [], set()
    for path, text in texts.items():
        if path.suffix.lower() == ".bib":
            keys.update(re.findall(r"@\w+\s*[({]\s*([^,\s{}]+)\s*,", text))
            continue
        if path.suffix.lower() not in TEX_SOURCE | {".bbl"}:
            continue
        for match in REF.finditer(text):
            if match[1] == "label":
                labels.add(match[2].strip())
            else:
                groups = [match[2], match[3]] if match[1].endswith("range") else [match[2]]
                uses.extend(("undefined_reference", key.strip(), path, match.start())
                            for group in groups if group for key in group.split(","))
        keys.update(re.findall(r"\\bibitem(?:\[[^\]]*\])?\s*\{([^{}]+)\}", text))
        for match in CITE.finditer(text):
            uses.extend(("undefined_citation", key.strip(), path, match.start()) for key in match[1].split(","))
    for code, key, path, start in uses:
        known = labels if code == "undefined_reference" else keys | {"*"}
        if key and key not in known and not re.search(r"[\\#]", key):
            note(code, location(path, root, texts[path], start), f"Review literal key {key!r} in the rendered build.")


def delivery(result, names, out, tex_dir, note):
    files = set()
    for loc, text, declared in artifact_values(result, names):
        inspect_text(text, loc, note, markdown=not declared)
        if not declared:
            continue
        path = (out / text).resolve() if text.strip() and not re.search(r"[\x00\r\n]", text) else None
        if not path or not path.is_relative_to(out) or not (path.is_file() or path.is_dir()):
            note("missing_artifact", loc, f"Artifact missing or outside delivery: {text!r}.", hard=True)
        else:
            files.update(path.rglob("*") if path.is_dir() else (path,))
    files.update(tex_dir.rglob("*") if tex_dir.is_dir() else (tex_dir,))
    sources = {}
    for path in sorted(files):
        if path.suffix.lower() not in TEXT_SUFFIXES or not path.is_file() or not under(path.resolve(), out):
            continue
        loc = str(path.relative_to(out))
        try:
            raw = path.read_text(encoding="utf-8-sig")
        except UnicodeError:
            note("garbled_text", loc, "Artifact is not valid UTF-8.", hard=True)
            continue
        inspect_text(raw, loc, note, path.suffix.lower() in {".md", ".txt", ".markdown"})
        sources[path.resolve()] = raw if path.suffix.lower() == ".bib" else strip_tex(raw)
    tex = {p: s for p, s in sources.items() if p.suffix.lower() == ".tex"}
    source_structure(tex, out, note)
    reference_scan(sources, out, note)
    if not tex:
        note("missing_editable_tex", "$", "Check the editable source requirement.")


def build_warnings(result, work, note):
    try:
        manifest = read_json(work / "build_manifest.json")
    except (OSError, ValueError, RecursionError):
        manifest = {}
    if not isinstance(manifest, dict):
        manifest = {}
    if result.get("status") == "success" and manifest.get("status") != "compiled":
        note("build_evidence", "$.status", "Check the final build evidence.")
    qa = manifest.get("pdf_qa")
    if isinstance(qa, dict) and qa.get("status") in ("findings", "incomplete"):
        note("pdf_qa", "$.status", "Review the Poppler findings and coverage.")
    diagnostics = manifest.get("diagnostics")
    if not isinstance(diagnostics, list):
        return
    for item in diagnostics:
        if isinstance(item, dict) and item.get("category") in (
            "overfull_hbox", "overfull_vbox", "font_warning", "undefined_citation", "undefined_reference"
        ):
            line = f":{item['line']}" if item.get("line") else ""
            note(item["category"], str(item.get("file", "$")) + line, str(item.get("message", "")))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name, default in (("case-json", "/input/case.json"), ("output-dir", "/app/output"),
                          ("work-dir", "/app/work"), ("tex-dir", None)):
        parser.add_argument("--" + name, type=Path, default=default)
    args = parser.parse_args()
    out, work = args.output_dir.resolve(), args.work_dir.resolve()
    if any(under(args.work_dir, root) for root in (out, Path("/input"), Path("/app/output"))):
        parser.error("Use a work directory outside the input and delivery trees.")
    tex_dir = (args.tex_dir or out).resolve()
    if not tex_dir.is_relative_to(out):
        parser.error("--tex-dir must be inside the delivery.")
    report = {"errors": [], "warnings": []}

    def note(code, path, message, hard=False):
        report["errors" if hard else "warnings"].append({"code": code, "path": path, "message": message})

    try:
        case, result = read_json(args.case_json), read_json(out / "result.json")
        if not isinstance(case, dict) or not isinstance(result, dict):
            raise ValueError("Expected case and result objects.")
        identifier, actual = case.get("case_id"), result.get("case_id")
        if identifier is None or type(actual) is not type(identifier) or actual != identifier:
            note("case_id", "$.case_id", "Must match the case identifier.", hard=True)
        for key in RUNTIME:
            if key not in result:
                note("runtime_required", f"$.{key}", "Missing runtime field.", hard=True)
        if "status" in result and (not isinstance(result["status"], str) or not result["status"].strip()):
            note("status", "$.status", "Expected a nonempty string.", hard=True)
        names = set()
        check_contract(result, case["output_contract"], note, names=names)
        delivery(result, names, out, tex_dir, note)
        build_warnings(result, work, note)
    except (OSError, ValueError, TypeError, KeyError, RecursionError) as exc:
        note("invalid_input", "$", str(exc), hard=True)
    report["passed"] = not report["errors"]
    report["status"] = "success" if report["passed"] else "failed"
    write_json(work / "verify_report.json", report)
    print(json.dumps(report, ensure_ascii=True))
    return int(not report["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
