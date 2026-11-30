#!/usr/bin/env python3
"""Build and independently recheck source-bound Nanopublication artifacts."""
from __future__ import annotations

import argparse
import html
from pathlib import Path
import sys

sys.dont_write_bytecode = True

from nanopub_contract import (INDEX_BINDING, RUNTIME_FIELDS, STATUSES, allowed_properties, atomic_write, contract_problems,
                              declared_artifact_keys, directory_locks, file_fingerprint, issue, json_equal,
                              normalize_contract, project_contract, read_json)
from nanopub_markdown import markup_problems
from nanopub_trig import add_ids, check_trig, serialize
from nanopub_validation import ClaimReview, character_problems, semantic_review, text
from prepare_nanopub import public_sources

ARTIFACTS = {
    "nanopublications_json": "nanopublications.json",
    "nanopublications_trig": "nanopublications.trig",
    "nanopub_report_md": "nanopub_report.md",
    "nanopub_audit_json": "nanopub_audit.json",
}
RESERVED = RUNTIME_FIELDS | set(ARTIFACTS) | {
    "artifacts", "nanopublications", "assertions", "claims", "records", "evidence", "conflicts", "source_index_sha256",
}


def safe_error(exc):
    return str(exc).replace("\ufffd", "[undecodable]")[:1400]


def add_char_errors(errors, value, file):
    errors.extend({**problem, "file": file} for problem in character_problems(value))


def load_index(path, case_override, task_override):
    index = read_json(path)
    if not isinstance(index, dict) or index.get("schema_version") != 1:
        raise ValueError("Expected Nanopublication source index version 1")
    current_index = file_fingerprint(path)
    input_problems = []
    add_char_errors(input_problems, index, "source_index.json")
    inputs = [(name, entry, True) for name, entry in index["inputs"].items()]
    inputs.extend((source["source_id"], source, False) for source in index["sources"])
    for name, override in (("case", case_override), ("task", task_override)):
        if override and name not in index["inputs"]:
            input_problems.append(issue("INPUT_NOT_INDEXED", f"{name} is not part of the index"))
    for name, entry, control in inputs:
        override = (case_override if name == "case" else task_override) if control else None
        input_path = override or Path(entry["path"])
        try:
            actual = file_fingerprint(input_path)
            if any(actual[key] != entry[key] for key in ("sha256", "bytes")):
                input_problems.append(issue("INPUT_CHANGED", "Original differs from the indexed file", input=name))
                continue
            if control and name == "case":
                case = read_json(input_path)
                if not json_equal(case.get("case_id"), index["case_id"]) or not json_equal(
                        case.get("output_contract", {}), index["output_contract"]):
                    input_problems.append(issue("CASE_CONTRACT_CHANGED", "Index differs from original case.json"))
        except (OSError, ValueError, AttributeError) as exc:
            input_problems.append(issue("INPUT_UNAVAILABLE", safe_error(exc), input=name))
    return index, current_index["sha256"], input_problems


def extension_fields(index, draft, errors):
    spec = index["output_contract"]
    root, _ = normalize_contract(spec)
    permitted = allowed_properties(root)
    editable = root.fields.keys() - RESERVED
    if permitted is not None:
        editable &= permitted
    explicit = {}
    for section in ("contract_fields", "result_fields"):
        supplied = draft.get(section, {})
        if not isinstance(supplied, dict):
            errors.append(issue("RESULT_FIELDS_INVALID", f"{section} must be an object", path=section))
            continue
        for key in explicit.keys() & supplied.keys():
            if not json_equal(explicit[key], supplied[key]):
                errors.append(issue("RESULT_FIELD_CONFLICT", "Field has different values in the two draft maps",
                                    path=key))
        explicit.update(supplied)
    for key in explicit.keys() - editable:
        errors.append(issue("RESULT_FIELD_NOT_EDITABLE", "Field must be declared by the contract and unreserved",
                            path=f"result_fields.{key}"))
    bindings = draft.get("artifacts", {})
    if not isinstance(bindings, dict):
        errors.append(issue("ARTIFACT_MAP_INVALID", "artifacts must be an object"))
        bindings = {}
    keys = bindings.keys() - ARTIFACTS.keys()
    allowed = declared_artifact_keys(spec, keys)
    for name in sorted(keys - allowed):
        errors.append(issue("ARTIFACT_NOT_DECLARED", "Additional artifact key is not declared", path=name))
    for name in sorted(bindings.keys() & ARTIFACTS.keys()):
        if bindings[name] != ARTIFACTS[name]:
            errors.append(issue("ARTIFACT_PATH_MISMATCH", "Canonical artifact name cannot be replaced", path=name))
    extra = {name: bindings[name] for name in allowed}
    return explicit, extra


