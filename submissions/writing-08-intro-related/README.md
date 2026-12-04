# 引言与相关工作写作 · W08v4

[SKILL.md](SKILL.md) 是 Agent 入口，给出 Harbor 与独立 CLI 共享的写作和验收流程。[可运行示例](examples/minimal_example.md) 复现文本抽取、增量发布、审计和终审。[量规与证据表](references/rubric.md) 提供复核字段，[公平对照](references/self_eval_benchmark.md) 给出复核记录格式。

## 环境和路径

使用 Python 3.9+，三支脚本放在同一目录。纯文本功能只依赖标准库。PDF 可用 Poppler `pdftotext`，可选已安装的 PyMuPDF 或 pdfplumber。没有可用的文本层时按实际可用的渲染、图像查看或 OCR 工具查原件。平台默认路径在 `/input`、`/app/work` 和 `/app/output`。独立运行以 `--input-dir`、`--work-dir`、`--output-dir` 覆写。需要指定单独的案例或任务文件时，传 `--case-json`、`--task-md`。显式声明的输入路径在输入目录内解析，工作目录不可落在输入或交付目录内。

运行前设 `PYTHONDONTWRITEBYTECODE=1`。示例以输入路径作为含 `case.json` 和 `task.md` 的目录。将三个脚本的标准输出或报告写到临时目录即可持续复用素材。

| 操作 | 核心参数 | 结果 |
| --- | --- | --- |
| 抽取 `probe` | `--started-at EPOCH` | 工作区 `source_index.json` 与 `lit_digest.md` |
| 时钟 `clock` | `--started-at EPOCH` 或沿用索引启动时间 | stdout 报告累计秒数和当前闸门 |
| 切片 `read` | `--section Literature`、`--grep REGEX`、`--range 1:30` 或 `--source PATH --page N` | stdout 列原行号，筛选后分页 |
| 审计 | `--manuscript PATH`、`--result-json PATH`、`--evidence PATH`、`--bib PATH` 均可选 | 工作区 `intro_audit.json`，异常审稿点有位置及计数 |
| 发布 `deliver` | `--payload PATH`，可重复 `--artifact SOURCE=DESTINATION` | 合并结果字段，提交显式暂存产物 |
| 完成 `finalize` | 可直接读取已有结果，可附 `--payload` 或 `--audit-report` | 同案更新 `result.json`，存入当前检查摘要 |
| 终审 `verify` | 可附 `--manuscript PATH` 或 `--audit-report` | stdout JSON，退出 0 代表通过结构门禁 |

`probe` 和 `verify` 各自兼容省略子命令的调用方式。工作区只保留两个抽取索引，PDF 切片在读取时取得。`--artifact` 源文件从工作目录取，目标在输出目录内，引用路径可使用内含子目录的相对路径。主结果字段通常采用 `manuscript_path`、`sections` 下的 `path`，或合同标记为 `format: file-path` 的路径。支持多文件、内联章节、原始字段及领域扩展。声明了精确字段集合的合同按其字段发布，写作者负责检查高级约束。

## 证据位置与报告

- 普通文本 `notes.md:L12` 定位到一行，`notes.md:L12-L14` 定位到连续行。也可用 `{"path":"notes.md","line":12,"end_line":14}`。PDF 可用 `paper.pdf:p4:L8`，对应物理页和页内抽取行。JSON 字符串可用 `case.json#/materials/0/abstract`。保留逐字摘录的标点和内空格。
- 文献卡并列保留同键记录、可确认别名、题录与字段锚点。BibTeX、RIS 和结构化题录可补全作者、日期、场所等信息。采用 `## [cite_key] 标题` 再列 `方法`、`范围`、`局限` 的文本可以与题录对齐。本文材料在案例里可显式标为 `own_method` 或 `own_results`，正文注明“本文方法”“本文实验”也能定位候选。题名或 DOI 证据不足时保留分条复核线索。
- `citations` 可提供 `cite_key`、`authors`、`year`、`venue`、`citation_number`。数字式要有此映射或原始输入的显式编号，文献库的排列顺序不产生编号。核心工作来自明示的 `core_citations`、必引标注或核心关键词。正文覆盖只统计匹配到输入作品的实际引文。
- 审计报告包括正文指纹、证据表指纹、四要素候选、比较维度位置、引文解析、缺引清单、摘录检查和提示计数。`verify` 将匹配当前稿件与证据的审计提示带入 `warnings[]`。审计过期会以提示标记。结构通过和论文完成度各以门禁报告和主结果字段表示。
- 终审识别可用的字段声明、JSON 类型与常量、显式产物及常见排版配对。LaTeX 校验是结构检查，引用渲染、宏包和文献样式仍由实际编译确认。嵌套领域约束、图表结论和引用语义需人读原文。短稿或局部修订的覆盖建议按任务范围处理。
