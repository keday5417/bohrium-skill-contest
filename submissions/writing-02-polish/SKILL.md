---
name: academic-language-polisher
description: "Polish or rewrite Chinese or English academic manuscripts, abstracts, proposals and reviewer replies. Preserve claims, evidence and technical notation. Deliver editable text and sentence-level revisions. Use only for requested editing or rewriting. Answer literature questions without editing the manuscript."
---

# 学术语言润色

按指定读者、体裁、章节和语言修正学术表达。交付完整可编辑稿、逐句修改说明及证据边界。
范围外章节保留原文。只问论文内容、方法或结论时，直接回答问题。

## Harbor 准备

安装目录为 `/skills/weekly-skill`。先读 `/input/task.md` 和 `/input/case.json`，再查阅实际指定的稿件、
术语表、风格要求和事实底稿。核对材料身份、版本和原文位置。

~~~sh
mkdir -p /app/work /app/output
cd /app/work
SKILL=/skills/weekly-skill
python3 "$SKILL/scripts/analyze_manuscript.py" \
  --case-json /input/case.json --task-md /input/task.md \
  --work-dir /app/work --out-dir /app/output
~~~

- 有多个候选稿时核对任务，以 `--manuscript` 选择真实目标，可重复传入路径。辅助材料供查证。
- `manuscript_index.json` 提供字节数、SHA-256、原句、`sentence_id`、章节、行号、页码或 JSON 路径，
  以及数值、单位、引文、图表、公式、限定语、术语和缩写。按目标节或 ID 分批读取。
- 索引立即保存阶段性 `result.json`。有材料缺口时尽早交付可核实部分，用 `--partial` 并记录缺口。
- 大索引与中间稿留在 `/app/work`，最终产物放在 `/app/output`。
  预算为 64 次请求、900 秒、每次响应 16384 tokens。长稿分节处理并复用一份术语表。
- PDF 使用 `pdftotext` 提取并保留实际页号。发现错列、乱码、空页或断行时回看原件，
  必要时用已提供的 OCR 工具。PDF 来源输出可编辑文本，提取局限记入 `uncertainty`。

## 体裁与语域

| 体裁 | 编辑重点 |
| --- | --- |
| 期刊论文 | 依期刊统一语言变体和格式。方法列清动作与条件，结果贴近数值，讨论分清观察与解释。 |
| 学位论文 | 维持章级结构和术语、符号、交叉引用的全篇一致性，定义靠近首次使用。 |
| 基金申请书 | 分清已完成工作、拟检验假设与预期产出，以具体行动和验收条件表达计划。 |
| 审稿回复 | 逐项回应审稿意见，语气礼貌直接。引用真实改文，说明可查验的节、页或行号。 |
| 英文摘要 | 保留研究目的、设计、主要结果与结论边界，使用清晰主谓。 |

## 编辑与首读检查

1. 优先修复语法、搭配、标点和指代。根据目标语域调整时态、语态和句式。
2. 明确谁做了什么、条件是什么。拆名词堆叠和中式直译，必要时分句。
3. 首读时补齐原材料支持的先行词，将对话背景、编辑说明和过程批注放入修改记录。
4. 建立术语表。用材料支持的全称定义缩写，按要求在摘要和正文等独立阅读单元分别处理首次出现。
   学科异义和冲突写入 `uncertainty` 并标来源。
5. 优先直接的肯定句式，同时保留实质否定、例外、量词和适用条件。
6. 核对主体、方向、比较基准、限定强度及因果关系。保留数值精度、单位、符号、引用和图表指向。
   例如保持 `may` 表达的可能性，保持相关关系的原有口径。
7. 双语任务按相同 `sentence_id` 对齐，根据契约提供双语字段或可编辑配套稿，再逐行核对证据。
8. 对未报告、来源冲突或不可辨识的材料列出待确认项。把观察事实、作者推断和无法核查的内容写清。

按需阅读 [体裁与限定语指南](references/style_and_hedging_guide.md)。
操作见 [最小调用示例](examples/minimal_example.md)。

## 逐句修订

为每一处实质编辑记录以下字段，理由具体到词句。

- `sentence_id` 使用索引 ID。
- `original` 逐字复制对应原句。
- `revised` 写入改句，可拆分为多句。
- `edit_type` 标记语法、术语、语域、句式、指代或格式等类别。
- `reason` 说明具体修改及理由。

合并连续句时填写 `sentence_ids`，`original` 保留全部原句及原始间隔。
未列出的句子与间隔自动保留。用 `--revisions` 传入数组或含 `revisions` 的对象，可重复传入批次。
对象可同时提供 `uncertainty` 与 `result_fields`。术语表通过 `--glossary` 提供。
`--polished` 接收完整候选文件并给出对齐和机械差异说明。学术编辑理由优先使用句级 JSON。

根据实际 `output_contract` 补齐字段。通过 `result_fields` 或 `--contract-values` 填写
无法自动映射的契约字段。配套稿须有真实文件和对应路径。

## 交付与最终门禁

~~~sh
python3 "$SKILL/scripts/verify_polish.py" \
  --case-json /input/case.json --work-dir /app/work --out-dir /app/output \
  --revisions /app/work/revisions.json
python3 "$SKILL/scripts/verify_polish.py" \
  --case-json /input/case.json --work-dir /app/work --out-dir /app/output --verify-only
~~~

- `polished_manuscript.<ext>` 为可编辑全文，多篇稿按来源 ID 增加后缀。
- `revision_log.md` 为逐句说明，`polish_audit.json` 含不变量锚点和告警。
- `result.json` 保留 `case_id`、原始契约及必填字段，写入 `status`、`sources`、`uncertainty`、`change_records`。
  仅在契约要求时把全文或详细记录写入主 JSON。

退出 1 时检查 `errors[]` 或 `/app/work/polish_failed_audit.json`。修复契约字段、类型、`minItems`、
乱码、LaTeX 配对和意外改动的不变量。`warnings[]` 提示限定强度、否定、因果、术语、元话语和大幅改写。
回读警告项并记录需要作者判断的内容。

保存最后一版 `result.json` 后执行 `--verify-only`。修改稿件后重新装配和过门禁。
必填项、契约校验或产物验证失败时，状态应如实反映当前完成度。

独立模式将分析命令改为 `--input 稿件`，支持 `.md`、`.tex`、`.txt`、`.json`、`.pdf`。
两个脚本共用 `--work-dir` 与 `--out-dir`。需要 Python 3.9+。PDF 提取额外需要 Poppler。
