#!/usr/bin/env python3
"""F04 source-bound chart workflow for Harbor and independent local runs."""

import argparse
from pathlib import Path
import sys

from documents import document_pages
from inputs import TABLE_FORMATS, artifact, json_bytes, read_json, read_table, sha, write_json
from workflow import (ERRORS, context, discover, edit_bundle, prepare, patch_external, reexport, run_case,
                      save_partial, verify_bundle)


DEFAULT_CASE = "/input/case.json"
DEFAULT_OUT = "/app/output"


def case_args(parser, harbor=True):
    parser.add_argument("--case", help="Case JSON" + (" (default /input/case.json)" if harbor else ""))
    parser.add_argument("--task", help="Task Markdown (defaults to task.md beside the case)")
    parser.add_argument("--spec", help="Explicit agent-authored chart spec JSON")


def output_arg(parser, name="--out"):
    parser.add_argument(name, default=DEFAULT_OUT, help="Artifact bundle directory (default /app/output)")


def export_args(parser):
    parser.add_argument("--dpi", type=int, help="PNG export DPI")
    parser.add_argument("--no-native", action="store_true", help="Use only stdlib export and inspection")


def make_parser():
    root = argparse.ArgumentParser(description=__doc__)
    commands = root.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="Run the complete case-backed workflow")
    render = commands.add_parser("render", help="Render a source-bound agent spec")
    for command in (run, render):
        case_args(command, harbor=command is run)
        output_arg(command)
        export_args(command)
    inspect = commands.add_parser("inspect", help="Inventory runtime inputs and the actual contract")
    case_args(inspect)
    locate = commands.add_parser("locate", help="Find verbatim evidence in documents and tables")
    case_args(locate)
    locate.add_argument("--query", required=True)
    locate.add_argument("--file")
    locate.add_argument("--sheet")
    locate.add_argument("--limit", type=int, default=8)
    extract = commands.add_parser("extract", help="Read exact source cells or query a finished binding map")
    case_args(extract)
    extract.add_argument("--out", help="Existing bundle when querying bindings")
    extract.add_argument("--file", help="Read a standalone CSV, TSV, XLSX or JSON table")
    extract.add_argument("--sheet", help="Named XLSX worksheet")
    extract.add_argument("--row-key", help="Record array key for an object-wrapped JSON table")
    extract.add_argument("--source-id")
    extract.add_argument("--row-index", type=int)
    extract.add_argument("--column")
    extract.add_argument("--element-id")
    extract.add_argument("--limit", type=int, default=20, help="Maximum source rows per table without a row filter")
    plan = commands.add_parser("plan", help="Check whether a spec can render from the available source tables")
    case_args(plan)
    plan.add_argument("--save", help="Optional path to write a validated chart spec")
    patch = commands.add_parser("patch-svg", help="Edit a static external SVG by element id")
    for flag in ("--svg", "--patch", "--out"):
        patch.add_argument(flag, required=True)
    patch.add_argument("--case")
    patch.add_argument("--task")
    export_args(patch)
    patch.set_defaults(dpi=300)
    edit = commands.add_parser("edit", help="Apply a tracked local patch and verify the revised export")
    output_arg(edit, "--base")
    output_arg(edit)
    edit.add_argument("--patch", required=True)
    export_args(edit)
    export = commands.add_parser("export", help="Re-export a verified existing editable chart")
    output_arg(export)
    export_args(export)
    verify = commands.add_parser("verify", help="Re-read final output, source snapshots and SVG geometry")
    output_arg(verify)
    verify.add_argument("--case", help="Check the original case as well as its saved snapshot")
    return root


def set_default_case(args):
    if not args.case:
        if Path(DEFAULT_CASE).is_file():
            args.case = DEFAULT_CASE
        elif not args.spec:
            args.case = "case.json" if Path("case.json").is_file() else DEFAULT_CASE


