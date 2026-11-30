"""Extract source markers and produce lexical checks independent of the translator."""
from collections import Counter, defaultdict
import re
import unicodedata

from translation_contract import issue
from translation_integrity import destinations

HAN = re.compile(r"[\u3400-\u9fff]")
LATIN_WORD = re.compile(r"[A-Za-z][A-Za-z'-]{1,}")
URL = re.compile(r"""(?:https?://|www\.)[^\s<>"'，。；！？、）】]+""", re.I)
DOI = re.compile(r"(?<!\w)10\.\d{4,9}/[-._;()/:A-Z0-9]+", re.I)
CITATION = re.compile(
    r"\[\s*\d+(?:\s*[,;，；\-–—]\s*\d+)*\s*\]"
    r"|[（(][^()（）\n]{0,150}?[A-Z][A-Za-zÀ-ÿ’'-]+[^()（）\n]{0,100}?"
    r"(?:,\s*|\s+)(?:18|19|20)\d{2}[a-z]?(?:\s*;[^()（）\n]+)?\s*[）)]"
)
FIGURE = re.compile(
    r"(?<![A-Za-z])(?P<label>fig(?:ure)?s?\.?|tables?\b|tabs?\.|eq(?:uation)?s?\.?|"
    r"sections?\b|secs?\.|图|表|公式|方程|第)\s*"
    r"(?P<index>\([A-Z]?\d+(?:[.\-]\d+)*[a-z]?\)|[A-Z]?\d+(?:[.\-]\d+)*[a-z]?)"
    r"(?P<suffix>\s*节)?(?![A-Za-z0-9]|\.\d)", re.I
)
FORMULA = re.compile(
    r"(?<!\\)\$\$(?=\S).+?\$\$|(?<![\\$])\$(?![\s$])[^$\n]+?(?<!\s)\$(?![\d$])"
    r"|\\\(.+?\\\)|\\\[.+?\\\]"
    r"|\\begin\{([A-Za-z*]+)\}.*?\\end\{\1\}", re.S
)
PLAIN_EQUATION = re.compile(
    r"(?<![A-Za-z\d])(?:[A-Za-zα-ωΑ-Ω][A-Za-z\d_]*(?:\([^()\n]{1,24}\))?)"
    r"\s*[=≠≤≥<>≈]\s*(?:[+−-]?(?:\d+(?:\.\d+)?|[A-Za-zα-ωΑ-Ω][A-Za-z\d_]*))"
    r"(?:\s*[+−*/^×÷-]\s*(?:\d+(?:\.\d+)?|[A-Za-zα-ωΑ-Ω][A-Za-z\d_]*))*"
    r"(?![A-Za-z\d])"
)
UNIT_NAMES = (
    r"%|‰|°\s*[CFK]|[kMGT]?i?B/s|m/s(?:[²2]|\^2)?|tokens/s|"
    r"[µμunm]?g(?:/(?:mL|L|kg))?|[µμunm]?s|min|h|[kMG]?Hz|"
    r"mmHg|cmH2O|[µμunmck]?m(?:[²³]|\^[23]|[23])?|[µμunm]?L|kg|"
    r"[kMGT]?i?B|[µμunkM]?mol(?:/L)?|[mµμunpf]M|[kMG]?Pa|ppm|ppb|[mk]?V|mA|"
    r"kWh|[mkM]?W|kJ|J|eV|bpm|rpm|fps|Mbps|Gbps|°|K|days?|weeks?|"
    r"毫克|千克|微克|毫升|微升|千米|毫米|厘米|毫秒|微秒|纳秒|秒|分钟|小时|天|周|星期|摄氏度"
)
DURATION_UNITS = {"day": "day", "days": "day", "天": "day", "week": "week", "weeks": "week",
                  "周": "week", "星期": "week"}
