#!/usr/bin/env python3
"""Assemble source-anchored notes, or check the saved deliverables without rewriting them."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

from extract_structure import ARTIFACTS, CORE_FIELDS, contract_values
from notes_contract import (
    STATUSES, atomic_write, declared_artifact_keys, file_fingerprint, issue, json_equal,
    project_contract, read_json,
)
from notes_validation import (
    Review, inspect_markdown, inspect_prose, merge_points, validate_result,
)

DRAFT_FIELDS = ("section_summaries", "paper_card", "additional_paper_cards", "knowledge_points")
FIELD_NAMES = {
    "research_question": "研究问题", "description": "问题描述", "input": "输入", "failure_phenomenon": "失败现象",
    "impact": "影响", "data_conditions": "数据与观察条件", "data": "数据", "conditions": "条件",
    "sample_size": "样本量", "period": "时段", "prior_methods": "已有方法的不足", "assumption": "依据的假设",
    "mechanism_gap": "机制缺口", "method_mechanisms": "方法机制", "existing_components": "已有组件",
    "new_mechanisms": "新增机制", "key_experiments": "关键实验", "question": "实验问题",
    "data_source": "数据来源", "baseline": "基线", "evaluation_unit": "评价单位", "metric": "指标",
    "budget": "预算", "result": "结果", "reason_selected": "选为关键实验的理由",
    "conclusions": "结论及成立条件", "preconditions": "成立条件", "limitations": "三层限制",
    "author_acknowledged": "作者承认的限制", "reader_observed": "读者核查发现的问题",
    "unverified_hypothesis": "未验证假设", "open_verification_questions": "待核查问题",
    "reasoning": "依据", "evidence_level": "证据类型",
}


def describe_anchor(ref):
    if not isinstance(ref, dict):
        return "待补证据"
    place = " ".join(f"{ref[key]}" for key in ("source_id", "section_id") if key in ref)
    if ref.get("paragraph_index") is not None:
        place += f" ¶{ref['paragraph_index']}"
    if ref.get("page") is not None:
        place += f" · PDF p.{ref['page']}"
    if ref.get("locator"):
        place += f" · {ref['locator']}"
    if ref.get("native_id") is not None:
        place += f" · ID {ref['native_id']}"
    return place.strip() or "待补证据"


def prose_item(value):
    if isinstance(value, list):
        return "、".join(str(item) for item in value)
    return str(value) if value is not None else "待核查"


def render_fields(value, lines, depth):
    if isinstance(value, list):
        for item in value:
            render_fields(item, lines, depth)
        if not value:
            lines.append(f"{'  ' * depth}- 空")
        return
    if not isinstance(value, dict):
        lines.append(f"{'  ' * depth}- {prose_item(value)}")
        return
    for key, item in value.items():
        if key == "source_id" or key == "text":
            continue
        prefix = f"{'  ' * depth}- "
        if key == "anchors":
            if isinstance(item, list) and item:
                lines.append(prefix + "证据 · " + "、".join(map(describe_anchor, item)))
        elif isinstance(item, dict) or isinstance(item, list) and any(isinstance(v, dict) for v in item):
            lines.append(prefix + FIELD_NAMES.get(key, key))
            render_fields(item, lines, depth + 1)
        elif isinstance(item, list) and key in FIELD_NAMES and not item:
            lines.append(prefix + FIELD_NAMES[key] + " · 空")
        else:
            lines.append(prefix + FIELD_NAMES.get(key, key) + " · " + prose_item(item))
    if "text" in value:
        lines.append(f"{'  ' * depth}- 陈述 · {prose_item(value['text'])}")


def render_markdown(result, review):
    title = result.get("title") or "文献结构化笔记"
    if not isinstance(title, str):
        title = "文献结构化笔记"
    title = " ".join(title.splitlines())
    lines = [f"# {title}", "", f"状态 · `{result.get('status')}`", "", "## 材料", ""]
    for source in result.get("sources", []):
        identity = source.get("publication_identity", {})
        lines.append(f"- {source['source_id']} · {Path(source['path']).name} · "
                     f"{identity.get('type', 'unknown')} · SHA-256 `{source['sha256']}`")
    if result.get("section_summaries"):
        lines.extend(["", "## 章节笔记"])
    multiple = len(review.sources) > 1
    current_source = None
    for item in result.get("section_summaries") or []:
        if not isinstance(item, dict):
            continue
        key = tuple(item.get(field) for field in ("source_id", "section_id"))
        section = review.sections.get(key, {}) if all(isinstance(part, str) for part in key) else {}
        heading = " ".join(str(section[k]) for k in ("number", "title") if section.get(k))
        if multiple and key[0] != current_source:
            lines.extend(["", f"### {key[0]}"])
            current_source = key[0]
        depth = min(6, 2 + int(multiple) + max(1, section.get("level", 1)))
        lines.extend(["", f"{'#' * depth} {heading or '待定位章节'}", "", prose_item(item.get("summary")), "",
                      f"- 承接 · {prose_item(item.get('transition'))}",
                      f"- 证据类型 · {prose_item(item.get('evidence_level'))}"])
        if item.get("reasoning"):
            lines.append(f"- 依据 · {prose_item(item['reasoning'])}")
        if isinstance(item.get("anchors"), list):
            lines.append("- 证据 · " + "、".join(map(describe_anchor, item["anchors"])))
    cards = [result.get("paper_card"), *(result.get("additional_paper_cards") or [])]
    if any(cards):
        lines.extend(["", "## 论文卡片"])
    for card in cards:
        if isinstance(card, dict) and card:
            lines.extend(["", f"### {card.get('source_id', '待定位材料')}", ""])
            render_fields(card, lines, 0)
    if result.get("knowledge_points"):
        lines.extend(["", "## 知识点"])
    for point in result.get("knowledge_points") or []:
        if isinstance(point, dict):
            lines.extend(["", f"### {prose_item(point.get('term'))}", ""])
            render_fields({key: value for key, value in point.items() if key != "term"}, lines, 0)
    if result.get("uncertainty"):
        lines.extend(["", "## 不确定性与人工接管", ""])
        for item in result["uncertainty"]:
            if isinstance(item, dict):
                where = " · ".join(str(item[key]) for key in ("source_id", "page", "path") if item.get(key))
                lines.append(f"- {item.get('code', 'NOTE')} · {item.get('detail', '')}"
                             + (f" · {where}" if where else ""))
            else:
                lines.append(f"- {item}")
        lines.extend(f"- {item}" for item in result.get("handoff_points", []))
    return "\n".join(lines) + "\n"


def sidecars(result, review):
    return {
        ARTIFACTS["structured_notes"]: render_markdown(result, review),
        ARTIFACTS["paper_card"]: result["paper_card"],
        ARTIFACTS["knowledge_points"]: result["knowledge_points"],
    }


def disk_inputs(skeleton, args, review, verify_sources):
    entries = [*skeleton["inputs"].items()]
    if verify_sources:
        entries.extend((source["source_id"], source) for source in skeleton["sources"])
    for name, item in entries:
        path = args.case_json if name == "case" and args.case_json else Path(item["path"])
        try:
            current = file_fingerprint(path)
            if any(current[key] != item[key] for key in ("sha256", "bytes")):
                review.error("INPUT_CHANGED", str(path), f"{name} differs from the indexed input")
            elif name == "case":
                original = read_json(path)
                if isinstance(original, dict) and any(
                        not json_equal(original.get(key), skeleton[key]) for key in ("case_id", "output_contract")):
                    review.error("CASE_CONTRACT_CHANGED", str(path), "Index differs from the original case contract")
        except (OSError, ValueError) as exc:
            review.error("INPUT_UNAVAILABLE", str(path), str(exc))
    if args.case_json and "case" not in skeleton["inputs"]:
        review.error("CASE_NOT_INDEXED", str(args.case_json), "Re-extract the actual case input")


def draft_notes(path, review):
    if path is None:
        return {}
    try:
        data = read_json(path)
        if not isinstance(data, dict):
            raise ValueError("The notes draft must be one JSON object")
        return data
    except (OSError, ValueError) as exc:
        review.error("DRAFT_INVALID", str(path), str(exc).replace(chr(0xfffd), "[undecodable]"))
        return {}


def artifact_extensions(review, values, path):
    if not isinstance(values, dict):
        review.error("ARTIFACT_MAP_TYPE", path, "Expected an object")
        return {}
    extra = values.keys() - ARTIFACTS.keys()
    allowed = declared_artifact_keys(review.skeleton["output_contract"], extra)
    for name in sorted(extra - allowed):
        review.error("UNDECLARED_ARTIFACT", f"{path}.{name}", "The contract does not declare this artifact")
    for name in sorted(values.keys() & ARTIFACTS.keys()):
        if values[name] != ARTIFACTS[name]:
            review.error("ARTIFACT_MAP_MISMATCH", f"{path}.{name}", "Generated artifact path is fixed")
    return {name: value for name, value in values.items() if name in allowed}


def assemble(skeleton, args, skeleton_path):
    review = Review(skeleton)
    disk_inputs(skeleton, args, review, verify_sources=True)
    draft = draft_notes(args.notes_json, review)
    requested = draft.get("status", "success" if draft else skeleton["extraction_status"])
    if not json_equal(draft.get("case_id", skeleton["case_id"]), skeleton["case_id"]):
        review.error("DRAFT_CASE_ID_MISMATCH", "case_id", "Draft case_id differs from the original input")
    if not isinstance(requested, str) or requested not in STATUSES:
        review.error("STATUS_INVALID", "status", "Use success, partial, unverifiable or refused")
        requested = "partial"
    if skeleton["stage"] != "ready_for_notes":
        review.error("EXTRACTION_NOT_COMPLETE", "stage", "Re-run material extraction")

    defaults = {"paper_card": {}, "section_summaries": [], "additional_paper_cards": [], "knowledge_points": []}
    leading = skeleton["sources"][0] if skeleton["sources"] else {}
    result = {
        "case_id": skeleton["case_id"], "status": requested, "sources": skeleton["sources"],
        "title": draft.get("title", leading.get("title")), "abstract": draft.get("abstract", leading.get("abstract")),
        "uncertainty": list(skeleton["issues"]), "change_records": [
            {"step": "extract_structure", "detail": "按实际材料建立索引并记录 SHA-256"},
            {"step": "build_and_verify_notes", "detail": "组装笔记、核对锚点及契约"},
        ], "handoff_points": [],
        "artifacts": dict(ARTIFACTS),
    }
    for field in DRAFT_FIELDS:
        default = defaults[field]
        value = draft.get(field, default)
        if review.shape(value, type(default), field):
            result[field] = value
        else:
            result[field] = default
    for field in ("uncertainty", "change_records", "handoff_points"):
        value = draft.get(field, [])
        if review.shape(value, list, field):
            result[field].extend(value)
    custom = draft.get("contract_fields", {})
    if not review.shape(custom, dict, "contract_fields"):
        custom = {}
    for key in sorted(custom.keys() & (CORE_FIELDS - {"artifacts"})):
        review.error("RESERVED_CONTRACT_FIELD", f"contract_fields.{key}", "Set this field in its standard location")
    if "artifacts" in custom:
        result["artifacts"].update(artifact_extensions(review, custom["artifacts"], "contract_fields.artifacts"))
    result["knowledge_points"], warnings = merge_points(result["knowledge_points"])
    review.warnings.extend(warnings)
    for summary in result["section_summaries"]:
        if isinstance(summary, dict):
            review.complete_summary(summary)
    # Field values supplied by the agent take precedence only for non-runtime contract keys.
    available = {**contract_values(skeleton, result), **{k: v for k, v in custom.items() if k not in CORE_FIELDS}}
    project_contract(result, skeleton["output_contract"], available, protected=CORE_FIELDS - {"artifacts"})
    review.complete_anchors(result)
    validate_result(review, result)
    generated = {(args.out_dir / name).resolve() for name in ("result.json", *ARTIFACTS.values())}
    inspect_prose(review, result, args.out_dir, generated)
    inspect_markdown(review, render_markdown(result, review), "structured_notes.md", args.out_dir, generated)
    if requested == "success":
        if any(item.get("blocking") is True for item in skeleton["issues"]):
            review.error("FAILED_SOURCE_COVERAGE", "sources", "Indexed material has unresolved blocking issues")
        if not skeleton["paragraphs"]:
            review.error("NO_SOURCE_EVIDENCE", "sources", "No source evidence is available")
        if review.errors or review.gaps:
            result["status"] = skeleton["extraction_status"] if not skeleton["paragraphs"] else "partial"
            review.error("SUCCESS_DENIED", "status", "Resolve validation findings before declaring success")
    if not skeleton["paragraphs"] and result["status"] not in {"refused", "unverifiable"}:
        result["status"] = skeleton["extraction_status"]
        if result["status"] == "partial":
            result["status"] = "unverifiable"
    if result["status"] != "success":
        if not result["handoff_points"]:
            result["handoff_points"].append("根据核验报告补齐材料、证据或字段，再重新组装。")
        if not result["uncertainty"] and not (review.errors or review.gaps):
            review.error("MISSING_PARTIAL_REASON", "uncertainty", "Explain the unresolved task limitation")
    result["uncertainty"].extend(review.errors + review.gaps + review.warnings)
    for name, value in sidecars(result, review).items():
        atomic_write(args.out_dir / name, value, is_json=not isinstance(value, str))
    result_path = args.out_dir / "result.json"
    atomic_write(result_path, result)
    report = {
        "schema_version": 1, "case_id": result["case_id"], "status": result["status"],
        "gate": "FAIL" if review.errors else "PASS",
        "skeleton_sha256": file_fingerprint(skeleton_path)["sha256"],
        "result_sha256": file_fingerprint(result_path)["sha256"],
        "summary_coverage": {"expected_sections": len(review.expected),
                             "provided_summaries": len(result["section_summaries"])},
        "checked_anchors": review.anchor_count, "knowledge_points": len(result["knowledge_points"]),
        "errors": review.errors, "gaps": review.gaps, "warnings": review.warnings,
    }
    atomic_write(args.out_dir / ARTIFACTS["notes_verification"], report)
    summarize(report)
    return int(bool(review.errors))


def verify(skeleton, args, skeleton_path):
    review = Review(skeleton)
    result_path = args.out_dir / "result.json"
    result = read_json(result_path)
    report = read_json(args.out_dir / ARTIFACTS["notes_verification"])
    if not isinstance(result, dict) or not isinstance(report, dict):
        raise ValueError("Expected JSON objects in result and verification report")
    disk_inputs(skeleton, args, review, verify_sources=True)
    if not json_equal(result.get("case_id"), skeleton["case_id"]):
        review.error("CASE_ID_MISMATCH", "case_id", "Result case_id differs from the original input")
    if result.get("sources") != skeleton["sources"]:
        review.error("SOURCE_PROVENANCE_MISMATCH", "sources", "Result sources differ from indexed files")
    artifacts = result.get("artifacts")
    artifact_extensions(review, artifacts, "artifacts")
    has_internal = isinstance(artifacts, dict) and ARTIFACTS.keys() <= artifacts.keys()
    if not has_internal:
        review.error("ARTIFACT_MAP_MISMATCH", "artifacts", "Generated artifact paths are incomplete")
    for field in ("uncertainty", "change_records", "handoff_points"):
        if not isinstance(result.get(field), list):
            review.error("RUNTIME_FIELD_TYPE", field, "Expected an array")
    status = result.get("status")
    if not isinstance(status, str) or status not in STATUSES:
        review.error("STATUS_INVALID", "status", "Use a recognized execution status")
    if status != "success" and (not result.get("uncertainty") or not result.get("handoff_points")):
        review.error("MISSING_PARTIAL_REASON", "status", "Report uncertainty and handoff for non-success")
    if status == "success" and (skeleton["stage"] != "ready_for_notes" or not skeleton["paragraphs"]
                                or any(item.get("blocking") is True for item in skeleton["issues"])):
        review.error("FAILED_SOURCE_COVERAGE", "sources", "Source extraction has unresolved blocking issues")
    if (report.get("gate") != "PASS" or report.get("status") != status
            or not json_equal(report.get("case_id"), skeleton["case_id"])):
        review.error("ASSEMBLY_GATE_FAILED", "notes_verification.json", "Complete a passing assembly first")
    for path, key in ((result_path, "result_sha256"), (skeleton_path, "skeleton_sha256")):
        if report.get(key) != file_fingerprint(path)["sha256"]:
            review.error("STALE_VERIFICATION_REPORT", path.name, "Reassemble after editing result or index")
    validate_result(review, result)
    inspect_prose(review, result, args.out_dir)
    if status == "success" and review.gaps:
        review.error("SUCCESS_DENIED", "status", "A success result has unresolved output gaps")
    if has_internal and all(
            isinstance(result.get(field), dict if field == "paper_card" else list) for field in DRAFT_FIELDS
    ) and all(isinstance(result.get(field), list) for field in ("uncertainty", "handoff_points", "sources")):
        for name, expected in sidecars(result, review).items():
            path = args.out_dir / name
            try:
                actual = path.read_text(encoding="utf-8") if isinstance(expected, str) else read_json(path)
                if actual != expected:
                    review.error("ARTIFACT_MISMATCH", str(path), "Sidecar differs from the assembled result")
                if isinstance(actual, str):
                    inspect_markdown(review, actual, str(path), args.out_dir)
            except (OSError, ValueError) as exc:
                review.error("ARTIFACT_UNREADABLE", str(path), str(exc))
    summary = {"gate": "FAIL" if review.errors else "PASS", "status": status,
               "checked_anchors": review.anchor_count, "errors": review.errors, "gaps": review.gaps}
    summarize(summary)
    return int(bool(review.errors))


def summarize(report):
    print(f"{report['gate']} status={report['status']} anchors={report['checked_anchors']} "
          f"errors={len(report['errors'])} gaps={len(report['gaps'])}")
    for entry in report["errors"] + report["gaps"]:
        constraint = f" [{entry['keyword']}]" if entry.get("keyword") else ""
        print(f"{entry['code']} {entry.get('path', '$')}{constraint} {entry['detail']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify-only", action="store_true")
    parser.add_argument("--notes-json", type=Path, help="Agent-authored draft. Omit only for an extraction handoff.")
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--skeleton", type=Path, help="Defaults to section_skeleton.json in --work-dir")
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--case-json", type=Path)
    args = parser.parse_args()
    if args.verify_only and args.notes_json:
        parser.error("--verify-only checks saved artifacts without a draft")
    skeleton_path = args.skeleton or (args.work_dir or args.out_dir) / "section_skeleton.json"
    try:
        skeleton = read_json(skeleton_path)
        if not isinstance(skeleton, dict) or skeleton.get("schema_version") != 1:
            raise ValueError("Unsupported section_skeleton.json version")
        if args.verify_only:
            return verify(skeleton, args, skeleton_path)
        args.out_dir.mkdir(parents=True, exist_ok=True)
        return assemble(skeleton, args, skeleton_path)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"FAIL {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
