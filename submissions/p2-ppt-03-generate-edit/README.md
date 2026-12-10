# 学术 PPT 生成与编辑

版本 1.0.0，面向 Harbor P03（`ppt-6ad93034`）。新建或局部修改可编辑演示，逐页追溯证据并记录可恢复的版本。文件包、原生图表与工作簿、表格、演讲备注、Diff 和静态门禁仅用 Python 标准库。支持 `python3 -S`，无需安装 Python 包。

## 命令

在 Skill 根目录执行一条命令，默认读取 `/input/case.json` 和 `/input/task.md`。

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S scripts/p03.py run
```

本地输入、工作与输出分开。各子命令接受同一组目录参数。

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S scripts/p03.py inspect \
  --input-dir /tmp/my-case/input --work-dir /tmp/my-case/work --output-dir /tmp/my-case/output
PYTHONDONTWRITEBYTECODE=1 python3 -S scripts/p03.py run \
  --input-dir /tmp/my-case/input --work-dir /tmp/my-case/work --output-dir /tmp/my-case/output \
  --plan-file /tmp/my-case/work/reviewed-plan.json
```

| 命令 | 文件与行为 |
| --- | --- |
| `inspect` | 工作区 `inventory.json` 含源文件 SHA-256、版式、页和形状 ID、原始文本及工具探测 |
| `plan` | 工作区 `plan.json` 含证据、生成或编辑计划及缺口，供审阅 |
| `build` / `edit` | 使用已保存计划生成或编辑，运行结果门禁。可用 `--plan-file` 指定审阅版 |
| `diff` | 读取 `slide_diff.json`，可用 `--diff-file` 指定 |
| `rollback` | 读 Diff 中的快照路径，核对 SHA-256 后还原到 `--destination` 或同目录的恢复副本 |
| `render` | 用当前 PPTX 重新探测和导出，更新结果并重新核验 |
| `verify` | 读取结果和实际产物，在工作区写 `verify_report.json`。门禁失败退出 1 |

`--case` 和 `--task` 可覆盖默认文件名，附件相对 `case.json` 目录。多份演示文件时明确标记模板和起始稿，可用 `--template` 和 `--starter`。工作和输出路径需要在输入目录之外。

## 材料与生成计划

`case.json` 包含原始 `case_id`、`output_contract`、材料附件及约束。用 `materials`、`sources` 或 `attachments` 声明实际文件。每条材料至少有 `path` 和稳定 `source_id`，可加 `role`、`publication_type`、`version`、`doi`。常用 `role` 为 `paper`、`template`、`starting_deck`、`data` 或 `figure`。约束含 `audience`、`language`、`slide_count`、`duration_seconds`。

下面是接口示意（Illustrative Example）。证据引用必须逐字匹配实际材料。

```json
{
  "mode": "generate",
  "slides": [
    {
      "slide_id": "result-a",
      "role": "result",
      "title": "Reference variation drops to 0.00740 V",
      "bullets": ["The same calibration is used in both conditions."],
      "notes": "Walk through the control branch before interpreting the change.",
      "evidence": [
        {"evidence_id": "e-a", "status": "observed_fact", "source_id": "paper", "locator": "Results, paragraph A", "quote": "Reference variation drops to 0.00740 V."}
      ],
      "visuals": [
        {"element_id": "plot-a", "kind": "chart", "chart_type": "column", "source": {"source_id": "data", "locator": "CSV all rows"}, "label": "Figure A", "caption": "Reference variation after calibration", "unit": "V"}
      ]
    }
  ]
}
```

`visuals` 可引用已登记的 CSV/TSV，默认第一列是类别，其余列为系列。`table` 全部保留单元格。可直接提供 `rows` 或 `categories` 与 `series`（每条 `{name, values}`），同时给出精确数据摘录 `source.quote` 和材料定位。图表类型支持纵柱、横条和折线。原始科学数值使用字符串保留精度和格式。图像用 `kind: image` 和 `path` / 图片来源 ID，支持 PNG、JPEG。位图内容按原图引用，原件可用时保留字节和长宽比。图注、编号、单位独立于绘图部分保存。缺文件、无合法数据、超出可读面积时可在备注保留图注，登记缺项。

从短 Markdown、文本提纲、带文本层 PDF 或结构化 `outline` 可自动抽取页面初稿。给定总时长时，`slide_plan.json` 记录与总时长相符的逐页秒数。长篇 PDF、结果与讨论混合、扫描件、双栏、公式或复杂表格需按原文准备计划。文本抽取工具可选。无模板使用内置 16:9 学术母版；有模板按 `layout` 名称或实际路径指定。生成最多 80 页，遵从更严格的案例页数。

## 局部编辑计划

在 `case.json` 指定 `starting_pptx` 或用 `--starter`。计划取 `mode: edit`，`edits` 按顺序执行。页号以本轮起始稿为准，`slide_id` 可从检查报告取得。插入和移动的 `position` 指当前演示的 1 基目标位置，移动按移出后的列表计数。

| 操作 `op` | 所需内容 |
| --- | --- |
| `compress` / `expand` / `rewrite` / `translate` | 经原文核对的新 `title`、`bullets` 或 `selector` + `texts`，可加 `audience`、`language` |
| `replace_text` | `selector` 指定 `shape_id`、形状名或占位符，`texts` 提供该形状的新段落 |
| `notes` | `notes` 提供修改后的完整讲解备注 |
| `update_chart` / `update_table` / `update_image` | `selector` 指向指定对象，`visual` 提供新数据或文件及原始图注 |
| `insert` | `position` 和完整新页 `slide` |
| `move` / `delete` | `slide_number` 或 `slide_id`。移动另需 `position` |

每项写 `edit_id`、`reason` 和 `source`（任务定位或学术证据）。可在 `slide_metadata` 按页补齐起始稿的 `role`、主张、语言和证据。含源材料新数字的改写要提供对应 `evidence`。语义压缩、扩写、切换受众与翻译由调用者依据论文写入计划，脚本只执行明确的局部补丁。现有模板沿用起始稿的母版和主题，另换模板属于独立重排任务。支持通用 Transitional PresentationML，复杂 SmartArt、旧式 OLE 和特殊字体需查看实渲染或原程序。

## 输出与门禁

标准产物包括 `result.json`、`presentation.pptx`、`slide_plan.json`、`evidence_map.json`、`speaker_notes.json`、`audit.json`、`render_report.json`。编辑另有 `slide_diff.json` 和 `snapshots/`。渲染可用时产出真实 PDF 与逐页 PNG。脚本用 `shutil.which` 探测 LibreOffice 和 Poppler，缺工具或失败明确说明。Unicode、EMUs、源数字、图像比例和只读部件校验直接查看生成文件。几何容量为保守估算，复杂自动换行、字体差异和学术判断需要查看真实材料与预览。

原 `output_contract` 随案例读取。未知的案例专用字段可用计划中的 `result_fields` 或 `--result-fields PATH` 提供真实值。空值、错误类型与数量不足会按契约报错。最终保存之后再运行 `verify`。退出 0 表示门禁通过，带已陈述缺口的 `partial` 也可能通过门禁。

## 本地动态示例

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S examples/run_examples.py
```

所有示例由脚本在 `/tmp/p03_example_test/` 动态构造并标记 Illustrative Example，包含生成、局部编辑及回退、图片缺件和负向门禁。示例不使用平台的三个固定案例。