TEXT_SUFFIXES = {".md", ".markdown", ".txt", ".json", ".trig", ".ttl", ".nt", ".nq", ".csv", ".tsv",
                 ".yaml", ".yml", ".xml", ".svg", ".html", ".rst", ".log", ".jsonl"}


def artifact_path(value, output, work):
    reference = value.get("path") if isinstance(value, dict) else value
    if not text(reference) or "\x00" in reference:
        return None, "ARTIFACT_PATH_INVALID"
    given = Path(reference)
    if ".." in given.parts:
        return None, "ARTIFACT_PATH_OUTSIDE"
    roots = (output, work) if work is not None and work != output else (output,)
    candidates = (given,) if given.is_absolute() else tuple(root / given for root in roots)
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except (OSError, RuntimeError):
            return None, "ARTIFACT_PATH_INVALID"
        if not any(root in resolved.parents for root in roots):
            return None, "ARTIFACT_PATH_OUTSIDE"
        if resolved.is_file():
            return resolved, None
    return None, "ARTIFACT_NOT_FOUND"


def inspect_extensions(extra, output, work, available, errors):
    for name, value in extra.items():
        path, problem = artifact_path(value, output, work)
        if problem:
            errors.append(issue(problem, "Artifact must name an existing file beneath the output or work directory",
                                path=f"artifacts.{name}"))
            continue
        suffix = path.suffix.lower()
        try:
            if suffix == ".json":
                content = read_json(path)
            elif suffix in TEXT_SUFFIXES:
                content = path.read_text(encoding="utf-8")
            else:
                with path.open("rb") as stream:
                    prefix = stream.read(4096)
                if prefix.startswith((b"%PDF-", b"\x89PNG\r\n\x1a\n")) or b"\x00" in prefix:
                    continue
                try:
                    content = path.read_text(encoding="utf-8")
                except UnicodeError:
                    continue
        except (OSError, ValueError) as exc:
            errors.append(issue("ARTIFACT_UNREADABLE", safe_error(exc), path=f"artifacts.{name}"))
            continue
        add_char_errors(errors, content, path.name)
        if suffix in {".md", ".markdown"}:
            errors.extend(markup_problems(content, path.parent, available))


def atom_render(value):
    return html.escape(" ".join(str(value).split()), quote=False).translate(
        str.maketrans({"[": "&#91;", "]": "&#93;", "`": "&#96;", "*": "&#42;", "_": "&#95;"}))


def render_report(export):
    claims = export["assertions"]
    lines = ["# Nanopublication review", "",
             f"Case **{atom_render(export['case_id'])}** · Status **{export['status']}** · {len(claims)} assertions",
             "", "[Structured JSON](nanopublications.json) · [RDF/TriG](nanopublications.trig) · "
                 "[Audit](nanopub_audit.json)", ""]
    for row in claims:
        lines.extend([f"## {row['id']}", "", atom_render(row["statement"]), "",
                      f"- Confidence **{row['confidence']}** — {atom_render(row['confidence_basis'])}"])
        for item in row["evidence"]:
            page = f" · physical page {item['page']}" if item["page"] is not None else ""
            lines.append(f"- {item['evidence_type']} · {item['attribution']} · "
                         f"`{atom_render(item['source_id'])}` · `{atom_render(item['locator'])}`{page}")
            lines.extend(("", f"> {atom_render(item['evidence_quote'])}", ""))
            for key in ("citation", "inference_basis", "context_basis", "visual_review"):
                if text(item.get(key)):
                    lines.append(f"  - {key} — {atom_render(item[key])}")
        lines.append("")
    if export["conflicts"]:
        lines.extend(("## Conflicts", ""))
        for item in export["conflicts"]:
            ids = ", ".join(item["assertion_ids"])
            lines.append(f"- {ids} — {atom_render(item['basis'])}")
        lines.append("")
    if export["uncertainty"]:
        lines.extend(("## Uncertainty", ""))
        lines.extend(f"- {atom_render(item.get('detail', item) if isinstance(item, dict) else item)}"
                     for item in export["uncertainty"])
        lines.append("")
    if export["report_notes"]:
        lines.extend(("## Review notes", "", export["report_notes"], ""))
    return "\n".join(lines).rstrip() + "\n"


