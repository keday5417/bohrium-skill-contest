#!/usr/bin/env python3
"""Build, query, export and verify a paper graph against an indexed corpus."""

import argparse
from collections import defaultdict, deque
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET

from inspect_corpus import sources_summary
from kg_contract import (case_id_valid, contains_replacement, contract_errors, fingerprint,
                         json_text, nonblank, project_result, read_json, runtime_lock, write)

BASE_FIELDS = ("case_id", "status", "sources", "queries", "merge_decisions",
               "non_merge_decisions", "uncertainty", "change_records")
RECORDS = ("nodes", "edges", "merge_decisions", "non_merge_decisions", "conflicts")
QUERY_TYPES = {"neighbors", "path", "by_type", "cross_paper_shared", "conflicts", "entity_profile"}
MERGE_SCOPES = ("concept", "same_object")
INSTANCE_TYPES = ("experiment", "sample", "model_instance", "condition", "result", "claim")
PAGE_FIELDS = {"page", "page_number", "pdf_page", "pdf_page_number", "page_start", "page_end",
               "pdf_pages", "pages", "pagenum", "pdfpage", "pagenumber", "pdfpagenumber"}
PAGE_TEXT = re.compile(r"\bPDF\s*(?:p\.?|pp\.?|pages?)\s*\d+|PDF\s*第?\s*\d+\s*页", re.I)


def clean_list(value):
    return value if isinstance(value, list) else []


def object_list(value, location):
    if not isinstance(value, list) or any(not isinstance(row, dict) for row in value):
        raise ValueError(f"{location} must be an array of objects")
    return value


def ordered_unique(items):
    result = []
    seen = set()
    for item in items:
        key = json.dumps(item, sort_keys=True, ensure_ascii=False, allow_nan=False)
        if key not in seen:
            seen.add(key)
            result.append(item)
    return result


def evidence_of(row):
    evidence = row.get("evidence", [])
    return [evidence] if isinstance(evidence, dict) else clean_list(evidence)


def source_ids(row):
    return {item["source_id"] for item in evidence_of(row)
            if isinstance(item, dict) and nonblank(item.get("source_id"))}


def decision_supports(decision, row):
    scope = decision.get("scope")
    return (scope in MERGE_SCOPES and (scope != "concept" or row.get("scope") == "concept") and
            row.get("type") not in INSTANCE_TYPES and nonblank(decision.get("reason")) and
            source_ids(row) <= source_ids(decision))


def collapse_whitespace(text):
    return " ".join(text.split())


class Audit:
    def __init__(self, index):
        self.sources = {paper["source_id"]: paper for paper in index["sources"]}
        self.errors = list(index.get("errors", []))
        self.warnings = list(index.get("warnings", []))

    def issue(self, message, hard=False):
        issues = self.errors if hard else self.warnings
        if message not in issues:
            issues.append(message)

    def check_evidence(self, item, at):
        sid, pid, quote = (item.get(key) for key in ("source_id", "paragraph_id", "quote"))
        paragraph = self.sources.get(sid, {}).get("paragraphs", {}).get(pid) if (
            nonblank(sid) and nonblank(pid)) else None
        if paragraph is None:
            self.issue(f"{at}: unknown (source_id, paragraph_id) ({sid!r}, {pid!r})", hard=True)
            return
        candidates = [(paragraph["text"], loc) for loc in paragraph["locations"]]
        candidates += [(variant["text"], variant) for variant in paragraph.get("variants", [])]
        path = item.get("path")
        if path is not None:
            candidates = [(text, loc) for text, loc in candidates if loc["path"] == path]
        needle = collapse_whitespace(quote) if nonblank(quote) else ""
        matched = [loc for text, loc in candidates if needle and needle in collapse_whitespace(text)]
        if not matched:
            self.issue(f"{at}: quote does not match indexed text at {sid}/{pid}", hard=True)
        if len(needle) > 500:
            self.issue(f"{at}: shorten the verbatim quote while retaining the qualifier.")
        for key, value in item.items():
            if key.casefold() in PAGE_FIELDS and value is not None:
                if type(value) is not int or not any(loc.get("page") == value for loc in matched):
                    self.issue(f"{at}: {key}={value!r} lacks a matching physical PDF page at {sid}/{pid}",
                               hard=True)

    def inspect(self, value, at="result", inherited=None):
        """Check nested anchors, including user-projected contract fields and query evidence."""
        if isinstance(value, list):
            for i, item in enumerate(value):
                self.inspect(item, f"{at}[{i}]", inherited)
        elif isinstance(value, dict):
            location = value.get("source_id", inherited)
            anchored = "paragraph_id" in value and ("source_id" in value or "quote" in value)
            if anchored:
                self.check_evidence(value, at)
            for key, item in value.items():
                if not anchored and key.casefold() in PAGE_FIELDS and item is not None:
                    sid = location if nonblank(location) else None
                    if sid is None or not self.sources.get(sid, {}).get("has_pdf_pages"):
                        self.issue(f"{at}.{key}: page claim has no physical PDF anchor", hard=True)
                    else:
                        self.issue(f"{at}.{key}: attach the page to its quoted evidence anchor.")
                if key not in {"text", "quote"} or not anchored:
                    self.inspect(item, f"{at}.{key}", location)
        elif isinstance(value, str) and not any(s["has_pdf_pages"] for s in self.sources.values()):
            if PAGE_TEXT.search(value):
                self.issue(f"{at}: PDF page label in a corpus without physical PDF pages", hard=True)

    def graph(self, graph):
        nodes = table(graph["nodes"], "nodes", self)
        edges = table(graph["edges"], "edges", self)
        for key, row in {**nodes, **{f"edge/{k}": v for k, v in edges.items()}}.items():
            evidence = evidence_of(row)
            if not evidence or any(not isinstance(item, dict) for item in evidence):
                self.issue(f"{key}: substantive graph record needs evidence objects", hard=True)
            for pos, item in enumerate(evidence):
                if isinstance(item, dict) and not {"source_id", "paragraph_id", "quote"} <= item.keys():
                    self.issue(f"{key}.evidence[{pos}]: expected source_id, paragraph_id and quote",
                               hard=True)
            if not nonblank(row.get("type")):
                self.issue(f"{key}: assign a relation or entity type.")
        for eid, edge in edges.items():
            for side in ("source", "target"):
                endpoint = edge.get(side)
                if not nonblank(endpoint) or endpoint not in nodes:
                    self.issue(f"{eid}: {side} endpoint {endpoint!r} is absent", hard=True)
            if not edge.get("conditions") and edge.get("conditions") != []:
                self.issue(f"{eid}: record conditions or explicitly record an empty list.")
            if len(source_ids(edge)) > 1 and edge.get("scope") not in ("concept", "comparison"):
                self.issue(f"{eid}: check that multiple sources do not conflate study-specific results.")
        self.inspect(graph, "graph")
        return nodes, edges


