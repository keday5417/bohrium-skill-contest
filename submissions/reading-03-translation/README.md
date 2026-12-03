# 文献翻译与双语对齐 v5.0

这是面向科研文献的 Agent Skill。适用于术语表驱动翻译、长文节选、逐段双语对照、跨栏及跨页接续、图表核查和公式与引用的保留。以实际源文件和任务范围为依据，交付可编辑译稿、术语表、范围覆盖记录和证据定位。

## 工作流

| 环节 | 输入与处理 | 落盘 |
|---|---|---|
| 解析 | 读取实际材料，计算 SHA-256。PDF 按几何分栏，保留题注和候选表格。低文字页默认尝试 OCR。 | 工作区四件套与低文字页或指定页的 PNG |
| 翻译 | Agent 锁定译名，按连续批次回看接续句、极性、条件、量纲和原页，制作逐段对照。 | 按已核实范围保存阶段译稿和覆盖记录 |
| 交付 | 依据实际任务文件名和契约补齐结构化结果，标明待核位置。 | 可编辑双语稿、glossary.json、result.json |
| 校验 | 读最终磁盘文件，检查契约、字符、围栏和声明产物，报告覆盖与词面复核信号。 | 工作区 verify_report.json |

一次默认解析生成四个文件：

| 文件 | 内容 |
|---|---|
| `source_outline.json` | 原文件路径、SHA-256、锚点、原文、保护标记、续接 ID 与提取诊断 |
| `clean_source_units.md` | 依版序排列的原文阅读副本，列出 PDF 页码、可用的 `bbox`、OCR 来源和续接 ID |
| `contract_summary.json` | 案例标识、声明的顶层必填键、显式语向、声明文件名及建议文件名。空值须回查任务原文 |
| `terminology_and_chunks.md` | 词形频次、首现与定义来源、缩写全称候选、连续 ID 批次及公式、表格与引用密度 |

版面索引把 PDF 几何判断和翻译判断连到同一单元。术语回填、覆盖台账与保护标记使人工复核能直达漏段、漂移、数字和引文所在原句。相对基础 Agent 的翻译增益与耗时变化可用配对运行验证。评估时固定模型、输入与预算，并保留实际运行记录。[本地自测协议](references/self_eval_benchmark.md)

## 运行依赖与安装

将本目录作为 Skill 根目录使用，并保留 scripts、references、examples 的相对位置。Harbor 安装位置为 /skills/weekly-skill。本地完整示例可直接用 Python 3.9.6 运行。

| 能力 | Harbor | 本地可选安装 |
|---|---|---|
| Markdown、TXT、TeX、JSON、XML 与最终核验 | Python 3.9+ 标准库 | Python 3.9+ |
| PDF 几何与原生表格 | 优先探测可导入的 fitz 与其 find_tables 接口，依次向 pdfplumber 和 Poppler 降级 | 安装 PyMuPDF（优先选择带 find_tables 的版本）或 pdfplumber |
| Poppler | 探测 pdftotext，优先读取 -bbox-layout，失败时尝试 -layout。若有 pdfinfo，核对物理页数 | 安装发行版的 poppler 或 poppler-utils，确保命令位于 PATH |
| 原页预览与扫描件 OCR | PyMuPDF 后端用自身渲染，其余优先探测 pdftoppm。OCR 使用已安装的 Tesseract 和语种数据 | 安装 Poppler 或 PyMuPDF，按文献安装 Tesseract 及所需语言包 |

Harbor 后端以运行时实际能力为准。Python PDF 库由其各自发行包提供，可用 pip install pymupdf pdfplumber 安装 Python 支持。依赖的操作系统组件和语种包参照环境选用。tesseract --list-langs 可确认可用语种。若 PDF 无可用后端，仍会保存问题与已识别来源，接管时按真实页图或可核验的源文件处理。

## Harbor 入口

先读 /input/task.md 和 /input/case.json，确认要翻译的实际材料、版本和范围。运行以下解析命令并查输出索引。

~~~sh
python3 /skills/weekly-skill/scripts/parse_source_pro.py
~~~

按 SKILL.md 制作与复核译稿。按任务的所有原字段及 case_id 写入 /app/output/result.json，连同实际可编辑成果保存到 /app/output。全部核实后由 Agent 显式确认 success。任何未译或不能核实的部分都要有位置和原因。最后一次保存后执行以下核验命令。

~~~sh
python3 /skills/weekly-skill/scripts/verify_translation_pro.py \
  --case-json /input/case.json --work-dir /app/work --output-dir /app/output
