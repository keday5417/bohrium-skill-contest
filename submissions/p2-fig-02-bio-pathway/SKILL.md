---
name: biological-mechanism-pathway-diagram
description: Generate or locally edit source-grounded biological mechanism and pathway diagrams with distinct gene and protein notation, compartment-aware routing, linked experimental data, editable SVG and draw.io, vector PDF and verified previews.
---

# F02 v2.0 · 生物机制与通路图

用于 biological_mechanism_pathway 的新绘图、局部修订与交付检查。
先区分原始文献、数据表、编辑底图和工作说明。以实际案例的任务与契约为准。
保留可编辑文本和来源版本。统计推断、实验设计及论文写作超出本工具范围。

## 1. 读原件并定位证据

Harbor 预算为 64 req / 900s / 16,384 tokens per response，单次上限包含推理。
建议按下表留出查漏和复核时间，尽早保存可检查的阶段结果。

| 阶段 | 请求 | 秒 | 完成条件 |
| --- | ---: | ---: | --- |
| 读原件 | 10 | 140 | 已读工单、材料索引、正文与表头 |
| 证据建模 | 22 | 310 | 保存带源锚点的 model.json |
| 首次生成 | 8 | 110 | 保存可编辑稿与导出件 |
| 目检和修订 | 18 | 250 | 逐边对照原文，确认局部差异 |
| 最终验收 | 6 | 90 | 独立 verify 并说明限制 |

核心只用 Python 3.9+ 标准库。安装目录只读，运行中间件写在 /app/work。
本地可显式指定 --case、--work 和 --out，详见 README.md。

```sh
export PYTHONDONTWRITEBYTECODE=1
mkdir -p /app/work
cd /app/work
F=/skills/weekly-skill/scripts/f02.py
cat /input/task.md /input/case.json
python3 -S "$F" inspect
python3 -S "$F" locate --inspection inspection.json --query "关键词"
```

读取 inspection.json 的 sources、documents、editable_assets 和 uncertainty。
确认 case_id、output_contract、source_id、版本和 SHA-256。额外材料用 --material FILE。
starter_svg 是候选底图，先看原图和 XML，列出需要修改与保护的 ID。只改底图可直接到第 4 步。
逐页读原始文献、图注和补充材料，查明实验条件。不要依据领域标签或文件名补造内容。
locate 最多返回 100 条匹配行。复制原行内短引文，结合上下文判断方向、否定和适用范围。
PDF 由 pdftotext -layout -enc UTF-8 按页读取。page 从 1 起，line 是全文行，page_line 是页内行。
用 page:N 或 line:N 引用原 PDF 的 source_id。跨行短引文用同页或 line:N-M。
精确子串优先。仅在给定窗口做 NFKC 和空白折叠，不放宽大小写、数值或来源。
无工具或扫描页需亲读原页后才能写 reviewed_original 为 true、page:N 和 quote 或 paraphrase。
人工复核会标记 reviewed_by_caller 和核验限制。无法读取时列出缺口，不假装读过。
CSV 先查表头、行键、单位和重复记录，行号包含表头。JSON 可按 #/路径 引用，SVG 按 #元素ID 引用。

## 2. 整理 /app/work/model.json
推荐使用 "mode": "replace" 或 --model-only 配合 --model，提交完整审阅图。
逐条提供实体、区室和边的 evidence，引用原始材料的 source_id、locator、quote。
可在顶层 evidence 数组定义 evidence_id，再在多处引用。不要让模型文件为自身作证。
observed_fact 仅用于明确记载，inference 必须有 reasoning，未决证据用 unverified_or_missing。
分清不同物种、条件、家族、成员及活化状态。用独立 ID 标识同名基因、蛋白和不同区室状态。
基因斜体，人类 *TP53* 全大写，小鼠 *Tp53* 首字母大写。蛋白 p53 正体。复核官方符号和别名。
复合物用双轮廓，members 指向真实成员 ID。家族泛称不能当作某个成员或已组装的复合物。
配体位于胞外，跨膜受体骑跨双层质膜。转录因子入核前后分开表示，转运线应穿过核膜。
按施动者到靶点还原被动句。激活实心箭头与抑制 T-bar 绝不画反，结合双圆点不暗示激活。
修饰用空心箭头和 +P、Ub 或 Ac，转运用双尖括头，反馈显式标 feedback 并查回路。
未核实关系显示虚线和问号。缺方向或同条件相反调控要保留 partial 并说明冲突。
仅当原文明确报告无方向关联且引文已核实时，才用 documented_association 和 unknown 表示该事实。
不要把缺证据的边声明为已记录关联。严禁编造基因、浓度、时间点、p 值或置信度。