def table(rows, location, audit):
    by_id = {}
    for i, row in enumerate(rows):
        key = row.get("id")
        if not nonblank(key) or key in by_id:
            audit.issue(f"{location}[{i}]: missing or duplicate record ID {key!r}", hard=True)
        else:
            by_id[key] = row
    return by_id


def validate_decisions(graph, audit):
    for group in ("merge_decisions", "non_merge_decisions", "conflicts"):
        for i, record in enumerate(graph[group]):
            if not nonblank(record.get("reason")):
                audit.issue(f"{group}[{i}]: record a decision reason.")
            if not evidence_of(record):
                audit.issue(f"{group}[{i}]: add evidence for independent review.")
            elif group == "conflicts" and len(evidence_of(record)) < 2:
                audit.issue(f"{group}[{i}]: cite both sides of a conflict.")


def merge_graph(draft, old, audit):
    graph = {key: ordered_unique(old.get(key, []) + draft.get(key, []))
             for key in ("merge_decisions", "non_merge_decisions", "conflicts")}
    changes = deepcopy(clean_list(old.get("change_records")))
    nodes = deepcopy(table(old.get("nodes", []), "existing nodes", audit))
    incoming = table(draft.get("nodes", []), "draft nodes", audit)
    existing_ids = set(nodes)
    redirects = {}

    def change(action, kind, key, **details):
        changes.append({"action": action, "kind": kind, "id": key, **details})

    for key, row in incoming.items():
        if key in nodes:
            old_row = nodes[key]
            if (old_row.get("type"), old_row.get("label"), old_row.get("scope")) != (
                row.get("type"), row.get("label"), row.get("scope")
            ):
                reason = "The same stable node ID was proposed with a different label, type or scope."
                graph["conflicts"].append({"nodes": [key], "reason": reason,
                                           "evidence": ordered_unique(evidence_of(old_row) + evidence_of(row))})
                change("conflict", "node", key, reason=reason)
                audit.issue(f"{key}: existing node retained. Assign the distinct candidate a new ID.")
                redirects[key] = None
            else:
                # Adding a mention to a stable ID can itself be a cross-paper merge.
                extra_sources = source_ids(row) - source_ids(old_row)
                if extra_sources and not any(
                    decision.get("node_id") == key and decision_supports(decision, {
                        **row, "evidence": evidence_of(old_row) + evidence_of(row)})
                    for decision in draft.get("merge_decisions", [])
                ):
                    reason = "A paper-scoped or ambiguous ID was reused for evidence from another paper."
                    graph["conflicts"].append({"nodes": [key], "reason": reason,
                                               "evidence": ordered_unique(evidence_of(old_row) + evidence_of(row))})
                    change("conflict", "node", key, reason=reason)
                    redirects[key] = None
                    audit.issue(f"{key}: propose a new ID and an explicit identity decision.")
                    continue
                old_row["evidence"] = ordered_unique(evidence_of(old_row) + evidence_of(row))
                old_row["aliases"] = ordered_unique(clean_list(old_row.get("aliases")) + clean_list(row.get("aliases")))
        else:
            nodes[key] = deepcopy(row)

    for decision in draft.get("merge_decisions", []):
        a, b = decision.get("from_id"), decision.get("into_id")
        if nonblank(decision.get("node_id")) and a is None and b is None:
            row = nodes.get(decision["node_id"])
            if row is None or not decision_supports(decision, row):
                audit.issue(f"Shared node {decision['node_id']}: review the documented identity evidence.")
            continue
        if not nonblank(a) or not nonblank(b) or a == b:
            audit.issue("A merge decision has an invalid from_id or into_id.")
            continue

        def current(key):
            while key in redirects and redirects[key] is not None:
                key = redirects[key]
            return key

        a, b = current(a), current(b)
        if a == b:
            continue
        if a not in nodes or b not in nodes or (a in redirects and redirects[a] is None) or (
            b in redirects and redirects[b] is None
        ):
            audit.issue(f"Merge {a} -> {b}: both candidate nodes must be available.")
            continue
        if a in existing_ids and b not in existing_ids:
            a, b = b, a
        if a in existing_ids:
            audit.issue(f"Merge {a} -> {b}: both nodes have established IDs. Retained both.")
            continue
        left, right = nodes[a], nodes[b]
        scope = decision.get("scope")
        pair = {a, b}
        blocked = False
        for row in graph["non_merge_decisions"]:
            x, y = row.get("from_id"), row.get("into_id")
            if nonblank(x) and nonblank(y) and {current(x), current(y)} == pair:
                blocked = True
        witnesses = source_ids(decision)
        concept_ok = scope != "concept" or (left.get("scope") == right.get("scope") == "concept")
        if blocked or scope not in MERGE_SCOPES or not concept_ok or (
            not nonblank(decision.get("reason")) or not evidence_of(decision) or
            left.get("type") != right.get("type") or left.get("type") in INSTANCE_TYPES or
            not source_ids(left).issubset(witnesses) or not source_ids(right).issubset(witnesses)
        ):
            audit.issue(f"Merge {a} -> {b} left separate. Review scope, identity evidence and exclusions.")
            continue
        labels = [left.get("label")] if nonblank(left.get("label")) and left["label"] != right.get("label") else []
        right["aliases"] = ordered_unique(clean_list(right.get("aliases")) +
                                          clean_list(left.get("aliases")) + labels)
        right["evidence"] = ordered_unique(evidence_of(right) + evidence_of(left))
        redirects[a] = b
        del nodes[a]
        change("merged", "node", b, from_id=a, reason=decision["reason"])

    def mapped(key):
        while nonblank(key) and key in redirects:
            key = redirects[key]
        return key

    def same_edge(first, second):
        return ({k: v for k, v in first.items() if k not in {"id", "evidence"}} ==
                {k: v for k, v in second.items() if k not in {"id", "evidence"}} and
                source_ids(first) == source_ids(second))

    edges = deepcopy(table(old.get("edges", []), "existing edges", audit))
    for key, row in table(draft.get("edges", []), "draft edges", audit).items():
        edge = {**row, "source": mapped(row.get("source")), "target": mapped(row.get("target"))}
        if any(nonblank(row.get(side)) and edge[side] is None for side in ("source", "target")):
            audit.issue(f"{key}: skipped an edge whose incoming endpoint collides with a stable node ID.")
            continue
        if key in edges:
            other = edges[key]
            if same_edge(other, edge):
                other["evidence"] = ordered_unique(evidence_of(other) + evidence_of(edge))
                continue
            suffix = 2
            while f"{key}~{suffix}" in edges and not same_edge(edges[f"{key}~{suffix}"], edge):
                suffix += 1
            new_id = f"{key}~{suffix}"
            if new_id in edges:
                edges[new_id]["evidence"] = ordered_unique(evidence_of(edges[new_id]) + evidence_of(edge))
                continue
            reason = "The established edge ID was reused for a different assertion or evidence scope."
            graph["conflicts"].append({"edges": [key, new_id], "reason": reason,
                                       "evidence": ordered_unique(evidence_of(other) + evidence_of(edge))})
            change("conflict", "edge", key, incoming_id=new_id, reason=reason)
            key, edge["id"] = new_id, new_id
        edges[key] = edge
        change("added", "edge", key)
    for key in nodes:
        if key in existing_ids:
            continue
        change("added", "node", key)
    for record in draft.get("conflicts", []):
        change("conflict", "claim", record.get("id"), reason=record.get("reason"))
    for record in graph["conflicts"]:
        if isinstance(record.get("nodes"), list):
            record["nodes"] = ordered_unique([mapped(key) or key for key in record["nodes"]])
    graph.update(nodes=list(nodes.values()), edges=list(edges.values()),
                 conflicts=ordered_unique(graph["conflicts"]),
                 change_records=ordered_unique(changes))
    return graph


