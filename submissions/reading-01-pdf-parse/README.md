# 科研 PDF 解析工作台

从科研 PDF 生成带定位的可编辑底稿。阅读顺序、段落、显示公式、表格和扫描词框可以从 Markdown 找回 JSON 坐标。交付字段取自实际案例，Agent 负责审校和写入最终结果。

## 环境与运行

需要 Linux 或 macOS 上的 Python 3.9+。文字后端优先使用 PyMuPDF，具有 `find_tables` 的版本支持原生表格提取。可选 pdfplumber 支持字符和网格回退。Poppler 的 `pdftohtml`、`pdftotext`、`pdftoppm`、`pdfinfo` 支持无 Python PDF 包的运行，也用于交叉核查。Tesseract 需要英文语言包，简体中文和英文包同在时默认合用。检查实际环境的 `tesseract --list-langs`。Harbor 直接使用容器已有工具。

```bash
# Harbor，自动从原 case 读取 PDF
python3 /skills/weekly-skill/scripts/parse_pdf_pro.py

# 独立运行，指定来源和任意独立工作目录
PYTHONDONTWRITEBYTECODE=1 python3 scripts/parse_pdf_pro.py \
  --input "/tmp/pdf-example/input/sample.pdf" --work-dir "/tmp/pdf-example/work"
```

`--case` 默认 `/input/case.json`，`--task` 默认同目录的 `task.md`。`--input` 可重复传入，覆盖自动发现。默认在 `/app/work` 写四份工作文件。工作目录可取任意有写权限的路径，需在 `/input` 和 `/app/output` 之外。对相同目的目录，以最后一次完整运行的文件为准。来源只读；最终文件由 Agent 写入，验收器只读最终文件并在工作目录写报告。

`--auto-ocr` 默认打开，对原生可用文字稀少的物理页尝试 OCR。用 `--no-auto-ocr` 关闭自动尝试。`--lang eng` 可覆盖语言选择。`--ocr --pages 4` 可定点提取新词框并保存预览，原生文字充足时作为备选层。只需预览时用 `--no-auto-ocr --render-pages all --pages 4`。默认图像用于内存识别。可选 `--dpi` 默认 230，`--psm` 默认 3。退出 2 表示无可解析来源或工作路径不可用。首种情况下仍可查四件套的错误记录。

## 工作文件

| 文件 | 内容与用途 |
| --- | --- |
| `parsed_structure.json` | 各源、物理页、按序块、原行跨度和框；独立 `running_margins`；续段和续表的双向块 ID；所有表格的 `cells`、`rows`、`header_path`。 |
| `parsed_document.md` | 带 `[p.N \| block_id]` 的全文底稿。GFM 保留所有表格行列，多层表头同时提供展开路径和原槽。 |
| `contract_summary.json` | 原始契约、必填字段、已声明文件和与交付相关的任务线索。用原输入确认约束。 |
| `tables_and_issues_digest.md` | 栏间边界、跨沟边界、续接证据、表格合并与待核槽、未配对题注、公式编号，以及 OCR 或字形问题。 |

点坐标的原点为后端页面左上。PyMuPDF 坐标对应未旋转 CropBox，Poppler 回退用其报告的页面几何。OCR 保存像素框，按渲染尺寸和旋转映射回同页的点坐标。物理页 1 起算；印页会单列候选。

表格 `cells` 的行列从 1 起算，`bbox` 附实格原位置，跨度表示覆盖槽。`rows` 保留字面 `NA`、`-`、`0`、空串和非实格左上槽 `null`。按跨度区分合并覆盖与待核槽。GFM 中空实格为 `""`，覆盖槽为 `[merged]`，待核槽为 `[unresolved]`。后端遇到无可确认表头时留空路径，并保留原行。

用 [版面核验手册](references/pdf_parse_rubric_and_patterns.md) 复核形态异常，以及跨页、遮挡、破损字体或纯排版回退。栅格线条、无线网格、脚注识别和公式编号关联基于几何证据，遇到稀疏布局、断线和复杂数学排版需要定点核查。

## 验收落盘结果

```bash
python3 scripts/verify_parse_pro.py \
  --case /tmp/pdf-example/input/case.json \
  --result /tmp/pdf-example/output/result.json \
  --work-dir /tmp/pdf-example/work
```

默认读取 Harbor 的 `/input/case.json` 和 `/app/output/result.json`。通过时 `verify_report.json` 为 `status="success"`，包括可能存在的 `warnings[]`。硬校验覆盖 JSON 和结构、案例 ID 与运行四键、契约顶层字段、显式产物、替换字符和未闭合围栏。领域 QA、嵌套契约提示、页码和跨度属告警；附加字段允许保留。使用 `--artifact` 指定任务正文明确要求的额外文件。

[最小接口示例](examples/minimal_example.md)与 [本地对照协议](references/self_eval_benchmark.md)可从技能目录独立使用。
