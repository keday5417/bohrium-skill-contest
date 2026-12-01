# 学术语言润色 v3.0

用于中文、英文或双语的期刊论文、学位论文、基金申请书、审稿回复和摘要。交付编辑后的完整文本、可定位的逐句修改记录，以及原材料缺口。运行 Agent 负责理解证据、编辑、回读和落盘。脚本负责建立工作台和验收已保存的结果。

## 安装与运行

将这七个文件原样复制到技能目录。Harbor 会将技能安装到 `/skills/weekly-skill` 并提供 `/input/case.json`、任务说明和实际材料。独立运行需要 Python 3.9 或更高版本，文本和 JSON 功能使用标准库。PDF 优先使用系统 Poppler 的 `pdftotext`，否则尝试已安装的 PyMuPDF（`fitz`）。DOCX 提取需要可选的 `python-docx`。依赖缺失时，可用具备可复核页码或段落锚点的文本副本完成相应部分，并说明提取方式。工具不进行 OCR。

在任意普通工作目录中，按照 [最小调用示例](examples/minimal_example.md) 准备案例及稿件。`$SKILL` 指本技能根目录。现有案例 JSON 可显式传给两个工具，本地材料传 `--input`。两个工具的默认工作目录均为 `/app/work`，可指定任意可写工作目录，`/app/output` 和 `/input` 及其子目录除外，解析后指向这两处的别名也会拒绝。工作台应作为该案例的专用工作目录。

~~~sh
PYTHONDONTWRITEBYTECODE=1 python3 "$SKILL/scripts/analyze_manuscript_pro.py" \
  --case-json case.json --task-md task.md --input draft.md \
  --reference terminology.md --term 'sampling rate' --work-dir work
# Agent reads the source, edits it, and saves the manuscript and result.json to output/.
PYTHONDONTWRITEBYTECODE=1 python3 "$SKILL/scripts/verify_polish_pro.py" \
  --case-json case.json --work-dir work --out-dir output --polished output/polished.md
~~~

分析器还支持独立 `--input draft.md`，以及可重复的 `--input`、`--reference` 和 `--term`。在案例模式省略 `--input` 时尝试发现明确标为稿件的本地文件和内嵌文本。遇到路径不明、多个版本或案例有多个材料时，请先读任务并显式传实际目标。`--task-md`、`--reference` 记录文件指纹，Agent 仍需读取它们。若契约内容只在运行案例中提供，以实际案例字段为准。

## 工作台与来源

| 文件 | 如何使用 |
| --- | --- |
| `manuscript_workbench.md` | 浏览来源角色、缩写位置、段落与句子摘录及首读线索。按段落挑选原稿内容，回看精确位置。 |
| `invariants.json` | 查实际来源指纹、句 ID、行号或 PDF 页、JSON 键路径、DOCX 逻辑段落/表格位置、精确原句和锁定项。 |
| `verify_report.json` | 每次验证的 `passed`、`errors[]`、`warnings[]`。需要复核的文字改动到本次报告定位。 |

`source_id` 在本次同序输入中可复用，以文件名称、相对路径映射和 SHA-256 关联原件。内嵌材料的指纹对应提取字符串的 UTF-8 字节，案例来源另有整份文件的指纹。文本行号属于源文件，PDF 和 JSON 的行号分别相对于页或相应文本叶。格子索引采用逻辑表、行、列。句偏移基于当前文本块的字符，端点为左闭右开。标题和围栏可在原件中核对。保留完整原文件用于编辑，保持围栏、脚注和未纳入正文索引的结构。

数字清单记录原始数字、单位、书写值、小数位和科学计数法指数。引用和公式保留词形。限定、因果和否定记录匹配词及附近上下文，供人工核对作用域。术语账以明确输入的 `--term`、复用词和原文疑似定义作为候选。大小写缩写和英文首字母长形均需用材料核实，词形命中和数量是线索。手动确认章、摘要与图注各自的首现。PDF 的错列、公式字形、重复页眉与脚注，以及 DOCX 修订标记、文本框、页眉、公式、嵌套表格和合并单元格都需要回原件。

## 已保存的结果

将可编辑稿放入结果目录。正文格式由题目指定，必要时同步交付双语对照、术语账、审稿回复或可视预览。在 `result.json` 声明 `case_id`、`status`、`sources`、`uncertainty`、`change_records` 和输入契约要求的其他字段。契约允许时可镜像原 `output_contract`。逐句编辑记录写实际原句、落盘改句和理由。属于来源和改动的证据放在记录里，稿件应能独立交付。

`--result` 可指定结果 JSON。`--out-dir` 默认为 `/app/output`。在该默认目录下省略 `--case-json` 时读取 `/input/case.json`。独立模式可使用本地 `--out-dir`，缺省案例时只校验运行字段和已声明产物。声明的产物路径相对于结果 JSON 的目录，也可使用该目录内的绝对路径。产物清单支持字符串、路径对象、数组和以产物名为键的映射，路径对象使用 `path`、`file_path`、`relative_path` 等字段。契约层的 `artifacts`、`output_artifacts`、`deliverables`、`files` 可列需要存在的文件。结果层可列实际产物。

脚本支持字段清单、直接字段映射和常用 JSON Schema 形式（可通过 `schema`、`json_schema` 或 `result_schema` 封装）。校验字段是否存在、类型、嵌套属性和数组项、常量、枚举及常见上下界。表述更复杂的契约以原始声明执行，并用对应规范人工验证。`verify_report.json` 报告中的契约错误需要阅读细节。标准布尔与数字在数值类型、`const`、`enum` 和标识比较中都区分。

## 验收边界

退出码 1 表示存在硬门禁错误。JSON、契约、标识、声明文件、乱码及 Markdown 围栏和 LaTeX 环境配对在硬门禁内。退出码 0 表示硬门禁通过，仍须回读 `warnings[]`。验证器在工作目录写报告，稿件及结果由 Agent 保存。命令用法和工作区不可用属于工具运行错误。

逐句记录中的原句与改句可做逐条词形比较。分析工作台为单篇原稿且可选定唯一稿件时，再做全文检查。多稿可分别建立工作台后配对检查。双语、多个衍生产物、文字表格或纯 JSON 正文的对齐由编辑者直接复核。机器提示能指出词形变化，归属、有效数字、否定作用域、格式等义和术语含义需要按原句和来源确认。格式修改经原任务许可且证据项保持时，在记录中写清依据。

最终成功状态由编辑者复核后写入。自动通过可以同时伴有编辑警告，所有警告都应结合稿件处理。关于质量、返修成本与增益的复核方式见 [同材料对照](references/self_eval_benchmark.md)。
