#!/usr/bin/env python3
"""Align an edited manuscript to its source and audit evidence sentence by sentence."""
from __future__ import annotations

import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import Path
import re
import subprocess
import sys

sys.dont_write_bytecode = True
from analyze_manuscript_pro import (
    INDEX, emit, excerpt, fingerprint, fingerprint_json, locks, make_document, preflight_source,
    read_blocks, read_json, walk_sentences, work_file, workspace, write_json,
)

REPORT = "polish_audit.json"
TOKEN = re.compile(r"[A-Za-z0-9_]+|[\u3040-\u30ff\u3400-\u9fff]|[^\W\s]", re.UNICODE)
ANCHORS = ("sentence_id", "paragraph_id", "source_id", "section", "line", "page", "json_path",
           "docx_paragraph", "docx_cell")


class Audit:
    def __init__(self, limit):
        self.counts = Counter(error=0, warn=0, info=0)
        self.by_code = Counter()
        self.issues = []
        self.metrics = Counter(source_sentences=0, revised_sentences=0, aligned_sentences=0,
                               changed_sentences=0, change_records_valid=0, quotes_checked=0, quotes_valid=0)
        self.limit = limit

    def add(self, code, severity, at, **detail):
        self.counts[severity] += 1
        self.by_code[code] += 1
        if len(self.issues) < self.limit:
            self.issues.append({"code": code, "severity": severity, "at": at, **detail})

    def report(self, fingerprints):
        return {"ok": not self.counts["error"], "counts": dict(self.counts), "by_code": dict(self.by_code),
                "metrics": dict(self.metrics), "issues": self.issues,
                "omitted": sum(self.counts.values()) - len(self.issues), "inputs": fingerprints}


def normalized(text):
    return " ".join(text.split())


def at(row):
    return {key: row[key] for key in ANCHORS if key in row}


def snippet(text):
    return excerpt(text, 280)


def span(rows, paragraphs):
    first, last = rows[0], rows[-1]
    if first["paragraph_id"] != last["paragraph_id"]:
        return None
    paragraph = paragraphs[first["paragraph_id"]]
    return paragraph["text"][first["start"] - paragraph["start"]:last["end"] - paragraph["start"]]


def record_ids(row):
    ids = row.get("sentence_ids")
    if ids is None:
        ids = [row.get("sentence_id")]
    if not isinstance(ids, list) or not ids or not all(isinstance(item, str) and item for item in ids):
        return ()
    return tuple(ids)


def record_parts(row):
    return row.get("before", row.get("original")), row.get("after", row.get("revised"))


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def normalize_records(records, known, audit):
    indexed = {}
    for number, row in enumerate(records, 1):
        ids = record_ids(row) if isinstance(row, dict) else ()
        if not ids or any(item not in known for item in ids):
            audit.add("CHANGE_RECORD_MISMATCH", "error", {"record": number}, detail="Unknown or missing sentence ID.")
            continue
        if len(set(ids)) != len(ids) or any(item in indexed for item in ids):
            audit.add("CHANGE_RECORD_MISMATCH", "error", {"record": number}, detail="Overlapping sentence IDs.")
            continue
        for item in ids:
            indexed[item] = row
    return indexed


def revised_span(after, new, paragraphs, first_tokens, used, source):
    wanted = normalized(after)
    first = wanted.split(maxsplit=1)[0]
    starts = sorted(first_tokens.get(first, ()), key=lambda i: (new[i]["section"] != source["section"],
                                                               abs(i - source["ordinal"])))
    for start in starts:
        end = start
        while end < len(new) and end not in used and new[end]["paragraph_id"] == new[start]["paragraph_id"]:
            candidate = normalized(span(new[start:end + 1], paragraphs))
            if candidate == wanted:
                return tuple(range(start, end + 1))
            if not wanted.startswith(candidate + " "):
                break
            end += 1
    return ()


def filtered_rows(doc, section):
    return [dict(row, ordinal=number) for number, row in enumerate(walk_sentences(doc))
            if not section or section in row["section"].casefold()]


