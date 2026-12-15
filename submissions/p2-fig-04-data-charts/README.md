# F04 v3 科研数据图表生成与编辑

`challenge-1bd90d8a` · `source_value_chart` · Python 3.9+ 标准库。坐标系统按点定义，SVG 保留原生文本和分层图元。PDF 与 PNG 从同一份最终 SVG 渲染。

## 调用

在本目录下运行。以下路径与数据用量均为 **Illustrative Example**。

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S examples/run_examples.py
PYTHONDONTWRITEBYTECODE=1 python3 -S scripts/f04.py --help
```

示例在 /tmp 下创建独立临时目录，退出自动清理。标准输出包含 Illustrative Example、各组核验统计与负例诊断。实际案例按 [SKILL.md](SKILL.md) 四步流程执行，内含经回归运行的五面板规格及两种补丁。

| 命令 | 输入与作用 |
| --- | --- |
| `inspect --case CASE` | 列出实际附件、声明的输出契约、已绑定表的列与指纹 |
| `extract --file TABLE` | 精确读取 CSV、TSV、JSON、XLSX 单元格。可指定 `--row-key`、`--row-index`、`--column` |
| `locate --case CASE --query KEY [--file FILE] [--limit 8]` | 忽略大小写检索原文，输出 hits 中的 source_id、file、locator、excerpt 和单独的 warnings |
| `patch-svg --svg SVG --patch PATCH --out BUNDLE [--case CASE] [--task TASK] [--dpi 300] [--no-native]` | 对 inspect 列出的 starter_svgs 按唯一 id 局部修订 |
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
- `documents` 可登记实际 TXT/MD/PDF 的 `source_id` 与 `file`。实体用 `entities` 数组声明 `canonical`、`type`、可选 `sources: [{source_id, column}]` 与 `mentions: [{source_id, value}]`。校验表格拼写和文档原文位置。任务文件可用 `task-input` 引用。未登记的实体拼写和科学判断由 Agent 按材料复核。

`nature_single_col` 宽 85 mm，`double_col` 宽 178 mm，`presentation_slide` 宽 720 pt。预设协调字号、描边和留白。面板共享网格并在同一行使用相同绘图区纵边界；`columns` 可调布局。类别标签可换行或旋转，空间不足时留待确认。图例沿用系列的 Okabe–Ito 配色、线型或点标记。期刊的特定投稿尺寸、字体和色彩规范需要对照实际要求。

### 工作簿与原文定位

XLSX 通过 ZIP、工作簿关系和单元格地址读取首张表，或在来源中指定 `"sheet":"Results"`。extract --file 与 locate --file 接受 --sheet。第一条非空行为唯一且非空的表头。保留共享字符串、内联文本、原始数值词形与稀疏空格，只读公式缓存值，不计算公式、不套用日期或百分比显示格式。update_row 后用 CSV 记录选表数据的新版本，原始工作簿保存在修订历史中。

### v3 多词检索与规格兼容

示例命令 `locate --case case.json --query "Signal AU n=6"` 会先对所有候选按覆盖词数、直接命中和短语匹配排序，再取前 K 项。表头返回 columns，单元格返回 row_context，正文保留原文和同页连续 1–3 行的定位。检索忽略大小写，支持 NFKC、软连字符和字母间断行连字符。命中可只覆盖部分词，须核对原件。

DeepSeek 规格支持 subplots → panels、面板 traces → series、error_bars 或 ci → error、xlabel 或 x_label → x.label、ylabel 或 y_label → y.label，以及 source → source_id。轴字符串指列名。系列仍用长表列，ci 需明确 type 和来源列。冲突字段拒绝，plan --save 可查看归一化结果。

可选的顶层 evidence 数组使用以下格式（Illustrative Example）。

```json
[{"evidence_id":"signal","source":"data","locator":"row 2, col Signal","quote":"1.250","status":"verified"}]
```

evidence_id、source、quote 对应 id、source_id、excerpt。verified/observed/fact 归为 observed_fact，inferred/derived 归为 inference，missing/unverified 或省略状态归为 unverified_or_missing。只有 observed_fact 执行引文核对。使用已声明来源及 locate 返回的 locator。表头和单元格必须整段逐字符一致。文献与 task-input 在指定页行内区分大小写，允许空白折叠、NFKC 和断词修复。引文检查不能证明统计结论或替代绑定。源表更新后若旧引文失效，须依据新版本重新制订规格。

locate 递归检索案例目录，表格使用数据行号和列名，普通 JSON、MD、TXT 按原文行定位。可用 --spec 指定工作规格以识别来源编号与工作表。未声明的来源默认用文件主名。PDF 优先通过 pdftotext -layout 提取，缺工具或无法提取时使用标准库读取简单 FlateDecode 或明文内容流中的 Tj、TJ。后备行号是提取顺序，复杂字体编码、对象流及扫描件可能缺字或无文本。核对原页，未定位的实体或无可读文字的 PDF 会在出图时提示。--no-native 关闭导出件的外部检查，文献提取独立选择可用工具。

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

PDF 以 DeviceRGB 矢量路径绘图，文字带 ToUnicode 映射与嵌入式字形；SVG 真实文本独立可编辑。PNG 用标准库扫描转换并写 sRGB 和 DPI。PDF 与 PNG 检查实际产物结构，主机字体缺失时记录回退或替代字形，复杂组合文字需预览确认。Poppler 与 librsvg 仅提供交叉校验。未安装或禁用时写入 render_report.tool_notes，已安装工具执行失败、缺字、内置网格字形和复杂塑形仍记入 uncertainty。自动扫描 Linux 系统字体目录中的可读 TrueType 字体，包括 DejaVu、Liberation、Noto Sans/CJK 与文泉驿。仅使用允许嵌入的 TrueType 轮廓，CFF 字形不适用。PDF/X、CMYK、OCR 和显著性复算在范围之外。

### 保留外部 SVG 原稿

用 `patch-svg` 和 [模板 B](SKILL.md) 的外部操作数组。replace_text 修改 text、title、desc 叶节点，set_attr 支持 fill、stroke、stroke-width、font-size、opacity、fill-opacity、stroke-opacity。hide_id 和 show_id 改 visibility。优先修改已有内联样式中的对应属性。颜色建议使用十六进制。保留未触及字节，拒绝 DTD、实体声明、脚本、事件属性和外链。输入需为静态 UTF-8，提供正数 viewBox 或明确的宽高。支持简单分组、直接文字、基本几何及 M/L/H/V/C/Q/Z 路径。复杂 CSS、嵌套文本、滤镜、剪裁和外部资源需先另行处理。

交付目录包含原图、补丁和案例材料快照，以及真实 SVG/PDF/PNG、render_report.json 和 result.json。change_records 记录操作、前后 SHA256、目标 id 和未直接操作的元素数。verify 从快照重放操作并比对最终字节、尺寸、摘要与契约。外部图缺少原始数值绑定时无法反算科学数据，需按原材料复核。后续修订从原图重放累计补丁。edit 与 export 用于源表图。
