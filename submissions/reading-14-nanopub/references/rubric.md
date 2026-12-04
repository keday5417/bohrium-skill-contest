# 断言审阅量表

按实际问题制作一张表，每行写问题编号、断言 ID、证据锚、机器诊断与人工裁定。一个问题可支持几条断言，空白需要能回溯到阅读边界。附条件的结果与作者意见都可成条，记清各自的真假判据和归属。

## 字段字典

| 字段 | 值和复核动作 |
| --- | --- |
| `case_id`、`status` | `case_id` 逐值保留。`status` 依据任务覆盖和真实缺口，使用契约允许的状态。 |
| `sources[]` | 保留 `source_id`、所读文件和实际 `sha256`、`bytes`，按材料版本分别记录。 |
| `nanopublications[].id` | 每条发布记录稳定且唯一。四图形态用绝对 IRI。可用案例作用域内的 URN。 |
| `head` | 图 ID 与 `assertion`、`provenance`、`pubinfo` 引用。引用值对应目标图的 `id`。 |
| `assertion` | `id`、独立 `statement`、`subject`、`relation`、`object`、适用 `conditions` 和 `confidence_basis`。有统计、否定或归属限定时写入陈述或限定字段。 |
| `provenance` | `id`、本条 `assertion` 图引用及 `evidence[]`。一组片段共同支持一个判断。 |
| `evidence[]` | `source_id`、`locator`、`quote`、`evidence_type`、`attribution`。PDF 带物理 `page`，重复片段加零起算 `char_start`。表格与 OCR 留视觉核对说明。 |
| `pubinfo` | `id`、本条 `nanopublication` ID、`paper_id`、`authors`、`year`、`version`。已填值通过 `metadata_evidence` 按字段回查。无可核记录写 `not_reported`。 |
| `uncertainty[]` | 缺失、不可访问、冲突、材料外推分别记类型、影响的问题和所需证据。 |
| `change_records[]` | 记录实质修订的锚或 ID、动作和依据。 |
| `self_check` | 记录结构、已核引文、警示及文件数值。科学支持强度需读者复核。 |

## 逐条裁定

| 项目 | 通过判据 | 需要复查的情况 |
| --- | --- | --- |
| 原子性 | 能写出一个现实反例推翻主张，条件和谓词方向都可查。 | 只改变精度而不改变耗时即可推翻半句时，给两个谓词独立 ID。联合配方或联合检验保留组合对象。 |
| 证据最小充分 | 逐个删除引文，删掉任一个都会丢失关系、实体、量值或适用范围。 | 证据只给数字时回读表头、单位和组别。跨页引用保留两端和顺序。 |
| 否定与强度 | 断言保留比较基准、方向、原量词、单位、条件与证据等级。 | 相关、先后、估计和作者推想应有各自的文字与来源。统计未显著要回查检验及阈值。 |
| 可追溯 | 精确定位指向所读版本，元数据能逐项回原件。 | 标识、作者、年份或版本在相似文件之间冲突时保存两份锚，先确认它们对应同一版。 |
| 可解析 | 原契约的必填项与声明文件通过。机读导出与相同证据对应。 | RDF 图链接有断点、重复 ID 或孤图时修复引用关系再导出。 |

## 谓词与边界

用任务定义的词表优先。自由关系兼顾主客体方向、对照与语气。以下词用于可复用的教学练习。

- `measured_as` 连接测量量与报道值或定义。保留统计量、样本、单位和测定方法。
- `increases` / `decreases` 连接干预或比较因素与结局。区分描述性的组间高低和设计支持的变化方向。
- `correlates_with` / `associated_with` 连接观察变量。`causes` 仅在原文与研究设计支持时使用。
- `outperforms` / `underperforms` 连接被评估方法和基线。指标与检验口径一同保存。
- `supports` / `contradicts` 连接观察与假说。`requires` 标记必要条件。超出词表可用明确关系并定义角色及使用依据。

## 审计结果的处理

`paragraph_as_assertion` 和 `compound_predicates` 给出待拆分记录。判断条件、列举和独立谓词的作用范围后再改。`locator_missing`、`quote_mismatch`、`page_mismatch` 或 `offset_mismatch` 要回原文复核报告的 `nearest`。同一锚内的重复引文用字符起点消歧。`metadata_unsubstantiated` 表示某个出版值还需原文支持，`metadata_value_mismatch` 表示现有引文没有该值。材料确实没有记载时，用 `not_reported` 并写明对任务的影响。

参考断言、拆解练习及反例见 [20 条教学材料](nanopub_rubric_and_20_examples.md)。复跑示例可检查机器字段和引文，科学判断按上表逐条确认。
