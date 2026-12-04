#!/usr/bin/env python3
"""Index actual manuscript sources and read bounded slices without editing inputs."""
from __future__ import annotations

import argparse
from bisect import bisect_left
from collections import Counter
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

INDEX = "manuscript_index.json"
UNITS = "manuscript_units.md"
CLOCK = ".polish-clock"
HARBOR_OUT = Path("/app/output")
FORMATS = {".txt", ".md", ".markdown", ".tex", ".json", ".pdf", ".docx"}
TARGET_ROLES = set("manuscript manuscripts manuscript_text manuscript_path draft drafts draft_text draft_path target original_text".split())
TEXT_KEYS = TARGET_ROLES | set("text body content markdown latex abstract introduction methods results discussion conclusion paragraphs sentences sections chapters".split())
REFERENCE_ROLES = {"reference", "source", "evidence", "glossary", "style", "background", "attachment"}
PATH_KEYS = ("path", "file_path", "relative_path", "local_path", "mount_path", "file", "filename", "output_path", "artifact_path")
ARTIFACT_KEYS = {"artifacts", "output_artifacts", "required_artifacts", "deliverables", "files"}
SCHEMA_WRAPPERS = ("schema", "json_schema", "result_schema")
FIELD_GROUPS = ("fields", "output_fields", "direct_fields", "required_fields", "required_keys")
TYPES = {"object", "array", "string", "integer", "number", "boolean", "null"}
SCHEMA_KEYS = set("type properties required items const enum minItems maxItems minLength maxLength minProperties "
                  "maxProperties additionalProperties patternProperties pattern uniqueItems minimum maximum "
                  "exclusiveMinimum exclusiveMaximum allOf anyOf oneOf not if then else $ref $defs definitions".split())
CONTRACT_META = {"format", "result_path", "output_path", "filename", "file", "artifact_types", "schema_version",
                 "description", "instructions", "constraints", "notes", "$schema", "$id", "$comment", "title",
                 "examples", "default", "readOnly", "writeOnly", "deprecated"}

CITATION = re.compile(
    r"\\(?:[A-Za-z]*cite[A-Za-z]*|nocite)\*?\s*(?:\[[^\]\n]*\]\s*){0,2}\{[^{}\n]+\}"
    r"|\[\s*\d+[a-z]?(?:\s*[,;，；–-]\s*\d+[a-z]?)*\s*\](?!\()"
    r"|\[(?:\^[^\]\n]+|[^\]\n]*@[\w.:/-]+[^\]\n]*)\]"
    r"|\((?:[A-Z][\w’'-]+(?:\s+et al\.)?(?:\s+(?:&|and)\s+[A-Z][\w’'-]+)?[,]?\s+"
    r"(?:18|19|20)\d{2}[a-z]?(?:\s*[;,]\s*)?)+\)"
    r"|\b[A-Z][\w’'-]+(?:\s+et al\.)?\s+\((?:18|19|20)\d{2}[a-z]?\)"
)
LABEL = r"[A-Z]?\d+(?:[.-]\d+)*(?:\([a-z]\)|[a-z](?![A-Za-z]))?"
REFERENCE = re.compile(
    r"\\(?:[A-Za-z]*ref|label)\*?\s*\{[^{}\n]+\}"
    r"|(?<![A-Za-z])(?P<kind>figures?|figs?\.?|tables?\.?|equations?|eqs?\.?|sections?|secs?\.?|公式|图|表|式)"
    r"\s*(?P<label>" + LABEL + r"|\(" + LABEL + r"\))"
    r"(?:\s*(?:[,，、–—-]|and\b|to\b|和|至)\s*" + LABEL + r")*", re.I
)
FORMULA = re.compile(
    r"(?<!\\)\$\$[\s\S]+?(?<!\\)\$\$|(?<![\\$])\$(?![\s$])(?:\\.|[^$\n\\])+?(?<!\s)\$(?!\$)"
    r"|\\\([\s\S]+?\\\)|\\\[[\s\S]+?\\\]"
    r"|\\begin\s*\{((?:equation|align|alignat|gather|multline|flalign|math|displaymath)\*?)\}"
    r"[\s\S]*?\\end\s*\{\1\}"
)
NUMBER = r"[+\-−]?(?:(?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:[.．]\d+)?|[.．]\d+)(?:[eE][+\-−]?\d+)?"
UNIT_NAMES = {
    "second": "s", "minute": "min", "hour": "h", "day": "d", "week": "wk", "gram": "g",
    "milligram": "mg", "microgram": "µg", "kilogram": "kg",
    "meter": "m", "metre": "m", "kilometer": "km", "kilometre": "km",
    "centimeter": "cm", "centimetre": "cm", "millimeter": "mm", "millimetre": "mm",
    "liter": "L", "litre": "L", "milliliter": "mL", "millilitre": "mL",
    "percent": "%", "percentage point": "percentage point",
    "sample": "sample", "participant": "participant", "group": "group", "trial": "trial",
    "replicate": "replicate", "subject": "subject", "specimen": "specimen", "run": "run",
}
UNIT_WORD = r"(?i:" + "|".join(re.escape(name) for name in sorted(UNIT_NAMES, key=len, reverse=True)) + r")s?"
UNIT_SYMBOL = (
    r"[YZEPTGMkhdcmunpfazyµμ]?(?:mol|Pa|Hz|Bq|Gy|Sv|L|l|W|J|V|N|T|A|F|Ω|m|g|s)"
    r"|mM|µM|μM|M|min|hr|h|d|wk|rpm|ppm|ppb|kDa|eV|mmHg|°[ \t]*[CFK]|℃|℉|K|%|％|‰|fold"
    r"|摄氏度|小时|分钟|毫秒|秒|公斤|千克|毫克|微克|克|毫米|厘米|微米|纳米|米|万|亿|组|例|名|次|倍"
)
UNIT_POWER = r"(?:" + UNIT_WORD + "|" + UNIT_SYMBOL + r")(?:\^\{?[+\-−]?\d+\}?|[+\-−]\d+|[⁻⁺]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)?"
UNIT_PHRASE = UNIT_POWER + r"(?:[ \t]*(?:[/·⋅])[ \t]*" + UNIT_POWER + r"|[ \t]+" + UNIT_POWER + r")*"
UNIT_TAIL = r"(?:[ \t~]*(?P<unit>" + UNIT_PHRASE + r")(?![A-Za-z0-9]))?"
QUANTITY = re.compile(r"(?:(?P<op><=|>=|[<>=≤≥≈±])[ \t]*|(?<![A-Za-z0-9_.．]))"
                      r"(?P<number>" + NUMBER + r")(?!\d)" + UNIT_TAIL)
