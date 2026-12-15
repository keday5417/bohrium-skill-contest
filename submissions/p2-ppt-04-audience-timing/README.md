# P04 学术汇报内容组织

P04 从已有科研材料生成可编辑 PPTX，以及能追溯到原文的逐页主张、讲时、取舍和答辩准备。核心代码支持 Python 3.9+ 和 `python3 -S`。需实际 PPTX 模板时，将它作为输入文件提供。

## 本地运行

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S scripts/p04.py run \
  --case /tmp/my-case/case.json --task /tmp/my-case/task.md --output /tmp/my-p04 \
  --evidence /tmp/my-case/evidence.json
PYTHONDONTWRITEBYTECODE=1 python3 -S scripts/p04.py verify \
  --case /tmp/my-case/case.json --task /tmp/my-case/task.md --output /tmp/my-p04
PYTHONDONTWRITEBYTECODE=1 python3 -S examples/run_examples.py
```

示例脚本使用独立的 `/tmp/p04-example-*` 临时目录，正常及异常退出时自动清理。子进程用 `-S` 运行。五套 v1 示例覆盖听众差异、缺图与时长无解，另有五个独立反例。v3 增加从 [SKILL.md](SKILL.md) 直接读取两个 JSON 示例的会议口头报告，覆盖无外部工具、定位、数字、图像像素和预览篡改。

**示意输出（Illustrative Example）**  跨领域评审用 6 页讲满 300 秒，同行答辩用 8 页讲满 900 秒并留 2 页备答。限制为 4 页且每页至多 70 秒时，记录可讲 280 秒、缺口 20 秒及 `partial`。

## 查找证据

```sh
python3 -S scripts/p04.py locate --case /tmp/my-case/case.json --query "对照" --source paper --limit 8
```

标准输出为按来源和行号排序的 JSON 数组。每条命中给出 `source_id`、`locator` 和原文行 `quote`。省略来源可搜全部正文。搜索忽略大小写，兼容全半角及空白差异，不创建输出目录。证据校验优先逐字匹配，失败后在同一定位窗口用 NFKC 与空白归一化重试。跨页歧义须指定页码。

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

目标支持组会进度、开题或中期答辩、基金或项目评审、会议口头报告。听众可用字符串或带有 `label`、`prior_knowledge`、`concerns`、`likely_challenges` 的对象。支持 `duration_minutes`，以及独立的 `exact_slide_count`。数值输入优先于任务说明中的自然语言。未找到显式时长或页限时会留下临时预算和不确定性记录。指定备用页会占用总页额，主讲时间为 0 秒。明示每页限时与总时长无解时，输出数学上可安排的时长并记录差额。

`evidence.json` 包含 `title`、`items` 和可选的 `terms`。每条证据填写唯一 `evidence_id`、`source_id`、`locator`、`quote`、`role`、`strength`、`claim`。候选顺序还可由 `priority` 调整。支持 `plain_claim`、`detail`、`qa_topics`、`visuals`、`missing_reason`。术语可用 `term`、`definition`、`evidence_id` 绑定。定位用 `lines 4-6`、`p. 3, line 18` 或源材料原有的图表、节标题。脚本核对原句后额外保存观察到的页行坐标。带插图的候选还应引用能核对其口径和数值的原文或表格。

| 项 | 可用值 |
|---|---|
| `role` | `problem`、`insight`、`method`、`evidence`、`limitations`、`conclusion` |
| `strength` | `direct_experiment`、`supporting_analysis`、`bounded_inference`、`unverified_or_missing` |
| `qa_topics` | `assumptions`、`mechanism`、`baselines`、`data`、`limitations` |
| 柱形或折线图 | `kind: chart`，`categories` 和 `series`，每组含 `name`、`values`。可选 `chart_type` 为 `column`、`bar` 或 `line`，以及 `unit` |
| 表格 | `kind: table`、`rows`，首行为列头。保留原表单位与统计口径 |
| 图像 | `kind: image`、`path`，使用本地 PNG 或 JPEG 原图。支持替换图片的原生对象 |
| 公式 | `kind: equation`、`text`，简短 Unicode 公式作为可编辑文字 |

常见角色别名包括 `background → problem`、`approach → method`、`results → evidence`。强度别名包括 `direct → direct_experiment`、`analysis → supporting_analysis`、`tentative → bounded_inference`。重复证据编号自动追加 `-2` 等后缀，原编号仍指向首次出现的记录。数字比较保留正负号和百分号，兼容千分位及小数尾零，跳过 GPT-4、F1 等标识。版本、精度与统计含义仍要对照原文核实。

图形还支持 `title`、`caption` 和 `element_id`。生成图表带有可打开的内嵌工作簿。要使用曲线模式或保留公式细节，需要原材料支持。简短的文字等式可编辑，复杂排版公式应在证据阶段另行核对或放入有出处的备用材料。

## 产物与门禁

- `result.json` 保留原始案例标识、执行状态、输入指纹、不确定性、变更、汇报产物及实例契约字段。若个案契约有题型专有字段，可用 `--contract-values` 提供基于成稿查证的键值。脚本校验声明的必填、类型、数组最少条目等条件。
- `audience_brief.json`、`slide_plan.json` 与 `editorial_tradeoffs.json` 记录目标、听众、内容比例、逐页时长，以及每个候选点的保留、压缩、备答或待核查原因。
- `evidence_map.json` 记录由页级主张、图表到实际原句的映射。`qa_prep.json` 和 `speaker_notes.md` 可在彩排中使用。演讲备注也写进 PPTX。
- `build_report.json` 记录母版、版式、主题和元素。输入为模板时，会保留其设计部件和连接关系，清除模板原有示范页。
- `render_report.json` 记录实际用到的导出方式、字体、页数、辅助工具和检查。可用 LibreOffice 时优先使用它。标准库 PDF 后端直接读取实际 PPTX，使用已有字体渲染常用文本、表格、图表和图片。默认依次尝试 LibreOffice + pdftoppm、标准库 PDF + pdftoppm、标准库 PDF + 标准库 PNG。后两种路径共用 PPTX 母版、版式、主题和正文绘制逻辑。无 LibreOffice 时可用 `--renderer stdlib` 显式选择参考预览，`--renderer native` 用于要求原生导出的环境。
- `verify_report.json` 记录门禁。退出 1 时查看具体错误，更新相关步骤并重新运行。校验完再改 `result.json` 会使发布与校验脱节。

`engine` 和 `png_engine` 分别记录 PDF 和逐页预览后端。完整渲染需要 PDF 页数和非空白 PNG 数量与 PPTX 一致。校验时重新读取文件并比对 SHA-256。工具回退说明见 `engine_notes`，缺图、缺字或文字越界等实际问题见 `uncertainty`。标准库光栅器改编自同仓库 P03 的 raster.py，已随本目录提供。中文需要系统安装可读的 TrueType 字形，如文泉驿正黑或 Arial Unicode。无可用中文字形时报告缺字。渐变和部分形状会简化，不能保证与 Office 像素一致。

文本或 Markdown 可直接读取。PDF 的文本提取使用环境可选的 `pdftotext`，缺少工具或抽取失败时尝试标准库读取普通页面对象的 FlateDecode 文本流、Tj/TJ 以及简单的 ToUnicode 映射。加密、对象流和复杂字体编码可能无法解析。扫描稿需要从实际页面获取 OCR 或人工核过的材料。没有经复核的候选证据时可抽取章节里的短原句，产出带不确定性的保守稿。复杂母版特效、任意公式以及精确字体度量仍须用实际 Office 渲染与人工复核。机械门禁可核对来源和数值、限定措辞、版面及预算，科研含义与推导仍需逐页复核。
