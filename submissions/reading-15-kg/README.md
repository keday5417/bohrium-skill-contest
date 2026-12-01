# R15 · 文献知识图谱构建

High-Gain Production v3.0。Skill 将两篇独立论文组织成一张可查询的有向图，保留各篇对象、条件、原文段落及合并依据。执行 Agent 负责科学语义审阅和最终发布，工作台提供取证、拓扑计算和 GraphML，校验器复核保存的文件。

## 环境

Harbor 安装目录为 `/skills/weekly-skill`，输入位于 `/input`，工作产物位于 `/app/work`，由 Agent 将最终结果发布到 `/app/output`。脚本可在 Python 3.9+ 使用，两个脚本应放在同一目录。JATS 和图分析可只用标准库。环境提供 NetworkX 时优先用其计算度中心性与弱连通分量。可用 PyMuPDF 或 Poppler 的 `pdftotext` 支持文字 PDF。只有图像的扫描件和依赖外部附件的结论须标注缺口。

## 调用

1. 阅读本次 `task.md`、`case.json` 和材料。用工作台生成分篇 Markdown 与索引。
2. 按 [SKILL.md](SKILL.md) 分两遍提取，写 `graph.json` 和 `queries.json`。图谱和查询接口见 [实体与关系方法](references/kg_rubric_and_patterns.md)。
3. 运行分析，把确实执行的查询结果、逐条证据和解释写入图谱与 `result.json`。按 `output_contract` 发布所需文件。
4. 运行校验器，逐条回查警告。数据和证据通过审阅后，由 Agent 设置最终运行状态。

Harbor 索引和验证使用默认参数。分析模式请指定 `--work-dir /app/work`。本地可选任意工作目录，工具会拦截 `/input`、`/app/output` 及其中的子目录。

```bash
export PYTHONDONTWRITEBYTECODE=1
R15="$PWD/submissions/reading-15-kg"
# INPUT_DIR、WORK_DIR、OUTPUT_DIR 由本次运行指定。
python3 "$R15/scripts/kg_workbench_pro.py" --case-json "$INPUT_DIR/case.json" \
  --task-md "$INPUT_DIR/task.md" --input "$INPUT_DIR" --work-dir "$WORK_DIR"
python3 "$R15/scripts/kg_workbench_pro.py" --index "$WORK_DIR/corpus_index.json" --get "$SID" "$PID"
python3 "$R15/scripts/kg_workbench_pro.py" --work-dir "$WORK_DIR" \
  --analyze-graph "$WORK_DIR/graph.json" --queries "$WORK_DIR/queries.json"
# Agent 审查原文、写定稿并发布声明的文件后执行。
python3 "$R15/scripts/verify_kg_pro.py" --case-json "$INPUT_DIR/case.json" \
  --work-dir "$WORK_DIR" --output-dir "$OUTPUT_DIR"
```

独立索引可用 `--input PATH [PATH ...]`。文件路径或目录可并列指定。无案例文件时仅整理语料，索引的 `case_id` 为空。独立验证可用 `--result PATH`，并通过 `--case-json` 加载案例合同。指定 `--index` 和 `--graph` 时，文件应存在。分析可用 `--stdlib` 确定性回退，便于与默认运行交叉核对。

## 文件与状态

| 文件 | 内容 |
| --- | --- |
| `paper_N_clean.md` | 每份有可读文本的论文，按索引提供来源和锚点 |
| `corpus_index.json` | 论文标识、文件 SHA-256、锚点、变体、缺件和解析报告 |
| `graph_analysis.json` | 图统计、分量、桥接点、已执行的查询及结构化结果 |
| `knowledge_graph.graphml` | 有向多重图，每条记录含原始 ID、条件和证据 |
| `result.json` | 由 Agent 写，遵循本案例动态合同和实际审阅状态 |
| `verify_report.json` | `status: "success"` 表示结构门禁通过，另有 `result_status` 与 `warnings[]` |

验证退出 1 表示结构、文件或文本完整性存在错误。过时段落 ID、错引、越界页码、缺查询或跨篇审阅记录等由 `warnings[]` 报出。领域自定义字段开放。显式顶层类型和常量按输入合同核对。核验通过后仍需对照每项警告及本次锁定的问题。

完整的小型可运行例子见 [最小示例](examples/minimal_example.md)。回归方法及增益验证见 [自评方案](references/self_eval_benchmark.md)。
