#!/usr/bin/env python3
"""Index, translate in batches, review, and explicitly publish a case."""
import argparse
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import re
import sys
import time

sys.dont_write_bytecode = True
import result_contract as io
import source_index as source
import translation_batches as batch
import translation_checks as qa

MODES = {
    "bilingual": ("translate", "bilingual", "markdown"),
    "monolingual": ("translate", "monolingual", "markdown"),
    "latex_preserve": ("translate", "monolingual", "latex"),
    "revision": ("revise", "monolingual", "markdown"),
}
LISTS = ("quotes", "term_exceptions", "checked", "uncertainty")
MAPS = ("field_values", "json_pointer_values", "artifacts", "previous_map")
OPTIONS = (*LISTS, *MAPS, "mode", "operation", "layout", "container", "source_language",
           "target_language", "join_continuations", "translate_references", "unit_ids", "glossary")
PATH_ARGS = ("root", "case-json", "task-md", "work-dir", "output-dir")


def emit(value):
    sys.stdout.write(io.json_bytes(value).decode())


def runtime(args):
    if args.root:
        root = Path(args.root)
        inputs, work, output = root / "input", root / "work", root / "output"
    elif Path("/input/case.json").exists() or not Path("case.json").exists():
        inputs, work, output = map(Path, ("/input", "/app/work", "/app/output"))
    else:
        inputs = Path.cwd()
        work = inputs.with_name(inputs.name + "-work")
        output = inputs.with_name(inputs.name + "-output")
    case_path = Path(args.case_json) if args.case_json else inputs / "case.json"
    task_path = Path(args.task_md) if args.task_md else case_path.with_name("task.md")
    dirs = [case_path.parent, task_path.parent, Path(args.work_dir or work), Path(args.output_dir or output)]
    if any(p.is_symlink() for p in dirs):
        raise ValueError("runtime directory must not itself be a symbolic link")
    inputs, task_base, work, output = [p.resolve() for p in dirs]
    pairs = [(inputs, work), (inputs, output), (task_base, work), (task_base, output), (work, output)]
    for a, b in pairs:
        if a == b or a in b.parents or b in a.parents:
            raise ValueError(f"input, work and output must be disjoint: {a} / {b}")
    case_data = io.safe_child(inputs, case_path.name).read_bytes()
    task_file = io.safe_child(task_base, task_path.name)
    task_data = b"" if args.command == "verify" and not task_file.exists() else task_file.read_bytes()
    case = io.load_json(case_data.decode("utf-8-sig"))
    if not isinstance(case, dict) or "case_id" not in case:
        raise ValueError("case.json requires the original case_id")
    fingerprint = io.digest(io.json_bytes([io.digest(case_data), io.digest(task_data)]))
    return case, task_data.decode("utf-8-sig"), fingerprint, inputs, work, output