def result_for(index, export, extensions, artifacts):
    claims = export["assertions"]
    result = {
        "case_id": index["case_id"], "status": export["status"], "sources": public_sources(index),
        "uncertainty": export["uncertainty"], "change_records": export["change_records"],
        "source_index_sha256": export["source_index_sha256"], "nanopublications": claims,
        "conflicts": export["conflicts"], "artifacts": artifacts,
    }
    spec = index["output_contract"]
    node = normalize_contract(spec)[0].fields.get("artifacts")
    available = {**extensions, **result, "assertions": claims, "claims": claims, "records": claims,
                 **artifacts, "evidence": [item for row in claims for item in row["evidence"]]}
    if node:
        if any(rule.get("type") in ("array", ["array"]) for rule in node.constraints):
            available["artifacts"] = list(artifacts.values())
        else:
            retained = allowed_properties(node)
            if retained is not None:
                available["artifacts"] = {key: value for key, value in artifacts.items() if key in retained}
    project_contract(result, spec, available)
    return result


def compile_draft(index, index_sha, vocab, draft, output, input_problems, work=None):
    errors = list(input_problems)
    add_char_errors(errors, draft, "draft.json")
    if not json_equal(draft.get("case_id", index["case_id"]), index["case_id"]):
        errors.append(issue("CASE_ID_MISMATCH", "Draft case_id differs from the indexed case"))
    if "source_index_sha256" in draft and draft["source_index_sha256"] != index_sha:
        errors.append(issue("INDEX_SHA_MISMATCH", "Draft is bound to a different source index"))
    requested = draft.get("status", "success")
    if not isinstance(requested, str) or requested not in STATUSES:
        errors.append(issue("STATUS_INVALID", "Use success, partial, unverifiable or refused"))
        requested = "partial"
    review = ClaimReview(index, vocab)
    raw_claims = draft.get("assertions", draft.get("nanopublications", []))
    if isinstance(raw_claims, list):
        raw_claims = [{key: value for key, value in row.items() if key != "nanopub_id"}
                      if isinstance(row, dict) else row for row in raw_claims]
    claims, conflicts = review.claims(raw_claims, draft.get("conflicts", []))
    errors.extend(review.issues)
    extensions, extra_artifacts = extension_fields(index, draft, errors)
    user_uncertainty = draft.get("uncertainty", [])
    change_records = draft.get("change_records", [])
    notes = draft.get("report_notes", "")
    for field, value in (("uncertainty", user_uncertainty), ("change_records", change_records)):
        if not isinstance(value, list):
            errors.append(issue("DRAFT_FIELD_INVALID", "Expected an array", path=field))
    if not isinstance(notes, str):
        errors.append(issue("DRAFT_FIELD_INVALID", "Expected Markdown text", path="report_notes"))
    if requested == "success" and (index["stage"] != "indexed" or not claims
                                  or any(item.get("blocking") for item in index["issues"])):
        errors.append(issue("SUCCESS_PRECONDITIONS", "Success needs validated claims and usable material "
                            "without blocking extraction issues"))
    if requested in {"unverifiable", "refused"} and claims:
        errors.append(issue("STATUS_CLAIM_CONFLICT", "Use partial for a verified subset with limitations"))
    if requested != "success" and not (user_uncertainty or index["issues"]):
        errors.append(issue("STATUS_REASON_MISSING", "Explain the partial, unverifiable or refused status"))
    if isinstance(notes, str) and isinstance(user_uncertainty, list):
        context = render_report({
            "case_id": index["case_id"], "status": requested, "assertions": claims,
            "conflicts": conflicts if not review.issues else [],
            "uncertainty": [*index["issues"], *user_uncertainty], "report_notes": notes,
        })
        future = {output / name: "" for name in ARTIFACTS.values()}
        future[output / ARTIFACTS["nanopub_report_md"]] = context
        if notes:
            errors.extend(markup_problems(notes, output, future, fragment_context=context))
        inspect_extensions(extra_artifacts, output, work, future, errors)
    if errors:
        return {}, {}, "", "", errors

    export = {
        "schema_version": 1, "case_id": index["case_id"], "source_index_sha256": index_sha,
        "status": requested, "assertions": add_ids(claims), "conflicts": conflicts,
        "sources": public_sources(index), "uncertainty": [*index["issues"], *user_uncertainty],
        "change_records": [{"step": "prepare", "detail": "Indexed source text and bound file fingerprints"},
                           {"step": "build", "detail": "Verified anchors and exported JSON and RDF/TriG"},
                           *change_records],
        "draft_uncertainty": user_uncertainty, "draft_change_records": change_records,
        "report_notes": notes, "result_fields": extensions, "additional_artifacts": extra_artifacts,
    }
    artifact_map = {**ARTIFACTS, **extra_artifacts}
    result = result_for(index, export, extensions, artifact_map)
    trig = serialize(export["assertions"], conflicts)
    report = render_report(export)
    errors.extend(check_trig(trig, export["assertions"]))
    available = {output / name: "" for name in ARTIFACTS.values()}
    available[output / ARTIFACTS["nanopub_report_md"]] = report
    errors.extend(markup_problems(report, output, available))
    contract = contract_problems(result, index["output_contract"])
    if missing := (RUNTIME_FIELDS - result.keys()):
        contract.append(issue("HARBOR_FIELDS_EXCLUDED", "Contract closure excludes required Harbor fields",
                              fields=sorted(missing)))
    if contract:
        if requested == "success":
            export.update(status="partial" if claims else "unverifiable")
        export["uncertainty"].extend(contract)
        result = result_for(index, export, extensions, artifact_map)
        report = render_report(export)
        errors.extend(contract)
    return export, result, trig, report, errors


