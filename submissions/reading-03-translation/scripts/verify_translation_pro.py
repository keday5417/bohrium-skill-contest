#!/usr/bin/env python3
"""Check saved translation artifacts and report anchored review signals."""
import argparse
from collections import Counter, defaultdict
import json
import math
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import unquote, urlsplit

INPUT, WORK, OUTPUT = map(Path, ("/input", "/app/work", "/app/output"))
INDEX, READING = "source_outline.json", "clean_source_units.md"
SUSPECT_GLYPH = re.compile(r"[\x00\ufffd\ud800-\udfff\ue000-\uf8ff\U000f0000-\U000ffffd"
                           r"\U00100000-\U0010fffd]|\(cid:\s*\d+\)", re.I)
FENCE = re.compile(r"^ {0,3}(\x60{3,}|~{3,})(.*)$")
RUNTIME = {"status", "sources", "uncertainty", "change_records"}
FIELD_TYPES = set("object array string integer number boolean null".split())
SCHEMAS = {"schema", "json_schema", "result_schema"}
FIELD_MAPS = {"direct_fields", "fields", "output_fields"}
REQUIRED = {"required_fields", "required_keys", "required_top_level_keys", "required_top_level_fields"}
FILE_GROUPS = {"output_files", "output_artifacts", "required_artifacts", "deliverables", "required_files",
               "deliverable_files", "expected_files", "outputs", "artifacts", "files"}
FILE_KEY = re.compile(r"(?:output|result|translation|bilingual(?:_translation)?|glossary|alignment|report|"
                      r"artifact|preview|editable|manuscript)_(?:path|file|filename)$")
PATH_KEYS = ("path", "file", "filename", "relative_path", "uri")
MANUSCRIPTS = ("translation_markdown", "bilingual_markdown", "translated_text", "translation")
TEXT_FILES = {".md", ".markdown", ".txt", ".tex", ".xml", ".tsv", ".csv"}
SCHEMA_WORDS = set("type properties required allOf items minItems additionalProperties enum const anyOf "
                   "oneOf $ref $id $schema title description examples format default".split())
META = FILE_GROUPS | set("translation_direction target_direction language_pair source_language target_language "
                         "source_lang target_lang 语向 源语言 目标语言".split())
PAGE = re.compile(r"(?<!\w)p\.\s*(\d+)(?:\s*[-–—]\s*(?:p\.\s*)?(\d+))?", re.I)
ANCHOR = re.compile(r"\[((?:p|l)\.\s*\d+(?:\s*[-–—]\s*(?:(?:p|l)\.\s*)?\d+)?)\s*\|\s*([^\]\n]+)\]"
                    r"(?:[ \t]*¶\s*(\d+))?", re.I)
UNIT = re.compile(r"\bS\d+-U\d+\b")
UNTRANSLATED = re.compile(r"⟦\s*(?:未译|untranslated)", re.I)
FORMULA = (r"\$\$[\s\S]+?\$\$|(?<!\\)\$(?!\s)[^\n$]+?\$|\\\([\s\S]+?\\\)|\\\[[\s\S]+?\\\]|"
           r"\\begin\{(?P<env>equation\*?|align\*?|gather\*?|multline\*?|displaymath)\}"
           r"[\s\S]+?\\end\{(?P=env)\}|\\(?:label|eqref|ref)\{[^{}]+\}")
LABEL = r"(?P<kind>(?<![A-Za-z0-9])(?:Fig(?:ure)?\.?|Table|Eq(?:uation)?\.?)|[图表式])\s*\(?(?P<label_id>[A-Z]?\d+(?:[.-]\d+)*[a-z]?)\)?"
NUM = r"[+−-]?(?:\d+(?:[,.]\d+)*|\.\d+)(?:[eE][+−-]?\d+)?"
QUANTITY = (r"(?:[≤≥≈<>±=]\s*)?(?<![A-Za-z0-9_/\\])" + NUM +
            r"(?:\s*[×x]\s*10(?:\^?\{?[−+-]?\d+\}?|[⁻⁰¹²³⁴⁵⁶⁷⁸⁹]+))?"
            r"(?:[ \u00a0\u202f]*(?:°\s?[CF]|[kmcnpμµu]?(?:m|g|s|L|Hz|Pa|W|V|A|J|mol)|"
            r"wt\.?\s?%|[%‰]|K|eV|min|rpm|bpm|h)(?:[²³]|[−^-]?\d)?(?![A-Za-z]))?")
TOKENS = re.compile(
    r"(?P<formula>" + FORMULA + r")|(?P<label>" + LABEL + r")"
    r"|(?P<citation>\\(?:cite[A-Za-z*]*|parencite|textcite)(?:\[[^\]\n]*\]){0,2}\{[^{}\n]+\}"
    r"|\[\s*\d+(?:\s*[,;–—-]\s*\d+)*\s*\](?!\())"
    r"|(?P<link>(?:https?://|10\.\d{4,9}/)[^\s<>\"{}\x60\]]+)|(?P<number>" + QUANTITY + r")", re.I)
