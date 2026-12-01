# ILLUSTRATIVE EXAMPLE — NOT A FORMAL CASE OR ANSWER

这是自建演示。用途是说明怎么从材料取证、手写产物并检查结果。以下命令中 `$skill` 指 Skill 的绝对路径。

## 准备输入与索引

```bash
export PYTHONDONTWRITEBYTECODE=1
demo=$(mktemp -d /tmp/w09-example.XXXXXX)
mkdir -p "$demo/input" "$demo/work" "$demo/output"
cat >"$demo/input/task.md" <<'EOF'
为工程读者写一个短方法段，报告批大小和不能确认的运行条件。
EOF
cat >"$demo/input/config.yaml" <<'EOF'
batch_size: 16
EOF
cat >"$demo/input/run.log" <<'EOF'
batch_size=8
EOF
cat >"$demo/input/case.json" <<'EOF'
{
  "case_id": "illustrative-w09",
  "materials": ["config.yaml", "run.log"],
  "output_contract": {
    "direct_fields": {
      "title": "string",
      "format": {"const": "markdown"},
      "manuscript_path": {"type": "string"},
      "open_questions": {"type": "array", "minItems": 1}
    },
    "additionalProperties": false
  }
}
EOF
python3 "$skill/scripts/extract_exp_facts.py" \
  --case-json "$demo/input/case.json" --task-md "$demo/input/task.md" \
  --input-dir "$demo/input" --work-dir "$demo/work" --output-dir "$demo/output" \
  --init-checkpoint
```

索引有一组 `batch_size` 候选冲突，来自 `config.yaml:1` 和 `run.log:1`。两个文件都缺少可匹配的运行标识，因此实际采用的批大小保留待确认。

## 示意文稿与结果

下面两段为 **ILLUSTRATIVE EXAMPLE**。将短稿和结构化结果保存至独立目录。

```bash
cat >"$demo/output/methods_experiments.md" <<'EOF'
# 批处理设置

配置指定 `batch_size` 为 16（`config.yaml:1`），日志记录为 8（`run.log:1`）。
无法确认两条记录属于同一次运行，复现时的批大小为 **TBD / 待确认**。
EOF
cat >"$demo/output/result.json" <<'EOF'
{
  "case_id": "illustrative-w09",
  "status": "partial",
  "title": "批处理设置",
  "format": "markdown",
  "manuscript_path": "methods_experiments.md",
  "sources": [
    {"source_id": "S003", "anchor": "config.yaml:1", "kind": "observed_fact", "value": 16,
     "bytes": 15, "sha256": "746d067707147aa40030b501f34e363370bd970ba406216727f03cb1d59ee099"},
    {"source_id": "S004", "anchor": "run.log:1", "kind": "observed_fact", "value": 8,
     "bytes": 13, "sha256": "62db26f49e06d88ff6d38bef0a51f42d13ebc072603a9e80e7994c4e1dfb12b6"}
  ],
  "uncertainty": ["batch_size 冲突，实际生效值待确认。"],
  "change_records": [],
  "open_questions": ["请提供 run.log 对应的运行标识及生效配置快照。"]
}
EOF
python3 "$skill/scripts/verify_methods_exp.py" \
  --case-json "$demo/input/case.json" --work-dir "$demo/work" \
  --output-dir "$demo/output" --manuscript methods_experiments.md
```

示意报告中 `errors` 与 `contract_violations` 为空。科学审计仍会提示核查范围与覆盖。检查完文件后清理 `"$demo"`。
