#!/usr/bin/env python3
"""Audit evidence and run repeatable directed queries on a prepared literature graph."""

import argparse
from collections import defaultdict, deque
from difflib import SequenceMatcher
from itertools import combinations
import json
from pathlib import Path
import re
import sys
import unicodedata
import xml.etree.ElementTree as ET

sys.dont_write_bytecode = True

from kg_workbench_pro import (INDEX_NAME, abbreviation_forms, close_match, flat, input_file, json_text,
                              protect_targets, read_json, snapshots, work_directory, write)


STRENGTHS = {"direct", "reported", "inferred", "insufficient"}
LEGACY_STRENGTH = {"observed_fact": "direct", "inference": "inferred", "unverified_or_missing": "insufficient"}
CUES = {
    "uses": r"\b(?:used?|uses|applied|employed|adopted|utilized)\b|采用|使用|应用",
    "implements": r"\b(?:implements?|implemented|realizes?|instantiates?)\b|实现|实例化",
    "evaluated_on": r"\b(?:evaluated|tested|benchmarked|validated)\b|评估|验证|测试",
    "measured_by": r"\b(?:measured|quantified|assessed|recorded)\b|测量|衡量|记录",
    "reports": r"\b(?:reports?|reported|observed|measured|recorded|found)\b|报告|观测|测得",
    "compares_with": r"\b(?:compared|compares?|comparison|versus)\b|对比|比较",
    "outperforms": r"\b(?:outperform(?:ed|s)?|exceeded|higher|lower|better|surpassed)\b|优于|高于|低于|超过",
    "supports": r"\b(?:supports?|supported|confirmed|corroborates?)\b|支持|证实",
    "contradicts": r"\b(?:contradicts?|contradicted|conflicts?|inconsistent)\b|矛盾|冲突|不一致",
    "causes": r"\b(?:caused|causes?|led to|resulted in)\b|导致|引起",
}
HEDGE = re.compile(r"\b(?:may|might|could|possibly|hypothesi[sz]\w*|suggest(?:s|ed)?)\b|可能|推测|假设", re.I)
NEGATION = re.compile(r"\b(?:did not|does not|was not|were not|never|failed to)\b|未能|没有|并未", re.I)
PASSIVE = re.compile(r"\bby\b|由|被|通过", re.I)


def seq(value):
    return value if isinstance(value, list) else []


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def relation(edge):
    return edge.get("relation") or edge.get("type")


def strength(edge):
    legacy = edge.get("evidence_level")
    return edge.get("evidence_strength") or (LEGACY_STRENGTH.get(legacy) if isinstance(legacy, str) else None)


def normalized(label):
    return flat(unicodedata.normalize("NFKC", label).casefold())


def names(node):
    return [value for value in (node.get("label"), *seq(node.get("aliases"))) if nonempty(value)]


def cited_sources(row):
    return {ref["source_id"] for ref in seq(row.get("evidence"))
            if isinstance(ref, dict) and nonempty(ref.get("source_id"))}