CUES = {
    "negation": r"\b(?:not|no|never|neither|without|cannot)\b|n['’]t\b|并未|未能|未|没有|不|无",
    "restriction": r"\b(?:only|solely|exclusively|unless|except)\b|仅|只在|只有|除非|除外",
    "strength": r"\b(?:may|might|could|suggests?|possibly|likely|preliminary)\b|可能|或许|提示|初步|推测",
}


def parse_json(raw, number=None):
    def unique(pairs):
        value = {}
        for key, item in pairs:
            if key in value:
                raise ValueError(f"duplicate JSON key {key!r}")
            value[key] = item
        return value

    def finite(literal):
        value = float(literal)
        if not math.isfinite(value):
            raise ValueError(f"non-finite JSON number {literal}")
        return number(literal) if number else value

    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique, parse_constant=finite,
                      parse_float=finite, parse_int=number)


def atomic_text(path, body):
    if path.is_symlink() or path.exists() and (not path.is_file() or path.stat().st_nlink != 1):
        raise ValueError(f"Unsafe work file: {path}")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(body.encode("utf-8", "backslashreplace"))
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def json_text(value):
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def under(path, root):
    return Path(os.path.abspath(path)).is_relative_to(root) or path.resolve().is_relative_to(root.resolve())


def local_path(ref):
    if ref.startswith("file:") or "://" in ref:
        uri = urlsplit(ref)
        if uri.scheme != "file" or uri.netloc not in ("", "localhost") or uri.query or uri.fragment:
            raise ValueError("Expected local file URI")
        return unquote(uri.path)
    return ref


def fence_after(line, active):
    marked = FENCE.fullmatch(line)
    if marked:
        marks, suffix = marked.groups()
        if active and marks.startswith(active) and not suffix.strip():
            return None
        if not active and (marks[0] == "~" or "\x60" not in suffix):
            return marks
    return active


def markdown_view(text):
    fence, quote, visible = None, False, []
    for line in text.splitlines(keepends=True):
        before = fence
        plain = line.rstrip("\r\n")
        content = re.sub(r"^(?: {0,3}>[ \t]?)+", "", plain)
        if not before:
            quote = plain != content
        fence = fence_after(content if quote else plain, fence)
        visible.append(re.sub(r"[^\r\n]", " ", line) if before or fence else line)
    return "".join(visible), fence


def required_fields(spec):
    if isinstance(spec, list):
        for field in spec:
            if isinstance(field, str):
                yield field
            elif isinstance(field, dict) and field.get("required") is not False:
                yield from (field[k] for k in ("name", "field", "key") if isinstance(field.get(k), str))
    elif isinstance(spec, dict):
        for key, value in spec.items():
            if key in SCHEMAS | REQUIRED | {"required"}:
                yield from required_fields(value)
            elif key == "allOf" and isinstance(value, list):
                for part in value:
                    yield from required_fields(part)
            elif key in FIELD_MAPS:
                if isinstance(value, dict):
                    yield from (k for k, v in value.items() if not isinstance(v, dict) or v.get("required") is not False)
                else:
                    yield from required_fields(value)
            elif key not in META and (key not in SCHEMA_WORDS or key in {"title", "format"} and
                    (isinstance(value, dict) or isinstance(value, str) and value in FIELD_TYPES)):
                if not isinstance(value, dict) or value.get("required") is not False:
                    yield key


def file_values(value, prescribed=False):
    if isinstance(value, str) and value.strip():
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from file_values(item, prescribed)
    elif isinstance(value, dict) and not (prescribed and value.get("required") is False):
        key = next((k for k in (*PATH_KEYS, "const") if k in value), None)
        entries = [value[key]] if key else [v for k, v in value.items() if k not in SCHEMA_WORDS and
                                             (isinstance(v, (dict, list)) or isinstance(v, str) and "." in v)]
        yield from file_values(entries, prescribed)


def declared_files(value, prescribed=False):
    if not isinstance(value, dict):
        return
    for key, child in value.items():
        if key in FILE_GROUPS or FILE_KEY.fullmatch(key):
            if prescribed and isinstance(child, str) and child in FIELD_TYPES:
                continue
            yield from file_values(child, prescribed)
        elif prescribed and key in SCHEMAS | FIELD_MAPS | {"properties", "allOf"}:
            for clause in child if isinstance(child, list) else [child]:
                yield from declared_files(clause, True)


