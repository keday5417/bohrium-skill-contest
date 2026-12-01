# ILLUSTRATIVE EXAMPLE — NOT A FORMAL CASE OR ANSWER

以下独立示例演示交叉引用、来源锚点和收敛构建。数字为虚构夹具。需要含 article 类及默认字体的 TeX 发行版，编译与 Poppler QA 均使用实际工具。

```sh
export PYTHONDONTWRITEBYTECODE=1
SKILL=/skills/weekly-skill  # 本地使用时改为 Skill 所在目录
DEMO=$(mktemp -d /tmp/latex-skill-example.XXXXXX)
mkdir -p "$DEMO/input" "$DEMO/work/project/sections"
cat > "$DEMO/input/task.md" <<'TASK'
Render the fictional specimen note with an introduction pointing to the Findings section.
Retain the stated value and unit.
TASK
cat > "$DEMO/input/case.json" <<'CASE'
{
  "case_id": "illustrative",
  "materials": ["work/project/main.tex", "work/project/sections/findings.tex"],
  "output_contract": {
    "properties": {"artifacts": {"type": "array", "items": {"type": "string"}, "minItems": 1}},
    "required": ["artifacts"]
  }
}
CASE
cat > "$DEMO/work/project/main.tex" <<'MAIN'
\documentclass{article}
\begin{document}
See Section~\ref{sec:findings} for the measured length.
\input{sections/findings.tex}
\end{document}
MAIN
cat > "$DEMO/work/project/sections/findings.tex" <<'SECTION'
\section{Findings}\label{sec:findings}
The specimen measured \(12\,\mathrm{mm}\).
SECTION

python3 "$SKILL/scripts/latex_build.py" --case-json "$DEMO/input/case.json" \
  --task-md "$DEMO/input/task.md" --work-dir "$DEMO/work" --output-dir "$DEMO/output" \
  --init-checkpoint --baseline
python3 "$SKILL/scripts/latex_build.py" --work-dir "$DEMO/work" --output-dir "$DEMO/output"
```

查看 work/baseline_manifest.json 与 output/build_manifest.json。第二次运行发布包含实际材料的项目快照，默认从 main.tex 构建。审阅已生成的 PDF 和预览。只有编译及任务要求均已满足时才使用下方成功形态。如果模板或工具缺失，按实际情况填写状态与待核查原因，产物数组只引用实际文件。

```json
{
  "case_id": "illustrative",
  "status": "success",
  "artifacts": ["project/main.tex", "project/sections/findings.tex", "compiled.pdf", "build_manifest.json"],
  "sources": [
    {
      "source_id": "findings",
      "path": "work/project/sections/findings.tex",
      "location": "line 2",
      "evidence_state": "observed_fact",
      "target": "project/sections/findings.tex#sec:findings",
      "value": "12 mm"
    }
  ],
  "uncertainty": [],
  "change_records": [
    {
      "location": "project/main.tex:3",
      "before": "Introduction draft",
      "after": "Cross-reference to sec:findings",
      "reason": "Connect the introduction to the stated measurement"
    }
  ]
}
```

上面的 JSON 为示意。实际运行时保留所用材料指纹和实际编辑差异。把完整定稿保存为 output/result.json，再执行以下命令。

```sh
python3 "$SKILL/scripts/verify_latex_delivery.py" --case-json "$DEMO/input/case.json" \
  --work-dir "$DEMO/work" --output-dir "$DEMO/output"
```

对应的示意门禁结果为 `{"errors":[],"warnings":[],"passed":true}`。查阅产物后可删除本例 mktemp 创建的目录。