SI_QUANTITY = re.compile(r"\\(?:SI|qty)\*?(?:\[[^\]\n]*\])?\{(" + NUMBER + r")\}\{([^{}]+)\}")
IDENTIFIER = re.compile(r"(?<![A-Za-z0-9_])(?:[A-Za-z][A-Za-z-]*[0-9₀-₉]+)+(?:[.．][0-9]+|[A-Za-z]+)?(?![A-Za-z0-9_])")
ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
WORD_VALUES = {name: number for number, name in enumerate(ONES)}
WORD_VALUES.update({name: 10 * number for number, name in enumerate(TENS, 2)})
WORD_NUMBER = (r"(?:" + "|".join(TENS) + r")(?:[- ](?:" + "|".join(ONES[1:10]) + r"))?"
               r"|" + "|".join(ONES))
SPELLED_QUANTITY = re.compile(r"(?<![\w-])(?P<word>(?i:" + WORD_NUMBER + r"))[ \t]+"
                              r"(?P<unit>" + UNIT_PHRASE + r")(?![A-Za-z0-9])")
CUES = {key: re.compile(pattern, re.I) for key, pattern in {
    "hedge": r"\b(?:may|might|could|possibly|potentially|suggest(?:s|ed)?|appear(?:s|ed)?|seem(?:s|ed)?|is consistent with)\b|可能|或许|似乎|提示|初步",
    "assertion": r"\b(?:prove[sd]?|demonstrat(?:e[sd]?|ing)|establish(?:es|ed)?|confirm(?:s|ed)?|certainly)\b|证实|证明|必然|明确表明",
    "scope": r"\b(?:only|all|each|every|always|generally|at least|at most|likely|typically|approximately|about|under|unless|if|most)\b|仅|所有|每个|通常|至少|至多|大约|约|除非|若",
    "causality": r"\b(?:caus(?:e[sd]?|al(?:ity)?)|lead(?:s)? to|result(?:s|ed)? in|because|associat(?:e[sd]?|ion)|correlat(?:e[sd]?|ion))\b|导致|造成|源于|引起|相关|关联",
    "significance": r"\b(?:non[-‐‑ ]?significan(?:t(?:ly)?|ce)|insignificant|significan(?:t(?:ly)?|ce)|statistically)\b|显著|统计学意义",
    "negation": r"\b(?:not|no|never|neither|nor|without|lack(?:s|ed|ing)?|cannot|\w+n['’]t)\b|并非|未必|没有|尚未|未见|不能|未|无|不",
}.items()}
STYLE = {key: re.compile(pattern, re.I) for key, pattern in {
    "META_DISCOURSE": r"\b(?:as requested|here (?:is|are) (?:the|your) (?:polished|revised)|as an AI)\b|以下是(?:润色|修改)|已按要求",
    "GENRE_REVIEW": r"\b(?:groundbreaking|revolutionary|unprecedented)\b|颠覆性|史无前例|世界领先",
}.items()}

FENCE = re.compile(r"^ {0,3}(?:>[ \t]? {0,3})*(?:(?:[-+*]|\d+[.)])[ \t]+)?(?P<mark>`{3,}|~{3,})(?P<tail>.*)$")
TEX_LITERAL = re.compile(r"\\begin\s*\{(verbatim\*?|Verbatim|lstlisting|minted)\}[\s\S]*?\\end\s*\{\1\}"
                         r"|\\verb\*?([^A-Za-z\s])[^\n]*?\2|\\[\\%]|%[^\r\n]*")
INLINE_CODE = re.compile(r"(?<!`)(`+)(?!`)[^\n]*?(?<!`)\1(?!`)")
ABBR_DOT = re.compile(r"\b(?:e\.g|i\.e|et al|vs|etc|cf|Dr|Mr|Ms|Prof|No|Vol|pp|Fig|Figs|Eq|Eqs|Sec)\.", re.I)
URL = re.compile(r"https?://[^\s<>\])]*[\w/#&=%-]")
ENDING = re.compile(r'[。！？｡]+[”’」』）】]*|[.!?]+["”’\x27)\]]*(?=\s|$|[\u3400-\u9fff])')
HEAD = re.compile(r"^ {0,3}#{1,6}[ \t]+(.+?)[ \t]*#*[ \t]*$"
                  r"|^\s*\\(?:chapter|(?:sub){0,2}section)\*?(?:\[[^\]]*\])?\{([^{}]+)\}\s*$")
