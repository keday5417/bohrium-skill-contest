#!/usr/bin/env python3
"""Index actual paper text, retrieve evidence, and compute directed graph queries."""
import argparse
from collections import defaultdict, deque
import hashlib
from itertools import count
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

BUNDLE = ("corpus-manifest.json", "primary-material.json", "secondary-material.json",
          "secondary-publisher.xml", "material.json")
ROLES = dict(zip(BUNDLE[1:4], ("primary", "secondary", "secondary")))
FORMATS = {".json", ".xml", ".pdf", ".md", ".txt"}
IDS = ("source_id", "paper_id", "article_id", "document_id", "paper_source_id", "source")
PAPERS = "papers articles documents sources materials".split()
PARAS = "paragraphs body_paragraphs jats_paragraphs paragraph_index".split()
META = {"doi": ("doi", "DOI", "article_doi"), "title": ("title", "article_title"),
        "authors": ("authors", "author_list"), "year": ("year", "publication_year"),
        "license": ("license", "licence", "license_id", "license_url"), "version": ("version", "article_type"),
        "source_sha256": ("source_sha256", "sha256", "source_hash", "original_sha256")}

def read_json(path):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError(f"Duplicate JSON key in {path}")
        return result
    value = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)
    json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")
    return value

def json_text(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n"

def write(path, content):
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(content)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)

def work_directory(path):
    path = path.resolve()
    protected = [Path("/app/output"), Path("/input")]
    if any(path == root or root in path.parents for root in protected + [p.resolve() for p in protected]):
        raise ValueError(f"Protected work directory: {path}")
    return path

def first(row, keys):
    return next((row[k] for k in keys if row.get(k) not in (None, "")), None)

def flat(text):
    return " ".join(text.split())

def doi(value):
    value = re.sub(r"^(https?://(?:dx\.)?doi\.org/|doi:\s*)", "", str(value).strip(), flags=re.I)
    return value.casefold() if re.fullmatch(r"10\.\d{4,9}/\S+", value) else None

def identity(row, keys=IDS):
    value = first(row, keys)
    if isinstance(value, dict):
        value = first(value, (*IDS, "id", "doi"))
    return value.strip() if isinstance(value, str) and value.strip() else None

def meta(row):
    nested = first(row, ("metadata", "article_meta", "paper", "bibliographic"))
    row = {**nested, **row} if isinstance(nested, dict) else row
    result = {k: first(row, names) for k, names in META.items()}
    result["doi"] = doi(result["doi"])
    return {k: v for k, v in result.items() if v is not None}

def paths(value):
    if isinstance(value, dict):
        yield from paths([v for k, v in value.items() if k not in {"metadata", "outputs"}])
    elif isinstance(value, list):
        for child in value:
            yield from paths(child)
    elif isinstance(value, str) and "\n" not in value and "://" not in value:
        candidate = Path(value)
        if candidate.suffix.lower() in FORMATS:
            yield candidate

def json_rows(value, group="", ctx=(None, None, None), key_id=None, aggregate=False):
    if isinstance(value, str):
        if flat(value):
            yield (*ctx, key_id, value.strip())
    elif isinstance(value, list):
        for row in value:
            yield from json_rows(row, group, ctx)
    elif isinstance(value, dict):
        sid, own_doi, section = ctx
        if not aggregate:
            token = identity(value, (*IDS, "id") if group in PAPERS else IDS)
            own_doi = meta(value).get("doi") or (own_doi if not token or token == sid else None)
            sid = token or sid
        heading = first(value, ("section", "section_title", "section_path", "heading", "title")) or section
        ctx = sid, own_doi, " / ".join(map(str, heading)) if isinstance(heading, list) else heading
        ids = ("paragraph_id", "jats_paragraph_id", "jats_id", "para_id", "pid")
        pid = first(value, (*ids, "id", "@id") if group in PARAS else ids) or key_id
        body = first(value, ("text", "paragraph_text", "content", "plain_text", "verbatim_text", "value", "paragraph"))
        if isinstance(body, str) and flat(body) and (pid or group in PARAS):
            yield (*ctx, str(pid) if pid is not None else None, body.strip())
            return
        for key, child in value.items():
            if key in {*PAPERS, *PARAS, "sections", "abstract", "body", "text", "content", "full_text", "fulltext", "data", "material"}:
                yield from json_rows(child, key, ctx)
            elif group in PARAS or group in PAPERS and isinstance(child, (list, dict)):
                owner = (key, None, ctx[2]) if group in PAPERS else ctx
                yield from json_rows(child, group, owner, key if group in PARAS else None)