def similarity(left, right):
    old = TOKEN.findall(left.casefold())[:160]
    new = TOKEN.findall(right.casefold())[:160]
    return SequenceMatcher(None, old, new, autojunk=False).ratio()


def align(old, new, old_paragraphs, new_paragraphs, records, audit):
    original_ids = {row["sentence_id"]: i for i, row in enumerate(old)}
    first_tokens, exact = defaultdict(list), defaultdict(list)
    for j, row in enumerate(new):
        text = normalized(row["text"])
        exact[text].append(j)
        first_tokens[text.split(maxsplit=1)[0]].append(j)

    pairs, old_used, new_used = [], set(), set()
    for i, source in enumerate(old):
        sentence_id = source["sentence_id"]
        row = records.get(sentence_id)
        if not row or sentence_id != record_ids(row)[0]:
            continue
        ids = record_ids(row)
        indexes = tuple(original_ids.get(key, -1) for key in ids)
        before, after = record_parts(row)
        shape_ok = all(nonempty(value) for value in (before, after, row.get("edit_type"), row.get("reason")))
        contiguous = indexes == tuple(range(i, i + len(ids)))
        if not shape_ok or not contiguous or span([old[k] for k in indexes], old_paragraphs) != before:
            audit.add("CHANGE_RECORD_MISMATCH", "error", at(source),
                      detail="Record needs exact before text, contiguous IDs, after, edit_type and reason.")
            continue
        match = revised_span(after, new, new_paragraphs, first_tokens, new_used, source)
        if not match or span([new[k] for k in match], new_paragraphs) != after:
            audit.add("CHANGE_RECORD_MISMATCH", "error", at(source), detail="Record after differs from the saved revision.")
            continue
        pairs.append((indexes, match, True))
        old_used.update(indexes)
        new_used.update(match)
        audit.metrics["change_records_valid"] += 1

    for i, source in enumerate(old):
        if i in old_used:
            continue
        available = (j for j in exact.get(normalized(source["text"]), ()) if j not in new_used)
        j = min(available, default=None, key=lambda j: (source["section"] != new[j]["section"], abs(i - j), j))
        if j is not None:
            pairs.append(((i,), (j,), False))
            old_used.add(i)
            new_used.add(j)

    # Estimate a local window from exact/record matches. Text similarity never certifies equivalence.
    anchored = sorted((left[0], right[0]) for left, right, _ in pairs)
    anchors = [i for i, _ in anchored]
    candidates = [j for j in range(len(new)) if j not in new_used]
    for i, source in enumerate(old):
        if i in old_used or not candidates:
            continue
        position = bisect_left(anchors, i)
        nearby = anchored[max(0, position - 1):position + 1]
        nearest = min(nearby, key=lambda pair: abs(i - pair[0]), default=(i, i))
        center = bisect_left(candidates, nearest[1] + i - nearest[0])
        window = candidates[max(0, center - 7):center + 8]
        ranked = [(similarity(source["text"], new[j]["text"]), source["section"] == new[j]["section"], j)
                  for j in window if j not in new_used]
        if ranked:
            score, _, j = max(ranked, key=lambda item: (item[0], item[1], -abs(item[2] - i), -item[2]))
            if score >= 0.43:
                pairs.append(((i,), (j,), False))
                old_used.add(i)
                new_used.add(j)

    for i, row in enumerate(old):
        if i not in old_used:
            audit.add("SENTENCE_MISSING", "error", at(row), before=snippet(row["text"]))
    for j, row in enumerate(new):
        if j not in new_used:
            audit.add("SENTENCE_ADDED", "warn", at(row), after=snippet(row["text"]))
    return sorted(pairs)