PLAIN_HEAD = re.compile(r"(?:\d+(?:\.\d+)*[.、]?\s+)?(?:abstract|introduction|methods(?: and materials)?|"
                        r"materials and methods|results|discussion|conclusions?|limitations|摘要|引言|方法|结果|讨论|结论)", re.I)
LIST_OR_ROW = re.compile(r"^ {0,3}(?:[-+*]|\d+[.)])[ \t]+|^[ \t]*\|")
ROW_DIVIDER = re.compile(r"[ \t|:-]+")
ACRONYM = re.compile(r"(?<![A-Za-z0-9-])[A-Z][A-Z0-9-]{1,11}(?![A-Za-z0-9-])")
LONG_FORM = re.compile(r"([\u3400-\u9fff]{2,16}|[A-Za-z][A-Za-z-]*(?: +[A-Za-z][A-Za-z-]*){1,10})"
                       r"\s*[（(]([A-Z][A-Z0-9-]{1,11})[)）]")
WORD = re.compile(r"[A-Za-z][A-Za-z-]{3,}")
STOP = set("about after also among been between does from have however more only same such than that their "
           "these they this those used were what when where which while will with would figure table".split())


def read_json(data):
    def pairs(entries):
        result = {}
        for key, value in entries:
            if key in result:
                raise ValueError(f"duplicate JSON key {key!r}")
            result[key] = value
        return result

    def finite(token):
        value = float(token)
        if not math.isfinite(value):
            raise ValueError("non-finite JSON number")
        return value

    if isinstance(data, bytes):
        data = data.decode("utf-8-sig")
    value = json.loads(data, object_pairs_hook=pairs, parse_float=finite, parse_constant=finite)
    json.dumps(value, ensure_ascii=False).encode("utf-8")
    return value


def json_equal(left, right):
    if type(left) in (int, float) and type(right) in (int, float):
        return left == right
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(json_equal(left[key], right[key]) for key in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(json_equal(a, b) for a, b in zip(left, right))
    return left == right


def schema_declaration(value):
    return (isinstance(value, str) and value in TYPES
            or isinstance(value, dict) and any(key in value for key in SCHEMA_KEYS)
            and not any(key in value for key in PATH_KEYS + ("field",)))


def field_schema(spec):
    if isinstance(spec, str):
        return {"type": spec} if spec in TYPES else {}
    if not isinstance(spec, dict):
        return spec if type(spec) is bool else {}
    if "schema" in spec:
        return spec["schema"]
    return {key: value for key, value in spec.items()
            if key not in {"name", "field", "key"} and not (key == "required" and type(value) is bool)}


def field_group(value):
    if isinstance(value, dict):
        return value
    if not isinstance(value, list):
        raise ValueError("field declarations must be an object or an array")
    fields = {}
    for row in value:
        name = row if isinstance(row, str) else next(
            (row[key] for key in ("name", "field", "key") if isinstance(row, dict) and key in row), None)
        if not isinstance(name, str) or not name.strip() or name in fields:
            raise ValueError("invalid or duplicate field declaration")
        fields[name] = row if isinstance(row, dict) else {}
    return fields


def contract_schemas(contract):
    """Normalize field lists and common JSON Schema envelopes for both CLIs."""
    if isinstance(contract, list):
        contract = {"direct_fields": contract}
    if not isinstance(contract, dict):
        raise ValueError("output_contract must be an object or field list")
    schemas = [contract[key] for key in SCHEMA_WRAPPERS if key in contract]
    attrs = {key: value for key, value in contract.items() if key in SCHEMA_KEYS}
    fields = {key: value for key, value in contract.items()
              if key not in SCHEMA_KEYS | CONTRACT_META | ARTIFACT_KEYS | set(SCHEMA_WRAPPERS + FIELD_GROUPS)
              or key in ARTIFACT_KEYS and schema_declaration(value)}
    required = []
    for key in FIELD_GROUPS:
        if key in contract:
            group = field_group(contract[key])
            fields.update(group)
            if key in {"required_fields", "required_keys"}:
                required.extend(group)
    if fields:
        attrs["properties"] = {**{name: field_schema(spec) for name, spec in fields.items()},
                               **attrs.get("properties", {})}
        if "required" not in attrs:
            attrs["required"] = [name for name, spec in fields.items()
                                 if not isinstance(spec, dict) or spec.get("required") is not False]
    if required:
        attrs["required"] = list(dict.fromkeys([*attrs.get("required", []), *required]))
    return [*schemas, *([attrs] if attrs else [])]


def read_only_input(path):
    return path.absolute().is_relative_to(Path("/input")) or path.resolve().is_relative_to(Path("/input").resolve())


def preflight_source(path):
    final_json = HARBOR_OUT / "result.json"
    if path.absolute() == final_json or path.resolve() == final_json.resolve():
        raise ValueError("use original material or a staged result for analysis and audit")
    return path


def workspace(path):
    path = Path(path)
    resolved = path.resolve()
    if (read_only_input(path) or path.absolute().is_relative_to(HARBOR_OUT)
            or resolved.is_relative_to(HARBOR_OUT.resolve())):
        raise ValueError("work directory must be separate from the Harbor inputs and final output")
    return resolved


def work_file(work, path, inputs=()):
    path = Path(path)
    resolved = path.resolve()
    if path.is_symlink() or not resolved.is_relative_to(work) or resolved.name.casefold() == "result.json":
        raise ValueError(f"unsafe work file: {path}")
    if any(resolved == Path(item).resolve() for item in inputs if item is not None):
        raise ValueError(f"work file would replace an input: {path}")
    return resolved


def atomic_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".polish-", delete=False,
                                     mode="w", encoding="utf-8", newline="\n") as handle:
        pending = Path(handle.name)
        try:
            handle.write(text)
            handle.close()
            os.replace(pending, path)
        finally:
            pending.unlink(missing_ok=True)