def order_key(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


class Citations:
    def __init__(self, index):
        self.available = index is not None
        self.sources = {}
        self.identities = {}
        for source in (index or {}).get("sources", []):
            sid = source["source_id"]
            self.identities[sid] = source.get("doi") or sid
            self.sources[sid] = {
                unit: [{"source_id": sid, "unit_id": unit,
                        "paragraph_id": unit if loc["anchor_type"] == "jats" else None, **loc}
                       for loc in snapshots(row)]
                for unit, row in source.get("paragraphs", {}).items()}

    def check(self, ref):
        if not isinstance(ref, dict):
            return "CITATION_SHAPE", "Evidence must be an object.", None
        sid, pid, unit, quote = (ref.get(key) for key in ("source_id", "paragraph_id", "unit_id", "quote"))
        if not nonempty(sid) or not nonempty(quote) or not (nonempty(pid) or nonempty(unit)):
            return "CITATION_SHAPE", "Supply source_id, an anchor ID and a nonempty verbatim quote.", None
        if not self.available:
            page = ref.get("page")
            if "page" in ref and (page is None or nonempty(unit) and type(page) is int and page > 0):
                return None, None, None
            return "CITATION_SHAPE", "Declare a physical PDF page or an explicit null page.", None
        key = pid if nonempty(pid) else unit
        rows = self.sources.get(sid, {})
        anchored = rows.get(key, [])
        by_path = [loc for loc in anchored if not ref.get("path") or close_match(loc["path"], ref["path"])]
        located = []
        for loc in by_path:
            page = ref.get("page")
            if loc["anchor_type"] == "jats":
                valid = pid == loc["paragraph_id"] and unit in (None, pid) and "page" in ref and page is None
            elif loc["anchor_type"] == "pdf_page":
                valid = unit == loc["unit_id"] and type(page) is int and page == loc["page"]
            else:
                valid = unit == loc["unit_id"] and "page" in ref and page is None
            if valid:
                located.append(loc)
        if any(quote in loc["text"] for loc in located):
            return None, None, None
        code, note = ("QUOTE_MISMATCH", "Quote is not a verbatim substring of the selected text.")
        if not located:
            code, note = "ANCHOR_MISMATCH", "Source, unit/paragraph, page or rendition does not match the index."
        return code, note, self.nearest(sid, quote, located or anchored)

    def nearest(self, sid, quote, anchored):
        def hint(loc, excerpt, similarity):
            return {key: loc.get(key) for key in ("source_id", "paragraph_id", "unit_id", "page", "path")} | {
                "excerpt": excerpt[:350], "similarity": round(similarity, 3)}

        same_paper = [loc for variants in self.sources.get(sid, {}).values() for loc in variants]
        for loc in same_paper:
            if quote in loc["text"]:
                return hint(loc, quote, 1)
        for other, rows in self.sources.items():
            if other != sid:
                for loc in (loc for variants in rows.values() for loc in variants):
                    if quote in loc["text"]:
                        return hint(loc, quote, 1)
        if not (anchored or same_paper):
            return None
        # Prefer the requested anchor for edited quotes. Bound inexact search when the ID is missing.
        target = flat(quote)[:350]
        best = None
        score = -1
        for loc in (anchored or same_paper[:24]):
            parts = re.split(r"(?<=[.!?。！？])\s+|\n+", loc["text"])
            for part in (part for part in parts[:180] if part.strip()):
                excerpt = part.strip()[:350]
                similarity = SequenceMatcher(None, target, flat(excerpt)).ratio()
                if similarity > score:
                    best, score = hint(loc, excerpt, similarity), similarity
        return best


def term_pattern(term):
    return (r"(?<!\w)" if re.match(r"[A-Za-z0-9]", term[0]) else "") + re.escape(term) + (
        r"(?!\w)" if re.match(r"[A-Za-z0-9]", term[-1]) else "")


def ordering(text, first, cue, last):
    """Return sentences with non-overlapping terms and a predicate between them."""
    for sentence in re.split(r"(?<=[.!?])\s+|(?<=[。！？])\s*|\n{2,}", text):
        for left in re.finditer(term_pattern(first), sentence, re.I):
            for middle in re.finditer(cue, sentence[left.end():], re.I):
                offset = left.end() + middle.end()
                if re.search(term_pattern(last), sentence[offset:], re.I):
                    yield sentence


def edge_witness(edge, source, target, refs):
    cue = CUES.get(relation(edge))
    witness = edge.get("witness")
    if isinstance(witness, dict):
        src, predicate, dst = (witness.get(key) for key in ("source_form", "predicate", "target_form"))
        order = witness.get("order", "source_first")
        if not all(map(nonempty, (src, predicate, dst))) or order not in {"source_first", "target_first"}:
            return False, False, False
        if normalized(src) not in {normalized(item) for item in names(source)} or normalized(dst) not in {
                normalized(item) for item in names(target)}:
            return False, False, False
        known_cue = cue and re.search(cue, predicate, re.I)
        if cue and not known_cue:
            return False, False, False
        if not cue and (not any(char.isalpha() for char in predicate)
                        or normalized(predicate) in {"and", "with", "or", "和", "与", "及"}):
            return False, False, False
        if order == "target_first" and not PASSIVE.search(predicate):
            return False, False, False
        first, last = (dst, src) if order == "target_first" else (src, dst)
        sentences = [sentence for ref in refs for sentence in ordering(
            ref["quote"], first, term_pattern(predicate), last)]
    elif cue:
        sentences = [sentence for ref in refs for src in names(source) for dst in names(target)
                     for sentence in ordering(ref["quote"], src, cue, dst)]
    else:
        sentences = []
    positive = [sentence for sentence in sentences if not NEGATION.search(sentence)]
    return bool(positive), bool(positive) and all(HEDGE.search(sentence) for sentence in positive), bool(sentences) and not positive


def decisions(graph):
    rows = list(seq(graph.get("merges")))
    if "merges" not in graph:
        rows.extend({"decision": "merge", **row} for row in seq(graph.get("merge_decisions")) if isinstance(row, dict))
        rows.extend({"decision": "keep_separate", **row} for row in seq(graph.get("non_merge_decisions"))
                    if isinstance(row, dict))
    return rows


class Audit:
    def __init__(self, graph, index):
        self.graph = graph
        self.citations = Citations(index)
        self.findings = []
        self.counts = {"citations_checked": 0, "citations_matched": 0, "direct_edges_checked": 0}
        self.rejected_edges, self.rejected_nodes = set(), set()
        self.merges, self.separate = {}, set()
        self.nodes = self.records("nodes")
        self.edges = self.records("edges")
        self.conflicts = self.records("conflicts")
        self.confirmed_conflicts = set()

    def note(self, code, location, message, *, severity="error", nearest=None):
        row = {"severity": severity, "code": code, "at": location, "message": message}
        if nearest:
            row["nearest_match"] = nearest
        self.findings.append(row)

    def records(self, field):
        records = {}
        if field in self.graph and not isinstance(self.graph[field], list):
            self.note("RECORDS_SHAPE", field, "Expected an array of graph records.")
        for offset, row in enumerate(seq(self.graph.get(field)), 1):
            if not isinstance(row, dict) or not nonempty(row.get("id")):
                self.note("RECORD_ID", f"{field}[{offset}]", "Record needs a nonempty string ID.")
            elif row["id"] in records:
                self.note("DUPLICATE_ID", f"{field}.{row['id']}", "Graph record ID is duplicated.")
                if field == "nodes":
                    self.rejected_nodes.add(row["id"])
                elif field == "edges":
                    self.rejected_edges.add(row["id"])
            else:
                records[row["id"]] = row
        return records

    def refs(self, row, location, required=True):
        evidence = row.get("evidence")
        if not isinstance(evidence, list) or not evidence:
            if required:
                self.note("NO_EVIDENCE", location, "Supply an array with at least one citation.")
            return []
        matches = []
        for i, ref in enumerate(evidence, 1):
            if self.citations.available:
                self.counts["citations_checked"] += 1
            code, message, nearest = self.citations.check(ref)
            if code:
                self.note(code, f"{location}.evidence[{i}]", message, nearest=nearest)
            else:
                matches.append(ref)
                if self.citations.available:
                    self.counts["citations_matched"] += 1
        return matches

    def independent(self, source_ids):
        return {self.citations.identities.get(sid, sid) for sid in source_ids}

    def audit_merges(self):
        seen_ids, owners = set(), {}
        if "merges" in self.graph and not isinstance(self.graph["merges"], list):
            self.note("RECORDS_SHAPE", "merges", "Expected an array of disambiguation decisions.")
        for offset, row in enumerate(decisions(self.graph), 1):
            at = f"merges[{offset}]"
            if not isinstance(row, dict):
                self.note("MERGE_SHAPE", at, "Decision must be an object.")
                continue
            start = len(self.findings)
            decision = row.get("decision")
            if not nonempty(row.get("id")) or row["id"] in seen_ids:
                self.note("MERGE_ID", at, "Give the decision a unique stable ID.")
            else:
                seen_ids.add(row["id"])
            if not nonempty(row.get("reason")):
                self.note("MERGE_REASON", at, "State the identity or separation criterion.")
            members = seq(row.get("members"))
            member_ids, member_sources, scopes = set(), set(), set()
            expansions = defaultdict(lambda: defaultdict(set))
            for i, member in enumerate(members, 1):
                place = f"{at}.members[{i}]"
                if not isinstance(member, dict) or not all(
                        nonempty(member.get(key)) for key in ("source_id", "entity_id", "surface_form", "scope")):
                    self.note("MERGE_MEMBER", place, "Record source_id, original entity_id, surface_form and scope.")
                    continue
                sid, entity_id = member["source_id"], member["entity_id"]
                if (sid, entity_id) in member_ids:
                    self.note("MERGE_MEMBER", place, "Repeated paper-local entity.")
                member_ids.add((sid, entity_id))
                member_sources.add(sid)
                scopes.add(member["scope"])
                refs = self.refs(member, place)
                if not any(ref["source_id"] == sid and member["surface_form"] in ref["quote"] for ref in refs):
                    self.note("MERGE_SURFACE", place, "The original form needs verbatim evidence in its own paper.")
                for ref in refs:
                    if ref["source_id"] != sid:
                        continue
                    for short, long, _ in abbreviation_forms(ref["quote"]):
                        if normalized(member["surface_form"]) in (normalized(short), normalized(long)):
                            expansions[short][sid].add(normalized(long))
            if len(self.independent(member_sources)) < 2:
                self.note("MERGE_PROVENANCE", at, "Supply original members from two independent sources.")
            if decision == "merge":
                node = self.nodes.get(row.get("node_id")) if nonempty(row.get("node_id")) else None
                if node is None or not member_sources.issubset(cited_sources(node)):
                    self.note("MERGE_NODE_PROVENANCE", at, "The canonical node must cite each member's source.")
                if row.get("scope") == "concept":
                    if scopes != {"concept"} or not node or node.get("scope") != "concept" or row.get("basis") != "shared_definition":
                        self.note("HOMONYM_MERGE", at, "A concept merge needs shared definitions and concept-level members.")
                    for short, by_source in sorted(expansions.items()):
                        if len(self.independent(by_source)) > 1 and not set.intersection(*by_source.values()):
                            self.note("HOMONYM_MERGE", at, f"Explicit expansions of {short!r} differ across member sources.")
                elif row.get("scope") == "same_object":
                    key = row.get("identity_key")
                    basis = row.get("basis")
                    if (not nonempty(key) or basis not in {"persistent_identifier", "explicit_coreference"} or
                            any(not isinstance(member, dict) or member.get("identity_key") != key
                                or basis == "persistent_identifier" and not any(
                                    isinstance(ref, dict) and nonempty(ref.get("quote")) and key in ref["quote"]
                                    for ref in seq(member.get("evidence"))) for member in members)):
                        self.note("HOMONYM_MERGE", at, "Shared spelling needs independent evidence of the same object.")
                else:
                    self.note("MERGE_SCOPE", at, "Specify concept or same_object with the appropriate evidence.")
                if node and node["id"] in self.merges:
                    self.note("MERGE_DUPLICATE", at, "Combine the members in one decision for this canonical node.")
                if node:
                    for member in sorted(member_ids):
                        previous = owners.setdefault(member, node["id"])
                        if previous != node["id"]:
                            self.rejected_nodes.add(previous)
                            self.note("MERGE_DUPLICATE", at, f"Original entity {member!r} also maps to {previous!r}.")
                if node and len(self.findings) == start:
                    self.merges[node["id"]] = member_sources
                elif node:
                    self.rejected_nodes.add(node["id"])
            elif decision == "keep_separate":
                node_ids = row.get("node_ids") or [row.get("from_id"), row.get("into_id")]
                ids = {key for key in seq(node_ids) if nonempty(key) and key in self.nodes}
                assigned = {member.get("node_id", member.get("entity_id")) for member in members
                            if isinstance(member, dict) and nonempty(member.get("node_id", member.get("entity_id")))
                            and nonempty(member.get("source_id")) and member["source_id"] in cited_sources(self.nodes.get(
                                member.get("node_id", member.get("entity_id")), {}))}
                if len(ids) < 2 or ids != assigned or len(seq(node_ids)) != len(ids):
                    self.note("HOMONYM_COLLAPSED", at, "Retain distinct nodes tied to their paper-local members.")
                elif len(self.findings) == start:
                    self.separate.update(frozenset(pair) for pair in combinations(sorted(ids), 2))
            else:
                self.note("MERGE_DECISION", at, "Declare merge or keep_separate.")

        for node_id, node in self.nodes.items():
            source_ids = cited_sources(node)
            if len(self.independent(source_ids)) > 1 and not source_ids.issubset(self.merges.get(node_id, set())):
                self.rejected_nodes.add(node_id)
                self.note("UNREVIEWED_MERGE", f"nodes.{node_id}", "Cross-paper node lacks a supported identity decision.")

        groups = defaultdict(set)
        for node_id, node in self.nodes.items():
            for label in names(node):
                groups[normalized(label)].add(node_id)
        checked = set()
        for label, group in sorted(groups.items()):
            for a, b in combinations(sorted(group), 2):
                pair = frozenset((a, b))
                if pair in self.separate or pair in checked:
                    continue
                sa, sb = (self.independent(cited_sources(self.nodes[key])) for key in (a, b))
                if sa and sb and len(sa | sb) > 1:
                    checked.add(pair)
                    self.note("HOMONYM_UNRESOLVED", f"nodes.{a}/{b}",
                              f"Cross-paper label {label!r} needs an explicit identity review.", severity="warning")

    def audit_edges(self):
        pending = {}
        for edge_id, edge in self.edges.items():
            at, start = f"edges.{edge_id}", len(self.findings)
            u, v = edge.get("source"), edge.get("target")
            endpoints = all(nonempty(key) and key in self.nodes for key in (u, v))
            level = strength(edge)
            refs = self.refs(edge, at, required=level not in ("insufficient", "inferred"))
            if not endpoints or u in self.rejected_nodes or v in self.rejected_nodes:
                self.note("EDGE_ENDPOINT", at, "An endpoint is absent or lacks a supported identity.")
            if edge.get("direction") != "source_to_target":
                self.note("EDGE_DIRECTION", at, "Represent direction explicitly as source_to_target.")
            if not nonempty(relation(edge)) or edge.get("relation") and edge.get("type") not in (None, relation(edge)):
                self.note("EDGE_RELATION", at, "Use one unambiguous relation label.")
            conditions = edge.get("conditions")
            if not isinstance(conditions, list) or not all(map(nonempty, conditions)):
                self.note("EDGE_CONDITIONS", at, "Supply the applicable condition spans as an array.")
            if not isinstance(level, str) or level not in STRENGTHS:
                self.note("EDGE_STRENGTH", at, "Declare direct, reported, inferred or insufficient evidence.")
            elif level in ("direct", "reported") and endpoints and nonempty(relation(edge)):
                self.counts["direct_edges_checked"] += 1
                common_sources = cited_sources(self.nodes[u]) & cited_sources(self.nodes[v])
                local_refs = [ref for ref in refs if ref["source_id"] in common_sources]
                if refs and len(local_refs) != len(refs):
                    self.note("EDGE_SOURCE_SCOPE", at, "Some edge quotes lack endpoints evidenced in the same paper.")
                supported, hedged, negated = edge_witness(edge, self.nodes[u], self.nodes[v], local_refs)
                if not supported:
                    self.note("EDGE_PREDICATE", at, "No supported subject–predicate–object order in the cited evidence.")
                if hedged or negated or edge.get("support_kind") in ("cooccurrence", "speculation", "negated") or (
                        level == "direct" and (edge.get("attribution") == "third_party" or edge.get("support_kind") == "third_party")):
                    self.note("EDGE_STRENGTH_OVERSTATED", at, "Qualified, attributed or co-occurring text needs weaker treatment.")
                by_source = defaultdict(list)
                for ref in local_refs:
                    by_source[ref["source_id"]].append(ref["quote"])
                if level == "reported" and not nonempty(edge.get("attribution")):
                    self.note("EDGE_ATTRIBUTION", at, "Record who reported the relation.", severity="warning")
                for condition in seq(conditions):
                    if nonempty(condition) and (not by_source or any(
                            not any(condition in quote for quote in quotes) for quotes in by_source.values())):
                        self.note("EDGE_CONDITION_UNGROUNDED", at, f"Condition {condition!r} is absent from the edge quotes.")
            elif level == "inferred":
                premises = edge.get("premise_edge_ids")
                if (not isinstance(premises, list) or not premises or not nonempty(edge.get("reason"))
                        or not all(nonempty(key) and key != edge_id and key in self.edges for key in premises)):
                    self.note("INFERENCE_PREMISES", at, "Inferences need existing premise edges and an explicit reason.")
                else:
                    pending[edge_id] = set(premises)
            elif level == "insufficient":
                self.note("INSUFFICIENT_EDGE", at, "This claim is excluded from positive graph traversal.", severity="warning")
                self.rejected_edges.add(edge_id)
            if any(item["severity"] == "error" for item in self.findings[start:]):
                self.rejected_edges.add(edge_id)
        grounded = self.edges.keys() - (self.rejected_edges | pending.keys())
        unresolved = set(pending) - self.rejected_edges
        while unresolved:
            ready = {key for key in unresolved if pending[key].issubset(grounded)}
            if not ready:
                break
            grounded.update(ready)
            unresolved -= ready
        for edge_id in sorted(unresolved):
            self.note("INFERENCE_PREMISES", f"edges.{edge_id}", "Premise chain is cyclic or reaches an unsupported edge.")
        self.rejected_edges.update(unresolved)

    def run(self):
        if not self.citations.available:
            self.note("NO_CORPUS_INDEX", "index", "Evidence anchors were checked for shape only.", severity="warning")
        checked_nodes = defaultdict(int)
        for node_id, node in self.nodes.items():
            at, start = f"nodes.{node_id}", len(self.findings)
            if not names(node) or not nonempty(node.get("type")):
                self.note("NODE_IDENTITY", at, "Give each node a label and entity type.")
            for sid in {ref["source_id"] for ref in self.refs(node, at)}:
                checked_nodes[sid] += 1
            if len(self.findings) > start:
                self.rejected_nodes.add(node_id)
        expected = {sid for sid, units in self.citations.sources.items() if units}
        if expected - checked_nodes.keys():
            self.note("SOURCE_COVERAGE", "nodes", f"Unrepresented readable papers: {sorted(expected - checked_nodes.keys())}.",
                      severity="warning")
        self.audit_merges()
        self.audit_edges()
        for conflict_id, row in self.conflicts.items():
            at, start = f"conflicts.{conflict_id}", len(self.findings)
            if not nonempty(row.get("reason")):
                self.note("CONFLICT_EXPLANATION", at, "Explain the disagreement and comparable conditions.", severity="warning")
            refs = self.refs(row, at)
            distinct = {(ref["source_id"], ref.get("paragraph_id") or ref.get("unit_id"), ref["quote"]) for ref in refs}
            if len(distinct) < 2:
                self.note("CONFLICT_EVIDENCE", at, "Cite two distinct statements for the disagreement.", severity="warning")
            nodes, edges = seq(row.get("nodes")), seq(row.get("edges"))
            if not (nodes or edges) or not all(nonempty(key) and key in self.nodes for key in nodes) or not all(
                    nonempty(key) and key in self.edges for key in edges):
                self.note("CONFLICT_SCOPE", at, "Name affected nodes or edges.", severity="warning")
            if len(self.findings) == start:
                self.confirmed_conflicts.add(conflict_id)
        return self

    def audit_queries(self):
        results = self.records("queries")
        engine = QueryEngine(self)
        executed = set()
        if not results:
            self.note("QUERY_COVERAGE", "queries", "Run at least three case-relevant queries.", severity="warning")
        for query_id, row in results.items():
            at = f"queries.{query_id}"
            self.refs(row, at, required=row.get("status") == "answered")
            spec = row.get("spec")
            if not isinstance(spec, dict) or spec.get("id") != query_id:
                self.note("QUERY_SPEC", at, "Preserve the exact executed specification.")
                continue
            expected = engine.execute(spec)
            if any(row.get(key) != expected[key] for key in
                   ("executed", "status", "subgraph", "steps", "comparisons", "unsupported_relations", "evidence")):
                self.note("QUERY_REPLAY_MISMATCH", at, "Saved query differs from deterministic replay of this graph.")
            elif expected["executed"]:
                executed.add(query_id)
            else:
                self.note("QUERY_UNEXECUTED", at, expected["message"], severity="warning")
        if results and len(executed) < 3:
            self.note("QUERY_COVERAGE", "queries", "Fewer than three queries replay as executed.", severity="warning")
        self.counts["queries_replayed"] = len(executed)

    def report(self):
        errors = sum(item["severity"] == "error" for item in self.findings)
        warnings = len(self.findings) - errors
        return {"status": "error" if errors else "success",
                "counts": {"nodes": len(self.nodes), "edges": len(self.edges),
                           "merges": len(decisions(self.graph)), "rejected_edges": len(self.rejected_edges),
                           "errors": errors, "warnings": warnings, **self.counts},
                "findings": self.findings}


class QueryEngine:
    def __init__(self, audit):
        self.audit = audit
        self.nodes = audit.nodes
        self.edges = {key: edge for key, edge in sorted(audit.edges.items()) if key not in audit.rejected_edges}
        self.outgoing = defaultdict(list)
        self.incident = defaultdict(list)
        for key, edge in self.edges.items():
            self.outgoing[edge["source"]].append(key)
            self.incident[edge["source"]].append(key)
            if edge["target"] != edge["source"]:
                self.incident[edge["target"]].append(key)

    def path(self, source, target, eligible, depth):
        queue = deque([(source, [])])
        visited = {source}
        while queue:
            node, trail = queue.popleft()
            if len(trail) >= depth:
                continue
            for key in self.outgoing[node]:
                if key not in eligible:
                    continue
                next_node = self.edges[key]["target"]
                if next_node == target:
                    return [*trail, key]
                if next_node not in visited:
                    visited.add(next_node)
                    queue.append((next_node, [*trail, key]))
        return []

    def compare(self, spec, eligible):
        rows, links = [], set()
        for node, sources in sorted(self.audit.merges.items()):
            if node in self.audit.rejected_nodes or spec.get("node", node) != node:
                continue
            if spec.get("entity_type") and spec["entity_type"] != self.nodes[node].get("type"):
                continue
            separated = {}
            for key in self.incident[node]:
                if key in eligible:
                    for sid in cited_sources(self.edges[key]) & sources:
                        separated.setdefault(sid, []).append(key)
            if len(self.audit.independent(separated)) >= 2:
                rows.append({"node_id": node, "by_source": dict(sorted(separated.items()))})
                links.update(key for keys in separated.values() for key in keys)
        return rows, sorted(links)

    def execute(self, spec):
        kind = spec.get("type")
        source, target = spec.get("source", spec.get("node")), spec.get("target")
        filter_sources = seq(spec.get("source_ids"))
        source_id = spec.get("source_id")
        filtered = {key for key, edge in self.edges.items()
                    if (strength(edge) != "inferred" or spec.get("include_inferred") is True)
                    and (not spec.get("relation") or spec["relation"] == relation(edge))
                    and (not spec.get("condition") or spec["condition"] in edge["conditions"])
                    and (not source_id or source_id in cited_sources(edge))
                    and (not filter_sources or any(sid in cited_sources(edge) for sid in filter_sources if nonempty(sid)))}
        links, nodes, comparisons, conflicts, gaps = [], set(), [], [], []
        known = lambda key: nonempty(key) and key in self.nodes and key not in self.audit.rejected_nodes
        executed = True
        message = "材料未支持或覆盖不足，无法确定所问关系。"
        if kind == "path" and known(source) and known(target):
            depth = spec.get("max_depth", 4)
            if type(depth) is int and depth > 0 and spec.get("direction", "out") == "out":
                links = self.path(source, target, filtered, min(depth, len(self.nodes)))
                nodes.update((source, target))
            else:
                executed = False
        elif kind == "neighbors" and known(source) and spec.get("direction", "out") in ("in", "out", "both"):
            direction = spec.get("direction", "out")
            nodes.add(source)
            links = [key for key in self.incident[source] if key in filtered and (
                direction != "in" and self.edges[key]["source"] == source or
                direction != "out" and self.edges[key]["target"] == source)]
        elif kind in ("compare", "cross_paper_shared") and ("node" not in spec or known(spec["node"])):
            comparisons, links = self.compare(spec, filtered)
            nodes.update(row["node_id"] for row in comparisons)
        elif kind in ("unsupported", "unsupported_relation") and known(source) and known(target) and nonempty(spec.get("relation")):
            nodes.update((source, target))
            links = [key for key in self.outgoing[source] if key in filtered and self.edges[key]["target"] == target]
            if not links:
                gaps.append({"source": source, "relation": spec["relation"], "target": target,
                             "status": "材料未支持", "condition": spec.get("condition")})
        elif kind == "conflicts" and (source is None or known(source)):
            for row in (self.audit.conflicts[key] for key in sorted(self.audit.confirmed_conflicts)):
                affected = set(seq(row.get("nodes")))
                affected.update(self.audit.edges[key][role] for key in seq(row.get("edges"))
                                for role in ("source", "target")
                                if nonempty(self.audit.edges[key].get(role)))
                if source and source not in affected or source_id and source_id not in cited_sources(row):
                    continue
                conflicts.append(row)
                links.extend(key for key in seq(row.get("edges")) if nonempty(key) and key in filtered)
                nodes.update(key for key in seq(row.get("nodes")) if known(key))
            links = list(dict.fromkeys(links))
        else:
            executed = False

        evidence, steps = {}, []
        def add_citations(row):
            indices = []
            for ref in seq(row.get("evidence")):
                if self.audit.citations.check(ref)[0] is None:
                    position, _ = evidence.setdefault(order_key(ref), (len(evidence), ref))
                    indices.append(position)
            return indices

        for key in links:
            edge = self.edges[key]
            nodes.update((edge["source"], edge["target"]))
            steps.append({"edge_id": key, "source": edge["source"], "relation": relation(edge), "target": edge["target"],
                          "conditions": edge["conditions"], "evidence_strength": strength(edge),
                          "source_ids": sorted(cited_sources(edge)), "evidence_indices": add_citations(edge),
                          **({"premise_edge_ids": edge["premise_edge_ids"]} if strength(edge) == "inferred" else {})})
        for row in [*(self.nodes[key] for key in sorted(nodes)), *conflicts]:
            add_citations(row)
        visited = set()
        for step in steps:
            pending = deque(step.get("premise_edge_ids", []))
            while pending:
                key = pending.popleft()
                if key not in visited:
                    visited.add(key)
                    add_citations(self.edges[key])
                    pending.extend(seq(self.edges[key].get("premise_edge_ids")))
        answered = bool(links or conflicts)
        level = "unverified_or_missing"
        if answered:
            if kind == "path" and len(links) > 1 or any(step["evidence_strength"] == "inferred" for step in steps):
                level, message = "inference", "已找到图中有向链路；结论限于逐跳证据与适用条件。"
            elif kind in ("compare", "cross_paper_shared"):
                level, message = "reported", "已按独立论文返回相关边与条件，供并列比较。"
            else:
                level = "reported" if conflicts or any(step["evidence_strength"] == "reported" for step in steps) else "observed_fact"
                message = "已返回图中的支撑记录与证据。"
        if not executed:
            message = "无法确定：查询类型、端点或参数无效，或端点身份尚未核实。"
        status = "unanswerable" if not executed else "answered" if answered else "insufficient_evidence"
        return {"id": spec.get("id"), "question": spec.get("question"), "spec": spec, "executed": executed,
                "status": status, "evidence_level": level, "message": message,
                "subgraph": {"nodes": sorted(nodes), "edges": links}, "steps": steps,
                "evidence": [ref for _, ref in evidence.values()], "comparisons": comparisons, "conflicts": conflicts,
                "unsupported_relations": gaps}


def graphml(nodes, edges):
    root = ET.Element("graphml", xmlns="http://graphml.graphdrawing.org/xmlns")
    ET.SubElement(root, "key", {"id": "record", "for": "all", "attr.name": "record", "attr.type": "string"})
    target = ET.SubElement(root, "graph", edgedefault="directed")
    ids = {key: f"n{i}" for i, key in enumerate(sorted(nodes), 1)}
    for key, graph_id in ids.items():
        node = ET.SubElement(target, "node", id=graph_id)
        ET.SubElement(node, "data", key="record").text = order_key(nodes[key])
    for i, (key, edge) in enumerate(sorted(edges.items()), 1):
        node = ET.SubElement(target, "edge", id=f"e{i}", source=ids[edge["source"]], target=ids[edge["target"]])
        ET.SubElement(node, "data", key="record").text = order_key({**edge, "id": key})
    return ET.tostring(root, encoding="unicode") + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("audit", "query"))
    parser.add_argument("--graph", type=Path, required=True)
    parser.add_argument("--index", type=Path)
    parser.add_argument("--queries", type=Path)
    parser.add_argument("--work-dir", type=Path, default=Path("/app/work"))
    parser.add_argument("--graphml", action="store_true", help="Also export eligible graph records from query")
    args = parser.parse_args()
    try:
        work = work_directory(args.work_dir)
        graph_path = input_file(args.graph)
        index_path = input_file(args.index or work / INDEX_NAME)
        specs_path = input_file(args.queries) if args.queries else None
        names_out = ["kg_audit.json" if args.mode == "audit" else "kg_queries.json"]
        if args.mode == "query" and args.graphml:
            names_out.append("knowledge_graph.graphml")
        protect_targets(work, names_out, (graph_path, index_path, specs_path))
        graph = read_json(graph_path)
        index = read_json(index_path) if args.index or args.mode == "audit" or index_path.is_file() else None
        if not isinstance(graph, dict) or index is not None and not isinstance(index, dict):
            raise ValueError("Graph and supplied index must be JSON objects")
        if index is not None and graph.get("case_id") is not None and graph["case_id"] != index.get("case_id"):
            raise ValueError("Graph and corpus index have different case IDs")
        audit = Audit(graph, index).run()
        work.mkdir(parents=True, exist_ok=True)
        if args.mode == "audit":
            audit.audit_queries()
            report = audit.report()
        else:
            specs = read_json(specs_path) if specs_path else graph.get("query_specs", [])
            if not isinstance(specs, list) or not specs or any(
                    not isinstance(row, dict) or not nonempty(row.get("id")) for row in specs):
                raise ValueError("Supply a nonempty array of query specifications with string IDs")
            if len({spec["id"] for spec in specs}) != len(specs):
                raise ValueError("Query specification IDs must be unique")
            engine = QueryEngine(audit)
            report = {"status": "success", "evidence_validation": "anchored" if index is not None else "declared_only",
                      "nodes_considered": len(audit.nodes) - len(audit.rejected_nodes),
                      "edges_considered": len(engine.edges), "edges_excluded": len(audit.rejected_edges),
                      "queries": [engine.execute(spec) for spec in specs]}
            if args.graphml:
                nodes = {key: row for key, row in audit.nodes.items() if key not in audit.rejected_nodes}
                write(work / names_out[1], graphml(nodes, engine.edges))
        write(work / names_out[0], json_text(report))
        print(json_text({"status": report["status"], "report": str(work / names_out[0]),
                         "counts": report.get("counts", {"queries": len(report.get("queries", [])),
                                                         "edges": report.get("edges_considered")})}), end="")
        return int(report["status"] == "error")
    except (OSError, TypeError, ValueError, KeyError, AttributeError, RuntimeError) as exc:
        print(json_text({"status": "error", "errors": [str(exc)]}), end="", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
