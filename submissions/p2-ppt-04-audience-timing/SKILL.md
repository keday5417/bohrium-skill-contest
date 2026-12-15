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

使用 Python 3.9+ 标准库。先读任务、原始 case、实际论文、数据和模板。保留原始 `case_id` 与全部 `output_contract` 字段。领域标签不能替代材料。
适用于把已有研究组织成可讲页面。论文精读、科研制图、OCR 和补做实验另行处理。

## 预算与操作顺序
按 **64 req / 900s / 16,384 tokens** 工作，最后一项为每次响应上限，含推理。
避免逐页调用模型。把同一来源的主张、数字、图号和追问放在一起核对。

1. 先 `inspect` 看清文件和约束，配合 `locate` 抽取原句。也可直接 `run` 保存基线。
2. 一次整理完整 evidence.json，运行顶部的 `run --evidence`，同步更新计划和成稿。
3. 检视预览、取舍与问答。按需缩短原句、替换证据或调整优先级，再完整运行。
4. 留时间核验最终文件。执行末尾的 `verify` 并检查退出码和结果状态。

以下命令在同一 shell 执行。已有成稿时把 inspect 输出放到单独的工作目录。

```sh
export PYTHONDONTWRITEBYTECODE=1
P=/skills/weekly-skill/scripts/p04.py
python3 -S "$P" inspect --case /input/case.json --task /input/task.md --output /app/work/check
python3 -S "$P" locate --case /input/case.json --query "对照" --source paper --limit 8
```

从 `input_inventory.json` 查可用的来源 ID、模板、文本摘录和工具。
`locate` 只向标准输出写 JSON 数组，每项含 `source_id`、`locator`、`quote`。
省略 `--source` 搜索全部正文材料。换成原文关键词，默认最多返回 8 行。
无匹配返回空数组。扫描页、乱码或编号有歧义时回看原件，不能靠关键词推断结论。
若暂时没有人工整理的证据，去掉顶部命令的 `--evidence` 先跑一遍。
保守抽取可能留下待核查项，需用真实引文补全。

## 确定报告目标、听众和页数
| 场景 | 主讲重点 | 优先备答 |
|---|---|---|
| 组会进度 | 已完成的步骤、阻碍、下一次判定标准 | 数据缺口和下一步验证 |
| 开题或中期答辩 | 创新点、方法假设、检验设计与适用边界 | 假设与局限 |
| 基金或项目评审 | 谁受益、改善幅度与证据风险 | 对照公平性及外推 |
| 会议口头 | 一个新发现、一个关键比较、结论的条件 | 基线和统计口径 |

- 跨领域评委先解释问题和术语，用 `plain_claim` 保留对象、范围与幅度，突出主对照。
- 领域同行少讲通识，给出关键机制、可比条件与统计口径，必要时保留公式。
- 导师和课题组按进度展开方法，说明失败条件、当前风险和还需采集的证据。
- 有明确先验时核对 `audience_brief.json` 中的背景份额、术语密度与技术深度。

按问题 → 洞察 → 方法 → 证据 → 局限 → 结论组织。每页只讲一个主张。
先核对 `duration_seconds`、`max_slides`、`exact_slide_count` 和单页秒数上下限。
备用页计入总页数，主讲为 0 秒。合页时把次要观点放在主张下作为背景或边界。
固定页数较多时补充有独立出处的方法、结果或限制。不要复制标题凑页。
时长无解时保留实际可分配秒数和差额，查看 `unscheduled_seconds`。

## evidence.json 示例（Illustrative Example）

下面为虚构测量记录。示例用 paper 的正文第 1 至 6 行分别存放六条 quote。
示例图 pair.png 与 case.json 同目录。实际运行先替换材料、引文和路径。
没有对应图形时删除该视觉项，任务明确要求的缺图须记录缺口。