def write_json(path, value):
    atomic_text(path, json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n")


def fingerprint(raw):
    return {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def fingerprint_json(value):
    canonical = json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return fingerprint(canonical.encode("utf-8"))


def timing(work, inputs=()):
    mark = work_file(work, work / CLOCK, inputs)
    work.mkdir(parents=True, exist_ok=True)
    try:
        mark.touch(exist_ok=False)
    except FileExistsError:
        pass
    started = mark.stat().st_mtime
    elapsed = max(0, int(time.time() - started))
    gates = (150, 660, 780, 840, 900)
    stages = ("save_first_partial", "edit_and_deliver", "stop_expansion", "errors_only", "finalize_now", "budget_elapsed")
    return {"elapsed_s": elapsed, "stage": stages[sum(elapsed >= gate for gate in gates)],
            "gates_s": list(gates), "remaining_s": max(0, 900 - elapsed),
            "request_limit": 64, "tokens_per_response": 16384}


def erase(text):
    return re.sub(r"[^\r\n]", " ", text)


def markdown_body(text):
    """Preserve character offsets while masking fenced blocks."""
    lines, fence = [], None
    for number, line in enumerate(text.splitlines(keepends=True), 1):
        match = FENCE.fullmatch(line.rstrip("\r\n"))
        if fence:
            lines.append(erase(line))
            if match and match["mark"][0] == fence[0] and len(match["mark"]) >= fence[1] and not match["tail"].strip():
                fence = None
        elif match and (match["mark"][0] == "~" or "`" not in match["tail"]):
            fence = (match["mark"][0], len(match["mark"]), number)
            lines.append(erase(line))
        else:
            lines.append(line)
    return "".join(lines), fence[2] if fence else None


def tex_body(text):
    return TEX_LITERAL.sub(lambda match: match[0] if match[0] in (r"\%", r"\\") else erase(match[0]), text)


UNIT_TOKEN = re.compile(r"(?<![A-Za-z])" + UNIT_WORD + r"(?![A-Za-z])")


def normalized_unit(unit):
    def replace(match):
        word = match[0].casefold()
        return UNIT_NAMES.get(word) or UNIT_NAMES.get(word.removesuffix("s")) or match[0]

    unit = UNIT_TOKEN.sub(replace, unit)
    unit = unit.translate(str.maketrans({"μ": "µ", "％": "%", "℃": "°C", "℉": "°F", "⋅": "·"}))
    unit = re.sub(r"°\s+", "°", unit)
    unit = re.sub(r"\s*([/·])\s*", r"\1", unit)
    return " ".join(unit.split())


def quantity(number, unit, operator=""):
    value = number.translate(str.maketrans({"−": "-", "．": ".", "，": ",", "≤": "<=", "≥": ">="}))
    value = re.sub(r"^([+-]?)\.", r"\g<1>0.", value.replace(",", "").lower())
    mantissa, marker, exponent = value.partition("e")
    return {"number": number, "unit": unit, "value": value, "normalized_unit": normalized_unit(unit),
            "operator": {"≤": "<=", "≥": ">="}.get(operator, operator),
            "decimal_places": len(mantissa.partition(".")[2]), "exponent": exponent if marker else None}


def spelled_value(word):
    parts = word.casefold().replace("-", " ").split()
    return str(sum(WORD_VALUES[part] for part in parts))


def locks(text):
    result = {"citations": CITATION.findall(text), "references": [], "formulas": [],
              "identifiers": [], "quantities": []}
    for match in REFERENCE.finditer(text):
        kind = match["kind"]
        if kind:
            kind = kind.casefold().rstrip(".")
            category = {"图": "fig", "表": "table", "式": "eq", "公式": "eq"}.get(kind)
            category = category or next((prefix for prefix in ("fig", "table", "eq", "sec") if kind.startswith(prefix)), kind)
            label = re.sub(r"\s+", "", text[match.start("label"):match.end()]).casefold()
            key = category + ":" + (label[1:-1] if label.startswith("(") and label.endswith(")") else label)
        else:
            key = re.sub(r"\s+", "", match[0])
        result["references"].append({"text": match[0], "key": key})
    result["formulas"] = [match[0] for match in FORMULA.finditer(text)]
    body = REFERENCE.sub(lambda m: erase(m[0]), CITATION.sub(lambda m: erase(m[0]), text))
    si = [(m.start(), quantity(m[1], m[2])) for m in SI_QUANTITY.finditer(body)]
    body = SI_QUANTITY.sub(lambda m: erase(m[0]), body)
    body = re.sub(r"\\(?:mathrm|textrm|text)\s*\{([^{}]*)\}", r"\1", body)
    body = re.sub(r"\\([%,;:!])", lambda m: "%" if m[1] == "%" else " ", body)
    # Mask measured values first so that scientific notation and attached units stay whole.
    numeric = list(QUANTITY.finditer(body))
    numeric += list(SPELLED_QUANTITY.finditer(QUANTITY.sub(lambda m: erase(m[0]), body)))
    result["quantities"] = [row for _, row in sorted(si + [
        (m.start(), quantity(m.groupdict().get("number") or spelled_value(m["word"]),
                             m["unit"] or "", m.groupdict().get("op") or "")) for m in numeric
    ], key=lambda item: item[0])]
    body = SPELLED_QUANTITY.sub(lambda m: erase(m[0]), QUANTITY.sub(lambda m: erase(m[0]), body))
    result["identifiers"] = [m[0].translate(str.maketrans("₀₁₂₃₄₅₆₇₈₉", "0123456789")) for m in IDENTIFIER.finditer(body)]
    prose = FORMULA.sub(lambda m: erase(m[0]), text)
    for name, pattern in CUES.items():
        result[name] = [{"cue": m[0], "offset": m.start(),
                         "context": prose[max(0, m.start() - 24):m.end() + 35].strip()}
                        for m in pattern.finditer(prose)]
    return result


def json_blocks(value, pointer=(), prose=False):
    if isinstance(value, str) and prose and value.strip():
        yield value, {"json_path": list(pointer)}
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from json_blocks(item, (*pointer, index), prose)
    elif isinstance(value, dict):
        named_section = bool(pointer and pointer[-1] in ("sections", "chapters"))
        for key, item in value.items():
            wanted = key.casefold() in TEXT_KEYS or named_section
            if wanted or isinstance(item, (dict, list)):
                yield from json_blocks(item, (*pointer, key), wanted)


def read_blocks(raw, kind):
    if kind == "pdf":
        if shutil.which("pdftotext"):
            process = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", "-", "-"], input=raw,
                                     capture_output=True, check=True, timeout=45)
            pages = process.stdout.decode("utf-8").removesuffix("\f").split("\f")
        else:
            import fitz
            with fitz.open(stream=raw, filetype="pdf") as document:
                pages = [page.get_text(sort=True) for page in document]
        yield from ((page, {"page": number}) for number, page in enumerate(pages, 1))
    elif kind == "docx":
        from io import BytesIO
        from docx import Document
        document = Document(BytesIO(raw))
        yield from ((p.text, {"docx_paragraph": number}) for number, p in enumerate(document.paragraphs, 1))
        for table_no, table in enumerate(document.tables, 1):
            for row_no, row in enumerate(table.rows, 1):
                for col_no, cell in enumerate(row.cells, 1):
                    yield cell.text, {"docx_cell": [table_no, row_no, col_no]}
    elif kind == "json":
        yield from json_blocks(read_json(raw), prose=True)
    else:
        yield raw.decode("utf-8-sig"), {}


def case_entries(value, root, pointer=(), role="unclassified"):
    """Locate declared inputs. Unclassified material remains a selection candidate."""
    if isinstance(value, dict):
        stated = str(value.get("role", value.get("kind", value.get("type", "")))).casefold()
        if stated in TARGET_ROLES:
            role = "manuscript"
        elif stated in REFERENCE_ROLES:
            role = stated
        for key in PATH_KEYS:
            if key in value and isinstance(value[key], str) and value[key].strip():
                yield root / value[key], None, (*pointer, key), role
                return
        for key, item in value.items():
            if key in {"output_contract", "task", "instructions", "constraints", "artifacts_out"}:
                continue
            nested = "manuscript" if key in TARGET_ROLES else key if key in REFERENCE_ROLES else role
            if isinstance(item, (dict, list)) or key in TEXT_KEYS | REFERENCE_ROLES | {"materials", "files", "inputs"}:
                yield from case_entries(item, root, (*pointer, key), nested)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from case_entries(item, root, (*pointer, index), role)
    elif isinstance(value, str) and value.strip():
        inline = bool(pointer and pointer[-1] in {"text", "body", "content", "draft_text", "manuscript_text", "original_text"})
        suffix = Path(value).suffix
        if not inline and "\n" not in value and (re.fullmatch(r"\.[A-Za-z][A-Za-z0-9]{0,9}", suffix)
                                                    or role != "manuscript" and "/" in value):
            yield root / value, None, pointer, role
        elif role == "manuscript":
            yield None, value, pointer, role


def sentence_spans(body):
    projected = ABBR_DOT.sub(lambda m: m[0].replace(".", "_"), body)
    for pattern in (FORMULA, CITATION, REFERENCE, URL, INLINE_CODE):
        projected = pattern.sub(lambda m: re.sub(r"\S", "_", m[0]), projected)
    start = 0
    for boundary in ENDING.finditer(projected):
        yield start, boundary.end()
        start = boundary.end()
    if start < len(body):
        yield start, len(body)


def regions(body, kind):
    """Yield headings and paragraph-like spans in source order."""
    lines = body.splitlines(keepends=True)
    offset, start, right, row = 0, None, 0, 0
    while row < len(lines):
        line = lines[row]
        title = HEAD.fullmatch(line.rstrip("\r\n"))
        setext = (kind in {"md", "markdown"} and line.strip() and row + 1 < len(lines)
                  and re.fullmatch(r" {0,3}(?:=+|-+)[ \t]*", lines[row + 1].rstrip("\r\n")))
        plain = kind == "txt" and PLAIN_HEAD.fullmatch(line.strip())
        standalone = LIST_OR_ROW.match(line) or re.match(r"\s*\\item(?:\s|\[)", line)
        if (title or setext or plain or standalone or not line.strip()) and start is not None:
            yield start, right, None
            start = None
        if title or setext or plain:
            yield offset, offset + len(line.rstrip("\r\n")), (title[1] or title[2]).strip() if title else line.strip()
            if setext and not title:
                row += 1
                offset += len(lines[row])
        elif line.strip() and not (standalone and ROW_DIVIDER.fullmatch(line.strip())):
            start = offset if start is None else start
            right = offset + len(line.rstrip("\r\n"))
            if line.lstrip().startswith("|"):
                yield start, right, None
                start = None
        offset += len(line)
        row += 1
    if start is not None:
        yield start, right, None


def walk_sentences(document):
    for paragraph in document["paragraphs"]:
        yield from paragraph["sentences"]


def leaf_section(origin):
    path = origin.get("json_path", [])
    for parent, child in zip(path, path[1:]):
        if parent in ("sections", "chapters") and isinstance(child, str):
            return child
    return next((key for key in reversed(path) if isinstance(key, str) and PLAIN_HEAD.fullmatch(key)), "")


def make_document(blocks, kind, source_id, ids, requested=(), diagnostics=None):
    doc = {"source_id": source_id, "sections": [], "paragraphs": [], "terms": [], "abbreviations": []}
    terms, acronyms, counts, corpus = {}, {}, Counter(), []
    wanted = set(requested or ())
    section, section_no = "", 0
    for text, origin in blocks:
        named_section = leaf_section(origin)
        if named_section and named_section != section:
            section, section_no = named_section, section_no + 1
        if diagnostics is not None and ("\ufffd" in text or not text.strip() and "page" in origin):
            diagnostics.append({"code": "SOURCE_TEXT_REVIEW", "source_id": source_id, **origin})
        body = tex_body(text) if kind == "tex" else markdown_body(text)[0]
        displayed = FORMULA.sub(lambda m: m[0].replace("\r", "_").replace("\n", "_"), body)
        breaks = [m.start() for m in re.finditer("\n", text)]
        for left, right, heading in regions(displayed, kind):
            line = bisect_left(breaks, left) + 1
            if heading is not None:
                section, section_no = heading, section_no + 1
                doc["sections"].append({"title": section, "section_no": section_no, "line": line, **origin})
                continue
            ids["paragraph"] += 1
            pid = f"P{ids['paragraph']:03d}"
            paragraph = {"paragraph_id": pid, "source_id": source_id, "section": section, "section_no": section_no,
                         "line": line, "start": left, "end": right, "text": text[left:right], **origin, "sentences": []}
            spans = [(0, right - left)] if body[left:right].lstrip().startswith("|") else sentence_spans(body[left:right])
            for a, b in spans:
                span = body[left + a:left + b]
                if not span.strip():
                    continue
                start = left + a + len(span) - len(span.lstrip())
                end = left + a + len(span.rstrip())
                ids["sentence"] += 1
                anchor = {"sentence_id": f"S{ids['sentence']:03d}", "source_id": source_id, "paragraph_id": pid,
                          "section": section, "section_no": section_no, "line": bisect_left(breaks, start) + 1, **origin}
                sentence = {**anchor, "start": start, "end": end, "text": text[start:end], "locks": locks(body[start:end])}
                paragraph["sentences"].append(sentence)
                if requested is None:
                    continue
                clean = FORMULA.sub(" ", CITATION.sub(" ", REFERENCE.sub(" ", body[start:end])))
                corpus.append((clean.casefold(), sentence["sentence_id"]))
                for match in WORD.finditer(clean):
                    name = match[0].casefold()
                    if name not in STOP:
                        counts[name] += 1
                        terms.setdefault(name, {"term": match[0], "first": sentence["sentence_id"]})
                for match in ACRONYM.finditer(clean):
                    acronyms.setdefault(match[0], {"short": match[0], "first": sentence["sentence_id"], "definitions": []})
                for match in LONG_FORM.finditer(clean):
                    words, short = match[1].split(), match[2]
                    while len(words) > 1 and "".join(word[0] for word in words).upper() != short:
                        words.pop(0)
                    if short in acronyms and (len(words) > 1 or re.search(r"[\u3400-\u9fff]", words[0])):
                        term = " ".join(words)
                        acronyms[short]["definitions"].append({"candidate": term, "at": sentence["sentence_id"]})
                        wanted.add(term)
            if paragraph["sentences"]:
                doc["paragraphs"].append(paragraph)
    for term in sorted(wanted, key=str.casefold):
        key = term.casefold()
        word = re.escape(key)
        if key.isascii():
            word = r"(?<![a-z0-9-])" + word + r"(?![a-z0-9-])"
        pattern = re.compile(word)
        hits = [anchor for prose, anchor in corpus if pattern.search(prose)]
        if hits:
            terms[key], counts[key] = {"term": term, "first": hits[0]}, len(hits)
    selected = {term.casefold() for term in wanted}
    doc["terms"] = [dict(row, count=counts[key]) for key, row in terms.items() if counts[key] > 1 or key in selected]
    doc["abbreviations"] = list(acronyms.values())
    return doc


def display_path(path, root):
    path = path.resolve()
    return path.relative_to(root).as_posix() if path.is_relative_to(root) else str(path)


def inventory(entries, root, arguments):
    rows = []
    for path, inline, pointer, role in entries:
        item = {"role": role, "case_json_path": list(pointer)}
        if path is None:
            item.update({"kind": "inline_text", "bytes": len(inline.encode("utf-8"))})
        else:
            item.update({"path": display_path(path, root), "kind": path.suffix.lstrip("."), "available": path.is_file()})
        rows.append(item)
    known = {item.get("path") for item in rows}
    for path in arguments:
        name = display_path(path, root)
        if name not in known:
            rows.append({"path": name, "role": "selected", "kind": path.suffix.lstrip("."), "available": path.is_file()})
            known.add(name)
    if root.is_dir():
        adjacent = sorted(path for path in root.iterdir() if path.suffix.lower() in FORMATS and path.is_file())
        for path in adjacent:
            name = display_path(path, root)
            if name not in known:
                rows.append({"path": name, "role": "adjacent_file", "kind": path.suffix.lstrip("."), "available": True})
    return rows


def contract_summary(contract):
    schemas = contract_schemas(contract)
    fields = set()
    required = set()
    for schema in schemas:
        if isinstance(schema, dict):
            fields.update(schema.get("properties", {}))
            required.update(schema.get("required", []))
    declarations = {key: value for key, value in contract.items()
                    if key in ARTIFACT_KEYS | {"artifact_types", "output_path", "result_path"}} if isinstance(contract, dict) else {}
    return {"fields": sorted(fields | required), "required": sorted(required), "artifact_declarations": declarations}


def build_index(args, case, case_file, task_file, entries, root, materials, work):
    index = {"version": 4, "case_id": case.get("case_id"), "output_contract": case.get("output_contract", {}),
             "sources": [], "documents": [], "diagnostics": [], "materials": materials}
    targets = [(path, None, (), "manuscript") for path in args.input]
    if not targets:
        targets = [row for row in entries if row[3] == "manuscript"]
    support = [(path, None, (), role) for path, role in
               [(case_file, "case"), (task_file, "task"), *((p, "reference") for p in args.reference)] if path]
    inputs = [row[0] or case_file for row in targets + support]
    index_path = work_file(work, work / INDEX, inputs)
    units_path = work_file(work, work / UNITS, inputs)
    seen, ids = set(), Counter()
    for path, inline, pointer, role in targets + support:
        path = (path or case_file).resolve()
        key = (path, pointer if inline is not None else (), role)
        if key in seen:
            continue
        seen.add(key)
        source_id = f"D{len(seen):03d}"
        name = display_path(path, root)
        kind = path.suffix.lower().lstrip(".") if inline is None else "txt"
        try:
            raw = inline.encode("utf-8") if inline is not None else preflight_source(path).read_bytes()
            index["sources"].append({"source_id": source_id, "path": name, "file": str(path), "format": kind,
                                     "role": role, **fingerprint(raw),
                                     **({"case_json_path": list(pointer), "inline": inline is not None} if pointer else {})})
            if role != "manuscript":
                continue
            if inline is None and path.suffix.lower() not in FORMATS:
                raise ValueError("unsupported manuscript format")
            blocks = [(inline, {"json_path": list(pointer)})] if inline is not None else read_blocks(raw, kind)
            doc = make_document(blocks, kind, source_id, ids, args.term, index["diagnostics"])
            if doc["paragraphs"]:
                index["documents"].append(doc)
            else:
                index["diagnostics"].append({"code": "NO_EDITABLE_TEXT", "source_id": source_id, "path": name})
        except (OSError, ValueError, ImportError, RuntimeError, subprocess.SubprocessError) as exc:
            index["diagnostics"].append({"code": "SOURCE_UNAVAILABLE", "source_id": source_id, "path": name,
                                         "reason": type(exc).__name__})
    if not index["documents"]:
        index["diagnostics"].append({"code": "NO_MANUSCRIPT_INDEX", "action": "Use --input to select the actual draft."})
    index["counts"] = {"sources": len(index["sources"]), "documents": len(index["documents"]),
                       "paragraphs": sum(len(doc["paragraphs"]) for doc in index["documents"]),
                       "sentences": sum(1 for doc in index["documents"] for _ in walk_sentences(doc)),
                       "diagnostics": len(index["diagnostics"])}
    atomic_text(units_path, "\n".join(render(index)) + "\n")
    write_json(index_path, index)
    return index


def render(index):
    yield "# Manuscript units"
    yield "\nRead the original before editing. Offsets are half-open character spans in the decoded block.\n"
    for source in index["sources"]:
        yield f"- {source['source_id']} · {source['role']} · {source['path']} · {source['sha256']}"
    for diagnostic in index["diagnostics"]:
        yield "- " + json.dumps(diagnostic, ensure_ascii=False)
    for doc in index["documents"]:
        yield f"\n## {doc['source_id']}\n"
        for row in doc["abbreviations"]:
            yield f"- Abbreviation candidate {row['short']} at {row['first']}"
        for row in sorted(doc["terms"], key=lambda item: -item["count"])[:30]:
            yield f"- Term candidate {row['term']} at {row['first']} ({row['count']} matches)"
        for paragraph in doc["paragraphs"]:
            yield f"\n### {paragraph['paragraph_id']} · {paragraph['section'] or '(source order)'}"
            for sentence in paragraph["sentences"]:
                anchor = {key: sentence[key] for key in ("line", "page", "json_path", "docx_paragraph", "docx_cell")
                          if key in sentence}
                yield f"\n**{sentence['sentence_id']}** {json.dumps(anchor, ensure_ascii=False)}\n"
                yield sentence["text"]


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def excerpt(text, budget):
    """Clip against encoded JSON bytes, including escapes and multibyte text."""
    if len(encode(text)) <= budget:
        return text
    low, high = 0, min(len(text), budget)
    while low < high:
        mid = (low + high + 1) // 2
        if len(encode(text[:mid])) <= budget:
            low = mid
        else:
            high = mid - 1
    return text[:low]


def range_bounds(value):
    if value is None:
        return 1, float("inf")
    match = re.fullmatch(r"[sS]?(\d+)(?:\s*[:-]\s*[sS]?(\d+))?", value)
    if not match:
        raise ValueError("--range expects S001:S012 or a single sentence ID")
    low, high = int(match[1]), int(match[2] or match[1])
    if low < 1 or high < low:
        raise ValueError("range bounds must be positive and ascending")
    return low, high


def slice_index(index, args, clock):
    low, high = range_bounds(args.range)
    query = re.compile(args.grep, re.I) if args.grep else None
    section = (args.section or "").casefold()
    rows = [row for doc in index["documents"] for row in walk_sentences(doc)
            if low <= int(row["sentence_id"][1:]) <= high and section in row["section"].casefold()
            and (query is None or query.search(row["text"]))]
    page = args.batch or 1
    start = (page - 1) * args.batch_size
    selected = rows[start:start + args.batch_size]
    if args.offset and len(selected) != 1:
        raise ValueError("--offset requires a slice containing one sentence")
    result = {"clock": clock, "matches": len(rows), "batch": page, "batch_size": args.batch_size,
              "next_batch": page + 1 if start + args.batch_size < len(rows) else None, "sentences": []}
    allowance = 9200 // max(1, len(selected))
    for row in selected:
        view = {key: row[key] for key in ("sentence_id", "source_id", "paragraph_id", "line", "page", "start", "end")
                if key in row}
        view["section"] = excerpt(row["section"], 100)
        view["protected"] = [name for name, values in row["locks"].items() if values]
        text = row["text"][args.offset:]
        view["text"] = excerpt(text, max(64, allowance - len(encode(view)) - 65))
        if args.offset + len(view["text"]) < len(row["text"]):
            view["next_offset"] = args.offset + len(view["text"])
        result["sentences"].append(view)
    return result


def emit(payload):
    print(encode(payload).decode("utf-8"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", nargs="?", choices=("probe", "analyze", "slice"))
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("--case-json", type=Path)
    parser.add_argument("--task-md", type=Path)
    parser.add_argument("--input", "--manuscript", action="append", type=Path, default=[])
    parser.add_argument("--reference", action="append", type=Path, default=[])
    parser.add_argument("--term", action="append", default=[])
    parser.add_argument("--work-dir", type=Path, default=Path("/app/work"))
    parser.add_argument("--batch", type=int)
    parser.add_argument("--batch-size", type=int, default=12)
    parser.add_argument("--section")
    parser.add_argument("--range")
    parser.add_argument("--grep")
    parser.add_argument("--offset", type=int, default=0)
    args = parser.parse_args()
    filters = any(value is not None for value in (args.batch, args.section, args.range, args.grep))
    mode = "probe" if args.probe else args.mode or ("slice" if filters else "analyze")
    if not 1 <= args.batch_size <= 16 or args.batch is not None and args.batch < 1 or args.offset < 0:
        parser.error("batch must be positive, batch size 1–16, and offset nonnegative")
    try:
        work = workspace(args.work_dir)
        case_file = args.case_json or (Path("/input/case.json") if not args.input else None)
        root = case_file.resolve().parent if case_file else (args.input[0].resolve().parent if args.input else Path.cwd())
        task_candidate = root / "task.md"
        task_file = args.task_md or (task_candidate if task_candidate.is_file() or root == Path("/input") else None)
        if mode == "slice":
            index = read_json((work / INDEX).read_bytes())
            emit(slice_index(index, args, timing(work, [work / INDEX])))
            return 0
        case = read_json(preflight_source(case_file).read_bytes()) if case_file else {}
        if not isinstance(case, dict):
            raise ValueError("case JSON must be an object")
        entries = list(case_entries(case, root))
        protected = [case_file, task_file, *args.input, *args.reference, *(row[0] for row in entries)]
        clock = timing(work, protected)
        materials = inventory(entries, root, [p for p in (case_file, task_file, *args.input, *args.reference) if p])
        if mode == "probe":
            task = preflight_source(task_file).read_bytes().decode("utf-8-sig") if task_file else ""
            summary = contract_summary(case.get("output_contract", {}))
            probe = {"case_id": case.get("case_id"), "clock": clock, "contract": summary, "material_count": len(materials),
                     "materials": [], "task_bytes": len(task.encode("utf-8")), "task_preview": excerpt(task, 2400)}
            if len(encode(probe)) > 6000:
                probe["contract"] = {"preview": excerpt(encode(summary).decode("utf-8"), 2500), "read_case_json": True}
            for row in materials:
                if len(encode(probe)) + len(encode(row)) > 10500:
                    probe["materials_truncated"] = True
                    break
                probe["materials"].append(row)
            emit(probe)
            return 0
        index = build_index(args, case, case_file, task_file, entries, root, materials, work)
        emit(slice_index(index, args, timing(work, protected)) if filters else
             {"files": [INDEX, UNITS], "counts": index["counts"], "clock": timing(work, protected)})
        return int(not index["documents"])
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, re.error) as exc:
        emit({"status": "unavailable", "reason": excerpt(str(exc), 2400)})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
