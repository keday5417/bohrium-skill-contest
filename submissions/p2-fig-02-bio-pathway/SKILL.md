---
name: biological-mechanism-pathway-diagram
description: Generate or locally edit source-grounded biological mechanism and pathway diagrams with distinct gene and protein notation, compartment-aware routing, linked experimental data, editable SVG and draw.io, vector PDF and verified previews.
---
# 生物机制与通路图

从实际材料生成可编辑的通路图，或在已有图稿上局部修订。
Harbor 预算为 64 req / 900s / 16,384 tokens per response，含推理。
优先保存有来源的基线，把剩余时间用于原文、数据和图面复核。

## 1. 找到原始文件

先读 /input/case.json、/input/task.md、output_contract 和实际材料。
不要根据领域标签猜图。原论文、原始表格和原稿决定事实与修改范围。
工作目录 /app/work，最终交付 /app/output，脚本目录只读。
以下命令在同一 shell 中运行。本地使用时按实际路径替换变量。

```sh
export PYTHONDONTWRITEBYTECODE=1
F=/skills/weekly-skill/scripts/f02.py
C=/input/case.json
W=/app/work
O=/app/output
python3 -S "$F" inspect --case "$C" --work "$W"
python3 -S "$F" locate --case "$C" --query "SMAD" --limit 8
```

把 SMAD 换成任务中的实体、指标或原文短语。
inspect 写 inspection.json，查看 sources、starter_svgs、documents 和 uncertainty。
locate 返回 JSON 数组，逐项含 source_id、file、locator、snippet。
优先使用材料清单里的 source_id。自动生成的 ID 从输出复制。
文本和 CSV/TSV 采用 line:N，JSON 采用 #/路径，XLSX 首表采用 row:N。
PDF 用 page:N，优先 pdftotext，后备读取简单 FlateDecode 文本流。
扫描页、复杂字库、跨栏和图内文字需要查看原页。无命中不代表无证据。

## 2. 尽早建立基线

新图先运行一次默认自动抽取。有既有 SVG 保源要求时先看第 5 节。
默认 run 读取结构化通路、受控文本或明确短句，关联数据表并执行门禁。

```sh
python3 -S "$F" run --case "$C" --out "$O" --work "$W"
```

查看 result.json 的 status、uncertainty 和 change_records。
检查 spec.json 中实体、关系、图例依据和输入约束是否完整。
若无可画实体，查看阶段性结果并按原文整理模板 A。不要重复同一失败命令。
仅需少量改动就保留原稿，用第 5 节的 edit。
已有可用基线时，先在 "$W/candidate" 试跑改稿，再把通过复核的版本交付。
不要把工作文件放进输入目录，以免被识别为新材料。

## 3. 模板 A · model.json

适用于论文、长句、多分支、同名实体或自动抽取遗漏。
以下均为示例 / Illustrative Example。示例输入在 case 的 materials 声明 source_id 为 notes。
示例 notes.txt 第一行是 “Human cytoplasmic proteins A and B. A activates B.”
第二行是 “A inhibits B under condition II.”。示例符号和条件只用于接口测试。
实际任务需替换所有示例字段、物种、定位、条件及来源。

```json
{
  "title":"Illustrative Example", "species":"human",
  "entities":[
    {"id":"a","label":"A","entity_type":"protein","symbol":"A","location":"cytosol","source_id":"notes","locator":"line:1"},
    {"id":"b","label":"B","kind":"protein","symbol":"B","compartment":"cytoplasm","source_id":"notes","locator":"line:1"}
  ],
  "edges":[
    {"id":"ab","source":"a","target":"b","edge_type":"activates","evidence_status":"observed",
     "evidence":{"source_id":"notes","locator":"line:1","quote":"A activates B"}}
  ]
}
```

```sh
python3 -S "$F" run --case "$C" --model "$W/model.json" --out "$O"
```

有效模型图优先，仍使用真实 case、原始材料和表格。请给出完整涉及的节点和边。
未识别到模型图时沿用默认选择和抽取。不要添加严格替换开关。
实体、区室和边可共用 evidence_id，顶层 evidence 数组按 evidence_id 定义。
也可用内联 evidence，或直接写 source_id、locator、quote。
证据状态 observed_fact 为材料明示，inference 需 reasoning，无法确认用 unverified_or_missing。
PDF 尽量给出可匹配的 quote。只在实际复核原页后设置 reviewed_original 为 true。
此时 evidence 还需 page:N 和 quote 或 paraphrase，未机械核对的内容会留痕。
禁止把模型 JSON 自身当作原始依据。禁止使用由 unit、下划线、id 拼成的保留键。

## 4. 核对机制与数据

