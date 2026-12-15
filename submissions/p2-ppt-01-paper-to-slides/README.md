# Academic Paper to Slides

从研究材料生成可编辑的学术汇报、逐页证据映射和独立演讲备注。Skill 版本 3.0.0，适用于 Harbor P01（`ppt-c7b80f0d`），也可离线从命令行运行。支持 Linux 或 macOS 上的 Python 3.9+，标准库可完成 PPTX 读取、构建、校验和 PDF/PNG 渲染。

## 调用方式

从 Skill 根目录运行。

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S scripts/p01.py run
```

默认输入 `/input`，工作目录 `/app/work`，交付目录 `/app/output`。离线调用可以在任何子命令后加上三个目录参数。

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S scripts/p01.py run \
  --input-dir /tmp/p01_case/input --work-dir /tmp/p01_case/work \
  --output-dir /tmp/p01_case/output
```

准备实际的 `case.json`、`task.md`，以及输入目录下的主文、表格、图片和可选 PPTX/POTX。文件大小和哈希按实际存储字节记录。首选 `case_id`，兼容只有 `id` 的简易离线案例。典型输入对象包括 `case_id`、`materials`、`constraints` 和 `output_contract`。

```json
{
  "case_id": "illustrative-sensor",
  "constraints": {
    "slide_count": 6,
    "duration_seconds": 300,
    "audience": "Graduate lab group",
    "language": "en"
  },
  "materials": [
    {"path": "paper.md", "role": "paper", "source_id": "paper"},
    {"path": "figure1.png", "role": "figure", "label": "Figure 1"},
    {"path": "lab-template.pptx", "role": "template"}
  ],
  "output_contract": {
    "case_id": "string",
    "slide_plan": "string",
    "evidence_map": {"type": "array", "minItems": 1}
  }
}
```

上面是接口示意（Illustrative Example）。正式运行读取实际给定的契约与材料。材料清单中的路径以输入目录为基准，相同来源应保持同一 ID。多份演示文件应使用明确的 `template` 与 `starting_deck` 角色。时间可给秒数或分钟；优先使用 JSON 约束，具体任务中的显式约束可补充缺项。

| 子命令 / 参数 | 行为 |
| --- | --- |
| `locate` | `python3 -S scripts/p01.py locate --input-dir /tmp/p01_case/input --query "Figure 1" --source paper --limit 8`，只向 stdout 输出来源、路径、页行或表格行与原文摘录 |
| `inspect` | 写工作区 `inventory.json`，含正文、来源、约束、工具和母版索引 |
| `plan` | 写页级结构、证据与讲稿，等待分步构建 |
| `build` | 从已保存大纲或审阅版大纲写 PPTX 与构建收据 |
| `render` | 重新对当前真实 PPTX 生成预览并验证最终结果 |
| `verify` | 核验最终结果与相关产物，写工作区 `verify_report.json` |
| `run` | 依次执行全流程，在各阶段保存结果，生成后执行门禁 |
| `--plan PATH` 或 `--plan-file PATH` | `run` 或 `build` 使用经审阅的大纲，仍执行原有包与结果门禁 |
| `--result-fields PATH` | 补充真实契约要求的案例专用字段，可配合 `run`、`build`、`render` |
| 三个目录参数 | `--input-dir`、`--work-dir`、`--output-dir`，工作和交付目录须避开输入目录 |

`run` 与 `verify` 退出 0 表示已通过确定性门禁；缺少预览或科研资料的合法 `partial` 也可通过。`verify` 不改写交付物，失败原因写入标准错误和工作区。`success` 要求证据与渲染均达到运行所能核验的条件。

先 `inspect` 核对文件，再 `run` 保存初稿。用 `locate` 分别查量化基线、图表与作者报告的限制。复制初稿的 slide_plan.json 到工作区，集中修订一轮讲稿和讲时。参照 SKILL.md 的两段 JSON 补齐案例字段，执行 `run --plan /app/work/reviewed_plan.json`，最后单独执行 `verify`。

`locate` 按命中词数、连续短语及词距排序，允许部分命中。输出紧凑 JSON，不改写 result.json。将同一条记录的 `source_id`、`locator`、`excerpt` 一起回填。PDF 使用页内行号，CSV/TSV 按逻辑行计数。审阅稿中的事实与推论需要原文摘录，文字匹配限于声明范围，支持 NFKC、软连字符和断行折词。自动生成的图像标签和表头可按原稿保留。定位匹配不能判断改写后的主张是否符合论文，仍须对照原文。

