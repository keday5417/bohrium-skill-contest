# 字段与锚点

## 输入与索引

| 文件或入口 | 内容 |
| --- | --- |
| `case.json`、`task.md` | 保留原始 `case_id` 和 `output_contract`。材料声明优先使用 `path`、`file`、`local_path`、`uri` 等本地定位符。只有缺少显式路径时才用展示名匹配唯一真实文件。 |
| `--input` | 单份本地 `.pdf`、`.md`、`.txt` 或 `.json`，大小写后缀均可。以文件名主干为独立模式标识。 |
| `section_skeleton.json` | 工作索引含 `inputs`、`sources`、`sections`、`paragraphs`、`scope`、`issues`、`diagnostics` 和原始契约。 |
| `sources` | `source_id`、路径、格式、字节数、SHA-256、可识别的标题和摘要，PDF 另有物理 `page_count`。`publication_identity` 给出稿本类型、DOI、arXiv 线索和带定位的原文证据。 |
| `sections` | 按检测到的原文顺序，保留标题、原编号、层级、父 ID 和章节角色。无标题正文允许独立定位区，前置材料单列。默认摘要及正文分节需要摘要，参考文献、致谢、基金等后置资料保留索引。 |
| `paragraphs` | 按章编号的原文证据单元，包括正文、题注、公式、脚注和参考文献。表格可能附候选网格，图表浮动布局与正文引用位置可能不同。 |

索引可能超过单条响应预算。从目录定位，分节读取原文单元。

```sh
python3 - /app/work/section_skeleton.json source-1 s003 <<'PY'
import json
import sys
from pathlib import Path

index = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
for unit in index["paragraphs"]:
    if (unit["source_id"], unit["section_id"]) == tuple(sys.argv[2:]):
        print(unit["paragraph_index"], unit.get("page"), unit["locator"], unit["text"])
PY
```

一个锚点最少含 `source_id`（字符串）、`section_id`（字符串）、`paragraph_index`（整数）。`0` 指章节标题，正文单元从 `1` 起。例如 `{"source_id":"source-1","section_id":"s002","paragraph_index":1,"page":3}`。PDF 的 `page` 为 1 起计的物理页，省略时由索引补全。文本或结构化 JSON 使用行范围或 JSON Pointer，省略 `page`。可附 `locator`、`bbox`、`native_id`、`kind`、`label` 和 `quote`，已填写的定位值须与索引相符。引文采用按空格和 Unicode 归一核对的短片段。有正文、图表或公式的章节摘要须至少引用一条对应的实质证据，可引用该节或其分节。标题锚点用于定位标题和记录原文空节。

## Agent 草稿 `notes.json`

根对象含 `section_summaries`、`paper_card`、`knowledge_points`；多篇时用 `additional_paper_cards` 装其余卡片。可提供 `case_id`、`status`、经原文校对的 `title`、`abstract`、`uncertainty`、`change_records`、`handoff_points` 和 `contract_fields`。锚点使用 `anchors` 数组。

| 对象 | 字段 |
| --- | --- |
| 章节摘要项 | `source_id`、`section_id`、`summary`、`transition`、`evidence_level`、`anchors`。同章多条关键主张时引用多个单元。组装时从索引填入 `section_title`、`section_number`、`section_level` 和 `parent_section_id`。 |
| 论文卡片 | `source_id`、`research_question`、`data_conditions`、`prior_methods`、`method_mechanisms`、`key_experiments`、`conclusions`、`limitations`、`open_verification_questions`。 |
| `research_question` | `description`、`input`、`failure_phenomenon`、`impact`、`anchors`。 |
| `data_conditions` | `data`、`conditions`、`sample_size`、`period`、`anchors`。 |
| `prior_methods[]` | `assumption`、`mechanism_gap`、`anchors`。原文无可定位的先前方法可用空数组，并记录原因。 |
| `method_mechanisms` | `existing_components` 和 `new_mechanisms` 各是陈述数组。没有新增机制时保留相应空数组。 |
| `key_experiments[]` | `question`、`data_source`、`baseline`、`evaluation_unit`、`metric`、`budget`、`result`、`reason_selected`、`anchors`。用字符串保留数值、单位、口径和上下文。 |
| `conclusions[]` | 陈述对象及非空 `preconditions` 字符串数组。 |
| `limitations` | 三个陈述数组。 `author_acknowledged` 引用作者表述（`observed_fact`），`reader_observed` 记录直接核查的事实或带推导的判断（`observed_fact` 或 `inference`），`unverified_hypothesis` 标为 `unverified_or_missing`。无条目用 `[]`。 |
| `open_verification_questions[]` | `text`、`anchors`。写出从材料中出现的具体待核查问题。 |
| 知识点项 | `term`、`aliases` 字符串数组、`definition`、`context`、`kind`（`concept`、`variable`、`method`、`finding`、`condition`）、`evidence_level`、`anchors`。 |

陈述对象含 `text`、`evidence_level`、`anchors`。推断和待核查项另含 `reasoning`，简述线索与判断边界。必填信息原文未报告时，用说明性的字符串与锚点记录已查范围，必要时在 `uncertainty` 补充结构化原因。 `context` 要写可区分的领域、数据集或测量条件。同口径、同词义的规范词与缩写由程序归并，定义、类别或依据不同会阻止定稿并要求复核。

## 契约与输出

- 契约支持直接字段映射、`direct_fields` 等包装、字段名数组、`properties`、`required`、`allOf`、`items`、`type`、`minItems`、`enum`、`const` 和 `additionalProperties`。即使有外层注解，也保留显式声明的 `format`、`notes` 等同名结果字段。 `enum` 和 `const` 依 JSON 值比较，布尔值与数字分开。待填声明字段保留 `null` 或嵌套字段空位。遇到未支持的关键字会保留诊断并阻止成功状态。
- 标准字段直接在草稿根提供。额外字段在 `contract_fields` 中按契约原名和结构提供。对这些字段中的关键结论，由 Agent 按题目要求附证据和不确定性。统一的来源与状态字段由脚本维护。
- 契约声明的产物子字段放在 `contract_fields.artifacts`，例如 `{"evidence_json":"evidence.json"}`。契约可按名称声明或用 `additionalProperties` 显式允许扩展。四个内建产物的键和文件名由脚本维护，`artifacts` 的约束也要允许这些固定键。扩展字段登记已有产物或元数据，按题目要求将额外文件实际写入输出目录。
- 输出目录含 `result.json`、`structured_notes.md`、`paper_card.json`（主论文卡片）、`knowledge_points.json`（数组）、`notes_verification.json`。多篇卡片可在 Markdown 和 `result.json` 的 `additional_paper_cards` 阅读。
- 组装与纯核验遇到结构断言错误退出 1。声称成功却有缺项时，组装留存诚实结果并拒绝定稿。明确标记的部分结果可通过门禁，前提是已填写字段可核验、缺项和接管点已披露。纯核验检查磁盘上的结果、报告、索引、输入指纹及各产物；修改后重新组装。
- Markdown 的本地文件与图片链接以产物目录为相对基准。引用式链接及常见 HTML 图片、文件链接也核查目标是否存在。代码中的示例链接无需文件，HTTP、HTTPS 和 mailto 目标无需联网验证。引用块中的代码围栏须在同一引用层级闭合。
