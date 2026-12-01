#!/usr/bin/env python3
"""Validate saved W09 artifacts and report advisory scientific checks."""

import argparse
import json
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
from extract_exp_pro import atomic_json, compare_value, key_and_phase, line_matches, phase, quantities, read_json

RUNTIME = {"case_id", "status", "sources", "uncertainty", "change_records"}
TYPES = {"object": (dict,), "array": (list,), "string": (str,), "integer": (int,),
         "number": (int, float), "boolean": (bool,), "null": (type(None),)}
MAPS = {"direct_fields", "fields", "required_fields", "output_fields"}
WRAPPERS = {"schema", "json_schema", "result_schema"}
SCHEMA = {"type", "properties", "required", "allOf", "anyOf", "oneOf", "additionalProperties",
          "enum", "const", "items", "minItems", "maxItems", "minLength", "maxLength", "pattern"}
METADATA = {"description", "examples", "example", "default", "title", "format"}
FILE_KEYS = {"path", "file", "filename", "filepath", "relative_path", "file_path"}
FILE_ROLES = {"artifact", "manuscript", "draft", "preview", "table", "parameter_table", "evidence_table",
              "figure", "reproduction", "reproducibility", "appendix", "latex", "tex", "markdown", "document",
              "report", "output", "rendered", "rendered_preview"}
EXPLICIT = {f"{role}_{kind}" for role in FILE_ROLES for kind in ("file", "path", "files", "paths")}
COLLECTIONS = {"artifacts", "artifact_paths", "files", "output_files", "export_files", "deliverables", "outputs"}
INLINE = {"manuscript", "manuscript_text", "draft", "draft_text", "methods", "experiments", "methods_experiments",
          "methods_section", "experiment_section", "experiments_section", "sections", "content", "markdown", "latex", "tex", "methods_markdown"}
TEXT = {".md", ".markdown", ".qmd", ".txt", ".tex", ".csv", ".tsv", ".json", ".jsonl", ".bib",
        ".yml", ".yaml", ".xml", ".html", ".rst", ".svg"}
FENCE = re.compile(r"^ {0,3}(\x60{3,}|~{3,})(.*)$")
BAD_GLYPH = re.compile(r"[\ufffd\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]|\(cid:\d+\)", re.I)
TEX_TOKEN = re.compile(r"\\\\|\\%|\\verb\*?(?P<delimiter>[^a-zA-Z\s]).*?(?P=delimiter)|\\(begin|end)\s*\{([^{}]+)\}|%")
VERBATIM = {"verbatim", "verbatim*", "Verbatim", "BVerbatim", "LVerbatim", "lstlisting", "minted", "comment"}
COVERAGE = {
    "steps": r"流程|步骤|算法|procedure|workflow|method|protocol|pipeline",
    "settings": r"设置|工况|环境|训练|随机种子|setting|environment|training|seed",
    "parameters": r"参数|配置|parameter|hyperparameter|configuration",
    "dataset": r"数据集|语料|划分|样本|dataset|split|corpus|participants",
    "controls": r"基线|基准|对照|消融|baseline|compar|ablation|control",
    "reproducibility": r"复现|可重复|命令|reproduc|command|replic",
    "limitations": r"限制|失效|局限|边界|limit|failure|boundary|scope",
}
DESIGN = {
    "comparison budget": (COVERAGE["controls"], r"预算|相同|一致|budget|matched|same|held constant"),
    "ablation isolation": (r"消融|ablation", r"移除|禁用|替换|保留|remove|disable|replace|hold|isolat"),
    "statistical design": (r"显著|significan|\bp\s*[=<≤>]", r"置信区间|检验|效应量|配对|confidence interval|effect size|test|pair"),
    "repeat unit": (r"重复|repeats?|repetitions|runs|seeds", r"独立|随机种子|患者|运行|seed|run|unique|independent|paired"),
    "reproduction entry point": (COVERAGE["reproducibility"], r"版本|version|commit|命令|command|environment|lockfile"),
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
        for key, rule in value.items():
            yield key, rule, not (isinstance(rule, dict) and rule.get("required") is False)
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, str):
                yield item, {}, True
            elif isinstance(item, dict):
                name = next((item[k] for k in ("name", "field", "key") if isinstance(item.get(k), str)), None)
                if name is None:
                    yield from direct_fields(item)
                else:
                    yield name, item.get("schema", item), item.get("required") is not False