def make_audit(index, index_sha, claims, errors):
    return {"case_id": index["case_id"], "source_index_sha256": index_sha,
            "passed": not errors, "assertion_count": len(claims), "graph_count": len(claims) * 4,
            "evidence_count": sum(len(claim["evidence"]) for claim in claims), "issues": errors,
            "semantic_review": semantic_review(claims)}


def ensure_index_binding(checkpoint, binding_path, index_sha, errors):
    expected = []
    if "source_index_sha256" in checkpoint:
        expected.append(checkpoint["source_index_sha256"])
    if binding_path.exists():
        manifest = read_json(binding_path)
        expected.append(manifest.get("sha256") if isinstance(manifest, dict) else None)
    if not expected or any(value != index_sha for value in expected):
        errors.append(issue("INDEX_SHA_MISMATCH", "source_index.json differs from the prepared checkpoint"))


def build(index, index_sha, vocab, args, errors, binding_path):
    output = args.out_dir
    index_errors = list(errors)
    # Withdraw any earlier success before reading the draft or replacing individual artifacts.
    prior = read_json(output / "result.json")
    ensure_index_binding(prior, binding_path, index_sha, index_errors)
    in_progress = {**prior, "status": "partial",
                   "uncertainty": [issue("ASSEMBLY_IN_PROGRESS", "Rebuilding and validating the artifacts")]}
    atomic_write(output / "result.json", project_contract(in_progress, index["output_contract"], in_progress))
    try:
        draft = read_json(args.draft_json)
        if not isinstance(draft, dict):
            raise ValueError("Draft must be one JSON object")
    except (OSError, ValueError, RecursionError) as exc:
        index_errors.append(issue("DRAFT_INVALID", safe_error(exc)))
        draft = {}
    export, result, trig, report, problems = compile_draft(index, index_sha, vocab, draft, output, index_errors,
                                                          args.work_dir)
    if export:
        atomic_write(output / ARTIFACTS["nanopublications_json"], export)
        atomic_write(output / ARTIFACTS["nanopublications_trig"], trig, is_json=False)
        atomic_write(output / ARTIFACTS["nanopub_report_md"], report, is_json=False)
        claims = export["assertions"]
    else:
        rejected = {
            "status": "partial" if index["stage"] == "indexed" else "unverifiable",
            "uncertainty": [*index["issues"], *problems],
            "change_records": [{"step": "build_rejected", "detail": "Validation blocked publication"}],
            "source_index_sha256": prior.get("source_index_sha256"), "assertions": [], "conflicts": [],
        }
        result = result_for(index, rejected, {}, {})
        claims = []
    audit = make_audit(index, index_sha, claims, problems)
    atomic_write(output / ARTIFACTS["nanopub_audit_json"], audit)
    atomic_write(output / "result.json", result)
    return problems


