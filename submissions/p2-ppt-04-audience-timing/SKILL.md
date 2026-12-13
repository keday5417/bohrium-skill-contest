---
name: academic-audience-timing-presentation
description: "按听众和目标定制学术汇报，严格分配讲时与总页数，每页一个核心结论。生成继承母版的可编辑 PPTX、逐页证据、讲稿和 Q&A 备答映射，支持纯标准库 PDF 与 PNG 渲染及全量门禁校验。"
---

# 让同一份研究适合不同听众

用于组会、开题中期答辩、跨领域评审和会议口头报告。
先确定听众离场时要做的判断，再选择支撑判断的最少证据。
输入须是已有论文、研究记录、表格、图片或可核实的提纲。科研绘图、实验与论文写作另行处理。
使用 Python 3.9+ 标准库，无须安装包。所有相对材料路径以案例文件所在目录为准。
本地调用把输入和输出换成各自的临时路径。保留输入原件。

## Harbor 预算与基线先行

最多 64 req / 900s / 每次 16,384 tokens，包含推理。下表是建议上限，留出重跑时间。

| 阶段 | 累计秒数 | 本阶段请求 | 必须留下的结果 |
|---|---:|---:|---|
| 1 清点 | 90 | 6 | 输入指纹、限制与可用版式 |
| 2 定位与基线 | 300 | 16 | 可打开的初稿和第一份结果 |
| 3 审阅与精修 | 760 | 32 | 修订稿与预览 |
| 4 最终复核 | 900 | 10 | 成稿及门禁记录 |

### 1 读原件并清点

```sh
cd /app/work
export PYTHONDONTWRITEBYTECODE=1
P=/skills/weekly-skill/scripts/p04.py
cat /input/task.md /input/case.json
python3 -S "$P" inspect
```

核对原始 case_id、完整 output_contract、固定页数或上限、语言和主讲秒数。
从 /app/output/input_inventory.json 查看 source_id、材料版本、文本摘录、模板关系与工具。
摘录有长度限制。打开全文、附录、原图与表格，核实版本冲突和取值单位。
模板优先用案例指定文件。可用 --template /input/design.pptx 消除多模板歧义。
starting_deck、starter_deck、base_deck、input_pptx 可作为设计来源。会替换示例页，不能用于保留原页的局部编辑。

### 2 定位六个角色并保存基线

```sh
python3 -S "$P" locate --query "结果" --limit 8
python3 -S "$P" locate --source paper --query "baseline"
python3 -S "$P" run
```

查询词与来源编号换成实际材料中的词和 ID。返回 JSON 数组，逐条复制 source_id、locator、quote。
依次检索问题、假设、方法、结果、限制和结论。PDF 可用 p. 2, lines 14-16，文本用 line 18。
若证据已整理，可跳过无参数 run，直接运行下一条。预算紧张时优先保存自动基线。
未传清单时优先使用案例内清单，否则抽取原句并记录 conservative_extraction。
检查自动发现的同目录图表是否确实属于本研究，再决定是否保留。
在 /app/work/evidence.json 写入已核实的候选点，按下面的示例组织。

```sh
python3 -S "$P" run --evidence /app/work/evidence.json
```

### 3 逐页审阅并修订

先把可用基线复制到工作区，下一次 run 会刷新输出目录。
打开 presentation.pptx、presentation.pdf 和每张 previews/slide-*.png。
逐页对照 slide_plan.json、evidence_map.json 与原文，检查结论、统计口径、单位和限定词。
检查标题是否断词、图注是否挡住图、表头是否清楚、中文是否缺字、备用页是否醒目。
对照 audience_brief.json 与 editorial_tradeoffs.json，确认被压缩或移到问答的证据仍可查。
按 speaker_notes.md 试讲，核对首尾时间、转场和答问索引。必要时缩短 claim，补 detail 或 plain_claim。
检查 render_report.json、verify_report.json 和 result.json 的状态、错误与不确定性。
批量修改工作区证据清单并重跑 run，避免只改一份输出导致稿件和证据不同步。

### 4 最后核验

```sh
python3 -S "$P" verify
```

必须检查退出码为 0。退出 1 时按 verify_report.json 定位，修正对应输入或计划后重新生成并校验。
通过后再读 result.json 的 status。通过校验的 partial 仍有已披露的限制。
实际产物留在 /app/output。保留 sources、uncertainty、change_records，禁止虚构平台评分或软件状态。

## 可复制的 evidence.json

以下为 Illustrative Example。六个 quote 按顺序各占 paper.txt 一行，source_id 为 paper。
另需同目录 probe.png。真实任务替换全部原句、定位、图像、数值和结论。
示例使用同行听众以展示可编辑公式。跨领域版本会优先保留主对照。

