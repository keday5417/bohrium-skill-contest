#!/usr/bin/env python3
"""Check saved translation artifacts and report mechanical and linguistic review signals."""
import argparse
from collections import Counter
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urlsplit
BAD_TEXT = re.compile(r"[\x00\uFFFD\uE000-\uF8FF\ud800-\udfff\U000F0000-\U000FFFFD"
                      r"\U00100000-\U0010FFFD]|\(cid:\s*\d+\)", re.I)
INVALID_TEXT = re.compile(r"[\x00\uFFFD\ud800-\udfff]")
FENCE = re.compile(r"^ {0,3}(\x60{3,}|~{3,})(.*)$")
LABEL = re.compile(r"(?:(?<![A-Za-z0-9])(Fig(?:ure)?\.?|Table|Eq(?:uation)?\.?)\s*|([图表式])\s*)"
                   r"(\(?[A-Z]?\d+(?:[.-]\d+)*[a-z]?\)?)", re.I)
NUMBER = r"[+−-]?(?:\d+(?:[,.]\d+)*|\.\d+)(?:[eE][+−-]?\d+)?"
UNIT = (r"(?:°\s?[CF]|[μµu]?[gmLsM]|[kmcnpμµu]?(?:m|g|s|L|Hz|Pa|W|V|A|J|mol)|"
        r"wt\.?\s?%|[%‰]|K|eV|rpm|bpm|min(?:utes?)?|h(?:ours?|rs?)?|"
        r"days?|weeks?|months?|years?|天|小时|分钟|秒)(?:[²³]|[−^-]?\d)?")
TOKENS = re.compile(
    r"(?P<formula>\$\$[\s\S]+?\$\$|(?<!\\)\$(?!\s)[^\n$]+?\$|\\\([\s\S]+?\\\)|\\\[[\s\S]+?\\\]|"
    r"\\begin\{(?P<env>equation\*?|align\*?|gather\*?|multline\*?|eqnarray\*?|displaymath)\}"
    r"[\s\S]+?\\end\{(?P=env)\}|\\(?:label|eqref|ref)\{[^{}]+\}|<(?P<math_tag>(?:\w+:)?(?:math|tex-math|inline-formula|disp-formula))\b[^>]*>[\s\S]*?</(?P=math_tag)>)"
    r"|(?P<citation>\\(?:cite[A-Za-z*]*|parencite|textcite|autocite)(?:\[[^\]\n]*\]){0,2}\{[^{}\n]+\}"
    r"|\[\s*\d+(?:\s*[,;–—-]\s*\d+)*\s*\](?!\())"
    r"|(?P<link>(?:https?://|10\.\d{4,9}/)[^\s<>\"{}\x60\]]+)"
    r"|(?P<label>" + LABEL.pattern + r")"
    r"|(?P<number>(?:[≤≥≈≠<>±=]\s*)?(?<![A-Za-z0-9_/\\])" + NUMBER +
    r"(?:\s*[×x]\s*10(?:\^?\{?[−+-]?\d+\}?|[⁻⁰¹²³⁴⁵⁶⁷⁸⁹]+))?"
    r"(?:[ \u00a0\u202f]*" + UNIT + r"(?:(?:/|·)" + UNIT + r")*(?![A-Za-z]))?)",
    re.I)
CUES = {
    "negation": r"\b(?:not|no|never|neither|without|cannot)\b|n['’]t\b|并未|未能|未|没有|不|无|非",
    "restrictive": r"\b(?:only|solely|exclusively|unless|except)\b|仅|只在|只有|除非|除外",
    "tentative": r"\b(?:may|might|could|suggests?|possibly|likely|preliminary)\b|可能|或许|提示|初步|推测",
    "bounds": r"\b(?:at least|at most|up to|more than|less than)\b|至少|至多|最多|超过|低于|不超过|不低于",
}
def protected(text):
    result = Counter()
    for match in TOKENS.finditer(text):
        kind = match.lastgroup
        raw = match[0]
        if kind == "label":
            label = LABEL.fullmatch(raw)
            group = (label[1] or label[2]).rstrip(".").lower()
            aliases = {"figure": "fig", "图": "fig", "表": "table", "equation": "eq", "式": "eq"}
            key = aliases.get(group, group) + label[3].strip("()").casefold()
        elif kind == "link":
            key = raw.rstrip(".,;:。；，")
            while key.endswith(")") and key.count(")") > key.count("("):
                key = key[:-1]
        else:
            key = re.sub(r"\s+", "", raw) if kind in {"number", "citation"} else raw
            if kind == "number":
                key = key.replace("−", "-").replace("µ", "μ")
        result[kind, key] += 1
    return result

