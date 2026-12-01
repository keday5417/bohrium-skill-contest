# ILLUSTRATIVE EXAMPLE — NOT A FORMAL CASE OR ANSWER

这是虚构的验证流程，演示 DOI 缺失、脚注锚点和可复核的局部修改。将以下片段保存到独立工作目录中的同名文件，用所列命令调用。

## 输入

input/task.md

~~~md
按 GB/T 7714—2015 顺序编码完善稿件引用。保留脚注的实验条件及两个公开教学笔记。
~~~

input/case.json

~~~json
{
  "case_id": "illustrative-citations",
  "manuscript": "draft.md",
  "library": "library.bib",
  "evidence_files": ["teaching-evidence.txt"],
  "output_contract": {
    "required": ["manuscript", "references", "claim_checks"],
    "properties": {
      "manuscript": {"type": "string"},
      "references": {"type": "string"},
      "claim_checks": {"type": "array", "minItems": 2}
    }
  }
}
~~~

input/draft.md

~~~md
# 教学样例

重复三次[^setup]，使用蓝色样卡 A [4]。

[^setup]: 室温条件记在笔记附页 [7]。

# 参考文献

[4] Lin A. 样卡读数笔记[R]. 练习文档集, 2024.
[7] Rao B. 台架设置笔记[R]. 练习文档集, 2024.
~~~

input/library.bib

~~~bibtex
@techreport{sampleCard,
  author = {Lin, An},
  title = {样卡读数笔记},
  institution = {练习文档集},
  year = {2024}
}
@techreport{benchSetup,
  author = {Rao, Bo},
  title = {台架设置笔记},
  institution = {练习文档集},
  year = {2024}
}
~~~

input/teaching-evidence.txt

~~~text
样卡读数笔记 | 步骤 1 | 本练习取蓝色样卡 A。
台架设置笔记 | 附页 | 本练习在室温条件下进行。
~~~

## 调用与核查

~~~sh
python3 scripts/parse_citations_pro.py --case-json input/case.json --work-dir work
~~~

示意。工作台识别首现 [7, 4]，脚注定义在锚点被读到。用原稿的 [4] 与 [7] 条目核上下文，再看两份虚构笔记在证据文本中的定位。证据只直接支持样卡颜色和室温条件。重复次数是稿件作者声称的步骤，留在示例稿中并标为待核。原库与文末文本的作者写法有差异时，可以经人工消歧后选择两份笔记作最终条目。

## 示意输出

output/revised_manuscript.md

~~~md
# 教学样例

重复三次[^setup]，使用蓝色样卡 A [2]。

[^setup]: 室温条件见台架设置笔记 [1]。
~~~

output/references_formatted.md

~~~md
[1] RAO B. 台架设置笔记[R]. 练习文档集, 2024.
[2] LIN A. 样卡读数笔记[R]. 练习文档集, 2024.
~~~

output/result.json

~~~json
{
  "case_id": "illustrative-citations",
  "status": "partial",
  "manuscript": "revised_manuscript.md",
  "references": "references_formatted.md",
  "claim_checks": [
    {"claim": "蓝色样卡 A", "source_id": "notes", "locator": "步骤 1", "finding": "observed_fact"},
    {"claim": "室温条件", "source_id": "notes", "locator": "台架设置笔记附页", "finding": "observed_fact"}
  ],
  "sources": [{"source_id": "notes", "source": "teaching-evidence.txt"}],
  "uncertainty": [{"claim": "重复三次", "reason": "输入笔记未给出重复次数"}],
  "change_records": [{"old": [7, 4], "new": [1, 2], "reason": "脚注锚点位于样卡引文之前"}]
}
~~~

~~~sh
python3 scripts/verify_citations_pro.py --case-json input/case.json \
  --output-dir output --work-dir work
~~~

示意。门禁可返回退出 0，记首现 [1, 2] 并提示缺 DOI。状态仍为 partial，已知原因是证据未报告重复次数。只有实质核验和契约自查完成才显式保存 success 并执行最终门禁。
