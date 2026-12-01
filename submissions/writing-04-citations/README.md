# Academic Citation Manager 2.0

面向论文引用插入、连锁重排、条目归并、格式转换和论断来源核验。把本目录六个 UTF-8 文件作为 Skill 安装到 `/skills/weekly-skill`，或直接用本地 Python 3.9+ 执行。运行依赖为 Python 标准库；阅读 PDF、核对出版记录、编辑和渲染办公源文件由 Agent 使用运行环境提供的工具完成。

## 调用

1. 读 case、任务和实际材料。将 `scripts/inspect_citations.py --init-checkpoint` 的候选当作检索及格式线索。
2. 逐句落实论断与证据后直接保存可编辑稿件、格式化文献表和符合契约的 `result.json`，按实际任务保留附加产物。
3. 完整核验后保存 `status: success`，对最后保存的文件运行 `scripts/verify_citations.py`。查看工作区报告。有关键缺口则如实保留 `partial`。

从本地目录代替 Harbor 路径时，两条命令都传入 `--case-json`、`--work-dir`、`--output-dir`。扫描器默认读取 case 同目录的 `task.md`，也支持 `--task-md`。本地输入、工作区和输出区应为独立目录。完整命令和数据见 [最小调用示例](examples/minimal_example.md)。

| 文件 | 用途 |
| --- | --- |
| `SKILL.md` | Agent 从读输入到最终门禁的工作流程 |
| `scripts/inspect_citations.py` | 扫描稿件、库格式解析、来源指纹、版本判据和样式候选 |
| `scripts/verify_citations.py` | 契约、文件、文本门禁与双向引用检查 |
| `references/citation_rubric_and_failure_modes.md` | 优先级、规范映射、故障处理、自查 |
| `examples/minimal_example.md` | 可独立复现的教学样例 |
| `README.md` | 安装、维护、局部适用范围 |

## 输入、产物和诊断

- 扫描器支持 UTF-8 Markdown、纯文本、LaTeX，以及从其他格式提取并核对过的文本。库支持常见 BibTeX、RIS、EndNote tagged、CSL 风格 JSON、CNKI 文本与约定标题后的文末列表。
- `--bib path1 path2` 一次指定库集合，适用于材料无法自动分类的情形。相对 CLI 路径以调用目录为基准，case 声明路径以 case 所在目录为基准。明确路径错误时应更正路径。
- `citation_index.json` 保留源文件指纹及记录定位、归并成员和旧号候选。路径顺序或输入版本变化可能改变工作键，复核时用来源身份和原键重建定位。
- `formatted_candidates.md` 供编辑参考。最终成品是否包含相同条目由任务、全文首现顺序和证据核对决定。
- `verify_report.json` 含 `ok`、`errors[]`、`warnings[]`，可解析文本有引文统计。校验器不改动已保存成果。
- 对文件声明，使用输出目录内路径，优先用 `artifacts`、`output_files` 容器、明确的文件字段或任务指定的产物字段。给出附加 BibTeX、证据审计表和预览时同样保留可定位的路径。

## 复用与维护

`references/` 中的字段映射说明脚本支持的常用入口。遇到新导出器，先保留原件并检查其编码、分段和类型，再在净化副本上核对作者顺序、出版年、载体和 DOI。JSON Schema 支持常见字段清单、直接字段映射和嵌套规则；遇到手工核查提示时按输入契约原样核对对应规则。

跨库疑似匹配需要看原始条目，复杂 LaTeX 宏、多文件展开、APA 自然语言引文、DOCX 原生引用域与目标期刊变体需要结合实际文档检查。脚本离线，链接解析、原论文论断核验和实际渲染仍要在运行时完成。所有示例文件路径和数值均用于演示。