### 模板 A · --model（Illustrative Example）

以下是模拟材料，仅用于试跑。另建输入目录，将下面的文本保存为 notes.txt。
同目录建 task.md 和内容为 `{"case_id":"demo","materials":[{"path":"notes.txt","source_id":"notes"}]}` 的 case.json。
将 JSON 代码块存为 model.json，正式任务须替换所有示例声明和引文。

```text
Human model. Extracellular L, plasma membrane receptor R, cytoplasm A, B and ATP, nucleus G.
L binds R. R activates A. A inhibits R in feedback.
R phosphorylates B. A ubiquitinates B. B acetylates A.
A binds B. The AB complex enters the nucleus and activates gene G.
ATP and B are associated without known direction.
Revision: A inhibits R instead of R activating A. Cytoplasmic C binds B.
```

```json
{
  "mode":"replace","species":"Homo sapiens","title":"Illustrative Example | Signal and feedback",
  "evidence":[
    {"evidence_id":"places","source_id":"notes","locator":"line:1","quote":"Human model. Extracellular L, plasma membrane receptor R, cytoplasm A, B and ATP, nucleus G."},
    {"evidence_id":"pair","source_id":"notes","locator":"line:4","quote":"A binds B. The AB complex enters the nucleus and activates gene G."}
  ],
  "compartments":[
    {"compartment_id":"extracellular","evidence_id":"places"},
    {"compartment_id":"plasma_membrane","evidence_id":"places"},
    {"compartment_id":"cytoplasm","evidence_id":"places"},
    {"compartment_id":"nucleus","evidence_id":"places"}
  ],
  "entities":[
    {"entity_id":"l","kind":"protein","label":"L","official_symbol":"L","role":"ligand","compartment_id":"extracellular","evidence_id":"places"},
    {"entity_id":"r","kind":"protein","label":"R","official_symbol":"R","role":"receptor","transmembrane":true,"compartment_id":"plasma_membrane","evidence_id":"places"},
    {"entity_id":"a","kind":"protein","label":"A","official_symbol":"A","compartment_id":"cytoplasm","evidence_id":"places"},
    {"entity_id":"b","kind":"protein","label":"B","official_symbol":"B","compartment_id":"cytoplasm","evidence_id":"places"},
    {"entity_id":"m","kind":"metabolite","label":"ATP","compartment_id":"cytoplasm","evidence_id":"places"},
    {"entity_id":"ab","kind":"complex","label":"AB","members":["a","b"],"compartment_id":"cytoplasm","evidence_id":"pair"},
    {"entity_id":"n","kind":"complex","label":"AB","members":["a","b"],"compartment_id":"nucleus","evidence_id":"pair"},
    {"entity_id":"g","kind":"gene","label":"G","official_symbol":"G","compartment_id":"nucleus","evidence_id":"places"}
  ],
  "edges":[
    {"edge_id":"act","source":"r","target":"a","kind":"activation","evidence":{"source_id":"notes","locator":"line:2","quote":"R activates A."}},
    {"edge_id":"stop","source":"a","target":"r","kind":"inhibition","feedback":true,"evidence":{"source_id":"notes","locator":"line:2","quote":"A inhibits R in feedback."}},
    {"edge_id":"ph","source":"r","target":"b","kind":"modification","modification":"+P","evidence":{"source_id":"notes","locator":"line:3","quote":"R phosphorylates B."}},
    {"edge_id":"ub","source":"a","target":"b","kind":"modification","modification":"Ub","evidence":{"source_id":"notes","locator":"line:3","quote":"A ubiquitinates B."}},
    {"edge_id":"ac","source":"b","target":"a","kind":"modification","modification":"Ac","evidence":{"source_id":"notes","locator":"line:3","quote":"B acetylates A."}},
    {"edge_id":"bind","source":"a","target":"b","kind":"binding","evidence_id":"pair"},
    {"edge_id":"move","source":"ab","target":"n","kind":"transport","evidence_id":"pair"},
    {"edge_id":"gene","source":"n","target":"g","kind":"activation","evidence_id":"pair"},
    {"edge_id":"ligand","source":"l","target":"r","kind":"binding","evidence":{"source_id":"notes","locator":"line:2","quote":"L binds R."}},
    {"edge_id":"assoc","source":"m","target":"b","kind":"uncertain","direction":"unknown","documented_association":true,"evidence":{"source_id":"notes","locator":"line:5","quote":"ATP and B are associated without known direction."}}
  ]
}
```