NUMBER_PATTERN = (
    r"[+−-]?(?:(?:\d{1,3}(?:[,\u202f\u2009]\d{3})+|\d+)(?:\.\d+)?|\.\d+)"
    r"(?:[eE][+−-]?\d+|\s*[×·]\s*10\s*\^\s*\{?[+−-]?\d+\}?)?"
)
NUMBER = re.compile(
    rf"(?<![A-Za-z\d_.])(?P<number>{NUMBER_PATTERN})(?![\d.]\d)"
    rf"(?:(?P<unit>\s*(?:{UNIT_NAMES}))(?![A-Za-z]))?(?![A-Za-z\d])"
)
NUMERIC_OPERATOR = re.compile(r"(?:±|≈|≤|≥|≠|[<>]=?)(?=\s*[+−-]?(?:\d|\.\d))")
MONTH_NAMES = (
    "January", "February", "March", "April", "May", "June", "July", "August",
    "September", "October", "November", "December",
)
EN_MONTH = re.compile(r"\b(?:" + "|".join(
    month + (r"(?=\s+\d)" if month in {"March", "May"} else "") for month in MONTH_NAMES
) + r")\b")
ZH_MONTH = re.compile(r"(?<![\d.])(?P<month>0?[1-9]|1[0-2])\s*月")
ANNOTATIONS = {
    "not": (r"\bnot\b|n['’]t\b|\bnon[-‑]", r"不|未|无|没有|并非|非|否"),
    "no": (r"\bno\b(?!\s*\.?\s*\d)", r"无|未|没有|不|零"),
    "never": (r"\bnever\b", r"从未|从不|绝不|从来没"),
    "without": (r"\bwithout\b", r"未|不|无|没有|无需|缺乏|缺少"),
    "neither": (r"\bneither\b", r"两者均不|两者都不|均不|都不|既不|也不|均无"),
    "cannot": (r"\bcannot\b|\bcan['’]t\b", r"不能|无法|不可|未能|难以"),
    "only": (r"\bonly\b|\bsolely\b", r"仅|只有|只|唯一|才"),
    "significantly": (r"\bsignificant(?:ly)?\b", r"显著|明显|有统计学意义"),
    "may": (r"\b(?i:may|might|could)\b(?!\s+\d)", r"可能|或可|或许|或会|有望"),
    "suggests": (r"\b(?:suggests?|indicates?|appears?)\b", r"提示|暗示|表明|似乎|可能|显示"),
    "unless": (r"\bunless\b", r"除非|否则|若不"),
    "at_least": (r"\bat least\b", r"至少|不低于|不少于"),
    "at_most": (r"\bat most\b", r"至多|最多|不超过|不高于"),
}
WEAK_SUGGESTION = re.compile(r"提示|暗示|似乎|可能")
ZH_SOURCE_CUES = {
    "not": r"并非|不是|尚未|未(?!能|曾)|不(?!能|可|是|超过|高于|低于|少于)",
    "no": r"没有|(?:均|皆)无|无(?:显著|明显|任何)",
    "never": r"从未|从不|绝不|从来没",
    "without": r"无需|缺乏|缺少|在没有(?=.{1,35}的情况下)",
    "neither": r"两者(?:均|都)不|二者(?:均|都)不|既不",
    "cannot": r"不能|无法|不可|未能",
    "only": r"仅(?:当)?|只有|只(?:能|在|限于)|唯一|唯有",
    "significantly": r"显著|有统计学意义",
    "may": r"可能|或可|或许|或会|有望",
    "suggests": r"提示|暗示|似乎|表明|显示",
    "unless": r"除非",
    "at_least": r"至少|不低于|不少于",
    "at_most": r"至多|最多|不超过|不高于",
}
ACRONYM = re.compile(r"(?P<term>[A-Za-z][A-Za-z\-]*(?:[ –-][A-Za-z][A-Za-z\-]*){0,9})\s*"
                     r"\((?P<short>[A-Z][A-Z0-9-]{1,11})\)")
