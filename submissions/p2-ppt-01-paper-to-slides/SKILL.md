---
name: academic-paper-to-slides
description: "将论文、研究手稿或实验材料转为结构清晰、证据可追溯、继承指定模板、带演讲备注与真实渲染预览的可编辑学术 PPT。用于新建学术汇报，或依据原始研究与指定版式改编既有演示文稿。"
---

# 论文转学术 PPT

将研究问题、方法、关键证据和边界组织成一份可编辑、可讲解、可复核的学术报告。
运行脚本负责来源、版式和交付物的机械检查。按案例阅读原材料并审定科学主张。

## 第一阶段 · inspect 核对输入，run 保存初稿

Skill 通常安装在 `/skills/weekly-skill`。从其他路径载入时使用实际 Skill 路径。

```sh
export PYTHONDONTWRITEBYTECODE=1
P=/skills/weekly-skill/scripts/p01.py
python3 -S "$P" inspect
python3 -S "$P" run
```

默认输入为 `/input/case.json`、`/input/task.md` 和同一输入树内的材料。
中间索引与核验报告写到 `/app/work`，交付物写到 `/app/output`。
用户可以从本地独立调用入口，指定 `--input-dir`、`--work-dir`、`--output-dir`。
在本地把输入副本、运行中间件和输出全部放在 `/tmp`。

保存 `result.json` 的阶段检查点。任务超时或资料不完整时保留已证实的部分。
平台预算为 64 次模型请求、900 秒、每次响应 16,384 tokens。
先一键 `run` 保存可核验基线，再用 `locate` 精查章节、图表与数据。集中修订 `reviewed_plan.json`，预留时间完成最终构建和验证。

## 第二阶段 · locate 定位量化结果、图表与研究边界

| 子命令 | 用途 |
| --- | --- |
| `inspect` | 读取实际文件，记录文件指纹、提取正文、探测工具并检查模板或起始稿 |
| `locate` | 按命中词数和连续短语排序，向 stdout 输出 JSON 列表，不写工作或交付目录 |
| `plan` | 生成可审阅的逐页大纲、证据映射与讲稿 |
| `build` | 将当前大纲写成可编辑 OOXML 并保存构建收据 |
| `render` | 对实际 PPTX 渲染 PDF/PNG，随后执行门禁 |
| `verify` | 对最终结果、输入与产物执行门禁，退出码为 0 表示已通过 |

```sh
python3 -S "$P" locate --query "accuracy baseline" --limit 5
python3 -S "$P" locate --query "Figure 1" --limit 5
python3 -S "$P" locate --query "limitations only tested" --limit 5
```

按论文实际用词换查询词，可加 `--source paper` 指定真实来源。部分词命中也会返回，须逐条核对。
直接复制同一命中的 `source_id`、`locator`、`excerpt`。兼容字段 `quote` 内容相同。
PDF 优先使用 pdftotext，缺失时尝试标准库。行号以物理页内抽取行为准；换工具后重新定位。
核查比较组、样本、单位、图号与图注。另查讨论段中作者未测试的条件，标出外推边界。

## 第三阶段 · 集中修订一轮审阅大纲

复制 `/app/output/slide_plan.json` 到 `/app/work/reviewed_plan.json`，保留图表对象、证据关联和原页设置。
按下方指南逐页压缩标题与要点，首条要点补充条件或数据。写可直接讲出的过渡、读图提示和追问回应。
给每页分配整数秒，核对总和与任务一致。把主要时间留给比较结果、解释与适用范围。
优先使用规范字段。兼容 points/body、speaker_notes 和 duration_seconds（如 "45s"）。
文本引文仅在所标页行或表格行内匹配。允许兼容字符、软连字符和断行折词，禁止改写引文数字。
定位失败时用 locate 重查并缩小摘录。无法核实的内容标记缺口，撤下相应断言。

以下是可直接运行的单页示例（Illustrative Example）。正式使用时替换案例与来源 ID、引文、定位、页数和讲时。
将第一段保存为 `/app/work/reviewed_plan.json`。无起始稿时原页填 null，有起始稿时按需指定原页号及保留标记。

