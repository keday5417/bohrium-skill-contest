# 示例 / Illustrative Example

在独立目录准备下列输入。证据使用本 Skill 的真实审校手册，示例不含实验数据。

`input/task.md`

~~~markdown
按 GB/T 7714—2015 顺序编码检查稿件。交付 revised_manuscript.md、references_formatted.md，并记录论断来源和书目改动。
~~~

`input/case.json`

~~~json
{
  "case_id": "illustrative-citations",
  "manuscript": "draft.md",
  "source_files": ["citation_rubric_and_patterns.md"],
  "output_contract": {
    "required": ["manuscript", "references", "claim_checks", "bibliography_changes"],
    "properties": {
      "manuscript": {"type": "string", "artifact": "revised_manuscript.md"},
      "references": {"type": "string", "artifact": "references_formatted.md"},
      "claim_checks": {"type": "array"},
      "bibliography_changes": {"type": "array"}
    }
  }
}
~~~

`input/draft.md`

~~~markdown
# 引文整理说明

APA 7 的书目区分页范围和文章号 [4]。
尚待统计本次核验用时。

# 参考文献

[4] 论断审校与书目格式手册，citation_rubric_and_patterns.md
~~~

从独立目录调用，把变量 `SKILL_DIR` 设为本 Skill 的绝对路径。

~~~sh
cp "$SKILL_DIR/references/citation_rubric_and_patterns.md" input/
python3 "$SKILL_DIR/scripts/parse_citations_pro.py" --case-json input/case.json \
  --work-dir work --renumber
~~~

示意。工作台识别 [4]，重排为 [1]。打开手册的「四种输出的字段对照」核实页段和文章号，再按指定体例编辑。将编号更新后的可编辑稿保存为 `output/revised_manuscript.md`，实际核对后的书目保存为 `output/references_formatted.md`。记录未统计的用时。按 [内联 JSON 示例](../SKILL.md#示例字段和位置均为占位) 保存 `output/result.json`。

~~~sh
python3 "$SKILL_DIR/scripts/verify_citations_pro.py" --case-json input/case.json \
  --output-dir output --work-dir work
~~~

示意。报告可返回 `status: success`、退出 0，并提示待查的书目字段。成品示例维持 `partial`，用时仍待确认。