def material(path):
    suffix = path.suffix.lower()
    if suffix == ".xml":
        root = ET.parse(path).getroot()
        for element in root.iter():
            element.tag = element.tag.rsplit("}", 1)[-1]
        article = root if root.tag == "article" else root.find(".//article")
        if article is None:
            raise ValueError("No JATS article")
        front = "./front/article-meta"
        def walk(element, section=None):
            if element.tag == "sec":
                section = element.findtext("title") or section
            if element.tag == "p":
                yield None, None, section, element.get("id") or element.get("{http://www.w3.org/XML/1998/namespace}id"), flat("".join(element.itertext()))
            elif element.tag not in {"sub-article", "response", "ref-list"}:
                for child in element:
                    yield from walk(child, section)
        metadata = {"doi": article.findtext(f"{front}/article-id[@pub-id-type='doi']"),
                    "title": article.findtext(f"{front}/title-group/article-title")}
        return metadata, [row for e in article.findall(f"{front}/abstract") + article.findall("./body") for row in walk(e)]
    if suffix == ".pdf":
        try:
            import fitz
            with fitz.open(path) as document:
                pages = [page.get_text() for page in document]
        except (ImportError, AttributeError, RuntimeError, ValueError, OSError):
            cmd = ["pdftotext", "-layout", "-enc", "UTF-8", str(path), "-"]
            pages = subprocess.check_output(cmd, stderr=subprocess.PIPE, timeout=60).decode("utf-8").split("\f")
        return {}, [(None, None, None, f"pdf-page-{i}", text) for i, text in enumerate(pages, 1)]
    return {}, [(None, None, None, None, block) for block in re.split(r"\n\s*\n", path.read_text(encoding="utf-8-sig"))]