def protections(text):
    items = locks(text)
    numeric = [(row["value"], row["normalized_unit"], row["operator"]) for row in items["quantities"]]
    numeric.extend(("identifier", name) for name in items["identifiers"])
    references = [("cite", re.sub(r"\s+", "", item)) for item in items["citations"]]
    references.extend(("reference", row["key"]) for row in items["references"])
    references.extend(("formula", item.replace("\r\n", "\n")) for item in items["formulas"])
    hedges = [(key, row["cue"].casefold()) for key in ("hedge", "assertion", "scope", "causality", "significance")
              for row in items[key]]
    return {"NUMERIC_DRIFT": numeric, "REF_FORMULA_DRIFT": references, "HEDGE_SHIFT": hedges,
            "NEGATION_SHIFT": [row["cue"].casefold() for row in items["negation"]]}


def compare_protections(before, after, anchor, audit):
    for code, old in before.items():
        new = after[code]
        left, right = Counter(old), Counter(new)
        if left != right:
            severity = "error" if code in {"NUMERIC_DRIFT", "REF_FORMULA_DRIFT"} else "warn"
            audit.add(code, severity, anchor, removed=list((left - right).items())[:12],
                      added=list((right - left).items())[:12])
        elif code == "NUMERIC_DRIFT" and old != new:
            audit.add("NUMERIC_ORDER_REVIEW", "warn", anchor, detail="Check the quantity-to-object mapping after reordering.")


def read_glossary(path, audit):
    if path is None:
        audit.add("GLOSSARY_UNAVAILABLE", "warn", {}, detail="No locked glossary was supplied.")
        return [], []
    glossary = read_json(path.read_bytes())
    if not isinstance(glossary, dict) or not isinstance(glossary.get("terms"), list):
        raise ValueError("glossary must contain a terms array")
    exceptions = glossary.get("exceptions", [])
    if not isinstance(exceptions, list):
        raise ValueError("glossary exceptions must be an array")
    rules, known_ids = [], set()
    for item in glossary["terms"]:
        if not isinstance(item, dict) or not nonempty(item.get("preferred")):
            raise ValueError("each term needs a preferred spelling")
        name = item.get("id", item["preferred"])
        if not nonempty(name) or name in known_ids:
            raise ValueError("term IDs must be unique and nonempty")
        known_ids.add(name)
        for key in ("accepted", "variants"):
            if not isinstance(item.get(key, []), list) or not all(nonempty(value) for value in item.get(key, [])):
                raise ValueError(f"term {key} must be an array of nonempty strings")
        section = item.get("section", "")
        sensitive = item.get("case_sensitive", True)
        if not isinstance(section, str) or type(sensitive) is not bool:
            raise ValueError("term section must be a string and case_sensitive must be boolean")
        accepted = [item["preferred"], *item.get("accepted", [])]
        forms = set(accepted + item.get("variants", []))
        patterns = []
        for form in sorted(forms, key=lambda word: (-len(word), word)):
            pattern = re.escape(form)
            if form.isascii():
                pattern = r"(?<![\w-])" + pattern + r"(?![\w-])"
            patterns.append(pattern)
        rules.append({"id": name, "preferred": item["preferred"], "forms": {form.casefold() for form in forms},
                      "accepted": set(accepted if sensitive else (form.casefold() for form in accepted)),
                      "section": section.casefold(), "sensitive": sensitive,
                      "pattern": re.compile("|".join(patterns), re.I)})
    valid = []
    for item in exceptions:
        if (not isinstance(item, dict) or not isinstance(item.get("term"), str) or item["term"] not in known_ids
                or not all(nonempty(item.get(key)) for key in ("sentence_id", "variant", "reason"))
                or "quote" in item and not nonempty(item["quote"])):
            audit.add("TERM_EXCEPTION_INVALID", "warn", {},
                      detail="An exception needs a known term ID, source sentence ID, variant and reason.")
        else:
            valid.append(item)
    return rules, valid