def verify(index, index_sha, vocab, args, errors, binding_path):
    output = args.out_dir
    result = read_json(output / "result.json")
    if not isinstance(result, dict):
        return errors + [issue("RESULT_INVALID", "Expected one result object")]
    add_char_errors(errors, result, "result.json")
    ensure_index_binding(result, binding_path, index_sha, errors)
    errors.extend(contract_problems(result, index["output_contract"]))
    export = read_json(output / ARTIFACTS["nanopublications_json"])
    if not isinstance(export, dict):
        return errors + [issue("EXPORT_INVALID", "Expected one export object")]
    add_char_errors(errors, export, ARTIFACTS["nanopublications_json"])
    tri = (output / ARTIFACTS["nanopublications_trig"]).read_bytes().decode("utf-8")
    report = (output / ARTIFACTS["nanopub_report_md"]).read_bytes().decode("utf-8")
    audit = read_json(output / ARTIFACTS["nanopub_audit_json"])
    for filename, value in ((ARTIFACTS["nanopublications_trig"], tri), (ARTIFACTS["nanopub_report_md"], report),
                            (ARTIFACTS["nanopub_audit_json"], audit)):
        add_char_errors(errors, value, filename)
    errors.extend(markup_problems(report, output))
    if not isinstance(audit, dict) or audit.get("passed") is not True:
        errors.append(issue("AUDIT_NOT_PASSED", "Build audit must pass before final publication"))

    draft = {
        "case_id": export.get("case_id"), "source_index_sha256": export.get("source_index_sha256"),
        "status": export.get("status"), "assertions": export.get("assertions"),
        "conflicts": export.get("conflicts"), "uncertainty": export.get("draft_uncertainty"),
        "change_records": export.get("draft_change_records"), "report_notes": export.get("report_notes"),
        "result_fields": export.get("result_fields"), "artifacts": export.get("additional_artifacts"),
    }
    rebuilt, expected, expected_trig, expected_report, more = compile_draft(index, index_sha, vocab, draft, output,
                                                                           [], args.work_dir)
    errors.extend(more)
    if rebuilt:
        expected_audit = make_audit(index, index_sha, rebuilt["assertions"], more)
        errors.extend(check_trig(tri, rebuilt["assertions"]))
        for name, actual, target in (
            ("RESULT", result, expected), ("JSON_EXPORT", export, rebuilt), ("TRIG", tri, expected_trig),
            ("REPORT", report, expected_report), ("AUDIT", audit, expected_audit),
        ):
            if not json_equal(actual, target):
                errors.append(issue(f"{name}_MISMATCH", "Artifact differs from source-bound canonical content"))
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--draft-json", "--assertions-json", type=Path)
    mode.add_argument("--verify-only", action="store_true")
    parser.add_argument("--work-dir", type=Path, default=Path("/app/work"))
    parser.add_argument("--source-index", type=Path)
    parser.add_argument("--out-dir", type=Path, default=Path("/app/output"))
    parser.add_argument("--case-json", type=Path)
    parser.add_argument("--task-md", type=Path)
    args = parser.parse_args()
    args.out_dir = args.out_dir.resolve()
    args.work_dir = args.work_dir.resolve()
    index_path = (args.source_index or args.work_dir / "source_index.json").resolve()
    binding_path = index_path.with_name(INDEX_BINDING)
    errors = []
    try:
        with directory_locks(index_path.parent, args.out_dir, shared=args.verify_only):
            index, index_sha, errors = load_index(index_path, args.case_json, args.task_md)
            vocab = read_json(Path(__file__).resolve().parent.parent / "references" / "relation_vocabulary.json")
            if args.verify_only:
                errors = verify(index, index_sha, vocab, args, errors, binding_path)
            else:
                errors = build(index, index_sha, vocab, args, errors, binding_path)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
        errors.append(issue("NANOPUB_FILE_INVALID", safe_error(exc)))
    for problem in errors:
        location = problem.get("path", problem.get("line", ""))
        keyword = f" [{problem['keyword']}]" if problem.get("keyword") else ""
        print(f"{problem['code']}{keyword} {location} {problem['detail']}".strip(), file=sys.stderr)
    print("PASS" if not errors else f"FAIL ({len(errors)} issue(s))")
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main())
