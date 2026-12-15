---
name: scientific-schematic-generator-editor
description: Generate or locally revise scientific relationship, mechanism and process diagrams from papers, tables or starter SVGs. Preserve sources and editable text, check direction and data mappings, and deliver SVG, PDF, PNG and an auditable result.
---

# F01 v3.0 · 科研示意图生成与保源编辑

适用于 Harbor 的 editable_relationship_schematic。以实际工单和原始科学材料为准。
先判定任务是从头生成、基于模型修订，还是只修既有 SVG。不要覆盖原稿。
聚焦关系、层级、图例和数据映射。统计推断、原始图像分析和论文写作超出本工具范围。

## 1. inspect → locate，读原件并定位

Harbor 限额为 64 req / 900s / 16,384 tokens per response，单次上限包含推理。
建议按下表留出复核时间。不要把整篇论文反复放进回复。

| 阶段 | 请求上限 | 秒 | 检查点 |
| --- | ---: | ---: | --- |
| 读工单、索引和定位 | 10 | 140 | 原件齐备且能读取 |
| 选证据并建模 | 22 | 310 | 保存有锚点的 curated.json |
| 首次出图 | 8 | 110 | 保存可检查的阶段结果 |
| 看图、按需修订与复核 | 24 | 340 | patch-svg 或 edit 后独立 verify，要求退出 0 |

在 /app/work 执行。核心只用 Python 3.9+ 标准库，安装目录只读。
本地调用时在每个子命令后加 --input 和 --output，分别传入材料目录、结果目录。

```sh
cd /app/work
export PYTHONDONTWRITEBYTECODE=1
F=/skills/weekly-skill/scripts/f01.py
cat /input/task.md /input/case.json
python3 -S "$F" inspect --output /app/work
python3 -S "$F" locate --query "关键词"
```

从 input_index.json 核对 case_id、output_contract、源路径、版本、SHA-256 和 readable。
打开真实文件，检查正文上下文、图注、表头、条件、时间及补充材料。
优先用原始生物学来源和实际图表数据。领域标签、文件名和二手摘要不能替代事实。
role 为 starter_svg 的文件是底图候选。先核对原始 ID、分层、尺寸和需要保留的部分。
额外材料用 --material FILE，后续命令重复传入。不要把工作文件放回输入目录。
locate 用空格分隔查询词，按命中词数、连续短语、单行优先排序，最多返回 100 条。
候选可只命中部分词。核对上下文后复制 source_id 和 anchor，或直接回填 source_id、locator、excerpt。
PDF 页码和行号从 1 起，使用 pdftotext -layout 页内行号。扫描页或无法提取时明确说明。
文本只在指定页行范围内比对，允许 NFKC、空白折叠、软连字符及字母间行末断词。
JSON 可用 locator 中的 json_pointer，quote 必须是指针处完整原始 JSON 片段。

## 2. 一轮整理完整的 curated 规格

逐条确定实体同一性、作用条件和上下游。先写 /app/work/curated.json。
长论文推荐 mode 为 replace，只采用审阅后的完整模型，原文件和锚点仍会校验。
--curated-only 与 --curated FILE 配合可强制替换。默认 merge 合并自动抽取与补充。
仅 curated 接受 blocks/modules 作为 nodes、arrows/links 作为 edges、clusters 作为 groups。
annotations/callouts 以可编辑标注节点呈现，填写独立 id 和 text，不自动生成引线。
共享证据写在顶层 evidence 数组，用 evidence_id 或 id 命名，图元用 evidence_id 引用。
证据内可用 source、locator、excerpt。边上的 source 仍指起点，材料来源用 source_id。
status 的 verified/observed/fact、inferred/derived、missing/unverified 分别对应下列三种证据状态。
保留表格中的精确数值和单位，引用包括两者的原文片段。不同条件请分开建模。
observed_fact 只用于明确记载。inference 要写 reasoning，解释从证据到结论的步骤。
unverified_or_missing 表示存疑，记录缺口并请求人工核对。绝不编造基因、浓度、时间点或单位。
浓度等量需填 quantity。缺单位时保留值、空置 unit，检查 missing_measurement_unit。
抑制必须在靶点端画 T-bar，激活画箭头。被动句按施动者到受体还原，禁止倒转上下游。
包含关系用 containment 或父子分组，并列用 parallel。相关性不能推出 causal。
同一条件下相反的激活与抑制声明分别引用原文，保留双锚点并合并为 uncertain，无箭头。
逐一对照图例类别、颜色、线型及值域。检查小数点、前缀大小写、数量级和量纲。

