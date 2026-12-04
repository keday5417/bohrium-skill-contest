#!/usr/bin/env python3
"""Audit atomization, exact source spans and nanopublication graph exports."""

import argparse
from collections import defaultdict
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
import sys
from typing import NamedTuple
from urllib.parse import quote as iri_component

sys.dont_write_bytecode = True
from parse_nanopub_pro import (
    INPUT_DIR, OUTPUT_DIR, WORK_DIR, compound_cues, digest, json_text, load_outline,
    sentences, strict_json, work_directory, write_work_text,
)

NP = "http://www.nanopub.org/nschema#"
RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
XSD = "http://www.w3.org/2001/XMLSchema#"
PROV_DERIVED = "http://www.w3.org/ns/prov#wasDerivedFrom"
TERM = "urn:r14:nanopub:property:"
LINKS = {"assertion": NP + "hasAssertion", "provenance": NP + "hasProvenance", "pubinfo": NP + "hasPublicationInfo"}
METADATA = ("paper_id", "authors", "year", "version", "title", "doi")
RECORD_KEYS = {"nanopublications", "assertions", "claims", "records"}
EVIDENCE_TYPES = {"direct_observation", "direct_evidence", "reported_result", "author_inference",
                  "indirect_inference", "derived", "cited_prior_work"}
IRI = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:[^\s<>\"{}|^\x60\\\x00-\x1f\ufffd]+")
CLAUSE_SEP = re.compile(r"[;；]|(?:，|,)?\s*(?:并且|并|同时|而且|而|因此|从而|且)|[，、]|\b(?:and|while|but|whereas|therefore)\b", re.I)
PREDICATE = re.compile(
    r"达到|升高|降低|增加|减少|缩短|延长|下降|发现|显示|表明|为|是|导致|检出|观察到|高于|低于|上升|"
    r"\b(?:is|are|was|were|has|had|reach\w*|reduc\w*|increas\w*|decreas\w*|rise\w*|"
    r"rose|fell|drop\w*|peak\w*|show\w*|caus\w*|yield\w*|measure\w*|"
    r"improv\w*|retain\w*|found|report\w*|observ\w*|remain\w*|use[sd]?|outperform\w*)\b", re.I,
)


def mapping(value):
    return value if isinstance(value, dict) else {}


def array(value):
    return value if isinstance(value, list) else []


def string(value):
    return value if isinstance(value, str) else ""


def require(condition, message):
    if not condition:
        raise ValueError(message)


def records(document, key=None):
    if isinstance(document, list):
        return document
    if key:
        node = document
        for part in key.split("."):
            node = mapping(node).get(part)
        return array(node)
    matches = []
    for name, value in mapping(document).items():
        if name in RECORD_KEYS and isinstance(value, list):
            matches.extend(value)
        elif isinstance(value, dict):
            matches.extend(records(value))
    return matches


