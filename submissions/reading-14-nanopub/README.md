# 原子科研断言与 Nanopublication v3.0

此 Skill 面向需要逐条返回原文的科研阅读。它标定来源、定位最小充分引文、保留范围与不确定性，并根据运行时案例契约交付结构化断言。科学判断由执行阅读的 Agent 做出。两个 Python 入口提供可复跑的提取与只读核验。

## 调用

| 环境 | 材料与契约 | 工作产物 | 最终产物 |
| --- | --- | --- | --- |
| Harbor | 读取 `/input/task.md`、`/input/case.json`，按真实挂载位置显式列出材料 | `/app/work/clean_paper.md`、`/app/work/source_outline.json`、`/app/work/verify_report.json` | Agent 保存 `/app/output/result.json` 和契约要求的其他交付件 |
| 独立 CLI | `--input FILE [FILE ...]` 接受 PDF、Markdown、TXT、JSON 或 XML。可传本地 `--case-json`、`--task-md` | 由 `--work-dir` 指定。保留输入/最终输出目录供各自所有者管理 | 用 [最小示例](examples/minimal_example.md) 生成可验证的示意结果 |

Windows 用户可在 WSL 中使用示例 shell。脚本兼容 Python 3.9。Markdown、TXT、JSON、XML 和限定形态的 RDF 仅需标准库。PDF 依序尝试 PyMuPDF（`fitz`）、pdfplumber、Poppler 的 `pdftotext -bbox-layout`。需要 PDF 支持时至少准备其中之一。扫描页进一步用 `pdftoppm` 和 Tesseract，OCR 用 Tesseract 默认语言。RDF 优先使用 rdflib。独立部署可用 `python3 -m pip install PyMuPDF pdfplumber rdflib`，按解释器选择兼容版本。系统工具由系统包管理器提供。Harbor 以容器实有工具为准，当前 Skill 随附文件可自包含读取。

```sh
python3 scripts/parse_nanopub_pro.py --case-json "$CASE" --task-md "$TASK" \
  --work-dir "$WORK" --input "$DOC"
python3 scripts/verify_nanopub_pro.py --case-json "$CASE" --source-outline "$WORK/source_outline.json" \
  --result "$RESULT" --work-dir "$WORK"
python3 scripts/parse_nanopub_pro.py --validate-rdf "$RDF"
```

解析命令报告 `ok`、来源数和锚点数。有锚时返回 0，具体缺口见索引的 `issues`。结果校验器保留原交付文件，在 `--work-dir` 写入 `verify_report.json` 并向 stdout 输出同一 JSON。工作目录默认是 `/app/work`，本地调用可指定其他目录。保护 `/input` 和 `/app/output` 及其子树。CLI 用法错误返回 2。

## 工作索引字段

| 字段 | 使用方法 |
| --- | --- |
| `version`、`case_id`、`input_hashes` | 索引版本、原始标识和 case/task 字节哈希。独立预览可省略 case/task。提供同一 case 的索引可核对证据。 |
| `sources[].source_id`、`file`、`format` | 源 ID 按命令参数顺序分配，保留文件名与类型。保存索引后沿用该顺序，重建时复核源映射。 |
| `bytes`、`sha256` | 实际文件的字节数与内容指纹。相同哈希可提示同字节副本。正式版与预印本分别核查。 |
| `issues`、`pages` | 来源提取警告，以及 PDF 的物理页、使用的后端和检测到的表格数。 |
| `anchors[].locator`、`text`、`kind` | 真实锚点、可匹配原文与类型。Markdown/TXT 使用 `L1` 等实际行号。JSON 使用 RFC 6901 JSON Pointer，空串是根。XML 使用局部名与同级序号的路径，`native_id` 保存有值的 XML ID。 |
| PDF `page`、`bbox`、`method` | `p2:l3` 对应物理第 2 页的第 3 个重排文本行。bbox 用后端页坐标。引文跨行时提交多个锚，其顺序回原页复核。 |
| PDF `p2:t1:r3`、`cells`、`table_method` | 表的行锚。文本以制表符保留列边界，Markdown 用竖线显示。`native` 表示后端识别，`alignment_candidate` 表示位置候选。都要回原页确认表头、行列、脚注。 |
| PDF `p2:ocr3`、`page` | OCR 行锚与页号。候选仅供导航，逐字回原页确认，视觉信息写入证据。 |

PDF 分栏策略寻找复现的中部栏间空隙，再在通栏内容之间按列读。重复对齐且含数值的三列以上内容可以形成候选表。多级表头、曲线读数、混合图文、跨页表和行距特殊的版式需要原页复核。字符问题在索引以 `text_encoding_review` 标注。遇到空页、缺工具、OCR 无法辨认或格式读失败，优先保留已核对部分并登记受影响位置。

