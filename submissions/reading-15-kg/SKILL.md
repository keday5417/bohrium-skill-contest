---
name: literature-kg-builder
description: Build an evidence-linked knowledge graph from research papers. Use for extracting scientific entities and directed relations, aligning concepts across independent papers, and executing queries with auditable JATS paragraph or physical PDF page provenance.
---

# 文献知识图谱构建 · High-Gain Production v3.0

## 打开本次案例

先读 `/input/task.md` 和 `/input/case.json`，记下案例问题、真实材料、`case_id` 及 `output_contract` 的字段、类型和指定产物。若有资源清单，查看 `environment/resources.yaml`。
运行 `python3 /skills/weekly-skill/scripts/kg_workbench_pro.py`，从 `/app/work/corpus_index.json` 和分篇 `paper_1_clean.md`、`paper_2_clean.md` 取证。工作台报告缺件和解析错误。
尽早由你写 `/app/output/result.json`，设诚实的 `status: "partial"` 并保存已核实的来源、产物与缺口。仅声明已经落盘的产物。材料不可用时记录缺失项及可接管的位置。
先覆盖两篇论文与指定问题，再扩展有独立证据的实体和查询。运行预算为 64 次模型请求、900 秒、单次响应 16,384 tokens。

## 1. 锁定逐篇身份和原文锚点

- 以 `corpus-manifest.json` 的逐篇 DOI、作者、许可和声明哈希对照 `primary-material.json` 与 `secondary-material.json`。从 `files` 取本地 SHA-256，保留声明哈希的原用途。
- `material.json` 根 DOI、标题、作者属于第一篇。汇总段落按显式身份或唯一的段落 ID 与文本匹配归属。遇到同一 ID 跨篇重用时，以 `(source_id, paragraph_id)` 查找并核对引文。
- 两篇各有独立的 `source_id`。将同一 DOI 的分发格式归到同一来源。卷期页范围、索引顺序和生成预览页只作阅读辅助。修订包的证据写组织方 JATS `paragraph_id`，省略 `page`。
- 每条实质节点、边、合并决定及冲突的 `evidence[]` 放 `source_id`、`paragraph_id`、`quote`。必要时加 `path` 指明变体文件。短引保留原语种和关键限定词，可折叠排版空白。
- 取证命令示例为 `python3 /skills/weekly-skill/scripts/kg_workbench_pro.py --index /app/work/corpus_index.json --get "$SID" "$PID"`。先按节标题、关键词和同义词定位，再读整段及邻段。
- 图注或表注有真实段落锚点时可引用文字结论。合同要求精确值时回看对应行、列、单位和分组。输入未提供图像像素、补充附件或底层数据时，将对应信息记为 `unverified_or_missing`。
- 对公式、上下标或符号有歧义时打开 `secondary-publisher.xml` 核对同一段元素。用索引 `variants` 追溯文本差别，保留能逐字匹配的引文，并在结构化条件中解释排版。
- 对另有真实 PDF 的案例，保留提取器物理页序和该页原句，明确区分物理页与印刷页。扫描页或缺字页未取得可靠文字时记录页级缺口。

## 2. 分篇提取实体与上下文

按摘要、方法、结果、讨论和限制分两遍阅读。第一遍为每篇建立对象和条件表，第二遍逐条寻找支撑指定问题的关系。每遍保留已核实的阶段产出。
- 优先提取研究者、材料概念、物理样本、方法、方法实例、任务、数据集、实验、指标、结果、结论和条件。按实际领域细分类型，保持同类记录字段一致。
- 概念用 `scope: "concept"`。本研究中的配方、批次、对象、训练版本、数据划分或条件用 `paper_instance`。外部对象具备可核对的持久标识时用 `identified_object`。
- 节点 `id` 稳定且可读，实例加入逐篇命名空间。多次出现只添加别名、引文和真实受支持属性。显示名保留规范称谓，原词进入 `aliases[]`。
- 先写原文表述，再做空白、大小写、连字符和 Unicode 归一化以生成候选。保留化学计量、上下标、前缀、模型版本、数据划分、物种等能区分对象的 token。
- 从指标名称区分一次观测。结果节点携带原值、单位、组别、时间点、摘要统计类型和可见的不确定区间；统一单位时并列保留原值、换算与精度。
- 记录否定、未测量、未报告、无显著差异和作者限制。结论节点要能回查主张；涉及常识背景或转述时保留归属，完整写入原材料文字支撑的层次。

