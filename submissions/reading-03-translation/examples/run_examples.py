#!/usr/bin/env python3
"""Run both Illustrative Examples through the public CLI."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
CLI = HERE.parent / "scripts" / "r03.py"
TRANSLATIONS = {
    "Sensor calibration": "传感器校准",
    "Table 1. Readout after calibration.": "表 1. 校准后的读数。",
    "Condition": "条件", "Drift (mV)": "漂移（mV）",
    "Reference": "参照组", "Follow-up": "随访组",
}


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def run_case(name, root, expected):
    inputs = root / "input"
    shutil.copytree(HERE / "input" / name, inputs)
    shutil.copy2(HERE / "input" / "source.md", inputs / "source.md")
    write(root / "work" / "plan.json", {
        "quotes": [{"source_id": "calibration", "unit_id": "S01-U0002",
                    "locator": {"line": 3, "end_line": 3}, "quote": "Cross validation may reduce drift."}],
        "checked": [{"code": "HEDGING", "unit_id": "S01-U0002", "reason": "回读原句，保留“可能”"}],
    })

    def cli(command):
        args = [sys.executable, str(CLI), "--root", str(root), command]
        run = subprocess.run(args, capture_output=True, encoding="utf-8",
                             env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        if run.returncode:
            raise RuntimeError(run.stdout + run.stderr)
        return json.loads(run.stdout)

    cli("init")
    packet = cli("next")
    while packet["batch"]:
        reply = {}
        for slot in packet["slots"]:
            raw = slot["source"]
            if raw.startswith("Cross validation"):
                math, cite = re.findall(r"⟪R03:[^⟫]+⟫", raw)
                reply[slot["id"]] = f"交叉验证可能减少漂移。估计偏移为 {math} {cite}。"
            else:
                reply[slot["id"]] = TRANSLATIONS[raw]
        write(Path(packet["reply_path"]), reply)
        packet = cli("accept")["next"]
    audit, publication, verification = (cli(cmd) for cmd in ("review", "finalize", "verify"))
    output = root / "output"
    result = json.loads((output / "result.json").read_text(encoding="utf-8"))
    assert result == expected["result"], result
    assert (output / result["translation_path"]).read_text(encoding="utf-8") == expected["manuscript"]
    assert result["status"] == publication["status"] == verification["result_status"]
    assert verification["status"] == "success" and result["self_check"] == audit["self_check"]
    assert any(f["code"] == "HEDGING" and f.get("reviewed") for f in verification["warnings"])
    print(f"{name}: {result['status']}, {result['self_check']['translated_units']} accepted, verify=0")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--temp-parent", type=Path)
    args = parser.parse_args()
    expected = json.loads((HERE / "output" / "expected.json").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="r03-examples-", dir=args.temp_parent) as temporary:
        shared = expected["common"]
        for name in ("success", "partial"):
            sample = expected[name]
            fields = {**shared, **sample["result"]}
            fields["self_check"] = {**shared["self_check"], **sample["result"].get("self_check", {})}
            run_case(name, Path(temporary) / name, {**sample, "result": fields})
    print("Illustrative Examples A and B passed")


if __name__ == "__main__":
    main()
