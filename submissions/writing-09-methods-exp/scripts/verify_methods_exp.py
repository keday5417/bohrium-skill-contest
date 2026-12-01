#!/usr/bin/env python3
"""Check the saved Harbor result and audit scientific writing against the local evidence index."""

import argparse
import json
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urlsplit

sys.dont_write_bytecode = True
from extract_exp_facts import (ALIASES, atomic_json, compare_value, key_and_phase, line_matches,
                               phase, quantities, read_json)

ENVELOPE = {"case_id", "status", "sources", "uncertainty", "change_records"}
TYPES = {"object": (dict,), "array": (list,), "string": (str,), "integer": (int,),
         "number": (int, float), "boolean": (bool,), "null": (type(None),)}
MAPS = ("direct_fields", "fields", "required_fields", "output_fields")
SCHEMAS = ("schema", "json_schema", "result_schema")
RULES = {"type", "properties", "required", "allOf", "items", "minItems", "maxItems", "minLength",
         "additionalProperties", "enum", "const"}
META = {"$schema", "$id", "$comment", "title", "format", "description", "default", "examples"}
FILE_KEYS = {"path", "file", "filename", "filepath", "relative_path", "file_path", "output_path", "artifact_path"}
ARTIFACTS = {"artifact", "artifacts", "artifact_paths", "files", "output_files", "export_files",
             "deliverables", "outputs", "manuscript", "manuscript_path", "manuscript_file",
             "draft", "draft_path", "draft_file", "preview", "parameter_table", "evidence_table"}
TEXT = {".md", ".markdown", ".txt", ".tex", ".csv", ".tsv", ".json", ".jsonl", ".bib",
        ".yaml", ".yml", ".xml", ".html", ".rst", ".qmd", ".svg"}
MARKDOWN = {".md", ".markdown", ".qmd"}
FILE_SUFFIXES = TEXT | {".pdf", ".docx", ".odt", ".pptx", ".xlsx", ".png", ".jpg", ".jpeg", ".zip"}
INLINE = {"manuscript", "manuscript_text", "draft", "draft_text", "methods", "experiments",
          "methods_experiments", "methods_section", "experiment_section", "sections", "content", "text"}
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
LINK = re.compile(r"""!?\[[^\]\n]*\]\(\s*(?:<([^>\n]+)>|([^\s()]+))""")
REF_LINK = re.compile(r"^ {0,3}\[[^\]]+\]:\s*(?:<([^>]+)>|(\S+))", re.M)
PUA = re.compile(r"[\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]")
UNCERTAIN = re.compile(r"\bTBD\b|待测量|待确认|未报告|not reported|author confirm|unverified", re.I)
RESOLUTION = re.compile(r"TBD|待测量|待核|待确认|冲突|不一致|conflict|mismatch|disagree|override|覆盖|优先|supersed", re.I)
SECTIONS = {
    "steps": r"流程|步骤|过程|算法|procedure|workflow|method|protocol|pipeline",
    "settings": r"设置|工况|环境|训练|随机种子|setting|environment|training|seed",
    "parameters": r"参数|配置|parameter|hyperparameter|configuration",
    "dataset": r"数据集|语料|划分|样本|dataset|split|corpus|participants",
    "controls": r"基线|基准|对照|消融|baseline|compar|ablation|control",
    "reproducibility": r"复现|可重复|命令|reproduc|command|replic",
    "limitations": r"限制|失效|局限|边界|limit|failure|boundary|scope",
}


