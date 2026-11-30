# 规范、证据与 CLI 接口

## 字段和文献身份

| 意义 | 常见输入 | 规范化与复核 |
| --- | --- | --- |
| 条目身份 | BibTeX key、RIS `ID`、CSL `id` | `ref_id` 是处理键。原键、来源行、记录序号和 SHA-256 一同保留。跨库重名且指向不同文献时需要显式消歧。 |
| 作者及题名 | `author`/`AU`/`A1`、`title`/`TI`/`T1`、`TT`、中文标签 | 保留作者顺序及姓、名、机构名。登记来自材料的双语题名及作者对照。 |
| 出版信息 | `year`/`PY`/`issued.date-parts`、`journal`/`JF`/`container-title`、`volume`/`VL`、`number`/`IS` | 参考文献卷和期分开存。BibTeX `number` 是期号，正文编号从原文档或旧编号映射读取。 |
| 位置 | `pages`、`SP`/`EP`、`article-number`/`eid` | 区分页码、页序区间、文章号。期刊采用文章号时按文章号著录，无需补页码。 |
| 标识与定位 | `DOI`/`DO`、`url`/`UR` | 支持 `doi:`、doi.org 链接与常见 `10.<注册者码>/<后缀>`。形式校验不请求解析服务。DOI 后缀区分实际登记字符和行文标点。 |
| 类型 | `type`/`TY`、CNKI 类型、出版或存储库信息 | `journal`、`conference`、`preprint`、`thesis`、`book`、`engineering`、`unknown`。类型缺证据时保留未知。 |

BibTeX 读取嵌套花括号、引号、`@string` 宏和拼接，有限继承 `crossref` 年、出版地、出版者及会议书名。
RIS 和 EndNote tagged 文本读取常用标签。CNKI 纯文本读取常见 `题名:`/`作者:` 等字段和带 `[J]` 等标签的单行条目。
CSL-JSON 支持条目数组、单条对象和常见的 `references`、`items` 等容器。输入用 UTF-8，可带 BOM。其他编码先保留原件并制作有来源记录的转码副本。

归并顺序以规范化 DOI、可证实的版本关系、标准化题名与首作者/年份为依据。
保守相似度方案要求同样的题名词项、相同载体及页码/文章号作交叉印证。
题名相似的同作者同年文献、冲突 DOI、不同文献类型、不同载体或版本等保留审计判据，候选歧义时留待人工确认。
正式版缺值可从同版导出补齐，预印本 DOI、页码和期刊信息仅属于对应版本。版本特有的论断应先用 `--keep-versions`。
去重报告解释比较过的候选；对按元数据无关联的条目无需逐对比较。可疑合并用原材料复核。

## 目标规范

| 规范 | 处理规则 | 需要人工确认 |
| --- | --- | --- |
| GB/T 7714—2015 | 首现顺序编码，西文作者姓和名缩写，逾三位用“等”/“et al.”；期刊 `[J]`、会议 `[C]`、学位 `[D]`、图书 `[M]`、在线资源 `[EB/OL]`，保留卷(期)、页码、DOI。 | 根据材料判断出版地、会议析出与载体标记，使用真实的引用日期并检查目标期刊细则。 |
| APA 7 | 作者—年份，文末按作者/年份/题名排序，同完整作者组同年加 a/b。保留期刊和卷斜体、文章号、`https://doi.org/…`、无日期 `n.d.`。 | 题名大小写、同姓消歧、团体作者、来源日期、引文页码、括号及目标期刊细则。自动大小写保守保留专名的输入大小写。 |
| IEEE | 独立方括号编号、首现次序、西文作者的名缩写在前；采用有证据的期刊缩写，输出 `vol.`、`no.`、`p./pp.`、`Art. no.` 和 DOI。 | 期刊官方缩写、会议出版信息、模板是否规定上标或合并范围。 |
| BibTeX | 保留稳定键与已知字段，按已知类型映射条目，缺值省略。花括号保护题名大小写。 | 自定义宏、复杂 BibLaTeX 类型、任意导出字段和目标 BST 未涵盖的版式需要按实际模板复核。 |