@contextmanager
def lock(work, readonly):
    if not readonly:
        work.mkdir(parents=True, exist_ok=True)
    path = io.safe_child(work, ".r03.lock")
    if readonly and not path.exists():
        yield
        return
    flags = os.O_RDONLY if readonly else os.O_RDWR | os.O_CREAT
    with os.fdopen(os.open(path, flags | os.O_NOFOLLOW, 0o600), "rb") as handle:
        limit = time.monotonic() + 4
        while True:
            try:
                fcntl.flock(handle, (fcntl.LOCK_SH if readonly else fcntl.LOCK_EX) | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= limit:
                    raise ValueError("workspace busy; retry this command")
                time.sleep(0.04)
        yield


def read(work, name, default=None):
    path = io.safe_child(work, name)
    return io.load_json(path.read_text(encoding="utf-8")) if path.exists() else default


def save(work, name, value):
    io.atomic_json(io.safe_child(work, name), value)


def clock(state):
    # A monotonic reading isn't portable across Python processes on macOS 3.9.
    elapsed = max(0, time.time() - state["started_wall"], state.get("elapsed_floor", 0))
    state["elapsed_floor"] = elapsed
    gates = [(900, "expired"), (840, "verify_only"), (780, "critical_fixes"),
             (660, "stop_expanding"), (150, "translation"), (0, "first_publication")]
    return {"elapsed_s": round(elapsed, 2), "remaining_s": max(0, round(900 - elapsed, 2)),
            "phase": next(label for seconds, label in gates if elapsed >= seconds),
            "first_publish_s": 150, "stop_expanding_s": 660, "critical_only_s": 780,
            "seal_s": 840, "model_request_limit": 64, "response_token_limit": 16384}


def build_plan(case, task, index, work):
    option = {key: case[key] for key in OPTIONS if key in case}
    for key, allowed in (("mode", MODES), ("operation", ("translate", "revise")),
                         ("layout", ("bilingual", "monolingual")),
                         ("container", ("markdown", "plain", "latex"))):
        if key in option and (not isinstance(option[key], str) or option[key] not in allowed):
            option.pop(key)
    option.update(case.get("translation_options", {}))
    override = read(work, "plan.json", {})
    if not isinstance(override, dict) or set(override) - set(OPTIONS):
        raise ValueError("plan.json contains an unknown or malformed option")
    option.update(override)
    assets = index["assets"]
    mode = case.get("translation_mode")
    if not isinstance(mode, str) or mode not in MODES:
        if "previous" in assets:
            mode = "revision"
        elif any(s.get("format") == "tex" for s in index["sources"]) and re.search(r"TeX|\.tex", task, re.I):
            mode = "latex_preserve"
        elif re.search(r"monolingual|仅(?:交付|输出|保留)译文|target.language only", task, re.I):
            mode = "monolingual"
        else:
            mode = "bilingual"
    mode = option.get("mode", mode)
    operation, layout, container = MODES[mode]
    language = "en" if re.search(r"汉译英|译[为成]英文|translate (?:it )?into English", task, re.I) else "zh"
    glossary = []
    if "glossary" in assets and assets["glossary"]["path"].endswith(".json"):
        glossary = io.load_json(assets["glossary"]["text"])
    plan = {"mode": mode, "operation": operation, "layout": layout, "container": container,
            "glossary": glossary, "target_language": case.get("target_lang", language),
            "source_language": case.get("source_lang", "auto"),
            "translate_references": bool(re.search(r"(?im)^(?:请)?(?:翻译|translate)\s*(?:the\s+)?"
                                                   r"(?:参考文献|references\b|bibliography\b)", task)),
            **option}
    for keys, kind in ((LISTS, list), (MAPS, dict)):
        for key in keys:
            if not isinstance(plan.setdefault(key, kind()), kind):
                raise ValueError(f"invalid plan field {key}")
    if plan["operation"] not in {"translate", "revise"} or plan["layout"] not in {"bilingual", "monolingual"}:
        raise ValueError("invalid operation or layout")
    if plan["container"] not in {"markdown", "plain", "latex"}:
        raise ValueError("invalid translation container")
    if not isinstance(plan["target_language"], str) or not plan["target_language"].strip():
        raise ValueError("target_language must identify the requested language")
    return plan


def workspace(case, task, index, work, state, fingerprint):
    if not index or not state or index["fingerprint"] != fingerprint or state["fingerprint"] != fingerprint:
        raise ValueError("run init in the matching case workspace")
    plan = build_plan(case, task, index, work)
    compiled = batch.compile_slots(index, plan)
    slots = compiled["slots"]
    previous, findings = qa.read_previous(index, slots, plan)
    hits, glossary, terms = qa.glossary_hits(slots, qa.glossary_terms(plan["glossary"]))
    signatures = {key: io.digest(io.json_bytes([slot["raw"], slot["source_id"], slot["path"], slot["anchors"],
                   plan["source_language"], plan["target_language"], plan["operation"], previous.get(key)]))
                  for key, slot in slots.items()}
    state["accepted"] = {key: value for key, value in state["accepted"].items()
                         if signatures.get(key) == value["signature"] and
                         batch.restore(slots[key], value["submitted"]) == (value["text"], None)}
    packet_signature = io.digest(io.json_bytes([signatures, terms]))
    if state.get("packet_signature") != packet_signature:
        state.update(active=None, packet_signature=packet_signature)
    return plan, compiled, previous, findings, hits, glossary, terms, signatures


def open_packet(work, state, compiled, terms, previous):
    if not state["active"]:
        for number, group in enumerate(compiled["batches"], 1):
            keys = [key for key in group if key in state["reopen"]] if state["reopen"] else [
                key for key in group if key not in state["accepted"]]
            if keys:
                label = f"B{number:04d}"
                attempt = state["attempts"].get(label, 0) + 1
                state["attempts"][label] = attempt
                state["active"] = {"batch": label, "attempt": attempt, "keys": keys}
                break
    active = state["active"]
    if not active:
        return {"batch": None, "clock": clock(state)}
    path = inbox(work, active)
    path.parent.mkdir(exist_ok=True)
    return {"batch": active["batch"], "attempt": active["attempt"], "reply_path": str(path),
            **batch.packet(compiled, active["keys"], terms, previous), "clock": clock(state)}


def inbox(work, active):
    return io.safe_child(work, f"inbox/{active['batch']}-A{active['attempt']:02d}.json")


def accept(work, state, compiled, plan, signatures, reply_path):
    active = state["active"]
    if not active:
        raise ValueError("run next before accepting a reply")
    path = inbox(work, active)
    if reply_path and (work / reply_path).resolve() != path:
        raise ValueError(f"stale or foreign reply; expected {path}")
    payload = io.load_json(path.read_text(encoding="utf-8-sig"))
    if not isinstance(payload, dict) or set(payload) - set(active["keys"]):
        raise ValueError("reply must be a JSON map with only current slot IDs")
    accepted, rejected = [], []
    for key in active["keys"]:
        slot = compiled["slots"][key]
        restored, error = batch.restore(slot, payload.get(key))
        if not error and slot.get("cell"):
            finding = qa.check_cell(slot["cell"], restored, plan["target_language"])
            error = finding[1] if finding else None
        if not error:
            error = "; ".join(io.text_errors(restored, key))
        if error:
            rejected.append({"unit_id": key, "detail": error})
        else:
            state["accepted"][key] = {"text": restored, "submitted": payload[key], "signature": signatures[key]}
            accepted.append(key)
    state["reopen"] = [key for key in state["reopen"] if key not in accepted]
    state.update(active=None, revision=state["revision"] + 1)
    return {"status": "needs_repair" if rejected else "accepted", "batch": active["batch"],
            "attempt": active["attempt"], "accepted": accepted, "rejected": rejected}


def verify_work(case, task, fingerprint, work, output):
    report = io.verify(case, output, work)
    try:
        index, state = read(work, "source_index.json"), read(work, "progress.json")
        if state and index and state["fingerprint"] == fingerprint:
            plan, compiled, _, findings, hits, *_ = workspace(case, task, index, work, state, fingerprint)
            audit = qa.review(index, compiled, state["accepted"], plan, hits, findings)
            report["warnings"].extend({**item, "severity": "warn"} for item in audit["findings"]
                                      if item["severity"] != "info")
    except (OSError, ValueError, TypeError, KeyError) as error:
        report["warnings"].append({"code": "WORK_REVIEW_UNAVAILABLE", "detail": str(error)})
    return report


def execute(args):
    case, task, fingerprint, inputs, work, output = runtime(args)
    command = args.command
    with lock(work, command == "verify"):
        if command == "verify":
            report = verify_work(case, task, fingerprint, work, output)
            return report, int(bool(report["errors"]))
        index, state = read(work, "source_index.json"), read(work, "progress.json")
        compiled_contract = io.compile_contract(case)
        if command == "init":
            if state and state["fingerprint"] != fingerprint:
                raise ValueError("use a new work directory for a different case or task")
            if not state:
                state = {"fingerprint": fingerprint, "revision": 0, "started_wall": time.time(),
                         "accepted": {}, "attempts": {},
                         "active": None, "reopen": []}
                save(work, "progress.json", state)
            if not index or args.refresh:
                index = source.index(source.material_specs(case, inputs), inputs, work, io.load_json,
                                     time.monotonic() + 23)
                index.update(case_id=case["case_id"], fingerprint=fingerprint)
                save(work, "source_index.json", index)
        plan, compiled, previous, findings, hits, glossary, terms, signatures = workspace(
            case, task, index, work, state, fingerprint)
        if command == "init":
            save(work, "progress.json", state)
            return {"status": "ready", "case_id": case["case_id"], "clock": clock(state),
                    "mode": plan["mode"], "target_language": plan["target_language"],
                    "indexed_units": len(index["units"]), "expected_units": len(compiled["slots"]),
                    "planned_batches": len(compiled["batches"]), "verbatim_units": len(compiled["fixed"]),
                    "sources": [{k: v for k, v in entry.items() if k != "template"} for entry in index["sources"]],
                    "gaps": index["gaps"] + compiled["issues"], "required_fields": sorted(compiled_contract["required"]),
                    "declared_artifacts": compiled_contract["artifacts"], "index_path": str(work / "source_index.json")}, 0
        if command == "next":
            packet = open_packet(work, state, compiled, terms, previous)
            save(work, "progress.json", state)
            return packet, 0
        if command == "accept":
            response = accept(work, state, compiled, plan, signatures, args.reply)
            save(work, "progress.json", state)
            if not args.no_next:
                response["next"] = open_packet(work, state, compiled, terms, previous)
                save(work, "progress.json", state)
            return response, int(bool(response["rejected"]))
        audit = qa.review(index, compiled, state["accepted"], plan, hits, findings)
        save(work, "review.json", audit)
        if command == "review":
            ordered = sorted(audit["findings"], key=lambda f: (f["severity"] != "error", bool(f.get("reviewed")),
                                                               f["severity"] == "info"))
            report = {"status": "reviewed", "clock": clock(state), "self_check": audit["self_check"],
                      "findings": ordered[:12], "review_path": str(work / "review.json")}
            if args.reopen:
                if set(args.reopen) - compiled["slots"].keys():
                    raise ValueError("review --reopen requires actual slot IDs")
                state["reopen"] = list(dict.fromkeys([*state["reopen"], *args.reopen]))
                state["active"] = None
                report["next"] = open_packet(work, state, compiled, terms, previous)
            save(work, "progress.json", state)
            return report, 0
        io.recover(output, work)
        rendered = batch.render(compiled, index, state["accepted"], plan, previous)
        save(work, "alignment.json", rendered["alignment"])
        for filename, text in {"translation-draft.md": rendered["markdown"], **{
            f"translation-draft-{n}.tex": text for n, text in enumerate(rendered["latex"].values(), 1)
        }}.items():
            io.atomic_bytes(io.safe_child(work, filename), text.encode())
        result, staged, errors = io.candidate(case, compiled_contract, rendered, audit, glossary, plan, output, work)
        if plan["container"] == "latex" and not rendered["latex"]:
            errors.append("preserving LaTeX requires an actual TeX source")
        save(work, "publication-candidate.json", {"result": result, "errors": errors, "artifacts": sorted(staged)})
        if errors:
            return {"status": "blocked", "candidate_status": result["status"], "errors": errors,
                    "candidate_path": str(work / "publication-candidate.json"), "clock": clock(state)}, 1
        changed = io.publish(result, staged, output, work)
        return {"status": result["status"], "result_path": str(output / "result.json"), "changed": changed,
                "artifacts": sorted(staged), "self_check": audit["self_check"], "clock": clock(state)}, 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    options = argparse.ArgumentParser(add_help=False)
    for key in PATH_ARGS:
        options.add_argument("--" + key, default=argparse.SUPPRESS)
        parser.add_argument("--" + key, default=argparse.SUPPRESS)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "next", "accept", "review", "finalize", "verify"):
        child = commands.add_parser(name, parents=[options])
        if name == "init":
            child.add_argument("--refresh", action="store_true", help="re-index the same case")
        if name == "accept":
            child.add_argument("--reply", help="assert the current inbox path")
            child.add_argument("--no-next", action="store_true", help="avoid opening a new batch")
        if name == "review":
            child.add_argument("--reopen", action="append", metavar="UNIT_ID")
    args = parser.parse_args()
    for key in PATH_ARGS:
        attr = key.replace("-", "_")
        setattr(args, attr, getattr(args, attr, None))
    try:
        report, code = execute(args)
    except (OSError, ValueError, TypeError, KeyError, RecursionError, re.error) as error:
        report, code = {"status": "error", "errors": [str(error)], "warnings": []}, 1
    emit(report)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
