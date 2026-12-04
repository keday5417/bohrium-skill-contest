"""Plan slots, protect literal spans, and render accepted translations."""
import json
import re
from collections import Counter

from source_index import MATH_ENV, UNIT, balanced_end

TOKEN = re.compile(r"⟪R03:[^⟪⟫\r\n]*⟫")
TOKEN_START = "⟪R03:"
WORD = re.compile(r"[A-Za-z]+(?:[-’'][A-Za-z]+)*|[\u3400-\u9fff]")
NUMBER = r"(?<![A-Za-z0-9_.])(?:[+\-−])?(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:[.,]\d+)?|\.\d+)(?:[eE][+\-]?\d+)?(?:\s?[%‰])?(?![A-Za-z0-9_]|\.\d)"
MISSING = re.compile(r"(?<![\w/])(?:N/A|ND|NR)(?![\w/])|—")
CURRENCY = re.compile(r"\$(?:[+\-−])?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?![A-Za-z_\d])")
TEX_CITATION = r"\\(?:[Cc]ite[a-zA-Z]*|[Tt]extcite|[Pp]arencite|nocite|label|[Cc]ref|ref|eqref|pageref|autoref|url|doi|mbox|mathrm)(?![A-Za-z@])"
LITERAL_START = re.compile(
    r"⟪R03:[^\r\n⟫]*⟫|(?<!\\)\\begin\s*\{(?:" + MATH_ENV + r")\}|"
    r"(?<!\\)(?:\${1,2}|\\\(|\\\[)|" + TEX_CITATION +
    r"|https?://[^\s<>{}⟫]+|(?<![\w/])10\.\d{4,9}/[^\s<>{}⟫]+|"
    r"\[(?:\d{1,4}(?:\s*[-–,;]\s*\d{1,4})*|[A-Za-z][\w-]*\d{2,4})\]|"
    r"\((?:[A-Z][A-Za-z’'-]+(?: et al\.| & [A-Z][A-Za-z’'-]+)?,?\s+(?:19|20)\d{2}[a-z]?)"
    r"(?:;\s*[A-Z][^();]*?(?:19|20)\d{2}[a-z]?)*\)|"
    r"\x60+[^\r\n\x60]+\x60+|\\[%$&#_{}]"
)
CODE = re.compile(r"(?=.*[A-Za-z])(?=.*\d)[A-Za-z][A-Za-z0-9]*(?:[-_][A-Za-z0-9]+)*\Z")
EXPONENT = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺", "0123456789-+")
VALUE_ATOM = re.compile(NUMBER + r"|" + UNIT.pattern)


def content_words(text):
    return len(WORD.findall(text))


def url_end(value):
    end = len(value)
    while end and (value[end - 1] in ".,;:!?，。；" or
                   value[end - 1] == ")" and value[:end].count(")") > value[:end].count("(") or
                   value[end - 1] == "]" and value[:end].count("]") > value[:end].count("[")):
        end -= 1
    return end


def literal_spans(text):
    position = 0
    while (match := LITERAL_START.search(text, position)):
        value = match.group()
        start, end = match.span()
        kind = "reference"
        if value in {"$", "$$", r"\(", r"\["}:
            if value == "$" and (cash := CURRENCY.match(text, start)) and (
                cash.end() == len(text) or text[cash.end()] != "$"
                or CURRENCY.match(text, cash.end())
            ):
                end, kind = cash.end(), "currency"
            else:
                closing = {"$": "$", "$$": "$$", r"\(": r"\)", r"\[": r"\]"}[value]
                search = re.search(r"(?<!\\)" + re.escape(closing), text[end:])
                if search is None or (value == "$" and "\n" in text[end:end + search.start()]):
                    position = end
                    continue
                end += search.end()
                kind = "math"
        elif value.startswith(r"\begin"):
            env = value.split("{", 1)[1][:-1]
            search = re.search(r"\\end\s*\{" + re.escape(env) + r"\}", text[end:])
            if search is None:
                position = end
                continue
            end += search.end()
            kind = "math"
        elif value.startswith("⟪"):
            kind = "source_marker"
        elif re.fullmatch(TEX_CITATION, value):
            had_argument = False
            while (arg := re.match(r"[ \t]*([\[{])", text[end:])):
                left = end + arg.end() - 1
                next_end = balanced_end(text, left)
                if next_end is None:
                    break
                end = next_end
                if arg[1] == "{":
                    had_argument = True
                    break
            if not had_argument:
                position = end
                continue
        elif value.startswith(("http://", "https://", "10.")):
            end = start + url_end(value)
            kind = "link"
        elif value.startswith("\\"):
            kind = "tex_literal"
        elif value.startswith(chr(96)):
            kind = "code"
        yield start, end, kind
        position = end


