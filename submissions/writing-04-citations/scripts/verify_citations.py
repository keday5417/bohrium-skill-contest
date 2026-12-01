#!/usr/bin/env python3
"""Check the saved manuscript, bibliography and result against the input case."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
from inspect_citations import (DOI, HEAD, TEXT, bib_records, group_records, markers, norm,
                               normalize, read_json, save, text_records)

CORE = ("case_id", "status", "sources", "uncertainty", "change_records")
TYPES = {"object": (dict,), "array": (list,), "string": (str,), "integer": (int,),
         "number": (int, float), "boolean": (bool,), "null": (type(None),)}
WRAPPERS = {"schema", "json_schema", "result_schema", "fields", "direct_fields", "required_fields", "required_keys", "output_fields"}
RULES = {"type", "required", "properties", "items", "minItems", "maxItems", "minLength", "maxLength",
         "additionalProperties", "enum", "const", "allOf"}
ANNOTATIONS = {"$schema", "$id", "$comment", "title", "description", "examples", "default", "format", "file", "artifact"}
EXT = TEXT | {".bib", ".ris", ".csv", ".tsv", ".json", ".yaml", ".html", ".docx", ".odt", ".rtf", ".pdf", ".png", ".svg", ".xlsx", ".pptx"}
MANUSCRIPT = {"manuscript", "revised_manuscript", "revised_draft", "editable_manuscript"}
REFERENCES = {"references", "bibliography", "references_formatted", "reference_list", "formatted_references"}
ARTIFACT = MANUSCRIPT | REFERENCES | {"references_clean", "citation_audit", "preview", "bibtex", "bibliography_export"}
PATH_KEY = re.compile(r"(?:^|_)(?:path|paths|file|files|filename|filenames|artifact|artifacts)$")
ENV = re.compile(r"\\(begin|end)\{([\w*.-]+)\}")


def equal(a, b):
    if type(a) != type(b):
        return type(a) in (int, float) and type(b) in (int, float) and a == b
    if isinstance(a, list):
        return len(a) == len(b) and all(equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(equal(a[k], b[k]) for k in a)
    return a == b


def contract(value, rule, path, errors, warnings, schema=False):
    def err(key, text):
        errors.append(f"{path}: {key}: {text}")
    if rule is False:
        err("schema", "value forbidden")
    if isinstance(rule, str):
        rule = {"type": rule} if rule in TYPES else {}
    if isinstance(rule, list) and isinstance(value, dict):
        fields = {}
        for item in rule:
            if isinstance(item, str):
                fields[item] = {}
            elif isinstance(item, dict):
                name = next((item[k] for k in ("name", "field", "key") if isinstance(item.get(k), str)), None)
                if name:
                    fields[name] = item.get("schema", {k: v for k, v in item.items() if k not in {"name", "field", "key"}})
                else:
                    contract(value, item, path, errors, warnings)
        rule = {"fields": fields}
    if not isinstance(rule, dict):
        return
    structure = schema or bool(RULES & rule.keys())
    if structure:
        warnings.extend(f"{path}: manually review contract keyword {k}" for k in sorted(rule.keys() - RULES - ANNOTATIONS - WRAPPERS))
    if "type" in rule:
        types = rule["type"] if isinstance(rule["type"], list) else [rule["type"]]
        if not types or any(not isinstance(t, str) or t not in TYPES for t in types):
            warnings.append(f"{path}: unrecognized contract type")
        elif all(type(value) not in TYPES[t] for t in types):
            err("type", "expected " + " / ".join(types))
    if isinstance(rule.get("enum"), list) and not any(equal(value, item) for item in rule["enum"]):
        err("enum", "value outside declared set")
    if "const" in rule and not equal(value, rule["const"]):
        err("const", "value differs from declaration")
    for key, cls, minimum in (("minItems", list, True), ("maxItems", list, False),
                              ("minLength", str, True), ("maxLength", str, False)):
        bound = rule.get(key)
        if type(bound) is int and isinstance(value, cls) and (len(value) < bound if minimum else len(value) > bound):
            err(key, f"requires {bound}, found {len(value)}")
    if isinstance(value, list) and "items" in rule:
        for i, item in enumerate(value):
            contract(item, rule["items"], f"{path}[{i}]", errors, warnings, True)
    for key in sorted(rule.keys() & WRAPPERS):
        contract(value, rule[key], path, errors, warnings, key.endswith("schema"))
    for subrule in rule["allOf"] if isinstance(rule.get("allOf"), list) else []:
        contract(value, subrule, path, errors, warnings, True)
    if not isinstance(value, dict):
        return
    required = rule.get("required")
    fields = rule["properties"] if isinstance(rule.get("properties"), dict) else {}
    if not structure:
        fields = {k: v for k, v in rule.items() if k not in WRAPPERS | ANNOTATIONS}
        required = [k for k, v in fields.items() if not isinstance(v, dict) or v.get("required") is not False]
    for key in required if isinstance(required, list) else []:
        if isinstance(key, str) and key not in value:
            err("required", f"missing {key}")
    for key, child in fields.items():
        if key in value:
            if isinstance(child, dict) and "required" in child and isinstance(child["required"], bool):
                child = {k: v for k, v in child.items() if k != "required"}
            contract(value[key], child, f"{path}.{key}", errors, warnings, structure)
    if rule.get("additionalProperties") is False:
        for key in sorted(value.keys() - fields.keys()):
            err("additionalProperties", f"unexpected {key}")


def declared_artifacts(value, role="", container=False, explicit=False):
    if isinstance(value, list):
        for item in value:
            yield from declared_artifacts(item, role, container, explicit)
    if isinstance(value, dict):
        if container and any(key in value for key in ("path", "file", "filename", "relative_path")):
            for key in ("path", "file", "filename", "relative_path"):
                if key in value:
                    yield from declared_artifacts(value[key], str(value.get("role", role)).lower(), False, True)
            return
        for key, item in value.items():
            if key in {*CORE, "output_contract", "evidence", "metadata_checks", "claim_records"}:
                continue
            name = key.lower()
            # For file lists preserve arbitrary role names but ignore descriptor metadata.
            nested = container or name in {"output", "outputs", "artifacts", "files", "artifact_manifest", "output_files"}
            if not container or name not in {"description", "media_type", "type", "sha256", "bytes", "role", "name", "status", "id"}:
                yield from declared_artifacts(item, name, nested, bool(PATH_KEY.search(name)))
    if isinstance(value, str) and value.strip() and not re.match(r"^[a-z][a-z0-9+.-]*://", value, re.I):
        p = Path(value)
        if explicit or container or (role in ARTIFACT and "\n" not in value and p.suffix.lower() in EXT):
            yield role, value


def checked_path(root, value):
    path = (root / value).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError(f"missing output file or outside output directory: {value}")
    return path


def output_text(path, errors, warnings):
    text = path.read_text(encoding="utf-8-sig")
    for pattern, messages in ((r"[\ufffd\x00]", errors), (r"[\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]", warnings)):
        if marker := re.search(pattern, text):
            messages.append(f"{path.name}:{text.count(chr(10), 0, marker.start()) + 1}: review text U+{ord(marker[0]):04X}")
    if path.suffix.lower() in {".md", ".markdown"}:
        fence = None
        for line, value in enumerate(text.splitlines(), 1):
            hit = re.match(r"^[ \t]{0,3}(`{3,}|~{3,})(.*)$", value)
            if hit and fence is None:
                fence = (hit[1], line)
            elif hit and hit[1][0] == fence[0][0] and len(hit[1]) >= len(fence[0]) and not hit[2].strip():
                fence = None
        if fence:
            errors.append(f"{path.name}:{fence[1]}: unclosed Markdown fence")
    if path.suffix.lower() == ".tex":
        stack = []
        for line, value in enumerate(text.splitlines(), 1):
            for match in ENV.finditer(re.split(r"(?<!\\)%", value, maxsplit=1)[0]):
                cmd, name = match.groups()
                if stack and stack[-1][0] in {"verbatim", "verbatim*", "lstlisting", "minted"} and (cmd != "end" or name != stack[-1][0]):
                    continue
                if cmd == "begin":
                    stack.append((name, line))
                elif not stack or stack.pop()[0] != name:
                    errors.append(f"{path.name}:{line}: unmatched LaTeX end {{{name}}}")
        errors.extend(f"{path.name}:{line}: unclosed LaTeX environment {{{name}}}" for name, line in stack)
    return text


def audit(body, books_input, suffix, result, warnings):
    heading = HEAD.search(body)
    inline = body[heading.end():] if heading else ""
    if heading:
        after_refs = re.search(r"\\end\{thebibliography\}|(?im:^#{1,6}\s+(?:appendix\b|附录))", inline)
        if after_refs:
            boundary = heading.end() + after_refs.start()
            body = body[:heading.start()] + re.sub(r"[^\n]", "", body[heading.start():boundary]) + body[boundary:]
            inline = inline[:after_refs.start()]
        else:
            body = body[:heading.start()]
    hits = markers(body, suffix == ".tex")
    sequence = list(dict.fromkeys(ref for hit in hits for ref in hit["refs"]))
    nums = [ref for ref in sequence if type(ref) is int]
    if nums and nums != list(range(1, len(nums) + 1)):
        warnings.append(f"NUMBER_ORDER: first appearances {nums}; expected 1 through {len(nums)} in order")
    for hit in hits:
        if not hit["refs"]:
            warnings.append(f"CITATION_RANGE: line {hit['line']}: could not interpret {hit['marker']}")
    books = []
    for text, ext in [*books_input, (inline, ".txt")]:
        if not text.strip():
            continue
        bibitems = list(re.finditer(r"\\bibitem(?:\[([^\]]+)\])?\{([^{}]+)\}([\s\S]*?)(?=\\bibitem|\\end\{thebibliography\}|\Z)", text))
        if bibitems:
            rows = [({**dict(next(iter(text_records(m[3])), ({}, None))[0]), "id": m[2], "label": m[1] or ""}, 0) for m in bibitems]
        elif ext == ".bib":
            try:
                rows = list(bib_records(text))
            except ValueError as error:
                warnings.append(f"BIB_PARSE: {error}")
                continue
        else:
            rows = list(text_records(text))
        if rows:
            books.append((ext, [({**normalize(raw), "record_id": i}, line) for i, (raw, line) in enumerate(rows, 1)]))
    if not books:
        warnings.append("REFERENCE_PARSE: no recognized bibliography rows; review author–year or template output manually")
        books = [("", [])]
    target_dois = doi_evidence(result.get("sources", [])) | doi_evidence(result.get("change_records", [])) | doi_evidence(result.get("metadata_checks", []))
    available = {int if row["label"].isdigit() else str for _, book in books for row, _ in book if row["label"].isdigit() or row["key"] and not row["key"].isdigit()}
    for ext, book in books:
        labels = [int(r["label"]) for r, _ in book if r["label"].isdigit()]
        keys = [r["key"] for r, _ in book if r["key"] and not r["key"].isdigit()]
        _, decisions = group_records([r for r, _ in book])
        for decision in decisions:
            reason = decision["reason"]
            if decision["action"] == "merge" or "types or versions" in reason or reason == "conflicting doi":
                label = "DUPLICATE_REFERENCE" if decision["action"] == "merge" else "VERSION_REVIEW"
                warnings.append(f"{label}: rows {decision['records']} have overlapping identity cues ({reason}); verify and label the cited versions")
        for r, line in book:
            location = r["label"] or r["key"] or f"line {line}"
            fields = ["authors", "year", "title", "doi"]
            if r["kind"] in {"journal", "conference", "unknown"}:
                fields.append("venue")
            missing = [field for field in fields if not r[field]]
            if missing:
                warnings.append(f"REFERENCE_FIELDS: {location}: missing or not recognized: {', '.join(missing)}")
            if r["doi"] and r["doi"].casefold() not in target_dois:
                warnings.append(f"DOI_TRACE: {location}: review metadata evidence for {r['doi']}")
        for label, count in Counter([*labels, *keys]).items():
            if count > 1:
                warnings.append(f"DUPLICATE_LABEL: {label}: {count} entries")
        if labels and labels != list(range(1, len(labels) + 1)):
            warnings.append(f"REFERENCE_ORDER: bibliography labels {labels} are not 1 through {len(labels)} in order")
        key_refs = {ref for ref in sequence if isinstance(ref, str)}
        for mode, observed, listed in ((int, set(nums), set(labels)), (str, key_refs, set(keys))):
            if not listed and mode in available:
                continue
            if ext == ".bib" and mode is str and not observed and nums:
                continue
            for ref in sorted(observed - listed):
                if ref != "*":
                    locations = ", ".join(str(hit["line"]) for hit in hits if ref in hit["refs"])
                    warnings.append(f"ORPHAN_CITATION: {ref}: manuscript lines {locations}")
            if "*" not in observed:
                warnings.extend(f"UNCITED_REFERENCE: {ref}" for ref in sorted(listed - observed))
    return {"markers": len(hits), "citation_ids": sequence, "bibliography_rows": len(books[0][1])}


def doi_evidence(value):
    if isinstance(value, list):
        return set().union(*(doi_evidence(item) for item in value))
    if isinstance(value, dict):
        found = set().union(*(doi_evidence(item) for item in value.values()))
        if str(value.get("verification_status", value.get("status", ""))).lower() == "verified" and any(
                value.get(k) for k in ("source_location", "locator", "source", "url")):
            doi = DOI.search(str(value.get("doi", "")))
            if doi:
                found.add(doi[0].casefold())
        return found
    return set()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name, default in (("case-json", "/input/case.json"), ("output-dir", "/app/output"), ("work-dir", "/app/work"),
                          ("manuscript", None), ("refs", None)):
        parser.add_argument("--" + name, type=Path, default=default)
    args = parser.parse_args()
    errors, warnings, counts = [], [], {}
    try:
        counts = run(args, errors, warnings)
    except (ValueError, OSError, RecursionError) as error:
        errors.append(str(error))
    report = {"ok": not errors, "errors": errors, "warnings": list(dict.fromkeys(warnings)), **counts}
    target = args.work_dir / "verify_report.json"
    try:
        save(target, report)
    except OSError as error:
        print(f"Unable to save verification report: {error}", file=sys.stderr)
        return 1
    for error in errors:
        print(f"ERROR {error}", file=sys.stderr)
    print(f"{len(errors)} error(s), {len(report['warnings'])} warning(s); {target}")
    return int(bool(errors))


def run(args, errors, warnings):
    root = args.output_dir.resolve()
    result_file = checked_path(root, "result.json")
    case, result = read_json(args.case_json), read_json(result_file)
    if not isinstance(case, dict) or not isinstance(result, dict):
        raise ValueError("case.json and result.json must be JSON objects")
    for key in CORE:
        if key not in result:
            errors.append(f"result.json: missing {key}")
    case_id = case.get("case_id")
    if type(case_id) not in (str, int) or not str(case_id).strip() or type(result.get("case_id")) is not type(case_id) or result.get("case_id") != case_id:
        errors.append("result.json: case_id must exactly match input case_id")
    if not isinstance(result.get("status"), str) or not result["status"].strip():
        errors.append("result.json: status must be a nonempty string")
    spec = case.get("output_contract")
    if not isinstance(spec, (dict, list)) or not spec:
        errors.append("case.json: missing output_contract")
    else:
        contract(result, spec, "$", errors, warnings)
        if "output_contract" in result and not equal(result["output_contract"], spec):
            errors.append("result.json: output_contract differs from input")
    declared = defaultdict(list)
    for role, value in declared_artifacts(result):
        try:
            declared[role].append(checked_path(root, value))
        except ValueError as error:
            errors.append(f"{role}: {error}")
    def pick(explicit, roles, pattern):
        found = list(dict.fromkeys(p for role, group in declared.items() for p in group if role in roles or p.match(pattern)))
        if explicit is None and not found:
            found = sorted(root.glob(pattern))
        if explicit or len(found) == 1:
            return checked_path(root, explicit or found[0])
        raise ValueError(f"Select one saved file for {pattern}; found {len(found)}")
    manuscript = pick(args.manuscript, MANUSCRIPT, "revised_manuscript.*")
    refs = pick(args.refs, REFERENCES, "references_formatted.*")
    files = {manuscript, refs, result_file, *(p for items in declared.values() for p in items)}
    contents = {p: output_text(p, errors, warnings) for p in sorted(files) if p.suffix.lower() in TEXT | {".bib", ".json", ".ris", ".csv", ".tsv", ".html", ".yaml", ".svg"}}
    if "\ufffd" not in contents[result_file] and "\ufffd" in json.dumps(result, ensure_ascii=False):
        errors.append("result.json: decoded text contains U+FFFD")
    if manuscript not in contents or refs not in contents:
        warnings.append("TEXT_REVIEW: review citations in the rendered or binary output and check its editable source manually")
        return {}
    books = [(contents[refs], refs.suffix.lower())]
    books.extend((contents[p], ".bib") for p in contents if p != refs and p.suffix.lower() == ".bib")
    return audit(contents[manuscript], books, manuscript.suffix.lower(), result, warnings)


if __name__ == "__main__":
    raise SystemExit(main())
