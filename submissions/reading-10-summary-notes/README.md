# 文献总结与结构化笔记 v4.0

给定论文及实际阅读任务，本 Skill 生成与原文章节对齐的可编辑 Markdown、可比较的五问卡片、证据定位和可检索知识点。使用 [SKILL.md](SKILL.md) 作为 Agent 入口。[精读范式](references/deep_reading_rubric_and_patterns.md) 提供分学科复核方法，[本地自测](references/self_eval_benchmark.md) 给出可复现的比较协议。

## 设计与使用增益

直接给 Agent 原始 PDF 时，跨栏对象和双列错序会打断论证，表格的单元归属也很容易丢失。坐标解析先生成物理页内的阅读顺序，优先恢复有明确网格的表，另外索引实际题注、数值片段、公式和邻近脚注。逐节候选支持按证据定位阅读范围，减少反复找页和手工拼接。五问卡片把同口径的数值、负结果、误差、基线和条件保留在一行，便于审阅时复算。三层限制让作者原话、可证实的缺口和假设分别可追溯。标准化知识点可直接按术语、别名或条件搜索。

这些是可检验的增益机制。实际质量和效率可用同材料、同解析方式、同预算的配对阅读测量。解析器保障定位和布局的机械处理，科学比较、证据充分性与笔记写作由读取原页的 Agent 负责。

## 运行环境与探测顺序

| 依赖 | 使用点 | 能力与降级 |
| --- | --- | --- |
| Python 3.9+ | 两个脚本 | 标准库读取结构化文件、计算指纹、检查契约。支持具有 `O_NOFOLLOW` 的 POSIX 环境。 |
| PyMuPDF（`fitz`） | 第一 PDF 后端 | 由文本行、边界框和字体提供版面/标题线索。带 `Page.find_tables` 的版本可抽取表格。 |
| pdfplumber | 第二 PDF 后端 | 按词坐标形成有位置的文本行。用 `find_tables` 提取可辨认的表格网格。 |
| Poppler `pdftotext` | 第三 PDF 后端 | 优先用 `-bbox-layout` 提供物理坐标，用 `-layout` 保留表头、列间距和邻近题注，也可作为坐标解析的回退。 |
| Poppler `pdfinfo` | 辅助页数核对 | Poppler 后端比较 PDF 信息与抽取页数。缺少该工具时仍可读取物理页。 |
| Poppler `pdftoppm` | 渲染及 OCR | 150 DPI PNG 从标准输出流向调用者或 OCR。 |
| Tesseract 与语言包 | 可选 `--ocr` | 对低文本页识别，默认英文 `eng`。OCR 结果需对照原页检查。 |

Harbor 按运行时环境逐级探测。某个可选 Python 包或系统工具不可用时，诊断记录在 outline 中。本地可在自己的虚拟环境安装适合当前解释器的 PyMuPDF 或 pdfplumber 发行版，例如 `python3 -m pip install PyMuPDF pdfplumber`。用系统包管理器安装 Poppler 与 Tesseract，从退出信息和 `paper_outline.json` 核对实际选中的后端。版本和设备随环境记录。脚本运行时无需安装依赖或联网。

## Harbor 调用

实际 Skill 安装在 `/skills/weekly-skill`。先读任务与案例，按 [SKILL.md](SKILL.md) 组织阅读与交付。

```sh
cd /app/work
python3 /skills/weekly-skill/scripts/parse_paper_pro.py --case-json /input/case.json --work-dir /app/work
```

阅读中按需查原材料，以实际文件、案例和任务为准。 Agent 将可编辑笔记与结果落到 `/app/output`，送审前运行以下命令。

```sh
python3 /skills/weekly-skill/scripts/verify_notes_pro.py --case-json /input/case.json --work-dir /app/work --output-dir /app/output
```

## 独立 CLI

以下命令假设当前目录是 Skill 根，`DEMO_ROOT` 是调用者已创建的工作根。实际输入放在 `input/`，输出放在 `output/`。

```sh
export PYTHONDONTWRITEBYTECODE=1
python3 scripts/parse_paper_pro.py --case-json "$DEMO_ROOT/input/case.json" --work-dir "$DEMO_ROOT/work"
python3 scripts/parse_paper_pro.py --input "$DEMO_ROOT/input/paper.pdf" --pages 1,4-6 --work-dir "$DEMO_ROOT/selected"
mkdir -p "$DEMO_ROOT/work/pages"
python3 scripts/parse_paper_pro.py --input "$DEMO_ROOT/input/paper.pdf" --render-pages 4 > "$DEMO_ROOT/work/pages/p4.png"
python3 scripts/parse_paper_pro.py --input "$DEMO_ROOT/input/paper.pdf" --pages 4 --ocr --ocr-lang eng --work-dir "$DEMO_ROOT/ocr"
python3 scripts/verify_notes_pro.py --case-json "$DEMO_ROOT/input/case.json" --work-dir "$DEMO_ROOT/work" --output-dir "$DEMO_ROOT/output"
```

