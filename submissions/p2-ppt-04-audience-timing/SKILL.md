---
name: academic-audience-timing-presentation
description: 按汇报目标、听众先验、时长与总页数预算，把已有研究材料组织成可编辑学术幻灯片，保留单页主张、证据出处、讲时、演讲备注、问答备用页和实际渲染预览。适用于组会、开题中期答辩、项目评审和会议口头报告。
---

# 学术汇报内容组织

用实际输入文件确定科学内容。听众和汇报目标决定材料上台的顺序、粒度与时间。每页用一个可讲的句子表达主张，数字、范围、对照和局限回到原材料核实。

## Harbor 一条命令

在 `/app/work` 执行。用 `--evidence` 提供经核对的页级候选证据。输入已有候选证据时省略该参数。

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S /skills/weekly-skill/scripts/p04.py run \
  --case /input/case.json --task /input/task.md --output /app/output \
  --evidence /app/work/evidence.json
```

先读 `/input/task.md`、`/input/case.json` 和实际论文、图表及模板。核对原始 `case_id`、`output_contract`、目标、听众、时长及总页数。按 `64 req / 900s`、每次 16384 tokens 的预算工作。优先执行 `inspect`、`profile` 并保存初步结果，尽早交付可追溯的阶段性稿，再补证据、讲稿和导出复核。保留时间做最后一次门禁。

## 整理候选证据

1. 从原始材料核对一个研究问题、一个切入点、一项核心方法、最有解释力的结果、作用范围及决定性的限制。每个候选点写明 `source_id`、材料内定位、可对照的短原句 `quote`、单句 `claim` 与 `strength`。PDF 用实际页码，文本用实际行号，图表要保留原编号及统计口径。
2. 用 `plain_claim` 给跨领域听众保留限定条件、样本和数字，减少技术术语。用有出处的 `terms` 解释首次使用的术语。用 `detail` 给需要展开的方法或证据加一句说明。答辩与同行报告优先使用有来源的原生图表、关键对照和可核查的机制细节。
3. 选择 `direct_experiment`、`supporting_analysis`、`bounded_inference` 或 `unverified_or_missing`。推论必须保留条件。缺原图、缺统计或源文冲突时写明 `missing_reason`。图表只用核对过的原值，指定 `assumptions`、`mechanism`、`baselines`、`data`、`limitations` 中适用的问答主题。
4. 核对“问题 → 洞察 → 方法 → 证据 → 边界 → 结论”的叙事走向。合页时将次要观点改成主张的背景或边界。保留正文、压缩删减、移入 Q&A 与待核查项都记录出处。备用页计入总页数，主讲秒数独立分配。
5. 对照预览与真实 PPTX，复核版式、术语、单位、字号、图表引用、过渡和问答索引。原生渲染器可用时优先实际导出。标准库预览后端直接读取 PPTX 的支持元素，详细记录效果保真边界。若正式契约要求本来未生成的字段，依据真实产物补齐，可用 `--contract-values` 提供已核验的实例字段。

## 分步重跑

每一步使用同一 `--case`、`--task`、`--output`。有已核实证据时向 `plan` 传入 `--evidence`，后续步骤会读取记录的路径。亦可用 `--template` 指定输入模板。

| 命令 | 产物 |
|---|---|
| `scripts/p04.py inspect` | 原始文件指纹、文本片段、模板关系与可用渲染器 |
| `scripts/p04.py profile` | 听众先验、关切、表达深度和时长页数策略 |
| `scripts/p04.py plan` | 逐页主张和时间、证据映射、取舍、问答与讲稿 |
| `scripts/p04.py build` | 继承实际模板的可编辑 PPTX、演讲备注及构建记录 |
| `scripts/p04.py render` | 从实际 PPTX 导出 PDF、环境支持时输出 PNG 以及渲染记录 |
| `scripts/p04.py verify` | 校验保存后的结果、契约、出处、计时、Q&A、溢出、模板关系和预览 |

最后一次保存 `/app/output/result.json` 后必须执行 `verify`。退出码 1 表示硬门禁失败，修正受影响的步骤后重新保存和验证。任何未满足的契约必填项或最小条数都禁止标记 `success`。在可验证的部分继续产出，并通过 `status`、`sources`、`uncertainty` 和 `change_records` 保留缺口与版本记录。标为 `partial` 的产物仍可通过只针对已交付部分的门禁。完整输入字段、示例及适用边界见 [README.md](README.md)。