### 模板 A · --curated（Illustrative Example）

以下模拟材料只用于试跑。将下列文本按 UTF-8 和 LF 保存为独立输入文件 sample.txt，含末尾换行。
给测试目录另备含 case_id 的 case.json 和 task.md。正式任务必须重新取证。
示例采用唯一文件的 sha256: 摘要作为 source_id，读取时解析成索引 ID。实际操作直接复制索引 ID。

```text
System includes Module.
Module contains A B C D E F G H I.
A activates B.
B inhibits C.
C causes D.
D contains E.
E is parallel to F.
F precedes G.
G flows to H.
H to I is uncertain.
A Baseline volume 5 mL
```

```json
{
  "mode": "replace",
  "groups": [
    {"group_id":"sys","label":"System","source_id":"sha256:77736c7f2cd0897dafc1f507416049c810c553e93414b85f5aee569c4f2424fe","anchor":{"locator":{"line_start":1,"line_end":1},"quote":"System includes Module."},"evidence_status":"observed_fact"},
    {"group_id":"mod","parent_id":"sys","label":"Module","source_id":"sha256:77736c7f2cd0897dafc1f507416049c810c553e93414b85f5aee569c4f2424fe","anchor":{"locator":{"line_start":1,"line_end":1},"quote":"System includes Module."},"evidence_status":"observed_fact"}
  ],
  "nodes": [
    {"node_id":"A","label":"A","group_id":"mod","source_id":"sha256:77736c7f2cd0897dafc1f507416049c810c553e93414b85f5aee569c4f2424fe","anchor":{"locator":{"line_start":2,"line_end":2},"quote":"Module contains A B C D E F G H I."},"evidence_status":"observed_fact"},
    {"node_id":"B","label":"B","group_id":"mod","source_id":"sha256:77736c7f2cd0897dafc1f507416049c810c553e93414b85f5aee569c4f2424fe","anchor":{"locator":{"line_start":2,"line_end":2},"quote":"Module contains A B C D E F G H I."},"evidence_status":"observed_fact"},
    {"node_id":"C","label":"C","group_id":"mod","source_id":"sha256:77736c7f2cd0897dafc1f507416049c810c553e93414b85f5aee569c4f2424fe","anchor":{"locator":{"line_start":2,"line_end":2},"quote":"Module contains A B C D E F G H I."},"evidence_status":"observed_fact"},
    {"node_id":"D","label":"D","group_id":"mod","source_id":"sha256:77736c7f2cd0897dafc1f507416049c810c553e93414b85f5aee569c4f2424fe","anchor":{"locator":{"line_start":2,"line_end":2},"quote":"Module contains A B C D E F G H I."},"evidence_status":"observed_fact"},
    {"node_id":"E","label":"E","group_id":"mod","source_id":"sha256:77736c7f2cd0897dafc1f507416049c810c553e93414b85f5aee569c4f2424fe","anchor":{"locator":{"line_start":2,"line_end":2},"quote":"Module contains A B C D E F G H I."},"evidence_status":"observed_fact"},
    {"node_id":"F","label":"F","group_id":"mod","source_id":"sha256:77736c7f2cd0897dafc1f507416049c810c553e93414b85f5aee569c4f2424fe","anchor":{"locator":{"line_start":2,"line_end":2},"quote":"Module contains A B C D E F G H I."},"evidence_status":"observed_fact"},
    {"node_id":"G","label":"G","group_id":"mod","source_id":"sha256:77736c7f2cd0897dafc1f507416049c810c553e93414b85f5aee569c4f2424fe","anchor":{"locator":{"line_start":2,"line_end":2},"quote":"Module contains A B C D E F G H I."},"evidence_status":"observed_fact"},
    {"node_id":"H","label":"H","group_id":"mod","source_id":"sha256:77736c7f2cd0897dafc1f507416049c810c553e93414b85f5aee569c4f2424fe","anchor":{"locator":{"line_start":2,"line_end":2},"quote":"Module contains A B C D E F G H I."},"evidence_status":"observed_fact"},
    {"node_id":"I","label":"I","group_id":"mod","source_id":"sha256:77736c7f2cd0897dafc1f507416049c810c553e93414b85f5aee569c4f2424fe","anchor":{"locator":{"line_start":2,"line_end":2},"quote":"Module contains A B C D E F G H I."},"evidence_status":"observed_fact"}
  ],
  "edges": [
    {"edge_id":"e1","source":"A","target":"B","kind":"activation","source_id":"sha256:77736c7f2cd0897dafc1f507416049c810c553e93414b85f5aee569c4f2424fe","anchor":{"locator":{"line_start":3,"line_end":3},"quote":"A activates B."},"evidence_status":"observed_fact"},
    {"edge_id":"e2","source":"B","target":"C","kind":"inhibition","source_id":"sha256:77736c7f2cd0897dafc1f507416049c810c553e93414b85f5aee569c4f2424fe","anchor":{"locator":{"line_start":4,"line_end":4},"quote":"B inhibits C."},"evidence_status":"observed_fact"},
    {"edge_id":"e3","source":"C","target":"D","kind":"causal","source_id":"sha256:77736c7f2cd0897dafc1f507416049c810c553e93414b85f5aee569c4f2424fe","anchor":{"locator":{"line_start":5,"line_end":5},"quote":"C causes D."},"evidence_status":"observed_fact"},
    {"edge_id":"e4","source":"D","target":"E","kind":"containment","source_id":"sha256:77736c7f2cd0897dafc1f507416049c810c553e93414b85f5aee569c4f2424fe","anchor":{"locator":{"line_start":6,"line_end":6},"quote":"D contains E."},"evidence_status":"observed_fact"},
    {"edge_id":"e5","source":"E","target":"F","kind":"parallel","source_id":"sha256:77736c7f2cd0897dafc1f507416049c810c553e93414b85f5aee569c4f2424fe","anchor":{"locator":{"line_start":7,"line_end":7},"quote":"E is parallel to F."},"evidence_status":"observed_fact"},
    {"edge_id":"e6","source":"F","target":"G","kind":"sequence","source_id":"sha256:77736c7f2cd0897dafc1f507416049c810c553e93414b85f5aee569c4f2424fe","anchor":{"locator":{"line_start":8,"line_end":8},"quote":"F precedes G."},"evidence_status":"observed_fact"},
    {"edge_id":"e7","source":"G","target":"H","kind":"directed","source_id":"sha256:77736c7f2cd0897dafc1f507416049c810c553e93414b85f5aee569c4f2424fe","anchor":{"locator":{"line_start":9,"line_end":9},"quote":"G flows to H."},"evidence_status":"observed_fact"},
    {"edge_id":"e8","source":"H","target":"I","kind":"uncertain","source_id":"sha256:77736c7f2cd0897dafc1f507416049c810c553e93414b85f5aee569c4f2424fe","anchor":{"locator":{"line_start":10,"line_end":10},"quote":"H to I is uncertain."},"evidence_status":"unverified_or_missing"}
  ],
  "categories": [
    {"category_id":"Baseline","label":"Baseline","color":"#246C80","linestyle":"solid","source_id":"sha256:77736c7f2cd0897dafc1f507416049c810c553e93414b85f5aee569c4f2424fe","anchor":{"locator":{"line_start":11,"line_end":11},"quote":"A Baseline volume 5 mL"},"evidence_status":"observed_fact"}
  ],
  "data_rows": [
    {"node_id":"A","category":"Baseline","quantity":"volume","value":5,"unit":"mL","source_id":"sha256:77736c7f2cd0897dafc1f507416049c810c553e93414b85f5aee569c4f2424fe","anchor":{"locator":{"line_start":11,"line_end":11},"quote":"A Baseline volume 5 mL"},"evidence_status":"observed_fact"}
  ]
}
```

