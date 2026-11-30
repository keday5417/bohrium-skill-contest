# 字段与结构

## 原文索引

| 字段 | 内容 |
| --- | --- |
| `case_id`、`output_contract`、`inputs` | Harbor 输入原样标识、契约与 case/task 指纹。独立模式使用第一个材料的文件名干。 |
| `sources[]` | `source_id`、实际 `path`、`filename`、`format`、`bytes`、`sha256`、`metadata`、`metadata_basis`、`extraction_status`。PDF 额外记录 `page_count` 和逐页信息。 |
| `metadata` | `title`、`authors`（按材料给出的顺序）、`year`、`doi`、`version`、`publication_identity`。无法据源确认的值为 `null`。稿本身份依据出版印记、显式标记或结构化元数据，避免使用文件修改日期和前人 DOI。 |
| `sections[]`、`paragraphs[]` | 章节和证据文本。段落含 `source_id`、`section_id`、`paragraph_index`、`locator`、`page`、`bbox`、`kind`、`extraction_method`、`text`、`sentences[]`。段落序号从 1 起，在节内计数。PDF/MD/TXT 句子用 `::sN` 后缀。JSON 句子用独立的 `json-sentence:{pointer}::sN` 命名，避免与字段本身的 Pointer 冲突。句子带 `sentence_index` 及其在段落中的代码点偏移。 |
| 页和位置 | PDF 页为 1 起算的物理页，`bbox` 为提取出的 `[x0,y0,x1,y1]` 页坐标，句子坐标覆盖其相交原文行。MD/TXT 用 `#Lx-Ly`；JSON 用 RFC 6901 形式的 JSON Pointer，根值用 `$` 表示。非 PDF 的 `page` 和 `bbox` 为 `null`。检测到的 PDF 表格含行和单元格锚点及坐标。行中的制表符按提取列拼接，表格标识、行号、列号和单元格锚点可在索引的 `table` 对象回查。 |
| `issues[]` | 工具、输入、页或定位问题。包含 `blocking: true` 时，已有锚点仍可用于部分结果。 |

证据引文在索引 `text` 中逐字连续匹配。PDF 的物理换行以空格衔接，可保留行尾连字符。MD/TXT 的换行统一为 LF。JSON 引用解码后字段内容。索引偏移以 Unicode 代码点计数，采用从零开始、左闭右开的区间。

## 草稿

草稿是 JSON 对象。建议显式包含 `case_id`，可传 `source_index_sha256` 以保证在相同代次索引上组装。

| 字段 | 内容 |
| --- | --- |
| `assertions[]` | 每条含唯一 `id`、单一 `statement`、非空 `subject`、`relation`、`object`、`confidence`（`high`、`medium`、`low`）、`confidence_basis`、`evidence[]`。可选 `conditions` 和 `qualifiers` 为对象，建议使用稳定的条件键。 |
| `custom_relation` | 当 `relation` 为 `custom_relation` 时使用 `name`、`basis`、`subject`、`object` 声明扩展。最后两项描述角色，同名扩展在全草稿中共享定义。 |
| `evidence[]` | 含 `source_id`、`locator`、`evidence_quote`、`evidence_type` 和 `attribution`，PDF 同时必填物理 `page`。其余定位字段从索引回填。重复子串显式给 `char_start`，偏移相对于所选锚点。 |
| 证据附注 | `indirect_inference` 必填 `inference_basis`。`cited_prior_work` 必填在锚点所在段落出现的逐字 `citation`，或另给同源的 `citation_locator`。使用连续两句时必填 `context_basis`。OCR、定位表格行或单元格及公式须给 `visual_review`，说明查了哪个原始视觉位置。 |
| `conflicts[]` | `assertion_ids` 为两条既有断言的 ID，`basis` 解释争议。已知反向关系映射归一后自动检查，要求相同主体、客体、条件和限定字段下的相反关系有显式记录。 |
| `uncertainty`、`change_records` | 可选数组。用对象记录问题、依据、下一核查位置和编辑操作。 |
| `status` | 默认为 `success`，需有断言并通过验证。`partial` 表示有未覆盖项，`unverifiable` 或 `refused` 表示没有可发布的断言，须提供原因。 |
| `report_notes` | 可选 Markdown 审阅笔记。相对链接以输出目录解释。 |
| `result_fields`（亦可用 `contract_fields`）、`artifacts` | 补充契约声明的业务字段和扩展产物。两种字段映射的同名键须一致。扩展产物是一条路径或带 `path` 的对象，可以位于输出或工作目录且必须真实存在。相对路径依次按输出、工作目录解析，禁止 `..` 与越界链接。核心产物文件名固定。 |

同一声明中的多个独立主句、过长断言、过长证据、无依据的类型或关系、重复主张和未登记冲突触发门禁。语义上等价的术语或条件请先人工对齐，避免仅靠字符串去重。证据类型和置信度分别描述原文是否直接陈述与当前核查的把握。

## 输出与绑定

- `result.json` 保留 `case_id`、`status`、`sources`、`uncertainty`、`change_records`、`source_index_sha256`、`nanopublications`、`conflicts` 和 `artifacts`。契约可额外声明 `assertions`、`claims`、`records` 作为主结果别名，或声明平铺 `evidence` 和核心产物路径。其他业务字段由 `result_fields` 或 `contract_fields` 补齐。
- 契约组合支持直接字段、字段包装层、`properties`、`required`、`allOf`、`type`、`items`、`minItems`、`const`、`enum` 和 `additionalProperties`。布尔值和数字分别比较。封闭根契约只写入允许字段。Harbor 的五个公共字段须在封闭声明中可用，工作目录的 `source_index_binding.json` 独立保留索引指纹。检查点用空值表示暂缺字段。未知约束报告错误并阻止成功，避免无声忽略。
- `nanopublications.json` 带来源、标准化断言和草稿附加字段。每条 `provenance` 自动绑定对应来源清单，`pubinfo` 绑定来源 ID 与 SHA-256。内容标识 `nanopub_id` 基于绑定后的断言内容，稳定复跑时保持一致。
- `nanopublications.trig` 每条的 `#Head` 声明 `np:Nanopublication` 并链接 `#assertion`、`#provenance`、`#pubinfo`。断言图含 RDF 关系和文字陈述，来源图使用 `prov:wasDerivedFrom` 连接证据、原论文及哈希，发布图保留置信度、冲突和生成工具。省略缺失元数据三元组，JSON 保留 `null`。
- `nanopub_report.md` 供逐条审阅。`nanopub_audit.json` 记录门禁通过情况、问题和计数，`semantic_review` 按断言 ID 给出中文复合句和纯数值引文的逐条复核提醒。纯核验读取原始输入、准备阶段索引、最终结果和四个产物，重算锚点、三元组及内容绑定。
