---
name: academic-ppt-template-adapt
description: >-
  将科研论文、图表与汇报提纲排入给定学术 PPTX 模板，或把现有学术 PPTX 从封面到末页迁入指定母版和版式。用于需要可编辑演示、逐页证据和渲染核验的任务。
---

# 学术 PPT 模板与格式适配

按 `/input/case.json`、`/input/task.md` 和实际附件确定目标模板、听众、时长、页数和 `output_contract`。在 `/app/work` 工作，将结果保存到 `/app/output`。脚本可从任意工作目录调用。

## 运行

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -S /skills/weekly-skill/scripts/p02.py run
```

材料模式下，先用 `inspect` 读取附件指纹、版式占位符和实际提取文本。有页级提纲时可直接使用。独立论文先按问题、方法、最有说服力的结果、局限和结论撰写页级计划。针对实际听众和时长分配页数与讲述时间。每页明确主张、对应图表、讲解要点和实际来源定位，保留数值、单位和限定条件。用 `--plan /app/work/plan.json` 应用经核对的计划。脚本在缺少计划时可保存带来源位置的摘录稿，并标为 `partial`。

迁移模式下，识别目标模板和整册起始稿。直接运行可保留每个源页的文字、图表和备注。计划可按 `source_index` 提供版式、来源定位和补充讲稿。若某套模板有多个候选，用 `--template` 和 `--starting` 指定附件路径。

需要分步定位时，用下面的子命令替换 `run`。每一步使用相同的输入、输出和工作路径。

| 命令 | 产物 |
|---|---|
| `inspect` | `inspection.json`、`source_text.json` |
| `map-template` | `template_mapping.json`，包含候选母版、版式和占位符坐标 |
| `adapt` | 可编辑 PPTX 和阶段性 `result.json` |
| `render` | 真实导出、页数和抽检结果，或渲染缺口记录 |
| `verify` | `verify_report.json`，校验实际演示和最后保存的 `result.json` |

## 最终核验

- 证据使用 `source_id`、`evidence_id` 与真实页码、图表、章节或数据位置。逐字引文使用 `excerpt`，并核对其所在页、行或段落。推断注明依据，缺证据或无可靠读取结果时保留不确定性。
- 检查 `layout_mapping_records` 是否覆盖整册，核对目标母版、版式、主题链和源页对应关系。用 `layout_fallback_records` 定位版式替代、分栏、续页和讲稿容量问题。
- 核对图号、原生表格单元格、图像等比缩放和每页 `notesSlide`。存在实际 PDF 和 PNG 时，再核对页数、文字、比例、图像和 PDF 字体记录。
- 最后一次编辑并保存 `/app/output/result.json` 后运行 `verify`。保留原始 `case_id` 和所有契约字段。缺少必填项、数组数量不足、静态门禁失败或导出未核验时按实际情况使用 `partial` 或 `failed`。

Harbor 预算为 **64 次模型请求 / 900 秒 / 每次响应 16384 tokens**。先保存能复核的阶段性结果。批量映射、排版和机械检查交给脚本，把模型调用留给科研主线、来源核对和讲稿。

[计划格式、参数和本地复跑方法](README.md)

