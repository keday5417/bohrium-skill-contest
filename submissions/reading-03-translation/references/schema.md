# 输入、双语对齐与审计字段

## 准备输入

| 入口 | 字段与行为 |
|---|---|
| Harbor | `case.json` 的 `case_id` 原样保留，`output_contract` 用于字段投影和门禁校验。读入同目录 `task.md`，Agent 用其中的任务描述明确翻译范围与目标语。 |
| 材料 | `materials`、`documents`、`files`、`attachments` 等可以是路径、列表或对象。显式绝对路径按原路径解析，显式相对路径以案例目录为基准。`path`、`file`、本地 `file:` URI 或带路径分隔符的声明失效时报告材料缺失。无显式路径时可用唯一的展示文件名定位。材料可提供唯一 `source_id`。 |
| Standalone | `--input FILE --source-lang en\|zh\|auto --target-lang zh\|en --out-dir DIR`，`case_id` 取文件主名。默认在输出目录保存工作文件，可用 `--work-dir` 指定。 |
| 文本 | UTF-8 TXT 和 Markdown，以空行为段界。Markdown 标题、管道表格、数学块独立分单元。JSON 可传字符串、数组或包含 `title`、`abstract`、`paragraphs`、`sections` 等的对象。文本记录可提供 `source_text` 或 `text` 与 `kind`。 |
| 语言 | Harbor 支持 `source_lang`、`target_lang`、`source_language`、`target_language` 及常见中英文语言值。CLI 优先。未指定目标时可用原文主语言推断中英互译方向，Agent 对照任务确认。 |
| 选段 | `--pages 2-4` 表示物理页 2 到 4，`--section` 可重复且与 `--unit-id` 取交集。页范围改变后重新读取单元编号。 |

## 准备产物

`translation_units.json` 对象包含 `case_id`、语言、范围、`sources`、`issues`、`output_contract` 和 `units`。每份实际读取的材料在 `sources` 中以 `source_id` 绑定本地路径、十六进制 `sha256` 和整数 `bytes`。每条 `units` 记录具有下列字段。

| 字段 | 类型与含义 |
|---|---|
| `unit_id`、`source_id` | 字符串。相同输入、页范围与提取条件下稳定。使用完整 ID 匹配译文。 |
| `paragraph_index` | 从 1 起的源内单元顺序，含标题和图注等。按节筛选时保留提取阶段编号。 |
| `section`、`kind` | 字符串。类别为 `title`、`heading`、`abstract`、`paragraph`、`caption`、`table_header`、`table_row`、`formula`、`reference`、`metadata`、`footnote`、`code`。 |
| `source_text`、`source_sentences` | 原文文本与句子数组。可用句子数组复核句意与译法依据。 |
| `page`、`page_end`、`physical_anchors` | PDF 物理页从 1 起，`page_end` 在续接时出现。锚点包含物理页、栏和坐标框。印刷标签如存在另存 `printed_page`。TXT、Markdown、JSON 使用段号定位。 |
| `cross_page_merged`、`cross_column_merged` | 布尔值。第二项在检测到续接时提供。先看锚点，必要时核对续接前后的原始版面。 |
| `translation_rationale_needed` | 布尔值，标记重点解释单元。每条已提交译文仍需非空 `rationale`。 |
| `extraction_confidence` | 0 到 1 的规则分数。OCR 上限是 0.65。 |
| `source_lang`、`source_fragment`、`normalizations` | 逐单元语言判断、范围边缘的残句标记、断行形态修复记录。 |

`glossary_draft.json` 提供带出现单元和频数的候选。`protected_tokens.json` 以 `unit_id` 为键，每类标记保留 `raw` 和可比较的 `key`。类别分别为数值与单位、数值比较符及正负误差符、公式、文献引用、图表/公式/章节编号、DOI、URL。计数检查接受编号标签与月份本地化（如 `Fig. 2` 对应 `图2`）及部分空白和全半角变化。数值精度、符号、单位、公式和编号按原文保留。

## 翻译批次和术语锁定

批次文件可用 JSON 数组或 `{"translations":[...]}`。按准备顺序保存。每条填写：

| 字段 | 值 |
|---|---|
| `unit_id` | 从准备产物取值。定位由脚本复制，提供的额外定位字段必须吻合。 |
| `translation` | 目标译文字符串，彻底未译可填 `null`。 |
| `translation_state` | `translated`（默认）、`preserved`（原样保留公式、代码、参考书目、元数据、表行、脚注或已为目标语的内容）、`unresolved`。 |
| `rationale` | 源句与译文之间的具体选择，可注明代词指向、单位原样保留或译名含义。 |
| `uncertainty` | 可选字符串数组。每项填写无法确认的片段与接管方法，有未决项时结果为 `partial`。 |
| `qualifier_reviews` | 可选字典，键为审计中 `cue`，值解释如何依据具体原句确认极性、强度或限定范围。警告记录审阅内容，未审核警告保持待处理。 |

术语表为对象 `{"locked": true, "entries": [...]}`。每条使用 `source_term`、`target_term`，可附 `source_variants`、`forbidden_targets`（字符串数组）、`acronym`、`acronym_target` 和 `reason`。未给 `acronym_target` 时缩写原样保留。原文和译文均先选最长匹配，重叠字符只计入一项，再按单元核对次数。词义依语境变化时，可用更具体的原词组或在译文中统一表述。没有需要锁定的术语时可以提交空 `entries`。原文与译文比较采用词面规则，仍需阅读语境核对术语实际所指。

若发现无法挂到某个译文单元的缺口，例如一页中只有公式图像而文字层没有公式，写入工作目录的 `source_notes.json`，或通过 `--source-notes` 指定。文件为对象数组，每项包含 `source_id` 和 `detail`，有物理页时可加 `page`。组装会把这些缺口记入审计、不确定性和接管项，保留 `partial`。

## 交付和契约

- `bilingual_alignment.json` 定位与准备单元一致，每条增补 `translation`、`translation_state`、`rationale`、`qualifier_reviews` 和 `translation_uncertainty`。Markdown 同步展示每条单元、原文、译文与依据。未译显示 `⟦未译 / UNTRANSLATED⟧`，暂存译文使用 `unresolved` 并标出待查部分。
- `glossary.json` 是组装时使用的锁定快照。`translation_audit.json` 包含输入错误、审计错误、警告、定位、计数、来源指纹和准备/产物摘要。`SENTENCE_REVIEW` 提醒对多项数值、同年不同作者、多条引文或多处否定做人工逐句回查。只读门禁复查最终文件、准备记录和磁盘原文件。门禁通过为 0，存在硬性缺口或文件不一致为 1。
- `result.json` 包含 `case_id`、`status`、`sources`、`uncertainty`、`change_records`、`handoff_points` 及所有案例字段。常见字段如 `title`、`abstract`、`translations` 和 `glossary` 从已组装内容投影。可用 `--contract-values` 提供案例专用字段。译文集合接受有序数组或以 `unit_id` 为键的映射，每条记录须显式提供 `unit_id` 和逐字一致的译文。PDF 记录还须给出原单元的 `source_id` 和 `page`，如原单元有 `page_end` 也须保留。
- 支持直接字段映射、`direct_fields` 包装、字段名列表、`properties`、`required`、`allOf`、`items`、`type`、`enum`、`const` 和 `minItems`。混合契约中的类型声明可与 `properties`、`allOf` 同时使用，包装键展开为其中的声明字段。契约未填字段保留空位。必填空字符串或空值、数量约束失败以及 `oneOf`、`$ref` 等未支持的关键字会记录路径并阻止成功状态。