```json
{
  "title": "探头校准（Illustrative Example）",
  "terms": [{"term":"残差","definition":"读数与参考值之差","evidence_id":"m"}],
  "items": [
    {
      "evidence_id":"p","role":"problem","source_id":"paper","locator":"line 1",
      "quote":"夜间探头读数出现偏移，影响水温判断。",
      "claim":"夜间读数偏移影响水温判断","plain_claim":"夜间探头可能报错水温",
      "detail":"先核对读数偏移发生的时段。","strength":"supporting_analysis","priority":80
    },
    {
      "evidence_id":"i","role":"insight","source_id":"paper","locator":"line 2",
      "quote":"配对示意图中，两支探头须同步记录。",
      "claim":"探头配对以同步记录为前提","strength":"supporting_analysis",
      "qa_topics":["assumptions"],
      "visuals":[{"kind":"image","title":"配对示意图","path":"pair.png"}]
    },
    {
      "evidence_id":"m","role":"method","source_id":"paper","locator":"line 3",
      "quote":"残差是读数与参考值之差，记为 d = x − r。",
      "claim":"用残差衡量读数偏移","strength":"supporting_analysis","qa_topics":["mechanism"],
      "visuals":[{"kind":"equation","text":"d = x − r","title":"读数 x 与参考值 r"}]
    },
    {
      "evidence_id":"e","role":"evidence","source_id":"paper","locator":"line 4",
      "quote":"同一批夜间窗口的平均绝对误差，原始为0.48°C，校准后为0.31°C。",
      "claim":"同批夜间窗口的平均绝对误差从0.48°C降至0.31°C",
      "strength":"direct_experiment","priority":100,"qa_topics":["baselines","data"],
      "visuals":[{"kind":"chart","title":"平均绝对误差","unit":"°C","categories":["原始","校准"],
                  "series":[{"name":"平均绝对误差","values":[0.48,0.31]}]}]
    },
    {
      "evidence_id":"l","role":"limitations","source_id":"paper","locator":"line 5",
      "quote":"仅覆盖夜间12窗，白天未测。",
      "claim":"验证只覆盖夜间12窗","strength":"supporting_analysis","qa_topics":["limitations"],
      "visuals":[{"kind":"table","title":"验证范围","rows":[["时段","窗口数"],["夜间",12],["白天","未测"]]}]
    },
    {
      "evidence_id":"c","role":"conclusion","source_id":"paper","locator":"line 6",
      "quote":"当前夜间结果提示可继续开展白天验证。",
      "claim":"现有夜间结果支持继续验证白天表现","strength":"bounded_inference"
    }
  ]
}
```

## 核对引文与数字
- 定位用 `line 8`、`lines 8-10` 或 PDF 的 `p. 3, line 8`。引用图表保留原编号。
- `quote` 用连续原句，先精确核对，再在指定范围做 NFKC 与空白归一化。
- 核对数字的符号、单位、分母、对照方向、时间范围、精度和统计量。
- 主张、通俗表述、细节、表格和图表均须有原文依据。不得暗算百分比或互换百分点。
- 标识符不充当实验数值。仍需人工核对版本名、术语、图号和公式符号。
- 直接实验用 `direct_experiment`。辅助分析用 `supporting_analysis`，避免因果措辞。
- 条件性推论用 `bounded_inference` 并写明范围。缺证用 `unverified_or_missing` 和 `missing_reason`。
- `priority` 用整数，同角色优先放关键比较。图片用输入目录内原件，核查实际分辨率。
- 使用唯一证据 ID。术语指向包含定义的证据。正文放不下的比较应保留在备答中。

## 五类 Q&A 的回答边界

每题先给与主张一致的回答，再指向主讲页、可选备用页和原文定位。

1. `assumptions` 说明成立条件，待检验前提不能当作已验证事实。
2. `mechanism` 区分方法描述、消融与独立机制检验，不能用相关性证明因果。
3. `baselines` 核查数据、预算与比较条件，不跨口径宣称领先。
4. `data` 说清样本、分母、指标和单位，不补造显著性、误差条或重复次数。
5. `limitations` 指明未覆盖范围和缺失检验，不把后续计划写成已取得的成果。

## 个案契约与分步重跑

对照原始契约逐项核实类型、必填字段和数组最少条数。
若契约另需 `rehearsal_notes_path` 且讲稿已经生成，可保存下例为 /app/work/extra.json。

```json
{"rehearsal_notes_path":"speaker_notes.md"}
```

在顶部 run 命令追加 `--contract-values /app/work/extra.json`。只提供已核实的实例字段。
不要覆盖公共状态、案例标识或来源。更换模板时用 `--template` 指向实际文件。
需要单步排查时沿用相同 case、task 和 output。后续步骤读取 run_manifest.json。

| 步骤 | 核对文件 |
|---|---|
| profile | audience_brief.json 中的先验、关切与时间约束 |
| plan | slide_plan.json、evidence_map.json、editorial_tradeoffs.json |
| build | presentation.pptx 中的可编辑对象和备注，build_report.json 中的模板关系 |
| render | presentation.pdf、previews/slide-001.png 等逐页预览和 render_report.json |
| verify | verify_report.json 中的错误列表 |

## 最终检查

检查正文、讲稿 speaker_notes.md 和 qa_prep.json 中的同一指标是否一致。核对母版、图形、字号、中文、换行和引用。检查主讲时长与过渡，彩排一次。
默认优先 Office 和 Poppler，工具缺失时使用标准库读取成稿绘制预览。
查看 engine_notes 的字体替换与效果限制。复杂母版和公式须回看实际演示文件。

```sh
python3 -S /skills/weekly-skill/scripts/p04.py verify \
  --case /input/case.json --task /input/task.md --output /app/output
```

最终保存 result.json 后以 verify 退出码 0 为门禁。退出 1 时按错误修复并重跑。通过门禁仍应检查 status。证据缺失、时长无解或导出不全须如实保留 partial 和 uncertainty。
核对 sources、change_records 及产物路径，禁止手改状态掩盖缺口。更多说明见 [README.md](README.md)。