def without_literals(text):
    parts, last = [], 0
    for start, end, _ in literal_spans(text):
        parts.append(text[last:start])
        parts.append(" ")
        last = end
    return "".join(parts) + text[last:]


def protected(text, identifier):
    spans = []
    masked = []
    last = 0
    for index, (start, end, kind) in enumerate(literal_spans(text), 1):
        name = f"⟪R03:{identifier}:{index:04d}⟫"
        masked.extend((text[last:start], name))
        spans.append({"token": name, "raw": text[start:end], "span": [start, end], "kind": kind})
        last = end
    return "".join(masked) + text[last:], spans


def restore(slot, value, tex=False):
    if not isinstance(value, str) or not value.strip():
        return None, "translation must be a nonempty string"
    if "\ufffd" in value or "\x00" in value:
        return None, "translation contains an invalid text character"
    if len(value.encode()) > 48000:
        return None, "translation exceeds the per-slot UTF-8 limit"
    seen = Counter(TOKEN.findall(value))
    literals = {entry["token"]: entry for entry in slot["protected"]}
    expected = Counter(literals.keys())
    if seen != expected or TOKEN_START in TOKEN.sub("", value):
        missing = list((expected - seen).elements())
        extra = list((seen - expected).elements())
        return None, f"wrong or malformed protection tokens (missing={missing}, extra={extra})"
    if slot.get("cell") and ("\n" in value or "\r" in value or re.search(r"(?<!\\)\|", value)):
        return None, "cell must stay on one line and escape any literal Markdown pipe"
    if not tex:
        return TOKEN.sub(lambda m: display_literal(literals[m[0]]), value).strip(), None
    chunks, cursor = [], 0
    for match in TOKEN.finditer(value):
        chunks.extend((escape_tex(value[cursor:match.start()]), display_literal(literals[match[0]])))
        cursor = match.end()
    return ("".join(chunks) + escape_tex(value[cursor:])).strip(), None


def display_literal(entry):
    if entry["kind"] == "source_marker":
        # The exact source spelling remains available in the indexed raw text.
        return entry["raw"].replace("⟪", r"\u27ea", 1)
    return entry["raw"]


def escape_tex(text):
    mapping = {"\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "%": r"\%", "$": r"\$",
               "&": r"\&", "#": r"\#", "_": r"\_", "^": r"\textasciicircum{}", "~": r"\textasciitilde{}"}
    return "".join(mapping.get(char, char) for char in text)


def fixed_cell(text):
    if not text or MISSING.fullmatch(text) or CODE.fullmatch(text):
        return True
    rest = VALUE_ATOM.sub("", text)
    rest = re.sub(r"[\s,.;:/()[\]<>≤≥−+\-±–×*·$€£%‰\^]+", "", rest)
    return not rest


def split_text(text, start, end):
    """Prefer complete sentence boundaries. Fall back to whitespace only for giants."""
    pieces = []
    if end <= start:
        return pieces
    literals = list(literal_spans(text))
    cut = [start]
    cut.extend(m.end() for m in re.finditer(r"[.!?。！？][”’)\]]*(?:\s+|(?=[\u3400-\u9fff]))", text)
               if start < m.end() < end and not any(a <= m.start() < b for a, b, _ in literals)
               and not re.search(r"\b(?:e\.g|i\.e|et al|Fig|Dr|Eq|vs)\.$", text[max(0, m.start()-10):m.end()].strip(), re.I))
    cut.append(end)
    for left, right in zip(cut, cut[1:]):
        pre_masked, _ = protected(text[left:right], "BOUND")
        if content_words(TOKEN.sub(" ", pre_masked)) <= 1000 and len(pre_masked.encode()) <= 7800:
            pieces.append((left, right))
            continue
        cursor = left
        for match in re.finditer(r"\s+|(?<=[\u3400-\u9fff])(?=[\u3400-\u9fff])", text[left:right]):
            boundary = left + match.end()
            if (boundary - cursor >= 1050 and not any(a < boundary < b for a, b, _ in literals)):
                pieces.append((cursor, boundary))
                cursor = boundary
        pieces.append((cursor, right))
    combined = []
    for left, right in pieces:
        first = combined[-1][0] if combined else left
        masked, _ = protected(text[first:right], "BOUND")
        if combined and content_words(TOKEN.sub(" ", masked)) <= 1000 and len(masked.encode()) <= 7800:
            combined[-1] = (first, right)
        else:
            combined.append((left, right))
    return combined


