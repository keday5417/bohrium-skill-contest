# 最小调用示例

**ILLUSTRATIVE EXAMPLE — NOT A FORMAL CASE OR ANSWER**

这个教学样例只演示 CLI 路径、编号和结果格式。短稿、库及证据文字均为虚构。

## 输入目录 `demo/in/`

`case.json`

```json
{
  "case_id": "illustrative-example",
  "inputs": {"manuscript": "draft.md", "bibliography": ["refs.bib"]},
  "citation_style": "IEEE",
  "output_contract": {
    "required": ["revised_manuscript", "references_formatted"],
    "properties": {
      "revised_manuscript": {"type": "string"},
      "references_formatted": {"type": "string"}
    }
  }
}
```

`task.md`

```markdown
Add an IEEE citation for the example instruction using evidence.md. Keep the manuscript editable.
```

`draft.md`

```markdown
Write down the reviewer decision for each page.
```

`refs.bib`

```bibtex
@article{lin2020,
  author = {Lin, Mei},
  title = {Annotation practice},
  journal = {Example Journal},
  year = {2020},
  pages = {8--13}
}
```

`evidence.md`

```markdown
# Annotation practice — illustrative excerpt, page 8
Record the reviewer decision for each page before proceeding.
```

## 调用和示意输出

从提交目录执行以下命令，然后实际打开源材料和候选。扫描得到 1 条原始记录和 1 条候选。阶段 `result.json` 的状态为 `partial`，索引中的证据文件是 `s5`。

```sh
python3 scripts/inspect_citations.py --case-json demo/in/case.json \
  --work-dir demo/work --output-dir demo/out --source demo/in/evidence.md \
  --init-checkpoint
```

在 `demo/out/revised_manuscript.md` 保存可编辑正文。

```markdown
Write down the reviewer decision for each page [1].
```

在 `demo/out/references_formatted.md` 保存文献表。

```markdown
# References
[1] M. Lin, “Annotation practice,” Example Journal, pp. 8--13, 2020.
```

核对这组教学材料之后，在 `demo/out/result.json` 保存以下结果。实际运行时把索引中的 SHA-256、字节数作为出处属性保留，并按实际契约组织证据。

```json
{
  "case_id": "illustrative-example",
  "status": "success",
  "revised_manuscript": "revised_manuscript.md",
  "references_formatted": "references_formatted.md",
  "sources": [{"source_id": "s5", "path": "in/evidence.md", "source_location": "p. 8"}],
  "uncertainty": ["The illustrative input supplies no DOI."],
  "change_records": [{
    "manuscript_line": 1,
    "citation": "[1]",
    "ref_id": "lin2020",
    "evidence_state": "observed_fact",
    "source_id": "s5",
    "source_location": "p. 8, instruction sentence"
  }]
}
```

```sh
python3 scripts/verify_citations.py --case-json demo/in/case.json \
  --work-dir demo/work --output-dir demo/out
```

预期退出 `0`，报告中编号集合为 `[1]`。书目缺 DOI 提示可留在 `warnings[]`。正文改成 `[9]` 后会提示孤引、文末未引条目及首次出现乱序；契约要求的文件被删去则退出 `1`。