def term_issues(text, original, revised, rules, exceptions, audit):
    anchor = at(original or revised)
    section = revised["section"].casefold()
    active = [rule for rule in rules if not rule["section"] or rule["section"] == section]
    ownership = Counter(form for rule in active for form in rule["forms"])
    seen, exempt = set(), {item["term"]: [] for item in exceptions}
    for item in exceptions:
        exempt[item["term"]].append(item)
    for rule in active:
        for match in rule["pattern"].finditer(text):
            form = match[0]
            key = (rule["id"], form)
            if key in seen:
                continue
            accepted = form if rule["sensitive"] else form.casefold()
            if ownership[form.casefold()] > 1:
                audit.add("GLOSSARY_CONFLICT", "warn", anchor, term=rule["id"], observed=form)
                seen.add(key)
            elif accepted not in rule["accepted"]:
                allowed = next((item for item in exempt.get(rule["id"], ()) if item["variant"] == form
                                and ("quote" not in item or covers_match(text, item["quote"], match))), None)
                if allowed:
                    audit.add("TERM_EXCEPTION", "info", anchor, term=rule["id"], observed=form, reason=allowed["reason"])
                else:
                    audit.add("TERM_INCONSISTENT", "error", anchor, term=rule["id"], observed=form,
                              preferred=rule["preferred"])
                    seen.add(key)


def covers_match(text, quote, match):
    return any(found.start() <= match.start() and match.end() <= found.end()
               for found in re.finditer(re.escape(quote), text))


def audit_document(source, revised, records, section, rules, exceptions, audit):
    old, new = filtered_rows(source, section), filtered_rows(revised, section)
    old_paragraphs = {p["paragraph_id"]: p for p in source["paragraphs"]}
    new_paragraphs = {p["paragraph_id"]: p for p in revised["paragraphs"]}
    audit.metrics["source_sentences"] += len(old)
    audit.metrics["revised_sentences"] += len(new)
    pairs = align(old, new, old_paragraphs, new_paragraphs, records, audit)
    target_ids, furthest = {}, -1
    for left, right, has_record in pairs:
        originals, revisions = [old[i] for i in left], [new[j] for j in right]
        before, after = span(originals, old_paragraphs), span(revisions, new_paragraphs)
        anchor = at(originals[0])
        audit.metrics["aligned_sentences"] += len(left)
        if right[0] < furthest or originals[0]["section_no"] and revisions[0]["section_no"] and (
                originals[0]["section_no"] != revisions[0]["section_no"]):
            audit.add("ORDER_MISMATCH", "error", anchor, revised_at=at(revisions[0]))
        furthest = max(furthest, right[-1])
        if normalized(before) != normalized(after):
            audit.metrics["changed_sentences"] += len(left)
            if not has_record:
                audit.add("CHANGE_RECORD_GAP", "error", anchor, before=snippet(before), after=snippet(after))
            compare_protections(protections(before), protections(after), anchor, audit)
        for j in right:
            target_ids[j] = originals
    for j, row in enumerate(new):
        origins = target_ids.get(j, ())
        ids = {item["sentence_id"] for item in origins}
        term_issues(row["text"], origins[0] if origins else None, row, rules,
                    [item for item in exceptions if item["sentence_id"] in ids], audit)

    if not section:
        old_sections = [row["title"] for row in source["sections"]]
        new_sections = [row["title"] for row in revised["sections"]]
        if old_sections != new_sections:
            drift = Counter(old_sections) == Counter(new_sections) or len(old_sections) > len(new_sections)
            audit.add("ORDER_MISMATCH" if drift else "HEADING_REVIEW", "error" if drift else "warn",
                      {"source_id": source["source_id"]}, before=old_sections[:12], after=new_sections[:12])