- `--input` 可重复读取精确文件或递归扫描显式目录，并替换案例中的材料清单。CLI 路径相对于当前目录，案例路径相对于该 `case.json` 所在目录。显式路径缺失时记录 `MATERIAL_UNAVAILABLE`。
- `--input` 可用于独立阅读。要校验正式形状，应提供真实案例及其 ID 和契约。无材料声明的案例会按支持扩展名扫描案例目录，使用者应核对来源清单。
- `--pages` 以物理页为单位，允许逗号和闭区间。解析会重写工作副本，补读宜使用单独工作目录。
- `--render-pages N` 仅发送单张 PNG 到标准输出。`--render-pages 1,2` 发送以页码为键的 base64 PNG JSON。由调用者选择是否落盘。OCR 用内存中的页图。普通解析一次写齐下表的四个准备文件。渲染模式仅写标准输出。
- `--notes` 可指定输出目录内的实际笔记位置。默认查找 `structured_notes.md`，其次从声明的 Markdown 产物中选择。文件名有歧义时显式传入。

## 文件与锚点

| 文件 | 内容 |
| --- | --- |
| `work/clean_paper.md` | 可阅读的真实文本，PDF 按来源与 `[p.N]` 分页，并用 `¶N` 标记抽取块。Markdown 保留围栏与表格块，并附原文件行号。 |
| `work/paper_outline.json` | `case_id`、实际路径、`sources[]` 和 `issues[]`。每篇含指纹、章节候选、题注、稿本线索，PDF 还记录后端、物理总页、低文本页、OCR 和选页情况。 |
| `work/contract_summary.json` | 案例 ID、运行时必填键、契约必填及已声明的顶层键、显式交付文件名和原始契约。遵循原始契约的条件分支与进一步约束。 |
| `work/tables_and_figures.md` | PDF 物理页和原表号、结构化单元或保留空格的版面片段。Markdown 原始行号、HTML/JATS 原生 ID 或位置。脚注和公式由原页复核。 |
| `output/structured_notes.md` | Agent 按范围撰写的可编辑章节笔记及对照。 |
| `output/result.json` | 原始 `case_id`、实际契约字段、状态、来源、缺口和修改记录。 |
| `work/verify_report.json` | `status`、`ok`、`errors[]` 和 `warnings[]`。通过时报告状态为 `success` 且退出 0。硬错误或无法写报告时退出 1。 |

PDF 物理页以 1 起算，阅读副本抽取块编号是本次解析定位。引用时可同时保存文章节名、表格行列或短引文。Markdown、TXT、TeX 引用原始行号，JSON 用标准 JSON Pointer，HTML/XML/JATS 优先用已有 ID，HTML 无 ID 时用原始行号，XML 用元素路径。原文印刷页码另记。多稿本或多材料各自使用来源 ID。

## 边界与维护

- 复杂跨栏、短双栏、旋转页面、跨页表、无边框表、合并单元格、脚注和数学排版需要看原页。表格恢复依赖后端实际检测到的边界，Poppler 保留原版面，候选表号和脚注归属需要看原页。
- `scanned_pages` 是低文本候选，也可能是图页、空白页或极少文字的附页。加密与损坏文件留下诊断和来源记录。状态按实际可读性和任务完成情况填写。
- JSON 中常见章节容器可生成标题候选。XML 支持 JATS 的原生节和段 ID。TeX 读取常见标题命令和实际源文本，外部 `\\input`、宏展开和编译需要额外材料。
- 门禁检查 JSON 结构、原始 ID、运行时字段、契约顶层必填及其基础类型、枚举或常量，另查声明文件、笔记编码和闭合围栏。领域提示、嵌套约束、最小条数等列入警告，额外自定义字段允许通过。依实际契约复核条件分支、封闭模式和复杂约束。
- 工作文件用于单次运行，独立作业使用独立工作目录。解析器拦截 Harbor 输入与输出目录及其子目录、符号别名，持久化工作文件需独立于已有最终结果。更新解析代码时用相同材料比较候选树、栏序、图表和页码，再重试解析与校验。检查用例和退出含义见 [本地自测](references/self_eval_benchmark.md)。
- 端到端演示见 [最小示例](examples/minimal_example.md)，其中只含接口占位材料。