~~~

## 本地 CLI

解析可用 --case-json 读取带材料声明的实例，也可用 --input FILE （或 --material FILE）直接指定一个或多个输入文件。case 相对路径以 case.json 所在目录为基准。使用相对调用且未传 --case-json 时会尝试当前目录的 case.json。传入 --input 时按当前工作目录解析显式路径，并覆盖案例材料选择。单文件独立运行取文件名 stem 作为 case_id。

~~~sh
export PYTHONDONTWRITEBYTECODE=1
python3 scripts/parse_source_pro.py --input input/paper.pdf --work-dir scratch \
  --pages 2-4 --render-pages 3
python3 scripts/verify_translation_pro.py --standalone --work-dir scratch --output-dir export
~~~

`--pages` 和 `--render-pages` 接受单个物理页或含端点的范围。预览页可超出提取范围。默认启用 `--auto-ocr`，对选定范围内可用字母、汉字与数字少于 25 个的 PDF 页尝试 OCR。脚本优先选 `eng+chi_sim`，缺简体中文包时回退 `eng`，也可用 `--ocr-lang` 指定已安装的语言或用 `--no-auto-ocr` 关闭。`--ocr` 兼容原有调用。引擎或语种缺失时保留可用原文与已生成的预览，在 `issues` 中记录原因。

OCR 转写在锚点标记 `extraction: "ocr"`。`word_boxes` 逐词记录转写文本、页框和引擎置信度，低于 70 的词或可疑字形会触发页级诊断。只有 OCR 抽取到更多可用字符时才采用该页转写。工作区的 PDF 页框用物理页显示坐标，单位为点，原点位于左上角。Poppler 只有纯文本版序时通过 `pdf_bbox_unavailable` 标明坐标缺失。

`continues_from` 和 `continues_to` 双向引用单元 ID，表示基于版面与语法的疑似接续。源页、段号、单元和页框分别保留。原生文字段落只在可核实的软连字符，或印刷连字符后的词尾和同文完整词形均支持时恢复断词。`source_text_raw` 保留发生改写的抽取文本。边界词、复合词和歧义留给原页复核。

核验使用 `--case-json` 读取实际契约。`--standalone` 从 outline 取案例标识。`--translation` 指定输出目录内的工作稿。默认寻找 `bilingual_translation.md` 及 `glossary.json`。

case.json 可用 materials 数组与 path、source_id 声明源文件。路径声明有缺失时，索引记录缺失位置；只有完全没有声明时才扫描输入目录里的受支持文件。解析工作目录默认为 /app/work，可通过 --work-dir 指定可写位置。输入目录 /input 和最终目录 /app/output（包括符号链接指向的子目录）受保护。退出 0 表示生成了可用单元，部分材料失败或低文字页仍可有问题项。没有可用单元时仍保存四件套并退出 1，参数错误的退出码由 argparse 给出。每轮读取 outline 的 sources、issues 与范围；修改范围或重提后校对原译稿 ID。

## 核验和交接

校验器硬错误包括非法或重复键 JSON、case_id 不符、Harbor 字段缺失、契约的顶层必填与结构约束、声明产物缺失或越界、文件编码损坏、替换字符 `\ufffd` 及未闭合 Markdown 围栏。额外领域字段可以保留，嵌套约束、覆盖、词面、私用区/CID 字形、术语、顺序、保护标记及页码线索进入 `warnings`。复杂 JSON Schema 关键字仍需对照原契约。核验退出 1 时处理 `errors`，退出 0 时 `verify_report.json` 的 `status` 为 `success`，再按警告回核原文。最终结果状态由 Agent 根据实际完成度判断。

明确低文字量页面的实际情况。OCR 可能误读上下标、引号、负号、小数点与希腊字母。复杂三栏、侧栏、通栏标题、合并单元格、旋转页和页内图像公式需要回看原页。Poppler 的规则候选依赖表题与相邻对齐行，需验收表格边界；PDF 的段落号是此布局中的定位编号。XML 路径与 ID、JSON Pointer 和文本行号用于定位对应结构。原 PDF 与人工范围清单始终作为复核依据。

词面核验擅长定位需要复查的位置。语法作用域、跨栏语义连续性、词义和同一数值绑定哪一组别，由 Agent 逐句核实。维护布局或 token 规则时，先运行虚构端到端示例，再按协议加入受影响版面和错误变体，记录误报与漏检。[最小示例](examples/minimal_example.md) · [翻译审校手册](references/translation_rubric_and_patterns.md)