def index_corpus(args, work):
    case = read_json(args.case_json) if args.case_json else {}
    root = args.case_json.parent if args.case_json else None
    task = args.task_md or (root / "task.md" if root else None)
    if task is not None:
        task.read_text(encoding="utf-8-sig")
    controls = {p.resolve() for p in (args.case_json, task) if p}
    inputs = args.input or [root]
    files, missing, warnings, sources, aliases, records = set(), [], [], {}, defaultdict(set), []
    for path in inputs:
        if path.is_dir():
            files.update(p for p in path.rglob("*") if p.is_file() and p.suffix.lower() in FORMATS
                         and work not in p.resolve().parents)
        elif path.is_file():
            files.add(path)
        else:
            missing.append(str(path))
    inputs_named = {k: v for k, v in case.items() if k in {*PAPERS, "input", "inputs", "material",
                    "artifacts", "files", "attachments", "resources"} or k.endswith(("_files", "_file", "_path"))}
    bases = ([root] if root else []) + [p if p.is_dir() else p.parent for p in inputs]
    for path in paths(inputs_named):
        found = next((base / path for base in bases if (base / path).is_file()), None)
        if found:
            files.add(found)
        else:
            missing.append(str(path))
    files.update(q for p in list(files) if p.name in BUNDLE for q in (p.parent / n for n in BUNDLE) if q.is_file())
    files = {p.resolve() for p in files if p.name not in {"case.json", "task.md", "result.json"}} - controls
    revised = any(p.name in BUNDLE[:-1] for p in files)
    def lookup(value):
        matches = aliases[doi(value) or value]
        return next(iter(matches)) if len(matches) == 1 else None
    def source(sid, metadata, path, role=None, names=()):
        given_doi = metadata.get("doi")
        candidates = (sid, role, path.name if path.name not in (BUNDLE[0], BUNDLE[-1]) else None)
        key = lookup(given_doi) or next((k for k in map(lookup, candidates)
                                       if k and (not given_doi or sources[k].get("doi") in (None, given_doi))), None)
        if key is None:
            base = sid or given_doi or role or path.stem
            key = base if base not in sources else next(f"{base}-{i}" for i in count(2) if f"{base}-{i}" not in sources)
            sources[key] = {"source_id": key, "files": [], "paragraphs": {}}
        for k, v in metadata.items():
            if sources[key].setdefault(k, v) != v:
                warnings.append(f"{key}: differing {k} in {path.name}.")
        for alias in filter(None, (key, sid, given_doi, role, *names)):
            aliases[alias].add(key)
        return key
    for path in sorted(files, key=lambda p: (BUNDLE.index(p.name) if p.name in BUNDLE else len(BUNDLE), p)):
        file = {"path": str(path), "source_ids": []}
        records.append(file)
        try:
            raw = path.read_bytes()
            file.update(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
            suffix = path.suffix.lower()
            role, aggregate = ROLES.get(path.name), revised and path.name == BUNDLE[-1]
            data = read_json(path) if suffix == ".json" else None
            if path.name == BUNDLE[0]:
                entries = first(data, (*PAPERS, "corpus", "entries")) if isinstance(data, dict) else data
                entries = data if entries is None else entries
                if isinstance(entries, dict):
                    entries = [{"id": k, **row} for k, row in entries.items() if isinstance(row, dict)]
                for row in entries:
                    names = {p.name for p in paths(row)} - {BUNDLE[0], BUNDLE[-1]}
                    slot = next((ROLES[n] for n in sorted(names) if n in ROLES), first(row, ("role", "slot")))
                    file["source_ids"].append(source(identity(row, (*IDS, "id")), meta(row), path, slot, sorted(names)))
                continue
            metadata, rows = material(path) if data is None else (
                data if isinstance(data, dict) else {}, json_rows(data, aggregate=aggregate))
            default = None if aggregate else source(identity(metadata, (*IDS, "id")), meta(metadata), path, role)
            for n, (token, row_doi, head, pid, body) in enumerate(rows, 1):
                if not body.strip():
                    continue
                key = lookup(row_doi) or lookup(token)
                if key and row_doi and (sources[key].get("doi") not in (None, row_doi) or lookup(token) not in (None, key)):
                    warnings.append(f"{path.name}/{pid}: conflicting row identity; paragraph excluded.")
                    continue
                if not key and aggregate and not row_doi and pid:
                    matches = [k for k, s in sources.items() if pid in s["paragraphs"]
                               and flat(s["paragraphs"][pid]["text"]) == flat(body)]
                    key = matches[0] if len(matches) == 1 else None
                if key is None and not (token or row_doi or aggregate):
                    key = default
                if key is None:
                    label = "aggregate " if aggregate else ""
                    warnings.append(f"{path.name}/{pid}: unassigned {label}paragraph excluded.")
                    continue
                file["source_ids"].append(key)
                anchor = "jats" if pid and (aggregate or role or suffix == ".xml") else "text"
                location = {"path": str(path), "anchor_type": anchor}
                if suffix == ".pdf":
                    location.update(anchor_type="pdf_page", page=n)
                pid = pid or f"text:{path.stem}:{n}"
                paragraph = sources[key]["paragraphs"].setdefault(pid, {"paragraph_id": pid, "text": body.strip(),
                                                                        "section": head, "locations": [], "variants": []})
                if flat(body) != flat(paragraph["text"]):
                    paragraph["variants"].append({**location, "text": body.strip(), "section": head})
                elif location not in paragraph["locations"]:
                    paragraph["locations"].append(location)
            if default and default not in file["source_ids"]:
                warnings.append(f"{path.name}: no readable paragraphs attributed to {default}.")
        except (OSError, ValueError, ET.ParseError, subprocess.SubprocessError, TypeError, AttributeError) as exc:
            file["error"] = str(exc)
    for file in records:
        file["source_ids"] = list(dict.fromkeys(file["source_ids"]))
        for key in file["source_ids"]:
            sources[key]["files"].append(file["path"])
    readable = sorted((s for s in sources.values() if s["paragraphs"]), key=lambda s: s["source_id"] != lookup("primary"))
    for i, row in enumerate(readable, 1):
        row["work_file"] = f"paper_{i}_clean.md"
        paragraphs_md = [f"## {pid} · {p['section'] or p['locations'][0]['anchor_type']}\n\n{p['text']}"
                         for pid, p in row["paragraphs"].items()]
        heading = f"# {row.get('title') or row['source_id']}\n\nsource_id: {row['source_id']}"
        write(work / row["work_file"], "\n\n".join([heading, *paragraphs_md]) + "\n")
    if revised and len(readable) < 2:
        warnings.append("Fewer than two independently identified papers have readable text.")
    index = {"case_id": case.get("case_id"), "output_contract": case.get("output_contract", {}),
             "task_path": str(task.resolve()) if task else None, "revised_jats": revised,
             "status": "indexed" if readable else "input_unavailable", "sources": list(sources.values()),
             "files": records, "missing": sorted(set(missing)), "warnings": list(dict.fromkeys(warnings))}
    write(work / "corpus_index.json", json_text(index))
    return index

def source_ids(row):
    return {r["source_id"] for r in row.get("evidence", []) if isinstance(r.get("source_id"), str)}

def graph_analysis(graph, specs, standard):
    nodes, edges = ({r["id"]: r for r in graph.get(k, [])} for k in ("nodes", "edges"))
    if len(nodes) != len(graph.get("nodes", [])) or len(edges) != len(graph.get("edges", [])):
        raise ValueError("Graph record IDs must be unique")
    adjacent, neighbors, provenance, degree = defaultdict(list), defaultdict(set), defaultdict(set), defaultdict(int)
    for eid, edge in sorted(edges.items()):
        u, v = edge.get("source"), edge.get("target")
        if u not in nodes or v not in nodes:
            raise ValueError(f"{eid}: unknown edge endpoint")
        adjacent[u].append(eid)
        neighbors[u].add(v)
        neighbors[v].add(u)
        degree[u] += 1
        degree[v] += 1
        for node in (u, v):
            provenance[node].update(source_ids(edge))
    nx = None
    if not standard:
        try:
            import networkx as nx
        except ImportError:
            pass
    if nx:
        net = nx.MultiDiGraph()
        net.add_nodes_from(nodes)
        net.add_edges_from((e["source"], e["target"], k) for k, e in edges.items())
        components, centrality = list(nx.weakly_connected_components(net)), nx.degree_centrality(net)
    else:
        centrality = {n: (degree[n] / (len(nodes) - 1) if len(nodes) > 1 else 1) for n in nodes}
        remaining, components = set(nodes), []
        while remaining:
            seed = min(remaining)
            stack, seen = [seed], {seed}
            while stack:
                found = neighbors[stack.pop()] - seen
                seen.update(found)
                stack.extend(found)
            components.append(seen)
            remaining -= seen
    bridges = {n: sorted(ids) for n, ids in sorted(provenance.items()) if len(ids) > 1}
    reviewed = {d.get("node_id") or d.get("into_id") for d in graph.get("merge_decisions", [])
                if d.get("scope") in ("concept", "same_object") and len(source_ids(d)) > 1}
    def execute(spec):
        kind = spec.get("type")
        start, end = spec.get("node", spec.get("source")), spec.get("target")
        selected, hits, conflicts = [], set(), []
        eligible = {k for k, e in edges.items() if (not spec.get("relation") or e.get("type") == spec["relation"])
                    and (not spec.get("condition") or spec["condition"] in e.get("conditions", []))
                    and (not spec.get("source_id") or spec["source_id"] in source_ids(e))}
        direction, depth = spec.get("direction", "out"), spec.get("max_depth", len(nodes))
        valid = True
        if kind == "neighbors" and start in nodes and direction in ("out", "in", "both"):
            selected = [k for k in sorted(eligible) if (direction != "in" and edges[k]["source"] == start)
                        or (direction != "out" and edges[k]["target"] == start)]
        elif kind == "path" and start in nodes and end in nodes and type(depth) is int and depth >= 1:
            pending, visited = deque([(start, [])]), {start}
            while pending:
                node, path = pending.popleft()
                if node == end:
                    selected, hits = path, {end}
                    break
                if len(path) == depth:
                    continue
                for eid in adjacent[node]:
                    target = edges[eid]["target"]
                    if eid in eligible and target not in visited:
                        visited.add(target)
                        pending.append((target, path + [eid]))
        elif kind == "cross_paper_shared":
            hits = {n for n in bridges.keys() & reviewed if not spec.get("entity_type") or nodes[n].get("type") == spec["entity_type"]}
            selected = [k for k in sorted(eligible) if hits.intersection((edges[k]["source"], edges[k]["target"]))]
        elif kind == "conflicts":
            conflicts = [c for c in graph.get("conflicts", []) if (not start or start in c.get("nodes", []))
                         and (not spec.get("source_id") or spec["source_id"] in source_ids(c))]
            hits = {n for c in conflicts for n in c.get("nodes", []) if n in nodes}
            selected = list(dict.fromkeys(k for c in conflicts for k in c.get("edges", []) if k in eligible))
        else:
            valid = False
        links = [edges[k] for k in selected]
        hits.update(e[k] for e in links for k in ("source", "target"))
        records = [*links, *(nodes[n] for n in sorted(hits)), *conflicts]
        evidence = {json.dumps(r, sort_keys=True): r for row in records for r in row.get("evidence", [])}
        levels = {r.get("evidence_level") for r in records}
        level = "unverified_or_missing"
        if evidence and level not in levels and all(e.get("evidence") for e in links):
            level = "inference" if kind == "path" and len(links) > 1 or "inference" in levels else "observed_fact"
        status = "unanswerable" if not valid else "insufficient_evidence" if level == "unverified_or_missing" else "answered"
        return {"id": spec.get("id"), "question": spec.get("question"), "spec": spec, "executed": valid,
                "status": status, "evidence_level": level, "subgraph": {"nodes": sorted(hits), "edges": selected},
                "evidence": list(evidence.values()), "conflicts": conflicts}
    return {"backend": "networkx" if nx else "stdlib", "counts": {"nodes": len(nodes), "edges": len(edges)},
            "degree_centrality": centrality, "weak_components": sorted(map(sorted, components)),
            "cross_paper_bridges": bridges, "queries": [execute(spec) for spec in specs]}

def graphml(graph):
    root = ET.Element("graphml", xmlns="http://graphml.graphdrawing.org/xmlns")
    ET.SubElement(root, "key", {"id": "record", "for": "all", "attr.name": "record", "attr.type": "string"})
    target = ET.SubElement(root, "graph", edgedefault="directed")
    ids = {row["id"]: f"n{i}" for i, row in enumerate(graph.get("nodes", []), 1)}
    for group, element in (("nodes", "node"), ("edges", "edge")):
        for i, row in enumerate(graph.get(group, []), 1):
            attrs = {"id": ids[row["id"]]} if element == "node" else {
                "id": f"e{i}", "source": ids[row["source"]], "target": ids[row["target"]]}
            child = ET.SubElement(target, element, attrs)
            ET.SubElement(child, "data", key="record").text = json.dumps(row, ensure_ascii=False)
    return ET.tostring(root, encoding="unicode") + "\n"

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("case-json", "task-md", "work-dir", "index", "analyze-graph", "queries"):
        parser.add_argument("--" + flag, type=Path)
    parser.add_argument("--input", nargs="+", type=Path)
    parser.add_argument("--get", nargs=2, metavar=("SOURCE_ID", "PARAGRAPH_ID"))
    parser.add_argument("--stdlib", action="store_true", help="Force standard-library graph analysis")
    args = parser.parse_args()
    try:
        harbor = not any((args.case_json, args.input, args.index, args.analyze_graph))
        work = work_directory(args.work_dir or Path("/app/work" if harbor else "work"))
        if args.index is None:
            work.mkdir(parents=True, exist_ok=True)
        if args.analyze_graph:
            graph = read_json(args.analyze_graph)
            specs = read_json(args.queries) if args.queries else graph.get("query_specs", [])
            analysis = graph_analysis(graph, specs, args.stdlib)
            write(work / "knowledge_graph.graphml", graphml(graph))
            write(work / "graph_analysis.json", json_text(analysis))
            stdout = {k: analysis[k] for k in ("backend", "counts")}
        elif args.index:
            sources = {s["source_id"]: s for s in read_json(args.index)["sources"]}
            sid, pid = args.get
            stdout = {"source_id": sid, **sources[sid]["paragraphs"][pid]}
        else:
            args.case_json = Path("/input/case.json") if harbor else args.case_json
            index = index_corpus(args, work)
            stdout = {"status": index["status"], "sources": [s["source_id"] for s in index["sources"]],
                      "missing": index["missing"], "warnings": index["warnings"],
                      "file_errors": [f for f in index["files"] if "error" in f]}
        print(json_text(stdout), end="")
        return 0
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        print(json_text({"status": "error", "errors": [str(exc)]}), end="", file=sys.stderr)
        return 1

if __name__ == "__main__":
    sys.exit(main())
