# 文献知识图谱构建

Harbor 入口与标注步骤见 [SKILL.md](SKILL.md)。

## 本地入口

用 Python 3.9+ 和 Bash。JSON、JATS/XML 和查询用标准库。PDF 用 `pdftotext` 或 PyMuPDF。完整离线复跑见 [示例](examples/minimal_example.md)。

| 入口 | 参数 | 输出 |
| --- | --- | --- |
| `kg_workbench_pro.py probe` | `--case-json`、`--task-md`、`--input`、`--work-dir` | 论文清单、阶段时钟、`corpus_index.json`、`paper_units.md` |
| `kg_workbench_pro.py read` | `--source`、`--section`、`--grep`、`--range`，也可用 `--get SOURCE UNIT` | 短段文字、锚点、版次和续读位置 |
| `kg_workbench_pro.py candidates/clock` | `--work-dir` | 缩写候选或剩余时限 |
| `audit_and_query_kg.py query` | `--graph`、`--queries`、`--work-dir`，可加 `--index`、`--graphml` | `kg_queries.json`，可选有向 GraphML |
| `audit_and_query_kg.py audit` | `--graph`、`--work-dir`，可加 `--index` | `kg_audit.json`，错误退出 1 |
| `verify_kg_pro.py deliver/finalize` | `--case-json`、`--draft`、`--output-dir`，可重复 `--copy SRC REL` | 显式发布产物和 `result.json` |
| `verify_kg_pro.py verify` | `--case-json`、`--output-dir`，可加 `--work-dir`、`--graph`、`--index`、`--result` | 只读，从标准输出取报告 |

`audit` 要求语料索引并重放查询。无索引的 `query` 标明 `evidence_validation: "declared_only"`。 [审阅规则](references/rubric.md)

校验支持直接字段、字段列表、`properties/required`、类型、常量和枚举。复杂规则查看原契约。产物可用 `artifacts` 的路径、命名映射或 `{"field":"graph_path"}` 声明，相对路径从输出目录解析。

发布期间锁定输出目录，校验后写产物并原子替换结果。普通写入失败时恢复已替换产物。 [版本记录](CHANGELOG.md)