用任务指定的 GB/T 7714—2015 编制，即使标准目录有后续版。查看 [国家标准目录](https://std.samr.gov.cn/search/stdPage?q=GB%2FT+7714)、[APA 7 官方参考条目指南](https://apastyle.apa.org/instructional-aids/reference-guide.pdf)、[IEEE 引用指南](https://journals.ieeeauthorcenter.ieee.org/wp-content/uploads/sites/7/IEEE_Reference_Guide.pdf?WT.ac=journals) 和 [DOI Handbook §3.3](https://www.doi.org/doi-handbook/html/)。

## 运行输入

`bib_manager.py` 接受多个位置参数或重复 `--bib`。`--dedup` 写 `library_index.json` 和 `dedup_report.json`。
`--format gbt7714|apa|ieee|bibtex` 可配合 `--out <file>`，省略 `--out` 时打印到 stdout。

`sync_and_verify_citations.py` 的 Standalone 入口需要 `--manuscript` 和至少一个 `--bib`。可用后缀为 `.md`、`.markdown`、`.txt`、`.tex`。
两种模式都可覆盖 `--work-dir` 和 `--output-dir`。Harbor 默认分别用 `/app/work` 和 `/app/output`。
输入与产物路径要独立。最终门禁使用有已保存产物的输出目录，检查原稿请指定空输出目录。
已有 TeX `\bibliography`、`\addbibresource` 会转接清理库，并尽量保留现有模板。简单原生键引用可生成 `thebibliography`。
复杂宏、多文件 `\input`、`\include`、自定义脚注和样式需要结合模板或先核实合成稿件，确认编译后的顺序和引用定位。
`--number-map` 接受形如 `{"2":"confirmedKey","5":"anotherKey"}` 的 JSON，映射必须来自实际旧稿或原库说明。
缺少旧文献表及显式编号时，工具使用去重前的输入顺序。`--keep-uncited` 保留书目，`--keep-versions` 保留预印本和正式版各自的条目。

### 证据复核输入

`--review-json` 输入对象，按需提供以下数组。`source` 是已阅读的出版网页，或由 `--source <实际证据路径>` 指纹化的 `source_id`/绝对路径。

| 数组 | 单项字段 |
| --- | --- |
| `claim_records` | `line`（最终稿 1 起算）、可选的 `column`（同一行同键多次时必需）、`ref_id`（归并后的键）、`claim`（最终稿原句或分句）、`verdict`、`source`、`source_location`、`reason`（推断链或未验证原因） |
| `metadata_checks` | `ref_id`、`status`（`verified`/`conflict`/`unverified`）、`source`、`source_location`、可选 `reason` |
| `invalid_dois` | `ref_id`（原始条目）、`value`（原库原值）、`reason`（来自核对的缺口及处置） |

DOI 格式不成立且已申报时，正式文献表和清理库省略该 DOI，审计保留原值和理由。
看似有效的 DOI 仍可能未登记或指向另一篇文章；可核查的注册记录或原始出版页面才支持真实性判断。
引用缺证据用 `unverified_or_missing`，保留定位和原因。对无文献可引的新论断，可在任务指定字段记录缺口。

### 结果契约

自动投影同名产物、`claims`/`claim_records`、`citation_map`、`references`、`metadata_checks`、`warnings` 和核心运行字段。
支持字段名列表、带 `required` 的字段映射及常见 JSON Schema `properties`、`required`、`type`、`items`、`minItems`、`allOf` 等。
对于任务特有字段或值类型，用 `--result-fields` 提供已做出的结果。脚本将原始契约保留在 `output_contract` 并验证。未实现的 Schema 关键字记为待复核。
审计及 CLI 的 `errors[]` 和 `warnings[]` 分别列出硬失败和可复核提示。Harbor 的出处和论断需核查后才能报告 `success`。

| 退出码 | 解释 |
| --- | --- |
| `0` | 通过已实现的硬检查。可能仍有警告或 `partial` 状态。 |
| `1` | 孤引/身份歧义、编号错误、缺失或不合契约的字段、未申报的异常 DOI、U+FFFD。 |
| `2` | CLI 用法、解析/读取失败、文件缺失或保存产物完整性失败。 |

对已保存产物的校验检查实际文件、指纹、引用和契约。改动任何成品后，重新同步更新审计与结果再定稿。
