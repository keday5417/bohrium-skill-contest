---
name: latex-authoring-compiler
description: Write, repair, or migrate an editable scientific LaTeX project from supplied materials. Use for TeX compile failures, journal or thesis templates, equations, wide or booktabs tables, labels and bibliography, and reproducible TeX/PDF checks. General prose editing or PDF extraction alone is outside this workflow.
---

# LaTeX 写作、编译与证据交付

先读取评测的实际 `/input/case.json` 和 `/input/task.md`。本地模式用相应的实际路径。
读完任务约束和材料索引后打开真实模板、源码、文献和数据。
遵循案例指定的体裁、受众、语言、保留内容、输出路径、TeX 引擎及发行版。
按 `case_id` 标识结果。最终 JSON 的字段、层级、类型及数组条数直接取自原始 `output_contract`。
技能安装在 `/skills/weekly-skill`，用 `/app/work` 工作，最终产物放 `/app/output`。
评测预算为 64 次请求、900 秒，每次响应最多 16384 tokens。先保存真实检查点，每轮优先处理能改变交付状态的问题。

## 1. 核查材料并运行基线

- 按材料实际路径读取 `environment/resources.yaml`（若提供）以及它声明的文件和工具。路径相对清单目录解析。以运行时探测结果记录实际可用版本。
- 先确定本次动作属于修订、迁移、补写还是排错，列出模板硬约束和必须保持的科学内容。有冲突时保存两个来源及其版本、位置、待确认点。
- 复制原始工程到 `/app/work/project/`，保留相对目录。多文件工程需保留原始主文件、子文件、类、宏包、数据库、样式、图与可分发字体。新稿从案例指定模板与材料起草。局部片段按案例保留，同时用临时测试主文件验证其插入位置。
- 查找含 `\documentclass` 的唯一主文件。候选不唯一时按任务或工程说明指定 `--main-tex`。核对递归 `\input` / `\include`、类包、图和 bibliography 依赖，先识别生成文件与原始输入。
- 任务或模板约定的引擎和后端优先。Unicode、`fontspec`、`unicode-math`、CJK 特征可辅助判断。XeCJK 需要 XeTeX。经典 `\bibliography` 通常用 BibTeX，`biblatex` 默认用 Biber，`backend=bibtex` 时按原约定。
- 给实际读取的源文件记录 `source_id`、路径、字节数、SHA-256。区分正式出版物、预印本、学位论文、工程文档及原始数据，并记录发布版本。可用 Python 3.9 标准库 `hashlib` 计算指纹，分块读大文件。
- 一次运行可同时保存 `partial` 检查点、环境探测和基线。现有 result 不会被检查点命令覆盖。若输入工程暂缺，尽早按原契约手工写阶段结果，缺项明确标为待补。

```sh
SKILL=/skills/weekly-skill
PYTHONDONTWRITEBYTECODE=1 python3 "$SKILL/scripts/latex_build.py" \
  --project-dir /app/work/project --baseline --init-checkpoint
```

先读 `/app/work/baseline_manifest.json` 的状态、优先诊断和具体日志。对歧义入口加 `--main-tex`，按明确约束加 `--engine` 或 `--backend`。
若模板要求 Make、latexmk 自定义规则或其它生成工具，按实际项目说明运行原构建入口并保留实录。通用脚本可供辅助定位与基线检查。

在改动前保存一份原始位置清单。
逐项标明必须保持、需要改动和需要确认的内容。
含多份手稿或文献时，以实际任务的版本指定和文件指纹确定优先级。
输入数据、模板约定和引擎探测各自保留证据，便于定位后续差异。

## 2. 根据证据做最小改动

**编译得通。** 先检查诊断中的文件与行号，再对照 `build_logs/` 或工作树中的完整日志。
优先处理模板 `.cls`、宏包或字体缺件、选项冲突和环境不匹配，再看未定义命令、引用与版面警告。
聚合 `.log` 和 `.blg` 后判断哪些是级联。环境无法提供指定引擎、版本或资源时，保留可编辑改动及明确阻塞点。
使用已提供且获准使用的模板资源。字体、宏包或引擎替换会影响版式时取得案例依据并记入修改记录。