def protected(text):
    tokens = Counter()
    for match in TOKENS.finditer(text):
        kind, token = match.lastgroup, match[0]
        if kind == "label":
            name = match["kind"].rstrip(".").lower()
            aliases = {"figure": "fig", "图": "fig", "表": "table", "equation": "eq", "式": "eq"}
            token = aliases.get(name, name) + match["label_id"].lower()
        elif kind == "link":
            token = token.rstrip(".,;:。；，")
            while token.endswith(")") and token.count(")") > token.count("("):
                token = token[:-1]
        elif kind in {"number", "citation"}:
            token = re.sub(r"\s+", "", token).replace("−", "-").replace("µ", "μ")
        tokens[kind, token] += 1
    return tokens


def has_term(text, term):
    if not isinstance(term, str) or not term.strip():
        return False
    pattern = r"\s+".join(map(re.escape, term.split()))
    if term.isascii():
        pattern = r"(?<![A-Za-z0-9_])" + pattern + r"(?![A-Za-z0-9_])"
    return bool(re.search(pattern, text, re.I))


def unit_pairs(drafts, result, slots):
    aligned = result.get("alignment")
    for row in aligned if isinstance(aligned, list) else []:
        if isinstance(row, dict) and all(isinstance(row.get(k), str) for k in ("unit_id", "translation")):
            yield row["unit_id"], row["translation"]
    for visible in drafts:
        blocks = re.split(ANCHOR, visible)
        for label, section, para, text in zip(blocks[1::4], blocks[2::4], blocks[3::4], blocks[4::4]):
            key = label.replace(" ", "").replace("–", "-").replace("—", "-").lower()
            ids = slots.get((key, section.strip().casefold(), int(para or 0)), [])
            translated = re.sub(r"(?m)^\s*(?:>|#{1,6}\s)[^\n]*", "", text).strip()
            if len(ids) == 1 and translated:
                yield ids[0], translated


def quality(outline, work, result, drafts, glossary, warn):
    expected, slots, pages = {}, defaultdict(list), set()
    for unit in outline["units"]:
        uid, loc = unit["unit_id"], unit["anchor"]
        if loc.get("kind") in {"heading", "folio"}:
            continue
        expected[uid] = unit
        label = f"p.{loc['page']}" if "page" in loc else f"l.{loc.get('line_start')}-{loc.get('line_end')}"
        section = loc.get("section", "").casefold()
        slots[label, section, 0].append(uid)
        if loc.get("paragraph"):
            slots[label, section, loc["paragraph"]].append(uid)
    maximum = max((s.get("total_pages", 0) for s in outline.get("sources", [])), default=0)
    for text in drafts:
        if UNTRANSLATED.search(text):
            warn("untranslated", "Review the marked gap in the draft")
        for match in ANCHOR.finditer(text):
            if page := PAGE.fullmatch(match[1]):
                lo, hi = int(page[1]), int(page[2] or page[1])
                if hi < lo or maximum and not 1 <= lo <= hi <= maximum:
                    warn("page_review", f"Check physical page range {match[1]}")
                elif hi - lo <= 2000:
                    pages.update(range(lo, hi + 1))
    missing = {u["anchor"]["page"] for u in expected.values() if "page" in u["anchor"]} - pages
    if pages and missing:
        warn("coverage_review", f"Check indexed pages against requested scope: {sorted(missing)}")
    for item in outline.get("issues", []):
        warn("source_review", item.get("detail", ""), page=item.get("page"), source_id=item.get("source_id"))
    corpus = (work / READING).read_text(encoding="utf-8").split("\n") if (work / READING).is_file() else []
    seen = set()
    for uid, translation in unit_pairs(drafts, result, slots):
        if uid not in expected or UNTRANSLATED.search(translation):
            warn("alignment_review", "Check unresolved or unknown anchor", unit_id=uid)
            continue
        if uid in seen:
            continue
        seen.add(uid)
        unit = expected[uid]
        start, stop = unit.get("work_lines", (1, 0))
        body = unit.get("source_text") or "\n".join(corpus[start - 1:stop])
        if not body:
            continue
        for (kind, token), count in (protected(body) - protected(translation)).items():
            warn("protected_token_review", f"{kind} {token} × {count}", unit_id=uid)
        for entry in glossary:
            if isinstance(entry, dict) and entry.get("target_term"):
                src, target = entry.get("source_term"), entry["target_term"]
                variants = entry.get("source_variants")
                terms = [src] + (variants if isinstance(variants, list) else [])
                if any(has_term(body, term) for term in terms) and not has_term(translation, target):
                    warn("term_review", f"{src} → {target}", unit_id=uid)
        for key, cue in CUES.items():
            if bool(re.search(cue, body, re.I)) != bool(re.search(cue, translation, re.I)):
                warn("qualifier_review", key, unit_id=uid)
    return dict(indexed_units=len(expected), aligned_units=len(seen), anchored_pages=sorted(pages))


