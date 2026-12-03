# ILLUSTRATIVE EXAMPLE — NOT A FORMAL CASE OR ANSWER

以下使用虚构的仪器校准记录演示本地 Mode。所有输入、译文和结果仅供接口演示。选取一个可写的空目录做练习，设置 DEMO_DIR 为这个目录。从本 Skill 根目录执行代码块，或把 SKILL_DIR 指向 Skill 根目录。需要 Python 3.9+，Markdown 输入只使用标准库。

案例要求把一段方法说明和一张表译成简体中文。译名在正文与表格统一，条件中的 only、否定的作用域、数字精度、公式与引用随原文保存。本例人为给出译稿和审校理由，实际运行由 Agent 读源文后产出。

~~~bash
set -eu
export PYTHONDONTWRITEBYTECODE=1
: "${DEMO_DIR:?Set DEMO_DIR to an empty writable directory}"
skill_dir="${SKILL_DIR:-.}"
mkdir -p "$DEMO_DIR/input" "$DEMO_DIR/work" "$DEMO_DIR/output"

cat > "$DEMO_DIR/input/note.md" <<'MARKDOWN'
# Calibration

Only the reference tube was tested at 2.50 mg. No increase was observed under setting B [4]. The index was $I=x_1/x_0$.

| Tube | Mass |
| --- | --- |
| Reference tube | 2.50 mg |
MARKDOWN

cat > "$DEMO_DIR/input/task.md" <<'MARKDOWN'
Translate note.md from English to Simplified Chinese, including the heading and
table. Use “参照管” for reference tube. Preserve the test condition, polarity,
precision, equation and citation. This is an illustrative local input.
MARKDOWN

cat > "$DEMO_DIR/input/case.json" <<'JSON'
{
  "case_id": "illustrative-calibration",
  "translation_direction": "English → Simplified Chinese",
  "materials": [{"source_id": "S01", "path": "note.md"}],
  "output_contract": {
    "required": ["title", "format", "outputs", "coverage_record"],
    "properties": {
      "title": {"type": "string"},
      "format": {"const": "bilingual"},
      "outputs": {"type": "array", "minItems": 2, "items": {"type": "string"}},
      "coverage_record": {
        "type": "object",
        "required": ["translated", "untranslated", "excluded"],
        "properties": {
          "translated": {"type": "array", "items": {"type": "string"}},
          "untranslated": {"type": "array", "items": {"type": "string"}},
          "excluded": {"type": "array", "items": {"type": "string"}}
        }
      },
      "glossary": {"type": "object"},
      "alignment": {"type": "array", "items": {"type": "object"}}
    }
  }
}
JSON

python3 "$skill_dir/scripts/parse_source_pro.py" --case-json "$DEMO_DIR/input/case.json" --work-dir "$DEMO_DIR/work"

python3 - "$DEMO_DIR" <<'PY'
import json
from pathlib import Path
import sys
d = Path(sys.argv[1])
outline = json.loads((d / "work/source_outline.json").read_text(encoding="utf-8"))
checkpoint = {
    "case_id": outline["case_id"],
    "title": "校准",
    "format": "bilingual",
    "status": "partial",
    "sources": outline["sources"],
    "uncertainty": ["Illustrative draft pending review"],
    "change_records": [{"action": "source_extraction", "detail": "Indexed original Markdown lines."}],
    "outputs": [],
    "coverage_record": {"translated": [], "untranslated": [u["unit_id"] for u in outline["units"]], "excluded": []}
}
(d / "output/result.json").write_text(json.dumps(checkpoint, ensure_ascii=False, indent=2), encoding="utf-8")
PY

cat > "$DEMO_DIR/output/bilingual_translation.md" <<'MARKDOWN'
# ILLUSTRATIVE EXAMPLE — NOT A FORMAL CASE OR ANSWER

## S01-U0001

**原文**

# Calibration

**译文**

# 校准

**依据**

[S01, line 1] observed_fact。标题与校准实验的范围相同。

## S01-U0002

**原文**

Only the reference tube was tested at 2.50 mg. No increase was observed under setting B [4]. The index was $I=x_1/x_0$.

**译文**

