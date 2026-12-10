---
name: academic-ppt-generate-and-edit
description: Generate editable academic presentations from a paper, results section or outline, and make scoped edits to a starting PPTX. Map each slide to evidence, insert source-backed charts or figures, preserve the master and untouched pages, record revisions, and verify the exported deck.
---

# 学术 PPT 生成与编辑

在 Harbor 读取 `/input/case.json`、`/input/task.md` 和实际附件，在 `/app/work` 工作，将可编辑 PPTX、证据映射、备注、版本记录及真实预览交付到 `/app/output`。以实际材料、模板和起始稿为准。先确认听众、时长、语言、固定页数和允许修改的页，再决定工作模式。

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S /skills/weekly-skill/scripts/p03.py run
```

当案例带可执行页计划或编辑清单时直接使用 `run`。原始 PDF、论文等先用 `inspect` 查看材料清单、起始稿实际页号、对象 ID、版式和工具。根据原始材料编写 `/app/work/reviewed-plan.json`，向 `run` 传入 `--plan-file /app/work/reviewed-plan.json`。参数与计划格式见 [README.md](README.md)。

## 从论文、结果段或提纲生成

- 给每页一个独立主张和一个叙事角色，取值为 `problem`、`method`、`result`、`discussion` 或 `conclusion`。按原文选择研究问题、比较设计、主要结果、适用条件和总结。页数固定时合并证据相邻的内容，保留论文结论的边界。为每页保留至多四条上屏要点，把解释、读图顺序、实验条件与过渡放入独立备注。
- 为每页登记 `evidence_id`、实际 `source_id`、精确章节、页码、表格单元格或图号，以及对应原文摘录。按材料记录出处和版本。直接事实用 `observed_fact`，推断用 `inference` 并写依据，无法证实的内容用 `unverified_or_missing`。
- 编写大纲时逐项核对比较对象、样本、精度、符号、单位和限定词。数字按原字符串传入，保留尾随零、正负号、百分号和科学记数法。演讲备注交代如何解释证据及其范围。
- 有真实数据表时，使用 `chart` 或 `table`，参照 CSV/TSV 或附可核对的摘录。只有位图时，使用 `image` 引用原件并保留完整图注、编号与单位。只收到图注时登记缺件，省略绘图区并保留证据边界。
- 有指定模板时选择实际附件和可用版式。针对狭窄版式减少上屏内容，复核模板页脚、字体、形状及图表。按总时长安排备注中的讲解重点。

## 精准编辑与迭代

按 `inspect` 列出的起始稿页号或稳定 `slide_id` 定位，并优先使用对象 `shape_id`。记录每项操作的理由、任务位置与科学证据。提供源材料支持的替换文本来精简、扩写、换受众口径或切换语言。压缩保留比较对象和限定条件，向导师、评审或同行分别调整方法细节、证据与限制。图表更新仍遵循真实数据与原件引用规则。

插入使用真实版式，移动和删除按明确的位置操作。每轮编辑保存起始稿的精确快照，写入 `slide_diff.json` 与 `change_records`。用 `diff` 核对受影响页和来源，通过 `rollback --destination <路径>` 恢复上轮。未经明确授权的页保留其原 XML 和关联部件。对指定正文范围以外的作者字段、母版、主题和版式执行字节核对。

## 分步命令与最终交付

- `inspect` 写入可读取的附件、来源指纹、版式、对象 ID 与工具状态。
- `plan` 保存证据绑定的计划。原文可抽取时会形成初稿，按任务约束审阅后再构建。
- `build` 生成新稿，`edit` 执行局部修改并保存快照，`diff` 展示逐页变化。
- `render` 用实际探测到的 LibreOffice 和 Poppler 导出 PDF、逐页 PNG 并复查。缺工具、失败或无法验证时写入 `render_report` 和 `uncertainty`。
- 根据输入的 `output_contract` 补齐专用字段，必要时通过 `--result-fields` 提供来自实际产物的值。最后一次保存 `result.json` 后运行 `verify`，读取 `verify_report.json` 并修正失败项。保留原 `case_id`、真实 `status`、`sources`、`uncertainty` 和 `change_records`。

Harbor 预算为 64 次模型请求、900 秒、每次响应最多 16384 tokens。一次定位输入和契约，尽早保存诚实的阶段性结果，批量完成页计划和确定性构建，优先修复证据、必填项和受影响页面。静态门禁通过且所需证据和预览齐备时使用 `success`。存在已记录的来源、版式或渲染缺口时使用 `partial`，执行或门禁失败时保留诊断。技术检查与学术判断都需要结合案例要求复核。
