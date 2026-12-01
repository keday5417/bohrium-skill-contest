# Illustrative Example

这是可独立运行的示例。自建底稿描述通用的记录处理流程，示意产物用于演示调用和溯源。

## 准备输入并提取

在 Skill 根目录执行以下命令。

```bash
export PYTHONDONTWRITEBYTECODE=1
skill="$(pwd)"
demo="$(mktemp -d /tmp/w09-example.XXXXXX)"
mkdir -p "$demo/input" "$demo/work" "$demo/output"
cat >"$demo/input/task.md" <<'EOF'
为作者补写一段可编辑的方法说明，指出缺报的运行设置。
EOF
cat >"$demo/input/protocol.md" <<'EOF'
# 记录处理流程
先校验记录结构。通过校验的记录进入导出步骤。
EOF
cat >"$demo/input/config.yaml" <<'EOF'
validation:
  mode: strict
EOF
cat >"$demo/input/case.json" <<'EOF'
{
  "case_id": "illustrative-workflow",
  "materials": ["protocol.md", "config.yaml"],
  "output_contract": {
    "type": "object",
    "required": ["manuscript_path", "format"],
    "properties": {
      "manuscript_path": {"type": "string"},
      "format": {"const": "markdown"},
      "author_questions": {"type": "array", "items": {"type": "string"}}
    }
  }
}
EOF
python3 "$skill/scripts/extract_exp_pro.py" \
  --input-dir "$demo/input" --case-json "$demo/input/case.json" \
  --task-md "$demo/input/task.md" --work-dir "$demo/work"
```

查看 exp_outline.json 中的来源与候选。config.yaml 的第二行记录校验模式。材料未说明校验规则的版本、入口或执行命令。

## 保存示意稿件并校验

```bash
cat >"$demo/output/methods.md" <<'EOF'
# 记录校验与导出

首先以严格模式校验记录结构（config.yaml:2）。通过校验的记录进入导出步骤（protocol.md:2）。
校验规则版本及执行入口待作者确认。
EOF
cat >"$demo/output/result.json" <<'EOF'
{
  "case_id": "illustrative-workflow",
  "status": "partial",
  "format": "markdown",
  "manuscript_path": "methods.md",
  "sources": [
    {"claim": "校验模式", "anchor": "config.yaml:2"},
    {"claim": "步骤及导出条件", "anchor": "protocol.md:2"}
  ],
  "uncertainty": ["材料未给出校验规则版本及命令，影响复现。"],
  "change_records": [{"location": "记录校验与导出", "reason": "根据底稿新增步骤和确认项"}],
  "author_questions": ["请提供校验入口及其加载的规则文件版本。"]
}
EOF
python3 "$skill/scripts/verify_methods_pro.py" \
  --case-json "$demo/input/case.json" --work-dir "$demo/work" \
  --output-dir "$demo/output" --manuscript methods.md
cat "$demo/work/verify_report.json"
```

示意校验报告的 status 为 success，result_status 为 partial，errors 为空。warnings 可能提示覆盖或复现相关项。可编辑稿留在目录 output 中供检查。
