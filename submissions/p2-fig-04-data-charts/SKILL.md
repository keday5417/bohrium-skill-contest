---
name: scientific-data-chart-generator-editor
description: "从 CSV、TSV、JSON、XLSX 生成和修订源数据绑定科研图表。支持柱状图、折线图、散点图、箱线图、热图、多面板期刊样式、PDF 证据定位和外部 SVG 局部补丁。纯 Python 标准库导出可编辑 SVG、矢量 PDF、PNG，提供图元与单元格双向追溯和几何反算校验。"
---

# 科研数据图表生成与编辑

读实际文件，按原案例交付。Harbor 预算为 64 req / 900s / 16,384 tokens 每次响应（含推理）。
尽早保存可复核的产物。示例数值、名称及证据仅用于演示，正式规格逐项换成案例事实。

## Harbor 四阶段建议预算（先到请求或时间上限就收束本阶段）

### 1. 读取契约与材料（10 次 / 120 秒）
```sh
cd /app/work
export PYTHONDONTWRITEBYTECODE=1
F=/skills/weekly-skill/scripts/f04.py
cat /input/task.md /input/case.json
python3 -S "$F" inspect --case /input/case.json
```

确认 case_id、output_contract、spec_available、input_files、starter_svgs。
用实际路径、工作表名和关键词替换下列示例。原始数据和任务要求优先于领域标签。

```sh
python3 -S "$F" extract --file /input/bar.csv --limit 6
python3 -S "$F" extract --file /input/data.xlsx --sheet Results
python3 -S "$F" locate --case /input/case.json --query "IL6 concentration ng/mL n" --limit 8
python3 -S "$F" locate --case /input/case.json --file paper.pdf --query "p <"
```

locate 检索 MD、TXT、PDF、CSV、TSV、JSON、XLSX，返回 hits 中的文件、定位和原文。
空格分词，全目录按覆盖词数排序。查 columns、row_context 及同页至多三行的脚注，复核原始表头与 n。
检索容忍 NFKC、软连字符与断行断词。原文定位用于核对，数值必须由 extract 读取对应单元格。
PDF 优先按版面提取，后备只读简单文字流。扫描页、特殊编码、断行和表格列序需对照原页。
编辑外部图前查看 starter.svg 的实际 id、层级、文字和样式。

### 2. 选择一个交付路径（26 次 / 390 秒）

**发表前绑定清单**
- 离散组比较用零基线柱图，有序趋势用折线，成对连续测量用散点，缺测保留断点。
- 有五数概括才画箱线，双分类矩阵用热图并标色条单位。不同量纲分面，注明各轴尺度。
- 逐面板核对 source_id、行号、列名、原始小数、轴标题、单位与倍率。禁止补点、平滑替值或猜测单位。
- 核实 n 是每组还是总数，区分 SD、SEM、置信区间和绝对端点。显著性与回归只引用已有结果。
- 用色盲友好配色，检查灰度对比度、线型与图例对应，在投稿尺寸复核字号、留白和裁切。
- 先保存可验证的图稿或有明确缺口的 partial，预留最后阶段重验时间。

若已有完整 chart_spec、规格路径或直接 panels，执行下列命令。

```sh
python3 -S "$F" run --case /input/case.json --out /app/output
```

否则按模板 A 写 /app/work/chart_spec.json。先检查绑定、面板和预计图元数，再生成图稿。

```sh
python3 -S "$F" plan --case /input/case.json --spec /app/work/chart_spec.json
python3 -S "$F" render --case /input/case.json --spec /app/work/chart_spec.json --out /app/output
```

任务要求保留外部原稿时，按模板 B 的外部补丁写 /app/work/patch.json。

```sh
python3 -S "$F" patch-svg --svg /input/starter.svg --patch /app/work/patch.json --case /input/case.json --out /app/output --dpi 300
```

### 3. 目检与修订（18 次 / 250 秒）
打开 /app/output/figure.png 和 figure.pdf，检查文字、色条、图例、误差、显著性括号和边界。
阅读 render_report.json 和 result.json，核对尺寸、DPI、字体、来源快照与 uncertainty。
工具缺失或 --no-native 只记入 tool_notes。实际检查失败、字形替代或复杂塑形仍需复核。
源表图用模板 B 的 edit 补丁。以下命令在已验证的输出目录内修订，保留版本记录。

```sh
python3 -S "$F" edit --base /app/output --patch /app/work/patch.json --out /app/output
```

局部修订保留未影响面板原字节。全局样式会重绘所有面板。换图型或绑定时改规格重跑。
外部图从原 SVG 重放完整补丁。保留原图，不凭视觉猜测源数据。

### 4. 独立终检（10 次 / 140 秒）
```sh
python3 -S "$F" verify --case /input/case.json --out /app/output
```

确认退出码 0，再读 result.json 的 status。partial 可通过完整性检查，仍须说明待核查项。
退出码 1 时按 errors 修订后重验。不得只改哈希、删除警告或伪造工具检查。
保留 case_id、sources、uncertainty、change_records 和契约要求的全部字段。
通过 result_fields 提供契约额外字段的真实值，缺少证据时明确披露。

## 模板 A · chart_spec.json

**Illustrative Example**。相对路径先按规格目录解析，再查案例目录。删除无关面板及来源。
默认读 XLSX 首张工作表，指定表时在对应 source 中加 `"sheet":"Results"`。
JSON 对象内的数组可用 row_key 指定。documents 可用 .pdf、.md、.txt。