CHINESE_TERM = re.compile(r"([\u3400-\u9fff]{2,18})[（(]([A-Z][A-Z0-9-]{1,11})[）)]")
PROPER = re.compile(r"(?<![\w-])(?:[A-Z][a-z]+(?:[ -][A-Z][a-z]+){1,4}|[A-Z]{2,}[A-Z0-9-]*)\b")
STOP = set("""a an and are as at be been but by can does for from had has have in into is it
its may most not of on only or our per so than that the their them these they this those to
upon use using was we were what which while who will with within would you your""".split())
FUNCTION_TOKENS = re.compile(r"([\u3400-\u9fff]{2,12})(?:的|是|与|在|了|而|及|为|中|对|将)")
AUTHOR_YEAR = re.compile(
    r"(?<![A-Za-z])(?P<author>[A-Z][A-Za-zÀ-ÿ’'-]+(?:\s+et\s+al\.?)?)"
    r"\s*(?:[,，]|[（(])\s*(?P<year>(?:18|19|20)\d{2})[a-z]?(?!\d)"
)
NEGATION_CUES = {"not", "no", "never", "without", "neither", "cannot"}


def infer_language(text):
    for destination in (item for line in text.splitlines() for item in destinations(line)):
        if destination:
            text = text.replace(destination, " ")
    text = DOI.sub(" ", URL.sub(" ", text))
    han = len(HAN.findall(text))
    latin = sum(len(word[0]) for word in LATIN_WORD.finditer(text))
    if not (han or latin):
        return "und"
    if han >= 12 and latin >= 40 and han / (han + latin) >= 0.08 and latin / (han + latin) >= 0.35:
        return "mixed"
    return "zh" if han * 2 >= latin else "en"


def clean_url(text):
    text = text.rstrip(".,;:。；，")
    while text.endswith(")") and text.count(")") > text.count("("):
        text = text[:-1]
    return text


def figure_key(match):
    label = match["label"].casefold()
    if label == "第" and not match["suffix"]:
        return None
    kind = ("figure" if label == "图" or label.startswith("fig") else
            "table" if label == "表" or label.startswith(("table", "tab")) else
            "equation" if label in {"公式", "方程"} or label.startswith("eq") else "section")
    return f"{kind}:{match['index'].strip('()').casefold()}"


def capture(text, kind=None):
    """Return markers in source order within each class, with raw and matchable values."""
    text = unicodedata.normalize("NFC", text)
    normalized = unicodedata.normalize("NFKC", text)
    classes = {name: [] for name in (
        "numbers_with_units", "numeric_operators", "formulas", "citations", "figure_refs", "dois", "urls")}
    occupied = []

    def add(name, value, start, end, raw=None):
        if value is None or any(start < other_end and end > other_start
                                for other_start, other_end in occupied):
            return
        occupied.append((start, end))
        classes[name].append({"raw": normalized[start:end] if raw is None else raw,
                              "key": value, "_start": start})

    for match in FORMULA.finditer(text):
        # NFC PDF/UTF-8 inputs can contain literal superscripts and mathematical compatibility glyphs.
        prefix = len(unicodedata.normalize("NFKC", text[:match.start()]))
        end = prefix + len(unicodedata.normalize("NFKC", match[0]))
        add("formulas", re.sub(r"\s+", "", match[0]), prefix, end, match[0])
    for name, pattern, key in (
        ("urls", URL, lambda m: clean_url(m[0])),
        ("dois", DOI, lambda m: clean_url(m[0]).casefold()),
        ("citations", CITATION, lambda m: re.sub(r"\s+", "", m[0]).replace("–", "-").replace("—", "-")),
        ("figure_refs", FIGURE, figure_key),
    ):
        for match in pattern.finditer(normalized):
            end = match.start() + len(clean_url(match[0])) if name in {"urls", "dois"} else match.end()
            add(name, key(match), match.start(), end)
    for match in PLAIN_EQUATION.finditer(normalized):
        add("formulas", re.sub(r"\s+", "", match[0]), *match.span())
    if kind == "formula" and not classes["formulas"] and not occupied:
        add("formulas", re.sub(r"\s+", "", text), 0, len(normalized), text)

    for pattern, key in ((EN_MONTH, lambda m: MONTH_NAMES.index(m[0]) + 1),
                         (ZH_MONTH, lambda m: int(m["month"]))):
        for match in pattern.finditer(normalized):
            add("numbers_with_units", f"month:{key(match)}", *match.span())
    for match in NUMBER.finditer(normalized):
        number = re.sub(r"[,\u202f\u2009\s{}]", "", match["number"]).replace("−", "-").replace("E", "e")
        # Normalize thin and ordinary internal whitespace without changing signs or precision.
        unit = re.sub(r"\s+", "", match["unit"] or "").replace("μ", "µ")
        unit = DURATION_UNITS.get(unit, unit)
        add("numbers_with_units", f"{number}|{unit}", *match.span())
    for match in NUMERIC_OPERATOR.finditer(normalized):
        add("numeric_operators", {">=": "≥", "<=": "≤"}.get(match[0], match[0]), *match.span())
    for tokens in classes.values():
        tokens.sort(key=lambda item: item.pop("_start"))
    return classes