```json
{"case_id":"illustrative-review","language":"zh","slides":[
  {"slide_id":"s1","role":"method","title":"用局部中位数平滑读数","claim":"窗口覆盖连续三次读数。",
   "bullets":["逐窗取中位数"],"notes":"先请听众设想中间一次读数突然升高，再说明排序后如何选出中间值。追问时回到方法原文。","seconds":30,
   "evidence_ids":["e1"],"figures":[],"tables":[],"target_slide":null,"keep_original":false}],
 "evidence_map":[{"evidence_id":"e1","slide_id":"s1","source_id":"paper","locator":"line 10",
   "status":"observed_fact","quote":"The proposed method applies a three-sample median to consecutive readings."}]}
```

若契约声明了示例字段，保存第二段为 `/app/work/result_fields.json`，在最终 run 命令加 `--result-fields /app/work/result_fields.json`。

```json
{"audience":"Graduate lab group"}
```

使用 `--result-fields` 补充真实契约的案例专用字段。填入已核验的数据或本次创建的文件路径。
内建来源、状态、产物与证据仍由运行写出。路径以结果目录为基准，避免引用工作目录的暂存文件。
遵循实际输入 `output_contract` 的字段、类型、必填规则与数组下限。
在最后一次编辑并保存 `/app/output/result.json` 后，必须重新运行 `verify`。
门禁失败时回到相应阶段修复，保存后重复核验。

### 读取任务与材料

1. 阅读实际 `case.json`、`task.md` 及相关正文。提取听众、语言、讲述时长、页数上限或精确页数。
2. 根据实际文件用途识别论文主文、补充数据、图像、模板和起始稿，记录路径与 `source_id`。
3. 按源文件 SHA-256 区分版本。出版身份以显式书目信息为依据，小心区分正式版、预印本与手稿。
4. PDF 先查看抽取覆盖。如有扫描页、公式、图表或混栏，结合可用 PDF 查看或 OCR 工具回查实际物理页。
5. 从原文题注确认图表编号与面板字母。数据文件须核实列名、行、单位、样本和实验条件。
6. 明确模板是不是单独的输入，起始稿有哪些原页要求保留、替换、重排或追加。
7. 记录输入之间的冲突，保留双方原始定位。补充核对前暂缓有争议的结论与数值。
8. 以实际原文和材料为事实依据。领域标签、文件名和标题可以帮助导航，不能代替材料证据。

重点读引言或实验目标、方法框架、主要结果、作者承认的限制与结论。
遇到抽取内容乱码、PDF 加密、读不到图文件或无法匹配表格时，把缺口写进不确定性。
有可用的实际读取方式时先补证，再决定哪些页面可以作事实陈述。

### 把论文改写成可讲的页序

一页只有一个需要听众记住的主张。把主张写得能在口头报告中自然读出。
短报告按以下骨架合并相邻内容。页数允许时把不同实验条件和补充论证放到各自页面。

| 位置 | 组织方式 |
| --- | --- |
| 封面 | 原题、场景、目标听众与有依据的身份信息 |
| 问题与动机 | 研究对象、失败模式或知识缺口，以及为什么重要 |
| 方法架构 | 最少必要步骤，把方法创新与既有组件分开 |
| 结果 | 用最直接的图、表或原文结果支撑单一主张 |
| 消融或局限 | 有消融则说明改变了什么，有边界则说明结论适用于什么条件 |
| 结论与问答 | 回答开头的问题，保留需要定位至原页的补充问题 |

先决定讲述时长，再取舍细节。背景、方法、结果和局限的排布应为目标听众服务。
技术听众需要方法条件、基线与单位。跨学科听众可减少缩写，保留定义和直观读图顺序。
主结果通常获得最多讲时。转场与停顿也占用讲时，有问答页时按约定计时。
页数少时把背景并到问题页，把限制并到结论页。显式页数、时长和保留页优先。
需要额外页时先扩展确有证据的结果、条件与消融。材料不足时标记缺口。

每页建议 1–3 个短要点。保留结果的分母、单位、比较对象和限定语。
任选正文的一张图表需在页内写出原编号，并让主题与视觉证据对应。
可把原始大表截为与主张有关的少数列，保留列名和单位，并记录截取范围。
缺少实验数据时，允许保留证据待核页。原图缺失时不从文字重画实验曲线。

### 页级证据与讲稿

`slide_plan.json` 包含 `slides` 与 `evidence_map`。
每页包含 `slide_id`、`role`、`title`、`claim`、`bullets`、`notes`、`seconds`、`evidence_ids`。
应用图表时在对应页填充 `figures` / `tables`，并使原编号和证据项一致。
每条证据包含 `evidence_id`、`slide_id`、`source_id`、`locator`、`status`。
使用 PDF 物理页加章节号、文本行与小节、表格行列、或提供材料中的确切图表编号。
`source_id` 要对应实际指纹记录。仅在资源不存在时可使用空来源并具体说明缺口。
把实验数据的原文数字、单位、条件与归属写入映射，可同时保留精确摘录。

