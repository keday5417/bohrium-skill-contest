# 学术 PPT 生成与编辑

版本 3.0.0，面向 Harbor P03（`ppt-6ad93034`）。新建或局部修改可编辑演示，逐页追溯证据并记录可恢复的版本。文件包、原生图表与工作簿、表格、演讲备注、Diff 和静态门禁仅用 Python 标准库。支持 Python 3.9+ 和 `python3 -S`，无需安装 Python 包。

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
| `locate` | 只向标准输出写检索 JSON，不改计划、结果或预览 |
| `plan` | 工作区 `plan.json` 含证据、生成或编辑计划及缺口，供审阅 |
| `build` / `edit` | 使用已保存计划生成或编辑，保存 pending 阶段，后续 render 执行完整门禁。可用 `--plan-file` 指定审阅版 |
| `diff` | 读取 `slide_diff.json`，可用 `--diff-file` 指定 |
| `rollback` | 读 Diff 中的快照路径，核对 SHA-256 后还原到 `--destination` 或同目录的恢复副本 |
| `render` | 用当前 PPTX 重新探测和导出，更新结果并重新核验 |
| `verify` | 读取结果和实际产物，在工作区写 `verify_report.json`。门禁失败退出 1 |

`--case` 和 `--task` 可覆盖默认文件名，附件相对 `case.json` 目录。多份演示文件时明确标记模板和起始稿，可用 `--template` 和 `--starter`。工作和输出路径需要在输入目录之外。

## 检索与引文核验

示例（Illustrative Example）在 Harbor 默认目录运行，关键词和来源 ID 按实际材料替换。

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S scripts/p03.py locate --query "control" --source paper --limit 8
```

省略 `--source` 搜索所有已登记文本来源，包括任务说明。输出含 `case_id`、`query`、截断前位置数 `hit_count` 和 `hits`，默认最多 8 条。精确匹配优先，其次忽略大小写，再做 NFKC 和断词匹配，同级按出现次数排序。长页返回命中附近的规范化片段。无法提取的来源会跳过，零命中不能证明原文未报告。

核对 `path` 后将 `source_id`、`locator`、`excerpt` 填入 evidence。PDF 按物理页、DOCX 正文按段落、Markdown 与 CSV/TSV 按物理行定位，编号从 1 开始。JSON 用 `JSON #/list/0` 形式指向叶子，数组从 0 开始。输入 PDF 仍需 pdftotext 和可读文本层。引文区分大小写，先按原文查找，再限于指定位置折叠空白、软连字符、断行连字符、弯引号和破折号。保留数值精度，错页或无依据推断标为未核实。自由描述的位置不能代替精确定位，优先复用检索返回值。

DeepSeek 计划兼容 `id`、`source`、`source_locator/location/page` 和 `quote/text`。缺少证据编号时自动分配。verified、observed、fact 归为观察，inferred、derived 仍需 reasoning，missing、unverified 保留缺口。slide_id 去除首尾空白，秒数接受浮点数或 `"45s"`，正数四舍五入到整秒。编辑可用 operation、action 或 type 指定已有 op，冲突时拒绝执行。

## 材料与生成计划

`case.json` 包含原始 `case_id`、`output_contract`、材料附件及约束。用 `materials`、`sources` 或 `attachments` 声明实际文件。每条材料至少有 `path` 和稳定 `source_id`，可加 `role`、`publication_type`、`version`、`doi`。常用 `role` 为 `paper`、`template`、`starting_deck`、`data` 或 `figure`。约束含 `audience`、`language`、`slide_count`、`duration_seconds`。

下面是接口示意（Illustrative Example）。证据引用须能回查实际材料。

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
        {"evidence_id": "e-a", "status": "observed_fact", "source_id": "paper", "locator": "line 4", "quote": "Reference variation drops to 0.00740 V."}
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

### 不带计划运行

`run` 优先读取案例中的 plan、slides 或 edits。没有页计划时，按章节角色抽取原句，先覆盖结果和结论等关键角色，再按问题、方法、结果、讨论、结论排序。原文未识别出章节时保留待审提示。结构化 outline 可用角色到内容的字典，或含 role、title、bullets 的列表。
自动模式要求附件的 label 在入选页文字里有唯一对应。数据文件默认做表，显式提供 `chart_type` 可绑定图表。示例声明（Illustrative Example）如下。

