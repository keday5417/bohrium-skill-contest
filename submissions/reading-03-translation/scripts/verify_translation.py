#!/usr/bin/env python3
"""Check saved translation artifacts and the original result contract without modifying either."""
import argparse
from collections import Counter
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urlsplit
sys.dont_write_bytecode = True
from prepare_translation import BAD_TEXT, CUES, FENCE, atomic_json, issue, protected, read_json

RUNTIME = {"case_id", "status", "sources", "uncertainty", "change_records"}
TYPES = {"object": (dict,), "array": (list,), "string": (str,), "integer": (int,),
         "number": (int, float), "boolean": (bool,), "null": (type(None),)}
WRAPPERS = {"direct_fields", "fields", "output_fields", "schema", "json_schema", "result_schema",
            "required_fields", "required_keys"}
RULES = {"type", "properties", "required", "allOf", "items", "minItems", "additionalProperties",
         "enum", "const"}
NOTES = {"title", "format", "description", "examples", "default", "$schema", "$id", "$comment"}
UNSUPPORTED = {"$ref", "anyOf", "oneOf", "not", "if", "then", "else", "pattern", "patternProperties",
               "uniqueItems", "minLength", "maxLength", "maxItems", "minimum", "maximum", "contains"}
PATH_KEYS = {"output_path", "result_path", "translation_path", "translation_file", "bilingual_path",
             "glossary_path", "glossary_file", "alignment_path", "report_path", "artifact_path",
             "bilingual_translation_path", "bilingual_translation_file"}
FILE_GROUPS = {"outputs", "artifacts", "output_files", "output_artifacts", "files"}
LINK = re.compile(r"\]\(\s*(?:<([^>\n]+)>|([^\s)]+))(?:\s+[\"'][^)]*[\"'])?\s*\)")
REFERENCE = re.compile(r"^ {0,3}\[[^\]]+\]:\s*(?:<([^>\n]+)>|(\S+))", re.M)
UNIT_ID = re.compile(r"^##[ \t]+(S\d+-U\d+)[ \t]*$", re.M)
MARKERS = re.compile(r"^\*\*(原文|译文|依据|Source|Translation|Rationale)\*\*[ \t]*$", re.M)
UNTRANSLATED = re.compile(r"⟦\s*(?:未译|untranslated)|^\[(?:未译|untranslated)\]", re.I)

def same(left, right):
    if type(left) in (int, float) and type(right) in (int, float):
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, list):
        return len(left) == len(right) and all(same(a, b) for a, b in zip(left, right))
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(same(left[k], right[k]) for k in left)
    return left == right


def garbled(value):
    if isinstance(value, dict):
        return any(garbled(k) or garbled(v) for k, v in value.items())
    if isinstance(value, list):
        return any(map(garbled, value))
    return isinstance(value, str) and BAD_TEXT.search(value)


