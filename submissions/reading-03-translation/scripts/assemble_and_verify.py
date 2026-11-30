#!/usr/bin/env python3
"""Assemble the current translation batches and verify the saved deliverables."""
import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import sys

sys.dont_write_bytecode = True

from translation_contract import (RUNTIME_FIELDS, STATUSES, atomic_write, contract_problems,
                                  contract_violations, file_fingerprint, issue, normalize_contract,
                                  project_contract, read_json)
from translation_integrity import (alignment_markdown_problems, character_problems, markup_problems,
                                   table_cell)
from translation_tokens import (capture, compile_glossary, infer_language, qualifier_problems,
                                sentence_review_problems, terminology_problems, token_problems)


FILES = {"alignment_md": "bilingual_alignment.md", "alignment_json": "bilingual_alignment.json",
         "glossary": "glossary.json", "audit": "translation_audit.json"}
PRESERVABLE = {"reference", "formula", "metadata", "table_row", "footnote", "code"}
TRANSLATION_STATES = {"translated", "preserved", "unresolved"}
TEXT_ALIASES = ("translation", "target_text", "translated_text")
ALIGNMENT_FIELDS = {"translations", "translation_units", "aligned_segments", "paragraphs",
                    "bilingual_alignment", "translation", "translated_text", "full_translation"}
SECTION_FIELDS = {"title": "title", "translated_title": "title", "abstract": "abstract",
                  "translated_abstract": "abstract"}
LOCATOR_FIELDS = ("source_id", "paragraph_index", "page", "page_end")


def args_for_cli():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--out-dir", type=Path, default=Path("/app/output"))
    parser.add_argument("--case-json", type=Path)
    parser.add_argument("--translated-json", type=Path, action="append",
                        help="ordered batch file; repeat for consecutive batches")
    parser.add_argument("--glossary", type=Path)
    parser.add_argument("--contract-values", type=Path, help="case-specific output fields")
    parser.add_argument("--source-notes", type=Path, help="unresolved source-level gaps")
    parser.add_argument("--verify-only", action="store_true")
    return parser.parse_args()


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def text(value):
    return isinstance(value, str) and bool(value.strip())


def locate(problem, unit):
    return {**problem, **{key: unit[key] for key in ("unit_id", "source_id", "paragraph_index", "page", "page_end")
                         if key in unit}}


def source_fingerprints(prepared):
    return {source["source_id"]: {key: source.get(key) for key in ("sha256", "bytes")}
            for source in prepared["sources"]}


def source_fingerprint_errors(prepared):
    for source in prepared["sources"]:
        location = {"source_id": source["source_id"], "path": source["path"]}
        try:
            current = file_fingerprint(Path(source["path"]))
        except OSError as exc:
            yield issue("SOURCE_FILE_UNAVAILABLE", str(exc), **location)
            continue
        if (type(source.get("bytes")) is not int or source["bytes"] != current["bytes"]
                or source.get("sha256") != current["sha256"]):
            yield issue("SOURCE_FINGERPRINT_MISMATCH", "Material bytes or SHA-256 differ from preparation",
                        recorded={key: source.get(key) for key in current}, actual=current, **location)


def load_prepared(work, case_path):
    prepared = read_json(work / "translation_units.json")
    if not isinstance(prepared, dict) or prepared.get("phase") != "prepared" or prepared.get("format_version") != 1:
        raise ValueError("Preparation is incomplete; run prepare_translation.py")
    required = {"case_id", "target_lang", "source_lang", "scope", "output_contract", "refused",
                "units", "issues", "sources"}
    if not required <= prepared.keys() or any(not isinstance(prepared[k], list)
                                               for k in ("units", "sources", "issues")):
        raise ValueError("Prepared manifest is missing required fields")
    if case_path:
        original = read_json(case_path)
        if not isinstance(original, dict) or (original.get("case_id"), original.get("output_contract")) != (
            prepared["case_id"], prepared["output_contract"]
        ):
            raise ValueError("case_id or output_contract differs from the prepared input")
    return prepared