```json
{"source_id":"calibration","path":"calibration.csv","role":"data","label":"Figure A","caption":"Reference variation","unit":"V","chart_type":"column"}
```

数字在原生缓存与工作簿中保留原词形。短单系列、位数一致的普通小数可显示固定精度标签。长数、异构精度或科学计数法优先结合原表复核。图轴刻度为绘图刻度，不能作为数据来源。只有位图而要求重绘时保留原图并登记缺口。没有可核对的数值就不生成曲线。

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

参见 [两份可直接解析的计划示例](SKILL.md)。`replace_text` 配合 `old_text` 和 `new_text` 可跨同一段落的多个文字片段，要求唯一匹配，避免覆盖动态字段。整段替换沿用首个片段样式，复杂混排优先用精确替换。支持组合内文本选择，组合内图表替换需先在源应用核定范围。Diff 中 `element_changes` 展开前后文字、单元格、关系和位置，`notes_changed` 标记备注变化。继承页的原稿定位仅说明原稿内容。
每轮保存独立输出目录。按 diff.rollback.command 恢复，或使用下面的命令另存快照。恢复后若需交付，重新执行对应轮次的导出与核验。

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S scripts/p03.py rollback --diff-file /tmp/my-case/output/slide_diff.json --destination /tmp/my-case/restored.pptx
```

## 输出与门禁

标准产物包括 `result.json`、`presentation.pptx`、`slide_plan.json`、`evidence_map.json`、`speaker_notes.json`、`audit.json`、`render_report.json`。编辑另有 `slide_diff.json` 和 `snapshots/`。预览包括 `presentation.pdf`、逐页 `slide-001.png` 等和 `rendered_text.txt`。报告记录尝试、实际后端、字体、检查来源、近似项及文件 SHA-256。最后的 verify 会重新计算指纹、检查 PNG 容器、页序、源文件、受保护部件和契约。

1. 用 PATH 探测 soffice 或 libreoffice，隔离临时 HOME、配置和用户 profile。原生导出失败或无法验证时退回标准库。
2. `preview_pdf.py` 解析实际 PPTX 的母版、主题、背景、文字、表格、图表缓存、图片和组变换，生成带文本层的 PDF。可用时调用 pdfinfo、pdftotext、pdffonts、pdfimages 复核。无 pdftotext 时导出绘制文本记录，并注明来源。输入论文 PDF 的自动提取仍需 pdftotext。
3. 优先 `pdftoppm -png -r 144`，缺失或失败时用 `raster.py` 从同一 PPTX 独立绘制 PNG，长边上限 2400 像素。标准库后端适配自同系列模板预览实现，所有运行代码随包提供。

本机可读 TrueType 字体用于轮廓绘制。无相应字形、复杂效果、组合图表、特殊图片编码或多语言排版应检查 limitations。标准库不模拟动画和 Office 的完整排版引擎。Unicode、EMUs、源数字、图像比例和只读部件校验直接查看生成文件。几何容量为保守估算，复杂自动换行、字体差异和学术判断需要查看真实材料与预览。

原 `output_contract` 随案例读取。未知的案例专用字段可用计划中的 `result_fields` 或 `--result-fields PATH` 提供真实值。空值、错误类型与数量不足会按契约报错。最终保存之后再运行 `verify`。退出 0 表示门禁通过，带已陈述缺口的 `partial` 也可能通过门禁。

## 本地动态示例

```sh
PYTHONDONTWRITEBYTECODE=1 python3 examples/run_examples.py
PYTHONDONTWRITEBYTECODE=1 python3 -S examples/run_examples.py
```

所有示例由脚本在 `/tmp/p03v3_example_test/` 动态构造并标记 Illustrative Example，覆盖生成、双轮编辑及回退、组合内跨片段替换、空 PATH 自动成稿、仅位图与缺图降级，以及母版、精度、比例、溢出、必填字段五个负向门禁。各场景保留 commands.log 与核验报告。示例不使用平台的三个固定案例。

本地 Python 3.9.6 示例（Illustrative Example）生成、首次编辑、再次编辑分别交付 5、6、5 页，verify 均退出 0。新增只读检索与别名测试通过，同页断词与全角标点可核验，错页、错行、错段、错叶子、篡改数值和缺少依据的推断均未通过证据核验。