def compile_slots(index, plan):
    from itertools import groupby

    tables = {table["table_id"]: table for table in index["tables"]}
    units = {unit["id"]: unit for unit in index["units"]}
    selected = plan.get("unit_ids", list(units))
    if not isinstance(selected, list) or any(not isinstance(key, str) for key in selected):
        raise ValueError("unit_ids must be an array of original unit IDs")
    requested = set(selected)
    if requested - units.keys():
        raise ValueError(f"unknown unit IDs: {sorted(requested - units.keys())}")
    slots, groups, sequence, fixed, issues = {}, [], [], [], []

    def slot(item, key, raw, anchors, **details):
        masked, literals = protected(raw, key)
        return {"id": key, "parent": item["id"], "source_id": item["source_id"],
                "kind": item["kind"], "path": item["path"], "section": item.get("section", ""),
                "raw": raw, "masked": masked, "protected": literals, "anchors": anchors,
                "locator": anchors[0]["locator"], **details}

    def add_group(group):
        words = sum(max(1, content_words(TOKEN.sub(" ", row["masked"]))) for row in group)
        size = sum(len(row["masked"].encode()) + len(row["path"].encode()) + 180
                   + (165 if row.get("cell") else 0) for row in group)
        if words > 1600 or size > 12000:
            for row in group:
                issues.append({"code": "UNSPLITTABLE_UNIT", "unit_id": row["id"], "path": row["path"],
                               "locator": row["locator"], "required": True,
                               "detail": "text or complete table row exceeds safe batch limits"})
            return
        if group:
            keys = [row["id"] for row in group]
            slots.update(zip(keys, group))
            groups.append((keys, words, size))

    for key, item in units.items():
        if key not in requested:
            continue
        table = tables.get(key)
        literal_table = table and all(fixed_cell(cell["raw"]) for cell in table["cells"])
        keep = ((item.get("reference") and not plan.get("translate_references")) or item["kind"] == "verbatim"
                or literal_table or not (table or content_words(without_literals(item["text"]))))
        entry = {"unit": item}
        if keep:
            entry.update(fixed=True, table=table)
            fixed.append(key)
        elif table or item.get("unresolved"):
            entry.update(table=table, unresolved=item.get("unresolved", False))
        else:
            preceding = sequence[-1].get("items") if sequence else None
            if (preceding and item.get("join_previous") and plan.get("join_continuations", True)
                and preceding[-1]["source_id"] == item["source_id"]
                and preceding[-1]["locator"] == item.get("continues_from")):
                preceding.append(item)
                continue
            entry["items"] = [item]
        sequence.append(entry)

    for entry in sequence:
        item, table = entry["unit"], entry.get("table")
        if entry.get("fixed"):
            continue
        if table:
            for _, row in groupby(table["cells"], key=lambda cell: cell["row"]):
                group = [slot(item, cell["id"], cell["raw"], [{"unit_id": cell["id"], "locator": cell["locator"]}],
                              cell=cell, tex_span=cell.get("tex_span"))
                         for cell in row if not fixed_cell(cell["raw"])]
                add_group(group)
        elif entry.get("items"):
            text = " ".join(piece["text"] for piece in entry["items"])
            offsets = []
            start = 0
            for piece in entry["items"]:
                end = start + len(piece["text"])
                offsets.append((start, end, piece))
                start = end + 1
            windows = split_text(text, 0, len(text))
            ids = []
            for n, (left, right) in enumerate(windows, 1):
                untrimmed = text[left:right]
                raw = untrimmed.strip()
                if not raw:
                    continue
                left += len(untrimmed) - len(untrimmed.lstrip())
                right = left + len(raw)
                key = item["id"] if len(windows) == 1 else f"{item['id']}.P{n:02d}"
                anchors = [{"unit_id": obj["id"], "locator": obj["locator"],
                            "source_span": [max(0, left - a), min(b, right) - a]}
                           for a, b, obj in offsets if a < right and left < b]
                span = item.get("tex_span")
                add_group([slot(item, key, raw, anchors, tex_span=[span[0] + left, span[0] + right] if span else None,
                                continued=bool(item.get("continues_from") or item.get("continues_to")))])
                ids.append(key)
            entry["slot_ids"] = ids
    batches = []
    selection, words, size = [], 0, 0
    for group, nwords, nbytes in groups:
        total = words + nwords
        if selection and (total > 1600 or size + nbytes > 12000 or (total > 1200 and words >= 800)):
            batches.append(selection)
            selection, words, size = [], 0, 0
        selection.extend(group)
        words += nwords
        size += nbytes
    if selection:
        batches.append(selection)
    return {"slots": slots, "batches": batches, "sequence": sequence, "fixed": fixed, "issues": issues}


