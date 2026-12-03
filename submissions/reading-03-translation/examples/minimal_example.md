# Illustrative Example

示意案例翻译一段仪器校准材料。案例要求外置可编辑双语稿和一个统一术语表。以下命令从仓库根目录运行。`SKILL_DIR` 可改用本地 Skill 根目录，`DEMO_DIR` 可指定新测试目录。示意原文和两种语言都可以在命令内独立复核。

~~~bash
set -eu
export PYTHONDONTWRITEBYTECODE=1
SKILL_DIR="${SKILL_DIR:-$PWD/submissions/reading-03-translation}"
DEMO_DIR="${DEMO_DIR:-$(mktemp -d /tmp/translation-demo.XXXXXX)}"
mkdir -p "$DEMO_DIR/input" "$DEMO_DIR/work" "$DEMO_DIR/output"

cat > "$DEMO_DIR/input/notes.md" <<'SOURCE'
# Methods

At 5 °C, we observed no evidence of baseline drift. The confidence interval (CI) was [−0.20, 0.30] mV.
SOURCE

cat > "$DEMO_DIR/input/task.md" <<'TASK'
Translate the single Methods paragraph into Chinese. Supply an editable bilingual Markdown draft and a glossary.
TASK

cat > "$DEMO_DIR/input/case.json" <<'CASE'
{
  "case_id": "illustrative-minimal-cli",
  "materials": [{"path": "notes.md", "source_id": "notes"}],
  "output_contract": {
    "direct_fields": {"translation_path": "string", "glossary_path": "string"},
    "required_files": ["bilingual_translation.md", "glossary.json"]
  }
}
CASE

python3 "$SKILL_DIR/scripts/parse_source_pro.py" --case-json "$DEMO_DIR/input/case.json" \
  --work-dir "$DEMO_DIR/work"

cat > "$DEMO_DIR/output/bilingual_translation.md" <<'DRAFT'
# 方法

[l.3–3 | Methods]

> At 5 °C, we observed no evidence of baseline drift. The confidence interval (CI) was [−0.20, 0.30] mV.

在 5 °C 下，我们未观察到基线漂移的证据。置信区间（confidence interval, CI）为 [−0.20, 0.30] mV。
DRAFT

cat > "$DEMO_DIR/output/glossary.json" <<'TERMS'
{
  "entries": [
    {"source_term": "baseline drift", "target_term": "基线漂移", "anchor": "[l.3–3 | Methods]"},
    {"source_term": "confidence interval", "target_term": "置信区间", "anchor": "[l.3–3 | Methods]"}
  ]
}
TERMS

cat > "$DEMO_DIR/output/result.json" <<'RESULT'
{
  "case_id": "illustrative-minimal-cli",
  "status": "success",
  "translation_path": "bilingual_translation.md",
  "glossary_path": "glossary.json",
  "sources": [{"path": "notes.md", "anchor": "[l.3–3 | Methods]"}],
  "uncertainty": [],
  "change_records": []
}
RESULT

python3 "$SKILL_DIR/scripts/verify_translation_pro.py" --case-json "$DEMO_DIR/input/case.json" \
  --work-dir "$DEMO_DIR/work" --output-dir "$DEMO_DIR/output" --translation bilingual_translation.md
cat "$DEMO_DIR/work/verify_report.json"
~~~

## 示意核验结果

~~~json
{
  "errors": [],
  "warnings": [],
  "coverage": {
    "indexed_units": 1,
    "aligned_units": 1,
    "anchored_pages": []
  },
  "status": "success"
}
~~~

段落按原始文本的物理行定位。PDF 上用 `[p.N | Sec]`，同页同节有多段时在锚点后加 `¶N`。遇到错栏时用索引页框对照原页，用 `continues_to` 和 `continues_from` 复核语义衔接。正式案例中的字段、语言和范围以实际任务契约为准。