RUNTIME = {"case_id", "status", "sources", "uncertainty", "change_records"}
TYPES = {"object": (dict,), "array": (list,), "string": (str,), "integer": (int,), "number": (int, float),
         "boolean": (bool,), "null": (type(None),)}
RULES = set("type properties required allOf items minItems additionalProperties enum const".split())
NOTES = set("title format description examples default $schema $id $comment".split())
WRAPPERS = set("schema json_schema result_schema fields output_fields direct_fields required_fields required_keys "
               "required_top_level_keys required_top_level_fields".split())
PAGE = re.compile(r"\b(?:([\w.-]+)\s+)?p\.\s*(\d+)\b", re.I)
UNIT_ID = re.compile(r"^##[ \t]+(S\d+-U\d+)[ \t]*$", re.M)
MARKER = re.compile(r"^\*\*(原文|译文|依据|Source|Translation|Rationale)\*\*[ \t]*$", re.M)
CASE_ARTIFACTS = set("output_files output_artifacts required_artifacts deliverables required_files deliverable_files".split())
ARTIFACTS = CASE_ARTIFACTS | {"outputs", "artifacts", "files"}
ARTIFACT_KEY = re.compile(r"(?:output|result|translation|bilingual(?:_translation)?|glossary|alignment|report|artifact|preview)_(?:path|file|filename)$")
FILE_LIKE = re.compile(r"\.[A-Za-z0-9]{1,12}(?:[?#].*)?$")
DIRECTION_KEYS = ("translation_direction", "target_direction", "language_pair", "source_language",
                  "target_language", "source_lang", "target_lang", "语向", "源语言", "目标语言")
CONTRACT_METADATA = ARTIFACTS.union(DIRECTION_KEYS)
LINK = re.compile(r"\]\(\s*(?:<([^>\n]+)>|([^\s)]+))(?:\s+[\"'][^)]*[\"'])?\s*\)|^ {0,3}\[[^\]]+\]:\s*(?:<([^>\n]+)>|(\S+))", re.M)
def same(a, b):
    if type(a) is not type(b):
        return type(a) in (int, float) and type(b) in (int, float) and a == b
    if isinstance(a, (list, dict)):
        return len(a) == len(b) and (all(same(x, y) for x, y in zip(a, b)) if isinstance(a, list)
                                    else a.keys() == b.keys() and all(same(a[k], b[k]) for k in a))
    return a == b
