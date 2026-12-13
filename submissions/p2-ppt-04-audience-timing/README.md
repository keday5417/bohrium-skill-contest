# P04 v2 学术汇报受众定制与时长控制

P04 从已有科研材料生成可编辑 PPTX，以及能追溯到原文的逐页主张、讲时、取舍和答辩准备。核心代码支持 Python 3.9+ 和 `python3 -S`。需实际 PPTX 模板时，将它作为输入文件提供。

## 先检索，再生成

```sh
export PYTHONDONTWRITEBYTECODE=1
python3 -S scripts/p04.py inspect --case /tmp/my-case/case.json --output /tmp/my-p04
python3 -S scripts/p04.py locate --case /tmp/my-case/case.json --query "误差" --source paper --limit 8
python3 -S scripts/p04.py run --case /tmp/my-case/case.json --output /tmp/my-p04
```

locate 在标准输出返回 JSON 数组。例如下列 **Illustrative Example** 命中一行。

```json
[{"source_id":"paper","locator":"line 6","quote":"夜间观测的平均绝对误差为0.31°C。"}]
```

复制三项定位信息到候选清单。PDF 结果带物理页号。无清单时从章节、自由段落和关键词提取六个角色，尝试关联同目录图片与小型 CSV/TSV 表格。表格单独登记来源。请核实图片语义、跨页断句与表头单位，尤其是同目录有其他研究的附件时。
自动稿会把 conservative_extraction 写入 run_manifest.json 和 evidence_map.json。角色缺口、读不到原文或未核实的条目进入 uncertainty。
完整的两份可复制 JSON 和 Harbor 流程见 [SKILL.md](SKILL.md)。

## 本地运行

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S scripts/p04.py run \
  --case /tmp/my-case/case.json --task /tmp/my-case/task.md --output /tmp/my-p04 \
  --evidence /tmp/my-case/evidence.json
PYTHONDONTWRITEBYTECODE=1 python3 -S scripts/p04.py verify \
  --case /tmp/my-case/case.json --task /tmp/my-case/task.md --output /tmp/my-p04
