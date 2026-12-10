# F05 可编辑科研图形摘要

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
- PDF 保留原件。环境中若有 `pdftotext`，会记录来源关联、抽取页与行。没有可定位的文本时，先保存其余可证实内容。Agent 应读取实际给定页面并使用可定位材料，严谨处理否定、比较范围和方法关系。
- `elsevier_wide` 为 1328 × 531 px。另有 `widescreen_16_9` 的 1280 × 720 px 和 `journal_square` 的 900 × 900 px。读取顺序在 SVG、draw.io 和面板索引中统一。
- `inspect` 写 `inspection.json`，列出来源与原输出契约。用 `extract` 写 `extraction.json`，再用 `plan` 写 `plan.json` 检查实际版面取舍。这三个入口接受和 `run` 相同的 `--case`、`--task`、`--out`、`--spec` 参数。复杂材料由 Agent 复核后用 `render --spec` 交付。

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

编辑用 XML 字节边界只替换选中面板组。修订报告逐组记录修改前后 SHA-256，保留整份原稿和修订稿以供核验。`--starter` 可接入与已有 F05 基线语义及坐标相同的 SVG，保留其字节格式。任意第三方 SVG 或压缩 draw.io 无法自动还原为带证据的四面板模型。

## 产物和独立校验

| 产物 | 内容 |
| --- | --- |
| `result.json` | case ID、完成状态、输入指纹、证据缺口、修改记录与实际产物。按输入契约检查必填键、字段类型、`minItems` 与声明文件 |
| `panel_point_map.json`、`caption.md` | 上图短语、下沉图注、证据定位、面板阅读顺序、图例及视觉通道 |
| `model.json`、`sources/`、`revisions/` | 源模型、实际输入快照、编辑前后原稿 |
| `abstract.svg`、`abstract.drawio` | 可编辑图形源文件 |
| `abstract.pdf`、`abstract.png`、`render_report.json` | 单页矢量与 sRGB 栅格预览、尺寸、分辨率、字形、源绑定和可选工具检查 |

PDF 使用嵌入的可提取文字映射，PNG 缺省为 96 DPI。标准库绘制路径可使用可嵌入系统字体，缺字形时报告可见替代。外部 `pdfinfo`、`pdftoppm`、`pdftotext`、`rsvg-convert` 用于增强核查。工具缺失记录在导出和不确定性报告中，纯标准库仍可生成并验证预览。

`verify` 从实际产物和快照复核四面板、数据精度、单位、色彩编码、可编辑连线、文字边界、预览内容、修改指纹和运行契约。完整和诚实的降级包均可通过。失败退出 1，错误前缀定位门禁。最后一次保存 `result.json` 后执行独立验证。自动门禁可核查定量映射与来源定位，科学解释的因果方向和措辞强度仍需对照材料判断。

动态示例产生在 `/tmp/f05_example_test/`。示例包括两次生成、局部修订、空 `PATH` 降级以及六种独立篡改。标准库矢量与位图导出复用了同仓库 F04 的实现，契约解析沿用 F03 的规则。