def contract(value, spec, fail, warn, path="$", schema=False, direct=False, depth=0):
    signal = fail if depth <= 1 else warn
    def check(ok, rule, detail):
        if not ok:
            signal("contract_" + rule, detail, path=path)
    if isinstance(spec, str) and spec in TYPES and path != "$":
        spec = {"type": spec}
    if isinstance(spec, list) and not schema:
        for item in spec:
            if isinstance(item, dict):
                name = next((item[k] for k in ("name", "field", "key") if isinstance(item.get(k), str)), None)
                rule = item.get("schema", {k: v for k, v in item.items() if k not in {"name", "field", "key"}})
                contract(value, {name: rule} if name is not None else item, fail, warn, path, direct=True, depth=depth)
            else:
                contract(value, {"required": [item]}, fail, warn, path, True, depth=depth)
        return
    if not isinstance(spec, dict):
        valid = spec if schema and type(spec) is bool else not schema and path != "$"
        return check(valid, "definition", "Value rejected by the schema")
    rules, fields = {}, {}
    signatures = RULES | WRAPPERS | {"$schema", "$ref", "anyOf", "oneOf"}
    direct = direct or path == "$" and not schema and not spec.keys() & signatures
    for key, rule in spec.items():
        if not schema and not direct and key in WRAPPERS:
            contract(value, rule, fail, warn, path, key.endswith("schema"),
                     key in {"direct_fields", "fields", "output_fields"}, depth)
            if isinstance(rule, dict) and key in {"direct_fields", "fields", "output_fields"}:
                fields.update({k: {"required": False} for k in rule})
        elif not direct and key in RULES:
            rules[key] = rule
        elif not direct and key in {"$ref", "anyOf", "oneOf", "pattern", "uniqueItems", "maxItems", "minimum", "maximum", "not", "if", "then", "else"}:
            warn("contract_keyword_unchecked", key, path=path)
        elif depth == 0 and not direct and key in CONTRACT_METADATA and not isinstance(rule, dict) and (
                key in DIRECTION_KEYS or any(artifact_paths({key: rule}, schema=True))):
            # Explicit fields still come from required/properties or a field wrapper.
            continue
        elif not schema and (direct or key not in NOTES or key in {"title", "format"} and
                             (isinstance(rule, dict) or isinstance(rule, str) and rule in TYPES and "$schema" not in spec)):
            fields[key] = rule
        elif key not in NOTES:
            warn("contract_keyword_unchecked", key, path=path)
    for key, kind in (("type", (str, list)), ("required", (list,)), ("properties", (dict,)), ("allOf", (list,)),
                      ("minItems", (int,)), ("enum", (list,)), ("additionalProperties", (bool, dict))):
        if key in rules and type(rules[key]) not in kind:
            check(False, "definition", f"Invalid {key} declaration")
            rules.pop(key)
    kinds = rules.get("type")
    if kinds is not None:
        kinds = [kinds] if isinstance(kinds, str) else kinds
        check(bool(kinds) and all(isinstance(k, str) and k in TYPES for k in kinds)
              and any(type(value) in TYPES[k] for k in kinds), "type", f"Expected {kinds!r}")
    for key, acceptable in (("const", [rules.get("const")]), ("enum", rules.get("enum", []))):
        if key in rules:
            check(any(same(value, item) for item in acceptable), key, "Value differs from contract")
    if "minItems" in rules:
        minimum = rules["minItems"]
        check(minimum >= 0, "definition", "minItems cannot be negative")
        if isinstance(value, list):
            check(len(value) >= minimum, "minItems", f"Expected an array with at least {minimum} items")
    for clause in rules.get("allOf", []):
        contract(value, clause, fail, warn, path, True, depth=depth)
    if isinstance(value, list) and "items" in rules:
        for i, item in enumerate(value):
            contract(item, rules["items"], fail, warn, f"{path}[{i}]", True, depth=depth + 1)
    if not isinstance(value, dict):
        return
    properties, required = rules.get("properties", {}), rules.get("required", [])
    check(all(isinstance(k, str) for k in required), "definition", "required must contain field names")
    names = {k for k in required if isinstance(k, str)} | {k for k, r in fields.items() if not isinstance(r, dict) or r.get("required") is not False}
    for key in sorted(names - value.keys()):
        (fail if depth == 0 else warn)("contract_required", "Missing required field", path=f"{path}.{key}")
    for group, strict in ((properties, True), (fields, False)):
        for key in sorted(value.keys() & group.keys()):
            rule = group[key]
            if not strict and isinstance(rule, dict) and type(rule.get("required")) is bool:
                rule = {k: v for k, v in rule.items() if k != "required"}
            contract(value[key], rule, fail, warn, f"{path}.{key}", strict, depth=depth + 1)
def string_values(value, page_fields=False):
    if isinstance(value, dict):
        if page_fields:
            yield from (f"{value.get('source_id', '')} p.{value[name]}" for name in ("page", "physical_page") if type(value.get(name)) is int)
        else:
            yield from value
        value = value.values()
    if isinstance(value, str):
        yield value
    elif not isinstance(value, (int, float, bool, type(None))):
        for child in value:
            yield from string_values(child, page_fields)
def artifact_paths(value, group=False, schema=False):
    if isinstance(value, dict):
        for key, child in value.items():
            if ARTIFACT_KEY.fullmatch(key) or key in ARTIFACTS:
                yield from artifact_paths(child, True, schema)
            elif schema and key in WRAPPERS | {"properties", "allOf"}:
                yield from artifact_paths(child, group, True)
            elif group and schema and key in {"const", "items"}:
                yield from artifact_paths(child, True, True)
            elif group and key in {"file", "path", "filename", "relative_path", "uri"}:
                yield from artifact_paths(child, True, schema)
            elif group and not schema and isinstance(child, (dict, list)):
                yield from artifact_paths(child, True)
            elif group and isinstance(child, str) and FILE_LIKE.search(child) and key not in NOTES:
                yield child
    elif isinstance(value, list):
        for item in value:
            yield from artifact_paths(item, group, schema)
    elif group and isinstance(value, str) and (not schema or FILE_LIKE.search(value)):
        yield value
