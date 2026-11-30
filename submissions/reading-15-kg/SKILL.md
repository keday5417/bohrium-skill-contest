---
name: literature-kg-builder
description: Build or update an evidence-linked knowledge graph from research papers, reconcile cross-paper entities, and execute graph queries. Trigger for literature entity/relation extraction with paragraph or page provenance. Use a dedicated workflow for translation, summaries, and graph styling alone.
---

# 文献知识图谱构建

给定真实科研材料，抽取有证据的实体和有向关系，保留来源与适用条件，执行可复查的查询。论文措辞和实际材料决定领域、对象和证据范围。

## 1. 读取本次输入并保存检查点

阅读 `/input/task.md` 与 `/input/case.json`。记录本案例的任务问题、材料和 `output_contract`。资源说明可用时检查 `environment/resources.yaml`。材料位置与工具能力以实际挂载为准。

Harbor 在 `/skills/weekly-skill` 安装本 Skill。运行以下命令生成 `/app/work/corpus_index.json` 和早期 `/app/output/result.json`。

```bash
R15=/skills/weekly-skill
python3 "$R15/scripts/inspect_corpus.py" \
  --case-json /input/case.json --task-md /input/task.md \
  --work-dir /app/work --out-dir /app/output --summary
```

检查 `status`、真实来源、可读段落数和错误。缺失全部材料得到 `refused`。有可读材料便继续据实构建，把缺件、PDF 文字提取失败或无法确定身份的项记录在 `uncertainty`。

`corpus-manifest.json` 提供逐篇 DOI、作者、来源哈希和许可证，脚本另外按实际读取字节计算文件 SHA-256 和字节数。源声明哈希与本地文件指纹各自留存。区分出版物、预印本及其他版本，缺失版本时说明。用 `primary-material.json` 和 `secondary-material.json` 确认两篇身份及段落归属。`material.json` 是汇总索引，其根 DOI、title、authors 属于第一篇。每个段落独立定位归属。一个论文的 JSON、Markdown、XML 或 PDF 副本共享同一论文身份。

支持独立模式 `--input <目录或文件>`，可显式指定 `--work-dir`、`--out-dir`。支持普通 JSON、TXT、Markdown、JATS XML；PDF 用可用的 `pdftotext` 提取物理页上的文字。

模拟 Harbor 时可把 `--case-json`、`--task-md` 与 `--input` 合用，明确材料所在目录。

## 2. 分篇取证与提取

用元数据盘点、关键词搜索和完整段落读取，按任务问题分批取证。

```bash
I=/app/work/corpus_index.json
python3 "$R15/scripts/inspect_corpus.py" --index "$I" --list-sources
python3 "$R15/scripts/inspect_corpus.py" --index "$I" --search "$TERM" --source-id "$SID" --limit 12
python3 "$R15/scripts/inspect_corpus.py" --index "$I" --get "$SID" "$PID"
```

- 顺着各论文独立标题、摘要、方法、结果和限制覆盖相关问题。提取实际出现的材料、方法、任务、指标、数据集、条件和结论，给每个实质节点与边独立的 `source_id`、`paragraph_id` 及原文短引。
- 按主语到宾语写有向边。保持方向、限定词、数值、单位、时间点、比较对象和适用条件。共现只作为检索线索。明确作者本研究、引用的前人工作以及假说。
- 直接引文为 `observed_fact` 的依据。推断用 `inference` 并写出推导关系。未报告、定位不清或冲突用 `unverified_or_missing`。
- 修订材料使用组织方 JATS ID 定位。仅物理 PDF 落点可写 `page`。PDF 缺页和 JATS/JSON 锚点使用段落或章节，预览页号、生成页号和书目页范围都不能作为引文页码。
- 上下标或行内公式有歧义时核对 `secondary-publisher.xml`。若同一段落有两种文本，`--get` 返回 `variants`，引文可附实际文件 `path`。并列保留不同正文说法。图像像素、补充附件或底层数据缺失时将对应数值标为未提供。
- 给实质记录保留可辨认的标签和稳定 ID。引文保留否定、比较基线和适用条件，字段细节见 [图谱与查询 schema](references/schema.md)。

分篇草稿的最小证据结构如下。把变量换成当前段落的真实值。

```text
节点  id, label, type, scope, evidence
关系  id, source, target, type, conditions, evidence
证据  source_id, paragraph_id, quote
```