def token_problems(unit, expected, translation):
    actual = capture(translation, unit["kind"])
    for category, tokens in expected.items():
        original = Counter(item["key"] for item in tokens)
        translated = Counter(item["key"] for item in actual[category])
        for code, difference, items in (
            ("PROTECTED_TOKEN_MISSING", original - translated, tokens),
            ("PROTECTED_TOKEN_ADDED", translated - original, actual[category]),
        ):
            for key, count in difference.items():
                yield issue(code, "Protected marker count differs from the source",
                            category=category, token=next(item["raw"] for item in items
                                                         if item["key"] == key), count=count)


def term_pattern(term):
    parts = [re.escape(part) for part in term.split()]
    prefix = r"(?<![A-Za-z0-9_])" if re.match(r"[A-Za-z0-9]", term) else ""
    suffix = r"(?![A-Za-z0-9_])" if re.search(r"[A-Za-z0-9]$", term) else ""
    return re.compile(prefix + r"\s+".join(parts) + suffix, re.I)


def glossary_candidates(units):
    suggestions = {}
    counts = Counter()

    def add(term, unit, reason, short=None):
        key = term.casefold()
        if key in suggestions:
            entry = suggestions[key]
            if unit["unit_id"] not in entry["unit_ids"] and len(entry["unit_ids"]) < 8:
                entry["unit_ids"].append(unit["unit_id"])
            if short and not entry.get("acronym"):
                entry["acronym"] = short
            return
        suggestions[key] = {"source_term": term, "target_term": None, "reason": reason,
                            **({"acronym": short} if short else {}), "unit_ids": [unit["unit_id"]]}

    for unit in units:
        text = unit["source_text"]
        if unit["kind"] in {"formula", "reference", "metadata"}:
            continue
        for match in ACRONYM.finditer(text):
            words = re.findall(r"[A-Za-z]+", match["term"])
            letters = re.sub(r"[^A-Z]", "", match["short"])
            for size in range(min(len(words), len(letters) + 3), 1, -1):
                tail = words[-size:]
                initial = "".join(word[0].upper() for word in tail if word.casefold() not in STOP)
                if initial == letters:
                    add(" ".join(tail), unit, "acronym_definition", match["short"])
                    break
        for match in CHINESE_TERM.finditer(text):
            add(match[1], unit, "acronym_definition", match[2])
        for match in PROPER.finditer(text):
            add(match[0], unit, "proper_name_or_acronym")
        for span in re.split(r"[^A-Za-z\s-]+", text):
            words = [word.casefold() for word in span.split()]
            for size in (2, 3):
                for i in range(len(words) - size + 1):
                    group = words[i:i + size]
                    if all(len(word) >= 3 and word not in STOP for word in group):
                        term = " ".join(group)
                        counts[term] += 1
                        add(term, unit, "repeated_phrase")
        for match in FUNCTION_TOKENS.finditer(text):
            term = match[1]
            counts[term] += 1
            add(term, unit, "repeated_phrase")

    entries = [entry for key, entry in suggestions.items()
               if entry["reason"] != "repeated_phrase" or counts[key] >= 2]
    order = {"acronym_definition": 0, "proper_name_or_acronym": 1, "repeated_phrase": 2}
    entries.sort(key=lambda entry: (order[entry["reason"]], -counts[entry["source_term"].casefold()],
                                    -len(entry["unit_ids"]), entry["source_term"].casefold()))
    for entry in entries[:100]:
        pattern = term_pattern(entry["source_term"])
        entry["occurrences"] = sum(len(list(pattern.finditer(unit["source_text"]))) for unit in units)
    return {"locked": False, "entries": entries[:100]}


