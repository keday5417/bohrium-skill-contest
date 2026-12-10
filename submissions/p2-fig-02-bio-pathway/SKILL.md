---
name: biological-mechanism-pathway-diagram
description: Generate or locally edit source-grounded biological mechanism and pathway diagrams with distinct gene and protein notation, compartment-aware routing, linked experimental data, editable SVG and draw.io, vector PDF and verified previews.
---

# 生物机制与通路图

用于 Harbor `biological_mechanism_pathway`。从实际 `/input/case.json`、`/input/task.md`、材料、数据表与可编辑原稿读取约束。保留原 `case_id` 和 `output_contract`。默认在 `/app/work` 写阶段性材料，在 `/app/output` 写交付件。

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S /skills/weekly-skill/scripts/f02.py run
```

1. `inspect` 枚举实际文件、SHA-256、来源版本和可编辑输入。阅读原文段落与数据行。 `extract` 转换结构化记录或简短明确的关系句。遇到原始 PDF、复杂叙述或表头歧义时，在工作目录用 `--model` 提供复核过的结构化记录，逐条回链实际 `source_id`、页段或表行。PDF 页码加摘录或转述可以声明为原页已复核，见 README 的证据格式。找不到原始依据就记录不确定性。
2. 核对每个实体的物种、官方符号、别名与区室。基因按物种符号斜体（如人类 *TP53*、小鼠 *Tp53*），蛋白正体（如 p53）。基因、蛋白、蛋白复合物、小分子、代谢物和细胞类型分别建实体。复合物用双层轮廓和成员名称。同名实体使用独立 `entity_id`，边和表优先引用 ID。
3. `plan` 布局，`render` 写分层 SVG 和有真实终端的 draw.io。实心箭头为激活，T 形终端为抑制，空心箭头和 `+P`、`Ub`、`Ac` 徽标为特定修饰，双圆点为结合，双尖括头为转运，虚线与 `?` 为未核实关系。缺端点时生成带标签占位，缺方向时保留无指向虚线。确认配体位于胞外、跨膜受体骑跨双层质膜、转运线穿过相关膜、分支和反馈方向可读。
4. 用实际 CSV 按 ID 映射 `log2FC`、`p_val`、`confidence`。检查图例与图面颜色、显著性标识、线宽相符。数值缺失或冲突时记录原因。 `edit` 基于原 SVG 与 spec 执行局部标签、边语义或数据更新，核对受保护对象和 `edit_diff.json`。
5. `export` 运行标准库向量 PDF 导出，发现可用渲染器时生成真实 PNG 并记录检查。打开预览检查箭头、膜穿越、标注遮挡、字体与图例。用 `--fields` 补充实际契约要求的特有值，保留科学判断及不确定性的依据。

Harbor 预算为 **64 次模型请求 / 900 秒 / 单响应 16,384 tokens**。先输出有源的阶段性结果，把余量留给歧义和预览复核。每次最后保存 `/app/output/result.json` 后，运行确定性 `verify`。必填字段、`minItems`、源文件或图面门禁失败时，修正后重跑，无法补齐时保留诚实的状态与原因。

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S /skills/weekly-skill/scripts/f02.py verify
```

本地命令、输入格式和编辑示例见 [README.md](README.md)。
