# 实验装置图与技术路线图

F03 · `challenge-9034312d` · `apparatus_and_technical_route` · v2.0.0

一个以原始材料和接口拓扑为依据的绘图工具。内置装置图元、编号工艺流程和多阶段路线三种布局。Python 3.9+，标准库运行，无安装步骤。

## 运行

Harbor 安装路径为 `/skills/weekly-skill`。`run`、`render`、`edit`、`patch-svg` 和 `verify` 的输出位置默认是 `/app/output`，可用 `--out` 覆盖。`run` 和 `render` 默认读取 `/input/case.json` 与同目录 `task.md`，也支持当前目录或显式文件。输入目录的可读材料可用 `inspect` 盘点。

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S scripts/f03.py inspect --case /tmp/f03/input/case.json
PYTHONDONTWRITEBYTECODE=1 python3 -S scripts/f03.py run --case /tmp/f03/input/case.json --out /tmp/f03/out
PYTHONDONTWRITEBYTECODE=1 python3 -S scripts/f03.py render --spec /tmp/f03/work/spec.json --case /tmp/f03/input/case.json --out /tmp/f03/out
PYTHONDONTWRITEBYTECODE=1 python3 -S scripts/f03.py edit --base /tmp/f03/out --patch /tmp/f03/work/patch.json --out /tmp/f03/revised
PYTHONDONTWRITEBYTECODE=1 python3 -S scripts/f03.py verify --case /tmp/f03/input/case.json --out /tmp/f03/revised
PYTHONDONTWRITEBYTECODE=1 python3 -S examples/run_examples.py
```

示例脚本生成标有 **Illustrative Example** 的合成材料和输出，运行目录位于 `/tmp/f03v2_example_test/`，以 `summary.json` 汇总多图、PDF 取证、模板、修订与负向门禁。源码包内没有预生成案例图。

## 从材料到模型

`run` 读取输入文件的实际字节并登记 SHA-256、字节数和位置。支持 JSON、JSONL、CSV、TSV、带明确结构的 XML、Markdown 和纯文本。识别扩展名未知但内容可解读的文件。自动文本入口适用于显式部件清单、编号行、阶段标题、端口和 `A.outlet → B.inlet` 等连接表达。原始 PDF 和图像登记为来源，页内事实和复杂叙述交由 Agent 阅读并填写规格。图像、版式复杂的 PDF、任意二进制格式和叙述中的隐含科研关系，均可能需要人工或 Agent 确认。

| 项目 | 规格与效果 |
| --- | --- |
| 图型 | `diagram_kind`，也接受 `diagram_type` 或 `type`。应用到多图时使用 `diagrams` 或 `figures`。 |
| 装置 | `components` / `equipment` / `nodes`。部件用 `component_id` 或 `id`。支持反应器、泵、流量计、阀、传感器、加热炉、冷凝器、过滤收集、气瓶和电极。同类部件或重名标签显示设备编号。 |
| 接口与放大 | `ports` 中保存 `port_id`、`direction`（`in`、`out`、`both`）、`side` 和 `offset`（0–1）。`zoom_insets` 可指定 `element_id`、`target`、`label` 和 `note`。 |
| 工艺 | `steps` 按正文给 `step_id` 和 `label`，可用 `step_order`、`body_order` 显式核对。分流、合流、末端节点允许独立布局。回流边用 `recycle: true`。 |
| 路线 | `stages` / `phases` 给 `stage_id`、`label`、`input`、`method`、`output`。阶段可嵌套活动与 `milestones`，或由节点的 `stage_id` 引用。`orientation` 可取 `horizontal` 或 `vertical`。 |
| 连线 | `edges` / `connections` / `dependencies` 给 `edge_id`、`source`、`target`、`channel`。指定端口时可用 `source_port` / `target_port`，或简写成 `V1.outlet`。明确的来源方向可另记 `expected_source`、`expected_target`。 |
| 证据 | `evidence` 的 `element_id` 与节点、连线、阶段或详图 ID 对应。用 `source_id` 和 `locator` 定位。推论给出推导依据。受控示例允许 `source_id: "spec"` 指向规格原文。 |
| 补充契约 | `result_fields` 或 `--fields` 补齐案例要求的自定义字段。工具校验常见字段声明、JSON Schema 类型、必填项、数组 `minItems`、工件位置和本地引用。 |

物料流用深蓝实线，能量与热流用橙红虚线，信号与控制信息流用紫灰点划线。`required_parameters` 可在装置级声明应给出的参数。资料中没有读到功率或可靠端口时，运行结果明确标为 `partial`，不把猜测连成管路。

### 规格片段（Illustrative Example）

```json
{
  "diagram_kind": "apparatus",
  "title": "Illustrative Example · Valve and receiver",
  "components": [
    {"component_id": "V1", "label": "Valve V1", "kind": "valve", "ports": [{"port_id": "outlet", "direction": "out", "side": "right"}, {"port_id": "command", "direction": "in", "side": "bottom"}]},
    {"component_id": "C1", "label": "Receiver", "kind": "collection", "ports": [{"port_id": "inlet", "direction": "in", "side": "left"}, {"port_id": "measurement", "direction": "out", "side": "bottom"}]}
  ],
  "connections": [{"edge_id": "E1", "source": "V1.outlet", "target": "C1.inlet", "channel": "material"}],
  "evidence": [{"evidence_id": "e1", "element_id": "E1", "source_id": "spec", "locator": "/connections/0", "status": "observed_fact"}]
}
```

### 编辑片段（Illustrative Example）

```json
{"operations": [
  {"op": "set_label", "target": "V1", "label": "Metering valve V1"},
  {"op": "set_parameter", "target": "V1", "name": "Setpoint", "value": {"value": 15, "unit": "%"}},
  {"op": "add_edge", "edge": {"edge_id": "E2", "source": "C1", "source_port": "measurement", "target": "V1", "target_port": "command", "channel": "control_signal"}}
]}
```

模型修改需要原有 `spec.json` 和可映射的 SVG 分层。`--source-svg` 可指定与模型组匹配的外部 SVG。新增连线在原连接层插入，已有组以源字节保存，整体布局与节点尺寸固定。所选标签或参数需要放进现有框，较长修订可能触发溢出门禁。原稿和修订稿快照位于 `revisions/`。draw.io 根据修订模型重新生成，保留该模型中其他元件的几何和接口标识。可在编辑器继续用 SVG 文字和形状、draw.io 图层和真实连接点修改输出。

### 外部底图与取证

```sh
export PYTHONDONTWRITEBYTECODE=1
python3 -S scripts/f03.py locate --case /tmp/f03/input/case.json --query "Valve"
python3 -S scripts/f03.py patch-svg --source-svg /tmp/f03/input/starter.svg --patch /tmp/f03/work/patch.json --out /tmp/f03/patched
python3 -S scripts/f03.py verify --out /tmp/f03/patched
```

PDF 通过可选的 Poppler `pdftotext -layout -enc UTF-8` 按页抽取。按 `locate` 返回的页内行号重新查看原件。无文字层、缺工具或部分空白页时需人工核对。对已核实材料用 `evidence` 写元素、来源与定位，也可用 `reviewed_sources` 列出已读来源 ID。仅清除该源的通用盘点提醒，证据缺口仍保留。完整可执行规格和双模式补丁见 [SKILL.md](SKILL.md)。

| 模型操作 | 参数 |
| --- | --- |
| set_label / set_parameter / set_parameters | target 与 label、name + value 或 parameters 映射 |
| add_node / remove_node | node 对象或 target。新增先选空位，必要时扩展画布。显式处理关联边 |
| reverse_edge / update_edge | target。反向交换端口并检查方向约束。更新用 changes 指定 channel、label、source_port、target_port、recycle |
| add_edge / remove_edge | edge 对象或 target |
| update_stage / update_inset | target 与 changes。阶段可改 label、input、method、output，详图可改 label、note、target |

独立底图走 `patch-svg` 或无基础规格时的 `edit --source-svg`。用 svg_edits 数组按唯一 id 指定 target。replace_text 修改叶元素 text，set_attr 使用 attr 与 value，recolor 使用 fill 或 stroke，remove_element 删除整个元素。只拼接选中区间，父组字节变化一并列入 changed_ids。按哈希保留两份快照，verify 重放补丁。外图交付 SVG、PDF、PNG、报告与审计记录，不合成 draw.io 拓扑。支持普通 DOCTYPE、局部 marker 引用、标准几何和常用路径 M/L/H/V/Q/C/Z。拒绝自定义实体，不加载外部 DTD。完整 SVG 规范中的复杂样式、滤镜、外链资源、嵌套文字和路径效果可能无法导出，需查看报告与原稿。

## 导出、验证和边界

- 首张图使用 `diagram.svg`、`diagram.drawio`、`diagram.pdf`、`preview.png`。其他图加编号。`result.json` 保留图件路径、输入契约、来源、证据、修改与 SHA-256 清单。
- PDF 由 SVG 几何直接写成矢量，按 96 CSS px/in 转成 72 pt/in。PNG 默认 120 dpi，`--dpi` 可设置。`render_report` 检查页面尺寸、字体、RGB 色系和字形。可选 Poppler 或 `rsvg-convert` 缺失会记录在报告中，内置光栅化仍会生成 PNG。在只有内置字体或缺少对应字形时，报告会提示查看器字体依赖或替换字形。
- `verify` 检查步骤、已记录的方向、SVG 的实际笔划与箭头、图例、draw.io 的 `source`/`target`、PDF/PNG 文件结构、输出指纹及契约。它验证模型与材料声明的一致性，原始材料中的科研判断仍需审阅。通用 SVG 的滤镜、嵌入图片及复杂文字布局超出本工具的绘制子集。