def check_contract(value, spec, note, loc="$", depth=0):
    if isinstance(spec, str):
        spec = {"type": spec} if spec in TYPES else {}
    if isinstance(spec, list):
        spec = {"direct_fields": spec}
    if not isinstance(spec, dict):
        return
    structural = 0 < depth <= 1
    kind = spec.get("type")
    kinds = [kind] if isinstance(kind, str) else kind
    if isinstance(kinds, list) and kinds and all(isinstance(k, str) and k in TYPES for k in kinds):
        if not any(type(value) in TYPES[k] or k == "integer" and type(value) is float and value.is_integer()
                   for k in kinds):
            note("CONTRACT_TYPE", loc, f"Expected {kind!r}.", hard=structural)
    for key, expected in (("const", [spec["const"]] if "const" in spec else None), ("enum", spec.get("enum"))):
        if isinstance(expected, list) and not any(equal(value, item) for item in expected):
            note("CONTRACT_VALUE", loc, f"Value contradicts declared {key}.", hard=structural)
    for key, cls, invalid in (("minItems", list, int.__lt__), ("maxItems", list, int.__gt__),
                              ("minLength", str, int.__lt__), ("maxLength", str, int.__gt__)):
        limit = spec.get(key)
        if type(limit) is int and isinstance(value, cls) and invalid(len(value), limit):
            note("CONTRACT_CARDINALITY", loc, f"Review {key}={limit}.")
    if isinstance(value, list) and "items" in spec:
        for idx, item in enumerate(value):
            check_contract(item, spec["items"], note, f"{loc}[{idx}]", depth + 1)
    if isinstance(value, dict):
        properties = spec.get("properties")
        properties = properties if isinstance(properties, dict) else {}
        required = spec.get("required")
        required = {k for k in required if isinstance(k, str)} if isinstance(required, list) else set()
        fields = [(k, properties.get(k, {}), k in required) for k in sorted(required | properties.keys())]
        for key in sorted(MAPS & spec.keys()):
            fields.extend(direct_fields(spec[key]))
        if depth == 0:
            schema_keys = {"properties", "required", "type", "allOf", "anyOf", "oneOf", "$schema", "$ref"}
            bare = ({"title", "format"} & spec.keys() if (MAPS | WRAPPERS | schema_keys) & spec.keys()
                    else {k for k in spec.keys() - SCHEMA - METADATA if not k.startswith("$")} | ({"title", "format"} & spec.keys()))
            fields.extend(direct_fields({k: spec[k] for k in sorted(bare) if k not in METADATA or isinstance(spec[k], dict)
                                         or isinstance(spec[k], str) and spec[k] in TYPES}))
        for key, rule, needed in fields:
            target = f"{loc}.{key}"
            if key in value:
                check_contract(value[key], rule, note, target, depth + 1)
            elif needed:
                note("CONTRACT_REQUIRED", target, "Missing declared output field.", hard=depth == 0)
    for key in sorted(WRAPPERS & spec.keys()):
        check_contract(value, spec[key], note, loc, depth)
    if isinstance(spec.get("allOf"), list):
        for branch in spec["allOf"]:
            check_contract(value, branch, note, loc, depth)
    if {"anyOf", "oneOf", "$ref", "if", "dependentRequired", "pattern", "additionalProperties"} & spec.keys():
        note("CONTRACT_REVIEW", loc, "Review conditional rules, patterns or object closure against the original contract.")

def artifacts(node, declared=False):
    if isinstance(node, dict):
        for key, value in node.items():
            if key in EXPLICIT | COLLECTIONS or key in FILE_ROLES and isinstance(value, dict):
                yield from artifacts(value, declared=True)
            elif declared and (key in FILE_KEYS | FILE_ROLES or key not in METADATA | {"kind", "role", "label", "mime_type", "source"}
                               and isinstance(value, str) and Path(value).suffix):
                yield from artifacts(value, declared=True)
    elif isinstance(node, list):
        for value in node:
            yield from artifacts(value, declared)
    elif declared and isinstance(node, str) and node.strip():
        yield node
def inline_bodies(node, active=False):
    if isinstance(node, dict):
        for key, value in node.items():
            if key not in RUNTIME | EXPLICIT | FILE_KEYS | COLLECTIONS | METADATA | {"source", "anchor"}:
                yield from inline_bodies(value, active or key in INLINE)
    elif isinstance(node, list):
        for value in node:
            yield from inline_bodies(value, active)
    elif active and isinstance(node, str) and node.strip():
        yield node

