#!/usr/bin/env python3
"""Assemble a language review and verify the saved manuscript and result."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from difflib import SequenceMatcher
import hashlib
import json
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True

from analyze_manuscript import VERSION, file_snapshot, structural_json
from polish_core import (CAPS, META, RUNTIME_FIELDS, STATUSES, abbreviation_definitions,
                         atomic_write, canonical, contract_problems, invariants, issue,
                         latex_errors, normalize_contract, project_contract, read_json, segment)

AUDIT = "polish_audit.json"
LOG = "revision_log.md"
RESULT = "result.json"
INDEX = "manuscript_index.json"
COMMIT = "polish_commit.json"
LOCKS = {"quantities": "QUANTITY_CHANGED", "citations": "CITATION_CHANGED", "references": "REFERENCE_CHANGED"}
RUNTIME = {"case_id", "status", "sources", "change_records", "output_contract", "artifacts", "counts", "stage"}
HEDGE_INFLECTION = {
    variant: forms[0] for forms in (
        ("suggest", "suggests", "suggested"), ("appear", "appears", "appeared"),
        ("seem", "seems", "seemed"), ("prove", "proves", "proved"),
        ("demonstrate", "demonstrates", "demonstrated", "demonstrating"),
        ("confirm", "confirms", "confirmed"),
    ) for variant in forms
}


def json_object(path):
    value = read_json(path)
    if not isinstance(value, dict):
        raise ValueError(f"Expected a JSON object in {path}")
    return value


def contains_replacement(value):
    if isinstance(value, str):
        return "\ufffd" in value
    if isinstance(value, dict):
        return any(contains_replacement(k) or contains_replacement(v) for k, v in value.items())
    if isinstance(value, list):
        return any(contains_replacement(v) for v in value)
    return False


def revision_inputs(paths):
    entries, fields, uncertainty = [], {}, []
    for path in paths:
        data = read_json(path)
        if contains_replacement(data):
            raise ValueError(f"U+FFFD in revision input {path}")
        rows = data.get("revisions") if isinstance(data, dict) else data
        if not isinstance(rows, list):
            raise ValueError(f"Expected revisions array in {path}")
        if isinstance(data, dict):
            values = data.get("result_fields", {})
            if not isinstance(values, dict):
                raise ValueError("result_fields must be an object")
            conflict = [key for key in fields.keys() & values.keys() if fields[key] != values[key]]
            if conflict:
                raise ValueError(f"Conflicting result_fields in {path}: {', '.join(sorted(conflict))}")
            fields.update(values)
            notes = data.get("uncertainty", [])
            if not isinstance(notes, list):
                raise ValueError("uncertainty must be an array")
            uncertainty.extend(notes)
        entries.extend(rows)
    return entries, fields, uncertainty


def location(units):
    unit = units[0]
    return {key: unit[key] for key in ("sentence_id", "source_id", "section", "line_start", "page", "json_path")
            if key in unit} | {"line_end": units[-1]["line_end"]}


def explicit_edits(documents, rows):
    by_id = {unit["sentence_id"]: (doc, position) for doc in documents
             for position, unit in enumerate(doc["units"])}
    by_block, used = defaultdict(list), set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("sentence_id"), str):
            raise ValueError("Each revision must have a sentence_id")
        primary = row["sentence_id"]
        ids = row.get("sentence_ids", [primary])
        if (not isinstance(ids, list) or not ids or ids[0] != primary or
                any(not isinstance(key, str) or key not in by_id for key in ids)):
            raise ValueError(f"Unknown or invalid sentence ID(s) for {primary}")
        doc, start = by_id[primary]
        units = doc["units"][start:start + len(ids)]
        if ([unit["sentence_id"] for unit in units] != ids or
                any(unit["block"] != units[0]["block"] for unit in units)):
            raise ValueError(f"Use contiguous source sentences in one block for {primary}")
        if used.intersection(ids):
            raise ValueError(f"Overlapping revisions at {primary}")
        used.update(ids)
        for key in ("original", "revised", "edit_type", "reason"):
            if not isinstance(row.get(key), str) or (key != "revised" and not row[key].strip()):
                raise ValueError(f"Expected {key} in {primary}")
        block_no = units[0]["block"]
        left, right = units[0]["start"], units[-1]["end"]
        original = doc["blocks"][block_no]["text"][left:right]
        if original != row["original"]:
            raise ValueError(f"Original text differs from the source at {primary}")
        if original != row["revised"]:
            by_block[(doc["source_id"], block_no)].append({
                **location(units), "sentence_ids": ids, "original": original, "revised": row["revised"],
                "edit_type": row["edit_type"], "reason": row["reason"], "start": left, "end": right,
            })
    return by_block


def auto_edits(old, new, units, extension):
    """Align exact unchanged sentences, then review unequal-length replacements as spans."""
    if old == new:
        return []
    new_units = segment(new, extension)
    matcher = SequenceMatcher(None, [canonical(u["original_text"]) for u in units],
                              [canonical(u["original_text"]) for u in new_units], autojunk=False)
    records = []

    def add(before, after, anchor=None):
        if not (before or after):
            return
        original = old[before[0]["start"]:before[-1]["end"]] if before else ""
        revised = new[after[0]["start"]:after[-1]["end"]] if after else ""
        if original == revised:
            return
        refs = before or [anchor]
        info = location(refs)
        if not before:
            info["anchor_relation"] = "near"
        if canonical(original) == canonical(revised):
            kind, reason = "spacing", "Whitespace differs in the aligned span."
        elif re.sub(r"[\W_]+", "", original) == re.sub(r"[\W_]+", "", revised):
            kind, reason = "punctuation", "Punctuation or spacing differs in the aligned span."
        else:
            kind = "wording" if len(before) == len(after) == 1 else "sentence_structure"
            reason = (
                f"Text differs in the aligned span ({len(before)} source unit(s), {len(after)} revised unit(s)). "
                "The editor's linguistic rationale requires confirmation."
            )
        records.append({**info, "sentence_ids": [u["sentence_id"] for u in before],
                        "original": original, "revised": revised, "edit_type": kind, "reason": reason})

    for tag, i, j, left, right in matcher.get_opcodes():
        if tag == "equal" or j - i == right - left:
            for before, after in zip(units[i:j], new_units[left:right]):
                add([before], [after])
        else:
            add(units[i:j], new_units[left:right], units[min(i, len(units) - 1)])
    if not records:
        records.append({**location(units[:1]), "sentence_ids": [units[0]["sentence_id"]],
                        "original": old, "revised": new, "edit_type": "spacing",
                        "reason": "Only separators, blank lines or boundary whitespace differ."})
    return records


def set_leaf(payload, path, value):
    if not path:
        return value
    parent = payload
    for key in path[:-1]:
        parent = parent[key]
    parent[path[-1]] = value
    return payload


def raw_blocks(doc, path):
    if doc["extension"] == "json":
        payload = read_json(path)
        if contains_replacement(payload):
            raise ValueError(f"U+FFFD in polished input {path}")
        blocks = list(structural_json(payload))
        if [b["json_path"] for b in blocks] != [b["json_path"] for b in doc["blocks"]]:
            raise ValueError(f"The JSON manuscript text locations differ from the source in {path}")
        expected = deepcopy(doc["json_payload"])
        for block in blocks:
            expected = set_leaf(expected, block["json_path"], block["text"])
        if json.dumps(expected, sort_keys=True, ensure_ascii=False) != json.dumps(payload, sort_keys=True, ensure_ascii=False):
            raise ValueError(f"JSON fields outside the indexed manuscript text changed in {path}")
        return [b["text"] for b in blocks]
    raw = path.read_bytes().decode("utf-8-sig")
    if doc["extension"] != "pdf":
        return [raw]
    blocks = raw.split("\f")
    if len(blocks) != len(doc["blocks"]):
        raise ValueError(f"Keep the original PDF page breaks (form feeds) in {path}, or use --revisions")
    return blocks


def changed_tokens(before, after):
    return dict(Counter(before) - Counter(after)), dict(Counter(after) - Counter(before))


def edit_distance(first, second):
    """Exact normalized Levenshtein distance using row differences as bitsets."""
    if not first or not second:
        return float(first != second)
    if len(first) > len(second):
        first, second = second, first
    bits = defaultdict(int)
    for i, char in enumerate(first):
        bits[char] |= 1 << i
    top = 1 << (len(first) - 1)
    positive, negative, distance = -1, 0, len(first)
    for char in second:
        equal = bits[char]
        vertical = equal | negative
        horizontal = (((equal & positive) + positive) ^ positive) | equal
        plus = negative | ~(horizontal | positive)
        minus = positive & horizontal
        distance += bool(plus & top) - bool(minus & top)
        plus = (plus << 1) | 1
        minus <<= 1
        positive = minus | ~(vertical | plus)
        negative = plus & vertical
    return distance / len(second)


def compare_revision(record, extension, errors, warnings):
    original, revised = record["original"], record["revised"]
    before, after = invariants(original, extension), invariants(revised, extension)
    loc = {name: record[name] for name in ("sentence_id", "source_id", "section", "page", "json_path")
           if name in record}
    for category, code in LOCKS.items():
        missing, added = changed_tokens(before[category], after[category])
        if missing or added:
            errors.append(issue(code, f"Protected {category} changed within the aligned source span",
                                removed=missing, added=added, **loc))
        elif before[category] != after[category]:
            warnings.append(issue("PROTECTED_TOKEN_ORDER", f"Order of {category} changed. Check each attachment.",
                                  **loc))
    if before["formulas"] != after["formulas"]:
        warnings.append(issue("FORMULA_REVIEW", "Check the meaning and placement of the changed formula span.", **loc))
    for kind, old_words in before["hedges"].items():
        new_words = after["hedges"][kind]
        old_lemmas = [HEDGE_INFLECTION.get(word, word) for word in old_words]
        new_lemmas = [HEDGE_INFLECTION.get(word, word) for word in new_words]
        if old_lemmas != new_lemmas:
            code = {"causality": "CAUSALITY_REVIEW", "scope": "SCOPE_REVIEW"}.get(kind, "HEDGE_STRENGTH")
            warnings.append(issue(code, f"Review {kind} wording in context.",
                                  before=old_words, after=new_words, **loc))
    if before["negation"] or after["negation"]:
        warnings.append(issue("NEGATION_SCOPE", "Check the predicate and conditions governed by the negation.",
                              before=before["negation"], after=after["negation"], **loc))
    distance = edit_distance(canonical(original), canonical(revised))
    if distance > 0.60:
        warnings.append(issue("LARGE_REWRITE", "Normalized Levenshtein distance exceeds 60%.",
                              distance=round(distance, 3), **loc))


def load_glossary(path):
    if path is None:
        return [], None
    data = read_json(path)
    if contains_replacement(data):
        raise ValueError(f"U+FFFD in glossary {path}")
    rows = data.get("terms") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        raise ValueError("Glossary must be an array or an object with a terms array")
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("canonical"), str) or not row["canonical"].strip():
            raise ValueError("Glossary entries require a nonempty canonical term")
        aliases = row.get("aliases", [])
        if not isinstance(aliases, list) or any(not isinstance(item, str) or not item.strip() for item in aliases):
            raise ValueError("Glossary aliases must be nonempty strings")
        if "abbreviation" in row and (not isinstance(row["abbreviation"], str) or not row["abbreviation"].strip()):
            raise ValueError("Glossary abbreviations must be nonempty strings")
    return rows, {"path": str(path.resolve()), **file_snapshot(path)[1]}


def term_pattern(term):
    return re.compile(r"(?<![A-Za-z0-9])" + re.escape(term) + r"(?![A-Za-z0-9])"
                      if term.isascii() else re.escape(term))


def abbreviation_checks(parts, glossary, origin):
    # A glossary supplies an expected long form. Forms observed in the draft also
    # count, so a definition removed during editing is visible using the source.
    original_terms = defaultdict(set)
    for definition in abbreviation_definitions(origin):
        original_terms[definition["abbreviation"]].add(canonical(definition["term"]).casefold())
    for item in glossary:
        if item.get("abbreviation"):
            original_terms[item["abbreviation"]].add(canonical(item["canonical"]).casefold())
    defined, cited, late = defaultdict(set), set(), set()
    for text, loc in parts:
        definitions = {row["offset"]: row for row in abbreviation_definitions(text)}
        for match in CAPS.finditer(text):
            word = match[0]
            if match.start() in definitions:
                defined[word].add(canonical(definitions[match.start()]["term"]).casefold())
            if word in original_terms and word not in defined and word not in cited:
                late.add(word)
                yield issue("ABBREVIATION_FIRST_USE", "Review the first occurrence of the abbreviation.",
                            abbreviation=word, **loc)
            cited.add(word)
    for acronym in sorted(defined.keys() | late):
        meanings = defined[acronym]
        if len(meanings) > 1 or (meanings and original_terms[acronym] and not meanings <= original_terms[acronym]):
            yield issue("ABBREVIATION_DRIFT", "Review differing expansions of the abbreviation.",
                        abbreviation=acronym, before=sorted(original_terms[acronym]), after=sorted(meanings))


def terminology_checks(parts, glossary, origin):
    owners = defaultdict(set)
    terms = []
    for row in glossary:
        preferred = row["canonical"]
        for term in set([preferred, *row.get("aliases", []), *([row["abbreviation"]] if row.get("abbreviation") else [])]):
            owners[term.casefold()].add(preferred)
        terms.extend((term, preferred) for term in row.get("aliases", []) if term != preferred)
    for alias, forms in sorted(owners.items()):
        if len(forms) > 1:
            yield issue("GLOSSARY_CONFLICT", "One glossary form maps to multiple preferred terms.",
                        alias=alias, canonical=sorted(forms))
    for term, preferred in sorted(set(terms)):
        if len(owners[term.casefold()]) > 1:
            continue
        alias, target = term_pattern(term), term_pattern(preferred)
        seen = []
        for value, loc in parts:
            if any(not any(m.start() <= a.start() and a.end() <= m.end() for m in target.finditer(value))
                   for a in alias.finditer(value)):
                seen.append(loc)
        if seen:
            yield issue("TERM_DRIFT", "The glossary alias remains in the manuscript.",
                        alias=term, preferred=preferred, locations=seen[:12], occurrences=len(seen))
    yield from abbreviation_checks(parts, glossary, origin)


def parts_for_checks(blocks, source_id):
    for block, value in blocks:
        for unit in segment(value, block["format"]):
            if unit["editable"]:
                yield unit["original_text"], {
                    "source_id": source_id, "section": unit["section"] or block.get("section", ""),
                    "line_start": unit["line_start"],
                    **{key: block[key] for key in ("page", "json_path") if key in block},
                }


def render(doc, texts):
    if doc["extension"] == "json":
        payload = deepcopy(doc["json_payload"])
        for block, text in zip(doc["blocks"], texts):
            payload = set_leaf(payload, block["json_path"], text)
        return json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if doc["extension"] == "pdf":
        return "\f".join(texts)
    return ("\ufeff" if doc["bom"] else "") + texts[0]


def render_log(records):
    lines = ["# 逐句修改说明 / Sentence-level revision log", ""]
    if not records:
        lines += ["本次稿件未发生文本修改。", ""]
    for row in records:
        anchor = "/".join(row["sentence_ids"]) or row["sentence_id"] + " (near)"
        if "page" in row:
            anchor += f" · p. {row['page']}"
        if "json_path" in row:
            anchor += " · " + json.dumps(row["json_path"], ensure_ascii=False)
        lines += [f"## {anchor}", "", f"- 原稿位置 · {row['section'] or '正文'} · "
                  f"{row['line_start']}–{row['line_end']}", f"- 修改类型 · {row['edit_type']}",
                  f"- 修改理由 · {row['reason']}", ""]
        for label, key in (("原句 / Original", "original"), ("改句 / Revised", "revised")):
            value = row[key]
            fence = "~" * max([3] + [len(m[0]) + 1 for m in re.finditer(r"~+", value)])
            lines += [label, "", fence, value, fence, ""]
    return "\n".join(lines)


def build_documents(documents, entries, raw_paths, glossary):
    errors, warnings, records, artifacts, evidence = [], [], [], {}, {}
    edits = explicit_edits(documents, entries)
    for position, doc in enumerate(documents):
        source_id, extension = doc["source_id"], doc["extension"]
        polished = raw_blocks(doc, raw_paths[position]) if raw_paths else None
        blocks = []
        grouped_units = defaultdict(list)
        for unit in doc["units"]:
            grouped_units[unit["block"]].append(unit)
        evidence[source_id] = []
        for idx, block in enumerate(doc["blocks"]):
            original = block["text"]
            text = original
            if polished is not None:
                text = polished[idx]
                block_records = auto_edits(original, text, grouped_units[idx], block["format"]) if grouped_units[idx] else []
                if not grouped_units[idx] and text.strip():
                    raise ValueError(f"Draft adds text to an unmapped block in {source_id}")
            else:
                block_records = sorted(edits[source_id, idx], key=lambda row: row["start"])
                for row in reversed(block_records):
                    text = text[:row["start"]] + row["revised"] + text[row["end"]:]
                for row in block_records:
                    del row["start"], row["end"]
            for row in block_records:
                compare_revision(row, block["format"], errors, warnings)
            # The audit maps all detected source invariants, including unchanged sentences.
            for unit in grouped_units[idx]:
                tokens = {key: unit["invariants"][key] for key in (*LOCKS, "formulas")
                          if unit["invariants"][key]}
                if tokens:
                    evidence[source_id].append({**location([unit]), "invariants": tokens})
            for detail in latex_errors(text, block["format"]):
                errors.append(issue("LATEX_BALANCE", detail, source_id=source_id, block=idx))
            records.extend(block_records)
            blocks.append((block, text))
        output_extension = "txt" if extension == "pdf" else extension
        suffix = "" if position == 0 else f"_{source_id}"
        content = render(doc, [text for _, text in blocks])
        if not any(text.strip() for _, text in blocks):
            errors.append(issue("EMPTY_MANUSCRIPT", "The editable output contains no manuscript text.", source_id=source_id))
        if "\ufffd" in content:
            errors.append(issue("U_FFFD", "U+FFFD in polished manuscript.", source_id=source_id))
        parts = list(parts_for_checks(blocks, source_id))
        for value, loc in parts:
            phrases = [match[0] for match in META.finditer(value)]
            if phrases:
                warnings.append(issue("META_PROSE", "Review process-oriented language in the manuscript.",
                                      matches=phrases, **loc))
        warnings.extend(terminology_checks(parts, glossary, "\n".join(b["text"] for b in doc["blocks"])))
        artifacts[f"polished_manuscript{suffix}.{output_extension}"] = (source_id, content)
    return artifacts, evidence, records, errors, warnings


def mapped_fields(artifacts, texts, records, glossary):
    outputs = list(artifacts["manuscripts"])
    primary = outputs[0]["path"]
    primary_text = texts[primary][1]
    return {
        "polished_manuscript": primary_text, "polished_text": primary_text,
        "polished_manuscript_path": primary, "manuscript_path": primary,
        "revision_log": artifacts["revision_log"], "revision_log_path": artifacts["revision_log"],
        "polish_audit": artifacts["polish_audit"], "polish_audit_path": artifacts["polish_audit"],
        "sentence_revisions": records, "revisions": records, "edit_log": records,
        "terminology_table": glossary, "glossary": glossary,
        "artifact_paths": [entry["path"] for entry in outputs] + [LOG, AUDIT],
    }


def verify_saved(work, out, index):
    errors = []
    result = json_object(out / RESULT)
    index_bytes, _ = file_snapshot(work / INDEX)
    commit = json_object(work / COMMIT)
    if commit.get("index_sha256") != hashlib.sha256(index_bytes).hexdigest():
        errors.append(issue("INDEX_CHANGED", "The saved bundle belongs to a different manuscript index."))
    if not isinstance(result.get("case_id"), str) or not result["case_id"].strip():
        errors.append(issue("CASE_ID_MISSING", "result.json requires a nonempty case_id."))
    if result.get("case_id") != index["case_id"]:
        errors.append(issue("CASE_ID_MISMATCH", "result.json case_id differs from the indexed input."))
    status = result.get("status")
    if not isinstance(status, str) or status not in STATUSES or result.get("stage") != "verified_bundle":
        errors.append(issue("RESULT_STATE", "result.json must identify a completed artifact bundle and valid status."))
    if contains_replacement(result):
        errors.append(issue("U_FFFD", "U+FFFD in result.json."))
    expected_fields = commit["runtime"]
    for key in sorted(RUNTIME | expected_fields.keys()):
        if key not in result or result[key] != expected_fields.get(key):
            errors.append(issue("RESULT_FIELD_MISMATCH", "Field differs from the saved bundle.", field=key))
    if not isinstance(result.get("uncertainty"), list):
        errors.append(issue("RESULT_FIELD_MISMATCH", "uncertainty must be an array.", field="uncertainty"))
    for name, expected in commit["artifacts"].items():
        path = out / name
        try:
            raw, actual = file_snapshot(path)
            if actual != expected:
                errors.append(issue("ARTIFACT_CHANGED", "Rebuild to audit the edited artifact.", path=name))
            if "\ufffd" in raw.decode("utf-8"):
                errors.append(issue("U_FFFD", "U+FFFD in saved artifact.", path=name))
            if path.suffix == ".json":
                if contains_replacement(read_json(path)):
                    errors.append(issue("U_FFFD", "U+FFFD in saved JSON artifact.", path=name))
            elif name.startswith("polished_manuscript"):
                errors.extend(issue("LATEX_BALANCE", detail, path=name)
                              for detail in latex_errors(raw.decode("utf-8"), path.suffix[1:]))
        except (OSError, ValueError) as exc:
            errors.append(issue("ARTIFACT_UNREADABLE", str(exc), path=name))
    warnings, violations = contract_problems(result, index["output_contract"])
    audit = json_object(out / AUDIT)
    for key in ("warnings", "errors"):
        if not isinstance(audit.get(key), list):
            errors.append(issue("AUDIT_SCHEMA", f"{key} must be an array."))
    if isinstance(audit.get("warnings"), list):
        warnings = audit["warnings"] + [row for row in warnings if row not in audit["warnings"]]
    if audit.get("errors"):
        errors.append(issue("AUDIT_FAILED", "The saved audit lists unresolved hard errors."))
    return result, warnings, errors + violations


def check_index(work, case_path):
    index = json_object(work / INDEX)
    if (index.get("version") != VERSION or not isinstance(index.get("case_id"), str)
            or not index["case_id"].strip() or not {"documents", "output_contract", "sources",
                                                   "warnings", "errors"} <= index.keys()):
        raise ValueError("The index is missing case_id or other runtime fields. Re-run the analyzer.")
    if case_path:
        original = json_object(case_path)
        if (original.get("case_id"), original.get("output_contract")) != (index["case_id"], index["output_contract"]):
            raise ValueError("case_id or output_contract differs from the original case.")
    for source in index["sources"]:
        _, fingerprint = file_snapshot(Path(source["path"]))
        if any(source[key] != value for key, value in fingerprint.items()):
            raise ValueError(f"Source bytes changed since indexing: {source['path']}")
    return index


def compact_records(records):
    if not records:
        return []
    return [{"artifact": LOG, "count": len(records), "example_sentence_id": records[0]["sentence_id"]}]


def assemble(args, index, work, out):
    documents = [doc for doc in index["documents"] if doc["target"]]
    if not documents:
        raise ValueError("No readable selected manuscript. Resolve the input in analyze_manuscript.py.")
    if args.polished and len(args.polished) != len(documents):
        raise ValueError("Supply one --polished file per indexed target, in target order.")
    rows, desired, notes = revision_inputs(args.revisions or [])
    if args.contract_values:
        desired.update(json_object(args.contract_values))
    if contains_replacement(desired):
        raise ValueError("U+FFFD in contract values.")
    glossary, glossary_fingerprint = load_glossary(args.glossary)
    texts, evidence, records, errors, warnings = build_documents(documents, rows, args.polished, glossary)
    desired = {key: value for key, value in desired.items() if key not in RUNTIME_FIELDS}
    if index["errors"]:
        notes.extend(index["errors"])
    output_warnings, _ = contract_problems({}, index["output_contract"])
    warnings += index["warnings"] + output_warnings
    if any(w["code"] in {"PDF_PAGE_UNREADABLE", "SOURCE_U_FFFD"} for w in index["warnings"]):
        notes += [w for w in index["warnings"] if w["code"] in {"PDF_PAGE_UNREADABLE", "SOURCE_U_FFFD"}]
    if args.partial:
        notes.append(issue("REVIEW_IN_PROGRESS", "The editor marked this revision as a partial delivery."))
    if args.polished and records:
        notes.append(issue("RATIONALE_CONFIRMATION", "Full-text mode infers edit types and describes textual differences. "
                           "The editor should confirm the linguistic rationale."))
    if output_warnings:
        notes.extend(output_warnings)
    if warnings:
        notes.append(issue("REVIEW_WARNINGS", f"{len(warnings)} non-blocking warning(s) in {AUDIT}."))
    if any(doc["extension"] == "pdf" for doc in documents):
        notes.append(issue("PDF_TEXT_ONLY", "Editable PDF-derived text follows extraction order. Check page layout against the original."))
    if contains_replacement(records) or contains_replacement(notes) or contains_replacement(index["sources"]):
        errors.append(issue("U_FFFD", "U+FFFD in evidence, revision records or uncertainty."))
    schema, _ = normalize_contract(index["output_contract"])
    include_details = "change_records" in schema.fields
    artifacts = {
        "manuscripts": [{"source_id": source_id, "path": name} for name, (source_id, _) in texts.items()],
        "revision_log": LOG, "polish_audit": AUDIT,
    }
    result = {
        "case_id": index["case_id"],
        "status": "partial" if (args.partial or index["errors"] or output_warnings or
                                any(w["code"] in {"PDF_PAGE_UNREADABLE", "SOURCE_U_FFFD"} for w in index["warnings"]))
        else "success",
        "stage": "verified_bundle", "sources": index["sources"], "output_contract": index["output_contract"],
        "uncertainty": notes, "change_records": records if include_details else compact_records(records),
        "artifacts": artifacts, "counts": {"manuscripts": len(texts), "sentences": sum(len(d["units"]) for d in documents),
                                          "revisions": len(records), "warnings": len(warnings)},
    }
    available = mapped_fields(artifacts, texts, records, glossary)
    project_contract(result, index["output_contract"], {**available, **desired})
    _, contract_errors = contract_problems(result, index["output_contract"])
    errors.extend(contract_errors)
    if contains_replacement(result):
        errors.append(issue("U_FFFD", "U+FFFD in result.json."))
    audit = {"case_id": index["case_id"], "status": "failed" if errors else result["status"],
             "counts": result["counts"], "warnings": warnings, "errors": errors,
             "glossary": glossary, "glossary_input": glossary_fingerprint, "source_invariants": evidence,
             "revisions": records}
    if errors:
        atomic_write(work / "polish_failed_audit.json", audit)
        return result, warnings, errors
    for name, (_, content) in texts.items():
        atomic_write(out / name, content, is_json=False)
    atomic_write(out / LOG, render_log(records), is_json=False)
    atomic_write(out / AUDIT, audit)
    atomic_write(work / COMMIT, {
        "index_sha256": file_snapshot(work / INDEX)[1]["sha256"],
        "artifacts": {name: file_snapshot(out / name)[1] for name in (*texts, LOG, AUDIT)},
        "runtime": {key: result[key] for key in sorted(RUNTIME | (available.keys() & result.keys()))},
    })
    atomic_write(out / RESULT, result)
    return verify_saved(work, out, index)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--revisions", type=Path, action="append", help="Sentence-level JSON. Repeat for batches.")
    mode.add_argument("--polished", type=Path, action="append", help="Complete candidate file. Repeat for multiple targets.")
    mode.add_argument("--verify-only", action="store_true", help="Read the saved bundle and run the final gate.")
    parser.add_argument("--case-json", type=Path)
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--glossary", type=Path)
    parser.add_argument("--contract-values", type=Path)
    parser.add_argument("--partial", action="store_true")
    args = parser.parse_args()
    work = args.work_dir or Path("/app/work" if args.case_json else "work")
    out = args.out_dir or Path("/app/output" if args.case_json else "output")
    try:
        index = check_index(work, args.case_json)
        result, warnings, errors = (
            verify_saved(work, out, index) if args.verify_only else assemble(args, index, work, out)
        )
    except (KeyError, IndexError, OSError, TypeError, ValueError) as exc:
        result, warnings, errors = {}, [], [issue("INVALID_INPUT_OR_BUNDLE", str(exc))]
    summary = {"status": "failed" if errors else result.get("status"), "case_id": result.get("case_id"),
               "warnings": warnings[:40], "errors": errors[:40]}
    for name, rows in (("warnings", warnings), ("errors", errors)):
        if len(rows) > 40:
            summary[f"{name}_total"] = len(rows)
    print(json.dumps(summary, ensure_ascii=False))
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
