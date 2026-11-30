# 输入和产物字典

## 调用

| 参数 | 含义 |
| --- | --- |
| `--pdf PATH` | Standalone 输入。以文件名主干为 case_id |
| `--case-json PATH` | Harbor 输入。读取 JSON 原值并保留 case_id |
| `--task-md PATH` | 指向任务说明，默认取 case.json 同级 task.md。脚本读取，Agent 解释并完成任务特有指令 |
| `--out-dir PATH` | 产物目录 |
| `--work-dir PATH` | OCR 临时目录。Harbor 默认 /app/work，本机默认输出目录 |
| `--ocr-lang LANG[+LANG]` | Tesseract 语言组合，默认优先使用已安装的 eng |
| `--time-budget SECONDS` | 脚本软时限，默认 480 秒。原生依赖的进程内调用以页为检查粒度 |

材料字段识别 `pdf_path`、`pdf_paths`、`pdf`、`input_files`、`materials`、`documents`、`files`、`artifacts` 等及其嵌套对象。路径可为绝对路径或相对 case.json 所在目录。材料对象给出 `path`、`file` 或 `uri` 等定位字段时，`filename`、`name`、`display_name` 等只用于展示。可读取本地路径及 `file:` URI，其他 URI 仅尝试匹配输入目录内已挂载的同名 PDF。声明路径缺失时按唯一同名 PDF 找回，仍有缺失或同名歧义会记录。无声明时递归读取目录内实际发现的 PDF。多份 PDF 独立保留坐标和物理页码，输出按材料顺序分配 `doc1`、`doc2` 等来源 ID。

契约支持字段名数组、直接字段映射、`required_fields`、`fields`、`schema` 等包装。直接映射中的 `title` 可以声明为 `string`，JSON Schema 节点上的 `title` 用于描述模式。支持 JSON Schema 的 `properties`、`required`、`allOf`、`type`、`items`、`minItems`、`enum` 和 `const`。`allOf` 的各分支共同生效，重复字段保留各分支约束。R01 的必填字段需有内容，`null`、空白字符串、空数组和空对象均视为未填，`0` 与 `false` 视为有效值。

需要阅读或人工核查的语义字段保留为 `null`，有对象子字段时保留子字段结构，标注 `UNRESOLVED_CONTRACT_FIELD`。类型冲突与其他约束缺口分别记录为 `CONTRACT_TYPE_CONFLICT` 和 `CONTRACT_CONSTRAINT_UNMET`。验证器允许带对应缺口记录的非成功结果，仍要求所有声明字段存在。对 `$ref`、`anyOf`、`oneOf` 等超出实现范围的节点，报告 `UNSUPPORTED_CONTRACT_NODE`、节点路径及关键字。保留能验证的原文证据与字段，带契约告警的结果以非成功状态通过一致性核查。

## 产物

| 文件 | 内容 |
| --- | --- |
| `result.json` | 最终主结果。必含 case_id、status、document_summary、sections、tables、equations、figures、footnotes、references、headers_footers、sources、uncertainty、change_records、handoff_points。保留契约要求的字段 |
| `parsed_document.json` | 按 `source_id` 分组的页面、正文段落、元信息、章节、表格、公式、图表题注、脚注、参考文献及页眉页脚。是可查询的底稿 |
| `parsed_document.md` | 每个物理页的可读正文及可定位的图表与公式。脚注、参考文献和页眉页脚独立显示。注释包含区块 ID |
| `tables.json` | 独立表格索引，含逐页片段、二维值与单元格证据，以及续表关联组 |
| `quality_report.json` | 原始 output_contract、运行阶段、页级字形和 OCR 指标、引擎回退记录、需接管位置 |
| `verification_report.json` | `verify_parse.py` 写入，记录通过状态、错误、未解决的契约字段、契约告警、来源覆盖和可选基线对照 |

`status` 取 `success`、`partial`、`unverifiable` 或 `refused`。解析器退出码 0 表示成功写出结果，包括已说明的异常状态。退出码 2 表示调用或写入失败。验证器退出码 0 表示一致性通过，1 表示发现严重问题或无法读写校验产物。

`document_summary` 记录文档数、页数和逐文档元信息。题名、作者、单位、摘要是带提取依据的候选项。 `sources` 记录文件名、原始路径、SHA-256、页数和实际提取引擎。 `uncertainty` 与 `handoff_points` 的条目有 `code`、`detail`，可加来源 ID、页码、区块 ID 或相关字段。 `change_records` 记录阶段、处理范围和 Agent 核查变更。

## 来源锚点

每个可定位文本、章节、表格、单元格、公式、题注、脚注和参考文献使用同一组字段。

| 字段 | 含义 |
| --- | --- |
| `source_id` | 与 `sources[]` 对应 |
| `page` | 从 1 开始的 PDF 物理页码。渲染时使用这个值 |
| `printed_page` | 来源印刷页码或 PDF 显式页标签。未知时为 null |
| `column` | `full`、`left`、`right` 或从 1 开始的 `col_k` |
| `bbox` | `[x0,y0,x1,y1]`，PDF 点，视觉页左上角为原点，y 向下。文字兜底无法定位时为 null 且明确标记 |
| `block_id` | 来源、物理页及元素索引。作为同一次输出内的交叉引用 |
| `extraction_method` | 实际引擎或网格方法 |
| `confidence` | 0 到 1 的启发式可靠程度。OCR 行分数来自 Tesseract 词分数 |

校验会检查所有 JSON 产物中的 `page`，包括任务自定义的短证据引用和 `tables.json` 单元格。页码按各自 PDF 单独计数。简写引用可继承上层 `source_id`，只有一份来源时可省略。多份来源时用 `source_id` 或完整的 `block_id` 明确出处。

`pages[].zones` 记录局部栏区和实际沟槽，`reading_order` 引用按栏排序的正文与章节，`element_order` 加入同页图表与公式。段落的 `raw_lines` 保留原始行和边界，`normalizations` 显示断词变更，`possible_continuation_of` 是待复核的跨页段落关系。章节有 `parent_id` 和 `level`，参考文献以 `anchors` 记录页或栏延续的原文片段。公式以 `raw_fragments` 保存字形文本、逐词坐标及可用字体信息，`possible_script` 标记由大小和位置推断的上下标。图的主锚点是题注，部分图另有 `associated_plot_text` 锚点。

`tables[].rows` 是二维结果，`cells` 含同形锚点，空白或合并占位可为 null。缺少格线依据时，`span_candidates` 记录需复核的合并或多级表头。原生有格线的表格提供按几何推导的 `rowspan`、`colspan`。同一 `table_group` 的片段保留各自页码和网格，`continuation_of` 指向上一片段，校核列义及重复表头后再合并。 `caption_only` 只报告题注和待核验位置，`structured` 表示已得到候选网格。