def translations_from(paths):
    records, problems = [], []
    for path in paths:
        try:
            raw = read_json(path)
            entries = raw.get("translations") if isinstance(raw, dict) else raw
            if not isinstance(entries, list):
                raise ValueError("Expected an array or an object with a translations array")
            records.extend(entries)
        except (OSError, ValueError) as exc:
            problems.append(issue("TRANSLATIONS_UNREADABLE", str(exc), path=str(path)))
    return records, problems


def merge_records(units, entries):
    known = {item["unit_id"]: index for index, item in enumerate(units)}
    by_id, errors = {}, []
    last = -1
    for row_number, entry in enumerate(entries, 1):
        if not isinstance(entry, dict) or not text(entry.get("unit_id")):
            errors.append(issue("TRANSLATION_RECORD_INVALID", "Expected object with unit_id", row=row_number))
            continue
        identifier = entry["unit_id"]
        if identifier in by_id:
            errors.append(issue("DUPLICATE_TRANSLATION", "More than one translation for unit", unit_id=identifier))
            continue
        if identifier not in known:
            errors.append(issue("UNKNOWN_UNIT", "Translation unit not in prepared scope", unit_id=identifier))
            continue
        offset = known[identifier]
        unit = units[offset]
        if offset < last:
            errors.append(locate(issue("TRANSLATION_OUT_OF_ORDER", "Use prepared order in translation batches"), unit))
        last = offset
        for field in ("source_id", "paragraph_index", "page", "page_end", "source_text"):
            if field in entry and (field not in unit or type(entry[field]) is not type(unit[field])
                                   or entry[field] != unit[field]):
                errors.append(locate(issue("TRANSLATION_LOCATOR_MISMATCH", f"{field} differs from source",
                                           supplied=entry[field]), unit))
        translation = next((entry[key] for key in TEXT_ALIASES if key in entry), None)
        state = entry.get("translation_state", "translated" if text(translation) else "unresolved")
        rationale, reviews = entry.get("rationale"), entry.get("qualifier_reviews", {})
        notes = entry.get("uncertainty", [])
        if (any(key in entry and entry[key] != translation for key in TEXT_ALIASES)
                or translation is not None and not isinstance(translation, str)
                or not isinstance(state, str) or state not in TRANSLATION_STATES
                or rationale is not None and not isinstance(rationale, str)
                or not isinstance(notes, list) or any(not text(note) for note in notes)
                or not isinstance(reviews, dict) or any(not text(note) for note in reviews.values())):
            errors.append(locate(issue("TRANSLATION_RECORD_INVALID", "Invalid payload, rationale, uncertainty or review"), unit))
            continue
        by_id[identifier] = {"translation": translation, "translation_state": state,
                             "rationale": rationale, "qualifier_reviews": reviews,
                             "translation_uncertainty": notes}
    rows = [{**unit, **by_id.get(unit["unit_id"], {"translation": None, "translation_state": "unresolved",
                                                   "rationale": None, "qualifier_reviews": {},
                                                   "translation_uncertainty": []})}
            for unit in units]
    return rows, errors


def locator_errors(value, prepared):
    sources = {source["source_id"]: source for source in prepared["sources"]}
    units = {unit["unit_id"]: unit for unit in prepared["units"]}
    locators = {(unit["source_id"], unit["paragraph_index"]): unit for unit in units.values()}

    def walk(node, path, parent_source=None):
        if isinstance(node, list):
            for index, item in enumerate(node):
                yield from walk(item, f"{path}[{index}]", parent_source)
        elif isinstance(node, dict):
            has_locator = any(key in node for key in ("page", "page_end", "paragraph_index", "unit_id"))
            identifier, index = node.get("unit_id"), node.get("paragraph_index")
            unit = units.get(identifier) if isinstance(identifier, str) else None
            source_id = node.get("source_id", parent_source or (unit["source_id"] if unit else None))
            if ("paragraph_index" in node and isinstance(source_id, str) and type(index) is int
                    and identifier is None):
                unit = locators.get((source_id, index))
            invalid = has_locator and (
                not isinstance(source_id, str) or source_id not in sources or
                ("unit_id" in node and (not unit or source_id != unit["source_id"])) or
                ("paragraph_index" in node and (type(index) is not int or not unit or
                 unit["source_id"] != source_id or unit["paragraph_index"] != index)))
            if has_locator and not invalid and ("page" in node or "page_end" in node):
                first, last = node.get("page"), node.get("page_end", node.get("page"))
                count = sources[source_id].get("page_count")
                invalid = (type(first) is not int or type(last) is not int or type(count) is not int
                           or not 1 <= first <= last <= count or bool(unit and (
                               first != unit.get("page") or last != unit.get("page_end", unit.get("page")))))
            if invalid:
                yield issue("INVALID_LOCATOR", "Locator does not address this source or paragraph",
                            path=path, locator={key: node[key] for key in
                                                ("unit_id", "source_id", "paragraph_index", "page", "page_end")
                                                if key in node})
            for key, child in node.items():
                yield from walk(child, f"{path}.{key}", source_id)

    yield from walk(value, "$")