```json
{
  "title":"Probe drift | Illustrative Example",
  "items":[
    {"evidence_id":"p","role":"problem","source_id":"paper","locator":"line 1",
     "quote":"Drift biases the evening probe readings.","claim":"Evening measurements are sensitive to drift.",
     "plain_claim":"The sensor reading shifts over time.","detail":"Check the evening observations first.",
     "strength":"supporting_analysis","priority":90,"qa_topics":["data"]},
    {"evidence_id":"i","role":"insight","source_id":"paper","locator":"line 2",
     "quote":"A paired reference may isolate drift.","claim":"A paired reference may help isolate drift.",
     "strength":"bounded_inference","qa_topics":["assumptions"]},
    {"evidence_id":"m","role":"method","source_id":"paper","locator":"line 3",
     "quote":"The probe and reference are paired by time, with error E = P − R.",
     "claim":"Pair readings by time before computing error.","strength":"supporting_analysis","qa_topics":["mechanism"],
     "visuals":[{"kind":"image","path":"probe.png","title":"Paired probes"},{"kind":"equation","text":"E = P − R"}]},
    {"evidence_id":"r","role":"evidence","source_id":"paper","locator":"line 4",
     "quote":"Mean error in mV was 4 for A and 2 for B on paired trials.",
     "claim":"On paired trials mean error was 4 mV for A and 2 mV for B.",
     "strength":"direct_experiment","priority":100,"qa_topics":["baselines","data"],
     "visuals":[{"kind":"chart","chart_type":"column","title":"Mean error","unit":"mV",
                 "categories":["A","B"],"series":[{"name":"Mean error","values":[4,2]}]},
                {"kind":"table","rows":[["Probe","Mean error (mV)"],["A",4],["B",2]]}]},
    {"evidence_id":"l","role":"limitations","source_id":"paper","locator":"line 5",
     "quote":"Only evening trials were recorded.","claim":"The observations cover evenings only.",
     "strength":"supporting_analysis","qa_topics":["limitations"]},
    {"evidence_id":"c","role":"conclusion","source_id":"paper","locator":"line 6",
     "quote":"Daytime replication is needed.","claim":"Daytime replication remains an open test.",
     "strength":"bounded_inference"}
  ],
  "terms":[{"term":"Drift","definition":"a shift in readings over time","evidence_id":"p"}]
}
```

每个候选点仅承担一个角色。多条同角色用 priority 排序，保留独立证据编号。
role 支持 background、hypothesis、approach、results、risk、takeaway 等别名。
strength 支持 direct、analysis、tentative、missing。未知项与重复编号见 run_manifest.json。
图片路径限输入目录内。柱状图用 column，条形图用 bar，折线用 line，序列长度等于类别数。
数字表首行为表头，列数一致。公式只用可核实的 Unicode 文本，复杂公式另附原图。

## 契约补充与 CLI 速查

当案例额外要求一个名为 rehearsal_file 的字段，且文件已实际生成时，将以下对象保存为 /app/work/values.json。

```json
{"rehearsal_file":"speaker_notes.md"}
```

```sh
python3 -S "$P" run --evidence /app/work/evidence.json --contract-values /app/work/values.json
python3 -S "$P" verify
```

只提供契约要求且已核验的实例值。不要覆盖通用状态或改写输入 ID。
本地显式传 --case /tmp/study/case.json --task /tmp/study/task.md --output /tmp/talk。
分步命令共用相同输出路径，verify 会重读 run_manifest.json 中的输入。

| 子命令 | 用途 |
|---|---|
| inspect | 检查输入、契约与模板，开始新的阶段记录 |
| locate | --query 必填，--source 可选，--limit 默认 8 |
| profile | 核实目标、先验、术语密度和时间权重 |
| plan | 生成页序、时间轴、取舍、问答与讲稿 |
| build | 写入母版关系、原生对象、备注与构建记录 |
| render | --renderer auto 逐页导出，--render-timeout 控制办公软件超时 |
| run | 连续执行并分阶段保存 result.json |
| verify | 重读来源、成稿与预览，检查契约及文件指纹 |

## 四种场景与三类听众

背景比例指问题与洞察的时间目标。导师组约 20%，同行约 17%，跨领域约 36%，按先验与页限调整。
表中三列分别给出方法深度、术语和图表的编辑建议。最终以实际主讲秒数复核。

| 场景 | 导师组 | 同行专家 | 跨领域听众 | 结论重心 |
|---|---|---|---|---|
| 组会进度 | 展开步骤，保留实验术语与进度表 | 讲复现条件与失败对照 | 解释指标，用流程图讲瓶颈 | 完成范围、风险与下一步 |
| 开题中期答辩 | 展开假设和路线，展示阶段证据 | 深入机制、公式与消融 | 首次释义，图示创新与既有方案差别 | 创新点与验证边界 |
| 基金评审 | 说明实施依赖与资源表 | 保留关键方法和公平对照 | 用常用词讲收益，展示主对照与范围 | 决策依据和证据风险 |
| 顶会口头报告 | 提炼技术变化与关键结果图 | 高密度讲机制、指标、基线 | 限定术语，优先直观对照图 | 新颖性与统计稳健性 |

## 科学与格式门禁

1. 主线单调覆盖 problem → insight → method → evidence → limitations → conclusion。页少时合并相邻节拍。
2. 每页一个 single_claim。每项科学数字、图表值和术语释义回到同一来源的 quote，保留分母、单位和原始精度。
3. direct_experiment 限直接实测，supporting_analysis 限材料分析。原句命中仍须核实研究设计。
4. bounded_inference 写明条件或可能性。unverified_or_missing 只写缺口与 missing_reason，禁止断言改善。
5. 演讲稿提供解读、转场与答问提示，禁止复读页面正文。每页备注必须含实际讲时及关联 qa_id。
6. Q&A 覆盖 assumptions、mechanism、baselines、data、limitations，正反向页码与证据一致。
7. [Backup] 页计入总页数，主讲为 0s。总秒数、单页上下限与精确页数必须同时复核。
8. 禁用由 unit 与 id 以下划线连接的保留键。输入与输出均用 UTF-8，禁止替换字符和私用区乱码。

## 渲染边界

auto 优先 LibreOffice 加 pdftoppm，其次标准库 PDF 加 pdftoppm，最后标准库 PDF 加标准库 PNG。
engine_notes 说明引擎差异。缺字、溢出、缺图、复杂效果或证据缺口必须披露。
扫描 PDF、复杂编码、非标准母版和精细字形需人工复核。不可从文件名推断科学内容。
门禁核对工件与证据关联，研究含义、比较公平性和口头表达仍需逐页判断。