PYTHONDONTWRITEBYTECODE=1 python3 -S examples/run_examples.py
```

示例脚本在 /tmp 的独立临时目录创建 **Illustrative Example** 自编材料并自动清理。覆盖中文跨领域基金评审、开题中期答辩、英文同行会议口头报告、组会自动基线、内联模板、缺图和时间无解。使用空 PATH 验证标准库独立生成与校验，另有 19 个独立篡改测试。所有子进程使用当前解释器加 -S。

## 输入

`case.json` 使用平台原始 `case_id`。相对路径以该文件所在目录解释。下面的微型输入展示写法。

```json
{
  "case_id": "illustrative-example",
  "language": "zh-CN",
  "target": {
    "goal": "基金评审",
    "audience": {"label": "跨领域基金评委", "prior_knowledge": "熟悉统计，缺少仪器背景"},
    "duration_seconds": 300,
    "max_slides": 6,
    "min_slide_seconds": 25,
    "max_slide_seconds": 150,
    "backup_slides": 0
  },
  "template": "design.pptx",
  "sources": [{"source_id": "paper", "path": "paper.md", "version": "v1", "publication_type": "preprint"}],
  "evidence_file": "evidence.json",
  "output_contract": {"type": "object", "required": ["case_id", "status", "slides", "sources", "qa_prep"]}
}
```

可用 starting_deck、starter_deck、base_deck 或 input_pptx 指定母版来源。原页会被替换。目标支持组会进度、开题或中期答辩、基金或项目评审、会议口头报告。听众可用字符串或带有 `label`、`prior_knowledge`、`concerns`、`likely_challenges` 的对象。支持 `duration_minutes`，以及独立的 `exact_slide_count`。数值输入优先于任务说明中的自然语言。未找到显式时长或页限时会留下临时预算和不确定性记录。指定备用页会占用总页额，主讲时间为 0 秒。明示每页限时与总时长无解时，输出数学上可安排的时长并记录差额。

`evidence.json` 包含 `title`、`items` 和可选的 `terms`。建议每条证据填写唯一 `evidence_id`、`source_id`、`locator`、`quote`、`role`、`strength`、`claim`。候选顺序还可由 `priority` 调整。支持 `plain_claim`、`detail`、`qa_topics`、`visuals`、`missing_reason`。术语可用 `term`、`definition`、`evidence_id` 绑定。定位用 `lines 4-6`、`p. 3, line 18` 或源材料原有的图表、节标题。脚本核对原句后额外保存观察到的页行坐标。角色和强度支持常用英文别名，重复编号追加序号，未知值的保守映射见 run_manifest.json。定位优先逐字匹配，在声明页行内兼容全半角标点和断行连字符。数值校准支持千分位、百分号、负号及小数尾零。带插图的候选还应引用能核对其口径和数值的原文或表格。

| 项 | 可用值 |
|---|---|
| `role` | `problem`、`insight`、`method`、`evidence`、`limitations`、`conclusion` |
| `strength` | `direct_experiment`、`supporting_analysis`、`bounded_inference`、`unverified_or_missing` |
| `qa_topics` | `assumptions`、`mechanism`、`baselines`、`data`、`limitations` |
| 柱形或折线图 | `kind: chart`，`categories` 和 `series`，每组含 `name`、`values`。可选 `chart_type` 为 `column`、`bar` 或 `line`，以及 `unit` |
| 表格 | `kind: table`、`rows`，首行为列头。保留原表单位与统计口径 |
| 图像 | `kind: image`、`path`，使用本地 PNG 或 JPEG 原图。支持替换图片的原生对象 |
| 公式 | `kind: equation`、`text`，简短 Unicode 公式作为可编辑文字 |

图形还支持 `title`、`caption` 和 `element_id`。生成图表带有可打开的内嵌工作簿。要使用曲线模式或保留公式细节，需要原材料支持。简短的文字等式可编辑，复杂排版公式应在证据阶段另行核对或放入有出处的备用材料。

## 产物与门禁

- `result.json` 保留原始案例标识、执行状态、输入指纹、不确定性、变更、汇报产物及实例契约字段。若个案契约有题型专有字段，可用 `--contract-values` 提供基于成稿查证的键值。脚本校验声明的必填、类型、数组最少条目等条件。
- `audience_brief.json`、`slide_plan.json` 与 `editorial_tradeoffs.json` 记录目标、听众、内容比例、逐页时长，以及每个候选点的保留、压缩、备答或待核查原因。
- `evidence_map.json` 记录由页级主张、图表到实际原句的映射。`qa_prep.json` 和 `speaker_notes.md` 可在彩排中使用。演讲备注也写进 PPTX。
- `build_report.json` 记录母版、版式、主题和元素。输入为模板时，会保留其设计部件和连接关系，清除模板原有示范页。
- `render_report.json` 记录实际用到的导出方式、字体、页数、辅助工具和检查。可用 LibreOffice 时优先使用它。标准库 PDF 后端直接读取实际 PPTX，使用已有字体渲染常用文本、表格、图表和图片。自动模式依次选择 LibreOffice + pdftoppm、标准库 PDF + pdftoppm、标准库 PDF + 标准库 PNG。--renderer stdlib 指定标准库 PDF，--renderer native 要求办公软件导出。检查引擎说明 engine_notes 以及 PDF、PNG 和原稿的页数、魔数、SHA256、画布和文字边界。预览位于 presentation.pdf 与 previews/slide-001.png 等。
- `verify_report.json` 记录门禁。退出 1 时查看具体错误，更新相关步骤并重新运行。校验完再改 `result.json` 会使发布与校验脱节。

## 依赖与边界

纯 Python 3.9+ 标准库。可选的 LibreOffice 和 Poppler 由运行环境提供。PNG 扫描线、TrueType 轮廓与图像解码算法适配自同仓库 P03 的 raster.py，独立运行，无跨目录导入。预览从实际 PPTX 读取形状、母版、配色、原生图表缓存、表格与图片。使用本机可读的 TrueType 字体，中文可用 Arial Unicode 或文泉驿等。字体缺字、复杂特效和无法完整绘制的对象会记录限制。无对应中文字形的系统须补充字体后再复核。

文本或 Markdown 直接读取。PDF 优先用 pdftotext，缺失时尝试普通页面流、FlateDecode、Tj/TJ 及部分 ToUnicode 映射。加密、扫描、复杂对象流和字形编码可能无法解析，需要真实 OCR 或人工校对的材料。数学符号、图文语义、结论强度与证据是否相称仍需逐页复核。