def audit_rows(prepared, rows, glossary, tokens, out):
    rules, errors = compile_glossary(glossary)
    warnings, gaps = [], []
    target = prepared["target_lang"]
    expected = prepared["units"]
    if len(rows) != len(expected):
        errors.append(issue("ALIGNMENT_COUNT_MISMATCH", "Expected one record for each prepared source unit"))
    if not rows:
        errors.append(issue("NO_SOURCE_UNITS", "No source units were recoverable for this scope"))
    if target not in {"en", "zh"} and rows:
        errors.append(issue("TARGET_LANGUAGE_UNRESOLVED", "Preparation lacks a supported target language"))
    seen = set()
    for unit, row in zip(expected, rows):
        if (not isinstance(row, dict) or row.get("unit_id") != unit["unit_id"] or
                any(key not in row or type(row[key]) is not type(value) or row[key] != value
                    for key, value in unit.items())):
            errors.append(locate(issue("ALIGNMENT_SOURCE_MISMATCH", "Alignment does not match the source unit and order"), unit))
            continue
        identifier = unit["unit_id"]
        if identifier in seen:
            errors.append(locate(issue("ALIGNMENT_DUPLICATE", "Repeated source ID in alignment"), unit))
        seen.add(identifier)
        translation, state = row.get("translation"), row.get("translation_state")
        rationale = row.get("rationale")
        for field, value in (("source_text", unit["source_text"]), ("translation", translation),
                             ("rationale", rationale)):
            if isinstance(value, str):
                errors.extend(locate({**problem, "field": field}, unit) for problem in (
                    *character_problems(value), *markup_problems(value, out)
                ))
        notes, reviewed = row.get("translation_uncertainty"), row.get("qualifier_reviews")
        if (not isinstance(state, str) or state not in TRANSLATION_STATES
                or not isinstance(notes, list) or any(not text(note) for note in notes)
                or not isinstance(reviewed, dict) or any(not text(note) for note in reviewed.values())):
            errors.append(locate(issue("ALIGNMENT_PAYLOAD_INVALID", "Invalid state or review fields"), unit))
            continue
        if not text(translation) or state == "unresolved":
            errors.append(locate(issue("MISSING_TRANSLATION", "Unit has no resolved translation"), unit))
        if notes:
            errors.extend(locate(issue("TRANSLATION_UNCERTAIN", note), unit) for note in notes)
        if not text(translation) or state == "unresolved":
            continue
        if not text(rationale):
            errors.append(locate(issue("RATIONALE_MISSING", "Record the key decision or what was preserved"), unit))
        source_text, source_lang = unit["source_text"], unit["source_lang"]
        if state == "preserved" and (translation != source_text or (
            unit["kind"] not in PRESERVABLE and source_lang not in {target, "und", "auto"}
        )):
            errors.append(locate(issue("PRESERVATION_INVALID", "Unchanged prose requires target language or preservable content"), unit))
        if state == "translated" and unit["kind"] not in PRESERVABLE and (
            translation == source_text and source_lang != target or
            infer_language(translation) not in {target, "mixed"} and source_lang not in {target, "und", "auto"}
        ):
            errors.append(locate(issue("TARGET_LANGUAGE_REVIEW", "Check whether this unit is translated into the target language"), unit))
        source_tokens = capture(source_text, unit["kind"])
        if tokens.get(identifier) != source_tokens:
            errors.append(locate(issue("PROTECTED_MANIFEST_MISMATCH", "Protected markers differ from the prepared source"), unit))
        errors.extend(locate(problem, unit) for problem in token_problems(unit, source_tokens, translation))
        if state != "preserved":
            errors.extend(locate(problem, unit) for problem in terminology_problems(source_text, translation, rules))
        if state != "preserved" and source_lang != target:
            direction = {"en": "zh", "zh": "en"}.get(target, source_lang)
            warnings.extend(locate(problem, unit) for problem in
                            sentence_review_problems(unit, translation, source_tokens, direction))
            for problem in qualifier_problems(source_text, translation, direction):
                review = reviewed.get(problem["cue"])
                warning = locate({**problem, "reviewed": bool(review)}, unit)
                if review:
                    warning["review"] = review
                else:
                    gaps.append(warning)
                warnings.append(warning)
    return errors, warnings, gaps