## 最终结果与断言字段

`case_id` 原样保留。公开契约字段为 `status`、`sources`、`uncertainty` 和 `change_records`，后三者默认用数组，若输入契约指定其他类型则按实际声明。将结果填入输入规定的字段，并按契约约束组合其他产物。用 `success` 表示任务覆盖、科学复核与机器门禁均通过。缺口尚在时，记录具体待核查内容及其范围。

| 字段 | 数据与核查 |
| --- | --- |
| `id`、`statement` | 每条唯一且在修订中可追踪的 ID 和可独立判断的单句陈述。 |
| `subject`、`relation`、`object` | 非空的实体角色、受控谓词与对象。自定义关系同时给 `custom_relation.name`、`subject`、`object` 和 `basis`。 |
| `conditions`、`qualifiers` | 保存影响断言成立的范围与口径，例如对照、样本、时间、方法以及统计限定。有显式空值时在不确定项给原因。 |
| `confidence`、`confidence_basis` | `high`、`medium`、`low` 和可复核依据。依据来自当前证据质量、条件完整性与冲突情况。 |
| `evidence[]` | 包含 `source_id`、`locator`、逐字 `evidence_quote`、`evidence_type`、`attribution`。PDF 同时提供物理 `page`，有 XML 原生 ID 时可另记。 |
| 证据附加项 | 重复出现的引文使用零起算的 `char_start`。推论必填 `inference_basis`。转述保留原 `citation`，跨锚用 `citation_locator`。表格和 OCR 的 `visual_review` 应记录实际回查。 |
| `sources[]` | 证据记录引用的源 ID 必须可在结果与索引两端找到，SHA-256 和字节数相同。同步记录可核实的题名、作者、年份、DOI、出版身份、版本及元数据依据。缺失项在不确定性说明。 |
| 冲突与变更记录 | 契约提供 `conflicts` 时用其记录涉及的断言 ID 和比对依据，否则在允许的审阅记录项中保留。每次重大修订写入原断言对应的变更识别符与依据。 |

硬门禁返回 1 并将诊断写入 `errors[]`。检查严格 JSON、重复键、`case_id`、四个公开运行时字段、原始契约、声明产物、U+FFFD、PUA 与 CID 乱码。声明产物可用 `artifacts`、`output_files` 或 `claims_path` 等输出路径字段，支持文件路径字符串或含 `path` 的描述符。相对路径以最终结果所在目录为基准。只有显式传入 `--rdf` 时检查四图语法和结构。

契约门禁支持字段列表、字段包装、直接字段及 JSON Schema 的 `properties`、`required`、`type`、`items`、`minItems`、`maxItems`、`const`、`enum`、`allOf`、`additionalProperties`、`patternProperties` 及常用长度和数值界限。数字和布尔值分别比较，包括嵌套的 `const`、`enum`。未实现的契约关键词会提示覆盖缺口，需按原始契约复核。

QA 自动发现 `assertions`、`nanopublications`、`claims` 和 `records` 的列表，也扫描已声明的 JSON 产物。自定义容器可用 `--assertions-key` 指定。可选的 `--source-outline` 默认读取工作目录的 `source_outline.json`。可选的 `--review-json` 接受规范 `assertions`、`sources` 和绑定最终结果字节的 `result_sha256`。审阅文件或索引不可用时发出提示。

无结构或契约错误时返回 0，JSON 含 `ok: true`、空 `errors[]` 和可读 `warnings[]`。未发现断言、关系词、引文偏移、置信度、归属、视觉复核、页码和来源哈希提示都属于 QA。按材料核实这些线索。对于封闭契约，保留其字段形态，按实际材料补证据或记录不确定性。

## RDF 与能力边界

按需要导出 TriG 或 JSON-LD。RDF 门禁核验四个非空命名图之间的连接、类型、唯一性和出处引用。每条断言对应的来源、引文、定位和版本仍须人工核对。当前内容 ID 可用本地 URN。若案例要求签名、Trusty URI 或特定词表，按案例要求另行生成并检验。[Nanopublication Guidelines](https://nanopub.net/docs/guidelines/)

rdflib 未安装时，TriG 回退支持命名图、绝对 IRI、声明的前缀、`a`、分号/逗号、常规双引号字面量与数字或布尔字面量。JSON-LD 回退支持展开的 `@id`、`@graph`、`@type`、`@value`，也支持顶层简单内联前缀对象。离线校验限制远程上下文和导入。文件内声明基址的相对 IRI、图内空白节点、RDF 集合及复杂内联上下文可由 rdflib 处理。固定案例的格式与覆盖以实际证据为准。