def subject_hash(document, key=None):
    subject = [mapping(document).get("case_id"), mapping(document).get("sources"), records(document, key)]
    return digest(json.dumps(subject, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8"))


def granularity(text):
    spans = [part.strip() for _, _, part in sentences(text) if part.strip()]
    if len(spans) > 1 or re.search(r"\n[ \t]*\n", text):
        return "paragraph_as_assertion"
    parts = CLAUSE_SEP.split(text)
    if sum(bool(PREDICATE.search(part)) for part in parts) > 1:
        return "compound_predicates"
    if len(text) > 300 or len(text.split()) > 55:
        return "assertion_length_review"
    return ""


class EvidenceIndex:
    def __init__(self, outline):
        self.sources = {}
        self.positions = defaultdict(list)
        self.anchors = []
        for source in array(mapping(outline).get("sources")):
            source_id = mapping(source).get("source_id")
            if not isinstance(source_id, str):
                continue
            self.sources[source_id] = source
            for anchor in array(source.get("anchors")):
                if not isinstance(mapping(anchor).get("text"), str):
                    continue
                self.anchors.append((source_id, anchor))
                locators = {anchor[k] for k in ("locator", "native_id", "paragraph_id") if isinstance(anchor.get(k), str)}
                for locator in locators:
                    self.positions[source_id, locator].append(anchor)

    def nearest(self, quote, source_id, locator):
        hits = []
        fuzzy = []
        for sid, anchor in self.anchors:
            text = anchor["text"]
            position = text.find(quote)
            if position >= 0:
                hits.append(((sid == source_id, anchor.get("locator") == locator), sid, anchor, position))
            else:
                # Bound fuzzy matching while favoring the declared source only on ties.
                sample = quote[:160]
                start = text.casefold().find(sample[:12].casefold()) if len(sample) >= 12 else -1
                segment_start = max(0, start - 24)
                segment = text[segment_start:segment_start + max(320, len(sample) + 24)]
                match = SequenceMatcher(None, sample.casefold(), segment.casefold(), autojunk=False).find_longest_match()
                score = match.size / max(len(sample), 1)
                fuzzy.append(((score, sid == source_id, anchor.get("locator") == locator),
                              sid, anchor, segment_start + max(0, match.b - match.a)))
        candidates = hits or fuzzy
        if not candidates:
            return None
        rank, sid, anchor, position = max(candidates, key=lambda item: item[0])
        if not hits and rank[0] == 0:
            return None
        return {"source_id": sid, "locator": anchor.get("locator"), "page": anchor.get("page"),
                "char_start": position if hits else None, "exact_elsewhere": bool(hits),
                "text": anchor["text"][max(0, position - 20):position + min(180, max(60, len(quote)))]}

    def match(self, entry, label, report):
        loc = mapping(entry.get("location"))
        sid = entry.get("source_id", loc.get("source_id"))
        locator = entry.get("locator", entry.get("paragraph_id", loc.get("locator", loc.get("paragraph_id"))))
        page = entry.get("page", loc.get("page"))
        quote = string(entry.get("quote", entry.get("evidence_quote")))
        if not quote.strip():
            issue(report, "errors", "quote_missing", label, "Provide a nonempty verbatim quote")
            return None
        if "quote" in entry and "evidence_quote" in entry and entry["evidence_quote"] != quote:
            issue(report, "errors", "quote_conflict", label, "The two quote fields differ")
            return None
        if not self.anchors:
            return None
        report["quotes_checked"] += 1
        candidates = self.positions.get((sid, locator), []) if isinstance(sid, str) and isinstance(locator, str) else []
        offset = entry.get("char_start", loc.get("char_start"))
        matched = [a for a in candidates if quote in a["text"]]
        error = ""
        if not candidates:
            error = "locator_missing"
        elif not matched:
            error = "quote_mismatch"
        elif page is not None or any("page" in anchor for anchor in matched):
            matched = [a for a in matched if type(page) is int and page == a.get("page")]
            if not matched:
                error = "page_mismatch"
        if not error and offset is not None:
            matched = [a for a in matched if type(offset) is int and offset >= 0 and a["text"].startswith(quote, offset)]
            if not matched:
                error = "offset_mismatch"
        if not error and (len(matched) > 1 or offset is None and
                          matched[0]["text"].find(quote) != matched[0]["text"].rfind(quote)):
            error = "quote_ambiguous"
        if error:
            issue(report, "errors", error, label, "The quote and supplied anchor do not identify one exact span",
                  nearest=self.nearest(quote, sid, locator))
            return None
        report["quote_matches"] += 1
        return matched[0]


def issue(report, level, code, location, detail, **context):
    report[level].append({"code": code, "location": location, "detail": detail, **context})


def check_metadata(pubinfo, index, allowed_sources, label, report):
    support = mapping(pubinfo.get("metadata_evidence"))
    for field in METADATA:
        value = pubinfo.get(field)
        place = f"{label}.pubinfo.{field}"
        if value == "not_reported":
            report["metadata_not_reported"] += 1
            continue
        if value is None and field in {"title", "doi"}:
            continue
        names = value if isinstance(value, list) and field == "authors" else [value]
        if not names or any(not (isinstance(v, str) and v.strip() or type(v) is int and field == "year") for v in names):
            issue(report, "errors", "metadata_value_missing", place, "Supply an evidenced value or not_reported")
            continue
        if field == "year" and not re.fullmatch(r"\d{4}", str(value)):
            issue(report, "errors", "metadata_year_invalid", place, "Use the reported four-digit year")
        entry = mapping(support.get(field))
        if not entry:
            issue(report, "errors", "metadata_unsubstantiated", place, "Supply a metadata_evidence anchor for the stated value")
            continue
        if allowed_sources and entry.get("source_id", mapping(entry.get("location")).get("source_id")) not in allowed_sources:
            issue(report, "warnings", "metadata_cross_source", place, "Confirm that this source describes the same publication version")
        anchor = index.match(entry, place, report)
        if anchor is not None:
            report["metadata_checked"] += 1
        quoted = string(entry.get("quote", entry.get("evidence_quote")))
        if quoted and any(not re.search(r"(?<!\w)" + re.escape(str(name).casefold()) + r"(?!\w)", quoted.casefold())
                          for name in names):
            issue(report, "errors", "metadata_value_mismatch", place, "The metadata quote does not contain the stated value")


def check_record_links(row):
    require(isinstance(row, dict), "Expected a nanopublication object")
    np_id = row.get("id")
    head = mapping(row.get("head"))
    graph_ids = [head.get("id"), *(mapping(row.get(k)).get("id") for k in LINKS)]
    require(isinstance(np_id, str) and IRI.fullmatch(np_id), "Publication id must be an absolute IRI")
    require(all(isinstance(g, str) and IRI.fullmatch(g) for g in graph_ids), "Four named graph IDs must be absolute IRIs")
    require(len(set(graph_ids)) == 4, "Head, assertion, provenance and pubinfo IDs must be distinct")
    for name in LINKS:
        require(head.get(name) == row[name]["id"], f"Head {name} reference does not resolve")
    require(row["provenance"].get("assertion") == row["assertion"]["id"], "Provenance must reference this assertion graph")
    require(row["pubinfo"].get("nanopublication") == np_id, "Pubinfo must refer to this nanopublication")
    return graph_ids


def audit_records(document, outline, key=None):
    report = {"errors": [], "warnings": [], "assertions": 0, "quotes_checked": 0, "quote_matches": 0,
              "metadata_checked": 0, "metadata_not_reported": 0, "closed_records": 0}
    rows = records(document, key)
    report["assertions"] = len(rows)
    if not rows:
        issue(report, "warnings", "no_recognized_assertions", "$", "Use the contract's actual fields or name the assertion array")
        return report
    index = EvidenceIndex(outline)
    if not index.anchors:
        issue(report, "warnings", "source_outline_unavailable", "$", "No indexed source spans could be checked")
    registered = {s["source_id"]: s for s in array(mapping(document).get("sources"))
                  if isinstance(mapping(s).get("source_id"), str)}
    for sid, source in registered.items():
        indexed = index.sources.get(sid)
        if index.sources and (not indexed or any(source.get(k) != indexed.get(k) for k in ("sha256", "bytes") if k in source)):
            issue(report, "errors", "source_fingerprint_mismatch", sid, "The declared source differs from the indexed input")
    used_ids, used_graphs, statements = set(), set(), set()
    for number, raw in enumerate(rows, 1):
        label = f"assertion[{number}]"
        row = mapping(raw)
        profile = "head" in row or all(k in row for k in ("assertion", "provenance", "pubinfo"))
        body = mapping(row.get("assertion")) or row
        provenance = mapping(row.get("provenance")) or row
        statement = string(body.get("statement", body.get("text", row.get("assertion"))))
        if profile:
            try:
                graph_ids = check_record_links(row)
                require(not (used_graphs & set(graph_ids)), "Graph ID reused by another publication")
                used_graphs.update(graph_ids)
                report["closed_records"] += 1
            except ValueError as error:
                issue(report, "errors", "record_graph_closure", label, str(error))
        identifier = string(row.get("id"))
        if identifier and identifier in used_ids:
            issue(report, "errors" if profile else "warnings", "duplicate_identifier", label, "An earlier record uses this id")
        used_ids.add(identifier)
        if not statement.strip() or any(body.get(k) in (None, "", []) for k in ("subject", "relation", "object")):
            issue(report, "warnings", "assertion_fields_review", label, "Check the statement, subject, predicate and object")
        signature = " ".join(statement.casefold().split())
        if signature and signature in statements:
            issue(report, "warnings", "duplicate_statement", label, "Compare scope and evidence with the earlier statement")
        statements.add(signature)
        risk = granularity(statement)
        if risk:
            issue(report, "warnings", risk, label, "Test whether separate observations can refute separate predicates",
                  signals=compound_cues(statement))
        predicates = body.get("relation")
        if isinstance(predicates, list) and len(predicates) > 1:
            issue(report, "warnings", "multiple_relations", label, "Check whether each predicate needs its own record")
        if not body.get("confidence_basis"):
            issue(report, "warnings", "confidence_basis_review", label, "Record the reason for the evidence strength")
        evidence = array(provenance.get("evidence"))
        if not evidence:
            issue(report, "errors" if profile else "warnings", "evidence_missing", label, "No evidence spans are attached")
        evidence_sources = set()
        for j, item in enumerate(evidence, 1):
            place = f"{label}.evidence[{j}]"
            entry = mapping(item)
            source_id = entry.get("source_id", mapping(entry.get("location")).get("source_id"))
            if isinstance(source_id, str):
                evidence_sources.add(source_id)
                if registered and source_id not in registered:
                    issue(report, "errors", "unregistered_source", place, "The source ID is absent from the result's source registry")
            anchor = index.match(entry, place, report)
            kind = entry.get("evidence_type", entry.get("type"))
            if kind in ("indirect_inference", "author_inference", "derived") and not entry.get("inference_basis"):
                issue(report, "warnings", "inference_basis_review", place, "State who inferred the claim and from what")
            if string(kind) not in EVIDENCE_TYPES or not entry.get("attribution"):
                issue(report, "warnings", "evidence_attribution_review", place, "Identify observation, inference or cited work and its attribution")
            if (kind == "cited_prior_work" or entry.get("attribution") == "cited_prior_work") and not entry.get("citation"):
                issue(report, "warnings", "citation_review", place, "Retain the paper's citation to prior work")
            if anchor and anchor.get("kind") in {"table", "ocr"} and not entry.get("visual_review"):
                issue(report, "warnings", "visual_review_needed", place, "Confirm the anchor against the original page")
            quote = string(entry.get("quote", entry.get("evidence_quote")))
            if len(quote) > 240 or granularity(quote) == "paragraph_as_assertion":
                issue(report, "warnings", "quote_minimality_review", place, "Try removing clauses that do not support the assertion")
        if profile:
            check_metadata(mapping(row.get("pubinfo")), index, evidence_sources, label, report)
    return report


class Term(NamedTuple):
    kind: str
    value: str
    annotation: str = ""


def iri(value):
    require(isinstance(value, str) and IRI.fullmatch(value), f"Invalid absolute IRI: {value!r}")
    return Term("iri", value)


def literal(value):
    if isinstance(value, str):
        return Term("literal", value)
    types = {bool: "boolean", int: "integer", float: "double"}
    if type(value) in types:
        return Term("literal", json.dumps(value), XSD + types[type(value)])
    return Term("literal", json.dumps(value, ensure_ascii=False, sort_keys=True))


def add_fields(graph, subject, fields):
    for key, value in fields.items():
        if value is not None:
            graph.add((subject, TERM + iri_component(key, safe=""), literal(value)))


def make_graphs(rows, sources):
    graphs = {}
    registry = {s["source_id"]: s for s in array(sources) if isinstance(mapping(s).get("source_id"), str)}
    require(rows, "The selected assertion array is empty")
    for row in rows:
        head, assertion, provenance, pubinfo = check_record_links(row)
        require(not set((head, assertion, provenance, pubinfo)) & graphs.keys(), "Graph IDs overlap")
        np_id = row["id"]
        graphs[head] = {(np_id, RDF_TYPE, iri(NP + "Nanopublication")),
                        *((np_id, LINKS[name], iri(row[name]["id"])) for name in LINKS)}
        graphs[assertion], graphs[provenance], graphs[pubinfo] = set(), set(), set()
        add_fields(graphs[assertion], assertion, {k: v for k, v in row["assertion"].items() if k != "id"})
        for number, evidence in enumerate(row["provenance"]["evidence"], 1):
            evidence_id = f"{provenance}/evidence/{number}"
            graphs[provenance].add((assertion, TERM + "evidence", iri(evidence_id)))
            add_fields(graphs[provenance], evidence_id, evidence)
            sid = evidence.get("source_id", mapping(evidence.get("location")).get("source_id"))
            if isinstance(sid, str) and sid in registry:
                target = f"{provenance}/source/{iri_component(sid, safe='')}"
                graphs[provenance].add((evidence_id, PROV_DERIVED, iri(target)))
                add_fields(graphs[provenance], target, {key: registry[sid].get(key)
                           for key in ("source_id", "file", "sha256", "bytes")})
        add_fields(graphs[pubinfo], np_id, {k: v for k, v in row["pubinfo"].items() if k not in {"id", "nanopublication"}})
    return graphs


def graph_closure(graphs):
    owners, publications = {}, set()
    for graph, triples in graphs.items():
        typed = {s for s, p, o in triples if p == RDF_TYPE and o == iri(NP + "Nanopublication")}
        if not typed:
            continue
        require(len(typed) == 1, "A head graph must describe one nanopublication")
        publication = typed.pop()
        require(publication not in publications, "Publication has multiple head graphs")
        require(all(s == publication for s, p, _ in triples if p in LINKS.values()),
                "The head graph contains another subject's graph references")
        ids = {graph}
        role_ids = {}
        for name, predicate in LINKS.items():
            targets = [o for s, p, o in triples if s == publication and p == predicate]
            require(len(targets) == 1 and targets[0].kind == "iri", f"Expected one {name} graph reference")
            target = targets[0].value
            require(target not in ids and bool(graphs.get(target)), f"{name} graph is missing, empty or reused")
            ids.add(target)
            role_ids[name] = target
        require(any(s == role_ids["assertion"] for s, _, _ in graphs[role_ids["provenance"]]),
                "Provenance graph does not describe the referenced assertion")
        require(any(s == publication for s, _, _ in graphs[role_ids["pubinfo"]]),
                "Pubinfo graph does not describe the referenced nanopublication")
        require(not ids & owners.keys(), "A named graph is shared by different nanopublications")
        owners.update(dict.fromkeys(ids, publication))
        publications.add(publication)
    require(publications and owners.keys() == graphs.keys(), "Dataset has no complete nanopublication or contains orphan graphs")
    return {"nanopublications": len(publications), "graphs": len(graphs)}


def render_jsonld(graphs):
    blocks = []
    for name, triples in graphs.items():
        subjects = {}
        for subject, predicate, value in sorted(triples):
            node = subjects.setdefault(subject, {"@id": subject})
            if value.kind == "iri":
                obj = {"@id": value.value}
            else:
                obj = {"@value": value.value}
                if value.annotation:
                    key = "@language" if value.annotation.startswith("@") else "@type"
                    obj[key] = value.annotation[1:] if key == "@language" else value.annotation
            node.setdefault(predicate, []).append(obj)
        blocks.append({"@id": name, "@graph": list(subjects.values())})
    return json_text({"@graph": blocks})


def render_trig(graphs):
    lines = []
    for name, triples in graphs.items():
        lines.append(f"<{name}> {{")
        for subject, predicate, term in sorted(triples):
            if term.kind == "iri":
                obj = f"<{term.value}>"
            else:
                obj = json.dumps(term.value, ensure_ascii=False)
                if term.annotation:
                    obj += term.annotation if term.annotation.startswith("@") else f"^^<{term.annotation}>"
            lines.append(f"  <{subject}> <{predicate}> {obj} .")
        lines.extend(("}", ""))
    return "\n".join(lines)


def parse_jsonld(text):
    document = strict_json(text)
    context = {}
    if isinstance(document, dict):
        require(document.keys() <= {"@graph", "@context"}, "Use a top-level JSON-LD named graph dataset")
        context = document.get("@context", {})
        document = document.get("@graph")
    require(isinstance(context, dict) and all(
        not k.startswith("@") and isinstance(v, str) and IRI.fullmatch(v) for k, v in context.items()
    ), "Use inline JSON-LD term and prefix IRIs")
    require(isinstance(document, list), "Expected JSON-LD named graph objects")

    def expand(value):
        require(isinstance(value, str), "IRI value must be a string")
        if value in context:
            return iri(context[value])
        prefix, colon, suffix = value.partition(":")
        return iri(context[prefix] + suffix if colon and prefix in context else value)

    def object_term(value, predicate):
        if predicate == "@type":
            return expand(value)
        if isinstance(value, dict):
            if value.keys() == {"@id"}:
                return expand(value["@id"])
            require("@value" in value and value.keys() <= {"@value", "@type", "@language"} and
                    not ("@type" in value and "@language" in value), "Unsupported JSON-LD value object")
            require(type(value["@value"]) in (str, bool, int, float), "Expected a JSON-LD scalar literal")
            term = literal(value["@value"])
            if "@type" in value:
                return term._replace(annotation=expand(value["@type"]).value)
            if "@language" in value:
                lang = value["@language"]
                require(term.annotation == "" and isinstance(lang, str) and LANG.fullmatch("@" + lang),
                        "Invalid JSON-LD language-tagged string")
                return term._replace(annotation="@" + lang.lower())
            return term
        require(type(value) in (str, int, float, bool), "Unsupported JSON-LD literal")
        return literal(value)

    graphs = {}
    for block in document:
        require(mapping(block).keys() == {"@id", "@graph"} and isinstance(block["@graph"], list),
                "Expected one @id and @graph in each named graph")
        graph = graphs.setdefault(expand(block["@id"]).value, set())
        for node in block["@graph"]:
            require("@id" in mapping(node), "Each JSON-LD node needs an @id")
            subject = expand(node["@id"]).value
            for key, value in node.items():
                if key == "@id":
                    continue
                predicate = RDF_TYPE if key == "@type" else expand(key).value
                for item in value if isinstance(value, list) else [value]:
                    graph.add((subject, predicate, object_term(item, key)))
    return graphs


LANG = re.compile(r"@[A-Za-z]+(?:-[A-Za-z0-9]+)*")
PREFIX = re.compile(r"(?:[A-Za-z_][\w.-]*)?:")
DECIMAL = r"[+-]?(?:\d+\.\d+|\.\d+)"
EXPONENT = r"[+-]?(?:\d+\.?\d*|\.\d+)[eE][+-]?\d+"
NUMBER = re.compile(rf"(?:{EXPONENT}|{DECIMAL}|[+-]?\d+)")
QUOTED = r'"(?:[^"\\\r\n]|\\(?:[tbnrf"\\]|u[0-9A-Fa-f]{4}|U[0-9A-Fa-f]{8}))*"'
TOKEN = re.compile(
    rf"\s+|#[^\n]*|<[^<>\r\n]*>|{QUOTED}|\^\^|{EXPONENT}|{DECIMAL}|[{{}};,.]|"
    r"(?:[^#{}\s;,.<>\"^]+(?:\.[^#{}\s;,.<>\"^]+)*)"
)
ESCAPE = re.compile(r"\\(?:u[0-9A-Fa-f]{4}|U[0-9A-Fa-f]{8}|[tbnrf\"\\])")


class TriG:
    def __init__(self, text):
        self.tokens = []
        position = 0
        while position < len(text):
            found = TOKEN.match(text, position)
            require(found, f"Invalid TriG token at character {position}")
            token = found[0]
            if not token.isspace() and not token.startswith("#"):
                self.tokens.append(token)
            position = found.end()
        self.tokens.reverse()
        self.prefixes = {}

    def peek(self):
        return self.tokens[-1] if self.tokens else None

    def take(self, expected=None):
        token = self.peek()
        require(token is not None and (expected is None or expected == token),
                f"Expected {expected or 'TriG token'}, found {token or 'end of file'}")
        return self.tokens.pop()

    def accept(self, token):
        if self.peek() == token:
            self.take()
            return True
        return False

    def reference(self, token):
        if token.startswith("<"):
            return iri(token[1:-1])
        prefix, colon, name = token.partition(":")
        require(colon and prefix in self.prefixes, f"Undefined TriG prefix in {token!r}")
        require(re.fullmatch(r"[\w.:%~-]*", name), f"Unsupported TriG prefixed name {token!r}")
        return iri(self.prefixes[prefix] + name)

    def object(self):
        token = self.take()
        if token.startswith('"'):
            escapes = {"t": "\t", "b": "\b", "n": "\n", "r": "\r", "f": "\f", '"': '"', "\\": "\\"}
            value = ESCAPE.sub(lambda m: chr(int(m[0][2:], 16)) if m[0][1] in "uU" else escapes[m[0][1]], token[1:-1])
            value.encode("utf-8")
            kind = ""
            if self.accept("^^"):
                kind = self.reference(self.take()).value
            elif LANG.fullmatch(self.peek() or ""):
                kind = self.take().lower()
            return Term("literal", value, kind)
        if token in {"true", "false"}:
            return Term("literal", token, XSD + "boolean")
        if NUMBER.fullmatch(token):
            kind = "double" if "e" in token.lower() else "decimal" if "." in token else "integer"
            return Term("literal", token, XSD + kind)
        return self.reference(token)

    def parse(self):
        graphs = {}
        while self.peek() is not None:
            token = self.take()
            if token.lower() in ("@prefix", "prefix"):
                prefix, base = self.take(), self.take()
                require(PREFIX.fullmatch(prefix) and base.startswith("<"), "Malformed TriG prefix declaration")
                self.prefixes[prefix[:-1]] = self.reference(base).value
                if token.lower() == "@prefix":
                    self.take(".")
                continue
            if token.lower() == "graph":
                token = self.take()
            graph = graphs.setdefault(self.reference(token).value, set())
            self.take("{")
            while not self.accept("}"):
                subject = self.reference(self.take()).value
                while True:
                    name = self.take()
                    predicate = RDF_TYPE if name == "a" else self.reference(name).value
                    graph.add((subject, predicate, self.object()))
                    while self.accept(","):
                        graph.add((subject, predicate, self.object()))
                    if not self.accept(";"):
                        break
                    while self.accept(";"):
                        pass
                    if self.peek() in {".", "}"}:
                        break
                if self.peek() != "}":
                    self.take(".")
            self.accept(".")
        return graphs


def parse_rdf(text, form=None):
    require("\ufffd" not in text, "RDF contains a replacement character")
    form = form or ("json-ld" if text.lstrip().startswith(("{", "[")) else "trig-text")
    model = parse_jsonld(text) if form == "json-ld" else TriG(text).parse()
    require(all("\ufffd" not in term.value for graph in model.values() for _, _, term in graph),
            "RDF contains a decoded replacement character")
    return model, form


def check_rdf_file(path):
    data = path.read_bytes()
    model, form = parse_rdf(data.decode("utf-8-sig"))
    return {"format": form, **graph_closure(model), "sha256": digest(data)}


EXPORT_NAMES = {"contract-json": "contract_export.json", "json-ld": "nanopubs.json", "trig-text": "nanopubs.txt"}


def run(args, report):
    work = work_directory(args.work_dir, args.output_dir)
    outline_path = args.source_outline or work / "source_outline.json"
    case_path = args.case_json or INPUT_DIR / "case.json"
    case_data = case_path.read_bytes() if args.case_json or case_path.is_file() else None
    document = strict_json(args.result.read_bytes()) if args.result else None
    require(not args.result or isinstance(document, (dict, list)), "Expected a result object or standalone assertion array")
    try:
        outline_data = outline_path.read_bytes()
        outline = load_outline(outline_path, data=outline_data)
        report["outline_sha256"] = digest(outline_data)
        if case_data and mapping(outline.get("input_hashes")).get("case") != digest(case_data):
            issue(report, "errors", "source_outline_stale", "$", "The source outline belongs to a different case snapshot")
            outline = None
    except (OSError, ValueError):
        outline = None
    report["case_sha256"] = digest(case_data) if case_data else None
    if document is not None:
        domain = audit_records(document, outline, args.assertions_key)
        for key in ("warnings", "errors"):
            report[key].extend(domain.pop(key))
        report.update(domain)
        report["subject_sha256"] = subject_hash(document, args.assertions_key)
        if case_data or "contract-json" in args.format or args.command == "export" and not args.format:
            from verify_nanopub_pro import check_contract
            case = strict_json(case_data) if case_data else {"case_id": mapping(document).get("case_id"), "output_contract": {}}
            checked = check_contract(document, case)
            report["errors"].extend(checked["errors"])
            report["warnings"].extend(checked["warnings"])
    for path in args.rdf:
        try:
            report["rdf"].append({"file": path.name, **check_rdf_file(path)})
        except (OSError, ValueError) as error:
            issue(report, "errors", "rdf_invalid", path.name, str(error))
    formats = list(dict.fromkeys(args.format))
    if args.command == "export" and not formats:
        formats = ["contract-json"]
    require(not formats or document is not None, "Export requires --result")
    if "contract-json" in formats:
        require(isinstance(document, dict) and all(k in document for k in
                ("case_id", "status", "sources", "uncertainty", "change_records")),
                "Contract JSON requires case_id and the four runtime fields")
    pending = {}
    model = None
    for form in formats if not report["errors"] else ():
        if form == "contract-json":
            content, details = json_text(document), {}
            require(strict_json(content) == document, "Contract JSON round-trip failed")
        else:
            if model is None:
                model = make_graphs(records(document, args.assertions_key), mapping(document).get("sources"))
            content = render_jsonld(model) if form == "json-ld" else render_trig(model)
            decoded, _ = parse_rdf(content, form)
            require(decoded == model, f"{form} changed the RDF data on round-trip")
            details = graph_closure(decoded)
        pending[EXPORT_NAMES[form]] = (content, {"format": form, **details, "sha256": digest(content.encode("utf-8"))})
    if not outline and document is not None and args.source_outline and not report["errors"]:
        issue(report, "errors", "source_outline_unreadable", "$", "The explicitly supplied source outline is unavailable")
    input_paths = {path.resolve() for path in (args.result, case_path, outline_path, *args.rdf) if path is not None}
    require(not any(work / name in input_paths for name in (*pending, "nanopub_audit.json")), "Audit output would replace an input")
    work.mkdir(parents=True, exist_ok=True)
    if not report["errors"]:
        for name, (content, details) in pending.items():
            write_work_text(work / name, content)
            report["exports"].append({"file": name, **details})
    return work


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command", nargs="?", default="audit", choices=("audit", "export", "validate"))
    for option in ("result", "case-json", "source-outline"):
        cli.add_argument("--" + option, type=Path)
    cli.add_argument("--rdf", type=Path, action="append", default=[])
    cli.add_argument("--format", choices=sorted(EXPORT_NAMES), action="append", default=[])
    cli.add_argument("--assertions-key")
    cli.add_argument("--work-dir", type=Path, default=WORK_DIR)
    cli.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    args = cli.parse_args()
    if args.result is None and not args.rdf:
        cli.error("Pass --result or at least one --rdf file")
    report = {"errors": [], "warnings": [], "rdf": [], "exports": []}
    work = None
    try:
        work = run(args, report)
    except (ValueError, OSError, RuntimeError) as error:
        issue(report, "errors", "audit_failed", "$", str(error))
        # Error reports still belong in work, unless that would replace an input.
        try:
            candidate = work_directory(args.work_dir, args.output_dir)
            inputs = (args.result, args.case_json, args.source_outline, *args.rdf)
            if all(p is None or p.resolve() != candidate / "nanopub_audit.json" for p in inputs):
                candidate.mkdir(parents=True, exist_ok=True)
                work = candidate
        except (ValueError, OSError, RuntimeError):
            pass
    report["status"] = "error" if report["errors"] else "success"
    if work is not None:
        try:
            write_work_text(work / "nanopub_audit.json", json_text(report))
        except OSError as error:
            issue(report, "errors", "report_write_failed", "$", str(error))
            report["status"] = "error"
    print(json_text(report), end="")
    return 1 if report["errors"] else 0


if __name__ == "__main__":
    sys.exit(main())
