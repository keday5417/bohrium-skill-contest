---
name: editable-graphical-abstract
description: 从原论文和数据表制作或修订单页科研图形摘要，保留四面板可编辑 SVG 与 draw.io，支持外部 SVG 局部补丁、来源定位、真实 PDF 和 PNG 导出及独立验证。
---

# F05 v2.0 · 可编辑科研图形摘要

适用于 graphical_abstract 工单。先区分新建摘要、修改已有 F05 包、仅修外部 SVG。
以实际材料和工单为准。单页阅读顺序固定为问题→方法→结果→结论。
优先核对原始生物学文献和真实图表源数据。文件名和领域标签不能证明科学事实。
统计推断、实验设计和论文写作超出范围。保存可核查的阶段稿，再逐项改善。

Harbor 预算为 64 req / 900s / 16,384 tokens per response，单次上限含推理。

| 步骤 | 请求 | 秒 | 交付检查点 |
| --- | ---: | ---: | --- |
| 1 读工单与定位 | 10 | 150 | 原件、版本、契约、底图 |
| 2 审阅与建模 | 21 | 290 | 保存 spec.json 与证据锚点 |
| 3 首次渲染 | 8 | 120 | 可打开的源图、预览和阶段结果 |
| 4 目检与修订 | 19 | 250 | 复核语义、数据、布局与保源记录 |
| 5 独立验证 | 6 | 90 | 最终包与契约一致 |

## 1. 在工作区索引与定位

Python 3.9+ 标准库。安装目录只读，命令在同一 shell 运行。
本地将 F 换成 scripts/f05.py 的绝对路径，显式传 --case、--task 和 --out。

```sh
cd /app/work
export PYTHONDONTWRITEBYTECODE=1
F=/skills/weekly-skill/scripts/f05.py
C=/input/case.json
T=/input/task.md
O=/app/output
cat "$T" "$C"
python3 -S "$F" inspect --case "$C" --task "$T" --out /app/work
python3 -S "$F" locate --case "$C" --task "$T" --out /app/work --query "关键词"
```

读 inspection.json，逐一打开原件，核对 case_id、output_contract、source_id、版本与 SHA-256。
核对 PDF 正文、图注、方法、比较对象与限制。查看 CSV 表头、精度、缺值、单位和实验条件。
检查 starter_svg 的 ID、坐标、箭头和锁定区域。仅修底图时直接走第 4 步的独立路径。
locate 返回每份材料的首个命中。可用 --source-id paper 限定来源，查看 snippet 的上下文。
PDF 可直接引用 paper，工具关联 paper-text，保留原 PDF 和抽取层指纹。
页号从 1 开始，line 是抽取文本全局行号。非 PDF 的搜索结果页号为 null。
首先逐字匹配，失败才在同一来源折叠空白并做 NFKC，写回原文。指定 line 限定起始行。
不得把跨栏拼接当成原句。回看页面确认方向、否定词、上标和单位。
常规 PDF 使用可选 pdftotext -layout。无工具时仅内置读取本工具单页 PDF 的 ActualText。
扫描件、缺页或不可定位文本需记录缺口。不要凭印象补写原文。

## 2. 将审阅结果写入 /app/work/spec.json

先挑一条主线。p1 写对象和研究问题，p2 写实体、过程、方向和必要空间关系。
p3 突出原始数据支持的关键比较。p4 写证据允许的结论和适用范围，相关性不能升级为因果。
短语上图，次要参数、背景、限制和详细说明放 caption，最终检查 caption.md。
影响解释的条件与单位必须上图。比例尺只用有来源的标定值。
每个 item、entity、edge 都要有 evidence。标题中出现数字时使用 title_evidence。
文字用 quote，JSON 用 pointer，CSV 用 row 与 columns，记录从 1 开始且不计表头。
推论写 status 为 inference 并给 reason。歧义信息放 caption 并标 unverified_or_missing。
mode 为 replace 时必须列全 p1 到 p4，关闭自动段落和图表混入。省略 mode 时合并自动抽取。
模板 A 是 Illustrative Example，配套输入由 examples/run_examples.py 生成。
复制下方 JSON 后按真实材料替换来源、引文、字段和行号。示例中的 study、data 来自 case.json。

```json
{
  "mode": "replace",
  "preset": "elsevier_wide",
  "sources": [{"source_id":"scope","path":"scope.json"}],
  "panels": [
    {
      "panel_id":"p1",
      "items":[{"item_id":"drift","text":"Bench sensor drift",
        "evidence":[{"source_id":"study","line":2,"quote":"Bench voltage sensor readings drift."}]}],
      "caption":[{"text":"Room-temperature bench setup",
        "evidence":[{"source_id":"scope","pointer":"/setup"}]}]
    },
    {
      "panel_id":"p2",
      "entities":[
        {"entity_id":"offset","label":"Measure offset","evidence":[{"source_id":"study","quote":"Measure offset"}]},
        {"entity_id":"correct","label":"Apply correction","evidence":[{"source_id":"study","quote":"Apply correction"}]}
      ],
      "edges":[{"edge_id":"sequence","source":"offset","target":"correct",
        "evidence":[{"source_id":"study","quote":"Measure offset -> Apply correction"}]}]
    },
    {
      "panel_id":"p3",
      "chart":{"source_id":"data","kind":"bar","metric":"Endpoint error",
        "evidence":[{"source_id":"study","quote":"Endpoint error decreased in the bench comparison."}],
        "label_column":"label","value_column":"value","unit_column":"unit",
        "condition_column":"condition","unit":"mV","condition":"Room temperature","rows":[1,2]}
    },
    {
      "panel_id":"p4",
      "items":[{"text":"Lower error in bench checks",
        "evidence":[{"source_id":"study","quote":"Lower endpoint error in bench checks."},
          {"source_id":"data","row":1,"columns":["label","value","unit","condition"]},
          {"source_id":"data","row":2,"columns":["label","value","unit","condition"]}]}],
      "caption":[{"text":"Limited to this setup","evidence":[{"source_id":"scope","pointer":"/limit"}]}]
    }
  ]
}
```