兼容要点 `points/body`、备注 `speaker_notes`、页时长 `duration_seconds`（数字或带 s 的数字，四舍五入到秒）。证据兼容 `id/source/source_locator/location/page/quote/text`。verified、observed、fact 归为事实，inferred、derived 归为推论，missing、unverified 归为未核实。页标识中的空格替换为连字符，重名须修正。

## 模块与产物

| 模块 | 职责 |
| --- | --- |
| `scripts/p01_ingest.py` | 路径约束、SHA-256、输入文档/表格抽取、PDF 工具探测、PNG/JPEG/SVG 尺寸 |
| `scripts/p01_planner.py` | 提取可讲的研究主线、按页绑定证据和数据、记录缺口、分配讲时 |
| `scripts/ooxml_engine.py` | OOXML 模板读取、母版和版式继承、页内编辑节点、表格、图片以及演讲备注 |
| `scripts/preview_pdf.py`、`scripts/raster.py` | 从同赛题系列 P03 的标准库渲染实现适配，复用 P01 的包解析与图片尺寸接口 |
| `scripts/p01_render_verify.py` | 实际预览导出、文件包和页内检查、证据/输入及结果契约校验 |
| `scripts/p01.py` | 阶段式 CLI、原契约字段投影、运行状态和最终门禁 |
| `examples/run_examples.py` | 动态构造本地正反用例，使用 `python -S` 调用 CLI 验证标准库路径 |

输出目录包含 `result.json`、`presentation.pptx`、`slide_plan.json`、`evidence_map.json`、`speaker_notes.md`、`build_report.json`、`render_report.json`。正常运行同时交付 `presentation.pdf` 和逐页 `previews/slide-NNN.png`。封闭的结果契约下，产物仍保存在标准输出路径，`result.json` 保留其允许的字段和 Harbor 公共字段。

PPTX 以 `zipfile`、`xml.etree.ElementTree` 与 `xml.dom.minidom` 构建，真实 slideLayout 关系连接母版、版式和主题。新页写原生文本、表格、等比图片和 notesSlide。模板存在时沿用实际页面尺寸。无模板用生成的 16:9 母版。起始稿按大纲中的原始页号定位，支持将显式保留的页纳入最终顺序。

## 可选工具与边界

- 自动选择 `libreoffice+pdftoppm` → `stdlib_ooxml_pdf+pdftoppm` → `stdlib_ooxml_pdf+stdlib_png`。最后一层在空 PATH 下从实际 PPTX 的母版、版式和幻灯片绘制 PDF 与 PNG。可选 pdfinfo、pdftotext、pdffonts 提供额外检查。
- `engine_notes` 记录工具缺失，异常退出和真实绘制缺陷进入 `uncertainty`。verify 复读 PDF 页数和 PNG 序列、尺寸、CRC、非空白像素，并核对每件 SHA-256。
- 标准库从系统字体目录读取 TrueType 轮廓，中文需可用的中文字体（如文泉驿正黑或 Arial Unicode）。缺字会报告。支持 PNG/JPEG 图片，复杂形状与图表可能简化。
- 输入 PDF 优先经 pdftotext 提取，失败时尝试标准库读取普通页面树、FlateDecode 内容流、Tj/TJ 和部分 ToUnicode 映射。locate 的 PDF 行号以各物理页的抽取结果为准。
- 扫描 PDF、密钥加密、复杂公式、PDF 内嵌图与多栏表格可能需要人工定位或经授权的 OCR。示意图与实测图都应提供原件及实际题注。
- 引擎覆盖常见 Transitional PresentationML。单独模板与起始稿的尺寸一致时才能合并版式，尺寸冲突时保留起始稿几何并记录降级。SVG 可用 `fallback_path` 指向实际的同宽高比 PNG 或 JPEG，改善旧客户端兼容性。
- 狭窄占位符、模板装饰、字体替换和复杂旧稿对象需要复核。布局门禁以 EMU 与字宽估计核查，渲染检查提供另一层证据。
- 证据匹配与冲突检测依赖编号、实验对象、单位和表格结构。复杂科研归因、跨文献版本和等价量纲需要根据原文审阅大纲；缺少依据时保留不确定性。
- 最后一次保存 `result.json` 后执行 `verify`。正式隐藏案例、渲染器版本及系统字体以当次运行探测为准。

## 本地示例

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S examples/run_examples.py
```

示例在 `/tmp/p01_example_test/run-*/` 动态创建输入与日志。退出时自动清理本次临时目录。演示覆盖从零生成、真实模板继承、缺图与数值冲突、缺字段和超长文本负向门禁，以及空 PATH 渲染、原文检索、文档模板直跑与 PDF/PNG 篡改。所有材料均标明 Illustrative Example。
