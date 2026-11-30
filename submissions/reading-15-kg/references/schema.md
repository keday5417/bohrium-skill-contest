# 图谱接口

Python 3.9+（Linux 或 macOS），仅用标准库。PDF 文字回退用可用的 Poppler `pdftotext`。独立运行时给两个脚本指定相同的 `--work-dir` 和 `--out-dir`。索引和产物用原子文件替换，同一工作目录内串行写入。

## 来源与锚点

`corpus-manifest.json` 可以用 `papers`、`articles`、`documents` 或 `sources` 数组表示逐篇元数据。`primary-material.json` 和 `secondary-material.json` 用 `paragraphs: [{paragraph_id, section, text}]` 或章节嵌套结构。汇总 `material.json` 的根身份属于第一篇，段落按显式论文身份或与分篇材料唯一匹配的段落 ID 和文本归属。

`--get` 返回文本、文件和同段 `variants`。公式有歧义时回看 `secondary-publisher.xml`。文件的 `sha256` 与 `bytes` 来自实际字节。声明 `source_sha256` 可能对应原始出版资产。用 DOI 识别同一论文的分发格式。身份未确认的纯文本或 PDF 可用于单篇查询。

证据格式为 `{"source_id":"…","paragraph_id":"…","quote":"…"}`。可选 `path` 限定原文文件，数字 `page` 仅限实际 PDF 页锚点。JSON、JATS、Markdown、TXT 使用段落锚点。引文匹配仅折叠空白。证据层级用 `observed_fact`、`inference` 或 `unverified_or_missing`。归属用 `author_observation`、`cited_work` 或 `hypothesis`。

## 草稿字段

- `nodes[]` 给 `id`、`label`、`type`、`scope`、`evidence[]`，可加 `aliases[]`、`properties`、`evidence_level`。范围用 `concept`、`paper_instance` 或 `identified_object`。类型优先用 `paper`、`researcher`、`material`、`sample`、`method`、`model_instance`、`dataset`、`task`、`experiment`、`condition`、`metric`、`result`、`claim`。
- `edges[]` 给 `id`、主语 ID `source`、宾语 ID `target`、`type`、`conditions[]`（字符串）、`evidence[]`，可加 `attribution`、`evidence_level`、`scope`。可保留任务专用类型。

| 边类型 | 方向 |
| --- | --- |
| `uses` / `evaluated_on` | 论文或实验 → 方法、材料或数据集 |
| `addresses` / `measured_by` | 方法 → 任务，任务或实验 → 指标 |
| `reports` / `produces` | 论文或实验 → 结论或定量结果 |
| `compares_with` / `outperforms` | 被评估对象 → 比较对象，附指标及条件 |
| `supports` / `contradicts` | 证据陈述 → 目标陈述 |
| `constrained_by` / `implements` | 实例或结果 → 条件，方法实例 → 方法概念 |

- `merge_decisions[]` 给 `from_id`、`into_id`、`scope`（`concept` 或 `same_object`）、`reason`、双方 `evidence[]`。概念合并要求相同类型和层级。实际对象对齐需要持久标识或同一性陈述。若草稿已直接使用共享节点，以 `node_id` 标明，并提供同样的理由和引文。
- `non_merge_decisions[]` 给候选 `from_id`、`into_id`、`reason` 和证据，记录同名异物、条件差异或身份不足，阻止自动合并该对。
- `conflicts[]` 可含 `id`、`nodes[]`、`edges[]`、`reason`、双方 `evidence[]`。分别保留条件和原陈述。可选 `uncertainty[]`、`status: "partial"` 和 `result_fields`。
- 增量把原 `knowledge_graph.json` 传给 `--existing-kg`，索引含全部存量锚点。在新节点合入旧节点时保留旧 ID，重指向草稿边。两个存量 ID 继续保留。碰撞的边用后缀区分。实际应用见 `change_records.action`（`added`、`merged`、`conflict`）。

## 查询

查询文件为数组或 `{"queries":[...]}`。每项给 `id` 和 `type`，可加 `question`、`source_id` 和 `limit`（默认 25）。实体参数接受 ID、唯一标签或别名。

| 查询类型 | 参数 |
| --- | --- |
| `neighbors` | `node`，可选 `direction: in/out/both`、`relation`、`condition`（完整条件字符串） |
| `path` | `source`、`target`，可选 `max_depth`、`relation`、`condition`。最短有向路径 |
| `by_type` | `entity_type` 或 `relation` |
| `cross_paper_shared` | 可选 `entity_type`。独立论文和有证据的身份决策共同限定结果 |
| `conflicts` | 可选 `node` 或 `source_id` |
| `entity_profile` | `node`，可用 `neighbors` 的过滤参数 |

结果保存 `status`、`subgraph`、`evidence`、`conflicts`、截断状态和执行参数。已执行但证据不足返回 `insufficient_evidence`。参数、对象或操作无法解析时返回 `unanswerable` 并附原因。未知操作的 `executed` 为 `false`。

## 主结果

`result.json` 记录 `case_id`、`status`、`sources`、`queries`、`merge_decisions`、`non_merge_decisions`、`uncertainty`、`change_records` 和产物路径。全文索引留在工作目录。GraphML 的 `record` 存原图谱 ID、证据和条件。

`output_contract` 可混用直接字段、字段名数组、`direct_fields`、`properties`、`required`、`allOf`、嵌套 `items` 和 `minItems`。已知图谱字段、`entities`、`relations`、`query_results` 等别名可按需投影。案例自定义字段由草稿 `result_fields` 提供有证据的值。查询默认写摘要，契约要求子图等详细字段时投影完整查询。早期检查点可包含空数组，定稿必须满足契约。

`--verify` 读保存的产物，检查锚点、引文、契约和指纹，并复跑查询。错误退出 1。建议性缺口进入 `warnings[]`。