**改得对。** 数学检查对齐点、符号、上下标、编号与 `\eqref`。变量和单位的正斜体按模板与学科约定。
逐项核对表头、行列值、单位、小数位、空缺、附注和引文。按模板选择 `booktabs`、`tabularx` 或 `longtable`，通过列宽和可断行单元格解决宽度。
在源码和渲染页核查标题、摘要、作者、关键词、声明及其它模板必填项。
`hyperref`、`cleveref` 等的顺序服从模板文档，类已加载的包先查选项再决定是否显式加载。
引用前确认来源身份、参考文献键、排序和样式，保持材料提供的 DOI、文题、作者与出版版本。来源未给出的字段进入待核查清单。
确认重写前后事实、范围、单位、有效数字、限定词和图表含义一致。格式改动和内容改动分别记录。

- 每条关键数字、公式约定、图表数据或引文使用可复核锚点（原文件与行段、页码、表格单元格或 DOI/版本）及目标文件和 `\label`/位置。
- 将证据分为 `observed_fact`（原文或日志直接支持）、`inference`（给出推导与前提）和 `unverified_or_missing`（标明待确认原因）。
- `change_records` 至少呈现位置、改前/改后或清楚的差异、原因与证据指针。若案例要求补丁、修改矩阵、逐项证据或模板清单，直接交原格式并在结果索引。

详见 [根因、排版和复核清单](references/latex_diagnostics_and_rules.md)。

## 3. 用最终源码复编译并看渲染

```sh
PYTHONDONTWRITEBYTECODE=1 python3 "$SKILL/scripts/latex_build.py" \
  --project-dir /app/work/project --work-dir /app/work --output-dir /app/output
```

**交得可用。** 工具会从新快照编译并发布可编辑 `project/`、可用的 `compiled.pdf`、`previews/` 和日志。
默认最多渲染前 10 页。检查涉及公式、宽表、断页、图注和引用的实际页。它们未落在预览范围时调整页数或按需补渲染。
按照案例指定的目录和文件名发布对应源码或配套产物，并用实际路径填写结果。源码变动后回到工作树重新构建。
任务只要求交片段时可另按要求提供片段，构建清单标明所用测试宿主及兼容边界。

**复现得了。** 核对 `build_manifest.json` 中的源码 SHA-256、主文件、引擎、TeX 版本、类包和字体探测、逐轮 argv、退出码、最后日志和 QA。
传统引擎比较生成辅助文件的状态。后端完成后至少跑两轮 TeX。Tectonic 用其原生调度，每轮信息取自可见输出。
结合最终日志与 PDF 验证引用已解析、无待 rerun。`outside_page_bounds` 或 `Overfull` 进入版面复核。检查 U+FFFD、私用区字符和空文本页的成因。
发行版、宏包、字体版本只记录可观测项。若任务要求同一结果而生成时间、字体或模板版本未锁定，明确复现范围和缺项。
缺失 TeX 引擎时以 `tool_unavailable` 报告。资源缺失编译报错时保留具体根因、可编辑成果和后续复现条件。

## 4. 写最终结果并最后运行门禁

按实际 `output_contract` 保存 `/app/output/result.json`。保留 `case_id`、`status`、`sources`、`uncertainty` 与 `change_records`。
引用已生成的源码、构建清单和预览路径，并按合同原名填主结果、关键证据和模板覆盖情况。
用契约允许的状态区分材料不足、判断待确认、运行失败与已完成。必填字段、`minItems` 或任务要求的编译、验收证据缺失时不得标 `success`。
若构建生成了供定位的未收敛 PDF，在结果里标注其状态和受影响位置。

```sh
PYTHONDONTWRITEBYTECODE=1 python3 "$SKILL/scripts/verify_latex_delivery.py" \
  --case-json /input/case.json --work-dir /app/work --output-dir /app/output
```

**门禁须在最后一次保存 result.json 和编辑源码之后运行。** 查阅 `/app/work/verify_report.json`，修复错误并复跑。
警告需对照真实日志与页面复核。若问题仍在，更新结果说明并重跑门禁。
门禁通过说明所检查的文件与结构满足约束。科学事实、模板语义、警告影响和最终状态仍须依据原材料与实际编译判定。