每个微图最多六条原始记录。柱图用零基线，趋势图 trend 仅用于有序且可等距表达的记录。
数值直接取表中原始字符串。禁止无据数字、编造单位或条件，禁止混合不可比的口径。
缺关键数值或单位时只保留有依据的定性描述，以 partial 和 uncertainty 明示缺项。
表外元数据用 chart.evidence 绑定原文。附加契约字段可用顶层 result_fields 填入真实信息。

## 3. 输出可检查的阶段稿

```sh
python3 -S "$F" render --spec /app/work/spec.json --case "$C" --task "$T" --out "$O"
```

结构清晰的四节文本或 JSON 可改用下列命令，自动抽取后同样需要目检。
```sh
python3 -S "$F" run --case "$C" --task "$T" --out "$O"
```

如需预查，extract 写 extraction.json，plan 写 plan.json，用 --out /app/work。
画布可选 elsevier_wide 1328×531、widescreen_16_9 1280×720、journal_square 900×900。
默认 96 DPI，按工单用 --dpi 调整输出，PNG 使用 2× 超采样后缩回目标尺寸。

## 4. 目检并按需保源修订

打开 abstract.png 和 abstract.svg，按阅读顺序看缩略图和原尺寸。检查留白、裁切、箭头、字号和分层。
对照 panel_point_map.json 与 caption.md，确认要点、详注、原值、来源、方向和范围。
核对色觉友好双重编码，颜色配合形状、纹理或线型，灰度下仍能区分，图例与数据标记一致。
打开 abstract.pdf，对照 render_report.json 的尺寸、色彩、字形、文字边界与指纹。
可选工具 unavailable 仅记录可用性。缺字、复杂整形或实际检查失败需复核。
模板 B 是 Illustrative Example，保存为 /app/work/patch.json。两种入口各自只执行对应数组。

```json
{
  "operations":[
    {"op":"set_chart","panel_id":"p3",
      "sources":[{"source_id":"revised","path":"revised.csv","version":"v2"}],
      "chart":{"source_id":"revised","kind":"bar","metric":"Endpoint error",
        "label_column":"label","value_column":"value","unit_column":"unit",
        "condition_column":"condition","rows":[1,2]}},
    {"op":"set_label","panel_id":"p4","text":"Lower bench error at room temperature",
      "evidence":[{"source_id":"revised","row":1,"columns":["label","value","unit","condition"]},
                  {"source_id":"revised","row":2,"columns":["label","value","unit","condition"]}]}
  ],
  "svg_edits":[
    {"op":"replace_text","id":"label","text":"Corrected"},
    {"op":"set_attr","id":"link","attr":"stroke-width","value":"2"},
    {"op":"recolor","id":"sample","attr":"fill","color":"#0072B2"},
    {"op":"remove_element","id":"obsolete"}
  ]
}
```

已有 F05 包可就地更新，原件与修订稿保留在 revisions。也可另指定输出目录。
```sh
python3 -S "$F" edit --base "$O" --patch /app/work/patch.json --out "$O"
```
面板操作另有 set_title、set_theme、set_panel、add_item、remove_item、set_caption。
方法连线用 add_edge、remove_edge、reverse_edge。反向必须提供支持新方向的 evidence。
set_preset 会重新布局整页，自动选中四个面板。局部修订要核对未选面板 SHA-256 不变。
改数据后必须重新判断 p4 结论强度和适用范围，使用 set_label 或 set_panel 更新结论与证据。
仅修外部底图时使用下面的路径，按实际文件名替换 starter.svg。没有 --base 的 edit --starter 等价。
```sh
python3 -S "$F" patch-svg --case "$C" --task "$T" --starter /input/starter.svg --patch /app/work/patch.json --out "$O"
```
核查 changed_ids 和 preserved_ids。外部 SVG 保留原有分层，不自动生成四面板模型。
复杂滤镜、裁剪或不支持的路径会报错。保留原稿，明确说明未完成的导出和原因。

## 5. 最后一步必须独立验证

核查 result.json 的 case_id、原契约必填项、status、sources、uncertainty 和 change_records。
区分材料缺失、判断存疑和运行失败。partial 需说明影响范围。不要手改指纹或删除诊断。
验证失败按门禁定位错误，修正来源或补丁并重新导出。验证通过仍须由人或 Agent 审阅科学含义。
```sh
python3 -S "$F" verify --case "$C" --out "$O"
```
