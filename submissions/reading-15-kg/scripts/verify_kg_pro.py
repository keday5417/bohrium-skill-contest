#!/usr/bin/env python3
"""Verify result integrity and surface scientific and graph QA warnings."""

import argparse
from pathlib import Path
import re
import sys
from urllib.parse import unquote, urlsplit

from kg_workbench_pro import flat, json_text, read_json, work_directory, write

RUNTIME = {"status", "sources", "uncertainty", "change_records"}
TYPES = {"object": (dict,), "array": (list,), "string": (str,), "integer": (int,),
         "number": (int, float), "boolean": (bool,), "null": (type(None),)}
WRAPPERS = {"fields", "direct_fields", "required_fields", "required_keys", "output_fields",
            "schema", "json_schema", "result_schema"}
ARTIFACTS = {"artifacts", "files", "output_files", "output_artifacts", "deliverables", "outputs"}
FILE_KEYS = {"file", "path", "filename", "file_path", "relative_path", "output_path", "uri"}
METADATA = ARTIFACTS | {"format", "notes", "instructions", "constraints", "description", "title",
                        "default", "examples", "filename", "file", "output_path", "result_path"}
SCHEMA = set("type const enum required properties items allOf minItems additionalProperties anyOf oneOf "
             "not if then else pattern patternProperties minLength maxLength minProperties maxProperties "
             "minimum maximum maxItems uniqueItems contains prefixItems dependentRequired nullable".split())
PAGES = {"page", "physical_page", "page_number", "pdf_page", "pdf_page_number", "page_start", "page_end"}
GROUPS = ("nodes", "edges", "merge_decisions", "non_merge_decisions", "conflicts", "queries")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
EXTRACTION_MARK = re.compile(r"[\uE000-\uF8FF\U000F0000-\U000FFFFD\U00100000-\U0010FFFD]|\(cid:\s*\d+\)", re.I)
ARTIFACT_KEY = re.compile(r"(?:graph|kg|knowledge_graph|graphml|analysis|report|artifact|preview|result)_(?:path|file)$")
FILE_VALUE = re.compile(r"(?:[/\\]|^)[^/\\]+\.[A-Za-z0-9]{1,10}(?:[?#].*)?$")


def members(value, kind):
    return value if isinstance(value, kind) else kind()