class QueryGraph:
    def __init__(self, graph, nodes, edges, audit):
        self.graph, self.nodes, self.edges, self.audit = graph, nodes, edges, audit
        self.outgoing, self.incoming = defaultdict(list), defaultdict(list)
        for edge in edges.values():
            if nonblank(edge.get("source")) and nonblank(edge.get("target")):
                self.outgoing[edge["source"]].append(edge)
                self.incoming[edge["target"]].append(edge)

    def resolve(self, token):
        if not nonblank(token):
            return None, "Pass a node ID or an unambiguous node label."
        if token in self.nodes:
            return token, None
        name = token.strip().casefold()
        hits = [key for key, row in self.nodes.items()
                if any(label.strip().casefold() == name for label in [row.get("label"),
                       *clean_list(row.get("aliases"))] if nonblank(label))]
        if len(hits) == 1:
            return hits[0], None
        reason = f"Ambiguous entity {token!r}. Use one of {hits}." if hits else f"Entity {token!r} is absent."
        return None, reason

    def run(self, spec, limit):
        kind = spec.get("type")
        if not isinstance(kind, str) or kind not in QUERY_TYPES:
            return [], [], [], "unanswerable", "Unknown query type.", False
        paper = spec.get("source_id")
        if paper is not None and (not nonblank(paper) or paper not in self.audit.sources):
            return [], [], [], "unanswerable", "Unknown source_id.", False

        def include(row):
            return paper is None or paper in source_ids(row)

        relation = spec.get("relation")
        condition = spec.get("condition")

        def matches(edge):
            return include(edge) and (relation is None or edge.get("type") == relation) and (
                condition is None or condition in clean_list(edge.get("conditions")))

        def adjacent(key):
            direction = spec.get("direction", "both")
            return ((self.outgoing[key] if direction != "in" else []) +
                    (self.incoming[key] if direction != "out" else []))

        if kind in ("neighbors", "entity_profile", "path"):
            key, reason = self.resolve(spec.get("node", spec.get("source")))
            if reason:
                return [], [], [], "unanswerable", reason, True
        if kind in ("neighbors", "entity_profile"):
            if spec.get("direction", "both") not in ("in", "out", "both"):
                return [], [], [], "unanswerable", "direction must be in, out or both.", False
            edges = [edge for edge in adjacent(key) if matches(edge)]
            if kind == "neighbors" and not edges:
                return [key], [], [], "insufficient_evidence", "No evidenced matching neighbors.", True
            if kind == "entity_profile" and not include(self.nodes[key]) and not edges:
                return [], [], [], "insufficient_evidence", "Entity has no evidence in the selected source.", True
            return [key], edges, [], "answered", "", True
        if kind == "path":
            target, reason = self.resolve(spec.get("target"))
            if reason:
                return [key], [], [], "unanswerable", reason, True
            depth = spec.get("max_depth", 5)
            if type(depth) is not int or depth < 1:
                return [key, target], [], [], "unanswerable", "max_depth must be a positive integer.", False
            parent = {key: None}
            queue = deque([(key, 0)])
            while queue and target not in parent:
                node, distance = queue.popleft()
                if distance >= min(depth, 50):
                    continue
                for edge in self.outgoing[node]:
                    nxt = edge["target"]
                    if nxt not in parent and matches(edge):
                        parent[nxt] = edge
                        queue.append((nxt, distance + 1))
            if target not in parent or (key == target and not include(self.nodes[key])):
                return [key, target], [], [], "insufficient_evidence", "No evidenced directed path within the requested depth.", True
            edges = []
            node = target
            while parent[node] is not None:
                edge = parent[node]
                edges.append(edge)
                node = edge["source"]
            if len(edges) > limit:
                return [key, target], [], [], "insufficient_evidence", "Path exists but exceeds the query result limit.", True
            return [key, target], list(reversed(edges)), [], "answered", "", True
        if kind == "by_type":
            wanted = spec.get("entity_type")
            if not nonblank(wanted) and not nonblank(relation):
                return [], [], [], "unanswerable", "Pass entity_type or relation.", False
            nodes = [key for key, row in self.nodes.items() if row.get("type") == wanted and include(row)]
            edges = [row for row in self.edges.values() if nonblank(relation) and matches(row)]
        elif kind == "cross_paper_shared":
            wanted = spec.get("entity_type")
            nodes = [key for key, row in self.nodes.items()
                     if (wanted is None or row.get("type") == wanted) and include(row) and
                     len({sid for sid in source_ids(row)
                          if self.audit.sources.get(sid, {}).get("identity_confirmed")}) >= 2 and
                     any(decision_supports(decision, row) and (
                         decision.get("node_id") == key or any(
                             change.get("action") == "merged" and change.get("id") == key and
                             change.get("from_id") in (decision.get("from_id"), decision.get("into_id"))
                             for change in self.graph["change_records"] if isinstance(change, dict))
                     ) for decision in self.graph["merge_decisions"])]
            edges = []
        else:
            affected = spec.get("node")
            if affected is not None:
                affected, reason = self.resolve(affected)
                if reason:
                    return [], [], [], "unanswerable", reason, True
            conflicts = [row for row in self.graph["conflicts"] if include(row) and
                         (affected is None or affected in clean_list(row.get("nodes")))]
            if conflicts:
                nodes = [key for row in conflicts for key in clean_list(row.get("nodes")) if nonblank(key)]
                edges = [self.edges[key] for row in conflicts for key in clean_list(row.get("edges"))
                         if nonblank(key) and key in self.edges]
                return nodes, edges, conflicts, "answered", "", True
            nodes, edges = [], []
        status = "answered" if nodes or edges else "insufficient_evidence"
        return nodes, edges, [], status, "" if nodes or edges else "No matching evidence in this graph.", True

    def queries(self, specs):
        results = []
        used = set()
        for i, spec in enumerate(specs, 1):
            qid = spec.get("id", f"q{i}")
            if not nonblank(qid) or qid in used:
                self.audit.issue(f"Query {i}: missing or duplicate query ID.")
                continue
            used.add(qid)
            limit = spec.get("limit", 25)
            if type(limit) is not int or limit < 1:
                self.audit.issue(f"{qid}: using the default positive limit of 25.")
                limit = 25
            nodes, edges, conflicts, status, reason, executed = self.run(spec, limit)
            if not executed:
                self.audit.issue(f"{qid}: {reason}")
            truncated = len(set(nodes)) > limit or len(edges) > limit or len(conflicts) > limit
            edges = ordered_unique(edges)[:limit]
            node_keys = ordered_unique(nodes)[:limit]
            node_keys += [row[side] for row in edges for side in ("source", "target")
                          if nonblank(row.get(side))]
            node_rows = [self.nodes[key] for key in dict.fromkeys(node_keys) if key in self.nodes]
            conflicts = conflicts[:limit]
            paper = spec.get("source_id")
            clips = ordered_unique([item for row in edges + conflicts + node_rows for item in evidence_of(row)
                                    if isinstance(item, dict) and
                                    {"source_id", "paragraph_id", "quote"} <= item.keys() and
                                    (paper is None or spec.get("type") == "cross_paper_shared" or
                                     item["source_id"] == paper)])
            result = {"id": qid, "type": spec.get("type"), "spec": spec, "status": status,
                      "executed": executed, "subgraph": {"nodes": node_rows, "edges": edges},
                      "evidence": clips, "conflicts": conflicts, "truncated": truncated}
            if reason:
                result["reason"] = reason
            if executed and status == "answered" and not clips:
                result.update(status="insufficient_evidence", reason="Matched records lack source evidence.")
            results.append(result)
        return results


