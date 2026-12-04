# Nanopublication 阅读 Skill

从实际科研材料提取可独立检验的主张，保存逐字证据、来源版本和可解析的结果。运行入口为 [SKILL.md](SKILL.md)，可复制的本地完整流程见 [最小示例](examples/minimal_example.md)。

| 脚本 | 输入 | 写入 |
| --- | --- | --- |
| `parse_nanopub_pro.py probe` | case、task、实际材料 | 工作目录的 `source_outline.json` 和 `clean_paper.md` |
| `parse_nanopub_pro.py read/clock` | 工作索引和切片条件 | stdout |
| `audit_and_export_nanopub.py audit/export/validate` | 结果草稿、索引，可附 RDF | 工作目录的 `nanopub_audit.json` 和成功生成的按需导出 |
| `verify_nanopub_pro.py deliver/finalize` | 草稿或现有结果、案例及现有产物 | 指定输出目录的 `result.json` 和显式复制的文件 |
| `verify_nanopub_pro.py verify` | 案例、最终结果和已声明文件 | stdout |

## 环境与输入

使用 Python 3.9+。Markdown、TXT、JSON、JATS/XML 与导出校验使用标准库。在 Linux 或 macOS 使用 Bash。PDF 依序尝试 PyMuPDF、pdfplumber 和 Poppler 的 `pdftotext`，前两个是可选 Python 依赖。可在本地解释器中安装 `pymupdf` 或 `pdfplumber`，Poppler 由系统包管理器提供。空文本页有 `pdftoppm` 和 `tesseract` 时尝试 OCR。未安装后端时保留已读材料和失败提示。

`probe --inventory-only` 读取契约和任务并列清单。完整 `probe` 默认读取 case 所在目录或 `--input-dir` 中的实际文件。材料清单复杂时用 `--input FILE [FILE ...]` 指定文件及稳定顺序。目录中的未支持材料以诊断列出。Harbor 的输入和输出子树受保护。测试或独立运行指定独立的工作和输出目录，必要时把 `--output-dir` 也传给探针和审计。

| 格式 | `locator` | 复核信息 |
| --- | --- | --- |
| Markdown、TXT | `L9` | 文件中的 1 起算行号 |
| JSON | `/sections/0/text` | RFC 6901 路径，`""` 表示根值，字符串按解码后内容匹配，数值保留原写法 |
| JATS、XML | `/article[1]/body[1]/sec[1]/p[1]` | 同级序号和存在时的原生 ID |
| PDF 文本、表格、OCR | `p2:l3`、`p2:t1:r3`、`p2:ocr3` | 1 起算物理页，后端、可用时的坐标和表格列 |

`read` 的条件取交集，`--range START:END` 作用于过滤后的序号，`next_range` 返回下一批。`--grep` 搜原文字面，`--candidates` 选复合谓词、因果、比较或限制提示。源字节改变后重跑探针。索引中的候选句起止值按 Unicode 字符计数，区间左闭右开。

## 导出与终审

审计默认从 `nanopublications`、`assertions`、`claims` 或 `records` 识别数组。`--assertions-key findings` 或 `--assertions-key result.findings` 可指定契约中的位置。语义复核使用 [审阅量表](references/rubric.md)。有独立断言文件时，可把文件作为审计输入。校验某个完整案例结果时同时传 `--case-json`。

- `--format contract-json` 生成 `contract_export.json`。提供案例时检查原契约，保持字段和值。`--format json-ld` 和 `--format trig-text` 生成 `nanopubs.json` 与 `nanopubs.txt`，可重复传参。
- `validate --rdf FILE` 可校验其他导出。JSON-LD 可用全 IRI 或离线内联映射，TriG 支持命名图、前缀、普通、数值、语言和类型字面量及分号和逗号。相对 IRI、远程上下文、空白节点、集合和复杂 JSON-LD 扩展需用相应的 RDF 工具处理后，再按此四图形态核验。
- `deliver --draft DRAFT` 发布首版。`finalize --draft DRAFT` 发布修订版，省略草稿时核对并更新现有结果。`--artifact SOURCE=RELATIVE_PATH` 可重复。路径写入案例允许的输出字段，也可由工具登记到 `artifacts`。契约使用自定义登记字段时可以传 `--artifacts-key FIELD`，复查时使用同一参数。
- 终审检查严格 JSON、原始标识、Harbor 字段、可机检的显式契约、声明文件、U+FFFD 和围栏。开放契约接受额外键。显式封闭契约优先，受限时 `self_check` 可从 stdout 获取。支持直接字段、列表或字段描述及 JSON Schema 的 `properties`、`required`、`type`、`items`、`const`、`enum`、`allOf`、附加字段、模式和常用长度或数值界限。复杂关键字提示人工复核。
- `verify` 退出 0 时报告 `status="success"`，即使案例本身诚实保留 `partial`。位置、引文、科研粒度、版式和显式 RDF 复核意见在 `warnings[]`。需要严查证据和四图时，以审计报告中可定位的错误为准。

旧入口省略 `probe` 或 `verify` 仍可运行。旧的 `--validate-rdf` 转入同一离线 RDF 检查。公平对照与计数口径见 [自评方法](references/self_eval_benchmark.md)，版本见 [CHANGELOG](CHANGELOG.md)。
