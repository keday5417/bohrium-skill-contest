#!/usr/bin/env python3
"""Check the Harbor result and save a QA report in the working directory."""

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
from parse_nanopub_pro import ABS, BAD_TEXT, RDF_TYPE, strict_json, validate_rdf, work_directory, write_work_text, validation_message
NUM = r"[+-]?(?:\d*\.\d+|\d+)(?:[eE][+-]?\d+)?"
TOKEN = re.compile(
    r'\s+|#[^\n]*|<[^<>\s"{}|^`\\]+>|"(?:[^"\\\x00-\x1f]|\\(?:[tbnrf"\\]|u[\da-fA-F]{4}|U[\da-fA-F]{8}))*"'
    r'|\^\^|@[A-Za-z]+(?:-[A-Za-z0-9]+)*|' + NUM +
    r'|(?:[A-Za-z_][\w-]*)?:[\w~%/-]*(?:\:[\w~%/-]+)*|[A-Za-z]+|[{};,.]'
)
def rdf_fallback(raw, document, kind):
    """Parse the documented offline RDF subset into named triples."""
    graphs, prefixes = {}, {}
    def iri(term):
        require(isinstance(term, str), "Expected an RDF IRI string")
        prefix, sep, suffix = term.partition(":")
        if term.startswith("<") and term.endswith(">"):
            term = term[1:-1]
        elif sep and prefix in prefixes:
            term = prefixes[prefix] + suffix
        elif kind == "trig":
            raise ValueError("Undeclared TriG prefix")
        require(ABS.fullmatch(term), "Expected an absolute IRI")
        return term
    if kind == "trig":
        tokens = TOKEN.findall(raw)
        require("".join(tokens) == raw, "Unsupported or malformed TriG")
        stream = (word for word in tokens if not (word.isspace() or word.startswith("#")))
        token = next(stream, None)
        def take(want=None):
            nonlocal token
            require(token is not None and (want is None or token == want), "Incomplete or malformed TriG statement")
            current, token = token, next(stream, None)
            return current
        while token is not None:
            if token.lower() in ("@prefix", "prefix"):
                directive, name, value = take(), take(), take()
                require(re.fullmatch(r"(?:[A-Za-z_][\w-]*)?:", name) and value.startswith("<"), "Invalid TriG prefix declaration")
                prefixes[name[:-1]] = iri(value)
                if directive.startswith("@"):
                    take(".")
                continue
            if token.lower() == "graph":
                take()
            graph = graphs.setdefault(iri(take()), set())
            take("{")
            while token != "}":
                subject, predicate = iri(take()), None
                while True:
                    if predicate is None:
                        name = take()
                        predicate = RDF_TYPE if name == "a" else iri(name)
                    value = take()
                    literal = value.startswith('"') or re.fullmatch(r"true|false|" + NUM, value)
                    if value.startswith('"') and token == "^^":
                        take()
                        iri(take())
                    elif value.startswith('"') and token and token.startswith("@") and token != "@prefix":
                        take()
                    graph.add((subject, predicate, None if literal else iri(value)))
                    if token not in (",", ";"):
                        break
                    if take() == ";":
                        while token == ";":
                            take()
                        if token in (".", "}"):
                            break
                        predicate = None
                if token != "}":
                    take(".")
            take("}")
            if token == ".":
                take()
    else:
        if isinstance(document, dict):
            context, document = document.get("@context", {}), document.get("@graph") if document.keys() <= {"@context", "@graph"} else None
            require(isinstance(context, dict) and all(not k.startswith("@") and ABS.fullmatch(text(v)) for k, v in context.items()),
                    "Fallback JSON-LD context supports only inline IRI prefix mappings")
            prefixes.update(context)
        require(isinstance(document, list), "Expected a JSON-LD array of named graphs")
        for block in document:
            require(obj(block).keys() == {"@id", "@graph"} and isinstance(block["@graph"], list), "Expected JSON-LD named graph objects")
            triples = graphs.setdefault(iri(block["@id"]), set())
            for node in block["@graph"]:
                require("@id" in obj(node), "Expected JSON-LD node with @id")
                subject = iri(node["@id"])
                for key in node.keys() - {"@id"}:
                    predicate = RDF_TYPE if key == "@type" else iri(key)
                    for val in node[key] if isinstance(node[key], list) else [node[key]]:
                        reference = key == "@type" or obj(val).keys() == {"@id"}
                        require(reference or type(val) in (str, int, float, bool) or "@value" in obj(val) and
                                type(val["@value"]) in (str, int, float, bool) and val.keys() <= {"@value", "@type", "@language"} and
                                all(isinstance(v, str) for k, v in val.items() if k != "@value"), "Unsupported JSON-LD value in fallback")
                        triples.add((subject, predicate, iri(val if key == "@type" else val["@id"]) if reference else None))
    require(all(graphs.values()), "Empty named RDF graph")
    return graphs