```json
{
  "style":"double_col", "columns":2, "dpi":300,
  "sources":[
    {"source_id":"bar","file":"bar.csv"},
    {"source_id":"trend","file":"line.tsv"},
    {"source_id":"points","file":"scatter.csv"},
    {"source_id":"boxes","file":"box.tsv"},
    {"source_id":"map","file":"heat.json","row_key":"records"}
  ],
  "documents":[
    {"source_id":"stats","file":"statistics.txt"},
    {"source_id":"fit","file":"regression.txt"}
  ],
  "entities":[{"type":"gene","canonical":"IL6",
    "sources":[{"source_id":"bar","column":"gene"}],
    "mentions":[{"source_id":"stats","value":"IL6"}]}],
  "result_fields":{"measurement_scope":"Illustrative Example source cells only."},
  "panels":[
    {"panel_id":"A","type":"bar","source_id":"bar","title":"Concentration",
     "x":{"column":"condition","label":"Treatment"},
     "y":{"column":"value","label":"Concentration","unit":"ng/mL","unit_column":"unit"},
     "series":{"column":"series"},
     "error":{"type":"SD","column":"error","n_column":"n"},
     "significance":[{"category":"High dose","left":"Reference","right":"Adjusted",
       "label":"*","meaning":"p < 0.05","evidence":"statistics.txt line 2"}]},
    {"panel_id":"B","type":"line","source_id":"trend","title":"Time course",
     "x":{"column":"hour","label":"Time","unit":"h"},
     "y":{"column":"value","label":"Signal","unit":"AU"},
     "series":{"column":"series"},
     "error":{"type":"95% CI","lower":"lower","upper":"upper","n_column":"n","display":"band"}},
    {"panel_id":"C","type":"scatter","source_id":"points","title":"Response",
     "x":{"column":"x","label":"Distance","unit":"mm"},
     "y":{"column":"y","label":"Signal","unit":"AU"},
     "series":{"column":"group"},
     "regression":{"slope":2,"intercept":0,"evidence":"regression.txt line 2"}},
    {"panel_id":"D","type":"boxplot","source_id":"boxes","title":"Distribution",
     "x":{"column":"group","label":"Specimen"},"y":{"label":"Response","unit":"mV"},
     "statistics":{"min":"lo","q1":"first","median":"mid","q3":"third","max":"hi"}},
    {"panel_id":"E","type":"heatmap","source_id":"map","title":"Relative signal",
     "x":{"column":"column","label":"Time point"},"y":{"column":"row","label":"Region"},
     "value":{"column":"ratio","label":"Relative signal","unit":"ratio"}}
  ]
}
```

DeepSeek 别名 subplots、traces、error_bars 或 ci 分别映射到 panels、series、error，仍需明确误差类型。
面板 xlabel/x_label 和 ylabel/y_label 对应 x.label 和 y.label。source 指 source_id，冲突即停。
可选 evidence 数组每项用 id、source_id、locator、excerpt、status，兼容 evidence_id 和 quote。
observed_fact 用 locate 原定位，表格逐字符核对，文献核对同页行范围。推断与缺证据单独披露。
折线误差棒用 `"display":"bars"`。分类横轴用 `"kind":"category"`。
数值轴可设 range 数组，需覆盖全部图元和误差。系列长表用 series.column，显示名用 series.labels。
期刊预设 nature_single_col 宽 85 mm、double_col 宽 178 mm，presentation_slide 宽 720 pt。

## 模板 B · patch.json

**Illustrative Example**。按任务选一份操作列表。edit 用真实面板、源行及原始系列名。
hide_series 和 show_series 在示例中依次隐藏和恢复同一系列。仅在有更正依据时用 update_row。

```json
{"operations":[
  {"op":"set_axis","panel_id":"A","axis":"y","label":"Analyte concentration"},
  {"op":"update_row","source_id":"bar","row_index":1,"values":{"value":"1.35"}},
  {"op":"hide_series","panel_id":"B","series":"Adjusted"},
  {"op":"show_series","panel_id":"B","series":"Adjusted"},
  {"op":"set_title","panel_id":"B","title":"Signal over time"},
  {"op":"set_style","style":"presentation_slide"}
]}
```

外部 patch-svg 只处理静态 UTF-8 SVG。按唯一 id 修改叶文本、样式或可见性。
下例使用独立图中的 id。可在 operations 同级加 result_fields。拒绝脚本、实体声明与外链。

```json
{"operations":[
  {"op":"replace_text","id":"caption","text":"Time (h)"},
  {"op":"set_attr","id":"trace","attr":"stroke","value":"#0072B2"},
  {"op":"hide_id","id":"old"},
  {"op":"show_id","id":"new"}
]}
```

## 科研图表门禁速查

- 柱图零基线。NA、NaN、空白保留缺测，绝不转 0。对照量级、刻度与真实单位，确认无量纲才用 1。
- SD、SEM 用对称幅度 column，95% CI 可用绝对端点 lower、upper。逐行给 n_column 或有依据的固定 n。
- 显著性逐项核对比较组、星号含义、原文页行。回归参数取自材料，不推算未报告的统计结果。
- 逐字核验基因、蛋白、物种、化合物。sources.column 只指向该实体专列，mentions 记录观察到的原始拼写。
- 禁用将 unit 与 id 用下划线连接的保留键。源行从首条数据记录起算为 1，跳过表头和空行。
- 源表图核对 data_binding_map.json，先由单元格取 matches，再用实际图元 ID 反查。

```sh
python3 -S "$F" extract --out /app/output --source-id bar --row-index 1 --column value
python3 -S "$F" extract --out /app/output --element-id "$ELEMENT_ID"
```

外部稿核对 touched_ids、preserved_count 和前后指纹。补丁重放只证明局部修改，不能证明数据值。
本地自测用 `PYTHONDONTWRITEBYTECODE=1 python3 -S examples/run_examples.py`，临时示例自动清理。