- 对照物种、命名权威、官方符号、旧名和别名，保留 accession 和来源版本。
- 人类基因 *TP53*、小鼠基因 *Tp53* 斜体，蛋白 p53 正体。标签中不写星号。
- gene、protein、complex、metabolite、small_molecule、cell_type 分别建实体。
- 同名基因与蛋白、不同区室或状态用不同 entity_id。边优先引用 ID。
- 复合物用 members 列出成员 ID，核对双轮廓和成员名称。不要混淆家族与成员。
- 配体放 extracellular，跨膜受体用 plasma_membrane 并设 transmembrane 为 true。
- 核对受体骑跨双层质膜、胞质与核内层次、转运穿膜以及反馈和分支方向。
- 激活 activation 用实心箭头，抑制 inhibition 用 T 形端点。
- 修饰 modification 用空心箭头，modification 字段填 +P、Ub 或 Ac。
- 结合 binding 用双圆点，转运 transport 用双尖括头。
- 未核实关系 uncertain 用虚线与问号。方向不明写 direction 为 unknown。
- 缺端点保留带标签占位。不得编造方向、机制、支持强度或任何数值。
- CSV/TSV/XLSX 表用 entity_id,log2FC,p_val 或 edge_id,confidence。
- 多个表可重复传 --csv。按符号匹配有歧义时核查 species、kind 和 ID。
- log2FC 在 −2 到 +2 连续映射，超界用端色。p_val 小于 0.05 用粗框和星号。
- confidence 从 0 到 1 对应线宽 1.4 至 3.6。核对图例、表行和 data_mapping。
- 缺数据保留基础样式，冲突记录原因。模型内手写数值不能代替原表。

## 5. 模板 B · patch.json

### F02 配对源文件

把原 spec.json 和 pathway.svg 留在同一基线目录。新输出目录必须与原稿分开。
下例把模板 A 的图切换到第二种条件，实际修改必须依据任务范围。

```json
{
  "reason":"Illustrative Example, condition II",
  "operations":[
    {"entity_id":"a","label":"Protein A"},
    {"edge_id":"ab","kind":"inhibition","source_id":"notes","locator":"line:2","quote":"A inhibits B"}
  ]
}
```

```sh
python3 -S "$F" edit --spec "$W/base/spec.json" --svg "$W/base/pathway.svg" \
  --patch "$W/patch.json" --out "$O"
```

改方向可用 reverse 为 true。改边语义需新证据。更新表格可追加 --csv。
检查 edit_diff.json 的 preserved_ids、几何和变化记录。标签过长先缩短或重新布局。

### 外部静态 SVG

从 starter_svgs 找原图，对照 XML 中实际 id。不要把既有图重新画成通路模板。
以下示例针对 label、box、link、obsolete 四个 ID，按需删减操作。

```json
{
  "reason":"Illustrative Example",
  "operations":[
    {"op":"replace_text","id":"label","text":"Protein A"},
    {"op":"set_attr","id":"box","attr":"stroke-width","value":2},
    {"op":"recolor","id":"link","attr":"stroke","color":"#22564f"},
    {"op":"remove_element","id":"obsolete"}
  ]
}
```

```sh
python3 -S "$F" patch-svg --svg /input/starter.svg --patch "$W/patch.json" \
  --case "$C" --out "$O" --dpi 144
```

仅处理静态 UTF-8 SVG。拒绝脚本、外链、实体声明和不支持的图元。
文本替换定位叶节点。检查 figure.svg、figure.pdf、preview.png 与 original.svg。
request.json 和 external.json 供独立重放，核对未触及字节和 change_records。

## 6. 最终交付与独立门禁

模型图交付分层 pathway.svg、可编辑 pathway.drawio、pathway.pdf、preview.png 和 spec.json。
render_report.json 记录尺寸、字体、DPI、后端和检查。可选工具缺失见 tool_notes。
PNG 依次尝试 pdftoppm、rsvg-convert、stdlib_svg_png。模型默认 120 DPI。
打开预览检查标签遮挡、缺字、膜线、箭头、徽标、图例和条件说明。
保留 case_id 和原 output_contract。特有字段用 --fields 指向复核后的 JSON 对象。
模型可用 export --out 指定已有输出目录重导出，补充 --fields 或 --dpi。
禁止虚构软件可用性、数据、实验结论或评测结果。

```sh
python3 -S "$F" verify --case "$C" --out "$O"
```

退出码 0 表示已保存工件通过门禁。partial 仍需说明缺失证据与导出限制。
退出码 1 时查看首条诊断，核对必填字段、minItems、指纹和图面约束。
修正源数据或操作后重新导出并独立 verify。无法补齐时保留诚实状态与原因。
本地示例与格式边界见 [README.md](README.md)。