class Quotes:
    def __init__(self, index):
        self.catalog = {row["source_id"]: row for row in index["sources"]}
        self.paragraphs = [p for doc in index["documents"] for p in doc["paragraphs"]]
        self.sentences = {row["sentence_id"]: row for doc in index["documents"] for row in walk_sentences(doc)}
        self.indexed = {p["source_id"] for p in self.paragraphs}
        self.references = {}

    def reference_blocks(self, source):
        identifier = source["source_id"]
        if identifier not in self.references:
            self.references[identifier] = []
            try:
                raw = preflight_source(Path(source["file"])).read_bytes()
                if fingerprint(raw)["sha256"] == source["sha256"]:
                    self.references[identifier] = [
                        {"text": text, "source_id": identifier, "line": 1, **origin}
                        for text, origin in read_blocks(raw, source["format"])
                    ]
            except (OSError, ValueError, RuntimeError, ImportError, subprocess.SubprocessError):
                pass
        return self.references[identifier]

    def candidates(self, locator):
        source_id, path = locator.get("source_id"), locator.get("path")
        sentence = locator.get("sentence_id")
        paragraph = locator.get("paragraph_id")
        keys = ("section", "page", "docx_paragraph", "docx_cell", "json_path")
        if sentence is not None:
            rows = [self.sentences[sentence]] if isinstance(sentence, str) and sentence in self.sentences else []
        else:
            rows = self.paragraphs[:]
            if paragraph is None and (source_id or path):
                for key, source in self.catalog.items():
                    if key not in self.indexed and (source_id == key or path in (source["path"], source["file"])):
                        rows.extend(self.reference_blocks(source))
        for row in rows:
            source = self.catalog[row["source_id"]]
            if (source_id is not None and source_id != row["source_id"]
                    or path is not None and path not in (source["path"], source["file"])
                    or paragraph is not None and paragraph != row.get("paragraph_id")
                    or any(key in locator and locator[key] != row.get(key) for key in keys)):
                continue
            yield row

    def check(self, quote, locator, audit, label):
        audit.metrics["quotes_checked"] += 1
        rows = list(self.candidates(locator))
        line = locator.get("line")
        supplied = any(key in locator for key in (*ANCHORS, "path"))
        exact = []
        if nonempty(quote) and supplied:
            pattern = re.compile(re.escape(quote))
            for row in rows:
                for match in pattern.finditer(row["text"]):
                    actual_line = row["line"] + row["text"].count("\n", 0, match.start())
                    if line is None or type(line) is int and line == actual_line:
                        exact.append(row)
                        if len(exact) > 1:
                            break
        if len(exact) == 1:
            audit.metrics["quotes_valid"] += 1
            return
        nearby = rows or list(self.sentences.values())
        closest = max(nearby, key=lambda row: similarity(str(quote), row["text"]), default=None)
        audit.add("QUOTE_MISMATCH", "error", locator, record=label, quote=snippet(str(quote)),
                  detail="Quote must occur verbatim at one source location.",
                  nearest={"at": at(closest), "text": snippet(closest["text"])} if closest else None)


def quote_rows(value):
    if isinstance(value, dict):
        if "quote" in value:
            yield value
        for key, item in value.items():
            if key != "anchor":
                yield from quote_rows(item)
    elif isinstance(value, list):
        for item in value:
            yield from quote_rows(item)


