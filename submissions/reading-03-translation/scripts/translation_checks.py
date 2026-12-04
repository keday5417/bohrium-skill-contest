"""Mechanical audits tied to the source index."""
from collections import Counter, defaultdict
from difflib import SequenceMatcher
import re

from source_index import UNIT
from translation_batches import CODE, EXPONENT, MISSING, NUMBER, fixed_cell, without_literals

NUMBER_RE = re.compile(NUMBER)
HAN = re.compile(r"[\u3400-\u9fff]")
ENGLISH = re.compile(r"\b[A-Za-z]+(?:[-’'][A-Za-z]+)*\b")
DASH = r"[\s\u002d\u2010-\u2015]+"
CUES = {
    "NEGATION_SCOPE": r"not always|not necessarily|not all|no evidence (?:of|that)|cannot exclude|"
                      r"failed to detect|not significantly|only|unless",
    "HEDGING": r"may|might|could|suggest(?:s|ed|ing)?|partially|possibly|appears?|consistent with|likely",
    "CAUSALITY": r"correlat(?:ed|ion|es)|associat(?:ed|ion|es)|caus(?:e|ed|es|al)|indicates?|because",
    "PERCENTAGE_POINTS": r"percentage[- ]points?|pp",
    "PAIRING": r"respectively|compared with|relative to|whereas|although|despite|at (?:least|most)",
}


def issue(code, severity, detail, loc=None, **extra):
    loc = loc or {}
    anchor = {key: loc[key] for key in ("source_id", "path", "locator") if key in loc}
    if "id" in loc:
        anchor["unit_id"] = loc["id"]
    return {"code": code, "severity": severity, "detail": detail, **anchor, **extra}


def term_re(forms, exact=False):
    alternatives = []
    for form in sorted(set(forms), key=lambda word: (-len(word), word)):
        body = DASH.join(re.escape(word) for word in re.split(DASH, form.strip()))
        left = r"(?<![A-Za-z0-9_])" if re.match(r"[A-Za-z0-9_]", form) else ""
        right = r"(?![A-Za-z0-9_])" if re.search(r"[A-Za-z0-9_]$", form) else ""
        alternatives.append(left + body + right)
    return re.compile("|".join(alternatives) or r"(?!)", 0 if exact else re.I)


def glossary_terms(entries):
    if isinstance(entries, dict):
        entries = [{"source": key, "target": val} for key, val in entries.items()]
    terms = {}
    for n, entry in enumerate(entries, 1):
        if not isinstance(entry, dict):
            raise ValueError("glossary entries must be objects")
        key = entry.get("term_id", f"T{n:03d}")
        forms = entry.get("source_forms", entry.get("source"))
        forms = [forms] if isinstance(forms, str) else forms
        aliases = entry.get("accepted_targets", [])
        target = entry.get("target")
        if (not isinstance(key, str) or key in terms or not isinstance(forms, list) or not forms
            or not isinstance(aliases, list) or not all(isinstance(x, str) and x.strip()
                                                        for x in [*forms, *aliases, target])):
            raise ValueError(f"invalid glossary entry {key!r}")
        terms[key] = {**entry, "term_id": key, "source_forms": forms, "target": target,
                      "accepted_targets": aliases}
    return list(terms.values())


def glossary_hits(slots, terms):
    hits, packet, first = {}, {}, {}
    patterns = [(term, term_re(term["source_forms"], term.get("case_sensitive"))) for term in terms]
    for key, slot in slots.items():
        candidates = []
        for term, pattern in patterns:
            range_ids = term.get("unit_ids")
            if range_ids and not ({key, slot["parent"]} & set(range_ids)):
                continue
            for match in pattern.finditer(slot["raw"]):
                if not any(a < match.end() and match.start() < b
                           for a, b in (p["span"] for p in slot["protected"])):
                    candidates.append((match.start(), match.end(), match[0], term))
        stop = 0
        short = {}
        for start, end, word, term in sorted(candidates, key=lambda hit: (hit[0], -hit[1])):
            if start < stop:
                continue
            tid = term["term_id"]
            first.setdefault(tid, {"unit_id": key, "source_id": slot["source_id"], "locator": slot["locator"]})
            hits.setdefault(key, []).append((term, [start, end], word))
            short[tid] = {"term_id": tid, "source_forms": [word], "target": term["target"],
                          "accepted_targets": term["accepted_targets"]}
            stop = end
        if short:
            packet[key] = list(short.values())
    return hits, [{**t, **({"first_anchor": first[t["term_id"]]} if t["term_id"] in first else {})}
                  for t in terms], packet