def markdown(alignment):
    row_lines = ["# 双语对照 / Bilingual alignment", "",
                 "| 单元 / Unit | 原文位置 / Locator | 原文 / Source | 译文 / Translation | 译法依据 / Rationale |",
                 "|---|---|---|---|---|"]
    for row in alignment["units"]:
        where = f"{row['source_id']} ¶{row['paragraph_index']} · {row['section']}"
        if "page" in row:
            span = str(row["page"])
            if row.get("page_end", row["page"]) != row["page"]:
                span += f"–{row['page_end']}"
            where += f" · p. {span}"
        translation = row["translation"]
        if row["translation_state"] == "unresolved" and translation:
            translation = f"⟦待核 / UNRESOLVED⟧ {translation}"
        rationale = row["rationale"] or "—"
        if row["translation_uncertainty"]:
            rationale += " · " + " / ".join(row["translation_uncertainty"])
        row_lines.append("| " + " | ".join(map(table_cell, (row["unit_id"], where, row["source_text"],
                                                             translation, rationale))) + " |")
    return "\n".join(row_lines) + "\n"


def supported_value(declaration, candidates):
    if not declaration:
        return candidates[0]
    for candidate in candidates:
        if not list(contract_violations(candidate, declaration)):
            return candidate
    return candidates[0]


def contract_values(prepared, rows, glossary, audit, result, custom):
    root, _ = normalize_contract(prepared["output_contract"])
    translated = [row for row in rows if text(row["translation"]) and row["translation_state"] != "unresolved"]
    titles = [row for row in translated if row["kind"] == "title"]
    abstracts = [row for row in translated if row["kind"] == "abstract"]
    groups = {"title": titles, "abstract": abstracts}
    alignment_map = {row["unit_id"]: row for row in rows}
    available = {
        **{key: supported_value(root.fields.get(key), [rows, alignment_map])
           for key in ("translations", "translation_units", "aligned_segments", "paragraphs")},
        "unit_count": len(rows), "translated_count": len(translated),
        "source_lang": prepared["source_lang"], "target_lang": prepared["target_lang"],
        "source_language": prepared["source_lang"], "target_language": prepared["target_lang"],
        "bilingual_alignment_path": FILES["alignment_md"], "alignment_path": FILES["alignment_json"],
        "glossary_path": FILES["glossary"], "translation_audit_path": FILES["audit"],
        "scope": prepared["scope"], "artifacts": FILES,
    }
    plain = "\n\n".join(row["translation"] for row in translated)
    for key in ("translation", "translated_text", "full_translation"):
        available[key] = supported_value(root.fields.get(key), [plain or None, rows, alignment_map])
    for key, items in groups.items():
        plain = "\n\n".join(row["translation"] for row in items)
        values = [plain or None, items[0] if len(items) == 1 else None, items,
                  {row["unit_id"]: row for row in items}]
        for alias in (key, f"translated_{key}"):
            available[alias] = supported_value(root.fields.get(alias), values)
    for key, values in {
        "bilingual_alignment": [rows, FILES["alignment_json"], alignment_map],
        "glossary": [glossary.get("entries", []), glossary, FILES["glossary"]],
        "translation_audit": [audit, FILES["audit"]],
    }.items():
        available[key] = supported_value(root.fields.get(key), values)
    project_contract(result, prepared["output_contract"], {**available, **custom})