def verify(args):
    output, work = args.output_dir.resolve(), args.work_dir.resolve()
    if any(under(args.work_dir, root) for root in (output, INPUT, OUTPUT)):
        raise ValueError("Use a work directory outside inputs and final output")
    report = dict(errors=[], warnings=[], coverage=None)

    def sink(level):
        def emit(code, detail, **loc):
            report[level].append(dict(code=code, detail=detail, **loc))
        return emit

    fail, warn = sink("errors"), sink("warnings")

    def check(text, name):
        if "\ufffd" in text:
            fail("replacement_character", "Decoded output contains U+FFFD", path=str(name))
        elif SUSPECT_GLYPH.search(text):
            warn("glyph_review", "Review private-use, CID or control glyphs", path=str(name))

    def load(path, signal, final=False, mapping=True):
        try:
            value = parse_json(path.read_bytes())
            if final:
                check(json_text(value), path)
            if mapping and not isinstance(value, dict):
                raise ValueError("Expected a JSON object")
            return value
        except (OSError, ValueError, RecursionError) as exc:
            signal("json_invalid", str(exc), path=str(path))
            return {}

    def artifact(ref):
        if ref.startswith(("#", "http://", "https://", "doi:", "mailto:")):
            return None
        try:
            path = (output / local_path(ref)).resolve()
            if path.is_relative_to(output) and path.is_file():
                return path
        except (OSError, RuntimeError, ValueError) as exc:
            fail("artifact_missing", str(exc), path=ref)
            return None
        fail("artifact_missing", "Expected a file inside the output directory", path=ref)
        return None

    final = artifact("result.json")
    result = load(final, fail, final=True) if final else {}
    outline_path = work / INDEX
    outline = load(outline_path, warn if args.case_json else fail) if outline_path.is_file() else {}
    case = load(args.case_json, fail) if args.case_json else outline
    cid, actual = case.get("case_id"), result.get("case_id")
    if type(cid) not in (str, int) or not str(cid).strip() or type(cid) is not type(actual) or cid != actual:
        fail("case_id", "Missing or mismatched case_id")
    for key in sorted(RUNTIME - result.keys()):
        fail("runtime_field", "Missing Harbor result field", path=f"$.{key}")
    spec = case.get("output_contract", {})
    for key in sorted(set(required_fields(spec)) - result.keys()):
        fail("contract_required", "Missing required field", path=f"$.{key}")
    output_declarations = {k: v for k, v in case.items() if k not in {"files", "artifacts"}}
    refs = set(declared_files(result)) | set(declared_files(output_declarations, True)) | set(declared_files(spec, True))
    for ref in sorted(refs):
        artifact(ref)
    chosen = artifact(str(args.translation)) if args.translation else None
    drafts, glossary = [], result.get("glossary", [])

    def draft(body, name):
        visible, fence = markdown_view(body)
        if fence:
            fail("markdown_fence", "Unclosed Markdown fence", path=str(name))
        drafts.append(visible)

    for key in MANUSCRIPTS:
        if isinstance(body := result.get(key), str):
            draft(body, f"$.{key}")
    for path in sorted(output.rglob("*")):
        suffix = path.suffix.lower()
        if suffix not in TEXT_FILES | {".json"} or not path.is_file() or not path.resolve().is_relative_to(output):
            continue
        if path.resolve() == final:
            continue
        if suffix == ".json":
            value = load(path, fail, final=True, mapping=False)
            if path.name == "glossary.json":
                glossary = value
            continue
        try:
            body = path.read_text(encoding="utf-8-sig")
            check(body, path)
            if suffix in {".md", ".markdown"} or path == chosen:
                draft(body, path)
        except (OSError, ValueError) as exc:
            fail("output_invalid", str(exc), path=str(path))
    if outline.get("case_id") == cid and isinstance(outline.get("units"), list):
        if isinstance(glossary, dict):
            glossary = glossary.get("entries")
        try:
            report["coverage"] = quality(outline, work, result, drafts, glossary if isinstance(glossary, list) else [], warn)
        except (OSError, AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
            warn("outline_review", str(exc))
    report["status"] = "error" if report["errors"] else "success"
    work.mkdir(parents=True, exist_ok=True)
    atomic_text(work / "verify_report.json", json_text(report))
    print(f"{report['status']}: {len(report['errors'])} errors, {len(report['warnings'])} warnings")
    return int(bool(report["errors"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mounted = INPUT / "case.json"
    local = Path("case.json")
    parser.add_argument("--case-json", type=Path, default=local if not mounted.is_file() and local.is_file() else mounted)
    parser.add_argument("--standalone", dest="case_json", action="store_const", const=None)
    parser.add_argument("--work-dir", type=Path, default=WORK)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT)
    parser.add_argument("--translation", type=Path)
    try:
        return verify(parser.parse_args())
    except (OSError, RuntimeError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
