# 最小调用示例

**ILLUSTRATIVE EXAMPLE — NOT FORMAL CASE OUTPUT**

从 Skill 根目录运行以下命令。`sample_output_illustrative.json` 展示 `result.json` 的字段类型。示例先从中取出 Agent 草稿所需字段；真实任务由 Agent 读取实际材料并填写这些字段。

```sh
demo=$(mktemp -d /tmp/r10-example.XXXXXX)
cat > "$demo/sensor.md" <<'PAPER'
# Sensor Offset Check

Publication type: technical report.

## 1 Setup

A bench probe read the same 10 fixed-temperature samples before and after offset calibration. The uncalibrated probe was the baseline.

The added mechanism was to subtract a fixed offset from the existing readout.

## 2 Results

The mean absolute error fell from 2.0 °C to 1.3 °C in these 10 measurements.

The authors report that ambient temperature was held fixed and that the effect under changing temperatures was not evaluated.

## References

[1] Bench test log, illustrative.
PAPER
PYTHONDONTWRITEBYTECODE=1 python3 scripts/extract_structure.py \
  --input "$demo/sensor.md" --work-dir "$demo/work" --out-dir "$demo/output"
PYTHONDONTWRITEBYTECODE=1 python3 - "$demo" <<'PY'
from pathlib import Path
import json
import sys

sample = json.loads(Path("examples/sample_output_illustrative.json").read_text(encoding="utf-8"))
fields = ("case_id", "status", "section_summaries", "paper_card", "knowledge_points")
draft = {key: sample[key] for key in fields}
(Path(sys.argv[1]) / "work/notes.json").write_text(
    json.dumps(draft, ensure_ascii=False), encoding="utf-8"
)
PY
PYTHONDONTWRITEBYTECODE=1 python3 scripts/build_and_verify_notes.py \
  --notes-json "$demo/work/notes.json" --work-dir "$demo/work" --out-dir "$demo/output"
PYTHONDONTWRITEBYTECODE=1 python3 scripts/build_and_verify_notes.py \
  --verify-only --work-dir "$demo/work" --out-dir "$demo/output"
```

`result.json` 的 `case_id` 为 `sensor`，两节按 Setup、Results 排列。 `structured_notes.md` 提供可读笔记，卡片与知识点有独立 JSON，且锚点使用行号定位。

使用 Harbor 形态时，将源文件与 `case.json`、`task.md` 放在同一输入目录。例如 `case.json` 可含以下字段，`task.md` 给出自己的范围和交付要求。分别传 `--case-json` 和 `--task-md` 取代 `--input`，在组装及核验时可同样传入 `--case-json`。草稿的 `case_id` 与案例标识保持一致。

```json
{
  "case_id": "sensor-harbor-demo",
  "materials": [{"path": "sensor.md", "filename": "Sensor report display name"}],
  "output_contract": {
    "direct_fields": {"title": "string", "section_summaries": "array"},
    "allOf": [{"properties": {"section_summaries": {"minItems": 2}}}]
  }
}
```