def equal(left, right):
    if type(left) in (int, float) and type(right) in (int, float):
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(equal(left[key], right[key]) for key in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(equal(a, b) for a, b in zip(left, right))
    return left == right


def direct_fields(value):
    if isinstance(value, dict):
        yield from ((k, v, not (isinstance(v, dict) and v.get("required") is False)) for k, v in value.items())
    elif isinstance(value, list):
        for row in value:
            if isinstance(row, str):
                yield row, {}, True
            elif isinstance(row, dict):
                key = next((row[k] for k in ("name", "field", "key") if isinstance(row.get(k), str)), None)
                if key is None:
                    yield from direct_fields(row)
                else:
                    rule = {k: v for k, v in row.items() if k not in {"name", "field", "key", "required", "schema"}}
                    yield key, row.get("schema", rule), row.get("required") is not False


def object_fields(spec, bare):
    properties = spec.get("properties", {})
    properties = properties if isinstance(properties, dict) else {}
    required = spec.get("required")
    required = {x for x in required if isinstance(x, str)} if isinstance(required, list) else set()
    fields = [(key, rule, key in required) for key, rule in properties.items()]
    fields.extend((key, {}, True) for key in sorted(required - properties.keys()))
    for key in MAPS:
        fields.extend(direct_fields(spec.get(key)))
    if bare:
        fields.extend(direct_fields({k: v for k, v in spec.items()
                                    if k not in RULES | set(MAPS) | set(SCHEMAS) and not k.startswith("$")}))
    else:
        fields.extend(direct_fields({k: spec[k] for k in ("title", "format") if isinstance(spec.get(k), dict)}))
    return fields


def as_schema(spec):
    return {"direct_fields": spec} if isinstance(spec, list) else spec


def branches(spec):
    yield from (spec[k] for k in SCHEMAS if k in spec)
    if isinstance(spec.get("allOf"), list):
        yield from spec["allOf"]


def declared(spec, bare=False):
    spec = as_schema(spec)
    if not isinstance(spec, dict):
        return set()
    names = {key for key, _, _ in object_fields(spec, bare)}
    for branch in branches(spec):
        names.update(declared(branch))
    return names


def contract_check(value, spec, add, loc="$", bare=False):
    spec = as_schema(spec)
    if isinstance(spec, str) and spec in TYPES:
        spec = {"type": spec}
    if spec is False:
        add("SCHEMA_REJECTED", loc, "Value is outside the declared schema.")
    if not isinstance(spec, dict):
        return
    if not bare:
        unknown = spec.keys() - RULES - META - set(MAPS) - set(SCHEMAS)
        if unknown:
            add("SCHEMA_REVIEW", loc, "Review additional schema keywords: " + ", ".join(sorted(unknown)))
    kind = spec.get("type")
    kinds = [kind] if isinstance(kind, str) else kind
    if kinds is not None:
        if not isinstance(kinds, list) or not kinds or any(not isinstance(k, str) or k not in TYPES for k in kinds):
            add("SCHEMA_REVIEW", loc, "Unrecognized type declaration.")
        elif not any(type(value) in TYPES[k] for k in kinds):
            add("SCHEMA_TYPE", loc, f"Expected {kind!r}.")
    if "const" in spec and not equal(value, spec["const"]):
        add("SCHEMA_CONST", loc, f"Expected {spec['const']!r}.")
    if isinstance(spec.get("enum"), list) and not any(equal(value, item) for item in spec["enum"]):
        add("SCHEMA_ENUM", loc, "Value is outside the declared enum.")
    for key, dtype in (("minItems", list), ("maxItems", list), ("minLength", str)):
        limit = spec.get(key)
        if type(limit) is int and (key == "minItems" or isinstance(value, dtype)):
            if not isinstance(value, dtype) or (len(value) > limit if key == "maxItems" else len(value) < limit):
                add("MIN_ITEMS" if key == "minItems" else "SCHEMA_LENGTH", loc, f"Expected {key} {limit}.")
    if isinstance(value, list) and isinstance(spec.get("items"), (dict, bool, str)):
        for i, item in enumerate(value):
            contract_check(item, spec["items"], add, f"{loc}[{i}]")
    if isinstance(value, dict):
        fields = object_fields(spec, bare)
        for key, rule, required in fields:
            if key in value:
                contract_check(value[key], rule, add, f"{loc}.{key}")
            elif required:
                add("REQUIRED", f"{loc}.{key}", "Missing output_contract field.")
        if spec.get("additionalProperties") is False:
            for key in sorted(value.keys() - {key for key, _, _ in fields}):
                add("SCHEMA_EXTRA", f"{loc}.{key}", "Additional property is prohibited in this object.")
    for branch in branches(spec):
        contract_check(value, branch, add, loc)


def looks_like_file(value):
    return (isinstance(value, str) and len(value) < 1024 and not re.search(r"[\r\n\0]", value)
            and Path(value).suffix.lower() in FILE_SUFFIXES)


def artifacts(node, active=False, collection=False):
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ENVELOPE or key == "output_contract":
                continue
            explicit = key in FILE_KEYS or key.endswith(("_path", "_paths", "_file", "_files"))
            explicit = explicit and not key.startswith(("source_", "input_", "config_", "code_", "evidence_source_"))
            if explicit and isinstance(value, str) and value.strip():
                yield value
            elif key not in {"type", "role", "format", "name", "title", "description", "label", "mime_type"}:
                yield from artifacts(value, explicit or key in ARTIFACTS or active,
                                     key in {"artifacts", "artifact_paths", "files", "output_files", "export_files"})
    elif isinstance(node, list):
        for value in node:
            yield from artifacts(value, active, collection)
    elif active and (looks_like_file(node) or collection and isinstance(node, str) and node.strip()):
        yield node


def inline_text(node, active=False):
    if isinstance(node, dict):
        for key, value in node.items():
            if key not in ENVELOPE | {"output_contract", "title", "format", "name", "description"} | FILE_KEYS:
                yield from inline_text(value, key in INLINE or active)
    elif isinstance(node, list):
        for value in node:
            yield from inline_text(value, active)
    elif active and isinstance(node, str) and node.strip() and not looks_like_file(node):
        yield node


def markdown(text):
    """Yield body lines outside fenced code, and an unmatched opening line if present."""
    opened = None
    for number, line in enumerate(text.splitlines(), 1):
        line = re.sub(r"^(?: {0,3}> ?)+", "", line)
        item = re.match(r"^ {0,3}(?:[-+*]|\d+[.)]) +(?! )", line) if opened is None else None
        indent = item.end() if item else (opened[3] if opened else 0)
        if item or not line[:indent].strip():
            line = line[indent:]
        mark = FENCE.match(line)
        if mark and opened is None and (mark[1][0] == "~" or "`" not in mark[2]):
            opened = (mark[1][0], len(mark[1]), number, indent)
        elif mark and opened and mark[1][0] == opened[0] and len(mark[1]) >= opened[1] and not mark[2].strip():
            opened = None
        elif opened is None:
            yield number, line
    if opened:
        yield opened[2], None


def scientific_audit(text, location, index, note):
    observed = {tuple(row) for row in index.get("observed_quantities", [])}
    body = "\n".join(line for line in text.splitlines() if line.strip())
    for section, pattern in SECTIONS.items():
        if not re.search(pattern, body, re.I):
            note("COVERAGE_REVIEW", location, f"Check coverage for {section}; use the applicable case scope.")
    known = {}
    for row in index.get("facts", []):
        known.setdefault(row["key"], []).append(row)
    flagged = set()
    for number, line in enumerate(text.splitlines(), 1):
        row_loc = f"{location}:{number}"
        if len(flagged) >= 60 or not line.strip() or line.lstrip().startswith(("#", "```", "~~~")):
            continue
        tagged = list(line_matches(line, ".txt"))
        cells = [cell.strip(" `*") for cell in line.strip().strip("|").split("|")]
        if "|" in line and len(cells) >= 2 and cells[1]:
            key, scope = key_and_phase(cells[0])
            if key in known or key in ALIASES.values():
                tagged.append((key, cells[1], scope))
        for key, value, scope in tagged:
            actual = compare_value(value)
            if not isinstance(actual, tuple):
                continue
            candidates = [row for row in known.get(key, [])
                          if not phase(scope) or not row["scope"] or row["scope"] == phase(scope)]
            item = (number, key, value)
            if candidates and actual not in {compare_value(row["value"]) for row in candidates}:
                note("VALUE_MISMATCH", row_loc, f"{key}={value} differs from "
                     + "; ".join(f"{row['value']} @ {row['anchor']}" for row in candidates[:3]))
                flagged.add(item)
            elif not candidates and not actual[1] and (str(actual[0].normalize()) if actual[0] else "0", "") not in observed:
                note("UNSEEN_VALUE", row_loc, f"{key}={value} was not indexed; check the source or derivation.")
                flagged.add(item)
        for match, (num, unit) in quantities(line):
            token = (str(num.normalize()) if num else "0", unit)
            item = (number, "", match[0])
            if unit and token not in observed and item not in flagged:
                note("UNSEEN_QUANTITY", row_loc, f"{match[0]} was not indexed with this unit; check source or derivation.")
                flagged.add(item)
    return body


def audit_resolution(bodies, result, index, note):
    meta = {k: result.get(k) for k in ("uncertainty", "change_records", "open_questions")}
    context = "\n".join(bodies + [json.dumps(meta, ensure_ascii=False, indent=2)])
    for conflict in index.get("conflicts", []):
        key = conflict["key"]
        aliases = [alias for alias, canonical in ALIASES.items() if canonical == key] or [key]
        variants = "|".join(re.escape(a).replace("_", "[-_ ]") for a in aliases)
        mentions = re.compile(r"(?<![\w-])(?:" + variants + r")(?![\w-])", re.I)
        if not any(mentions.search(line) and RESOLUTION.search(line) for line in context.splitlines()):
            a, b = conflict["pairs"][0]
            note("CONFLICT_REVIEW", key, f"Record the disposition of {a['value']} @ {a['anchor']} and {b['value']} @ {b['anchor']}.")
    gaps = bool(index.get("source_gaps") or index.get("not_indexed"))
    if gaps and (not UNCERTAIN.search(context) or not (result.get("uncertainty") or result.get("open_questions"))):
        note("UNCERTAINTY_REVIEW", "$", "Index gaps need a case-specific disposition and an answerable author question where relevant.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option, default in (("case-json", "/input/case.json"), ("work-dir", "/app/work"), ("output-dir", "/app/output")):
        parser.add_argument("--" + option, type=Path, default=Path(default))
    parser.add_argument("--manuscript", action="append", default=[], help="Output path relative to output-dir or absolute")
    args = parser.parse_args()
    root = args.output_dir.resolve()
    errors, violations, warnings = [], [], []
    hard = {"JSON", "CASE_ID", "REQUIRED", "MIN_ITEMS", "ARTIFACT", "REPLACEMENT", "FENCE"}

    def note(code, location, message):
        bucket = errors if code in hard else violations if code.startswith("SCHEMA_") else warnings
        finding = dict(code=code, location=str(location), message=message)
        if finding not in bucket:
            bucket.append(finding)

    def load(path):
        try:
            obj = read_json(path)
            if not isinstance(obj, dict):
                raise ValueError("Expected a JSON object.")
            serialized = json.dumps(obj, ensure_ascii=False, allow_nan=False)
            serialized.encode("utf-8")
            if "\ufffd" in serialized:
                note("REPLACEMENT", path, "Contains U+FFFD.")
            return obj
        except (OSError, ValueError) as exc:
            note("JSON", path, str(exc))
            return {}

    case, result = load(args.case_json), load(root / "result.json")
    cid = result.get("case_id")
    if not (type(cid) is int or isinstance(cid, str) and cid.strip()) or not equal(cid, case.get("case_id")):
        note("CASE_ID", "$.case_id", "Missing, invalid, or different from case.json.")
    for key in sorted(ENVELOPE - result.keys() - {"case_id"}):
        note("REQUIRED", f"$.{key}", "Missing Harbor runtime field.")
    if "status" in result and not (isinstance(result["status"], str) and result["status"].strip()):
        note("SCHEMA_TYPE", "$.status", "Expected a nonempty status string.")
    spec = as_schema(case.get("output_contract", {}))
    containers = {"properties", "allOf"} | set(MAPS) | set(SCHEMAS)
    bare = isinstance(spec, dict) and not containers.intersection(spec) and (
        bool(spec.keys() - RULES - META) or not RULES.intersection(spec) or
        any(isinstance(spec.get(k), (dict, list)) or spec.get(k) in TYPES for k in ("title", "format")))
    reserved = (ENVELOPE | {"output_contract"}) - declared(spec, bare)
    contract_check({k: v for k, v in result.items() if k not in reserved}, spec, note, bare=bare)

    pending = [(root, path) for path in sorted(set(artifacts(result)) | set(args.manuscript))]
    visited, bodies = set(), []
    while pending:
        parent, raw = pending.pop(0)
        try:
            path = (parent / raw).resolve()
            location = str(path.relative_to(root))
            if not path.is_file():
                raise ValueError("Declared artifact is missing.")
        except (OSError, RuntimeError, ValueError) as exc:
            note("ARTIFACT", raw, f"Expected an existing file under output-dir. {exc}")
            continue
        if path in visited or path == root / "result.json":
            continue
        visited.add(path)
        if path.suffix.lower() not in TEXT and path.suffix:
            continue
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError) as exc:
            note("ARTIFACT", location, f"Cannot read declared text artifact: {exc}")
            continue
        if "\ufffd" in text:
            note("REPLACEMENT", location, "Contains U+FFFD.")
        if PUA.search(text):
            note("GLYPH_REVIEW", location, "Review private-use glyphs visually.")
        if path.suffix.lower() in MARKDOWN:
            lines = []
            for number, line in markdown(text):
                if line is None:
                    note("FENCE", f"{location}:{number}", "Unclosed Markdown code fence.")
                lines.append(line or "")
            clean = "\n".join(lines)
            for a, b in LINK.findall(clean) + REF_LINK.findall(clean):
                try:
                    dest = urlsplit(a or b)
                    if not dest.scheme and not dest.netloc and dest.path:
                        pending.append((path.parent, unquote(dest.path)))
                except ValueError as exc:
                    note("ARTIFACT", location, f"Invalid Markdown link target {a or b}: {exc}")
        bodies.append((location, text))
    for text in inline_text(result):
        location = "result.json:inline"
        for number, line in markdown(text):
            if line is None:
                note("FENCE", f"{location}:{number}", "Unclosed Markdown code fence.")
        bodies.append((location, text))
    if not bodies:
        note("MANUSCRIPT_REVIEW", "$", "Locate the editable or inline manuscript.")

    try:
        index = read_json(args.work_dir / "extracted_facts.json")
        if not isinstance(index, dict) or not equal(index.get("case_id"), case.get("case_id")):
            raise ValueError("Evidence index must belong to this case.")
        prose = [scientific_audit(body, location, index, note) for location, body in bodies]
        audit_resolution(prose, result, index, note)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        note("INDEX_REVIEW", "extracted_facts.json", f"Regenerate and inspect the evidence index: {exc}")

    report = dict(case_id=case.get("case_id"), status=result.get("status"),
                  ready_for_success=not (errors or violations), errors=errors,
                  contract_violations=violations, warnings=warnings)
    atomic_json(args.work_dir / "verify_report.json", report)
    print(f"Hard errors {len(errors)} | other schema findings {len(violations)} | advisories {len(warnings)}")
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main())
