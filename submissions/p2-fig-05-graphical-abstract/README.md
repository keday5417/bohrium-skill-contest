# F05 v3.0 · 可编辑科研图形摘要

F05 将来源材料组织为同一页上的研究问题、方法路线、核心结果和结论。四个顶层面板分别是 `p1`、`p2`、`p3`、`p4`。SVG 保留独立面板和可编辑文字，draw.io 保留独立形状、文字和有端点的连线。PDF 与 PNG 由同一份 SVG 生成。

## 运行

使用 Python 3.9 或更新版本。没有需要安装的 Python 包。下列命令从本目录运行，本地输入和运行产物放在 `/tmp`。

```sh
export PYTHONDONTWRITEBYTECODE=1
python3 -S scripts/f05.py run --case /tmp/f05-input/case.json --task /tmp/f05-input/task.md --out /tmp/f05-output
python3 -S scripts/f05.py verify --out /tmp/f05-output --case /tmp/f05-input/case.json
python3 -S examples/run_examples.py
```

Harbor 在 `/app/work` 下可运行 `python3 -S /skills/weekly-skill/scripts/f05.py run`。默认使用 `/input/case.json` 和 `/input/task.md`，向 `/app/output` 交付。相同输入与规格的 SVG 和 draw.io 文件可逐字节复现。

## 输入和规格

- `case.json` 包含 `case_id`、可选 `title`、`preset`、`sources`、`chart` 与运行时 `output_contract`。每个来源可用 `{"source_id":"study","path":"study.md","version":"v1"}`，路径相对声明文件；可附出版类型和 DOI。文件原字节随结果保存，记录 SHA-256、字节和版本。
- 自动抽取支持有四要素标题的 Markdown 或文本，以及含同名键的 JSON。每节优先选择短的来源原句，其余进图注。方法行的显式 `Measure offset -> Apply correction` 生成可编辑节点和有向连线。歧义词及身份不明的实体保留在证据或图注中。
- PDF 保留原件。环境中若有 `pdftotext`，会记录来源关联、抽取页与行。没有此工具时，仅能回读 F05 生成的单页 PDF 内嵌 ActualText。没有可定位文本时，先保存其余可证实内容。Agent 应读取实际给定页面并使用可定位材料，严谨处理否定、比较范围和方法关系。
- `elsevier_wide` 为 1328 × 531 px。另有 `widescreen_16_9` 的 1280 × 720 px 和 `journal_square` 的 900 × 900 px。读取顺序在 SVG、draw.io 和面板索引中统一。
- `inspect` 写 `inspection.json`，列出来源与原输出契约。用 `extract` 写 `extraction.json`，再用 `plan` 写 `plan.json` 检查实际版面取舍。这三个入口接受和 `run` 相同的 `--case`、`--task`、`--out`、`--spec` 参数。复杂材料由 Agent 复核后用 `render --spec` 交付。

### 证据检索与审阅

```sh
python3 -S scripts/f05.py inspect --case /tmp/f05-input/case.json --out /tmp/f05-work
python3 -S scripts/f05.py locate --case /tmp/f05-input/case.json --query "Endpoint error" --out /tmp/f05-work
```

inspect 还会索引输入目录中的 starter_svg。locate 可用 --source-id paper 限定来源，每份材料返回一个候选。先找完整引文，再按空格分词，比较单行和同页相邻两行。按不同命中词数、短语匹配和片段紧凑程度排序。关键词可乱序或部分命中，必须回看原文。保留原有 quote、line、page、snippet 字段。

核实后可将 matches 中的 source_id、locator、excerpt 原样放入 evidence 数组。locator.line 是从 1 开始的全文起始行，end_line 是包含在内的末行上限。PDF 的 page 从 1 开始，不允许跨页。paper 和 paper-text 均可定位，保存 parent_source_id 和 text_source_id。切换抽取器后需重新定位。核验区分大小写，允许 NFKC、空白折叠、软连字符与字母间断行连字符归并，证据保留实际原文。保留科学记数中的上标、下标与分数字符，数字范围和负号不能当作断词处理。

### DeepSeek 规格兼容

- panels 可写 sections 或 stages。保留 panel_id。按问题、机制或方法、量化结果三栏组织叙事，结果与结论仍分别使用 p3 和 p4。
- 顶层 headline、takeaway、key_finding 指向 p4 的结论条目，metrics、highlights 指向 p3 的结果条目数组。面板内这些简写追加到本面板 items。使用带 text 和 evidence 的对象，面板内字符串可共用面板证据。定量图仍须使用 chart 与原表。
- 顶层 evidence 数组以 evidence_id 或 id 定义引用，条目通过 evidence_id 或 evidence_ids 引用。内联定位支持 source_id 或 source、quote 或 excerpt。输出按实际来源去重并重新分配证据编号。连线的 source 仍指起点。
- 条目状态 verified、observed、fact 等同 observed_fact，inferred、derived 等同 inference 并要求 reason，missing、unverified 等同 unverified_or_missing，只能放入 caption。证据标为推论或未核实的条目不能提升为事实。别名冲突或引用无法解析时修正规格后重跑。