仅对参照管在 2.50 mg 下进行了测试。在设置 B 下未观察到升高 [4]。指数为 $I=x_1/x_0$。

**依据**

[S01, line 3] observed_fact。Only 限定接受测试的管，“未观察到”保留观测否定，设置与引文留在相应结论中。

## S01-U0003

**原文**

| Tube | Mass |
| --- | --- |
| Reference tube | 2.50 mg |

**译文**

| 管 | 质量 |
| --- | --- |
| 参照管 | 2.50 mg |

**依据**

[S01, lines 5–7] observed_fact。保持表头与数据行的两列，参照管与正文对齐。
MARKDOWN

cat > "$DEMO_DIR/output/glossary.json" <<'JSON'
{
  "entries": [{
    "source_term": "reference tube",
    "target_term": "参照管",
    "first_anchor": "[S01, line 3]",
    "basis": "本示例任务指定译名。"
  }]
}
JSON

python3 - "$DEMO_DIR" <<'PY'
import json
from pathlib import Path
import sys
d = Path(sys.argv[1])
p = d / "output/result.json"
r = json.loads(p.read_text(encoding="utf-8"))
r.update(outputs=["bilingual_translation.md", "glossary.json"],
         coverage_record={"translated": ["S01-U0001", "S01-U0002", "S01-U0003"],
                          "untranslated": [], "excluded": []}, uncertainty=[])
r["change_records"].append({"action": "translate", "detail": "Aligned heading, paragraph and table."})
p.write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")
PY

python3 "$skill_dir/scripts/verify_translation_pro.py" --case-json "$DEMO_DIR/input/case.json" \
  --work-dir "$DEMO_DIR/work" --output-dir "$DEMO_DIR/output"

# 仅为此固定虚构示例确认已逐条审校的摘录、译文和依据。
python3 - "$DEMO_DIR" <<'PY'
import json
from pathlib import Path
import sys
d = Path(sys.argv[1])
qa = json.loads((d / "work/verify_report.json").read_text(encoding="utf-8"))
assert qa == {"status": "success", "errors": [], "warnings": [], "coverage": {"expected": 3, "translated": 3}}, qa
p = d / "output/result.json"
r = json.loads(p.read_text(encoding="utf-8"))
r["status"] = "success"
r["change_records"].append({"action": "source_review", "detail": "Reviewed terms, scope, number, formula, citation and table."})
p.write_text(json.dumps(r, ensure_ascii=False, indent=2), encoding="utf-8")
PY

python3 "$skill_dir/scripts/verify_translation_pro.py" --case-json "$DEMO_DIR/input/case.json" \
  --work-dir "$DEMO_DIR/work" --output-dir "$DEMO_DIR/output"
~~~

## 示例输出与自查

source_outline.json 包含同一来源的三个连续 ID，分别定位第 1、3、5–7 行。来源 SHA-256 和字节数由实际文件计算。第 2 个单元的保护标记包括 2.50 mg、[4] 和公式。第 3 个单元的表体维持原行列布局。

换成自己的 PDF 时可直接沿用解析命令。默认 `--auto-ocr` 只在低文字页触发，`--no-auto-ocr` 可关闭。查看 Markdown 单元旁的 `[p.N]`、`bbox` 和 `extraction=ocr`，并在索引中复核词框。若单元标注 `continues_to`，按该 ID 找后段，再用后段的 `continues_from` 验证回指。各侧保留自己的页码与 ID。本示例输入是 Markdown，其锚点为行号。

另外两份工作区产物显示取自案例的目标语向和顶层必填键，以及按标题及后续单元排列的批次。门禁报告应为以下结构。译稿实际覆盖和原文核对完成后，result.json 的 status 为 success。术语与句义仍应由真实案例的译者回源确认。

~~~json
{
  "status": "success",
  "errors": [],
  "warnings": [],
  "coverage": {"expected": 3, "translated": 3}
}
~~~

若要复验词面告警，可把正文译文中的 2.50 mg 改成 2.5 mg，保留原文和表格。再次运行门禁，受保护标记缺失会出现在对应 unit_id 的 warnings 中，命令退出 0。恢复原小数精度后再跑门禁。实际任务中发现需更改的内容时，同步复核覆盖、原文和最终结果状态。