def inventory(args):
    set_default_case(args)
    case, spec, origin, case_id, documents = context(args.case, args.spec, args.task)
    files = discover(args.case) if args.case else []
    answer = {"case_id": case_id, "output_contract": case.get("output_contract"), "input_files": files,
              "documents": [{"source_id": sid, "file": file, "role": role, "bytes": len(raw), "sha256": sha(raw)}
                            for sid, file, raw, role in documents],
              "starter_svgs": [item["path"] for item in files if item["extension"] == ".svg"],
              "spec_available": spec is not None}
    if spec is not None:
        spec, tables, inputs = prepare(case, spec, origin, args.case, case_id, documents)
        answer.update(style=spec["style"], panel_ids=[panel["panel_id"] for panel in spec["panels"]],
                      tables=[{"source_id": sid, "file": table["file"], "columns": table["columns"],
                               "data_rows": len(table["rows"]), "sha256": sha(inputs[sid][0]),
                               **({"sheet": table["sheet"]} if "sheet" in table else {})}
                              for sid, table in tables.items()])
    return answer


def evidence_rows(path, sheet, row_key):
    raw, suffix = path.read_bytes(), path.suffix.lower()
    if suffix in TABLE_FORMATS:
        try:
            table = read_table(raw, str(path), suffix, row_key, sheet)
        except ValueError:
            if suffix != ".json":
                raise
        else:
            for column in table["columns"]:
                yield f"header, col {column}", column
            for i, row in enumerate(table["rows"], 1):
                for column, value in row.items():
                    yield f"row {i}, col {column}", value
            return
    for page, content in enumerate(document_pages(raw, path), 1):
        prefix = f"p. {page}, " if suffix == ".pdf" else ""
        for i, line in enumerate(content.splitlines(), 1):
            yield f"{prefix}line {i}", line


def locate(args):
    set_default_case(args)
    if not args.query.strip() or args.limit < 1:
        raise ValueError("Supply a keyword and positive limit")
    case, spec, origin, case_id, docs = context(args.case, args.spec, args.task)
    root = Path(args.case).resolve().parent if args.case else origin.parent
    declared = {Path(name): {"source_id": sid} for sid, name, _, _ in docs}
    sources = (spec or {}).get("sources", case.get("sources", []))
    if isinstance(sources, dict):
        sources = [dict(v, source_id=k) if isinstance(v, dict) else {"file": v, "source_id": k}
                   for k, v in sources.items()]
    for item in [*sources, *(spec or case).get("documents", [])]:
        if isinstance(item, dict) and item.get("file", item.get("path")):
            name = item.get("file", item.get("path"))
            path = origin.parent / name
            declared[(path if path.is_file() else root / name).resolve()] = item
    paths = [root / item["path"] for item in discover(args.case or origin) if item["extension"] != ".svg"]
    paths.sort(key=lambda path: path == Path(args.case or origin).resolve())
    if args.file:
        target = Path(args.file)
        if not target.is_absolute() and not (root / target).exists():
            target = target.resolve()
        paths = [(root / target).resolve()]
    hits, warnings = [], []
    for path in paths:
        if not path.resolve().is_relative_to(root) or path.suffix.lower() not in TABLE_FORMATS | {".pdf", ".md", ".txt"}:
            raise ValueError("Expected a supported evidence file in the case directory")
        meta = declared.get(path, {})
        name = path.relative_to(root).as_posix()
        try:
            for locator, excerpt in evidence_rows(path, args.sheet or meta.get("sheet"), meta.get("row_key")):
                if args.query.casefold() in excerpt.casefold():
                    hits.append({"source_id": meta.get("source_id", path.stem), "file": name,
                                 "locator": locator, "excerpt": excerpt})
                    if len(hits) == args.limit:
                        break
        except ERRORS as exc:
            if args.file:
                raise
            warnings.append({"file": name, "error": str(exc)})
        if len(hits) == args.limit:
            break
    return {"case_id": case_id, "hits": hits, "warnings": warnings}


