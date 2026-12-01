# 示例 / Illustrative Example

本示例使用本地流程占位说明覆盖完整接口。任务只要求将现有流程边界写清，没有参考文献或实验数字。将 `SKILL_DIR` 替换为本 Skill 的绝对路径。

## 输入与抽取

```sh
export PYTHONDONTWRITEBYTECODE=1
CASE_ROOT=$(mktemp -d /tmp/w08-example.XXXXXX)
mkdir "$CASE_ROOT/input" "$CASE_ROOT/output"
cat > "$CASE_ROOT/input/case.json" <<'JSON'
{
  "case_id": "illustrative-workflow",
  "materials": [{"path": "/input/notes.md"}],
  "output_contract": {
    "type": "object",
    "required": ["manuscript_path"],
    "properties": {"manuscript_path": {"type": "string", "format": "path"}}
  }
}
JSON
cat > "$CASE_ROOT/input/task.md" <<'TEXT'
用中文写一段可编辑的 Markdown 引言，交代校验开始前的条件，并明确拟研究问题。保留来源与修订记录。
TEXT
cat > "$CASE_ROOT/input/notes.md" <<'TEXT'
# 流程
现有流程从记录对齐开始。对齐完成后，再启动校验。
本稿打算讨论对齐未完成时哪些记录已经具备校验条件。
TEXT
python3 "$SKILL_DIR/scripts/extract_lit_pro.py" --case-json "$CASE_ROOT/input/case.json" \
  --task-md "$CASE_ROOT/input/task.md" --input-dir "$CASE_ROOT/input" --work-dir "$CASE_ROOT/work"
```

此时 `work/lit_digest.md` 可用于快速浏览。打开 `input/notes.md` 核对流程表述和第二行的定位，再写入稿件和结果。下方内容为写作者保存的示意输出。

## 可编辑文稿与示意结果

```sh
cat > "$CASE_ROOT/output/intro_related.md" <<'TEXT'
## 引言

现有流程在记录对齐后启动校验。在对齐尚未完成时，能否根据当前记录判断哪些输入已具备校验条件？本文讨论如何界定这部分输入。
TEXT
cat > "$CASE_ROOT/output/result.json" <<'JSON'
{
  "case_id": "illustrative-workflow",
  "status": "success",
  "manuscript_path": "intro_related.md",
  "sources": [
    {"claim": "现有流程的校验入口", "path": "/input/notes.md", "locator": "§ 流程，行 2"},
    {"claim": "拟研究问题", "path": "/input/notes.md", "locator": "§ 流程，行 3"}
  ],
  "uncertainty": [
    {"item": "可校验输入的判定依据", "impact": "当前稿件只陈述拟研究问题", "confirm_with": "设计稿中规定的输入条件"}
  ],
  "change_records": [
    {"location": "引言末两句", "reason": "区分现有流程与拟研究问题"}
  ]
}
JSON
python3 "$SKILL_DIR/scripts/verify_intro_pro.py" --case-json "$CASE_ROOT/input/case.json" \
  --work-dir "$CASE_ROOT/work" --output-dir "$CASE_ROOT/output" --manuscript intro_related.md
```

结果 `work/verify_report.json` 中可见 `"status": "success"`、`"passed": true`、`"files_checked": 1` 与空的 `errors`。关键词覆盖提示可能包含相关工作、对比矩阵或贡献。示例任务只写引言一段，因此这些提示只供复核。

## 两种错误的表现

- 将 `manuscript_path` 改为不存在的 `missing.md`，复跑且省略 `--manuscript`。报告含 `ARTIFACT_UNAVAILABLE` 并退出 1。将路径恢复为实际文件。
- 在稿末添加一个占位 Pandoc 引用键，复跑时 `warnings[]` 给出 `UNKNOWN_CITATION_KEY`，结构完整时仍退出 0。检查键对应的真实资料，或在无法证实时移除占位。