## 3. run 出图并检查清晰度

```sh
python3 -S "$F" run --curated /app/work/curated.json
cat /app/output/render_report.json
```

默认输出到 /app/output。run 依次执行 extract、plan、render、export 和 verify。
extract 先写阶段性 result.json；单步重跑使用同一输出目录。结构化材料可直接 run。
检查 schematic_spec.json 的每条来源、方向和数量，核对 layout.json 的布局与分组。
按目标刊印尺寸打开 preview.png，确认模块层级清楚、分组边界正确、面板编号齐全。
逐边追踪有向箭头流向和端点。图例须覆盖全部类别，颜色、线型和单位须与数据一致。
文字不得重叠、截断或被连线遮挡。检查换行与留白，未通过时局部修订并复看。
对照 schematic.svg 的原生文字、marker-end 和图层，以及 schematic.drawio 的连接端点。
检查 PDF 实际 MediaBox、字体嵌入、字形边界、DeviceRGB、最细描边和 PNG 像素。
--dpi 支持 36 至 600，默认 144。单页默认每 SVG px 对应 0.75 pt。
优先使用外部工具，失败则用 stdlib_svg_png。无 pdfinfo 或 pdftotext 时显示 unavailable。
若缺字、复杂排版、期刊参数不符或输入无法核实，保留 partial 和具体原因。

