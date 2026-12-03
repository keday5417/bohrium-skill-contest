# 最小调用示例 / Illustrative Example

示例使用 RFC 8259 第 4 节。把下列内容保存到独立目录的 `input/`，再指定本 Skill 的绝对路径 `SKILL_DIR`。原文可在第 4 节定位。 [RFC 8259 §4 Objects](https://www.rfc-editor.org/rfc/rfc8259.html#section-4)

`input/task.md`

~~~markdown
按 IEEE 顺序编码核查结果交换段的引用。交付修订稿、独立书目、论断检查和修改记录。
~~~

`input/case.json`

~~~json
{
  "case_id": "illustrative-rfc8259",
  "manuscript": "draft.md",
  "source_files": ["rfc8259_excerpt.txt"],
  "output_contract": {
    "required": ["manuscript_path", "bibliography_path", "claim_checks"],
    "properties": {
      "manuscript_path": {"type": "string", "artifact": "revised_manuscript.md"},
      "bibliography_path": {"type": "string", "artifact": "references_formatted.md"},
      "claim_checks": {"type": "array"}
    }
  }
}
~~~

`input/rfc8259_excerpt.txt`

~~~text
T. Bray, Ed. The JavaScript Object Notation (JSON) Data Interchange Format.
RFC 8259, December 2017. DOI 10.17487/RFC8259.
§4 Objects
The names within an object SHOULD be unique.
~~~

`input/draft.md`

~~~markdown
# 结果交换

JSON 对象的成员名必须唯一。[4]

# References

[4] T. Bray, Ed., “The JavaScript Object Notation (JSON) Data Interchange Format,” RFC 8259, Dec. 2017, doi: 10.17487/RFC8259.
~~~

~~~sh
PYTHONDONTWRITEBYTECODE=1 python3 "$SKILL_DIR/scripts/parse_citations_pro.py" \
  --case-json input/case.json --work-dir work --renumber
~~~

示例的 `citation_outline.json` 将 [4] 指向原稿内嵌书目，反向索引含同一标记 ID。试排计划的 `old_to_new` 为 `{"4": 1}`。核对随例的第 4 节，将「必须」改为「应」，保留规范的语气。示例文件如下。

`output/revised_manuscript.md`

~~~markdown
# 结果交换

JSON 对象的成员名应保持唯一 [1]。
~~~

`output/references_formatted.md`

~~~markdown
[1] T. Bray, Ed., “The JavaScript Object Notation (JSON) Data Interchange Format,” RFC 8259, Dec. 2017, doi: 10.17487/RFC8259.
~~~

把 [Example A](../SKILL.md#example-a--success) 的 JSON 代码块存为 `output/result.json`。

~~~sh
PYTHONDONTWRITEBYTECODE=1 python3 "$SKILL_DIR/scripts/verify_citations_pro.py" \
  --case-json input/case.json --output-dir output --work-dir work
~~~

示意报告为 `status="success"`、退出 0。书目元数据的解析提示按原文题录复核。同一例稿若新增待核试验断言且报告正文缺失，可使用 [Example B](../SKILL.md#example-b--partial) 的记录方式。