对重点对象做一轮覆盖检查。

1. 逐篇对照方法与结果列出对象、处理条件、指标和主要观测。
2. 查同一缩写的首次展开、手工实验标签和所有受限语境。
3. 为每个结果明确陈述者、比较基线和适用区间。
4. 从拟回答的问题反查端点，补足遗漏的节点或记录材料缺口。

## 3. 抽取可复核的有向关系

- 对每条边先写「谁、对谁、做了什么、在何种条件下」，再映射词表。常用方向为实验 → 方法的 `uses`、实验 → 数据集的 `evaluated_on`、实验 → 指标的 `measured_by`、实验 → 结果的 `reports`。
- 比较边从被评估对象指向基线；`outperforms` 附指标方向、比较条件和原文比较措辞。只报告并排数值时可记录比较背景并保留两条结果，优势主张需要明确证据。
- `supports`、`contradicts` 从证据陈述指向目标陈述。因果边须有研究设计和原文主张支撑。观察到的相关可独立表达，明确适用群体、条件和证据强度。
- 共现、同段引用和图上的可达性提供调查线索。逐边核对谓词、方向、否定、基线、数字和限定词后再写图。方向难定时保留原句及问题。
- 区分作者观测、作者解释、假说和引用他人的结果。用 `attribution` 保留陈述者，原文直接陈述的事实可标 `observed_fact`。作者推测要保留推测词。
- 将条件写入 `conditions[]`。当实验、时间点、数据划分或比较基线不同，保留并行边及不同 ID。条件相同且主张一致的同篇重复边可汇集证据。
- 高置信度对应主语、谓词、宾语、条件均明确的原句或同段可核查证据。中等置信度用于跨句回指或明示定义的对齐，附依赖语句。低置信度进入待核查项。
- `inference` 附前提边 ID、跨步条件和解释；`unverified_or_missing` 写具体缺口、可查范围与下一落点。精确段落定位、证据充分性和跨篇同一性各自判断。

复核数值或方向时回到最小证据窗口。

- 比较级和否定词与结论放在同一证据记录内，另用邻段补足指代。
- 将「未检测到」「检验未达显著」和「未报告」作为不同的证据情形。
- 方法段仅能证实操作条件时，去结果段寻找测量结论的独立原句。
- 对照图表正文与图注是否在描述相同面板、群组与单位。

## 4. 跨篇消歧与冲突处置

- 先比对类型与层级，再比对正式标识、定义和属性。一篇明示缩写与展开式时加别名。跨篇缩写同时对照领域含义、任务及定义。
- 同一 DOI、明确版本标识或原文明示同一对象可建立相应身份。共享术语足以提名概念候选；共享定义及语义边界受支持后，可合并概念并保留两篇各自的实例与关系。
- 合并使用 `merge_decisions[]`，记录 `from_id`、`into_id` 或已共享的 `node_id`、`scope`、理由、支持证据及置信度。检查合并后两篇使用条件和结果仍各自独立。
- 同名方法实例、物理样品、模型、实验和数据集版本缺少同一性证明时，保留逐篇 ID，并在 `non_merge_decisions[]` 记录双方原句及判据。可让各实例以 `implements` 指向同一个概念。
- 冲突前对齐研究对象、指标定义与方向、单位、比较基线、样本、时间点和统计口径。条件不同用独立观察记录；同口径结论相左时用 `conflicts[]` 绑定双方节点或边和原句。
- 区分源内冲突、跨篇主张冲突、术语歧义、格式差异和信息缺失。源内矛盾保留两处引文和条件。证据不足以裁决时记录尚缺的测量或上下文。
- 增量时从旧图的 ID 与来源边开始去重。加入新证据沿用旧 ID；已存在的多个 ID 记录映射与受影响的边。用 `change_records[]` 记录实际新增、补证、别名或冲突及来源。
- 领域词表、方向和审阅表见 [实体与关系方法](references/kg_rubric_and_patterns.md)。