## 4. 按需 patch-svg 或 edit，最后 verify

### 模板 B · --edits（Illustrative Example）

将下面的对象保存为 /app/work/edits.json。模型取 edits，独立底图取 svg_edits。
独立补丁也可单独用 edits 数组。示例底图需包含 caption、frame、sample、obsolete 四个 ID。
模型示例中没有新科学证据的改动会保留为待确认。正式使用应补 source_id、anchor、evidence_status。

```json
{
  "edits": [
    {"op":"rename_node","node_id":"B","label":"B (review)"},
    {"op":"update_edge","edge_id":"e1","kind":"inhibition","directed":true},
    {"op":"add_node","node_id":"J","label":"J","group_id":"mod"}
  ],
  "svg_edits": [
    {"op":"replace_text","id":"caption","text":"Updated sample"},
    {"op":"set_attr","id":"frame","attr":"stroke-width","value":2},
    {"op":"recolor","id":"sample","fill":"#246C80"},
    {"op":"remove_element","id":"obsolete"}
  ]
}
```

先将基线保存在 /app/work/base，输出写入独立目录。以下两条按输入选一条。
模型有更新表时追加 --data /app/work/revised.tsv，先按稳定 ID 更新数据，再执行操作。

```sh
python3 -S "$F" edit --base /app/work/base --edits /app/work/edits.json
python3 -S "$F" patch-svg --base-svg /input/starter.svg --edits /app/work/edits.json
```

edit --base-svg 未找到匹配模型时也走独立补丁。含模型的手工标注图请同时提供 --base。
模型还支持 update_node、remove_node、rename_group、recolor_group、reverse_edge、
add_edge、remove_edge 和 update_category。各参数见 README.md。先删关联边再删节点。
保留所有原节点框的位置和尺寸，新增节点寻找空位。空间冲突时精简标签或重新审阅分组。
检查 edit_base.svg 与 edit_diff.json 的哈希、保留项、变更项以及实际 XML 字节范围。
独立底图不推断模型语义。对照原件检查文字、样式和渲染器未覆盖的特性。

### 交付与门禁

确认 /app/output/result.json 保留 case_id、sources、uncertainty、change_records 与全部契约字段。
额外字段用 --fields FILE 提供已核实值，不能覆盖核心记录。核对实际产物路径与指纹。
区分缺失材料、证据不确定、导出失败。不要凭通过几何校验宣称科学结论成立。
模板 A 的未决关系应为 partial。缺少必填字段或伪造导出件必须修复，不能跳过门禁。
每次改完重新导出或重跑相应编辑。保留原件和操作文件以便重放。
最后一步必须独立执行 verify。退出 1 时按 FAIL 定位并修复，退出 0 仍须如实交代未决项。

```sh
python3 -S "$F" verify
```
