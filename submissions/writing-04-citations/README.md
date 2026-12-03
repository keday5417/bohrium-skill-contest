# Academic Citation Manager v5

用于已有科研稿件和引用材料的插引、题录核验、版本消歧、首现重排与样式转换。入口 [SKILL.md](SKILL.md) 提供逐句核证流程和结果示例。两个 CLI 使用 Python 3.9+ 标准库，离线运行。

## 调用

Harbor 安装路径为 `/skills/weekly-skill`。解析器默认读取 `/input/case.json` 和同目录的 `task.md`，工作目录为 `/app/work`。Agent 按案例在 `/app/output` 保存结果，校验器读取该目录。

本地从任意可写的独立目录调用。将 `SKILL_DIR` 指向本目录，运行前准备实际稿件和证据。

~~~sh
PYTHONDONTWRITEBYTECODE=1 python3 "$SKILL_DIR/scripts/parse_citations_pro.py" \
  --case-json input/case.json --manuscript input/draft.md \
  --bib input/library.bib input/export.ris --work-dir work --renumber

PYTHONDONTWRITEBYTECODE=1 python3 "$SKILL_DIR/scripts/verify_citations_pro.py" \
  --case-json input/case.json --output-dir output --work-dir work \
  --manuscript revised_manuscript.md --refs references_formatted.md
~~~

| 参数 | 用法 |
| --- | --- |
| `--case-json` | 案例文件。CLI 路径从当前目录解析，案例内的相对输入路径以案例文件所在目录为基准 |
| `--task-md` | 解析器的任务说明文件，默认案例同目录 `task.md` |
| `--manuscript` | 解析器可选 Markdown、纯文本、LaTeX 或 DOCX。校验器可用相对输出目录的成稿路径 |
| `--bib`、`--source` | 解析器可为每个参数指定多个路径。支持常用 BibTeX、RIS、EndNote、CNKI 标签文本及 CSL-JSON。证据文件可登记来源和 SHA-256 |
| `--work-dir` | 独立工作路径，可用相对路径或中文目录。保护 `/input`、`/app/output`、已声明输入及输出目标符号链接 |
| `--renumber` | 解析器可选项，兼容 `--plan-renumber` |
| `--output-dir`、`--refs` | 校验器的成品目录与书目路径，`--refs` 可重复 |

省略输入参数时，解析器从案例及 `inputs`、`input`、`materials`、`files` 的路径字段查找材料。缺少明确路径时，从案例文件所在目录按扩展名和常见库名发现候选。稿件有歧义时用 `--manuscript` 选定。

## 工作文件与边界

- `citation_outline.json` 保存来源指纹、原始书目字段、冲突候选、正文标记的行列及候选键，和书目键到标记 ID 的反向索引。首作者和年份用于筛选作者—年候选。同年后缀及同姓消歧按规范和实际文末表核对。
- `citation_workbench.md` 从孤引、未引、库内重复键、身份冲突等诊断摘取重点，再列 GB/T 7714—2015、APA 7、IEEE 与 BibTeX 的格式候选。按实际文献类型和目标模板修订。
- 试排附加 `renumber_plan.json` 和 `draft_renumbered.md`。范围展开后按首现重排，同步简单的单行内嵌数字书目。独立书目按映射另行同步。多套编号、歧义或混合内嵌书目先查看 `blockers`。DOCX 的试排稿是文本投影，原生域与浮动版式应在可编辑原件中核对。
- `verify_report.json` 写入工作区。通过时 `status="success"` 且退出 0，领域与格式提示进入 `warnings[]`。检查包括契约顶层必填、显式产物、JSON、编码与明显的文档结构问题。成品状态由案例实际完成度和证据决定。

复杂 BibTeX 导入、TeX 私有宏、跨行引用、扫描 PDF 和题注阅读顺序需看原件。需要独立材料与复核步骤时，从 [最小示例](examples/minimal_example.md) 开始，按 [导入字段与审校工作单](references/citation_rubric_and_patterns.md) 核对题录，用 [同料对照协议](references/self_eval_benchmark.md) 评估实际增益。
