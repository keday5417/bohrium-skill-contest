---
name: academic-ppt-template-adapt
description: >-
  把论文、图表和研究材料排入指定学术 PPTX 模板，或将已有学术演示从封面到末页迁入目标模板。交付原生可编辑演示、逐页证据和演讲备注，并对成稿生成真实 PDF 和 PNG 预览。
---

# 学术 PPT 模板与格式适配

用于按指定模板组织学术汇报、批量迁移起始演示或核查模板继承和可读性。
页数、语言、听众、时长、交付格式以实际案例为准。

## Harbor 一步入口

在 `/app/work` 调用。默认读取 `/input/case.json`、`/input/task.md` 和实际附件，向 `/app/output` 保存交付物。

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S /skills/weekly-skill/scripts/p02.py run
```

`run` 先保存阶段性结果，再生成 PPTX、实际预览并核验。脚本使用 Python 3.9+ 标准库。
无 `--plan` 时按材料实读结果抽取主线。待核查的科学表述、语言或图表缺口进入 `uncertainty`。
有起始稿时，原页顺序、页内文字与备注优先。只需调整指定页时，可用迁移计划按原页加注，仍需核验全册。
本地指定 `--input-dir`、`--work-dir`、`--output-dir`，测试输入副本和产物均放在 `/tmp` 下。
模板或起始稿有多个候选时，用 `--template` 或 `--starting` 指定输入目录内的文件。支持 PPTX 和 POTX 模板。

## 分步入口

`inspect → locate → map-template → adapt → render → verify`。所有阶段使用同一输入、工作和输出目录。

| 命令 | 实际产物 |
| --- | --- |
| `inspect` | `inspection.json`、`source_text.json`，含源文件哈希、正文位置和目标设计摘要 |
| `locate --query "<关键词>" --limit 6` | 标准输出返回原文定位和片段，可用 `--source` 限定来源 |
| `map-template` | `template_mapping.json`，列出候选版式、母版、主题与占位符 |
| `adapt` | 可编辑 PPTX 和阶段性 `result.json` |
| `render` | 本次 PPTX 导出的 PDF、逐页 PNG、后端及检查记录 |
| `verify` | `verify_report.json`，以保存的结果、实际附件和实际产物为准 |

检查初稿后用 `--plan /app/work/plan.json` 运行 `run`，或从 `map-template` 逐步执行。
若契约要求预览，`adapt` 可先保存 PPTX，再由 `render` 填补尚未生成的导出字段。
Harbor 预算为 **64 次模型请求 / 900 秒 / 每次响应 16384 tokens**。
按四阶段安排 DeepSeek 调用，给最终导出及复核留出时间。

1. 先读任务和契约。运行 `inspect` 核实附件，或直接 `run` 保存可复核初稿。
2. 集中列出关键数字、实验条件和图表号，批量调用下方命令，每次查一个短语。
3. 合并证据、讲稿、时长和版式修订，单轮写入计划，使用 `--plan /app/work/plan.json`。
4. 执行下方的 `run` 和 `verify`，确认退出码均为 0。再查结果状态和未决项，部分交付也可能通过静态检查。

```sh
python3 -S /skills/weekly-skill/scripts/p02.py locate --query "<关键词>" --limit 6
python3 -S /skills/weekly-skill/scripts/p02.py run --plan /app/work/plan.json
python3 -S /skills/weekly-skill/scripts/p02.py verify --plan /app/work/plan.json
```

`locate` 只打印 JSON，不改动已有结果。默认最多返回 8 个命中，按精确、忽略大小写、规范化的顺序排列。
从 `hits` 取 `source_id`、`locator` 和 `excerpt` 填回证据，另写证据 ID 与核实后的状态。
位置按物理页、段落或行从 1 编号。搜索只给出原文窗口，需回看上下文确认主张。
无命中时查 `inspection.json` 的抽取诊断，改查短语或直接核读原页。

## 阅读材料和安排页序

1. 确认实际源文件、出版身份和版本。用 `inspection.json` 的 `source_id` 与 SHA-256 区分同名材料。
2. 找到问题、方法、实验证据、作者承认的局限与结论。领域标签或文件名不能代替原文。
3. 核对数字、单位、分母、基线、实验条件与图表面板。保留负结果和限定条件。
4. PDF 使用物理页，附原章、图表编号或行位置。多栏、扫描和公式要回看原页。读不到就记录缺口。
5. 把论点按听众和时长排序。每页写一个可说出来的主张，用一到三个短要点或一个视觉证据组。

| 页型 | 页内与讲解重点 |
| --- | --- |
| 封面 | 原题、确有来源的身份、报告场景 |
| 问题与动机 | 研究对象、失败模式、何种对照能回答问题 |
| 方法 | 最少必要步骤、关键控制条件、方法改变的部分 |
| 结果 | 对应图表、比较方向、数值与同口径条件 |
| 消融与局限 | 消融改变的组件、有效范围、留待核对的问题 |
| 结论 | 回答开头的问题，说明结论成立的范围 |

短报告合并邻近主题。页数增加时优先拆分确有证据的实验和条件。
备注给演讲者提示转场、读图顺序、容易误读的变量和追问时查哪页。不要逐条复述投影片。
主结果分配较多讲时，保留显式 `duration_seconds`，核对全册总时长。

## 材料模式的最小计划

以下为 **Illustrative Example**。替换为 `inspect` 给出的来源 ID、真实路径和实际位置。
`claim` 与 `title` 相同时只上稿一次。行与行之间可通过 `bullets` 组织，不粘贴整段论文。

```json
{
  "slides": [
    {
      "slide_id": "pilot-result",
      "role": "results",
      "title": "Recovery increased in the pilot",
      "claim": "Recovery rose from 18.4% to 21.7% within a single batch.",
      "bullets": ["The two groups used identical acquisition settings."],
      "figures": [{"path": "figures/recovery.png", "label": "Figure 2", "caption": "Figure 2. Batch recovery"}],
      "notes": ["Start with the control bar. Explain the common acquisition setting before comparing the arms."],
      "duration_seconds": 45,
      "evidence_ids": ["e02"]
    }
  ],
  "evidence_map": [
    {
      "evidence_id": "e02",
      "source_id": "paper",
      "locator": "PDF p. 4, Results, Figure 2",
      "status": "observed_fact",
      "excerpt": "Recovery rose from 18.4% to 21.7% within a single batch."
    }
  ]
}
```

表格写为 `"tables": [{"label": "Table 1", "rows": [["Arm", "Recovery (%)"], ["Control", "18.4"]]}]`。
把表头、单位和实际单元格纳入证据，精简原表时记录截取行列。SVG 可加等宽高比的 `fallback_path`。
`layout_name` 或 `layout_id` 可引用实际映射中的目标设计。模板版式名称必须来自 `inspect`。

## 起始稿整册迁移的最小计划

以下为 **Illustrative Example**。起始稿来自实际案例的 `starting_pptx` 或显式 `--starting`。
`source_index` 从 1 开始，计划只列需要添加备注、版式或证据的页。未列页仍会迁移。

```json
{
  "slides": [
    {
      "source_index": 3,
      "layout_name": "Picture with Caption",
      "extra_notes": ["Explain the baseline first, then point to the same outcome in the second arm."],
      "evidence_ids": ["e03"]
    }
  ],
  "evidence_map": [
    {"evidence_id": "e03", "source_id": "paper", "locator": "PDF p. 5, Figure 3", "status": "observed_fact"}
  ]
}
```

每页自动记录原始源页路径。起始稿定位能证明该页写了什么，科学复核仍需原始论文。
原有备注保留在附加备注之前。任务给定精确页数时保持页数，并记录无法安置的内容。
任务专有字段从已核对的来源填写到 `plan.contract_fields`，结果应保留原始 `output_contract` 的字段名。

封闭或定制契约示例（Illustrative Example）：若要求 `comparison_note`，在计划顶层加入 `"contract_fields": {"comparison_note": "对照起始稿第 3 页与目标页图注"}`，按实际核验内容替换。

## 逐页证据与版式门禁

- `observed_fact` 可回查到原文、图表或数据行。引文 `excerpt` 必须与定位处文字一致。
- `inference` 写 `reasoning` 或 `basis_evidence_ids`。证据范围有多大，推断范围就有多大。
- `unverified_or_missing` 用于未报告、冲突、附件缺失或无法核读。保留缺口，避免补造数值、图或结论。
- 全册 100% 核查 `slide → slideLayout → slideMaster → theme`，确认原生占位符、目标主题色和中英字体，页脚及页码遵守目标版式开关与锚点，旧设计残留为零。
- 长标题先沿目标字号阶梯尝试可读折行，保持同版式锚点。给正文和备注留足空间，核查溢出、裁切和相互遮挡。
- 并排图按各自原宽高比对齐，标题、图号、图注与原编号对应。表格保留原生单元格，迁移中的原生图表和嵌入数据保留编辑关系。
- 浏览实际 PDF 与 PNG，检查每页边界、文字及图表。确认没有 Unicode 替换字符或未解析字形；查看 `render_report` 和 `font_report` 中的字体替换及预览范围。

PDF 优先用 `pdftotext`，不可用、报错或输出空白时用标准库读取页面树和常见文本流。
扫描图无 OCR，复杂字体映射可能无法还原。无法抽取时查 `source_text_unavailable`。
核验先折叠空白，再在声明范围内处理断词、软连字符、全半角和引号等差异。不得用别页片段替代。
优先使用示例中的规范字段。也支持 `id`、`source`、整数 `page`、`quote`、`verified` 和 `"45s"`。
迁移时未写 `extra_notes` 可用 `notes` 或 `speaker_notes` 追加。检查清洗或重名后实际生成的 ID。

## 真实预览与最后一次校验

渲染优先使用隔离 HOME 和 profile 的 LibreOffice。不可用或失败时，直接从实际 PPTX 绘制标准库 PDF。
PNG 优先由 `pdftoppm -png -r 144` 从 PDF 生成。无 Poppler 时由标准库绘制逐页 PNG，报告标明实际后端。
标准库覆盖常见主题、文字、表格、图表和嵌入图片。复杂效果、字体替换与原生应用保真度以报告和目检为准。

保留 `case_id`、`status`、`sources`、`uncertainty`、`change_records` 及实际契约字段。
真实预览和静态契约均通过且材料无未决缺口时可使用 `success`。缺材料、定位冲突或预览失败时保存已经完成的真实产物，说明限制。
最后一次保存 `/app/output/result.json` 后，必跑 `verify`。数组数量、必填字段或产物检查失败时回到对应阶段修复并再次验证。
开放契约直接保存完整运行记录。封闭契约可另附 `adaptation_report.json`，审阅其中的继承链、证据、备注与实际产物。

[本地参数、交付说明与动态示例](README.md)