TYPES = dict(zip("null boolean integer number string array object".split(), (type(None), bool, int, (int, float), str, list, dict)))
WRAPPERS = set("schema json_schema result_schema fields direct_fields required_fields required_keys output_fields".split())
RULES = set("required properties items type const enum allOf additionalProperties patternProperties minItems maxItems minLength maxLength minimum maximum".split())
ANNOTATIONS = set("$schema $id $comment title description default examples".split())
CONTAINERS = {"assertions", "nanopublications", "claims", "records"}
ARTIFACTS = set("artifact artifacts artifact_paths output_files output_artifacts deliverables files".split())
NAMED_OUTPUT = re.compile(r"(output|artifact|result|rdf|trig|jsonld|assertions?|claims?|nanopublications?|records?|report|preview)_(file|path)s?")
TEXT_FILES = set(".json .jsonld .jsonl .trig .ttl .md .txt .tsv .csv .xml .html .svg .nt .nq .yaml .yml".split())
RELATIONS = set(("increases decreases causes correlates_with outperforms underperforms supports contradicts measured_as "
                 "requires applicable_under differs_from compares_with uses contains observed_in associated_with predicts "
                 "enables limits leads_to estimates custom_relation").split())
def obj(value):
    return value if isinstance(value, dict) else {}
def seq(value):
    return value if isinstance(value, list) else []
def text(value):
    return value if isinstance(value, str) else ""
def require(condition, message):
    if not condition:
        raise ValueError(message)