def result_translation_errors(result, prepared, rows):
    by_id = {row["unit_id"]: row for row in rows}
    sources = {source["source_id"]: source for source in prepared["sources"]}
    scope = prepared["scope"].get("pages")
    errors = []

    def check_record(record, path, key=None):
        identifier = record.get("unit_id") if isinstance(record, dict) else None
        if not text(identifier):
            errors.append(issue("RESULT_UNIT_ID_REQUIRED", "Translation record needs an explicit unit_id", path=path))
            return None
        if identifier not in by_id or (key is not None and identifier != key):
            errors.append(issue("RESULT_UNIT_ID_INVALID", "Translation ID is outside the scope or differs from the map key",
                                path=path, unit_id=identifier))
            return identifier
        row = by_id[identifier]
        fields = [alias for alias in TEXT_ALIASES if alias in record]
        if not fields or any(record[alias] != row["translation"] for alias in fields):
            errors.append(issue("RESULT_TRANSLATION_MISMATCH", "Translation differs from audited alignment",
                                path=path, unit_id=identifier))
        if "source_text" in record and record["source_text"] != row["source_text"]:
            errors.append(issue("ALIGNMENT_SOURCE_MISMATCH", "Result source text differs from audited alignment",
                                path=path, unit_id=identifier))
        required = {"source_id", "page"} if "page" in row else set()
        if "page_end" in row:
            required.add("page_end")
        invalid = not required <= record.keys() or any(
            name in record and (name not in row or type(record[name]) is not type(row[name])
                                or record[name] != row[name]) for name in LOCATOR_FIELDS
        )
        if "page" in row:
            page, last = row["page"], row.get("page_end", row["page"])
            count = sources.get(row["source_id"], {}).get("page_count")
            invalid |= (type(page) is not int or type(last) is not int or type(count) is not int
                        or not 1 <= page <= last <= count
                        or bool(scope and not scope[0] <= page <= last <= scope[1]))
        if invalid:
            errors.append(issue("INVALID_LOCATOR", "Translation locator must match the prepared source and page scope",
                                path=path, unit_id=identifier))
        return identifier

    def check_collection(value, path, expected, singleton=False):
        if isinstance(value, list):
            actual = [check_record(record, f"{path}[{index}]") for index, record in enumerate(value)]
            matches = actual == expected
        elif isinstance(value, dict):
            if singleton and "unit_id" in value:
                matches = [check_record(value, path)] == expected
            else:
                actual = [check_record(record, f"{path}[{key}]", key) for key, record in value.items()]
                matches = len(actual) == len(expected) and set(actual) == set(expected)
        else:
            matches = False
        if not matches:
            errors.append(issue("RESULT_TRANSLATION_MISMATCH", "Translation coverage or order differs from audited alignment",
                                path=path))

    def walk(value, path):
        if isinstance(value, list):
            for index, item in enumerate(value):
                walk(item, f"{path}[{index}]")
        elif isinstance(value, dict):
            if any(alias in value and not isinstance(value[alias], (dict, list)) for alias in TEXT_ALIASES):
                check_record(value, path)
            else:
                for key, item in value.items():
                    walk(item, f"{path}.{key}")

    for key, value in result.items():
        if key in RUNTIME_FIELDS:
            continue
        path = f"$.{key}"
        if key == "translations" or key in ALIGNMENT_FIELDS and isinstance(value, (list, dict)):
            check_collection(value, path, list(by_id))
        elif key in SECTION_FIELDS and isinstance(value, (list, dict)):
            expected = [identifier for identifier, row in by_id.items()
                        if row["kind"] == SECTION_FIELDS[key] and row["translation_state"] != "unresolved"
                        and text(row["translation"])]
            check_collection(value, path, expected, singleton=True)
        else:
            if isinstance(value, str) and (key in ALIGNMENT_FIELDS or key in SECTION_FIELDS):
                errors.extend({**problem, "path": path} for problem in character_problems(value))
            walk(value, path)
    if "translations" not in result:
        errors.append(issue("RESULT_TRANSLATION_MISMATCH", "Result translations are missing", path="$.translations"))
    return errors