def location_text(path, locator):
    if "page" in locator:
        suffix = f"physical p.{locator['page']}"
        if "block" in locator:
            suffix += f" block {locator['block']}"
        if "ocr_block" in locator:
            suffix += f" OCR block {locator['ocr_block']}"
    elif "line" in locator:
        suffix = f"L{locator['line']}"
        if locator.get("end_line", locator["line"]) != locator["line"]:
            suffix += f"–{locator['end_line']}"
    else:
        suffix = locator.get("xml_path", locator.get("pointer", ""))
    if "column" in locator and type(locator["column"]) is int:
        suffix += f" col {locator['column']}"
    if "offset" in locator:
        suffix += f" @{locator['offset']}–{locator['end_offset']}"
    return f"{path}#{suffix}"


def bounded_text(text, limit):
    return text.encode()[:limit].decode("utf-8", errors="ignore")


def packet(compiled, ids, terms_by_slot, previous):
    slots = compiled["slots"]
    position = {key: n for n, key in enumerate(slots)}
    order = list(slots)
    headers = {}
    for entry in compiled["sequence"]:
        if entry.get("table") and entry["unit"]["id"] in {slots[key]["parent"] for key in ids}:
            headers[entry["unit"]["id"]] = [
                bounded_text(protected(cell["raw"], "CONTEXT")[0], 90) for cell in entry["table"]["cells"]
                if cell["role"] == "header"][:12]
    mapped = []
    for key in ids:
        slot = slots[key]
        item = {"id": key, "source": slot["masked"], "kind": slot["kind"],
                "anchor": location_text(slot["path"], slot["locator"])}
        if slot.get("cell"):
            cell = slot["cell"]
            item["cell"] = {k: cell[k] for k in ("table_id", "row", "col", "role")}
        elif slot.get("continued") or ".P" in key:
            adjacent = [slots[order[n]]["masked"] for n in (position[key] - 1, position[key] + 1)
                        if 0 <= n < len(order) and slots[order[n]]["source_id"] == slot["source_id"]
                        and slots[order[n]]["section"] == slot["section"]]
            if adjacent:
                item["nearby_read_only"] = [bounded_text(text, 120) for text in adjacent]
        if key in previous:
            item["previous"] = bounded_text(previous[key]["before"], 480)
        mapped.append(item)
    terms = {}
    for key in ids:
        for term in terms_by_slot.get(key, ()):
            terms[term["term_id"]] = term
    body = {"slots": mapped, "terms": list(terms.values()), "table_headers_read_only": headers,
            "template": dict.fromkeys(ids, "")}
    for removable in ("nearby_read_only", "previous"):
        if len(json.dumps(body, ensure_ascii=False).encode()) <= 15400:
            break
        for item in mapped:
            item.pop(removable, None)
    return body


def show_text(text):
    return text.replace(TOKEN_START, r"\u27eaR03:")


def render_table(table, translations, source=False):
    rows = {}
    for cell in table["cells"]:
        key = cell["id"]
        raw = cell["raw"] if source or fixed_cell(cell["raw"]) else translations.get(key, "〔未译〕")
        raw = show_text(raw).replace("\r\n", "\n").replace("\n", "<br>")
        raw = re.sub(r"(?<!\\)\|", r"\\|", raw)
        rows.setdefault(cell["row"], []).append(raw)
    if not rows:
        return ""
    values = list(rows.values())
    width = len(values[0])
    return "\n".join(["| " + " | ".join(values[0]) + " |", "| " + " | ".join(["---"] * width) + " |",
                      *["| " + " | ".join(row) + " |" for row in values[1:]]])