def equal(a, b):
    if type(a) is bool or type(b) is bool:
        return type(a) is type(b) and a == b
    if isinstance(a, dict):
        return isinstance(b, dict) and a.keys() == b.keys() and all(equal(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return isinstance(b, list) and len(a) == len(b) and all(equal(x, y) for x, y in zip(a, b))
    return a == b
def envelope(key, value):
    return (key in ARTIFACTS or key in {"format", "file", "filename", "notes", "output_path", "result_path"}) and not (
        text(value) in TYPES or obj(value).keys() & RULES)
def contract(value, spec, warnings, label="$", fields=False):
    if fields and isinstance(spec, list):
        for entry in spec:
            key = text(entry) or next((obj(entry)[k] for k in ("name", "field", "key") if text(obj(entry).get(k))), "")
            if key:
                child = obj(entry).get("schema", {k: v for k, v in obj(entry).items() if k not in {"name", "field", "key", "required"}})
                contract(value, {"properties": {key: child}, "required": [key] if obj(entry).get("required", True) else []}, warnings, label)
            else:
                warnings.append(f"{label}: unrecognized field descriptor")
        return
    if type(spec) is bool:
        return require(spec, f"{label}: disallowed by schema")
    if isinstance(spec, str):
        spec = {"type": spec} if spec in TYPES else {}
    if not isinstance(spec, dict):
        return warnings.append(f"{label}: unrecognized contract shape")
    if fields:
        for key in WRAPPERS & spec.keys():
            contract(value, spec[key], warnings, label, fields=True)
        spec = {k: v for k, v in spec.items() if k not in WRAPPERS and not envelope(k, v)}
        if not (spec.keys() & (RULES - {"required", "additionalProperties"}) or "$schema" in spec):
            direct = {k: v for k, v in spec.items() if not k.startswith("$") and k not in RULES | ANNOTATIONS}
            spec = {k: v for k, v in spec.items() if k not in direct}
            if direct:
                spec.update(properties=direct, required=spec.get("required", list(direct)))
    extra = spec.keys() - RULES - ANNOTATIONS
    if extra:
        warnings.append(f"{label}: unchecked contract keywords {', '.join(sorted(extra))}")
    for child in seq(spec.get("allOf")):
        contract(value, child, warnings, label)
    if "type" in spec:
        types = spec["type"] if isinstance(spec["type"], list) else [spec["type"]]
        valid = {k for k, t in TYPES.items() if type(value) in (t if isinstance(t, tuple) else (t,))}
        require(any(text(t) in valid or t == "integer" and type(value) is float and value.is_integer() for t in types), f"{label}: type")
    require("const" not in spec or equal(value, spec["const"]), f"{label}: const")
    require("enum" not in spec or any(equal(value, option) for option in seq(spec["enum"])), f"{label}: enum")
    limits = {"minItems": (list, len), "maxItems": (list, len), "minLength": (str, len), "maxLength": (str, len),
              "minimum": ((int, float), lambda x: x), "maximum": ((int, float), lambda x: x)}
    for key in limits.keys() & spec.keys():
        kind, measure = limits[key]
        if isinstance(value, kind) and type(value) is not bool:
            actual, limit = measure(value), spec[key]
            require(type(limit) in (int, float) and (actual >= limit if key.startswith("min") else actual <= limit), f"{label}: {key}")
    if "items" in spec:
        for i, item in enumerate(seq(value)):
            contract(item, spec["items"], warnings, f"{label}[{i}]")
    if isinstance(value, dict):
        require(all(isinstance(k, str) and k in value for k in seq(spec.get("required"))), f"{label}: required")
        for key, item in value.items():
            properties = obj(spec.get("properties"))
            rules = [properties[key]] if key in properties else []
            rules.extend(rule for pattern, rule in obj(spec.get("patternProperties")).items() if re.search(pattern, key))
            for rule in rules or [spec.get("additionalProperties", True)]:
                contract(item, rule, warnings, f"{label}.{key}", fields=isinstance(rule, dict) and not (rule.keys() & (RULES | ANNOTATIONS)))
def artifact_refs(node, declared=False):
    if isinstance(node, dict):
        for key, child in node.items():
            if key in {"sources", "evidence", "uncertainty", "change_records", "description", "name", "label", "format", "title", "role", "notes"}:
                continue
            named = key in ARTIFACTS or NAMED_OUTPUT.fullmatch(key) or declared and key in {"path", "file", "filename", "relative_path", "file_path"}
            if named or isinstance(child, (dict, list)) or declared and Path(text(child)).suffix:
                yield from artifact_refs(child, bool(named or declared))
    elif isinstance(node, list):
        for child in node:
            yield from artifact_refs(child, declared)
    elif declared and text(node).strip():
        yield node
def artifacts(result, spec, root, errors):
    for ref in dict.fromkeys((*artifact_refs(result), *artifact_refs({k: v for k, v in obj(spec).items() if envelope(k, v)}, True))):
        path = root / ref
        try:
            require(path.is_file(), "file does not exist")
            suffix = path.suffix.lower()
            if suffix in TEXT_FILES:
                data = path.read_text(encoding="utf-8-sig")
                node = strict_json(data) if suffix in {".json", ".jsonld"} else data
                require(not BAD_TEXT.search(json.dumps(node, ensure_ascii=False)), "replacement, private-use or CID character")
                if suffix == ".json":
                    yield node
        except (ValueError, OSError) as error:
            errors.append(f"Declared artifact {path.name}: {validation_message(error)}")
def read_optional(path, warnings):
    try:
        return obj(strict_json(path.read_bytes()))
    except (OSError, ValueError):
        warnings.append(f"Optional {path.name} is unavailable")
        return {}
def claim_rows(node, keys):
    for key, value in obj(node).items():
        if key in keys and isinstance(value, list):
            yield from value
        elif isinstance(value, dict):
            yield from claim_rows(value, keys)
def qa(result, documents, args, raw, case_raw, warnings):
    keys = CONTAINERS | ({args.assertions_key} if args.assertions_key else set())
    rows = [row for doc in (result, *documents) for row in (doc if isinstance(doc, list) else claim_rows(doc, keys))]
    sources = result["sources"]
    if args.review_json:
        review = read_optional(args.review_json, warnings)
        if review.get("result_sha256") == hashlib.sha256(raw).hexdigest() and isinstance(review.get("assertions"), list):
            rows, sources = review["assertions"], review.get("sources", sources)
        elif review:
            warnings.append("Optional assertion review is stale or incomplete")
    if not rows:
        warnings.append("No assertion records found. Review the contract's main result or standalone artifact.")
        return 0
    index = read_optional(args.source_outline or args.work_dir / "source_outline.json", warnings)
    if index and obj(index.get("input_hashes")).get("case") != hashlib.sha256(case_raw).hexdigest():
        warnings.append("Source index is stale")
        index = {}
    indexed = {s["source_id"]: s for s in map(obj, seq(index.get("sources"))) if text(s.get("source_id"))}
    for source in map(obj, seq(sources)):
        base = indexed.get(text(source.get("source_id")), {})
        if not re.fullmatch(r"[0-9a-fA-F]{64}", text(source.get("sha256"))) or base and any(not equal(source.get(k), base.get(k)) for k in ("sha256", "bytes")):
            warnings.append("Source fingerprint missing or differs from the index")
    seen = {"id": set(), "statement": set()}
    for i, row in enumerate(map(obj, rows), 1):
        checks = {"claim fields": all(text(row.get(k)).strip() for k in ("id", "statement", "subject", "object")),
                  "relation vocabulary": text(row.get("relation")) in RELATIONS,
                  "confidence_basis": text(row.get("confidence_basis")).strip(), "evidence": seq(row.get("evidence")),
                  "custom relationship roles": row.get("relation") != "custom_relation" or all(text(obj(row.get("custom_relation")).get(k)).strip() for k in ("name", "subject", "object", "basis"))}
        for field, signatures in seen.items():
            signature = " ".join(text(row.get(field)).casefold().split())
            checks[f"duplicate {field}"] = not signature or signature not in signatures
            signatures.add(signature)
        warnings.extend(f"Assertion {i}: review {key}" for key, valid in checks.items() if not valid)
        for j, e in enumerate(map(obj, seq(row.get("evidence"))), 1):
            base = indexed.get(text(e.get("source_id")), {})
            anchors = {a["locator"]: a for a in map(obj, seq(base.get("anchors"))) if isinstance(a.get("locator"), str)}
            anchor = anchors.get(text(e.get("locator")), {})
            source, quote, offset, page = text(anchor.get("text")), text(e.get("evidence_quote")), e.get("char_start"), e.get("page")
            first = source.find(quote) if quote.strip() else -1
            located = first >= 0 and (source.find(quote, first + 1) < 0 if offset is None else type(offset) is int and offset >= 0 and source.startswith(quote, offset))
            pages = [obj(p).get("page") for p in seq(base.get("pages"))]
            citation = anchors.get(text(e.get("citation_locator")), anchor)
            checks = {"source/locator": anchor, "quote or ambiguous offset": located,
                      "page": (page is None or type(page) is int and page > 0 and (not pages or page in pages)) and (not anchor or equal(page, anchor.get("page"))),
                      "inference_basis": e.get("evidence_type") != "indirect_inference" or text(e.get("inference_basis")).strip(),
                      "attribution/citation": e.get("attribution") == "author_claim" or e.get("attribution") == "cited_prior_work" and
                      text(e.get("citation")).strip() and e["citation"] in text(citation.get("text")),
                      "visual_review": anchor.get("kind", e.get("kind")) not in ("table", "ocr") or text(e.get("visual_review")).strip()}
            warnings.extend(f"Assertion {i}, evidence {j}: review {key}" for key, valid in checks.items() if not valid)
    return len(rows)
def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for flag in ("case-json", "result", "source-outline", "review-json", "rdf"):
        cli.add_argument("--" + flag, type=Path, required=flag in ("case-json", "result"))
    cli.add_argument("--work-dir", type=Path, default=Path("/app/work"))
    cli.add_argument("--assertions-key")
    args = cli.parse_args()
    errors, warnings = [], []
    report = {"errors": errors, "warnings": warnings, "assertions": 0, "rdf": None}
    try:
        raw, case_raw = args.result.read_bytes(), args.case_json.read_bytes()
        result, case = map(strict_json, (raw, case_raw))
        require("case_id" in obj(case) and "case_id" in obj(result) and equal(result["case_id"], case["case_id"]), "Missing or mismatched case_id")
        missing = {"status", "sources", "uncertainty", "change_records"} - result.keys()
        require(not missing, f"Missing public runtime fields: {', '.join(sorted(missing))}")
        require(not BAD_TEXT.search(json.dumps(result, ensure_ascii=False)), "Result contains a replacement, private-use or CID character")
        require("output_contract" in case, "Case lacks output_contract")
        contract(result, case["output_contract"], warnings, fields=True)
    except (ValueError, OSError, TypeError) as error:
        errors.append(validation_message(error))
    else:
        docs = artifacts(result, case["output_contract"], args.result.parent, errors)
        report["assertions"] = qa(result, docs, args, raw, case_raw, warnings)
    try:
        report["rdf"] = validate_rdf(args.rdf) if args.rdf else None
    except Exception as error:
        errors.append(f"RDF: {validation_message(error)}")
    report["ok"] = not errors
    try:
        work = work_directory(args.work_dir)
        dest = work / "verify_report.json"
        require(dest not in {p.resolve() for p in (args.result, args.case_json, args.rdf, args.source_outline, args.review_json) if p},
                "Report destination overlaps an input file")
        work.mkdir(parents=True, exist_ok=True)
        write_work_text(dest, json.dumps(report, indent=2) + "\n")
    except (OSError, ValueError, RuntimeError) as error:
        warnings.append(f"Could not save work report: {validation_message(error)}")
    print(json.dumps(report))
    return 0 if report["ok"] else 1
if __name__ == "__main__":
    sys.exit(main())