合并后回查两篇的原始显示名及各自实例端点。若合并破坏了条件、时间或版本信息，撤回并记录判据。

### 示例 / Illustrative Example 1 · JATS 证据与有向边

下列两段是自造接口示例，用本次输入的实际对象与段落替换。

```json
{"nodes":[{"id":"a:test","label":"Chamber test","type":"experiment","scope":"paper_instance","evidence":[{"source_id":"a","paragraph_id":"p1","quote":"The chamber test used an optical probe at 20 °C."}]},{"id":"a:probe","label":"Optical probe","type":"method_instance","scope":"paper_instance","evidence":[{"source_id":"a","paragraph_id":"p1","quote":"an optical probe"}]}],"edges":[{"id":"a:uses-probe","source":"a:test","target":"a:probe","type":"uses","conditions":["20 °C"],"attribution":"author_observation","evidence_level":"observed_fact","confidence":"high","evidence":[{"source_id":"a","paragraph_id":"p1","quote":"The chamber test used an optical probe at 20 °C."}]}]}
```

### 示例 / Illustrative Example 2 · 同术语实例不合并

```json
{"merge_decisions":[],"non_merge_decisions":[{"from_id":"a:probe","into_id":"b:probe","reason":"Same method label; different study setups and no shared identifier.","evidence":[{"source_id":"a","paragraph_id":"p1","quote":"an optical probe at 20 °C"},{"source_id":"b","paragraph_id":"p1","quote":"a newly assembled optical probe at 35 °C"}]}],"conflicts":[]}
```

## 5. 执行有研究意义的查询

- 按案例问题写至少三条有清楚作用域的问题。让查询分别说明研究的直接关系、跨篇共有概念或条件差异，以及冲突、证据缺口或有意义的多跳路径。
- `neighbors` 给节点 ID、入边或出边方向及可用的来源、关系、条件过滤，回答某篇如何做实验或某个结果由哪种条件产生。
- `cross_paper_shared` 遍历已通过身份审阅且有独立来源边的节点。列出各篇短引及它们的独立实验和适用条件，说明哪些实例不能联结。
- `conflicts` 返回已记录冲突及双方证据。查询为空时记录实际检查范围与不可确定项。使用 `path` 查询时给方向、端点和跳数上限。
- 对实际边运行图分析。多跳链列出每一跳的有向边、来源、条件及推理边界。遇到跨篇环境差异，限制为结构可达性或证据缺口。
- 保留每次执行的参数、状态、结果子图、原文短引和限制。每段回答说明哪些是 `observed_fact`，哪些是 `inference`，哪些是 `unverified_or_missing`。
- 对弱连通分量、度中心性和跨篇桥接点用于定位结构与覆盖问题。桥接点只说明证据分布，科学重要性和同一性仍依赖原文与显式审阅。
- 检查至少一条结果能从查询子图沿边 ID 回读短引，并从短引返回原论文位置。

## 保存与复核

将含 `nodes`、`edges` 和决策的候选图及查询规格写入工作目录，运行下列分析，将证据充分的查询解释补入最终图谱。完整用法见 [README](README.md)。

```bash
R15=/skills/weekly-skill
python3 "$R15/scripts/kg_workbench_pro.py" --work-dir /app/work \
  --analyze-graph /app/work/graph.json --queries /app/work/queries.json
```

将审核后的图谱 JSON、GraphML 和所需报告发布到 `/app/output`。在 `result.json` 保留原始 `case_id`、全部约定的 `output_contract` 字段、`status`、`sources`、`uncertainty`、`change_records`，以及实际查询结果和可追溯产物。
运行 `python3 "$R15/scripts/verify_kg_pro.py"`，读 `/app/work/verify_report.json`。结构错误先修复，取证警告回到原文检查。核实两篇、每条实质记录、各查询和合同后才设置 `status: "success"`，并重跑校验。