def check_markup(text, loc, note, markdown, latex):
    if BAD_GLYPH.search(text):
        note("CORRUPT_TEXT", loc, "Contains a replacement, private-use or unresolved PDF glyph.", hard=True)
    opened, stack = None, []
    for number, line in enumerate(text.splitlines(), 1):
        here = f"{loc}:{number}"
        if markdown:
            line = re.sub(r"^(?: {0,3}> ?)+", "", line)
            item = re.match(r"^ {0,3}(?:[-+*]|\d+[.)]) +", line) if opened is None else None
            indent = item.end() if item else (opened[4] if opened else 0)
            if item or not line[:indent].strip():
                line = line[indent:]
            mark = FENCE.match(line.expandtabs(4))
            if mark and opened and mark[1][0] == opened[0] and len(mark[1]) >= opened[1] and not mark[2].strip():
                opened = None
                continue
            if mark and opened is None and (mark[1][0] == "~" or "\x60" not in mark[2]):
                info = mark[2].strip().lower().split()
                opened = (mark[1][0], len(mark[1]), here, bool(info and info[0] in {"tex", "latex"}), indent)
                continue
            if opened and not opened[3]:
                continue
        if not (latex or markdown):
            continue
        if markdown and opened is None:
            line = re.sub(r"(\x60+)([^\x60]+)\1", "", line)
        if stack and stack[-1][0] in VERBATIM:
            closing = r"\s*\\end\s*\{" + re.escape(stack[-1][0]) + r"\}"
            if not re.match(closing, line):
                continue
        for token in TEX_TOKEN.finditer(line):
            if token[0] == "%":
                break
            action, env = token.group(2, 3)
            if action == "begin":
                stack.append((env, here))
                if env in VERBATIM:
                    break
            elif action == "end":
                if stack and stack[-1][0] == env:
                    stack.pop()
                else:
                    expected = f"; expected end of {stack[-1][0]}" if stack else ""
                    note("LATEX_ENV", here, f"Unmatched end of {env}{expected}.", hard=True)
    if opened:
        note("FENCE", opened[2], "Unclosed Markdown code fence.", hard=True)
    for env, start in stack:
        note("LATEX_ENV", start, f"Unclosed LaTeX environment {env}.", hard=True)