def compile_glossary(glossary):
    issues, rules, seen, pending = [], [], set(), {}
    if not isinstance(glossary, dict) or not isinstance(glossary.get("entries"), list):
        return [], [issue("GLOSSARY_INVALID", "Glossary must have an entries array")]
    if glossary.get("locked") is not True:
        issues.append(issue("GLOSSARY_UNLOCKED", "Review glossary and set locked to true"))
    for index, item in enumerate(glossary["entries"]):
        if not isinstance(item, dict):
            issues.append(issue("GLOSSARY_INVALID", "Glossary item must be an object", index=index))
            continue
        source, target = (item.get(key) for key in ("source_term", "target_term"))
        aliases, forbidden = (item.get(key, []) for key in ("source_variants", "forbidden_targets"))
        acronym, acronym_target = item.get("acronym"), item.get("acronym_target")
        if not all(isinstance(value, str) and value.strip() for value in (source, target)) or not all(
            isinstance(values, list) and all(isinstance(value, str) and value.strip() for value in values)
            for values in (aliases, forbidden)
        ) or (acronym is not None and (not isinstance(acronym, str) or not acronym.strip())) or (
            acronym_target is not None and (not acronym or not isinstance(acronym_target, str)
                                            or not acronym_target.strip())
        ):
            issues.append(issue("GLOSSARY_INVALID", "Invalid term, variant or acronym declaration", index=index))
            continue
        source, target = source.strip(), target.strip()
        alias_keys = {value.strip().casefold() for value in [source, *aliases]}
        if seen & alias_keys:
            issues.append(issue("GLOSSARY_DUPLICATE", "Source term or variant is declared twice", term=source))
            continue
        seen.update(alias_keys)
        unique = dict.fromkeys(value.strip() for value in [source, *aliases])
        rules.append((source, [term_pattern(value) for value in unique], term_pattern(target),
                      [term_pattern(value.strip()) for value in forbidden], target))
        if acronym and acronym.casefold() not in alias_keys:
            key = acronym.strip().casefold()
            short = (acronym_target or acronym).strip()
            if key in pending and pending[key][1] != short:
                issues.append(issue("GLOSSARY_ACRONYM_CONFLICT", "Acronym has conflicting targets", term=acronym))
            pending[key] = (acronym.strip(), short)
    for key, (short, target) in pending.items():
        if key not in seen:
            rules.append((short, [term_pattern(short)], term_pattern(target), [], target))
    return rules, issues


def exclusive_term_counts(value, pattern_groups, expected=None):
    candidates = defaultdict(set)
    for index, patterns in enumerate(pattern_groups):
        for pattern in patterns:
            for match in pattern.finditer(value):
                candidates[match.span()].add(index)
    taken, matched = [], Counter()
    for start, end in sorted(candidates, key=lambda span: (-(span[1] - span[0]), span[0])):
        if any(start < other_end and end > other_start for other_start, other_end in taken):
            continue
        indices = sorted(candidates[(start, end)])
        chosen = next((index for index in indices if expected and matched[index] < expected[index]),
                      indices[0])
        matched[chosen] += 1
        taken.append((start, end))
    return matched


