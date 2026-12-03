# 科研文献翻译与双语对齐

按节和自然段完成科研段落、论文节选或长文的双语或目标语翻译。解析器从实际材料建立可回查的工作索引。Agent 负责确定译名、复核原页并完成译文。校验器检查落盘结构和需要人工复核的语言线索。

## 运行环境

保留本目录的相对路径。Harbor 安装位置为 `/skills/weekly-skill`。本地使用 Python 3.9+。Markdown、TXT、TeX、JSON、XML 和最终校验使用标准库。

| 能力 | 运行依赖 |
| --- | --- |
| PDF 页框和分栏 | Poppler 的 `pdftotext`，可选 `pdfinfo` 校正旋转页。无 Poppler 或抽取失败时尝试可导入的 PyMuPDF |
| 扫描页 OCR | Poppler 的 `pdftoppm`、Tesseract 及所需语种数据。用 `tesseract --list-langs` 查看实际安装情况 |

PDF 依赖以运行环境探测为准。本地可从系统包管理器安装 Poppler 和 Tesseract，从 Python 包管理器安装 `pymupdf`。缺后端、渲染程序或语种数据时，见 `issues`。当原页仍可获得时，按实际可见内容接手。

## Harbor 调用

按 [Skill](SKILL.md) 读取 `/input/task.md`、`/input/case.json` 和实际材料。确认目标语言、范围、交付形态和原始 `output_contract`。

~~~sh
export PYTHONDONTWRITEBYTECODE=1
python3 /skills/weekly-skill/scripts/parse_source_pro.py
~~~

审阅解析输出后，由 Agent 按案例写 `/app/output/result.json` 和实际要求的可编辑产物。保存各节可核实的译文并逐步完善。完成后执行核验。

~~~sh
python3 /skills/weekly-skill/scripts/verify_translation_pro.py \
  --case-json /input/case.json --work-dir /app/work --output-dir /app/output
~~~

## 本地调用

`--case-json` 模式按案例材料路径读取，案例内相对路径以 JSON 所在目录为基准。没有材料声明时发现同目录的支持文件，跳过案例说明及工作产物。`--input`（亦可用 `--material`）可重复指定实际材料，优先于案例中的材料路径。显式路径按当前目录解析。纯 `--input` 模式以第一个文件的文件名主干作为 `case_id`，核验时用 `--standalone` 读取工作索引中的标识。工作目录可选安全可写路径。

~~~sh
export PYTHONDONTWRITEBYTECODE=1
python3 scripts/parse_source_pro.py --case-json /tmp/paper/input/case.json --work-dir /tmp/paper/work
python3 scripts/parse_source_pro.py --input /tmp/paper/input/paper.pdf --pages 2-4 --work-dir /tmp/paper/section-work
python3 scripts/verify_translation_pro.py --case-json /tmp/paper/input/case.json \
  --work-dir /tmp/paper/work --output-dir /tmp/paper/output
~~~

`--pages` 接受单个物理页或包含两端的区间。OCR 的默认触发条件为选定 PDF 页不足 20 个可用字符，计数排除空白、替换字符和 CID 等字形占位。优先 `eng+chi_sim`，其次 `eng`。`--ocr-lang` 选用已安装的其他语种，`--no-auto-ocr` 关闭自动转写。渲染与识别分设短超时，另给每份 PDF 约 1.65 秒 OCR 总预算。超时或文本量没有改善时保留原生文字与诊断。按需回原 PDF 查看公式和版面。

## 读工作产物

| 文件 | 读法 |
| --- | --- |
| `source_outline.json` | 查看 `case_id`、原始 `output_contract`、材料路径和指纹、解析范围、问题及单元索引。`work_lines` 是阅读副本中含两端的物理行范围 |
| `clean_source_units.md` | 开头查词形及首次定义候选，下文按节和自然段读原文。用单元号与索引互查。保留正文、题注和已抽出的表格文字 |
| `verify_report.json` | 核验器生成。`errors[]` 是结构门禁，`warnings[]` 是待回源复核的位置，`coverage` 描述可机械匹配的段落与页锚 |

PDF 的 `bbox` 以显示页左上为起点，单位为点。OCR 段带 `extraction="ocr"`。几何续接是复核线索。JSON Pointer、XML 路径、原行号和页码对应各自源格式。宽表、图片公式、短标题或不规则多栏须回看版面。对原文无可用单元的输入，解析器保留诊断并退出 1。

## 核验范围

结果 JSON 必须是可解析的对象，标识须匹配案例，并包含约定的运行时字段和契约顶层必填键。校验器读取直接字段映射、`required`、`allOf` 等常见顶层声明。允许附加字段。声明的本地产物须可从输出目录打开，必要时用 `--translation` 指定一个正式译稿。非法结果、重复 JSON 键、实际替换字符、未闭合围栏和缺少声明产物会导致失败。

报告 `success` 及退出 0 表示结构通过，包含警告时仍应回查原件。页锚、译名、数值、公式、引文和否定以可对齐段落为单位提供词面信号。单段可在 `[p.N | Sec]` 后补 `¶N` 以便精确配对。译稿最后由 Agent 按案例逐项验收。

可直接执行 [最小调用示例](examples/minimal_example.md)。处理复杂版面时查 [版面与量值核对](references/translation_rubric_and_patterns.md)，比较基线和启用 Skill 的表现时查 [配对评估](references/self_eval_benchmark.md)。