def status_for(prepared, rows, errors, gaps):
    if prepared["refused"]:
        return "refused"
    if not prepared["units"]:
        return "unverifiable"
    if (errors or gaps or any(item.get("blocking") for item in prepared["issues"]) or
            not any(text(row["translation"]) and row["translation_state"] != "unresolved" for row in rows)):
        return "partial"
    return "success"


def assemble(args):
    work = args.work_dir or (args.out_dir if (args.out_dir / "translation_units.json").is_file() else Path("/app/work"))
    out = args.out_dir
    prepared = load_prepared(work, args.case_json)
    out.mkdir(parents=True, exist_ok=True)
    source_paths = {Path(item["path"]).resolve() for item in prepared["sources"]}
    if source_paths & {(out / name).resolve() for name in ("result.json", *FILES.values())}:
        raise ValueError("Assembly outputs would overwrite a source material")
    inputs = args.translated_json or [work / "translations.json"]
    entries, input_errors = translations_from(inputs)
    rows, merge_errors = merge_records(prepared["units"], entries)
    input_errors.extend(merge_errors)
    try:
        glossary = read_json(args.glossary or work / "glossary.json")
        if not isinstance(glossary, dict):
            raise ValueError("Glossary must be an object")
    except (OSError, ValueError) as exc:
        glossary = {"locked": False, "entries": []}
        input_errors.append(issue("GLOSSARY_UNREADABLE", str(exc)))
    custom = {}
    custom_path = args.contract_values or work / "contract_values.json"
    if args.contract_values or custom_path.is_file():
        try:
            custom = read_json(custom_path)
            if not isinstance(custom, dict):
                raise ValueError("Case-specific values must be a JSON object")
        except (OSError, ValueError) as exc:
            custom = {}
            input_errors.append(issue("CONTRACT_VALUES_UNREADABLE", str(exc)))
    notes_path = args.source_notes or work / "source_notes.json"
    if args.source_notes or notes_path.is_file():
        try:
            notes = read_json(notes_path)
            if not isinstance(notes, list) or any(
                not isinstance(note, dict) or not text(note.get("detail"))
                or not text(note.get("source_id")) for note in notes
            ):
                raise ValueError("Expected an array of source notes with source_id and detail")
            if not {note["source_id"] for note in notes} <= {source["source_id"] for source in prepared["sources"]}:
                raise ValueError("Source note uses an unknown source_id")
            input_errors.extend(locator_errors(notes, prepared))
            input_errors.extend({**note, "code": "SOURCE_NOTE_UNRESOLVED"} for note in notes)
        except (OSError, ValueError) as exc:
            input_errors.append(issue("SOURCE_NOTES_UNREADABLE", str(exc)))
    tokens = read_json(work / "protected_tokens.json")
    input_errors.extend(source_fingerprint_errors(prepared))
    quality_errors, warnings, gaps = audit_rows(prepared, rows, glossary, tokens, out)
    alignment = {"case_id": prepared["case_id"], "source_lang": prepared["source_lang"],
                 "target_lang": prepared["target_lang"], "scope": prepared["scope"], "units": rows}
    rendered = markdown(alignment)
    markdown_path = out / FILES["alignment_md"]
    atomic_write(out / FILES["alignment_json"], alignment)
    atomic_write(markdown_path, rendered, is_json=False)
    atomic_write(out / FILES["glossary"], glossary)
    quality_errors.extend(alignment_markdown_problems(markdown_path.read_bytes().decode("utf-8"),
                                                     rendered, len(rows), out))
    errors = input_errors + quality_errors
    status = status_for(prepared, rows, errors, gaps)
    audit = {"case_id": prepared["case_id"], "work_dir": os.path.relpath(work.resolve(), out.resolve()),
             "prepared_sha256": digest(work / "translation_units.json"),
             "source_fingerprints": source_fingerprints(prepared),
             "artifact_sha256": {key: digest(out / name) for key, name in FILES.items() if key != "audit"},
             "unit_count": len(rows), "translated_count": sum(
                 text(row["translation"]) and row["translation_state"] != "unresolved" for row in rows),
             "source_issues": prepared["issues"], "input_errors": input_errors,
             "quality_errors": quality_errors, "warnings": warnings, "pending_qualifier_reviews": gaps,
             "status": status, "errors": errors, "contract_errors": [],
             "issue_counts": dict(sorted(Counter(item["code"] for item in errors + warnings).items()))}
    result = {"case_id": prepared["case_id"], "status": status, "sources": prepared["sources"],
              "source_lang": prepared["source_lang"], "target_lang": prepared["target_lang"],
              "translations": rows, "artifacts": FILES,
              "uncertainty": [*prepared["issues"], *errors, *warnings],
              "change_records": [{"action": "prepare", "unit_count": len(rows)},
                                 {"action": "assemble", "translated_count": audit["translated_count"],
                                  "error_count": len(errors), "warning_count": len(warnings)}],
              "handoff_points": [item for item in prepared["issues"] if item.get("blocking")
                                 or item["code"] in {"RASTER_CONTENT_REVIEW", "TABLE_GRID_REVIEW"}]
                                + errors + gaps}
    contract_values(prepared, rows, glossary, audit, result, custom)
    canonical = {**prepared, "units": rows}
    contract_errors = (contract_problems(result, prepared["output_contract"])
                       + result_translation_errors(result, prepared, rows)
                       + list(locator_errors({key: value for key, value in result.items()
                                             if key not in RUNTIME_FIELDS}, canonical)))
    if contract_errors:
        if result["status"] == "success":
            result["status"] = "partial"
        result["uncertainty"].extend(contract_errors)
        result["handoff_points"].extend(contract_errors)
    audit["contract_errors"] = contract_errors
    audit["errors"] = errors + contract_errors
    audit["status"] = result["status"]
    audit["issue_counts"] = dict(sorted(Counter(item["code"] for item in audit["errors"] + warnings).items()))
    atomic_write(out / FILES["audit"], audit)
    atomic_write(out / "result.json", result)
    print(f"{result['status']}: {audit['translated_count']}/{len(rows)} unit(s), "
          f"{len(audit['errors'])} error(s), {len(warnings)} warning(s)")
    return 0 if result["status"] == "success" else 1


