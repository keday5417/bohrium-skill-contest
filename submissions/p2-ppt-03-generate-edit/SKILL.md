---
name: academic-ppt-generate-and-edit
description: "从论文、结果段或提纲生成可编辑学术 PPTX，或按指令精确修改起始演示。用于模板继承、原生表格与图表、讲稿、逐页证据映射、版本比较、回退及 PDF 和 PNG 渲染复查。"
---

# 学术 PPT 生成与编辑

在固定听众、时长和页数内交付一版能讲、能改、能查回原文的演示。
生成时从材料选取主线。编辑时以实际起始稿为基线，只处理要求的页和对象。

## Harbor 入口 · p03-3.0

先读 `/input/case.json` 和 `/input/task.md`，打开实际附件。工作区用 `/app/work`，交付到 `/app/output`。
在已确认输入与模式后运行。核心仅需 Python 3.9+ 标准库。

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S /skills/weekly-skill/scripts/p03.py run
```

`run` 读取案例计划或按材料自动规划，落盘阶段结果，构建 PPTX，导出预览并复核。
用 `--plan-file /app/work/reviewed-plan.json` 指向已核对的生成计划，编辑则指定 `/app/work/edit-plan.json`。
无明确编辑指令时保留起始稿并登记缺口。根据自然语言任务撰写具体补丁后重跑。
本地调用加 `--input-dir`、`--work-dir`、`--output-dir`，测试材料副本和输出均放在 `/tmp` 下。
有多个候选文件时加 `--template` 或 `--starter`，路径指向案例输入目录内的真实文件。

## 分步入口与预算

优先按以下四阶段执行。需要分步调试时才拆开 build / edit 和 render，新建稿跳过 diff。
各步使用同一案例和工作目录。运行下一轮编辑前保存本轮目录，用本轮成稿副本作为新起始稿。

| 命令 | 核对内容 |
| --- | --- |
| `inspect` | 查看工作区 inventory.json 的来源指纹、任务、工具、模板版式、原始页序和形状 ID |
| `locate` | 按关键词查来源位置，标准输出为紧凑 JSON，不写 result.json |
| `plan` | 审阅工作区 plan.json，按要求另存人工审阅版，检查缺口与数字 |
| `build` | 生成可编辑新稿，默认读取已保存计划，可显式传入审阅版 |
| `edit` | 定位起始稿并执行补丁，保留快照和逐页差异 |
| `diff` | 输出 slide_diff.json，检查变更和受保护页 |
| `render` | 从已保存的 PPTX 导出，刷新结果，检查最终契约 |
| `verify` | 重读实际产物，写工作区 verify_report.json，失败退出 1 |

```sh
export PYTHONDONTWRITEBYTECODE=1
P=/skills/weekly-skill/scripts/p03.py
python3 -S "$P" inspect
python3 -S "$P" locate --query "calibration" --source paper --limit 8
# 用实际关键词和来源 ID，核对后将整稿 slides 或 edits 写入审阅计划
python3 -S "$P" plan --plan-file /app/work/reviewed-plan.json
python3 -S "$P" run --plan-file /app/work/reviewed-plan.json && python3 -S "$P" verify
```

预算 **64 次请求 / 900 秒 / 每次最多 16384 tokens**。以下时间为建议累计进度。
1. 0–120 秒用 inspect 读任务、附件、页数、时长、模板和可编辑对象。
2. 120–300 秒用 locate 查关键数值与限定条件，核对原页。缺材料及时登记。
3. 300–550 秒集中写一轮批量 plan 或编辑补丁，检查 plan.json 的 uncertainty 和每页证据。
4. 550–900 秒用同一审阅文件执行 run + verify，检查预览和差异，预留最后 100 秒修复并重验至 exit 0。

`p03.py locate --query "关键词"` 默认跨来源返回前 8 个位置。可用 `--source` 限定来源，`--limit` 改条数。
hit_count 统计截断前命中位置。逐条核对 hits 的 path、source_id、locator 和 excerpt，再放入 evidence。
PDF 必须给物理页，如 `PDF p. 2`。DOCX 段落、行号、CSV 行和 JSON 叶子沿用返回位置。
检索忽略大小写，引文核验区分大小写。先查原文，再在同一位置容忍断词、全角标点、弯引号与空白差异。
支持 id、source、location、page、text 等证据别名。编辑 operation、action、type 可代替 op，值须一致。

## 先做证据清单

1. 从案例和任务提取页数上下限或精确页数、报告对象、语言、时长、页序、模板、必放图和可改范围。
2. 读取每份原件，按 source_id、路径和 SHA-256 区分主文、预印本、正式版、附录与更新数据。
3. 阅读问题、方法、结果、限制与结论。领域标签只作导航，材料冲突保留双方位置及版本。
4. PDF 按物理页加节号和图表编号定位。扫描、多栏、负号、上下标和公式回看原页，抽取失败要披露。
5. 核对原图面板、列名、单位、分母、样本量、正负号、对照条件、误差范围和显著性口径。
6. 标为 `observed_fact` 的内容应可直接定位。每条文本证据给出原文连续摘录 quote 和具体 locator。
7. `inference` 附 reasoning，写明依据和适用范围。未报告、看不清或相互矛盾用 `unverified_or_missing`。
8. 区分本研究结果、前人工作和解释性推断。相关性保留原强度，限制与负结果随结论保留。

## 从论文或提纲生成

一页一主张。标题直接说出听众应记住的判断，正文放一至三个短要点，长解释留在独立备注。
先排主线，再分配页数与时间。固定页数少时合并相邻论证，页数多时拆开有独立证据的条件和结果。

| role | 本页要回答的问题 |
| --- | --- |
| problem | 为何需要这项研究，已有比较缺在哪里 |
| method | 改变了什么，固定哪些条件，如何测量 |
| result | 哪个指标在何种条件下变化，基线和单位是什么 |
| discussion | 作者承认哪些限制，还需要怎样的验证 |
| conclusion | 证据如何回答开头的问题，适用范围到哪里 |

按案例决定是否单设封面或问答页，分别选用 problem 或 conclusion，保留原题和有来源的身份信息。
导师汇报突出方法选择，评审汇报突出可验证贡献和局限，同行报告给足复现条件。
备注写过渡、读图顺序、限定和追问时的查证位置。逐页核对 duration_seconds 总和，主结果多留时间。

以下为最小 `plan.json`（Illustrative Example），审阅后可另存为 `reviewed-plan.json`。
示例要求已登记 paper 和 calibration，后者是第一列为类别、其余列为数值系列的 CSV。
将所有示例值替换为实际证据，按任务页数扩展 slides，每页有独立 slide_id。

```json
{
  "mode": "generate",
  "slides": [{
    "slide_id": "reference",
    "role": "result",
    "title": "Calibrated reference variation is 0.00740 V.",
    "bullets": ["The comparison value is 0.01230 V."],
    "notes": "Read the control bar first. Explain which fixture was held constant.",
    "evidence": [{
      "evidence_id": "e-result", "status": "observed_fact",
      "source_id": "paper", "locator": "Result section",
      "quote": "Calibrated reference variation is 0.00740 V. The comparison value is 0.01230 V."
    }],
    "visuals": [{
      "element_id": "variation", "kind": "chart", "chart_type": "column",
      "source": {"source_id": "calibration", "locator": "CSV rows 1–3"},
      "label": "Figure A", "caption": "Measured reference variation", "unit": "V"
    }]
  }]
}
```

## 数字和视觉证据

- 科学数字以原字符串传递。严禁擅自取整、截位、补零或换算，`0.00740` 不能写成 `0.0074`。
- 核对摘要、正文、备注、表格、图表缓存和工作簿。保留百分号、科学记数法、置信区间与比较方向。
- 有真实数据且需逐格比较时用 `kind: table`，保留表头、量纲、组别和行序，生成原生表格。
- 有可追溯序列且比较需要趋势或差异时用 `kind: chart`，生成 DrawingML 图表及内嵌 XLSX。
- chart_type 用 column、bar 或 line。折线只用于有顺序的横轴。不要把字符串缺失值当作零。
- CSV/TSV 引用实际 source_id。手动给 rows 或 categories 与 series 时提供可核对的 source.quote。
- 只有位图时用 `kind: image`，PNG/JPEG 原件等比完整插入。禁止按像素猜曲线或伪造数据。
- 若要求重绘但缺数据，记录不可重建。缺图时保留图号、图注、单位和待补原因，不造占位图。
- 每个视觉对象保留 label、caption、unit 和来源，单位确实不适用时明写 not applicable。
- 自动模式按原文唯一图表编号绑定有 label 的附件。未匹配或多处提及时用审阅计划明确指定。

## 起始稿局部编辑

先查 inventory.json 的 decks.starter.slides，按本轮原页号或稳定 slide_id 指定页面。
从 elements 中取真实 shape_id 并核对旧文字。下面的 `edit-plan.json` 仅为 Illustrative Example。
假设起始稿已登记为 starting_deck，第 2 页对象 3 的原句唯一，任务只允许精简该句。

```json
{
  "mode": "edit",
  "edits": [{
    "edit_id": "shorten-method",
    "op": "replace_text",
    "slide_number": 2,
    "selector": {"shape_id": "3"},
    "old_text": "The fixture is held constant.",
    "new_text": "Fixture held constant.",
    "reason": "Shorten the control statement for oral delivery",
    "source": "paper.md, Method section",
    "evidence": [{
      "evidence_id": "control", "source_id": "paper",
      "locator": "Method section", "status": "observed_fact",
      "quote": "The fixture is held constant."
    }]
  }]
}
```

精确替换用唯一 old_text 和 new_text。整框改写用 texts 数组，保留原字号层级并复查换行。
compress、expand、rewrite、translate 需要给出已核对的目标文字。换语言保留术语、符号与数字。
notes 提供完整替换备注。update_chart、update_table、update_image 提供 selector 和 visual。
insert 提供完整 slide 和 position。move 按移出后的目标位置计数，delete 必须有明确指令。
页码和位置均从 1 开始。多次重排仍用原始页号定位旧页，新插入页用稳定 ID。
用 slide_metadata 补充每页角色和论文证据。起始页定位只证明原稿内容，科学判断另查论文。
有模板时从实际布局名或 layout_id 选择版式，检查页脚、母版占位符、主题色、字体和图注区。
编辑保持母版、版式、主题与未改动页 XML 字节不变。移动只改页序，核对关联备注、资源和图表。
看 slide_diff.json 的原序、终序、element_changes、原因、证据、快照 SHA-256 和 change_records。
回退执行 `python3 -S "$P" rollback --destination /app/work/restored.pptx`，核对恢复文件哈希。

## 渲染与交付门禁

优先隔离 HOME 和 profile 调用 LibreOffice。失败时从实际 PPTX 解析页面并绘制标准库 PDF。
PNG 优先使用 `pdftoppm -png -r 144`，不可用时由标准库独立绘制同一 PPTX，检查逐页尺寸与数量。
查看 render_report.json 的 backend、attempts、limitations、字体和检查来源。缺字、裁切与异常要逐项处理。
目检标题、单位、边缘、图表、页脚和最密页，复核模板和局部改动。标准库字体度量和复杂效果有近似。
交付 presentation.pptx、slide_plan.json、speaker_notes.json、evidence_map.json、audit.json 和真实预览。
编辑另交 slide_diff.json 与 snapshots。result.json 保留 case_id、status、sources、uncertainty、change_records。
按原 output_contract 补齐字段、类型、数组下限和文件，专用值可经 `--result-fields` 提供有证据的 JSON。
**最后一次保存 /app/output/result.json 之后必须运行 verify**，查看 verify_report.json，改动后再次运行。
退出 0 仍须查看状态。静态、来源、模板保护、契约、PDF 与逐页 PNG 均齐备且无未决缺口才可 success。
缺材料或预览不完整保留 partial 和具体原因。门禁失败修复后重验，禁止只改状态。详见 [README](README.md)。