def graphml(graph):
    namespace = "http://graphml.graphdrawing.org/xmlns"
    root = ET.Element("graphml", {"xmlns": namespace})
    for key, target in (("label", "node"), ("kind", "all"), ("record", "all")):
        ET.SubElement(root, "key", {"id": key, "for": target, "attr.name": key, "attr.type": "string"})
    tree = ET.SubElement(root, "graph", {"id": "literature", "edgedefault": "directed"})
    ids = {}

    def data(element, key, value):
        if value is not None:
            ET.SubElement(element, "data", {"key": key}).text = value

    for i, node in enumerate(graph["nodes"], 1):
        key = ids[node["id"]] = f"n{i}"
        element = ET.SubElement(tree, "node", {"id": key})
        # JSON encoding preserves control characters safely inside the XML data field.
        if nonblank(node.get("label")):
            label = "".join(char if ord(char) >= 32 and ord(char) not in (0xFFFE, 0xFFFF)
                            else " " for char in node["label"])
            data(element, "label", label)
        if nonblank(node.get("type")):
            data(element, "kind", node["type"] if node["type"].isprintable() else repr(node["type"]))
        data(element, "record", json.dumps(node, ensure_ascii=True, allow_nan=False))
    for i, edge in enumerate(graph["edges"], 1):
        element = ET.SubElement(tree, "edge", {"id": f"e{i}", "source": ids[edge["source"]],
                                               "target": ids[edge["target"]]})
        if nonblank(edge.get("type")):
            data(element, "kind", edge["type"] if edge["type"].isprintable() else repr(edge["type"]))
        data(element, "record", json.dumps(edge, ensure_ascii=True, allow_nan=False))
    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def inline(value):
    return " ".join(str(value).split()).replace("\\", "\\\\").replace("|", "\\|").replace("`", "\\`")