def verify(args):
    out = args.out_dir
    result = read_json(out / "result.json")
    audit = read_json(out / FILES["audit"])
    alignment = read_json(out / FILES["alignment_json"])
    glossary = read_json(out / FILES["glossary"])
    if not all(isinstance(obj, dict) for obj in (result, audit, alignment, glossary)):
        raise ValueError("Result, alignment, glossary and audit must all be JSON objects")
    relative_work = audit.get("work_dir")
    if not text(relative_work):
        raise ValueError("Audit does not identify the preparation directory")
    work = args.work_dir or out / relative_work
    prepared = load_prepared(work, args.case_json)
    rows = alignment.get("units")
    tokens = read_json(work / "protected_tokens.json")
    if not isinstance(rows, list) or not isinstance(tokens, dict):
        raise ValueError("Alignment or protected token manifest is invalid")
    errors, warnings, gaps = audit_rows(prepared, rows, glossary, tokens, out)
    errors.extend(source_fingerprint_errors(prepared))
    if audit.get("source_fingerprints") != source_fingerprints(prepared):
        errors.append(issue("AUDIT_SOURCE_FINGERPRINTS_MISMATCH", "Audit fingerprints differ from preparation"))
    markdown_path = out / FILES["alignment_md"]
    errors.extend(alignment_markdown_problems(markdown_path.read_bytes().decode("utf-8"),
                                              markdown(alignment), len(rows), out))
    for key, name in FILES.items():
        if key != "audit" and (audit.get("artifact_sha256") or {}).get(key) != digest(out / name):
            errors.append(issue("ARTIFACT_CHANGED", f"{name} changed after assembly"))
    if audit.get("prepared_sha256") != digest(work / "translation_units.json"):
        errors.append(issue("PREPARATION_CHANGED", "Prepared source changed after assembly"))
    if any(alignment.get(key) != prepared[key] for key in ("case_id", "source_lang", "target_lang", "scope")):
        errors.append(issue("ALIGNMENT_IDENTITY_MISMATCH", "Alignment metadata differs from preparation"))
    if any(obj.get("case_id") != prepared["case_id"] for obj in (result, audit)) or "case_id" not in result:
        errors.append(issue("CASE_ID_MISMATCH", "Result or audit case_id differs from preparation"))
    status = result.get("status")
    if not isinstance(status, str) or status not in STATUSES:
        errors.append(issue("RESULT_STATUS_INVALID", "Result status is absent or unrecognized"))
    if status != audit.get("status"):
        errors.append(issue("RESULT_STATUS_MISMATCH", "Result status differs from assembled audit"))
    for field in ("sources", "uncertainty", "change_records", "handoff_points"):
        if not isinstance(result.get(field), list):
            errors.append(issue("RESULT_FIELD_INVALID", f"Expected {field} array"))
    saved_sources = result.get("sources")
    if saved_sources != prepared["sources"] or any(type(source.get("bytes")) is not int
                                                   for source in saved_sources):
        errors.append(issue("RESULT_SOURCES_MISMATCH", "Result sources differ from preparation"))
    if warnings != audit.get("warnings") or gaps != audit.get("pending_qualifier_reviews"):
        errors.append(issue("AUDIT_REVIEWS_MISMATCH", "Audit review entries differ from the current alignment"))
    if audit.get("errors") or audit.get("input_errors"):
        errors.append(issue("ASSEMBLY_ERRORS_RECORDED", "Resolve saved audit errors and reassemble"))
    errors.extend(contract_problems(result, prepared["output_contract"]))
    errors.extend(result_translation_errors(result, prepared, rows))
    errors.extend(locator_errors({key: value for key, value in result.items() if key not in RUNTIME_FIELDS},
                                 {**prepared, "units": rows}))
    root, _ = normalize_contract(prepared["output_contract"])
    if "artifacts" not in root.fields and result.get("artifacts") != FILES:
        errors.append(issue("RESULT_ARTIFACTS_MISMATCH", "result.json artifact references differ from the deliverables"))
    for key, required_items in (
        ("uncertainty", [*prepared["issues"], *warnings]),
        ("handoff_points", [item for item in prepared["issues"] if item.get("blocking") or
                            item["code"] in {"RASTER_CONTENT_REVIEW", "TABLE_GRID_REVIEW"}]),
    ):
        supplied = result.get(key)
        if isinstance(supplied, list) and any(item not in supplied for item in required_items):
            errors.append(issue("RESULT_EVIDENCE_MISSING", f"{key} omits recorded source or qualifier issues"))
    if status != "success" or status_for(prepared, rows, errors, gaps) != "success":
        errors.append(issue("RESULT_NOT_READY", f"Final gate requires a complete, verified success; status={status}"))
    if errors:
        for item in errors[:15]:
            print(f"{item['code']}: {item['detail']}"
                  + (f" ({item.get('unit_id') or item.get('path')})" if item.get("unit_id") or item.get("path") else ""),
                  file=sys.stderr)
        print(f"FAIL: {len(errors)} issue(s)", file=sys.stderr)
        return 1
    qualifier_count = sum(item["code"] == "QUALIFIER_REVIEW" for item in warnings)
    print(f"PASS: {len(rows)} aligned unit(s), 0 errors, {qualifier_count} reviewed qualifier warning(s), "
          f"{len(warnings) - qualifier_count} sentence review advisory item(s)")
    return 0


def main():
    args = args_for_cli()
    try:
        return verify(args) if args.verify_only else assemble(args)
    except (OSError, ValueError, TypeError, AttributeError, KeyError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