def contract_check(value, spec, fail, warn, path="$", mode="mixed"):
    root = path == "$"

    def error(rule, detail):
        fail("contract_" + rule, detail, path=path)

    if isinstance(spec, list) and mode != "schema":
        for entry in spec:
            if isinstance(entry, str):
                contract_check(value, {"required": [entry]}, fail, warn, path, "schema")
            elif isinstance(entry, dict):
                name = next((entry[k] for k in ("name", "field", "key") if isinstance(entry.get(k), str)), None)
                if name:
                    rule = entry.get("schema", {k: v for k, v in entry.items()
                                                if k not in {"name", "field", "key", "required"}})
                    contract_check(value, {"properties": {name: rule},
                                           "required": [] if entry.get("required") is False else [name]},
                                   fail, warn, path, "schema")
                else:
                    contract_check(value, entry, fail, warn, path, "direct")
            else:
                error("definition", "Invalid field descriptor.")
        return
    if isinstance(spec, str) and spec in TYPES and not root:
        spec = {"type": spec}
    elif spec is None or isinstance(spec, str) and mode != "schema" and not root:
        return
    if type(spec) is bool and mode != "direct":
        if not spec:
            error("schema", "Value rejected by false schema.")
        return
    if not isinstance(spec, dict):
        error("definition", "Expected a contract object or field list.")
        return

    schema = mode == "schema" or mode == "mixed" and (
        bool(spec.keys() & (RULES | UNSUPPORTED | {"$schema"})) or not root and spec.keys() <= NOTES)
    required = spec.get("required", []) if mode != "direct" else []
    if not isinstance(required, list) or any(not isinstance(key, str) for key in required):
        error("definition", "required must be an array of field names.")
        required = []
    field_specs, names = {}, set(required)
    wrappers = spec.keys() & WRAPPERS if mode != "direct" else set()
    for key, rule in spec.items():
        if key in wrappers:
            wrapper_mode = "schema" if key in {"schema", "json_schema", "result_schema"} else "direct"
            contract_check(value, rule, fail, warn, path, wrapper_mode)
            if wrapper_mode == "direct":
                names.update(declared_keys(rule))
        elif mode == "direct" or not schema and key != "required" or (
            mode == "mixed" and key not in RULES | UNSUPPORTED and
            (key not in NOTES or key in {"title", "format"} and
             (isinstance(rule, dict) or "$schema" not in spec and isinstance(rule, str) and rule in TYPES))
        ):
            if key.startswith("$") and schema:
                warn("contract_keyword_unchecked", key, path=path)
                continue
            field_specs.setdefault(key, []).append(rule)
            if not isinstance(rule, dict) or rule.get("required") is not False:
                names.add(key)
        elif key not in RULES | NOTES:
            warn("contract_keyword_unchecked", key, path=path)

    rules = spec if schema else {}
    kinds = rules.get("type", [])
    if "type" in rules:
        kinds = [kinds] if isinstance(kinds, str) else kinds
        if not isinstance(kinds, list) or not kinds or any(not isinstance(k, str) or k not in TYPES for k in kinds):
            error("definition", "Invalid type declaration.")
        elif not any(type(value) in TYPES[k] for k in kinds):
            error("type", "Expected " + "/".join(kinds))
    if "enum" in rules and (not isinstance(rules["enum"], list) or not rules["enum"]):
        error("definition", "enum must be a nonempty array.")
    elif "enum" in rules and not any(same(value, entry) for entry in rules["enum"]):
        error("enum", "Value outside enum.")
    if "const" in rules and not same(value, rules["const"]):
        error("const", "Value differs from const.")
    minimum = rules.get("minItems", 0)
    if type(minimum) is not int or minimum < 0:
        error("definition", "minItems must be a nonnegative integer.")
    elif isinstance(value, list) and len(value) < minimum:
        error("minItems", f"Expected at least {minimum} items, got {len(value)}.")
    elif minimum and not isinstance(value, list):
        error("minItems", "Expected an array for minItems.")
    clauses = rules.get("allOf", [])
    if not isinstance(clauses, list):
        error("definition", "allOf must be an array of schemas.")
    else:
        for clause in clauses:
            contract_check(value, clause, fail, warn, path, "schema")
    if isinstance(value, list) and "items" in rules:
        for index, item in enumerate(value):
            contract_check(item, rules["items"], fail, warn, f"{path}[{index}]", "schema")
    properties = rules.get("properties", {})
    if not isinstance(properties, dict):
        error("definition", "properties must be an object.")
        properties = {}
    if not isinstance(value, dict):
        return
    for key in sorted((set(required) | field_specs.keys()) & (names - value.keys())):
        fail("contract_required", "Missing required field.", path=f"{path}.{key}")
    for key in value.keys() & field_specs.keys():
        for declaration in field_specs[key]:
            if isinstance(declaration, dict) and type(declaration.get("required")) is bool:
                declaration = {k: v for k, v in declaration.items() if k != "required"}
            contract_check(value[key], declaration, fail, warn, f"{path}.{key}")
    for key in value.keys() & properties.keys():
        contract_check(value[key], properties[key], fail, warn, f"{path}.{key}", "schema")
    allowed = names | field_specs.keys() | properties.keys() | (RUNTIME if root else set())
    extra = rules.get("additionalProperties", True)
    if type(extra) not in (bool, dict):
        error("definition", "additionalProperties must be a schema.")
    for key in sorted(value.keys() - allowed):
        if extra is False:
            fail("contract_additionalProperties", "Undeclared property.", path=f"{path}.{key}")
        elif isinstance(extra, dict):
            contract_check(value[key], extra, fail, warn, f"{path}.{key}", "schema")

def declared_keys(obj):
    if isinstance(obj, dict):
        return set(obj)
    if isinstance(obj, list):
        return {item if isinstance(item, str) else
                next((item[k] for k in ("name", "field", "key") if isinstance(item.get(k), str)), "")
                for item in obj if isinstance(item, (str, dict))}
    return set()


def artifact_paths(value, active=False):
    if isinstance(value, dict):
        for key, item in value.items():
            if key in PATH_KEYS | FILE_GROUPS or active and (key in {
                "path", "file", "filename", "relative_path", "uri", "translation", "glossary"
            } or isinstance(item, str) and Path(item).suffix in {".md", ".json", ".txt", ".tex", ".xml"}):
                yield from artifact_paths(item, True)
            elif isinstance(item, (dict, list)) and key not in {"sources", "uncertainty", "change_records"}:
                yield from artifact_paths(item, active)
    elif isinstance(value, list):
        for item in value:
            yield from artifact_paths(item, active)
    elif active and isinstance(value, str) and value.strip():
        yield value