def case_output_files(case):
    declared = {k: v for k, v in case.items() if k in CASE_ARTIFACTS or ARTIFACT_KEY.fullmatch(k)}
    return set(artifact_paths(case.get("output_contract", {}), schema=True)) | {
        ref for ref in artifact_paths(declared) if FILE_LIKE.search(ref)}
def sections(text, warn):
    visible, fence = [], None
    for line in text.splitlines(keepends=True):
        marker, before = FENCE.match(line.rstrip("\r\n")), fence
        if marker:
            marks, suffix = marker.groups()
            if fence is None and (marks[0] == "~" or "`" not in suffix):
                fence = marks
            elif fence and marks.startswith(fence) and not suffix.strip():
                fence = None
        visible.append(re.sub(r"[^\r\n]", " ", line) if before or fence else line)
    visible = "".join(visible)
    headers, draft = list(UNIT_ID.finditer(visible)), {}
    for header, end in zip(headers, [*(m.start() for m in headers[1:]), len(text)]):
        uid, markers = header[1], list(MARKER.finditer(visible, header.end(), end))
        fields = {m[1]: text[m.end():stop].strip() for m, stop in zip(markers, [*(m.start() for m in markers[1:]), end])}
        if uid in draft:
            warn("duplicate_unit", "Unit heading appears more than once", unit_id=uid)
        else:
            draft[uid] = tuple(fields.get(chinese, fields.get(english, "")) for chinese, english in
                               (("原文", "Source"), ("译文", "Translation"), ("依据", "Rationale")))
    return draft, visible, fence
def term_hits(text, term):
    if not isinstance(term, str) or not term.strip():
        return None
    pattern = r"\s+".join(map(re.escape, term.split()))
    return re.search(r"(?<![A-Za-z0-9_])" + pattern + r"(?![A-Za-z0-9_])" if term.isascii() else pattern, text, re.I)
def quality(outline, draft, glossary, result, warn):
    glossary = [e for e in glossary if isinstance(e, dict)] if isinstance(glossary, list) else []
    sources = {str(s[k]): s["total_pages"] for s in outline.get("sources", []) if type(s.get("total_pages")) is int
               for k in ("source_id", "prefix") if k in s}
    def pages(text, source=None, uid=None):
        for named, raw in PAGE.findall(text):
            limit = sources.get(named) or sources.get(str(source)) or (max(sources.values()) if sources else 0)
            if limit and not 1 <= int(raw) <= limit:
                warn("page_out_of_range", f"p.{raw} outside 1–{limit}", unit_id=uid)
    for text in string_values(result, page_fields=True):
        pages(text)
    expected = {u["unit_id"]: u for u in outline["units"]}
    if list(draft) != [uid for uid in expected if uid in draft]:
        warn("unit_order", "Draft contains an unknown or out-of-order unit")
    done = 0
    for uid, unit in expected.items():
        source, (original, translation, rationale) = unit["source_text"], draft.get(uid, ("", "", ""))
        if not translation or re.search(r"⟦\s*(?:未译|untranslated)", translation, re.I):
            warn("missing_unit", "Translation missing or marked unresolved", unit_id=uid)
            continue
        done += 1
        pages(rationale, unit.get("source_id"), uid)
        if source.split() != original.split() or not rationale:
            warn("evidence_alignment", "Check original excerpt and rationale", unit_id=uid)
        for (kind, token), count in (protected(source) - protected(translation)).items():
            warn("protected_token_missing", f"{kind} {token} × {count}", unit_id=uid)
        for entry in glossary:
            term, target, aliases = (entry.get(k) for k in ("source_term", "target_term", "source_variants"))
            terms = [term, *aliases] if isinstance(aliases, list) else [term]
            if any(term_hits(source, alias) for alias in terms) and not term_hits(translation, target):
                warn("term_drift", f"{term} → {target}", unit_id=uid)
        for cue, pattern in CUES.items():
            if len(re.findall(pattern, source, re.I)) != len(re.findall(pattern, translation, re.I)):
                warn("qualifier_review", cue, unit_id=uid)
    return {"expected": len(expected), "translated": done}