def report(graph):
    counts = graph["counts"]
    lines = ["# 文献知识图谱", "",
             f"案例 {inline(graph['case_id'])} · {inline(graph['status'])}",
             f"论文 {counts['sources']} · 节点 {counts['nodes']} · 有向边 {counts['edges']}", "",
             "[结构化图谱](knowledge_graph.json) · [GraphML](knowledge_graph.graphml)", "",
             "## 论文与证据范围", ""]
    for source in graph["sources"]:
        lines.append(f"- {inline(source['source_id'])} · {inline(source.get('title') or '题名未报告')}"
                     f" · DOI {inline(source.get('doi') or '未报告')}"
                     f" · 版本 {inline(source.get('version') or '未报告')}"
                     f" · {source['paragraph_count']} 个索引段落")
    lines += ["", "## 已运行查询", ""]
    for query in graph["queries"]:
        subgraph = query["subgraph"]
        lines.append(f"### {inline(query['id'])} · {inline(query['type'])}")
        lines.append("")
        lines.append(f"{inline(query['spec'].get('question', ''))}  ")
        lines.append(f"{query['status']} · {len(subgraph['nodes'])} 个节点 · {len(subgraph['edges'])} 条边")
        if query.get("reason"):
            lines.append(f"\n{inline(query['reason'])}")
        if query["truncated"]:
            lines.append("\n已达到查询结果上限。")
        lines.append("")
        for edge in subgraph["edges"]:
            lines.append(f"- {inline(edge['source'])} → {inline(edge['target'])} · {inline(edge.get('type'))}"
                         f" · 条件 {inline(edge.get('conditions', '未标注'))}")
        for clip in query["evidence"][:4]:
            lines.append(f"- {inline(clip['source_id'])} / {inline(clip['paragraph_id'])} · "
                         f"“{inline(clip['quote'])}”")
        lines.append("")
    for key, title in (("merge_decisions", "合并决策"), ("non_merge_decisions", "保留独立对象"),
                       ("conflicts", "冲突"), ("uncertainty", "未报告与证据限制")):
        lines += [f"## {title}", ""]
        if not graph[key]:
            lines.append("无记录。")
        for row in graph[key]:
            if isinstance(row, dict):
                participants = [row[k] for k in ("from_id", "into_id", "node_id") if k in row]
                participants += clean_list(row.get("nodes")) + clean_list(row.get("edges"))
                reason = row.get("reason") or row.get("detail") or row
                lines.append(f"- {inline(' / '.join(map(str, participants)) + ' · ' if participants else '')}"
                             f"{inline(reason)}")
                for clip in evidence_of(row):
                    if isinstance(clip, dict) and all(k in clip for k in ("source_id", "paragraph_id", "quote")):
                        lines.append(f"  - {inline(clip['source_id'])} / {inline(clip['paragraph_id'])} · "
                                     f"“{inline(clip['quote'])}”")
            else:
                lines.append(f"- {inline(row)}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def query_summary(query):
    graph = query["subgraph"]
    return {**{key: query[key] for key in ("id", "type", "status", "executed", "truncated")},
            **({"question": query["spec"]["question"]} if "question" in query["spec"] else {}),
            **({"reason": query["reason"]} if "reason" in query else {}),
            "node_count": len(graph["nodes"]), "edge_count": len(graph["edges"]),
            "evidence_count": len(query["evidence"]), "evidence": query["evidence"][:2]}


def coverage(graph, audit):
    executed = sum(query.get("executed") is True for query in graph["queries"])
    if executed < 3:
        audit.issue(f"Only {executed} graph queries executed. The reading task asks for at least 3.")
    supported = sum(query.get("status") == "answered" and bool(query.get("evidence"))
                    for query in graph["queries"])
    if not supported:
        audit.issue("No executed query returned a supported answer.")
    covered = {sid for row in graph["nodes"] for sid in source_ids(row)}
    linked = {sid for row in graph["edges"] for sid in source_ids(row)}
    indexed = {sid for sid, source in audit.sources.items()
               if source["paragraphs"] and source["identity_confirmed"]}
    if indexed - covered:
        audit.issue("Some indexed independent papers have no graph nodes.")
    if indexed - linked:
        audit.issue("Some indexed independent papers have no graph edges.")
    if len(indexed) > 1 and not graph["merge_decisions"] and not graph["non_merge_decisions"]:
        audit.issue("Record reviewed cross-paper identity candidates and the supporting evidence.")
    return bool(executed >= 3 and supported and graph["nodes"] and graph["edges"]
                and indexed <= covered and indexed <= linked)


def draft_data(data, name):
    if not isinstance(data, dict):
        raise ValueError(f"{name} must contain an object")
    return {**data, **{key: object_list(data.get(key, []), f"{name}.{key}") for key in RECORDS}}


def load_index(path, case_path):
    index = read_json(path)
    if not isinstance(index, dict):
        raise ValueError("corpus index must contain an object")
    if case_path is not None:
        case = read_json(case_path)
        if not isinstance(case, dict) or not case_id_valid(case.get("case_id")):
            raise ValueError("Missing or invalid case_id in case.json")
        if contains_replacement(case):
            raise ValueError("U+FFFD in case.json")
        if case["case_id"] != index.get("case_id") or case.get("output_contract", {}) != index.get("output_contract"):
            raise ValueError("case.json differs from the indexed case. Rerun inspect_corpus.py.")
    return index


def index_checks(index, audit):
    if not case_id_valid(index.get("case_id")):
        audit.issue("Missing or invalid case_id in corpus index.", hard=True)
    if contains_replacement(index):
        audit.issue("U+FFFD in corpus index.", hard=True)
    payload = {key: value for key, value in index.items() if key != "index_sha256"}
    actual = hashlib.sha256(json_text(payload).encode("utf-8")).hexdigest()
    if actual != index.get("index_sha256"):
        audit.issue("Corpus index differs from the indexed material snapshot. Re-index the local inputs.", hard=True)


def make_result(graph, index, draft, audit):
    queries = [query_summary(query) for query in graph["queries"]]
    base = {"case_id": index["case_id"], "status": graph["status"], "stage": "graph_built",
            "index_sha256": index["index_sha256"], "counts": graph["counts"],
            "sources": graph["sources"], "queries": queries,
            "merge_decisions": graph["merge_decisions"], "non_merge_decisions": graph["non_merge_decisions"],
            "conflict_count": len(graph["conflicts"]), "uncertainty": graph["uncertainty"],
            "warnings": audit.warnings, "errors": audit.errors, "change_records": graph["change_records"],
            "artifacts": {"knowledge_graph": "knowledge_graph.json", "graphml": "knowledge_graph.graphml",
                          "report": "kg_report.md"}}
    available = {**draft.get("result_fields", {}), **graph,
                 "queries": graph["queries"], "query_results": graph["queries"],
                 "knowledge_graph": graph, "graph": graph, "entities": graph["nodes"],
                 "relations": graph["edges"], "inputs": index["inputs"],
                 "output_contract": index["output_contract"],
                 "knowledge_graph_path": "knowledge_graph.json", "graphml_path": "knowledge_graph.graphml",
                 "report_path": "kg_report.md"}
    result = project_result(base, available, index["output_contract"])
    issues = contract_errors(result, index["output_contract"])
    if any(problem.startswith("result.queries[") for problem in issues):
        result["queries"] = graph["queries"]
    return result


def build(args, index, out, audit):
    result_path = out / "result.json"
    if index["status"] == "refused":
        saved = read_json(result_path)
        if saved.get("status") != "refused":
            audit.issue("Re-index the unavailable inputs to restore the refusal checkpoint.", hard=True)
        return
    if not args.draft or not args.query_spec:
        raise ValueError("Build mode requires --draft and --query-spec")
    draft = draft_data(read_json(args.draft), "draft")
    old = draft_data(read_json(args.existing_kg), "existing_kg") if args.existing_kg else {}
    specs = read_json(args.query_spec)
    if isinstance(specs, dict):
        specs = specs.get("queries")
    specs = object_list(specs, "query spec")
    if not isinstance(draft.get("result_fields", {}), dict):
        raise ValueError("draft.result_fields must be an object")
    if any(contains_replacement(value) for value in (draft, old, specs)):
        audit.issue("U+FFFD in draft, existing graph or query specification.", hard=True)
    audit.inspect(draft, "draft")
    audit.inspect(old, "existing graph")
    graph = merge_graph(draft, old, audit)
    nodes, edges = audit.graph(graph)
    validate_decisions(graph, audit)
    graph["queries"] = QueryGraph(graph, nodes, edges, audit).queries(specs)
    complete = coverage(graph, audit)
    if index["missing"] or any(f["status"] == "unavailable" and f["path"].endswith(".pdf")
                               for f in index["files"]) or any(
        not row["paragraphs"] for row in index["sources"] if row["identity_confirmed"]
    ):
        complete = False
    if draft.get("status") not in (None, "partial", "success"):
        audit.issue("Draft status should identify partial work with the value 'partial'.")
    uncertain = ordered_unique(clean_list(old.get("uncertainty")) + clean_list(draft.get("uncertainty")) +
                               index["warnings"])
    graph.update(case_id=index["case_id"], sources=sources_summary(index), uncertainty=uncertain,
                 status="success" if complete and draft.get("status") != "partial" and not audit.errors else "partial",
                 index_sha256=index["index_sha256"])
    graph["counts"] = {key: len(graph[key]) for key in ("sources", "nodes", "edges", "conflicts", "queries")}
    if not complete:
        uncertain.append("Graph coverage or query results are incomplete. See warnings for details.")
    result = make_result(graph, index, draft, audit)
    audit.inspect(result)
    for problem in contract_errors(result, index["output_contract"]):
        audit.issue(problem, hard=True)
    result["warnings"], result["errors"] = audit.warnings, audit.errors
    if audit.errors:
        if result_path.exists():
            prior = read_json(result_path)
            if prior.get("status") == "success" and prior.get("index_sha256") == index["index_sha256"]:
                audit.issue("A previous successful graph snapshot has been retained.")
                return
        result.update(status="partial", stage="build_failed")
        result.pop("artifacts", None)
        result["uncertainty"] = ordered_unique(result["uncertainty"] + audit.errors)
        # Never persist fabricated evidence or replacement characters over a clean checkpoint.
        if not any(contains_replacement(value) for value in (result, graph)) and not any(
            "quote does not match" in error or "PDF page" in error or "unknown (source_id" in error
            for error in audit.errors
        ):
            write(result_path, json_text(result, compact=True))
        return
    artifacts = {"knowledge_graph.json": json_text(graph), "knowledge_graph.graphml": graphml(graph),
                 "kg_report.md": report(graph)}
    # Commit marker first makes a concurrent or interrupted readers' view honestly partial.
    write(result_path, json_text({**result, "status": "partial", "stage": "writing_artifacts"},
                                 compact=True))
    for name, payload in artifacts.items():
        write(out / name, payload)
    result["artifact_fingerprints"] = {name: fingerprint(out / name) for name in artifacts}
    write(result_path, json_text(result, compact=True))


def verify(index, out, audit):
    result = read_json(out / "result.json")
    if not isinstance(result, dict):
        raise ValueError("result.json must contain an object")
    if not case_id_valid(result.get("case_id")) or result["case_id"] != index.get("case_id"):
        audit.issue("result.json case_id is missing or differs from the indexed case.", hard=True)
    if result.get("status") not in ("success", "partial", "refused"):
        audit.issue("result.json must identify the run status.", hard=True)
    for key in BASE_FIELDS:
        if key not in result:
            audit.issue(f"result.json missing {key}", hard=True)
    if result.get("sources") != sources_summary(index):
        audit.issue("result.json source metadata differs from the indexed inputs.", hard=True)
    for problem in contract_errors(result, index["output_contract"]):
        audit.issue(problem, hard=True)
    if contains_replacement(result):
        audit.issue("U+FFFD in result.json.", hard=True)
    audit.inspect(result)
    if result.get("index_sha256") != index["index_sha256"]:
        audit.issue("result.json does not identify the current corpus index.", hard=True)
    if result.get("stage") != "graph_built":
        if result.get("status") == "success":
            audit.issue("Success requires a completed graph stage.", hard=True)
        else:
            audit.issue(f"Checkpoint stage {result.get('stage')} has no completed graph.")
        return result.get("status")
    graph = draft_data(read_json(out / "knowledge_graph.json"), "final graph")
    if contains_replacement(graph):
        audit.issue("U+FFFD in knowledge_graph.json.", hard=True)
    if graph.get("case_id") != result.get("case_id") or graph.get("index_sha256") != index["index_sha256"]:
        audit.issue("Graph identity differs from result.json or the corpus index.", hard=True)
    if graph.get("status") != result.get("status") or graph.get("sources") != result.get("sources"):
        audit.issue("Graph status or sources differ from result.json.", hard=True)
    nodes, edges = audit.graph(graph)
    validate_decisions(graph, audit)
    queries = object_list(graph.get("queries", []), "graph.queries")
    recomputed = QueryGraph(graph, nodes, edges, audit).queries(
        [query["spec"] for query in queries if isinstance(query.get("spec"), dict)])
    if recomputed != queries:
        audit.issue("Graph query records differ from execution against the saved graph.", hard=True)
    if result.get("queries") not in (queries, [query_summary(query) for query in recomputed]):
        audit.issue("result.json query records differ from the executed graph queries.", hard=True)
    for group in ("merge_decisions", "non_merge_decisions", "change_records"):
        if graph.get(group) != result.get(group):
            audit.issue(f"{group} differs between result.json and knowledge_graph.json.", hard=True)
    complete = coverage({**graph, "queries": recomputed}, audit)
    if not complete and result.get("status") == "success":
        audit.issue("Graph coverage or query execution does not support a success status.")
    for name in ("knowledge_graph.json", "knowledge_graph.graphml", "kg_report.md"):
        path = out / name
        if not path.is_file():
            audit.issue(f"Graph artifact missing: {name}", hard=True)
            continue
        if contains_replacement(path.read_text(encoding="utf-8")):
            audit.issue(f"U+FFFD in {name}.", hard=True)
        if result.get("artifact_fingerprints", {}).get(name) != fingerprint(path):
            audit.issue(f"Graph artifact fingerprint differs: {name}", hard=True)
    return result.get("status")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--draft", "--draft-kg", type=Path)
    parser.add_argument("--query-spec", type=Path)
    parser.add_argument("--existing-kg", type=Path)
    parser.add_argument("--case-json", type=Path)
    parser.add_argument("--index", type=Path)
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    default_work = Path("/app/work") if Path("/app/work").is_dir() else Path("work")
    work = (args.work_dir or (args.index.parent if args.index else default_work)).resolve()
    out = (args.out_dir or (Path("/app/output") if work == Path("/app/work") else Path("output"))).resolve()
    try:
        out.mkdir(parents=True, exist_ok=True)
        with runtime_lock(work, shared=args.verify):
            index = load_index(args.index or work / "corpus_index.json", args.case_json)
            audit = Audit(index)
            index_checks(index, audit)
            if args.verify:
                status = verify(index, out, audit)
            else:
                build(args, index, out, audit)
                status = read_json(out / "result.json").get("status") if not audit.errors else "error"
        value = {"status": "error" if audit.errors else status, "errors": audit.errors, "warnings": audit.warnings}
        print(json_text(value), end="")
        return int(bool(audit.errors))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        print(json_text({"status": "error", "errors": [str(exc)], "warnings": []}), end="")
        return 1


if __name__ == "__main__":
    sys.exit(main())
