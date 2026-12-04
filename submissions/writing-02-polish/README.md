# 学术语言润色 4.0

用实际稿件做句级润色。在同一条工作流中保存可编辑全文、原文锚点、逐句记录和缺口说明。在 Harbor 中读 `/input`，用 `/app/work`，向 `/app/output` 交付。独立运行可选普通目录。复制本技能目录即可使用。三个 CLI 依赖 Python 3.9+ 标准库，在支持 POSIX 文件锁的系统运行。PDF 读取用 Poppler 的 `pdftotext` 或已安装的 PyMuPDF，DOCX 读取用可选的 `python-docx`。扫描件需从实际页核实后提供带页锚的文本。

## 入口和数据

| 阶段 | 输入及选项 | 输出 |
| --- | --- | --- |
| 识别案例 | 分析器 `probe` 或 `--probe`、`--case-json`、`--task-md` | 字段、产物声明、文件可用性、工作区墙钟 |
| 建索引 | 分析器 `analyze`、可重复的 `--input`、`--reference`、`--term` | `manuscript_index.json`、`manuscript_units.md` |
| 分批读 | 分析器 `slice`、`--batch`、`--batch-size`、`--range`、`--section`、`--grep` | 有界 JSON 切片 |
| 审计 | 审计器 `--polished` 或 `--text-field`、`--result`、`--glossary` | `polish_audit.json` |
| 发布 | 验证器 `deliver`、`--artifact SOURCE=DESTINATION`、`--result` | 复制明确指定的稿件、表或预览，最后落盘阶段 JSON |
| 终结 | 验证器 `finalize`、`--audit`、可选 `--status` | 校验候选结果，通过后更新交付 `result.json` |
| 终审 | 验证器 `verify` 或省略子命令 | 工作区的 `verify_report.json` |

本案例的 ID 随索引保存。保持输入文件顺序、UTF-8 文本及原稿版本一致，以句 ID、段 ID、节和实际行或页复核。JSON 叶额外保留 `json_path` 数组。PDF 行号相对提取页，DOCX 保留逻辑段或表格单元格坐标。解析位置按当前解码文本块计数。若将取出的段落另存为输入，原件到摘录的关系在来源记录中保留。用 `--input` 指定明确选择的稿件，用 `--reference` 加入要逐字回查的证据文件。

## 对齐和记录

多稿按索引中的文档顺序重复传 `--polished`。单份内联稿用 `--text-field` 指定真实结果键，默认 Markdown，亦可选 `--text-format txt` 或 `tex`。按任务只交指定节时，用 `--section` 限定审计范围并在交付说明中写明。记录可通过 `--result` 读取，或用 `--records` 另传数组。契约有指定记录键时可传 `--records-field` 和 `--sources-field`。逐字引文在来源和改动记录中都可用 `quote`。锚点可与引文同层或放在 `anchor` 对象中。优先使用 `sentence_id`，跨句时用 `paragraph_id`，并按材料附 `path`、`source_id`、`line` 或 `page`。同一引文在锚定范围内应能唯一回找。

审计先找有完整记录的对应句，再比正文同文句与局部相似句。实质译写、拆合和跨段组织需要明确对应关系。补齐记录后按文件重新审计。每个术语的首选与放行变体在 `terms` 中维护。形近误用按 `variants` 检出。合法义项例外用 `term`、来源 `sentence_id`、`variant`、`reason` 和可选的改文子串 `quote`，每次命中保留痕迹。例外格式及操作见 [可运行示例](examples/minimal_example.md)。

## 交付契约和退出码

支持常见 JSON Schema 与 `schema`、`result_schema`、`json_schema` 包裹式声明，以及 `direct_fields`、`fields`、`required_fields`、`required_keys`、`output_fields` 或字段数组。额外关键字交给编辑者依据原契约复核。产物可声明在 `artifacts`、`output_artifacts`、`required_artifacts`、`files`、`deliverables` 中。条目可为路径、路径对象或按角色命名的映射。契约条目可用 `field` 指向结果中的产物路径。纯产物类型用于提示所需格式。声明路径按结果目录解释，越界路径及指向目录外的符号链接会被拦截。

审计退出 1 表示发现保真 error，退出 2 表示输入或调用无效。终审退出 1 表示结构硬门禁失败，退出 0 时读 `warnings[]` 决定稿件质量。图片、PDF、DOCX 等显式文件检查存在性和读取状态，内容由编辑者查看实物。结果状态来自真实工作完成度，`finalize` 按显式状态值落盘。发布前准备所有复制文件，逐个原子替换并最后发布 JSON。按照案例使用独立工作区和输出目录，保持同一套材料和记录。
