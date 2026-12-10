---
name: scientific-data-chart-generator-editor
description: "Generate and revise source-bound scientific figures from CSV, TSV, or JSON tables. Use for bars with errors and significance, lines, scatter, boxplots, heatmaps, journal styling, editable SVG, and verified PDF/PNG export."
---

# 科研数据图表生成与编辑

用实际源表交付可编辑 SVG、矢量 PDF、PNG、逐图元数据索引和核验报告。依据任务说明、源表及统计说明绑定列、量纲、单位和实体。沿用材料提供的 SD、SEM、95% CI、样本量、显著性与拟合参数。

## Harbor

在 `/app/work` 读取 `/input/task.md` 和 `/input/case.json`。若输入已有结构化图表规格，一步生成并验证交付物。

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S /skills/weekly-skill/scripts/f04.py run
```

如果案例尚未绑定所需列，使用 `inspect` 查看原契约与附件，逐份阅读实际文件。使用 `extract --file <源表>` 查看原始列和值。按 [README.md](README.md) 写出 `/app/work/chart_spec.json`，用 `plan --case /input/case.json --spec /app/work/chart_spec.json` 检查绑定，再调用渲染。

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S /skills/weekly-skill/scripts/f04.py render --case /input/case.json --spec /app/work/chart_spec.json --out /app/output
```

正式输出位于 `/app/output`。按输入 `output_contract` 保留全部所需字段、`case_id`、`status`、`sources`、`uncertainty` 和 `change_records`。额外契约字段可由 Agent 在 `result_fields` 填入有证据的值。64 次模型请求、900 秒、单次 16384 tokens。先保存可核查的阶段性结果，再补齐图、标注和证据。正式案例和计分由 Harbor 提供。

## 图面、来源与核验

1. 选图型并锁定源表、字段、系列和单位。柱形采用零基线，按源列绘制误差线。折线的颜色、线型、标记形状一致联动。用源表五数概括绘箱体，用连续色条表示热图测量值。按期刊要求设置 `nature_single_col`、`double_col` 或 `presentation_slide`。
2. 保留空值和冲突的证据位置。空白、NA、NaN 不生成零值。缺单位、冲突拼写、未报告样本量或误差定义等进入 `uncertainty`。用论文、图注和表格核对实体；将实际冲突处绑定到实体声明的来源。
3. 用 `extract --out /app/output --element-id <ID>` 从图元查询数据。用 `extract --out /app/output --source-id <ID> --row-index <行号> --column <列名>` 从源表反查图元。行号从首个数据记录起算为 1。
4. 需要修订时将 `edit --base` 指向已验真的稿件，给出 `--patch` 和 `--out`。局部修订保留未影响面板的原 SVG 字节，并记录版本、受影响面板和源表单元格。用 `export` 重导 PDF 与 PNG。
5. 最后一次保存 `result.json` 后，独立执行 `verify --case /input/case.json --out /app/output`。它从最终 SVG 的图元和刻度反算并比对源数据，还检查图例、标注、排版、变更和导出结构。只有必填字段和门禁均通过且无待核查项才使用 `success`。有可用图但存在范围或渲染不确定性时使用 `partial`。门禁失败时按诊断回到规格或来源修订。

本地自测可运行 `PYTHONDONTWRITEBYTECODE=1 python3 -S examples/run_examples.py`。示例数据只在 `/tmp/f04_example_test/` 生成。