- `observed_fact`：原文、原图或原始数据可直接验明的转述。
- `inference`：用已有来源支持的推论，写明推理链条和适用条件。
- `unverified_or_missing`：未报告、读不到、材料冲突、疑似误配或覆盖不足。

将作者本研究与引用前人实验、方法示意与实验数据清楚区分。
证据显示相关关系时沿用相关表述。改善的对象、范围与条件均沿用实际比较口径。
没有可靠信息时不擅自补充归因、精度、样本量、显著性和结论强度。
复核每个上页数字；注意 PDF 分行、连字符和负号，避免把上下标或百分数读错。

备注写给演讲者，包含从上页如何过渡、这一页应先解释什么、预计用时、追问查哪里。
可用备注提示如何读图、哪些变量须解释、哪个边界最容易误读。
通过演讲备注细化讲述，避免逐行照念页内要点。
讲稿有具体证据位置比泛泛提及“参考原文”更有用。

### 模板与原生编辑

构建器使用标准库直接处理 PPTX ZIP、XML、关系和内容类型。
读取模板尺寸、母版、版式及占位符、主题配色和字体。
新页链接模板的实际 slideLayout，母版、版式、主题和已有页脚随包保留。
从零建稿使用标准 16:9；模板存在时沿用实际比例和版式。
标题、正文和页脚定位信息是原生文本，数据表是原生表，图片保留源比例。
发言备注写入独立 notesSlide，支持在演示软件内编辑。
审阅大纲时可用 `target_slide` 指定起始稿的 1-based 原页。用 `keep_original` 标识应保留的页。
核对构建报告的模板、原页选择和实际用到的布局。需要精确编辑范围时逐页检查起始稿。
模板与起始稿分开提供时核对两份文件的页面尺寸。
SVG 可随真实的同宽高比 PNG 或 JPEG 一起交付，在 figure 记录中填入 `fallback_path`。
标题挤压时保留完整科学表述于备注，页面标题缩短为能独立理解的主张。
复杂页优先减少可见元素和长文本。表格、图片、角标各留足各自区域。

## 第四阶段 · run 构建审阅稿，verify 验证交付

```sh
python3 -S "$P" run --plan /app/work/reviewed_plan.json &&
python3 -S "$P" verify
```

两条命令都应退出 0。失败时查看标准错误和已有的核验报告，修复后重跑。通过后仍须核对 status 与缺口。

`run` 和 `render` 均从保存的 PPTX 读取页面，按可用工具自动回退。
`libreoffice+pdftoppm` → `stdlib_ooxml_pdf+pdftoppm` → `stdlib_ooxml_pdf+stdlib_png`。
即使 PATH 为空，也能生成 `presentation.pdf` 和全套 `previews/slide-001.png` 至末页供视觉检查。
查看 `render_report.json` 的 `engine` 和 `engine_notes`。缺少可选工具不会单独触发 partial。
外部程序异常、缺图、缺字、文字越界或页数不符须核查 uncertainty。标准库预览的字体替代与复杂形状可能和 Office 不同。
`verify` 重读 PDF 页数、PNG 尺寸和非空白像素并比对 SHA-256。逐页查看标题、图注、单位、页脚与裁切。
优先保留可编辑 PPTX 和已核实的证据。预览未生成或证据存在缺口时使用 `partial`，保留具体原因。
所有需要的字段、文档、证据和渲染检查齐备时才使用 `success`。
禁止 Unicode 替换字符和平台保留的字段名。反复修订后检查契约和文件引用仍然有效。

### 交付目录

- `result.json`，案例标识、运行状态、来源、不确定性、变更记录及实际契约字段。
- `presentation.pptx`，原生可编辑稿，逐页包含对应的演讲备注。
- `slide_plan.json`、`evidence_map.json`、`speaker_notes.md`，复核结构、来源与报告逻辑。
- `build_report.json`、`render_report.json`，模板继承、软件与预览检查凭据。
- `presentation.pdf`、`previews/slide-NNN.png`，与 PPTX 页序一致的真实预览。

检查通过后，使用实际路径交付关键结果，并说明仍待核对的内容。
本 Skill 附带的输入和生成结果均为 Illustrative Example。