def same(left, right):
    if type(left) is not type(right):
        return type(left) in (int, float) and type(right) in (int, float) and left == right
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(same(left[k], right[k]) for k in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(same(x, y) for x, y in zip(left, right))
    return left == right


def contract(value, spec, errors, warnings, path="$", depth=0, direct=False):
    """Apply explicit outer schema rules and report nested quality diagnostics."""
    shape = errors if depth <= 1 else warnings
    if isinstance(spec, list):
        for rule in spec:
            if isinstance(rule, str):
                contract(value, {"required": [rule]}, errors, warnings, path, depth)
            elif isinstance(rule, dict):
                name = next((rule.get(k) for k in ("name", "field", "key") if isinstance(rule.get(k), str)), None)
                schema = rule.get("schema", {k: v for k, v in rule.items() if k not in {"name", "field", "key"}})
                contract(value, {name: schema} if name else rule, errors, warnings, path, depth)
        return
    if isinstance(spec, str) and spec in TYPES:
        spec = {"type": spec}
    if not isinstance(spec, dict):
        return
    if direct:
        required = [k for k, v in spec.items() if v is not False and members(v, dict).get("required") is not False]
        spec = {"properties": spec, "required": required}
    if "type" in spec:
        kinds = spec["type"] if isinstance(spec["type"], list) else [spec["type"]]
        supported = [TYPES[k] for k in kinds if isinstance(k, str) and k in TYPES]
        if supported and not any(type(value) in allowed for allowed in supported):
            shape.append(f"{path}: expected type {kinds}")
    if "const" in spec and not same(value, spec["const"]):
        shape.append(f"{path}: differs from explicit const")
    if isinstance(spec.get("enum"), list) and not any(same(value, item) for item in spec["enum"]):
        shape.append(f"{path}: outside explicit enum")
    minimum = spec.get("minItems")
    if type(minimum) is int and (not isinstance(value, list) or len(value) < minimum):
        warnings.append(f"{path}: does not satisfy minItems {minimum}")
    for clause in members(spec.get("allOf"), list):
        contract(value, clause, errors, warnings, path, depth)
    if isinstance(value, list) and "items" in spec:
        for i, item in enumerate(value):
            contract(item, spec["items"], errors, warnings, f"{path}[{i}]", depth + 1)
    if not isinstance(value, dict):
        return
    required = {k for k in members(spec.get("required"), list) if isinstance(k, str)}
    fields = dict(members(spec.get("properties"), dict))
    for name, rule in spec.items():
        if name in WRAPPERS:
            contract(value, rule, errors, warnings, path, depth, direct=name in {"fields", "direct_fields", "output_fields"})
        elif name not in SCHEMA and not name.startswith("$"):
            if name not in METADATA or isinstance(rule, dict) and rule.keys() & {"type", "const", "properties", "items", "enum"}:
                fields.setdefault(name, rule)
                if rule is not False and members(rule, dict).get("required") is not False:
                    required.add(name)
    for key in sorted(required - value.keys()):
        (errors if depth == 0 else warnings).append(f"{path}.{key}: missing contract field")
    for name, rule in fields.items():
        if name in value:
            contract(value[name], rule, errors, warnings, f"{path}.{name}", depth + 1)


def artifact_paths(value, declaration=False, explicit=False):
    """Accept artifact lists, named maps and records with explicit file attributes."""
    if isinstance(value, dict):
        for key, child in value.items():
            if key in ARTIFACTS:
                yield from artifact_paths(child, True)
            elif ARTIFACT_KEY.fullmatch(key) or declaration and key in FILE_KEYS:
                yield from artifact_paths(child, True, True)
            elif declaration and key not in METADATA | {"name", "label", "kind", "type", "status", "mime_type", "sha256"}:
                yield from artifact_paths(child, True)
    elif isinstance(value, list):
        for child in value:
            yield from artifact_paths(child, declaration, isinstance(child, str))
    elif isinstance(value, str) and declaration and (explicit or FILE_VALUE.search(value)):
        yield value


def closed_fences(text):
    fence = None
    for line in text.splitlines():
        match = FENCE.match(line)
        if match:
            marks, suffix = match.groups()
            if fence is None and (marks.startswith("~") or "`" not in suffix):
                fence = marks
            elif fence and marks.startswith(fence) and not suffix.strip():
                fence = None
    return fence is None


def inspect(value, where, errors, warnings):
    if isinstance(value, str):
        if "\ufffd" in value or "\x00" in value:
            errors.append(f"{where}: replacement or null character")
        if EXTRACTION_MARK.search(value):
            warnings.append(f"{where}: PDF extraction marker or private-use character")
        if not closed_fences(value):
            errors.append(f"{where}: unclosed code fence")
    elif isinstance(value, list):
        for i, item in enumerate(value):
            inspect(item, f"{where}[{i}]", errors, warnings)
    elif isinstance(value, dict):
        for key, item in value.items():
            if "\ufffd" in key or "\x00" in key:
                errors.append(f"{where}: replacement or null character in key")
            inspect(item, f"{where}.{key}", errors, warnings)


def walk_evidence(rows, index, warnings):
    def refs(value):
        if isinstance(value, dict):
            if "paragraph_id" in value or "quote" in value and "source_id" in value:
                yield value
            for child in value.values():
                yield from refs(child)
        elif isinstance(value, list):
            for child in value:
                yield from refs(child)

    sources = {s["source_id"]: s["paragraphs"] for s in index.get("sources", [])
               if isinstance(s, dict) and isinstance(s.get("source_id"), str)}
    for ref in refs(rows):
        sid, pid, quote = (ref.get(k) for k in ("source_id", "paragraph_id", "quote"))
        label = f"{sid}/{pid}"
        if not all(isinstance(k, str) and flat(k) for k in (sid, pid, quote)):
            warnings.append(f"{label}: incomplete evidence anchor or quote")
            continue
        if not sources:
            continue
        paragraph = sources.get(sid, {}).get(pid)
        if not paragraph:
            warnings.append(f"{label}: unknown source/paragraph pair")
            continue
        locs = [{**loc, "text": paragraph["text"]} for loc in paragraph["locations"]] + paragraph.get("variants", [])
        if index.get("revised_jats") and not any(loc.get("anchor_type") == "jats" for loc in locs):
            warnings.append(f"{label}: no supplied JATS paragraph anchor")
        if "path" in ref:
            locs = [loc for loc in locs if ref["path"] in (loc["path"], Path(loc["path"]).name)]
        if not any(flat(quote) in flat(loc["text"]) for loc in locs):
            warnings.append(f"{label}: quote differs from the indexed paragraph or selected variant")
        for key in PAGES & ref.keys():
            page = ref[key]
            if type(page) is not int or not any(loc.get("page") == page and loc.get("anchor_type") == "pdf_page" for loc in locs):
                warnings.append(f"{label}: {key}={page!r} has no matching physical PDF page")


def graph_qa(graph, index, warnings):
    def rows(key):
        return [r for r in members(graph.get(key), list) if isinstance(r, dict)]

    nodes, edges = rows("nodes"), rows("edges")
    ids = {n["id"] for n in nodes if isinstance(n.get("id"), str)}
    covered = set()
    for row in nodes + edges:
        if not row.get("evidence"):
            warnings.append(f"{row.get('id')}: graph record has no evidence")
        for ref in members(row.get("evidence"), list):
            if isinstance(ref, dict) and isinstance(ref.get("source_id"), str):
                covered.add(ref["source_id"])
    if any(not isinstance(e.get(k), str) or e[k] not in ids for e in edges for k in ("source", "target")):
        warnings.append("Graph edge references unknown node")
    if len(ids) != len(nodes):
        warnings.append("Graph nodes have a missing or duplicate ID")
    if len({r["id"] for r in rows("queries") if r.get("executed") is True and isinstance(r.get("id"), str)}) < 3:
        warnings.append("Fewer than three distinct executed queries")
    expected = {s["source_id"] for s in index.get("sources", []) if s.get("paragraphs")}
    if expected - covered:
        warnings.append(f"Missing graph evidence coverage for {sorted(expected - covered)}")
    if (index.get("revised_jats") or len(covered) > 1) and not rows("non_merge_decisions"):
        warnings.append("No documented cross-paper non-merge decision")
    if "conflicts" not in graph:
        warnings.append("Conflict review missing; use an empty array after reviewing comparable claims")
    walk_evidence({k: graph[k] for k in GROUPS if k in graph}, index, warnings)


def verify(args, errors, warnings):
    result_path = args.result or args.output_dir / "result.json"
    case = read_json(args.case_json) if args.case_json else None
    result = read_json(result_path)
    if not isinstance(result, dict) or (args.case_json and not isinstance(case, dict)):
        raise ValueError("Result and case must be JSON objects")
    for source, name in ((result, "result"), (case, "case")):
        if source is None:
            continue
        cid = source.get("case_id")
        if not (type(cid) is int or isinstance(cid, str) and cid.strip()):
            errors.append(f"{name}: missing or invalid case_id")
    if case is not None and (type(case.get("case_id")) is not type(result.get("case_id"))
                             or case.get("case_id") != result.get("case_id")):
        errors.append("result.case_id differs from case.case_id")
    if case is not None and not isinstance(case.get("output_contract", {}), (dict, list)):
        errors.append("case.output_contract must be an object or field list")
    if case is not None:
        inspect(case, "case.json", errors, warnings)
    for key in sorted(RUNTIME - result.keys()):
        errors.append(f"result.{key}: missing runtime field")
    if "status" in result and (not isinstance(result["status"], str) or not result["status"].strip()):
        errors.append("result.status: expected a nonempty status string")
    contract(result, case.get("output_contract", {}) if case is not None else {}, errors, warnings)
    inspect(result, "result.json", errors, warnings)
    index_path = args.index or args.work_dir / "corpus_index.json"
    index = read_json(index_path) if args.index or index_path.is_file() else {}
    if not isinstance(index, dict):
        raise ValueError("Corpus index must be a JSON object")
    if not index:
        warnings.append("Corpus index unavailable; paragraph and quote alignment was not checked")
    elif index.get("case_id") is not None and not same(index["case_id"], result.get("case_id")):
        warnings.append("Corpus index belongs to a different case; paragraph and quote alignment was not checked")
        index = {}
    artifacts = {args.graph.resolve()} if args.graph else set()
    spec = members((case or {}).get("output_contract"), dict)
    declared = set(artifact_paths(result)) | set(artifact_paths(spec))
    declared.update(v for k, v in spec.items() if k in FILE_KEYS | {"result_path"} and isinstance(v, str) and FILE_VALUE.search(v))
    for raw in declared:
        uri = urlsplit(raw)
        if uri.scheme not in ("", "file") or uri.scheme == "file" and uri.netloc not in ("", "localhost"):
            warnings.append(f"Artifact cannot be checked locally: {raw}")
            continue
        path = Path(unquote(uri.path))
        artifacts.add(((args.output_dir if args.output_dir else result_path.parent) / path).resolve())
    graphs = [result]
    for path in sorted(artifacts - {result_path.resolve()}):
        if not path.is_file():
            errors.append(f"Declared artifact missing: {path}")
        elif path.suffix.lower() == ".json":
            payload = read_json(path)
            inspect(payload, path.name, errors, warnings)
            if isinstance(payload, dict) and ("nodes" in payload or "edges" in payload or args.graph and path == args.graph.resolve()):
                graphs.append(payload)
        elif path.suffix.lower() in {".md", ".txt", ".xml", ".graphml", ".csv", ".tsv", ".ttl", ".svg"}:
            inspect(path.read_text(encoding="utf-8-sig"), path.name, errors, warnings)
    graph = {key: value for item in graphs for key, value in item.items()}
    graph_qa(graph, index, warnings)
    if len(graphs) > 1:
        walk_evidence({k: result[k] for k in GROUPS if k in result}, index, warnings)
    if not any(p.suffix.lower() == ".graphml" and p.is_file() for p in artifacts):
        warnings.append("GraphML export not declared")
    return result.get("status")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("case-json", "result", "graph", "index", "work-dir", "output-dir"):
        parser.add_argument("--" + flag, type=Path)
    args = parser.parse_args()
    harbor = not (args.case_json or args.result or args.output_dir)
    if harbor:
        args.case_json = Path("/input/case.json")
    args.work_dir = args.work_dir or Path("/app/work" if harbor else "work")
    args.output_dir = args.output_dir or (args.result.parent if args.result else Path("/app/output"))
    errors, warnings, result_status = [], [], None
    try:
        args.work_dir = work_directory(args.work_dir)
        result_status = verify(args, errors, warnings)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        errors.append(str(exc))
    report = {"status": "error" if errors else "success", "result_status": result_status,
              "errors": list(dict.fromkeys(errors)), "warnings": list(dict.fromkeys(warnings))}
    try:
        work = work_directory(args.work_dir)
        target = work / "verify_report.json"
        protected = [args.result or args.output_dir / "result.json", args.case_json, args.graph, args.index]
        if any(p and p.resolve() == target for p in protected):
            raise ValueError("Report path aliases an explicit input")
        work.mkdir(parents=True, exist_ok=True)
        write(target, json_text(report))
    except (OSError, ValueError) as exc:
        report["status"] = "error"
        report["errors"].append(str(exc))
    print(json_text(report), end="")
    return int(report["status"] == "error")


if __name__ == "__main__":
    sys.exit(main())