def markdown(text):
    """Mask fenced lines without changing their offsets for section parsing."""
    lines, fence = [], None
    for line in text.splitlines(keepends=True):
        marker = FENCE.match(line.rstrip("\r\n"))
        was_open = fence is not None
        if marker:
            marks, suffix = marker.groups()
            if fence is None and (marks[0] == "~" or "\x60" not in suffix):
                fence = marks
            elif fence and marks[0] == fence[0] and len(marks) >= len(fence) and not suffix.strip():
                fence = None
        lines.append(re.sub(r"[^\r\n]", " ", line) if was_open or fence else line)
    return "".join(lines), fence

def sections(text, warn):
    visible, _ = markdown(text)
    headers = list(UNIT_ID.finditer(visible))
    units = {}
    for index, header in enumerate(headers):
        uid = header[1]
        end = headers[index + 1].start() if index + 1 < len(headers) else len(text)
        markers = list(MARKERS.finditer(visible, header.end(), end))
        fields = {match[1]: text[match.end():markers[n+1].start() if n+1 < len(markers) else end].strip()
                  for n, match in enumerate(markers)}
        if uid in units:
            warn("duplicate_unit", "Unit heading appears more than once.", unit_id=uid)
            continue
        units[uid] = [fields.get(a) or fields.get(b, "") for a, b in
                      (("原文", "Source"), ("译文", "Translation"), ("依据", "Rationale"))]
    return units

def term_counts(text, glossary, side):
    matches = []
    for index, entry in enumerate(glossary):
        variants = entry.get("source_variants", []) if side == "source" else []
        for term in [entry[f"{side}_term"], *(variants if isinstance(variants, list) else [])]:
            if not isinstance(term, str) or not term.strip():
                continue
            phrase = r"\s+".join(map(re.escape, term.split()))
            if term.isascii():
                phrase = r"(?<!\w)" + phrase + r"(?!\w)"
            matches.extend((m.start(), m.end(), index) for m in re.finditer(phrase, text, re.I))
    counts, end = Counter(), 0
    for start, stop, index in sorted(matches, key=lambda m: (m[0], m[0]-m[1], m[2])):
        if start >= end:
            counts[index] += 1
            end = stop
    return counts

def qa(prepared, draft, glossary, result, warn):
    units = prepared["units"]
    expected = [unit["unit_id"] for unit in units]
    done = 0
    for unit in units:
        uid, source = unit["unit_id"], unit["source_text"]
        original, translation, rationale = draft.get(uid, ("", "", ""))
        if not translation or UNTRANSLATED.search(translation):
            warn("missing_unit", "Translation missing or marked unresolved.", unit_id=uid)
            continue
        done += 1
        if " ".join(source.split()) != " ".join(original.split()) or not rationale:
            warn("evidence_alignment", "Check original excerpt and rationale.", unit_id=uid)
        for (kind, token), count in (protected(source) - protected(translation)).items():
            warn("protected_token_missing", f"{kind}: {token} × {count}", unit_id=uid)
        for index, count in (term_counts(source, glossary, "source") - term_counts(translation, glossary, "target")).items():
            entry = glossary[index]
            warn("term_drift", f"{entry['source_term']} → {entry['target_term']} × {count}", unit_id=uid)
        for cue, pattern in CUES.items():
            if len(re.findall(pattern, source, re.I)) != len(re.findall(pattern, translation, re.I)):
                warn("qualifier_review", cue, unit_id=uid)
    if [uid for uid in draft if uid in expected] != [uid for uid in expected if uid in draft]:
        warn("unit_order", "Draft order differs from prepared order.")
    for uid in sorted(draft.keys() - set(expected)):
        warn("unknown_unit", "Unit not present in source index.", unit_id=uid)
    for field in ("translations", "translation_units", "bilingual_alignment"):
        rows = result.get(field)
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, dict):
                uid = row.get("unit_id")
                if not isinstance(uid, str) or uid not in draft or row.get("translation") != draft[uid][1]:
                    warn("result_alignment", f"Check result field {field} against draft.", unit_id=uid)
    return {"expected": len(expected), "translated": done}


