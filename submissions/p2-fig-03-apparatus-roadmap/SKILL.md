---
name: apparatus-and-technical-route-diagram
description: 从实际科研材料生成或局部修订可编辑的实验装置图、编号工艺流程图和分阶段技术路线图，核对接口、流向、步骤、证据及 SVG、draw.io、PDF、PNG 导出。
---

# 实验装置图与技术路线图

适用于 `apparatus_and_technical_route`。先读 `/input/case.json` 和 `/input/task.md`，再按盘点结果查看实际材料及起始图稿。在 `/app/work` 记录证据和编辑请求。所有交付写入 `/app/output/`。Python 3.9+ 标准库即可运行。下列命令从任意工作目录执行。

## 1. 自动解析并先交付可核对结果

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S /skills/weekly-skill/scripts/f03.py run
```

默认读取 `/input/case.json`、`/input/task.md`、案例声明的附件及输入目录中的扩展材料。脚本按内容识别结构化 JSON、CSV、TSV、XML 等，以及文本中的部件、编号步骤和明确箭头。新扩展名会按内容尝试解析。可使用 `inspect` 查看来源 ID、文件指纹、输出契约和待确认材料。缺失参数或未确定两个端点的管路进入 `uncertainty`。可读部分会先输出；无可提取的图元时保留有说明的部分结果。

## 2. 复杂材料先做证据表，再精确渲染

查看 `result.json`、原始材料和 `/app/output/spec.json`。若材料是论文 PDF、图片、复杂附件，或自动结果遗漏连接、阶段、输出物及编辑要求，由 Agent 直接阅读真实材料。保存所需图和证据到 `/app/work/spec.json`。键名可采用下列约定或 [README](README.md) 所示别名。

- `diagram_kind` 取 `apparatus`、`process_flow` 或 `technical_route`。多个图可用 `diagrams` 数组，每张图给出 `diagram_id` 与 `title`。
- `components`、`steps` 或 `nodes` 记录部件与步骤的 ID、标签、图元类型和参数。`ports` 记录 `port_id`、方向、侧边与位置。
- `edges` 或 `connections` 记录 `edge_id`、`source`、`target`、`source_port`、`target_port` 和 `channel`。回流需显式标记 `recycle`。工艺图用 `step_order` 对照正文，分支编号沿用正文。技术路线可用 `stages` 描述阶段、输入、方法、输出与里程碑。
- `evidence` 记录 `evidence_id`、`element_id`、`source_id`、`locator`、`status`。定位可用 PDF 页和图号、正文节与段落、文件行号或 JSON Pointer。直接材料用 `observed_fact`，推导用 `inference` 并交代依据，缺失与矛盾用 `unverified_or_missing`。可用 `inspect` 获取带 SHA-256 的来源 ID。依据 `output_contract` 填写案例特有的结果字段。

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S /skills/weekly-skill/scripts/f03.py render --spec /app/work/spec.json
```

案例特有字段可放进规格的 `result_fields`，或者用 `--fields /app/work/fields.json` 指定。选择 `--case`、`--task`、`--out` 可在本地使用同一套入口。

## 3. 源保护局部修订

先保存 Agent 审核过的基础规格。将修改写入 `/app/work/patch.json` 的 `operations`，操作支持 `set_label`、`set_parameter`、`set_parameters`、`add_edge` 与 `remove_edge`。补线需写两个已知端点和流类型。可用 `--diagram` 选择多图结果中的一张。

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S /skills/weekly-skill/scripts/f03.py edit --base /app/output --patch /app/work/patch.json
```

编辑默认采用上次生成的分层 SVG。若案例提供与基础规格对应的兼容分层 SVG，可用 `--source-svg /input/原图.svg`。脚本用原 SVG 字节片段替换选中的组，记录原稿、修订稿、坐标和组指纹。对于不具备可映射分层或使用了超出 SVG 渲染子集的旧稿，先核对真实原稿并记录无法自动保真的内容，再按实际任务提供可验证的部分交付。

## 最终交付与门禁

`result.json` 保留 `case_id`、原始 `output_contract`、`status`、`sources`、`uncertainty`、`change_records` 和图件索引。输出目录包含 `spec.json`、分层 SVG、可编辑 draw.io、矢量 PDF、PNG 和 `render_report*.json`。检查图稿中的每条物料、热流、信号线以及证据定位。`pdftoppm`、`pdfinfo`、`pdftotext` 和 `rsvg-convert` 仅用于可选的导出检查或预览。工具缺失时，PNG 由标准库渲染，字体或外部检查缺口明确写入报告。

**最后一次保存 `/app/output/result.json` 后**，运行最终门禁。

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S /skills/weekly-skill/scripts/f03.py verify --case /input/case.json
```

退出 `0` 表示通过机械检查，`partial` 仍可能有未确认的材料、参数或字形。退出 `1` 时读取实际错误，修正规格、输出与契约字段后再验证。必填字段、`minItems`、方向、端点或图例门禁失败时，结果不得标为 `success`。材料不足时保留可核对的部分交付和具体限制。