def exceptions_at(entries, hits):
    result, findings = {}, []
    for entry in entries:
        key, tid, span, reason = (entry.get(k) for k in ("unit_id", "term_id", "source_span", "reason")
                                  ) if isinstance(entry, dict) else (None, None, None, None)
        matches = [positions for term, positions, word in hits.get(key, ()) if term["term_id"] == tid
                   and (positions == span or word == span)] if isinstance(key, str) else []
        if len(matches) == 1 and isinstance(reason, str) and reason.strip():
            result[(key, tid, *matches[0])] = entry
        else:
            findings.append(issue("TERM_EXCEPTION_INVALID", "warn", "identify one term occurrence and its reason",
                                  unit_id=key, term_id=tid, source_span=span))
    return result, findings


def signature(text):
    without_units = UNIT.sub(lambda match: "%" if match[0] == "%" else " ", text)
    units = [u.translate(EXPONENT).replace("^", "").replace("−", "-") for u in UNIT.findall(text)]
    return Counter(NUMBER_RE.findall(without_units)), Counter(MISSING.findall(text)), Counter(units)


def table_shape(table):
    rows = defaultdict(list)
    for cell in table["cells"]:
        rows[cell["row"]].append(cell)
    occupied, widths = {}, set()
    try:
        for row, cells in sorted(rows.items()):
            pos = 1
            for cell in cells:
                while occupied.get(pos, 0) >= row:
                    pos += 1
                cols, height = int(cell.get("colspan", 1)), int(cell.get("rowspan", 1))
                if not 1 <= cols <= 1000 or not 1 <= height <= len(rows) - row + 1:
                    return False
                for col in range(pos, pos + cols):
                    if occupied.get(col, 0) >= row:
                        return False
                    occupied[col] = row + height - 1
                pos += cols
            columns = [col for col, through in occupied.items() if through >= row]
            if not columns or len(columns) != max(columns):
                return False
            widths.add(len(columns))
    except (ValueError, TypeError):
        return False
    return len(widths) == 1


def check_cell(cell, value, language):
    raw = cell["raw"]
    if not isinstance(value, str):
        return "TABLE_CELL_MISSING", "cell has no accepted text"
    if (fixed_cell(raw) and raw != value) or signature(raw) != signature(value):
        return "TABLE_VALUE", f"cell value, missing marker or unit changed: {raw!r} → {value!r}"
    if cell["role"] == "header" and not fixed_cell(raw):
        before, after = map(without_literals, (raw, value))
        language = language.casefold()
        expected = (language.startswith(("zh", "chinese")) and ENGLISH.search(before)
                    or language.startswith("en") and HAN.search(before))
        if expected and re.sub(r"\W+", "", before).casefold() == re.sub(r"\W+", "", after).casefold():
            if not CODE.fullmatch(before.strip()):
                return "TABLE_HEADER_UNTRANSLATED", f"header remains {raw!r}"
    return None


def verify_tables(tables, targets, target_language):
    checked = mismatches = 0
    findings = []
    for table in tables:
        if not table_shape(table):
            findings.append(issue("TABLE_SHAPE", "error", "inconsistent row or column geometry", table,
                                  unit_id=table["table_id"]))
        by_value = defaultdict(list)
        for cell in table["cells"]:
            by_value[cell["raw"]].append(cell["id"])
        for cell in table["cells"]:
            key = cell["id"]
            if key not in targets:
                continue
            checked += 1
            failure = check_cell(cell, targets[key], target_language)
            if failure:
                mismatches += 1
                code, detail = failure
                others = [k for k in by_value.get(targets[key], ()) if k != key]
                if code == "TABLE_VALUE" and others:
                    code, detail = "TABLE_VALUE_SWAPPED", detail + "; also occurs at " + ", ".join(others)
                findings.append(issue(code, "error", detail, cell))
    return findings, {"table_cells_checked": checked, "table_cells_mismatched": mismatches}