def verify(args):
    output = args.output_dir.resolve()
    report = {"errors": [], "warnings": [], "coverage": None}
    fail = lambda code, detail, **loc: report["errors"].append(issue(code, detail, **loc))
    warn = lambda code, detail, **loc: report["warnings"].append(issue(code, detail, **loc))

    def load(path, sink=fail):
        try:
            value = read_json(path)
            if not isinstance(value, dict):
                raise ValueError("expected JSON object")
            return value
        except (OSError, ValueError) as exc:
            sink("json_invalid", str(exc), path=str(path))
            return {}

    result = load(output / "result.json")
    prepared = load(args.work_dir / "source_units.json", warn)
    case = load(args.case_json) if args.case_json else prepared
    if type(case.get("case_id")) not in (str, int) or not str(case["case_id"]).strip() or not same(case["case_id"], result.get("case_id")):
        fail("case_id", "Missing or mismatched case_id.")
    for name in sorted(RUNTIME - result.keys()):
        fail("runtime_field", "Missing Harbor result field.", path=name)
    contract_check(result, case.get("output_contract"), fail, warn)

    def artifact(reference, parent, declared=False):
        try:
            uri = urlsplit(reference)
            if uri.scheme or uri.netloc or not uri.path:
                if declared:
                    fail("artifact_missing", "Declared output must be a local file.", path=reference)
                return None
            path = (parent / unquote(uri.path)).resolve()
            if not path.is_relative_to(output) or not path.is_file():
                fail("artifact_missing", "Missing or outside output directory.", path=reference)
                return None
            return path
        except (OSError, ValueError) as exc:
            fail("artifact_missing", str(exc), path=reference)
            return None

    files = {p.resolve() for p in output.rglob("*") if p.is_file() and p.resolve().is_relative_to(output)}
    for ref in sorted(set(artifact_paths(result))):
        artifact(ref, output, True)
    draft_path = (artifact(str(args.translation), output, True) if args.translation else
                  output / "bilingual_translation.md" if output / "bilingual_translation.md" in files else None)
    draft, glossary = {}, []
    for path in sorted(files):
        if path.suffix.lower() not in {".md", ".json", ".txt", ".tex", ".xml"}:
            continue
        try:
            text = path.read_text(encoding="utf-8-sig")
            if path.suffix.lower() == ".json":
                value = result if path == output / "result.json" else read_json(path)
                if path.name == "glossary.json":
                    entries = value.get("entries", []) if isinstance(value, dict) else value
                    if isinstance(entries, list):
                        glossary = [e for e in entries if isinstance(e, dict) and all(
                            isinstance(e.get(k), str) and e[k].strip() for k in ("source_term", "target_term"))]
                        if len(glossary) != len(entries):
                            warn("glossary_entry", "Invalid glossary entries skipped.")
                    else:
                        warn("glossary_entry", "Expected glossary entries array.")
            if BAD_TEXT.search(text) or path.suffix.lower() == ".json" and garbled(value):
                fail("output_garbled", "Replacement, private-use, invalid Unicode or CID glyph.", path=str(path))
            if path.suffix.lower() == ".md":
                visible, fence = markdown(text)
                if fence:
                    fail("markdown_fence", "Unclosed Markdown fence.", path=str(path))
                for left, right in LINK.findall(visible) + REFERENCE.findall(visible):
                    artifact(left or right, path.parent)
                if draft_path is None and not args.translation and UNIT_ID.search(visible):
                    draft_path = path
            if path == draft_path:
                draft = sections(text, warn)
        except (OSError, ValueError) as exc:
            fail("output_invalid", str(exc), path=str(path))
    if draft_path is None:
        warn("draft_unavailable", "No Markdown translation selected for QA.")
    if not (output / "glossary.json").is_file():
        warn("glossary_unavailable", "No default glossary.json available for term QA.")
    if isinstance(prepared.get("units"), list) and same(prepared.get("case_id"), case.get("case_id")):
        report["coverage"] = qa(prepared, draft, glossary, result, warn)
    else:
        warn("source_index_unavailable", "No matching source units available for QA.")
    atomic_json(args.work_dir / "verify_report.json", report)
    print(f"{len(report['errors'])} error(s), {len(report['warnings'])} warning(s): {args.work_dir / 'verify_report.json'}")
    return int(bool(report["errors"]))

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--case-json", type=Path)
    mode.add_argument("--standalone", action="store_true", help="use case_id from source_units.json")
    parser.add_argument("--work-dir", type=Path, default=Path("/app/work"))
    parser.add_argument("--output-dir", "--out-dir", type=Path, default=Path("/app/output"))
    parser.add_argument("--translation", type=Path, help="Markdown path relative to output-dir or absolute")
    arguments = parser.parse_args()
    if not arguments.standalone:
        arguments.case_json = arguments.case_json or Path("/input/case.json")
    sys.exit(verify(arguments))
