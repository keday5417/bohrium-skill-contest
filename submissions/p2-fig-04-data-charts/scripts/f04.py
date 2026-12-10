#!/usr/bin/env python3
"""F04 source-bound chart workflow for Harbor and independent local runs."""

import argparse
from pathlib import Path
import sys

from inputs import artifact, json_bytes, read_json, read_table, sha, write_json
from workflow import (ERRORS, context, discover, edit_bundle, prepare, reexport, run_case,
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
    extract = commands.add_parser("extract", help="Read exact source cells or query a finished binding map")
    case_args(extract)
    extract.add_argument("--out", help="Existing bundle when querying bindings")
    extract.add_argument("--file", help="Read a standalone CSV, TSV, or JSON table")
    extract.add_argument("--row-key", help="Record array key for an object-wrapped JSON table")
    extract.add_argument("--source-id")
    extract.add_argument("--row-index", type=int)
    extract.add_argument("--column")
    extract.add_argument("--element-id")
    extract.add_argument("--limit", type=int, default=20, help="Maximum source rows per table without a row filter")
    plan = commands.add_parser("plan", help="Check whether a spec can render from the available source tables")
    case_args(plan)
    plan.add_argument("--save", help="Optional path to write a validated chart spec")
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
              "spec_available": spec is not None}
    if spec is not None:
        spec, tables, inputs = prepare(case, spec, origin, args.case, case_id, documents)
        answer.update(style=spec["style"], panel_ids=[panel["panel_id"] for panel in spec["panels"]],
                      tables=[{"source_id": sid, "file": table["file"], "columns": table["columns"],
                               "data_rows": len(table["rows"]), "sha256": sha(inputs[sid][0])}
                              for sid, table in tables.items()])
    return answer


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
        tables = {source_id: read_table(path.read_bytes(), args.file, path.suffix.lower(), args.row_key)}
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
                       "total_rows": len(rows), "rows": values})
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
        elif args.command == "edit":
            result, answer = edit_bundle(args)
        elif args.command == "export":
            result, answer = reexport(args)
        elif args.command == "verify":
            result = None
            answer = verify_bundle(args.out, expected_case=read_json(args.case) if args.case else None)
        else:
            result = None
            answer = {"inspect": inventory, "extract": extract, "plan": plan}[args.command](args)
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
