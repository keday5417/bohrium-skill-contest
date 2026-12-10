# F04 科研数据图表生成与编辑

`challenge-1bd90d8a` · `source_value_chart` · Python 3.9+ 标准库。坐标系统按点定义，SVG 保留原生文本和分层图元。PDF 与 PNG 从同一份最终 SVG 渲染。

## 调用

在本目录下运行。以下路径与数据用量均为 **Illustrative Example**。

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S examples/run_examples.py
PYTHONDONTWRITEBYTECODE=1 python3 -S scripts/f04.py inspect --case /tmp/f04_example_test/inputs/combination/case.json
PYTHONDONTWRITEBYTECODE=1 python3 -S scripts/f04.py run --case /tmp/f04_example_test/inputs/combination/case.json --out /tmp/f04_run
PYTHONDONTWRITEBYTECODE=1 python3 -S scripts/f04.py verify --case /tmp/f04_example_test/inputs/combination/case.json --out /tmp/f04_run
```

| 命令 | 输入与作用 |
| --- | --- |
| `inspect --case CASE` | 列出实际附件、声明的输出契约、已绑定表的列与指纹 |
| `extract --file TABLE` | 精确读取 CSV、TSV、JSON 单元格。可指定 `--row-key`、`--row-index`、`--column` |
| `extract --out BUNDLE` | 用 `--element-id` 或 `--source-id --row-index --column` 双向追溯 |
| `plan --case CASE --spec SPEC` | 检查图型、单位、列绑定和预计图元，可用 `--save PATH` 保存同一规格 |
| `run --case CASE --out BUNDLE` | 读取已提供的规格或输出待补证据。支持内嵌 `chart_spec`、相对规格文件、直接 `panels` |
| `render --spec SPEC --out BUNDLE` | 渲染外部规格。用 `--case CASE` 绑定正式案例和契约 |
| `edit --base BUNDLE --patch PATCH --out REVISION` | 审核原稿、应用改动、重新导出并检查第二版 |
| `export --out BUNDLE --dpi 300` | 验证 SVG 与来源，按指定分辨率重导 |
| `verify --out BUNDLE` | 独立检查最终图、PDF/PNG 和证据。供 CI 使用的退出码为通过 0、拒绝 1 |

Harbor 默认使用 `/input/case.json`、同目录 `task.md` 和 `/app/output`。本地也可在案例目录省略 `--case`。显式 `--task` 支持其他任务文件路径。含 `--no-native` 的出图命令用标准库检查全部核心导出件。

## 规格与数据

**Illustrative Example**。规格文件中 `file` 相对于该规格所在目录。在 `case.json` 内嵌规格时相对于案例目录。CSV 和 TSV 首行是列名。JSON 支持对象数组或含 `rows`、`records`、`data` 数组的对象，也可声明 `row_key`。行索引是 1-based 数据记录序号，跳过表头和空白记录。CSV/TSV 保留解析后的原始字段内容，JSON 数值保留原始数字词形。

```json
{
  "case_id": "illustrative-bar",
  "style": "double_col",
  "columns": 1,
  "dpi": 300,
  "font_stack": ["Arial", "Noto Sans CJK SC", "sans-serif"],
  "sources": [{"source_id": "assay", "file": "bar.csv"}],
  "panels": [{
    "panel_id": "A", "source_id": "assay", "type": "bar", "title": "Concentration",
    "x": {"column": "condition", "label": "Treatment"},
    "y": {"column": "value", "label": "Concentration", "unit": "ng/mL"},
    "series": {"column": "series"},
    "error": {"type": "SD", "column": "error", "n_column": "n"}
  }]
}
```

- `x`、`y`、`value` 均可写 `label`、`unit` 与 `unit_column`。数值轴也可声明数据坐标 `range: [min, max]`。显式无量纲可用 `unit: "1"`。系列使用长表，以 `series.column` 分组，可用 `series.labels` 映射显示名。
- `bar` 用分类 x 和数值 y。可加 `significance` 数组，每项给出 `category`、`left`、`right`、`label`、`meaning`、`evidence`。证据写实际材料定位，例如文件与行号。
- `line` 支持数值 x 或 `x.kind: "category"`。误差声明用 `type: "SD"`、`"SEM"` 或 `"95% CI"`，提供对称幅度列 `column` 或绝对端点列 `lower`、`upper`，再给 `n_column` 或固定 `n`。通过 `display: "band"` 或 `"bars"` 选择误差带或误差棒。缺失点在折线和误差带上形成断点。
- `scatter` 支持分类系列和数值 x/y。可按材料给出 `regression` 的 `slope`、`intercept` 和 `evidence`，限定 `series` 时仅在对应系列有效 x 范围绘制。
- `boxplot` 提供分类 x、y 的轴标签和单位，以及 `statistics` 中 `min`、`q1`、`median`、`q3`、`max` 五个源列。检查五数次序。
- `heatmap` 使用分类 x/y 和数值 `value`。采用单调连续色阶并标出色条测量单位。缺测单元保持空白。
- `documents` 可登记实际 TXT/MD 的 `source_id` 与 `file`。实体用 `entities` 数组声明 `canonical`、`type`、可选 `sources: [{source_id, column}]` 与 `mentions: [{source_id, value}]`。校验表格拼写和文档原文位置。任务文件可用 `task-input` 引用。未登记的实体拼写和科学判断由 Agent 按材料复核。

`nature_single_col` 宽 85 mm，`double_col` 宽 178 mm，`presentation_slide` 宽 720 pt。预设协调字号、描边和留白。面板共享网格并在同一行使用相同绘图区纵边界；`columns` 可调布局。类别标签可换行或旋转，空间不足时留待确认。图例沿用系列的 Okabe–Ito 配色、线型或点标记。期刊的特定投稿尺寸、字体和色彩规范需要对照实际要求。

## 修订与交付

给 `edit` 的补丁使用 `operations` 数组。以下为 **Illustrative Example**。

```json
{"operations": [
  {"op": "set_axis", "panel_id": "A", "axis": "y", "label": "Analyte concentration"},
  {"op": "update_row", "source_id": "assay", "row_index": 1, "values": {"value": "1.35"}},
  {"op": "hide_series", "panel_id": "B", "series": "Adjusted"}
]}
```

可用 `set_style` 配 `style`，`set_title` 配 `panel_id/title`，`show_series` 恢复已隐藏系列。更正单位前核对数据量纲；要换算时提供经转换并已标单位的源数据。原始源文件保持只读。修订版本把更新后的表写为独立快照，并记录改动前后的 SVG、规格和源表指纹。更改全局样式会重绘全部面板。局部编辑只替换指定范围的顶层 SVG 组，未受影响组按原字节保留。

`result.json` 记录契约、绘图摘要、来源和文件清单。它引用 `figure.svg`、`figure.pdf`、`figure.png`、`data_binding_map.json`、`chart_spec.json`、`render_report.json` 及 `sources/` 快照。契约可给出字段清单、字段描述或常用 JSON Schema 结构。额外字段可由 Agent 填入 `result_fields`，缺项或 `minItems` 失败时只发布待完成的状态。复杂 Schema 扩展、特定字段语义和跨工件评审仍以正式输入为准。

核验读取 SVG 的柱基线与高度、点心、箱体与须线、误差端点、色条及热图填色。用轴刻度和色条标尺反算后逐项对照快照，并检查缺测没有变成图元。核验同时检查图例、样本量、显著性原有标注、边界、重叠和字节级修订记录。输入缺失通过 `partial` 披露，缺字段、越界与篡改触发非零退出码。

PDF 以 DeviceRGB 矢量路径绘图，文字带 ToUnicode 映射与嵌入式字形；SVG 真实文本独立可编辑。PNG 用标准库扫描转换并写 sRGB 和 DPI。PDF 与 PNG 检查实际产物结构，主机字体缺失时记录回退或替代字形，复杂组合文字需预览确认。Poppler 与 librsvg 探测仅提供交叉校验。PDF/X、CMYK、OCR、任意既有 SVG 或统计显著性的复算在此版本范围之外。