def extract(args):
    if args.limit < 1 or (args.row_index is not None and args.row_index < 1):
        raise ValueError("limit and row_index must be positive integers")
    if args.out:
        data = read_json(artifact(args.out, "data_binding_map.json"))
        if args.element_id:
            match = next((entry for entry in data["elements"] if entry["element_id"] == args.element_id), None)
            if match is None:
                raise ValueError(f"Unknown element_id {args.element_id}")
            return match
        if not args.source_id:
            raise ValueError("Binding lookup requires --element-id or --source-id")
        cells = data["by_source"].get(args.source_id, {})
        if args.row_index is not None:
            cells = cells.get(str(args.row_index), {})
        if args.column:
            if args.row_index is None:
                raise ValueError("Column lookup requires --row-index")
            cells = cells.get(args.column, [])
        return {"source_id": args.source_id, "row_index": args.row_index, "column": args.column,
                "matches": cells}
    if args.file:
        path = Path(args.file)
        case_id = None
        source_id = args.source_id or path.stem
        tables = {source_id: read_table(path.read_bytes(), args.file, path.suffix.lower(), args.row_key, args.sheet)}
    else:
        set_default_case(args)
        case, spec, origin, case_id, documents = context(args.case, args.spec, args.task)
        if spec is None:
            raise ValueError("No table declarations found. Supply --file or --spec with actual source files.")
        _, tables, _ = prepare(case, spec, origin, args.case, case_id, documents)
    selected = {args.source_id: tables[args.source_id]} if args.source_id else tables
    answer = []
    for sid, table in selected.items():
        rows = table["rows"]
        if args.column and args.column not in table["columns"]:
            raise ValueError(f"Unknown column {args.column!r} in {sid}")
        if args.row_index and args.row_index > len(rows):
            raise ValueError(f"Row {args.row_index} exceeds the length of {sid}")
        indices = [args.row_index] if args.row_index else range(1, min(args.limit, len(rows)) + 1)
        values = [{"row_index": index, "cells": {args.column: rows[index - 1].get(args.column)}
                   if args.column else rows[index - 1]} for index in indices]
        answer.append({"source_id": sid, "file": table["file"], "columns": table["columns"],
                       "total_rows": len(rows), "rows": values,
                       **({"sheet": table["sheet"]} if "sheet" in table else {})})
    return {"case_id": case_id, "tables": answer}


def plan(args):
    import chart

    set_default_case(args)
    case, spec, origin, case_id, documents = context(args.case, args.spec, args.task)
    if spec is None:
        return {"case_id": case_id, "status": "needs_spec", "input_files": discover(args.case),
                "output_contract": case.get("output_contract")}
    spec, tables, _ = prepare(case, spec, origin, args.case, case_id, documents)
    data = chart.render(spec, tables)
    if args.save:
        saved = Path(args.save).resolve()
        saved.parent.mkdir(parents=True, exist_ok=True)
        # The plan remains usable even when saved to a different working directory.
        from inputs import resolve_input
        fallback = Path(args.case).resolve().parent if args.case else None
        normalized = []
        source_items = spec["sources"]
        if isinstance(source_items, dict):
            source_items = [dict(value, source_id=key) if isinstance(value, dict)
                            else {"source_id": key, "file": value} for key, value in source_items.items()]
        for entry in source_items:
            name = entry.get("file", entry.get("path"))
            normalized.append({**entry, "file": str(resolve_input(name, origin.parent, fallback))})
        spec["sources"] = normalized
        for document in spec.get("documents", []):
            document["file"] = str(resolve_input(document["file"], origin.parent, fallback))
        write_json(saved, spec)
    return {"case_id": case_id, "status": "partial" if data["uncertainty"] else "ready",
            "style": spec["style"], "panels": data["panels"], "expected_elements": len(data["bindings"]),
            "uncertainty": data["uncertainty"], "saved_spec": args.save}


def main(argv=None):
    args = make_parser().parse_args(argv)
    try:
        if args.command in ("run", "render"):
            set_default_case(args)
            if args.command == "render" and not args.spec:
                raise ValueError("render requires --spec")
            result, answer = run_case(args)
        elif args.command == "patch-svg":
            result, answer = patch_external(args)
        elif args.command == "edit":
            result, answer = edit_bundle(args)
        elif args.command == "export":
            result, answer = reexport(args)
        elif args.command == "verify":
            result = None
            answer = verify_bundle(args.out, expected_case=read_json(args.case) if args.case else None)
        else:
            result = None
            answer = {"inspect": inventory, "locate": locate, "extract": extract, "plan": plan}[args.command](args)
        if result and not answer.get("errors"):
            answer = {**answer, "case_id": result["case_id"], "result_status": result["status"],
                      "result": str(Path(args.out) / "result.json")}
        sys.stdout.write(json_bytes(answer).decode("utf-8"))
        return 1 if answer.get("errors") else 0
    except ERRORS as exc:
        if args.command in ("run", "render"):
            try:
                case = read_json(args.case) if args.case and Path(args.case).is_file() else {}
                if isinstance(case, dict):
                    save_partial(args.out, case.get("case_id", "unresolved"), case, [], str(exc))
            except ERRORS:
                pass
        sys.stderr.write(f"F04: {exc}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main())