def verify_quotes(index, claims):
    evidence = defaultdict(list)
    for record in [*index["units"], *(c for t in index["tables"] for c in t["cells"])]:
        evidence[record["source_id"]].append((record, record.get("evidence", record["raw"])))
    confirmed, findings = [], []
    for claim in claims:
        fields = {k: claim.get(k) for k in ("source_id", "locator", "quote", "unit_id")} if isinstance(claim, dict) else {}
        source_id, locator, quote, key = (fields.get(k) for k in ("source_id", "locator", "quote", "unit_id"))
        if not isinstance(source_id, str) or not isinstance(locator, dict) or not locator or not isinstance(quote, str) or not quote.strip():
            findings.append(issue("QUOTE_INVALID", "error", "require source ID, structured locator and quote", **fields))
            continue
        span = claim.get("source_span")
        local, elsewhere, matches = [], [], []
        for rec, raw in evidence[source_id]:
            if quote in raw:
                elsewhere.append((rec, raw))
            there = rec["locator"]
            if (key and key != rec["id"]) or any(
                k not in there or type(there[k]) is not type(v) or there[k] != v for k, v in locator.items()
            ):
                continue
            local.append((rec, raw))
            if (span is None and quote in raw) or (
                isinstance(span, list) and len(span) == 2 and all(type(n) is int for n in span)
                and 0 <= span[0] < span[1] <= len(raw) and raw[span[0]:span[1]] == quote
            ):
                matches.append(rec)
        exact = [row for row in matches if row["locator"] == locator] or matches
        if len(exact) == 1 and (len(local) == 1 or exact[0]["locator"] == locator):
            row = exact[0]
            confirmed.append({**claim, "path": row["path"], "locator": row["locator"], "unit_id": row["id"]})
        else:
            near = max(elsewhere or local or evidence[source_id], default=None,
                       key=lambda pair: SequenceMatcher(None, quote[:400], pair[1][:800]).ratio())
            hint = {"nearest_quote": near[1][:280], "nearest_locator": near[0]["locator"]} if near else {}
            code = "QUOTE_WRONG_LOCATION" if elsewhere and not matches else "QUOTE_MISMATCH"
            findings.append(issue(code, "error", "no unique verbatim match at this anchor", **fields, **hint))
    return confirmed, findings


def read_previous(index, slots, plan):
    if plan["operation"] != "revise":
        return {}, []
    old = index["assets"].get("previous")
    if not old:
        return {}, [issue("PREVIOUS_MISSING", "error", "revision requires the actual old translation")]
    lookup, gaps = {}, []
    lines = old["text"].splitlines(keepends=True)
    for key, slot in slots.items():
        at = plan["previous_map"].get(key)
        if not isinstance(at, dict):
            gaps.append(issue("PREVIOUS_UNMAPPED", "error", "map this slot to old translation lines", slot))
            continue
        start, end = at.get("line"), at.get("end_line", at.get("line"))
        if type(start) is not int or type(end) is not int or not 1 <= start <= end <= len(lines):
            raise ValueError(f"invalid previous translation line range at {key}")
        before = "".join(lines[start - 1:end]).strip()
        reason = at.get("reason")
        if not before or not isinstance(reason, str) or not reason.strip():
            raise ValueError(f"old text and a reason are required at {key}")
        lookup[key] = {"before": before, "path": old["path"], "locator": {"line": start, "end_line": end},
                       "reason": reason}
    return lookup, gaps


def prose_checks(slot, value, language):
    source, target = map(without_literals, (slot["raw"], value))
    en, han = len(ENGLISH.findall(source)), len(HAN.findall(target))
    if (slot["kind"] == "paragraph" and language.casefold().startswith(("zh", "chinese"))
        and en >= 80 and len(HAN.findall(source)) < en / 3 and han < en):
        yield issue("BODY_COMPRESSION", "warn", "English prose below one Han character per word", slot,
                    han=han, english_words=en, ratio=round(han / en, 4))
    for code, cues in CUES.items():
        for match in list(re.finditer(r"\b(?:" + cues + r")\b", source, re.I))[:3]:
            yield issue(code, "warn", "check the relationship in the source sentence", slot, cue=match[0],
                        evidence=source[max(0, match.start()-50):match.end()+80].strip())
    if Counter(NUMBER_RE.findall(source)) != Counter(NUMBER_RE.findall(target)):
        yield issue("PROSE_NUMBERS", "warn", "check values, units and measurement owners", slot)


