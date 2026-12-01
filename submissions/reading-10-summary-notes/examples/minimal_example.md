# 示例 / Illustrative Example

这组占位材料演示独立 CLI、契约字段和产物落盘。正文两行只标记章节与取证位置。输出 JSON 取自 [SKILL.md 的唯一接口示例](../SKILL.md#接口示例)。

从 Skill 根目录执行以下命令。

```sh
export PYTHONDONTWRITEBYTECODE=1
DEMO_ROOT=$(mktemp -d "${TMPDIR:-/tmp}/notes-demo.XXXXXX")
mkdir -p "$DEMO_ROOT/input" "$DEMO_ROOT/output"
cat > "$DEMO_ROOT/input/case.json" <<'CASE'
{
  "case_id": "illustrative-interface",
  "materials": [{"source_id":"S1","path":"paper.md"}],
  "output_contract": {
    "type": "object",
    "required": ["case_id", "status", "sources", "uncertainty", "change_records", "artifacts",
      "section_notes", "paper_card", "quantitative_comparison", "limitations", "knowledge_points"],
    "properties": {
      "case_id": {"const":"illustrative-interface"},
      "status": {"enum":["partial","success"]},
      "sources":{"type":"array"}, "uncertainty":{"type":"array"}, "change_records":{"type":"array"},
      "artifacts": {"type":"object","required":["structured_notes"],
        "properties":{"structured_notes":{"const":"structured_notes.md"}}},
      "section_notes":{"type":"array"}, "paper_card":{"type":"object"},
      "quantitative_comparison":{"type":"array"}, "limitations":{"type":"object"},
      "knowledge_points":{"type":"array"}
    }
  }
}
CASE
cat > "$DEMO_ROOT/input/task.md" <<'TASK'
以给定两行占位材料演示章节定位和交付接口，记录无可复核测量材料的状态。
TASK
cat > "$DEMO_ROOT/input/paper.md" <<'PAPER'
## 〈原节名〉
〈原始取证位置占位〉
PAPER
python3 scripts/parse_paper_pro.py --case-json "$DEMO_ROOT/input/case.json" --work-dir "$DEMO_ROOT/work"

cat > "$DEMO_ROOT/output/structured_notes.md" <<'NOTES'
# 接口占位示例

## 〈原节名〉 <!-- section: S1:s001 -->

已定位示例章节 [S1 L1]。定量取证位置为占位文本 [S1 L2]。

## 五问论文卡片

示例的研究问题、已有方法、核心改动和关键证据使用 JSON 占位字段。
定量对照暂无原始值，见 [S1 L2]。

- author_acknowledged、reader_observed、unverified_hypothesis 为限制来源字段。
- open_verification_questions 保存待核查问题。

## 可检索知识点

词条使用示例 JSON 字段，节标题的精确定位为 [S1 L1]。
NOTES
python3 - "$DEMO_ROOT" <<'PY'
import json
from pathlib import Path
import sys

skill = Path("SKILL.md").read_text(encoding="utf-8")
example = json.loads(skill.split("```json\n", 1)[1].split("\n```", 1)[0])
output = Path(sys.argv[1]) / "output/result.json"
output.write_text(json.dumps(example, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY
python3 scripts/verify_notes_pro.py --case-json "$DEMO_ROOT/input/case.json" \
  --work-dir "$DEMO_ROOT/work" --output-dir "$DEMO_ROOT/output"
```

预期门禁输出含 `"status":"success"`、`"errors":[]`。结果本身保留 `"status":"partial"`，对应材料范围。查看 `work/contract_summary.json` 的必填键与文件名、`work/clean_paper.md` 的 `[S1 L1]` 锚点，再核对 `work/verify_report.json`。改动原始 ID 会触发硬错误，删除可选正文要点会给复查警告。