`SKILL.md` 含两份完整、可执行的 JSON 示例。设置 `"mode":"replace"` 时，必须显式给出 p1 到 p4，审阅内容取代自动抽取。所有科学短语和连线均需证据，数值、来源指纹和表格元数据仍会校验。缺图表数据时保留可证实内容，并记录 partial。规格与补丁内的相对来源路径以相应 JSON 所在目录为基准。

### Agent 规格示例

以下片段属于 **Illustrative Example**，引用文字和表头须替换为实际文件内容。未指定的面板沿用自动提取。定量配置也可放入 `case.json`，或单独放进 `p3` 面板的 `chart` 字段。

```json
{
  "preset": "elsevier_wide",
  "panels": [
    {
      "panel_id": "p1",
      "items": [
        {"text": "Bench sensor drift", "evidence": [{"source_id": "study", "quote": "Bench sensor readings drift."}]}
      ],
      "caption": [
        {"text": "Room-temperature bench setup", "evidence": [{"source_id": "study", "quote": "A voltage sensor was checked on a room-temperature bench."}]}
      ]
    }
  ],
  "chart": {
    "kind": "bar",
    "source_id": "data",
    "metric": "Endpoint error",
    "label_column": "label",
    "value_column": "value",
    "unit_column": "unit",
    "condition_column": "condition",
    "rows": [1, 2]
  }
}
```

```sh
python3 -S scripts/f05.py render --case /tmp/f05-input/case.json --task /tmp/f05-input/task.md --spec /tmp/f05-input/spec.json --out /tmp/f05-output
```

条目用 `text`、可选 `item_id` 和 `evidence`。文字来源用 `source_id` 和精确 `quote`，重复引文可附从 1 开始的 `line`。JSON 原字段用 `pointer`，如 `/abstract/conclusion`。表格来源用 `row` 和 `columns`，记录序号从 1 开始且不含表头。方法面板可用 `entities` 的 `entity_id`、`label` 与 `edges` 的 `edge_id`、`source`、`target`、可选 `label` 表达方向，两者都需要 `evidence`。显式推论写 `status: inference` 和 `reason`，留下复核记录。未确认条目放 `caption`，采用 `unverified_or_missing`。

数据表支持 UTF-8 CSV、TSV 及 JSON 记录数组。比较柱从零基线起读，可编码正负数。趋势点按选定记录顺序连接，横向等距表示记录次序，适用于有序类别或等间距采样。图例及精确原始数值保持可编辑，可用相同列名和表头复核。一个微图最多六条记录，要求相同单位和可比条件。原表缺少单位等关键信息时，用来源引文补足或保留定性面板。图形摘要不承担统计推断，区间、样本范围和限制可以放进有来源图注。超出版面容量的完整短语进入图注，无法容纳的标题或图例会报告具体面板。

## 局部修改和导出

```sh
python3 -S scripts/f05.py edit --base /tmp/f05-output --patch /tmp/f05-input/patch.json --out /tmp/f05-revised
python3 -S scripts/f05.py export --out /tmp/f05-revised --dpi 144
python3 -S scripts/f05.py verify --out /tmp/f05-revised
```

补丁的 `operations` 逐项注明 `op` 和 `panel_id`。使用 `set_title` 配 `title`、`set_label` 配 `text` 和 `evidence`、`set_chart` 配 P3 的新 `chart`、`set_theme` 配 `theme`，或用 `set_panel` 的 `panel` 更新完整条目集合。主题为 `okabe_ito` 或 `okabe_ito_alt`。新数据应声明新来源版本，例如操作中加入 `"sources":[{"source_id":"revised","path":"revised.csv"}]`，并在新 `chart` 指向 `revised`。修改核心数据后重新审阅原结论和适用范围。

细粒度补丁同样放入 operations，每条指定 panel_id。新增的 item 和 edge 沿用规格格式，建议明确给出唯一 ID。

| 操作 | 额外参数 | 作用 |
| --- | --- | --- |
| add_item / remove_item | item 对象 / item_id | 添加有依据短语或移除已有项，保留其他条目 |
| set_caption | caption 数组 | 整体替换本面板详注，空数组清除。图面可保持不变 |
| add_edge / remove_edge | edge 对象 / edge_id | 在 p2 的已有节点间增删关系 |
| reverse_edge | edge_id、evidence，可选 label | 交换端点并绑定新方向的依据 |
| set_preset | preset，省略 panel_id | 全页布局操作，选中全部面板及画布 |