def review(index, compiled, accepted, plan, hits, prior_findings=()):
    slots = compiled["slots"]
    tables = [entry["table"] for entry in compiled["sequence"] if entry.get("table")]
    values = {key: row["text"] for key, row in accepted.items()}
    for table in tables:
        for cell in table["cells"]:
            if fixed_cell(cell["raw"]) or table["table_id"] in compiled["fixed"]:
                values[cell["id"]] = cell["raw"]
    language = plan["target_language"]
    findings, counts = verify_tables(tables, values, language)
    quotes, failures = verify_quotes(index, plan["quotes"])
    exceptions, term_errors = exceptions_at(plan["term_exceptions"], hits)
    findings.extend([*failures, *term_errors, *prior_findings])
    consistent = exempt = 0
    for key, entry in accepted.items():
        slot, text = slots[key], entry["text"]
        if not slot.get("cell"):
            findings.extend(prose_checks(slot, text, language))
        available = {}
        for term, span, word in hits.get(key, ()):
            tid = term["term_id"]
            exception = exceptions.get((key, tid, *span))
            variant = exception.get("observed_variant", "") if exception else None
            if isinstance(variant, str) and variant in text:
                exempt += 1
                findings.append(issue("TERM_EXCEPTION", "info", exception["reason"], slot, term_id=tid, source_span=span))
                continue
            if exception:
                findings.append(issue("TERM_EXCEPTION_INVALID", "warn", "recorded variant is absent", slot,
                                      term_id=tid, source_span=span))
            if tid not in available:
                forms = [term["target"], *term["accepted_targets"]]
                available[tid] = len(term_re(forms).findall(text))
            if available[tid]:
                consistent += 1
                available[tid] -= 1
            else:
                findings.append(issue("TERM_VARIANT", "warn", "confirm term or its anchored exception", slot,
                                      term_id=tid, source_span=span, source_form=word, expected=term["target"]))
    gaps = [*index["gaps"], *compiled["issues"]]
    findings.extend(issue(g["code"], "warn", g["detail"], g) for g in gaps)
    findings.extend(issue("OCR_TRANSCRIPTION", "warn", "compare OCR with the physical page", note)
                    for note in index["notes"] if note["code"] == "OCR_USED")
    for finding in findings:
        if finding["severity"] != "warn":
            continue
        for resolution in plan["checked"]:
            if not isinstance(resolution, dict):
                continue
            keys = ("code", "unit_id") if finding.get("unit_id") else ("code", "source_id", "locator")
            if all(resolution.get(k) == finding.get(k) for k in keys) and resolution.get("reason"):
                finding["reviewed"] = resolution["reason"]
                break
    required = [gap for gap in gaps if gap.get("required", True)]
    pending = [{"unit_id": key, "path": s["path"], "locator": s["locator"]} for key, s in slots.items()
               if key not in accepted]
    summary = {"expected_units": len(slots), "translated_units": len(accepted), "unresolved_units": len(pending),
               "verbatim_units": len(compiled["fixed"]), "required_gaps": len(required), **counts,
               "protected_expected": sum(len(s["protected"]) for s in slots.values()),
               "protected_restored": sum(len(slots[key]["protected"]) for key in accepted),
               "term_occurrences": sum(map(len, hits.values())), "term_consistent": consistent,
               "term_exceptions": exempt, "quotes_checked": len(plan["quotes"]), "quotes_mismatched": len(failures),
               "qa_errors": sum(f["severity"] == "error" for f in findings),
               "qa_warnings": sum(f["severity"] == "warn" for f in findings)}
    return {"self_check": summary, "findings": findings, "gaps": required, "pending": pending,
            "confirmed_quotes": quotes}
