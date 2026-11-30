"""Result contracts and shared I/O, adapted from the repository R03 Skill."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
import os
from pathlib import Path
import tempfile

from bisect import bisect_right
import re
import unicodedata

SCHEMA_WRAPPERS = {"schema", "json_schema", "result_schema"}
CONTRACT_WRAPPERS = SCHEMA_WRAPPERS | {"fields", "direct_fields", "required_fields", "required_keys", "output_fields"}
CONTRACT_ENVELOPE = {"format", "output_path", "result_path", "file", "files", "filename",
                     "artifacts", "notes", "instructions", "constraints"}
SCHEMA_ANNOTATIONS = {"$schema", "$id", "$defs", "definitions", "$comment", "title", "description",
                      "examples", "default", "readOnly", "writeOnly"}
SCHEMA_KEYWORDS = {"type", "enum", "const", "minItems", "properties", "items", "allOf", "required",
                   "anyOf", "oneOf", "if", "then", "else", "not", "additionalProperties", "patternProperties",
                   "minLength", "maxLength", "pattern", "minimum", "maximum", "maxItems", "uniqueItems"}
TYPE_NAMES = {"object", "array", "string", "integer", "number", "boolean", "null"}


def read_json(path):
    def invalid_constant(name):
        raise ValueError(f"Invalid JSON constant {name}")

    def finite_float(value):
        parsed = float(value)
        if not math.isfinite(parsed):
            raise ValueError("JSON number exceeds the supported finite range")
        return parsed

    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Duplicate JSON key {key!r}")
            result[key] = value
        return result

    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_object,
                      parse_constant=invalid_constant, parse_float=finite_float)


def atomic_write(path, value, is_json=True):
    payload = (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
               if is_json else value)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(payload)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def issue(code, detail, **location):
    return {"code": code, "detail": detail, **location}


@dataclass
class ContractNode:
    fields: dict = field(default_factory=dict)
    required: set = field(default_factory=set)
    constraints: list = field(default_factory=list)
    items: ContractNode | None = None


def normalize_contract(contract):
    """Read field declarations and the supported JSON Schema subset."""
    warnings = []
    root = ContractNode()

    def unsupported(path, detail):
        warnings.append(issue("CONTRACT_REVIEW", detail, path=path))

    def declare(node, key, spec, path, required=False, schema=False):
        child = node.fields.setdefault(key, ContractNode())
        if required:
            node.required.add(key)
        visit(child, spec, f"{path}.{key}", schema)

    def visit(node, spec, path, schema=False):
        if spec is True:
            return
        if spec is False:
            node.constraints.append({"reject": True})
            return
        if isinstance(spec, str):
            if spec in TYPE_NAMES:
                node.constraints.append({"type": [spec]})
            elif node is root:
                unsupported(path, "Expected a field list or an object contract.")
            return
        if isinstance(spec, list) and not schema:
            for row in spec:
                if isinstance(row, str) and row.strip():
                    declare(node, row, {}, path, required=True)
                elif isinstance(row, dict):
                    name = next((row[k] for k in ("name", "field", "key")
                                 if isinstance(row.get(k), str)), None)
                    if name is None:
                        visit(node, row, path)
                        continue
                    definition = {k: v for k, v in row.items() if k not in {"name", "field", "key"}
                                  and not (k == "required" and type(v) is bool)}
                    declare(node, name, definition.get("schema", definition), path, row.get("required") is not False)
                else:
                    unsupported(path, "Invalid field descriptor.")
            return
        if not isinstance(spec, dict):
            unsupported(path, "Expected an object declaration.")
            return
        rules = {}
        wrappers = spec.keys() & CONTRACT_WRAPPERS
        for key, value in spec.items():
            if key in wrappers:
                visit(node, value, f"{path}.{key}", key in SCHEMA_WRAPPERS)
            elif wrappers and key in CONTRACT_ENVELOPE:
                continue
            elif key == "properties" and isinstance(value, dict):
                for name, declaration in value.items():
                    declare(node, name, declaration, path, schema=True)
            elif key == "required" and isinstance(value, list) and all(isinstance(item, str) for item in value):
                for name in value:
                    node.required.add(name)
                    node.fields.setdefault(name, ContractNode())
            elif key == "allOf" and isinstance(value, list) and value:
                for idx, clause in enumerate(value):
                    visit(node, clause, f"{path}.allOf[{idx}]", schema)
            elif key == "items" and isinstance(value, (dict, bool)):
                if node.items is None:
                    node.items = ContractNode()
                visit(node.items, value, f"{path}.items", schema=True)
            elif key == "type" and (schema or isinstance(value, (str, list))):
                values = value if isinstance(value, list) else [value]
                if values and all(isinstance(item, str) and item in TYPE_NAMES for item in values):
                    rules[key] = values
                else:
                    unsupported(path, "Unsupported or malformed type declaration.")
            elif (key == "enum" and isinstance(value, list) and value) or key == "const":
                rules[key] = value
            elif key == "minItems" and type(value) is int and value >= 0:
                rules[key] = value
            elif key == "additionalProperties" and value is True:
                continue
            elif key in SCHEMA_ANNOTATIONS and (schema or key.startswith("$") or
                                                 key in {"title", "description"} and isinstance(value, str) and value not in TYPE_NAMES):
                continue
            elif schema or key in SCHEMA_KEYWORDS or key.startswith("$"):
                unsupported(path, f"Unsupported or malformed contract keyword {key}.")
            else:
                declare(node, key, value, path, required="required" not in spec)
        if rules:
            node.constraints.append(rules)

    visit(root, contract, "$")
    return root, warnings


def matches_type(value, kind):
    if kind == "integer":
        return type(value) is int or type(value) is float and value.is_integer()
    if kind == "number":
        return type(value) in (int, float)
    return type(value) is {"object": dict, "array": list, "string": str,
                           "boolean": bool, "null": type(None)}[kind]


def contract_violations(value, node, path="$"):
    for rules in node.constraints:
        kinds = rules.get("type", ())
        if kinds and not any(matches_type(value, kind) for kind in kinds):
            yield path, "type", f"expected {'/'.join(kinds)}"
        if "enum" in rules and value not in rules["enum"]:
            yield path, "enum", "value outside declared enum"
        if "const" in rules and value != rules["const"]:
            yield path, "const", "differs from declared constant"
        if "minItems" in rules and (not isinstance(value, list) or len(value) < rules["minItems"]):
            yield path, "minItems", f"expected at least {rules['minItems']} item(s)"
        if rules.get("reject"):
            yield path, "schema", "value rejected by false schema"
    if isinstance(value, dict):
        for key, child in node.fields.items():
            child_path = f"{path}.{key}"
            if key not in value and key in node.required:
                yield child_path, "required", "missing required field"
            if key not in value:
                continue
            accepts_null = any("null" in rule.get("type", ()) or
                               ("const" in rule and rule["const"] is None) or None in rule.get("enum", ())
                               for rule in child.constraints)
            if key in node.required and (value[key] is None and not accepts_null or
                                         isinstance(value[key], str) and not value[key].strip()):
                yield child_path, "required", "required field has no value"
            yield from contract_violations(value[key], child, child_path)
    if isinstance(value, list) and node.items is not None:
        for index, item in enumerate(value):
            yield from contract_violations(item, node.items, f"{path}[{index}]")


RUNTIME_FIELDS = {"case_id", "status", "sources", "uncertainty", "change_records", "output_contract",
                  "artifacts", "counts", "stage"}
STATUSES = {"success", "partial", "unverifiable", "refused"}


def contract_problems(result, spec):
    root, warnings = normalize_contract(spec)
    return warnings, [issue("CONTRACT_FIELD_INVALID", detail, path=path, keyword=keyword)
                      for path, keyword, detail in contract_violations(result, root)]


def project_contract(result, spec, available):
    """Populate declared values. Null records a pending required value at the checkpoint."""
    root, _ = normalize_contract(spec)
    for key in root.fields.keys() - RUNTIME_FIELDS:
        if key in available or key in root.required:
            result[key] = available.get(key)
    return result


# Lexical checks leave linguistic judgments to the reviewer.
UNICODE_SIGNS = str.maketrans("−–～％", "--~%")
NUMBER = r"[+\-−]?(?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:[.．]\d+)?(?:[eE][+\-−]?\d+)?|[+\-−]?[.．]\d+(?:[eE][+\-−]?\d+)?"
NUM = re.compile(r"(?<![A-Za-z0-9_.．/])(?:" + NUMBER + r")(?!\d)")
SPELLED_UNITS = {
    "meter": "m", "metre": "m", "millimeter": "mm", "millimetre": "mm",
    "centimeter": "cm", "centimetre": "cm", "gram": "g", "milligram": "mg", "kilogram": "kg",
    "liter": "L", "litre": "L", "milliliter": "mL", "millilitre": "mL", "second": "s",
    "millisecond": "ms", "minute": "min", "hour": "h", "day": "d", "week": "wk", "percent": "%",
}
SPELLED = r"(?i:(?:" + "|".join(SPELLED_UNITS) + r")s?)"
UNIT_NAME = (
    r"(?:[YZEPTGMkhdcmunpfazyµμ]?(?:mol|Pa|Hz|Bq|Gy|Sv|atm|bar|bit|[mgsLAWJVFNTCHΩℓ])"
    r"|[KMGTPE]i?B|kDa|Da|eV|MeV|keV|GeV|U|IU|M|mM|µM|μM|rpm|ppm|ppb|mmHg|cmH2O"
    r"|min|ms|h|hr|d|wk|°\s*[CFK]?|℃|℉|K|%|％|‰|fold|倍|毫秒|微秒|秒钟|秒|分钟|小时"
    r"|千克|公斤|毫克|微克|克|毫米|厘米|千米|微米|纳米|公里|米|摄氏度|度|万|亿|例|名|次|" + SPELLED + ")"
)
UNIT_EXP = r"(?:\^?\{?[+\-−]?\d+\}?|[⁻⁺]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)?"
UNITS = re.compile(
    r"^\s*(" + UNIT_NAME + UNIT_EXP + r"(?:(?:\s*[/·⋅]\s*|\s+)"
    + UNIT_NAME + UNIT_EXP + r")*)(?![A-Za-z0-9])"
)
SI = re.compile(r"\\(?:SI|qty)\*?(?:\[[^\]\n]*\])?\{([^{}]*)\}\{([^{}]*)\}")
SI_COMMANDS = {
    "kilo": "k", "centi": "c", "milli": "m", "micro": "µ", "nano": "n",
    "gram": "g", "metre": "m", "meter": "m", "second": "s", "ampere": "A",
    "watt": "W", "joule": "J", "volt": "V", "pascal": "Pa", "hertz": "Hz",
    "litre": "L", "liter": "L", "mole": "mol", "kelvin": "K",
    "degreeCelsius": "°C", "percent": "%", "per": "/", "squared": "^2", "cubed": "^3",
}
TEX_CITE = re.compile(
    r"\\([A-Za-z]*cite[A-Za-z]*)\*?\s*(?:\[[^\]\n]*\]\s*){0,2}\{([^{}]*)\}", re.I
)
TEX_REF = re.compile(r"\\((?:[cCaA]?[Rr]ef|eqref|autoref|pageref|cref|Cref|vref|label))\*?\s*\{([^{}]*)\}")
NUM_CITE = re.compile(r"\[(?:\s*\d+[A-Za-z]?(?:\s*[,;，；\-–]\s*\d+[A-Za-z]?)*\s*)\](?!\()")
PANDOC_CITE = re.compile(r"\[(?:[^\]\n]*?)@[\w.:/-]+[^\]\n]*\]")
AUTHOR = r"[A-ZÀ-ÖØ-Þ][\wÀ-ž’'-]*(?:\s+(?:et\s+al\.|(?:&|and|与|和)\s+[A-ZÀ-ÖØ-Þ][\wÀ-ž’'-]*))?"
YEAR = r"(?:1[6-9]\d{2}|20\d{2})[a-z]?"
AUTHOR_YEAR = re.compile(
    r"[\(（]\s*(" + AUTHOR + r"\s*,?\s+" + YEAR + r"(?:\s*[,;]\s*(?:" + AUTHOR + r"\s*,?\s+)?" + YEAR
    + r")*)\s*[\)）]|(?<![\w])(" + AUTHOR + r")\s*[\(（]\s*(" + YEAR + r"(?:\s*[,;]\s*" + YEAR + r")*)\s*[\)）]"
)
CJK_YEAR = re.compile(r"[（(]([\u3400-\u9fff]{2,12}(?:等)?)[,，]\s*(" + YEAR + r")[）)]")
REF_KIND = r"(?:figures?|figs?\.?|tables?\.?|equations?|eqs?\.?|图|表|式|公式)"
REF_NUMBER = r"(?:[A-Z]?[.．-]?\d+(?:[.．-]\d+)*(?:\([a-z]\)|[a-z](?![A-Za-z]))?)"
REF_ITEM = r"(?:\(\s*" + REF_NUMBER + r"\s*\)|" + REF_NUMBER + r")"
REF = re.compile(
    r"(?<![A-Za-z])(" + REF_KIND + r")\s*(" + REF_ITEM
    + r"(?:\s*(?:[,，、–—-]|(?:and|to)\s+|和|至)\s*" + REF_ITEM + r")*)",
    re.I
)
MATH = re.compile(r"(?<!\\)(?:\$\$[\s\S]*?(?<!\\)\$\$|\$(?!\s|\$)[^$\r\n]+?(?<![\\\s])\$)|\\\([\s\S]*?\\\)|\\\[[\s\S]*?\\\]")
TEX_ENV = re.compile(r"\\(begin|end)\s*\{([^{}\n]+)\}")
MATH_ENV = re.compile(
    r"\\begin\s*\{((?:equation|align|alignat|gather|multline|flalign|math|displaymath)\*?)\}"
    r"[\s\S]*?\\end\s*\{\1\}"
)
ABBREV = re.compile(r"\b(?:e\.g|i\.e|et al|vs|etc|cf|Dr|Mr|Ms|Prof|No|Vol|pp|Fig|Figs|Eq|Eqs)\.", re.I)
INITIAL = re.compile(r"(?<![A-Za-z])(?:[A-Z]\.\s*)+(?=[A-Z][a-z]|[A-Z]\.)")
LINK = re.compile(r"!?\[[^\]\r\n]*\]\([^) \r\n]+(?:\s+['\"][^)\r\n]*['\"])?\)")
URL = re.compile(r"(?:https?://|doi:)\S*[\w/#=-]", re.I)
CODE = re.compile(r"(?<!\S)(\x60{3,}|~{3,})[^\n]*\n[\s\S]*?^\s*\1[ \t]*$|(\x60+)[^\x60\r\n]+\2", re.M)
DEFINITION = re.compile(r"(?P<long>[A-Za-z][A-Za-z-]*(?:[ -][A-Za-z][A-Za-z-]*){1,9}|[\u3400-\u9fff]{2,18})\s*[\(（](?P<short>[A-Z][A-Z0-9-]{1,11})[\)）]")
CAPS = re.compile(r"(?<![\w-])[A-Z][A-Z\d-]{1,11}(?![\w-])", re.UNICODE)
HEDGE = {
    "tentative": r"\b(?:may|might|could|potentially|possibly|suggests?|suggested|appear(?:s|ed)?|seem(?:s|ed)?|indicative)\b|可能|或许|倾向于|似乎|提示|初步",
    "assertive": r"\b(?:prove[sd]?|demonstrat(?:e[sd]?|ing)|establish(?:es|ed)?|confirm(?:s|ed)?|undoubtedly|definitively|certainly)\b|证实|证明|必然|确凿|明确表明",
    "scope": r"\b(?:only|all|every|always|generally|at least|at most|likely|typically|approximately|about|under|unless)\b|仅|所有|每个|总是|通常|至少|至多|大约|约|除非",
    "causality": r"\b(?:caus(?:e[sd]?|al(?:ity)?)|lead[s]? to|result(?:s|ed)? in|because of|associat(?:e[sd]?|ion)|correlat(?:e[sd]?|ion))\b|导致|造成|源于|引起|相关|关联",
}
NEGATION = re.compile(r"\b(?:not|no|never|neither|nor|without|lack(?:s|ed|ing)?|cannot|\w+n['’]t)\b|并非|未必|没有|不|未|无|非", re.I)
META = re.compile(
    r"\b(?:as requested|here(?:'s| is) (?:the|your) (?:polished|revised)|I (?:have )?(?:revised|polished)|"
    r"according to (?:your|the) (?:instructions|revision request))\b|根据(?:您的?|你的?|修改意见|润色要求)|"
    r"以下是(?:润色|修改)|已按要求|作为(?:一个)?AI", re.I,
)
WORD = re.compile(r"[A-Za-z][A-Za-z-]{3,}|[\u3400-\u9fff]{2,8}")
STOP_WORDS = {"about", "after", "also", "among", "been", "between", "could", "does", "from",
              "have", "however", "more", "only", "over", "same", "such", "than", "that",
              "their", "these", "they", "this", "those", "used", "were", "what", "when",
              "where", "which", "while", "will", "with", "would"}


def canonical(value):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", value)).strip()


def number_value(value):
    # Preserve written precision as well as value.
    value = unicodedata.normalize("NFKC", value).translate(UNICODE_SIGNS)
    value = value.replace(",", "").replace("，", "").lower()
    if value.startswith("."):
        value = "0" + value
    if value.startswith(("-.", "+.")):
        value = value[0] + "0" + value[1:]
    return value


def unit_value(value):
    value = re.sub(r"([⁻⁺⁰¹²³⁴⁵⁶⁷⁸⁹]+)",
                   lambda m: "^" + unicodedata.normalize("NFKC", m[0]), value)
    value = unicodedata.normalize("NFKC", value).translate(UNICODE_SIGNS)
    value = re.sub(r"\b" + SPELLED + r"\b", lambda m: SPELLED_UNITS[m[0].lower().removesuffix("s")], value)
    value = re.sub(r"(?<=[A-Za-zΩμ])(?:\^\{?|\{)?([+-]?\d+)\}?", r"^\1", value)
    return re.sub(r"\s*(/|[·⋅])\s*", r"\1", canonical(value)).replace("⋅", "·")


def tex_mask(value, comments=True):
    """Blank comments and verbatim spans while preserving offsets."""
    pattern = re.compile(
        r"\\begin\{(verbatim\*?|Verbatim|lstlisting|minted)\}[\s\S]*?(?=\\end\{\1\})"
        r"|\\verb\*?([^A-Za-z\s])(?:[^\r\n]*?)\2|\\." + (r"|%[^\r\n]*" if comments else "")
    )

    def mask(match):
        raw = match[0]
        if raw.startswith(r"\begin"):
            head = raw.index("}") + 1
            return raw[:head] + re.sub(r"[^\r\n]", " ", raw[head:])
        if raw.startswith(("%", r"\verb")):
            return re.sub(r"[^\r\n]", " ", raw)
        return raw

    return pattern.sub(mask, value)


def latex_errors(value, extension):
    if extension != "tex":
        value = CODE.sub("", value)
        value = "\n".join(m[0] for m in re.finditer(
            MATH.pattern + r"|\\[A-Za-z]{2,}\*?(?:\[[^\]\r\n]*\])*\s*\{[^\n]*|\\[\[\]()]", value
        ))
        if not value:
            return []
    text = tex_mask(value, comments=extension == "tex")
    braces, environments, math = [], [], []
    errors = []
    token = re.compile(r"\\(?:begin|end)\s*\{[^{}\n]+\}|\\[\[\](){}%$\\]|\$\$|[$}{]")
    for match in token.finditer(text):
        raw = match[0]
        env = TEX_ENV.fullmatch(raw)
        if env:
            kind, name = env.groups()
            if kind == "begin":
                environments.append(name)
            elif not environments or environments.pop() != name:
                errors.append(f"mismatched environment end {name}")
        elif raw == "{":
            braces.append(match.start())
        elif raw == "}":
            if braces:
                braces.pop()
            else:
                errors.append("unmatched closing brace")
        elif raw in (r"\(", r"\["):
            math.append(r"\)" if raw == r"\(" else r"\]")
        elif raw in (r"\)", r"\]"):
            if not math or math.pop() != raw:
                errors.append(f"unmatched math delimiter {raw}")
        elif raw in ("$", "$$") and extension == "tex":
            if math and math[-1] == raw:
                math.pop()
            else:
                math.append(raw)
    if braces:
        errors.append(f"{len(braces)} unclosed brace(s)")
    if environments:
        errors.append("unclosed environments: " + ", ".join(environments))
    if math:
        errors.append("unclosed math delimiters: " + ", ".join(math))
    return errors


def invariants(value, extension="txt"):
    original = tex_mask(value) if extension == "tex" else value
    captures = {"citations": [], "references": [], "quantities": [], "formulas": []}

    def collect_citation(match):
        if match.re is TEX_CITE:
            keys = match[2].split(",")
        elif match.re is NUM_CITE:
            keys = [re.sub(r"\s+", "", key.translate(UNICODE_SIGNS))
                    for key in re.split(r"[,;，；]", match[0][1:-1])]
        elif match.re is PANDOC_CITE:
            keys = re.findall(r"@[\w.:/-]+", match[0])
        elif match.re is CJK_YEAR:
            keys = [f"{match[1]}:{match[2]}"]
        else:
            body = match[1] or f"{match[2]} {match[3]}"
            keys = []
            author = ""
            for part in re.split(r"[,;]\s*(?=[A-Z]|\d{4})", body):
                parsed = re.fullmatch(r"(?:(.*?)\s*)?(" + YEAR + r")", part.strip())
                if parsed:
                    if parsed[1] and parsed[1].strip():
                        author = canonical(parsed[1]).strip(",").casefold()
                    keys.append(f"{author}:{parsed[2]}")
                else:
                    author = canonical(part).strip(",").casefold()
        prefix = "tex" if match.re is TEX_CITE else "citation"
        captures["citations"].extend(f"{prefix}:{key.strip()}" for key in keys if key.strip())
        return " " * len(match[0])

    def collect_reference(match):
        if match.re is TEX_REF:
            kind = "label" if match[1] == "label" else "tex"
            refs = [key.strip() for key in match[2].split(",") if key.strip()]
        else:
            raw_kind = match[1].lower()
            kind = ("fig" if raw_kind.startswith("fig") or raw_kind == "图" else
                    "table" if raw_kind.startswith("tab") or raw_kind == "表" else "eq")
            body = re.sub(r"\s*(?:and|和|[,，、])\s*", ",", match[2], flags=re.I)
            body = re.sub(r"\s*(?:to|至|[–—])\s*", "-", body, flags=re.I)
            refs = [re.sub(r"[\s()]", "", ref) for ref in body.split(",")]
        captures["references"].extend(f"{kind}:{ref}" for ref in refs)
        return " " * len(match[0])

    text = original
    for pattern in (TEX_CITE, PANDOC_CITE, NUM_CITE, AUTHOR_YEAR, CJK_YEAR):
        text = pattern.sub(collect_citation, text)
    for pattern in (TEX_REF, REF):
        text = pattern.sub(collect_reference, text)
    captures["formulas"] = [re.sub(r"\s+", "", match[0])
                            for pattern in (MATH, MATH_ENV) for match in pattern.finditer(original)]

    def si(match):
        units = re.sub(r"\\([A-Za-z]+)", lambda m: SI_COMMANDS.get(m[1], m[0]), match[2])
        return f"{match[1]} {units}"

    text = SI.sub(si, text)
    text = re.sub(r"\\(?:mathrm|text|textrm|operatorname)\s*\{([^{}]*)\}", r"\1", text)
    text = re.sub(r"\\(?:[,;:!%]|quad\b|qquad\b| )",
                  lambda m: "%" if m[0] == r"\%" else " ", text)
    text = re.sub(r"\\(?:[\[\]()])|\$", " ", text)
    if extension == "tex":
        text = text.replace("~", " ")
    consumed = 0
    for match in NUM.finditer(text):
        if match.start() < consumed:
            continue
        suffix = UNITS.match(text[match.end():])
        value = number_value(match[0])
        if suffix:
            value += " " + unit_value(suffix[1])
            consumed = match.end() + suffix.end()
        captures["quantities"].append(value)
    captures["hedges"] = {key: [m[0].lower() for m in re.finditer(regex, original, re.I)]
                          for key, regex in HEDGE.items()}
    captures["negation"] = [m[0].lower() for m in NEGATION.finditer(original)]
    captures["abbreviation_definitions"] = abbreviation_definitions(original)
    return captures


def abbreviation_definitions(text):
    definitions = []
    for match in DEFINITION.finditer(text):
        long, short = match["long"], match["short"]
        if long.isascii():
            initials = re.findall(r"[A-Za-z][A-Za-z]*", long)
            chosen = initials[-len(short):]
            if "".join(term[0] for term in chosen).upper() == short:
                long = " ".join(chosen)
            else:
                continue
        definitions.append({"term": long, "abbreviation": short, "offset": match.start("short")})
    return definitions


HEADING = re.compile(
    r"^[ \t]*(?:#{1,6}[ \t]+([^\r\n]+)|\\(?:part|chapter|(?:sub)*section|paragraph)\*?\{([^{}\r\n]+)\})",
    re.M,
)
ENDING = re.compile(r'[。！？｡]+[”’」』）】]*|[.!?]+["”’\')\]]*(?=\s|$|[\u3400-\u9fff])')
BREAKS = re.compile(r"(?:\r?\n[ \t]*){2,}")


def segment(text, extension):
    """Return non-overlapping offsets; unedited separators stay in the buffer."""
    structure = [(m.start(), m.end(), "") for m in CODE.finditer(text) if "\n" in m[0]]
    headings = [(m.start(), m.end(), canonical(m[1] or m[2])) for m in HEADING.finditer(text)]
    headings = [row for row in headings if not any(start <= row[0] < end for start, end, _ in structure)]
    landmarks = sorted(structure + headings)
    protected = []
    for pattern in (MATH, MATH_ENV, ABBREV, INITIAL, URL, LINK, TEX_CITE, TEX_REF, REF, AUTHOR_YEAR, CODE):
        protected.extend((m.start(), m.end()) for m in pattern.finditer(text))
    protected.extend((m.start(), m.end()) for m in re.finditer(r"\d[.．]\d", text))
    joined = []
    for start, end in sorted(protected):
        if joined and start <= joined[-1][1]:
            joined[-1][1] = max(end, joined[-1][1])
        else:
            joined.append([start, end])
    starts = [start for start, _ in joined]
    breaks = {0, len(text)}
    for match in BREAKS.finditer(text):
        left = bisect_right(starts, match.start()) - 1
        if left < 0 or match.start() >= joined[left][1]:
            breaks.update((match.start(), match.end()))
    for start, end, _ in landmarks:
        breaks.update((start, end))
    for match in ENDING.finditer(text):
        left = bisect_right(starts, match.start()) - 1
        if left < 0 or match.start() >= joined[left][1]:
            breaks.add(match.end())
    positions = sorted(breaks)
    lines = [m.end() for m in re.finditer("\n", text)]
    section = ""
    unit_spans = []
    mark_index = 0
    for start, end in zip(positions, positions[1:]):
        value = text[start:end]
        if not value.strip():
            continue
        left = start + len(value) - len(value.lstrip())
        right = start + len(value.rstrip())
        while mark_index < len(landmarks) and landmarks[mark_index][1] <= left:
            mark_index += 1
        mark = landmarks[mark_index] if mark_index < len(landmarks) else None
        if mark and mark[0] <= left < mark[1] and mark[2]:
            section = mark[2]
        editable = not (mark and mark[0] <= left < mark[1] and not mark[2])
        value = text[left:right]
        unit_spans.append({
            "start": left, "end": right, "section": section,
            "line_start": bisect_right(lines, left) + 1,
            "line_end": bisect_right(lines, right - 1) + 1,
            "original_text": value, "editable": editable,
            "invariants": invariants(value, extension),
        })
    return unit_spans