def terminology_problems(source, translation, rules):
    def mask_protected(text):
        for pattern in (FORMULA, URL, DOI, CITATION, PLAIN_EQUATION):
            text = pattern.sub(lambda match: " " * len(match[0]), text)
        return text

    source, translation = mask_protected(source), mask_protected(translation)
    source_counts = exclusive_term_counts(source, [rule[1] for rule in rules])
    target_counts = exclusive_term_counts(translation, [[rule[2]] for rule in rules], source_counts)
    for index, count in source_counts.items():
        label, _, _, forbidden, target = rules[index]
        found = target_counts[index]
        bad = sorted({match[0] for other in forbidden for match in other.finditer(translation)})
        if found < count or bad:
            yield issue("TERM_DRIFT", "Locked target missing or a prohibited variant was used",
                        term=label, expected=target, source_count=count, target_count=found,
                        forbidden_found=bad)


def qualifier_source_matches(source, source_lang):
    source_matches = {}
    occupied = []
    # In Chinese, assign a combined expression such as 从未 to its specific cue.
    labels = [key for key in ANNOTATIONS if key not in {"not", "no"}] + ["not", "no"]
    for label in labels:
        english, _ = ANNOTATIONS[label]
        pattern = ZH_SOURCE_CUES[label] if source_lang == "zh" else english
        hits = []
        for hit in re.finditer(pattern, source, re.I):
            if source_lang != "zh" or not any(hit.start() < end and hit.end() > start
                                               for start, end in occupied):
                hits.append(hit)
                occupied.append(hit.span())
        source_matches[label] = hits
    return source_matches


def qualifier_problems(source, translation, source_lang):
    if source_lang not in {"en", "zh", "mixed"}:
        return
    source_matches = qualifier_source_matches(source, source_lang)
    for label, (english, chinese) in ANNOTATIONS.items():
        hits = source_matches[label]
        target_pattern = english if source_lang == "zh" else chinese
        if source_lang == "zh" and label == "no":
            target_pattern = english + "|" + ANNOTATIONS["not"][0]
        found = len(re.findall(target_pattern, translation, re.I))
        stronger = (label == "suggests" and source_lang != "zh"
                    and bool(re.search(r"证明|证实|必然|确定", translation))
                    and not WEAK_SUGGESTION.search(translation))
        if hits and (found < len(hits) or stronger):
            yield issue("QUALIFIER_REVIEW", "Check polarity, modality or strength in context",
                        cue=label, source_terms=[hit[0] for hit in hits], source_count=len(hits),
                        target_count=found, possible_strength_shift=stronger)


def sentence_review_problems(unit, translation, tokens, source_lang):
    source = unit["source_text"]
    sentences = unit["source_sentences"]
    if len(tokens["numbers_with_units"]) > 1:
        yield issue("SENTENCE_REVIEW", "逐句复核每项数值的单位、组别、分母和对应论断",
                    cue="multiple_numbers", source_count=len(tokens["numbers_with_units"]))

    def authors_by_year(text):
        years = defaultdict(set)
        for match in AUTHOR_YEAR.finditer(text):
            author = re.sub(r"\s+et\s+al\.?$", "", match["author"]).casefold()
            years[match["year"]].add(author)
        return years

    original, rendered = authors_by_year(source), authors_by_year(translation)
    same_year = sorted(year for year, authors in original.items()
                       if len(authors) > 1 or year in rendered and authors != rendered[year])
    if same_year:
        yield issue("SENTENCE_REVIEW", "逐句复核同一年份的作者身份、引文与论断的对应关系",
                    cue="same_year_different_authors", years=same_year)
    if len(tokens["citations"]) > 1:
        yield issue("SENTENCE_REVIEW", "逐句复核多条引文各自支撑的论断",
                    cue="multiple_citations", source_count=len(tokens["citations"]))

    def negations(text):
        matches = qualifier_source_matches(text, source_lang)
        return sum(len(matches[label]) for label in NEGATION_CUES)

    count = negations(source)
    if count > 1:
        yield issue("SENTENCE_REVIEW", "逐句复核每处否定的对象和作用域，避免重复使用同一处译词",
                    cue="multiple_negations", source_count=count, sentence_indices=[
                        index for index, sentence in enumerate(sentences, 1) if negations(sentence)
                    ])