图表标题或图注可独立提供原文主张。需要读取图中坐标、像素或附件才能核验的内容留在待核查项。作者或出版身份来自元数据时，只有具备可以回查的原文落点才把身份主张实体化。

## 3. 在一张图中保留两篇论文

逐篇建图后才检查跨篇候选。写 `/app/work/draft.json`，包含 `nodes`、`edges`、`merge_decisions`、`non_merge_decisions`、`conflicts` 和 `uncertainty`。

- 全称与明确缩写、相同持久标识或原文明示同一对象，提供双方证据后可写 `from_id` 到 `into_id` 的合并决定。通用概念可用 `scope: concept`，具体对象需要可查验的同一性证据。
- 同名术语的实验、数据集、物理样品、模型实例和条件保留独立节点与来源。方法概念对齐后仍以各论文自己的边表达使用、比较和结果。
- 对无法确认同一的候选记录 `non_merge_decisions`。对源内冲突保留相互冲突的陈述、条件与各自段落引文，用 `conflicts` 记录端点或边 ID。
- 若加入新论文，先重建含原论文的索引，以原图为 `--existing-kg`。核对原编号、各研究的条件，以及 `change_records` 的新增、合并和冲突。

## 4. 编写并执行查询

在 `/app/work/queries.json` 写至少 3 个各有实际科研问题的查询。优先覆盖案例中的指定问题。尽量组合有向邻居或路径、跨篇共有对象、冲突或实体证据等不同用途。可用操作见 [查询 schema](references/schema.md)。

查询引擎返回真实子图、原文片段、结果边界和原因。`unanswerable` 表示问题对应的对象或请求无法解析，`insufficient_evidence` 表示图中证据不足。多跳路径描述图中的可达关系。跨篇路径的各条边分别保留证据，因果或实验结论须由原文独立支持。

查询可以用 `source_id` 缩小到指定论文。对照研究结果时逐项核对实验条件、指标口径、单位和比较基线。若同一标签能命中多个对象，用明确的实体 ID 发起查询。

建议检查三个互相补充的查询结果。

1. 用论文或实验 ID 查询它的直接出边，逐一检查条件和方向。
2. 查询有身份决策和逐篇证据的共享对象，检查各篇用法。
3. 检索结果冲突或证据缺口，确认图谱能给出原因与回查位置。

```bash
python3 "$R15/scripts/kg_engine.py" \
  --case-json /input/case.json --work-dir /app/work --out-dir /app/output \
  --draft /app/work/draft.json --query-spec /app/work/queries.json
```

引擎写 `knowledge_graph.json`、`knowledge_graph.graphml` 和 `kg_report.md`，并把 `result.json` 更新到同一版本。全文和段落细节留在工作目录的索引。图谱细节由图谱文件承载，主结果除契约明确要求外使用计数、查询概要、短引和产物路径。

## 5. 对照契约并最后校验

- 定稿前核对 `case_id`、每个 `output_contract` 字段、`status`、`sources`、`uncertainty`、`change_records` 及实际查询。未知的必填字段视案例要求在草稿 `result_fields` 中填入有证据的值，并重新运行引擎。
- 核对语料冲突、未报告项和每篇的图谱覆盖。节点、关系和查询表明事实与推断的边界。抽取未完成时在草稿设 `status: partial` 并注明具体缺口。
- `--verify` 把非法 JSON、失效的论文/段落锚点、无匹配引文、页码失实、缺失必填契约字段、`minItems` 违约和 U+FFFD 判为硬错。缺少审阅建议、查询数量或跨篇决策说明会报告 warning。查看 warning 对本案例的实际影响。
- 每次编辑后保存，再运行下面这条最终门禁。遇到错误优先修复草稿、查询或契约字段并重建。在契约未满足时保留诚实的阶段性状态。

```bash
python3 "$R15/scripts/kg_engine.py" \
  --case-json /input/case.json --work-dir /app/work --out-dir /app/output --verify
```

最终回报输出路径、关键查询结果及不确定项。优先确保诚实的阶段性结果已经落盘，再补齐细节。Harbor 预算为 64 次模型请求、900 秒、单次响应 16,384 tokens。具体用法可参照 [最小示例](examples/minimal_example.md)。

交接时以 `result.json` 标记的阶段为准。需要后续增量维护时保留图谱 JSON、稳定 ID 和原材料。浏览图结构时打开 GraphML，追查特定查询时从报告定位到图谱中的证据对象。