修改 chart 后，若未同步更新 p4 内容，将留下 takeaway_review。可在同一补丁或后续修订中用 set_label 或 set_panel 写入复核后的结论及证据。科学方向、推论和措辞强度须人工对照原件。

局部编辑用 XML 字节边界只替换选中面板组。修订报告逐组记录修改前后 SHA-256，保留整份原稿和修订稿以供核验。`--starter` 可接入与已有 F05 基线语义及坐标相同的 SVG，保留其字节格式。任意第三方 SVG 或压缩 draw.io 无法自动还原为带证据的四面板模型。

### 外部 SVG 局部修订

```sh
python3 -S scripts/f05.py patch-svg --starter /tmp/f05-input/starter.svg --patch /tmp/f05-input/patch.json --out /tmp/f05-svg
python3 -S scripts/f05.py verify --out /tmp/f05-svg
```

用 `edit --starter` 且省略 --base 也能执行。存在工单时同时传 --case 与 --task。没有工单时以 patch.case_id 或底图文件名主体标识修订。独立路径只读取 svg_edits，按唯一 id 依次替换文本叶、改属性、改 fill 或 stroke、删除元素。其他字节原样保留。changed_ids 包括被删元素和字节发生变化的有名祖先。verify 读取补丁、底图与两份 revisions 快照，重新执行补丁并逐字节比较。

支持 UTF-8 XML、无实体声明的 DOCTYPE、分组变换、常用形状、直接文字与单独定位的 tspan、内联样式及本地 marker 箭头。路径支持 M/L/H/V/C/Q/Z 和相对形式。标准库渲染器没有完整浏览器的 CSS、遮罩、滤镜、裁剪、复杂文字整形和外链资源能力。遇到不支持的图元应保留原件并报告限制。独立路径交付 SVG、PDF、PNG、render_report.json、result.json、sources 和 revisions。它不会凭空建立 draw.io、面板模型或科学证据。验证覆盖修订范围和导出，改字或改色的科学含义由审阅者负责。

## 四面板产物和独立校验

| 产物 | 内容 |
| --- | --- |
| `result.json` | case ID、完成状态、输入指纹、证据缺口、修改记录与实际产物。按输入契约检查必填键、字段类型、`minItems` 与声明文件 |
| `panel_point_map.json`、`caption.md` | 上图短语、下沉图注、证据定位、面板阅读顺序、图例及视觉通道 |
| `model.json`、`sources/`、`revisions/` | 源模型、实际输入快照、编辑前后原稿 |
| `abstract.svg`、`abstract.drawio` | 可编辑图形源文件 |
| `abstract.pdf`、`abstract.png`、`render_report.json` | 单页矢量与 sRGB 栅格预览、尺寸、分辨率、字形、源绑定和可选工具检查 |

PDF 使用嵌入的可提取文字映射，PNG 缺省为 96 DPI。标准库绘制路径可使用可嵌入系统字体，缺字形时报告可见替代。外部 `pdfinfo`、`pdftoppm`、`pdftotext`、`rsvg-convert` 用于增强核查。工具缺失时 tool_availability 与 external_checks 标记 unavailable。检查失败、字形替代与整形缺口进入 uncertainty。PNG 以 2× 超采样生成 8 位 sRGB RGBA，默认 96 DPI，目标最多 2000 万像素。

`verify` 从实际产物和快照复核四面板、数据精度、单位、色彩编码、可编辑连线、文字边界、预览内容、修改指纹和运行契约。完整和诚实的降级包均可通过。失败退出 1，错误前缀定位门禁。最后一次保存 `result.json` 后执行独立验证。自动门禁可核查定量映射与来源定位，科学解释的因果方向和措辞强度仍需对照材料判断。

## 动态自测（Illustrative Example）

普通 Python 和 `python3 -S examples/run_examples.py` 均可执行。输出位于 `/tmp/f05v3_example_test/` 的独立子目录。complete-input 为自动生成的台架研究输入，complete 为可编辑成品，review-input 包含两份模板与配套材料。模板 B 的外部路径使用同轮工作目录根部的 starter.svg。

预期示例结果为完整输入 success，缺单位或缺表 partial，未复核的新版数据触发 takeaway_review。测试包含多词排序、定位回填、错页与数值篡改、规格别名、三个预设、正常及空 PATH、PDF 回读、编辑回放、指纹核对与 14 项 verify 负向门禁。示例数据只说明接口行为。标准库矢量与位图导出沿用同仓库 F04 的实现，契约解析沿用 F03 的规则。