def render(compiled, index, accepted, plan, previous):
    translations = {key: value["text"] for key, value in accepted.items()}
    parts, aligned, changes, replacements = [], [], [], {}
    bilingual = plan["layout"] == "bilingual"
    tex = plan["container"] == "latex"

    def aligned_row(key, slot, value, target):
        plain = show_text(slot["raw"])
        anchors = slot["anchors"]
        if key in previous:
            before = previous[key]
            if before["before"] != value:
                changes.append({"unit_id": key, "before": before["before"], "after": value,
                                "previous_path": before["path"], "previous_locator": before["locator"],
                                "source_id": slot["source_id"], "locator": slot["locator"],
                                "reason": before["reason"]})
        aligned.append({"unit_id": key, "parent_id": slot["parent"], "source_id": slot["source_id"],
                        "path": slot["path"], "locator": slot["locator"], "anchors": anchors,
                        "source": plain, "translation": value, "target": target})
        if tex and slot.get("tex_span"):
            replacements.setdefault(slot["path"], []).append((*slot["tex_span"],
                restore(slot, accepted[key]["submitted"], tex=True)[0]))

    line = 1
    for entry in compiled["sequence"]:
        item = entry["unit"]
        table = entry.get("table")
        heading = "#" * item.get("level", 2) + " " if item["kind"] == "heading" else ""
        if entry.get("unresolved"):
            continue
        if entry.get("fixed"):
            block = render_table(table, {}, source=True) if table else heading + show_text(item["raw"])
            parts.append(block)
            line += block.count("\n") + 2
            continue
        if table:
            if not all(key in accepted for key in (cell["id"] for cell in table["cells"] if not fixed_cell(cell["raw"]))):
                if not any(cell["id"] in accepted for cell in table["cells"]):
                    continue
            block = render_table(table, translations)
            target_line = line
            if bilingual:
                original = render_table(table, translations, source=True)
                target_line += original.count("\n") + 2
                block = original + "\n\n" + block
            parts.append(block)
            line += block.count("\n") + 2
            for cell in table["cells"]:
                if cell["id"] in accepted:
                    slot = compiled["slots"][cell["id"]]
                    row = cell["row"]
                    at = target_line + (row if row > 1 else 0)
                    aligned_row(cell["id"], slot, translations[cell["id"]], f"line {at}, col {cell['col']}")
            continue
        ids = entry.get("slot_ids", [])
        if not any(key in translations for key in ids):
            continue
        source = show_text(" ".join(u["text"] for u in entry["items"]))
        values = [translations.get(key, "〔未译〕") for key in ids]
        block = heading + " ".join(values)
        target_line = line
        if bilingual:
            location = " → ".join(location_text(u["path"], u["locator"]) for u in entry["items"])
            original = f"**{item['id']} · {location}**\n\n{heading}{source}\n\n"
            target_line += original.count("\n")
            block = original + block
        parts.append(block)
        line += block.count("\n") + 2
        for key, text in zip(ids, values):
            if key in accepted:
                aligned_row(key, compiled["slots"][key], translations[key], f"line {target_line}")
            target_line += text.count("\n")
    markdown = "\n\n".join(parts) + ("\n" if parts else "")
    tex_docs = {}
    if tex:
        for source in index["sources"]:
            if "template" not in source:
                continue
            text = source["template"]
            previous_start = len(text)
            for start, end, translation in sorted(replacements.get(source["path"], ()), reverse=True):
                if end > previous_start:
                    raise ValueError("overlapping LaTeX translation spans")
                text = text[:start] + translation + text[end:]
                previous_start = start
            tex_docs[source["path"]] = show_text(text)
    retained = [{key: entry["unit"][key] for key in ("source_id", "path", "locator", "id")}
                for entry in compiled["sequence"] if entry.get("fixed")]
    return {"markdown": markdown, "plain": re.sub(r"(?m)^#{1,6} +", "", markdown), "retained": retained,
            "latex": tex_docs, "alignment": aligned, "change_records": changes}