## 3. 生成并目检

```sh
python3 -S "$F" run --model /app/work/model.json
cat /app/output/render_report.json
```

有结构化原始图可直接 run。该命令依次执行检查、抽取、布局、渲染、导出和验收。
只选指定表可重复加 --csv FILE。表内数值按行绑定，避免把数值直接填进审阅模型。
表达表用 entity_id,log2FC,p_val，置信度表用 edge_id,confidence，核对 data_mapping 的行锚点。
图例蓝到橙表示 log2FC 从 −2 到 +2，超出范围截色。p_val < 0.05 用粗框和星号。
confidence 在 0 至 1 时线宽从 1.4 到 3.6。缺测沿用基础样式，绝不填零。
打开 preview.png，检查交叉遮挡、徽标与端点、双膜、换行、字体及图例，逐边对照正文。
看 pathway.svg 的图层、ID、可编辑文字与颜色，检查 pathway.drawio 的连接源、靶点和区室。
打开 pathway.pdf 核对单页、尺寸、字形和细线。PDF 按 96 px/in 换算，预览默认 120 DPI。
render_report.json 记录实测像素、字体与工具。pdftoppm 或 rsvg-convert 失败后走 stdlib_svg_png。
缺 pdfinfo 或 pdftotext 记 unavailable。缺字、复杂整形或实际核验失败需复查。

## 4. 局部修订并重查预览

### 模板 B · --patch（Illustrative Example）

保存为 /app/work/patch.json。模型修订读取 operations，独立底图读取 svg_edits。
示例底图含 caption、frame、sample、obsolete 四个 ID。实际操作前逐个比对原稿。
可另存 update.csv，表头为 entity_id,log2FC,p_val,edge_id,confidence，模拟数据行为 g,1,0.01,act,0.8。

```json
{
  "reason":"Illustrative Example | apply revision in notes",
  "operations":[
    {"op":"rename_entity","entity_id":"r","label":"Receptor R"},
    {"op":"update_entity","entity_id":"a","aliases":["Factor A"]},
    {"op":"remove_edge","edge_id":"stop"},
    {"op":"update_edge","edge_id":"act","reverse":true,"kind":"inhibition","feedback":true,"source_id":"notes","locator":"line:6","quote":"A inhibits R"},
    {"op":"add_entity","entity_id":"c","kind":"protein","label":"C","official_symbol":"C","species":"Homo sapiens","compartment_id":"cytoplasm","source_id":"notes","locator":"line:6","quote":"Cytoplasmic C"},
    {"op":"add_edge","edge_id":"cb","source":"c","target":"b","kind":"binding","source_id":"notes","locator":"line:6","quote":"Cytoplasmic C binds B."}
  ],
  "svg_edits":[
    {"op":"replace_text","id":"caption","text":"Revised pathway"},
    {"op":"set_attr","id":"frame","attr":"stroke-width","value":2},
    {"op":"recolor","id":"sample","fill":"#276477"},
    {"op":"remove_element","id":"obsolete"}
  ]
}
```

把基线另存到 /app/work/base，避免覆盖输入。下列调用按任务选一条，更新表可省略。

```sh
python3 -S "$F" edit --spec base/spec.json --svg base/pathway.svg --patch patch.json --csv update.csv
python3 -S "$F" patch-svg --svg /input/starter.svg --patch patch.json
```

edit --svg 缺 --spec 时也走外部补丁。外部图不推断生物模型，不附造 draw.io。
remove_entity 前先移除关联边并更新复合物成员。rename_compartment 只改标题。
保留实体的框与位置锁定，新增实体只能占空位。无空间时缩短标签或重新审阅布局。
对照 edit_base.svg 与 edit_diff.json 的 SHA-256、保留和变更 ID，重做第 3 步目检。

## 5. 独立交付检查

核对 /app/output/result.json 的 case_id、status、sources、uncertainty、change_records 和原 output_contract。
特有字段用 --fields FILE 补充已核实内容。检查必填项、minItems、实际路径和 artifact_manifest。
保留原件、补丁及更新表供重放。区分材料缺失、无法判定和运行失败，说明 partial 的具体限制。
最后一步必须执行 verify。退出 1 时修正后重新导出并复验。通过门禁仍须复核科学判断。

```sh
python3 -S "$F" verify
```
