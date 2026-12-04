# 示例 / Illustrative Example

本例的馆内标签资料、题录和稿件均为演示样本。从 Skill 根目录运行下列 Bash 命令。命令将副本和所有运行产物保存在新建的临时目录。

```bash
export PYTHONDONTWRITEBYTECODE=1
W08_SKILL="$PWD"
W08_EXAMPLE=$(mktemp -d /tmp/w08-example.XXXXXX)
mkdir -p "$W08_EXAMPLE/work"
cp -R "$W08_SKILL/examples/input" "$W08_EXAMPLE/input"
cp -R "$W08_SKILL/examples/output/sections" "$W08_EXAMPLE/work/sections"
cp "$W08_SKILL/examples/output/result.json" "$W08_EXAMPLE/work/delivery.json"

w08_extract() {
  python3 "$W08_SKILL/scripts/extract_lit_pro.py" "$@" \
    --input-dir "$W08_EXAMPLE/input" --work-dir "$W08_EXAMPLE/work" --output-dir "$W08_EXAMPLE/output"
}
w08_audit() {
  python3 "$W08_SKILL/scripts/audit_intro_related.py" "$@" \
    --input-dir "$W08_EXAMPLE/input" --work-dir "$W08_EXAMPLE/work" --output-dir "$W08_EXAMPLE/output"
}
w08_verify() {
  python3 "$W08_SKILL/scripts/verify_intro_pro.py" "$@" \
    --input-dir "$W08_EXAMPLE/input" --work-dir "$W08_EXAMPLE/work" --output-dir "$W08_EXAMPLE/output"
}

w08_extract probe
w08_extract read --section Literature --grep 'core|limitation' --range 1:8
w08_extract read --source paper_notes.txt --range 2:4
w08_verify deliver --payload "$W08_EXAMPLE/work/delivery.json" \
  --artifact sections/introduction.md=sections/introduction.md \
  --artifact sections/related_work.md=sections/related_work.md
w08_audit
w08_verify finalize
w08_verify verify > "$W08_EXAMPLE/work/verify_report.json"
sed -n '1,35p' "$W08_EXAMPLE/work/verify_report.json"
```

两个文献卡各有书目与方法说明。审计匹配 4 处正文引文、2 篇核心作品和 7 条逐字摘录。终审通过时，`status` 是 `success`，`files_checked` 是 2。案例的领域字段 `custom_extra` 在交付前后均保留。示意文件存放在 [输入](input/task.md) 与 [输出](output/result.json)。

若想验证审稿提示，可在临时稿件中去掉对某篇核心作品的全部正文引用，或修改一个 `quote` 字符，重跑审计，查看 `MISSING_CORE_CITATION` 或 `QUOTE_MISMATCH`。改稿后重跑审计才能得到与当前段落和台账匹配的摘要。使用结束后清除命令创建的临时目录。