def verify(args):
    sys.dont_write_bytecode = True
    from parse_source_pro import INPUT, OUTPUT, atomic_json, issue, protected_path, read_json
    output, work = args.output_dir.resolve(), args.work_dir.resolve()
    if work.is_relative_to(output) or any(protected_path(args.work_dir, root) for root in (INPUT, OUTPUT)):
        print("Use a work directory outside inputs and final output", file=sys.stderr)
        return 1
    report = {"errors": [], "warnings": [], "coverage": None}
    def sink(level):
        return lambda code, detail, **loc: report[level].append(issue(code, detail, **loc))
    fail, warn = sink("errors"), sink("warnings")
    def check_text(strings, path):
        suspect = False
        for value in strings:
            if INVALID_TEXT.search(value):
                fail("output_garbled", "Replacement character, NUL or unpaired surrogate", path=str(path))
                return
            suspect = suspect or bool(BAD_TEXT.search(value))
        if suspect:
            warn("glyph_review", "Review private-use or CID glyph against the original", path=str(path))
    def load(path, sink=fail, object_only=True):
        try:
            value = read_json(path)
            if sink is fail:
                check_text(string_values(value), path)
            if object_only and not isinstance(value, dict):
                raise ValueError("Expected a JSON object")
            return value
        except (OSError, ValueError, RecursionError) as exc:
            sink("json_invalid", str(exc), path=str(path))
            return {}
    def artifact(ref, base, declared=False):
        try:
            uri = urlsplit(ref)
            if not declared and (uri.scheme or uri.netloc or not uri.path):
                return None
            path = (base / unquote(uri.path)).resolve()
            if uri.scheme or uri.netloc or not uri.path or not path.is_relative_to(output) or not path.is_file():
                raise ValueError("Missing or outside the output directory")
            return path
        except (OSError, ValueError, RuntimeError) as exc:
            fail("artifact_missing", str(exc), path=ref)
    result_path = artifact("result.json", output, True)
    result = load(result_path) if result_path else {}
    outline = load(work / "source_outline.json", warn)
    case = load(args.case_json) if args.case_json else outline
    cid, actual = case.get("case_id"), result.get("case_id")
    if type(cid) not in (int, str) or not str(cid).strip() or type(actual) is not type(cid) or cid != actual:
        fail("case_id", "Missing or mismatched case_id")
    if missing := sorted(RUNTIME - result.keys()):
        fail("runtime_field", f"Missing Harbor result fields: {missing}")
    spec = case.get("output_contract", {})
    contract(result, spec, fail, warn)
    refs = set(artifact_paths(result)) | case_output_files(case)
    for ref in sorted(refs):
        artifact(ref, output, True)
    chosen = artifact(str(args.translation), output, True) if args.translation else output / "bilingual_translation.md"
    draft, glossary, glossary_path = {}, [], output / "glossary.json"
    for path in sorted(output.rglob("*")):
        if not path.is_file() or not path.resolve().is_relative_to(output):
            continue
        try:
            suffix = path.suffix.lower()
            if suffix == ".json" and path != output / "result.json":
                value = load(path, object_only=False)
                if path == glossary_path:
                    glossary = value.get("entries", []) if isinstance(value, dict) else value
            if suffix not in {".md", ".txt", ".tex", ".xml", ".tsv", ".csv"}:
                continue
            body = path.read_text(encoding="utf-8-sig")
            check_text((body,), path)
            if suffix == ".md":
                rows, visible, fence = sections(body, warn)
                if fence:
                    fail("markdown_fence", "Unclosed Markdown fence", path=str(path))
                for matches in LINK.findall(visible):
                    artifact(next(m for m in matches if m), path.parent)
                if path == chosen or rows and not draft and not args.translation and not chosen.is_file():
                    draft = rows
        except (OSError, ValueError) as exc:
            fail("output_invalid", str(exc), path=str(path))
    if isinstance(outline.get("units"), list) and same(outline.get("case_id"), cid):
        try:
            report["coverage"] = quality(outline, draft, glossary, result, warn)
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            warn("outline_invalid", str(exc))
    report["status"] = "error" if report["errors"] else "success"
    work.mkdir(parents=True, exist_ok=True)
    atomic_json(work / "verify_report.json", report)
    return int(bool(report["errors"]))
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mounted, local = Path("/input/case.json"), Path("case.json")
    default_case = local if local.is_file() and not mounted.is_file() else mounted
    parser.add_argument("--case-json", type=Path, default=default_case)
    parser.add_argument("--standalone", dest="case_json", action="store_const", const=None)
    for key, default in (("work-dir", Path("/app/work")), ("output-dir", Path("/app/output")), ("translation", None)):
        parser.add_argument("--" + key, type=Path, default=default)
    sys.exit(verify(parser.parse_args()))
