# W08｜引言与相关工作写作 v3.0

用案例材料起草、改写和核查论文引言与相关工作。写作者从实际约束建立研究问题，按可比较的轴组织文献，从原文推导范围明确的空白，再逐条对齐贡献和证据。支持中文、英文和双语稿，以及 Markdown、LaTeX 与合同指定的结构化结果。

## 环境与文件

- Python 3.9+。文本索引、结构校验和 JSON 报告使用标准库，两个 CLI 脚本需放在同一目录。
- PDF 文本优先试用已安装的 PyMuPDF（`fitz`），随后试用 pdfplumber 和 Poppler `pdftotext`。若某后端页面空白或有乱码，记录各次尝试并保留可读页较多的一版。可选依赖和渲染、OCR 工具按当前环境或 Harbor 资源清单选择。
- [SKILL.md](SKILL.md) 是 Agent 写作入口。[写作决策与复核模板](references/intro_rubric_and_patterns.md) 包含比较与证据表。[自评方案](references/self_eval_benchmark.md) 描述复核和公平对照。[最小示例](examples/minimal_example.md) 可在本地独立运行。

## Harbor 调用

读 `/input/task.md` 与 `/input/case.json` 的 `output_contract`，进入工作目录后抽取候选线索。

```sh
cd /app/work
python3 /skills/weekly-skill/scripts/extract_lit_pro.py
```

查看 `/app/work/lit_digest.md` 与 `/app/work/source_index.json`。任务或案例明确指名的材料按实际路径定位，无明确路径时在输入目录递归发现支持的文件类型。索引包括路径、字节数、SHA-256、书目候选、引文、章节及图表/实验锚点，以及方法、数据、指标、局限和实验的原文片段。PDF 附有按物理页分隔的文本。摘要和索引是复查材料的入口，正式陈述应回到原文、实验或设计底稿。

写作者按合同在 `/app/output` 保存 `result.json` 与可编辑稿，包括 `case_id`、`status`、`sources`、`uncertainty`、`change_records` 及原合同业务字段。路径或内联文稿按任务要求提交。编辑后运行门禁，可加 `--manuscript 文件路径` 显式校验文稿。

```sh
python3 /skills/weekly-skill/scripts/verify_intro_pro.py
```

## 独立 CLI

设置 `SKILL_DIR` 和 `CASE_ROOT` 为绝对路径。目录下按示例准备 `input/case.json`、`input/task.md` 和材料，稿件由写作者写入 `output/`。双脚本通过 `--work-dir` 接受独立工作目录，拒绝运行时 `/input` 和 `/app/output` 及其子目录。

```sh
export PYTHONDONTWRITEBYTECODE=1
python3 "$SKILL_DIR/scripts/extract_lit_pro.py" --case-json "$CASE_ROOT/input/case.json" \
  --task-md "$CASE_ROOT/input/task.md" --input-dir "$CASE_ROOT/input" --work-dir "$CASE_ROOT/work"
python3 "$SKILL_DIR/scripts/verify_intro_pro.py" --case-json "$CASE_ROOT/input/case.json" \
  --work-dir "$CASE_ROOT/work" --output-dir "$CASE_ROOT/output"
```

## 如何读报告

- 抽取脚本在工作目录写 `source_index.json`、`lit_digest.md` 与 PDF 文本。语料路径或解析异常见 `issues`。按原件复核版本、PDF 页、图表及任何不确定数字。扫描件、复杂多栏、图像表格、嵌入字体和特殊 BibTeX 宏可能需要人工核对。文本结构支持常用 Markdown/LaTeX、BibTeX、JSON、CSV/TSV 与笔记、日志等 UTF-8 文本。
- 校验报告为 `verify_report.json`。结构通过时 `status="success"` 且退出 0。无效 JSON、原案例标识或字段丢失、已声明关键类型或常量不符、显式产物失踪、严重文本或环境损坏使门禁退出 1。命令参数错误或不能写报告时退出 2。
- `warnings[]` 是非阻断审稿线索。主要覆盖未知引文键、四部分和证据矩阵、空白、贡献对照、人工作业及常见空泛开场。提示可能与论文体例、任务范围或术语不同，复核者以材料与任务为准。
- 合同门禁识别顶层 JSON Schema 的 `properties`/`required`、字段列表、字段映射及常见 `schema`/`fields` 包装。显式产物可以用 `--manuscript`、输出文件列表、稿件路径、带 `path` 的产物对象或声明为文件路径的合同字段标识。领域扩展字段可以随案交付。高级 schema 约束、引用语义和完整 LaTeX 编译由写作者按原合同与实际工具复核。
- 报告状态对应技术检查。写作者依据任务实际完成度与证据状态填写 `result.json` 的运行状态。局部修订、数据待补与工具失败按具体影响记录在稿件或 `uncertainty` 中。