def check_quotes(index, sources, records, audit):
    checker = Quotes(index)
    for label, rows in (("sources", sources), ("change_records", records)):
        for row in quote_rows(rows):
            locator = {key: row[key] for key in (*ANCHORS, "path", "unit_id") if key in row}
            if isinstance(row.get("anchor"), dict):
                locator.update({key: value for key, value in row["anchor"].items()
                                if key in (*ANCHORS, "path", "unit_id")})
            if isinstance(locator.get("unit_id"), str):
                unit = locator.pop("unit_id")
                locator.setdefault("sentence_id" if unit.startswith("S") else "paragraph_id", unit)
            checker.check(row["quote"], locator, audit, label)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--work-dir", type=Path, default=Path("/app/work"))
    cli.add_argument("--index", type=Path)
    cli.add_argument("--polished", type=Path, action="append", default=[])
    cli.add_argument("--result", "--result-json", type=Path)
    cli.add_argument("--text-field", help="Top-level result field with inline revised text")
    cli.add_argument("--text-format", choices=("md", "txt", "tex"), default="md")
    cli.add_argument("--records", "--change-records", type=Path)
    cli.add_argument("--records-field", default="change_records")
    cli.add_argument("--sources-field", default="sources")
    cli.add_argument("--glossary", type=Path)
    cli.add_argument("--section")
    cli.add_argument("--report", type=Path)
    cli.add_argument("--max-issues", type=int, default=80)
    args = cli.parse_args()
    if bool(args.polished) == bool(args.text_field) or args.text_field and not args.result:
        cli.error("supply --polished file(s) or --result with --text-field")
    if args.max_issues < 1:
        cli.error("--max-issues must be positive")
    try:
        work = workspace(args.work_dir)
        index_file = args.index or work / INDEX
        default_glossary = work / "glossary.json"
        glossary = args.glossary or (default_glossary if default_glossary.is_file() else None)
        for path in (index_file, glossary, args.result, args.records, *args.polished):
            if path is not None:
                preflight_source(path)
        index_raw = index_file.read_bytes()
        index = read_json(index_raw)
        sources = index["documents"]
        if not sources:
            raise ValueError("the index contains no source manuscripts")
        protected = [index_file, glossary, args.result, args.records, *args.polished,
                     *(Path(row["file"]) for row in index["sources"])]
        report_path = work_file(work, args.report or work / REPORT, protected)
        result = read_json(args.result.read_bytes()) if args.result else {}
        record_data = read_json(args.records.read_bytes()) if args.records else result
        records = record_data.get(args.records_field, []) if isinstance(record_data, dict) else record_data
        if not isinstance(result, dict) or not isinstance(records, list):
            raise ValueError("result must be an object and the selected change records must be an array")
        fingerprints = {"index": fingerprint(index_raw), "revisions": [],
                        "result_fields": {args.records_field: fingerprint_json(records)}}
        if args.sources_field in result:
            fingerprints["result_fields"][args.sources_field] = fingerprint_json(result[args.sources_field])
        if glossary:
            fingerprints["glossary"] = fingerprint(glossary.read_bytes())
        if args.text_field:
            text = result.get(args.text_field)
            if not isinstance(text, str):
                raise ValueError(f"missing inline manuscript field {args.text_field!r}")
            revised_inputs = [(args.text_field, args.text_format, text.encode("utf-8"))]
        else:
            revised_inputs = [(path.name, path.suffix.lower().lstrip("."), path.read_bytes()) for path in args.polished]
        audit = Audit(args.max_issues)
        known_ids = {row["sentence_id"] for doc in sources for row in walk_sentences(doc)}
        indexed_records = normalize_records(records, known_ids, audit)
        rules, exceptions = read_glossary(glossary, audit)
        revisions = []
        for name, kind, raw in revised_inputs:
            entry = {"name": name, **fingerprint(raw)}
            if args.text_field:
                entry["field"] = args.text_field
            fingerprints["revisions"].append(entry)
            revisions.append(make_document(read_blocks(raw, kind), kind, name, Counter(), None))
        if len(revisions) != len(sources):
            audit.add("MANUSCRIPT_COUNT_MISMATCH", "error", {}, source_count=len(sources), revised_count=len(revisions))
        section = (args.section or "").casefold()
        for number, source in enumerate(sources):
            revised = revisions[number] if number < len(revisions) else {"sections": [], "paragraphs": []}
            audit_document(source, revised, indexed_records, section, rules, exceptions, audit)
        if not audit.metrics["source_sentences"]:
            audit.add("AUDIT_SCOPE_EMPTY", "error", {}, section=args.section)
        check_quotes(index, result.get(args.sources_field, []), records, audit)
        report = audit.report(fingerprints)
        write_json(report_path, report)
        emit({"ok": report["ok"], "counts": report["counts"], "by_code": report["by_code"],
              "metrics": report["metrics"], "report": str(report_path)})
        return int(not report["ok"])
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, ImportError, subprocess.SubprocessError, re.error) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