def audit(bodies, result, index, note):
    known, observed = {}, {tuple(row) for row in index.get("observed_quantities", [])}
    for row in index.get("facts", []):
        known.setdefault(row["key"], []).append(row)
    body = "\n".join(text for _, text in bodies)
    for name, pattern in COVERAGE.items():
        if not re.search(pattern, body, re.I):
            note("COVERAGE_REVIEW", "$", f"Review applicability and coverage of {name}.")
    for name, (trigger, detail) in DESIGN.items():
        if re.search(trigger, body, re.I) and not re.search(detail, body, re.I):
            note("DESIGN_REVIEW", "$", f"Review {name} against the case material.")
    for loc, text in bodies:
        remaining = 40
        for num, line in enumerate(text.splitlines(), 1):
            if remaining <= 0:
                break
            here = f"{loc}:{num}"
            tagged = list(line_matches(line, ".txt"))
            cells = [cell.strip(" \x60*") for cell in line.strip().strip("|").split("|")]
            if len(cells) >= 2:
                key, scope = key_and_phase(cells[0])
                if key in known:
                    tagged.append((key, cells[1], scope))
            for key, value, scope in tagged:
                actual = compare_value(value)
                relevant = [f for f in known.get(key, []) if not phase(scope) or not f["scope"] or phase(scope) == f["scope"]]
                if not isinstance(actual, tuple) or not index or remaining <= 0:
                    continue
                if relevant and all(actual != compare_value(f["value"]) for f in relevant):
                    note("VALUE_MISMATCH", here, f"{key}={value}. Check " + ", ".join(f["anchor"] for f in relevant[:3]))
                    remaining -= 1
                elif not relevant and (str(actual[0].normalize()) if actual[0] else "0", actual[1]) not in observed:
                    note("UNSEEN_VALUE", here, f"{key}={value} needs a matching source or documented derivation.")
                    remaining -= 1
            for match, (number, unit) in quantities(line):
                token = (str(number.normalize()) if number else "0", unit)
                if remaining > 0 and index and unit and token not in observed:
                    note("UNSEEN_QUANTITY", here, f"{match[0]} needs a matching source or documented derivation.")
                    remaining -= 1
    context = (body + "\n" + json.dumps(result, ensure_ascii=False, indent=2)).splitlines()
    for conflict in index.get("conflicts", []):
        key = conflict["key"]
        if not any(key.casefold() in line.casefold() and re.search(r"冲突|覆盖|待确认|conflict|override|supersed", line, re.I)
                   for line in context):
            left, right = conflict["pairs"][0]
            note("CONFLICT_REVIEW", key, f"Explain or record the discrepancy at {left['anchor']} and {right['anchor']}.")
    if (index.get("source_gaps") or index.get("not_indexed")) and not result.get("uncertainty"):
        note("UNCERTAINTY_REVIEW", "$.uncertainty", "Review extraction gaps and identify any material author questions.")
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key, path in (("case-json", "/input/case.json"), ("work-dir", "/app/work"), ("output-dir", "/app/output")):
        parser.add_argument("--" + key, type=Path, default=Path(path))
    parser.add_argument("--manuscript", action="append", default=[], help="Explicit output artifact, repeatable")
    args = parser.parse_args()
    errors, warnings, bodies = [], [], []
    def note(code, location, message, *, hard=False):
        finding = dict(code=code, location=str(location), message=message)
        bucket = errors if hard else warnings
        if finding not in bucket:
            bucket.append(finding)
    def load(path, final=False):
        try:
            obj = read_json(path)
            if not isinstance(obj, dict):
                raise ValueError("Expected a JSON object.")
            serialized = json.dumps(obj, ensure_ascii=False, allow_nan=False)
            serialized.encode("utf-8")
            if final and BAD_GLYPH.search(serialized):
                note("CORRUPT_TEXT", path, "Contains replacement, private-use or unresolved PDF glyph.", hard=True)
            return obj
        except (OSError, ValueError, RecursionError) as exc:
            note("JSON", path, str(exc), hard=True)
            return {}

    root = args.output_dir.resolve()
    case, result = load(args.case_json), load(root / "result.json", final=True)
    cid = case.get("case_id")
    if not (type(cid) is int or isinstance(cid, str) and cid.strip()) or not equal(cid, result.get("case_id")):
        note("CASE_ID", "$.case_id", "Missing, invalid or different from case.json.", hard=True)
    for key in sorted((RUNTIME - {"case_id"}) - result.keys()):
        note("RUNTIME_REQUIRED", f"$.{key}", "Missing Harbor runtime field.", hard=True)
    if "status" in result and not (isinstance(result["status"], str) and result["status"].strip()):
        note("RUNTIME_TYPE", "$.status", "Expected a nonempty status string.", hard=True)
    check_contract(result, case.get("output_contract"), note)
    for raw in sorted(set(artifacts(result)) | set(args.manuscript)):
        try:
            # Translate container paths when validating a local output directory.
            path = (root / raw.removeprefix("/app/output/")).resolve()
            loc = str(path.relative_to(root))
            if not path.is_file():
                raise ValueError("Declared output file is missing.")
            if path.suffix.lower() in TEXT or not path.suffix:
                body = path.read_text(encoding="utf-8-sig")
                check_markup(body, loc, note, path.suffix.lower() in {".md", ".markdown", ".qmd"}, path.suffix.lower() == ".tex")
                bodies.append((loc, body))
        except (OSError, RuntimeError, ValueError) as exc:
            note("ARTIFACT", raw, str(exc), hard=True)
    for number, body in enumerate(inline_bodies(result), 1):
        loc = f"result.json:inline[{number}]"
        check_markup(body, loc, note, markdown=True, latex=False)
        bodies.append((loc, body))
    try:
        index = read_json(args.work_dir / "exp_outline.json")
        if not isinstance(index, dict) or not equal(cid, index.get("case_id")):
            raise ValueError("Evidence index does not match this case.")
        audit(bodies, result, index, note)
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        note("INDEX_REVIEW", "exp_outline.json", str(exc))
        audit(bodies, result, {}, note)
    report = dict(status="error" if errors else "success", case_id=cid, result_status=result.get("status"),
                  errors=errors, warnings=warnings)
    atomic_json(args.work_dir / "verify_report.json", report)
    print(f"{report['status']} | structural errors {len(errors)} | warnings {len(warnings)}")
    return int(bool(errors))

if __name__ == "__main__":
    sys.exit(main())
