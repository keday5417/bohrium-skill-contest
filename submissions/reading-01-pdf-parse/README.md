# 科研 PDF 解析 v4.0

本 Skill 把实际科研 PDF 转成带原文位置的阅读底稿，供 Agent 交付正文、章节、表格、公式、图注、脚注与扫描文本。用户可以用同一套入口读论文、抽取结构或回答必须回到原文的问题。

## 从材料到交付

1. `parse_pdf_pro.py` 根据输入声明的精确路径读取文件并计算 SHA-256 和字节数。PDF 页按物理顺序编号。Markdown、TXT、XML、JSON 明确作为辅助来源时保留原始文字和指纹。
2. 文本优先采用 PyMuPDF 几何与字体跨度。该页无内容、存在坏字形或后端异常时尝试 pdfplumber 和 Poppler。Poppler 依次使用 `pdftotext -bbox-layout`、`pdftohtml -xml` 和 `pdftotext -layout`。
3. 布局处理从多行共同空隙寻找栏沟。跨沟块作为纵向边界；边界之间按栏、行排序。运行页边项单独标记，PDF 原行及候选类别可逐条核对。
4. 有网格的表由实际 `find_tables()` 检测，利用单元格物理外框重建行列槽和跨度。Markdown 提供检查视图，JSON 保留空格、合并覆盖和未归属槽。跨页、内层子表、表注、视觉表头由审校确认。
5. 低文字页进入扫描候选，按请求输出 PNG。Tesseract 输出词框与置信度。扫描文本和图像网格需要原图复核，必要时用数值及单位邻近区裁图。
6. Agent 将逐页确认结果写入契约约定的产物。最终保存后运行 `verify_parse_pro.py`。机械错误和可复核的 QA 告警都写入工作区报告。

有几何的中间件保留 `source_id`、1 起算物理 `page`、`block_id`、`bbox`、`method` 和候选类型。bbox 为可用坐标系的 `[x0,y0,x1,y1]`，以点为单位，通常左上为原点。PyMuPDF 原生旋转页坐标基于未旋转 CropBox，OCR 词框基于预览视觉坐标，请结合页面的 `rotation`、`width`、`height` 和 `visual_width`、`visual_height` 核对。不同后端处理旋转和裁剪框的细节有差异。结构 JSON 用 `pages[].blocks` 的顺序表达候选阅读顺序；简化 Markdown 适合翻阅，精确跨度和数据以 JSON 与原件核对为准。

## 依赖和运行方式

| 能力 | Harbor | 独立本地 |
|---|---|---|
| Python 入口与契约检查 | Python 3.9+，标准库 | Python 3.9+，标准库 |
| 原生文本、字号、字符定位 | 探测 `fitz` 或 `pdfplumber`，实际安装由镜像决定 | 可安装 PyMuPDF 1.24+ 与 pdfplumber 0.11+，选择支持本机 Python 的发行版 |
| 有线网格及合并边界 | 探测 `fitz.Page.find_tables` / `pdfplumber.Page.find_tables` | 同左；两者同时可用时仅保留重叠候选中先被接受的网格 |
| 几何与纯排版回退 | PATH 中的 `pdftotext` 和 `pdftohtml` | 安装 Poppler，确认 `pdftotext -h` 暴露 `-bbox-layout` |
| PNG | PyMuPDF 像素图，或 Poppler 的 `pdftoppm` | 同左 |
| OCR | PATH 中的 Tesseract 及所选语言资源 | 安装 Tesseract 4+，用 `tesseract --list-langs` 核对语言 |
| 目录 | 从 `/input` 读入，工具默认使用 `/app/work`，Agent 将最终产物保存到 `/app/output` | 输入为明确路径，使用 `--work-dir` 指定可写工作目录 |

本地选择与 Python 版本相容的 PyMuPDF、pdfplumber 发行版。可在独立虚拟环境中执行 `python3 -m pip install 'PyMuPDF>=1.24' 'pdfplumber>=0.11'`。PyMuPDF 的包名是 PyMuPDF，导入名为 `fitz`。Poppler 与 Tesseract 由系统包管理器提供。Harbor 运行按已安装能力选路。

```bash
cd /skills/weekly-skill
python3 scripts/parse_pdf_pro.py
# Agent reads the source, reviews evidence and saves /app/output/result.json.
python3 scripts/verify_parse_pro.py --case /input/case.json \
  --result /app/output/result.json --work-dir /app/work
```

| 解析参数 | 含义 |
|---|---|
| `--case PATH` | 默认 `/input/case.json`。相对材料路径以此文件所在目录为基准。确无声明且仅有一个 PDF 时产生待核查的发现记录 |
| `--task PATH` | 默认读取 case 同目录下的 `task.md`，用于提取页、版面和交付说明 |
| `--input PATH` | 显式指定精确材料，可重复。用于独立模式或核准挂载后指定实际来源 |
| `--work-dir PATH` | 默认 `/app/work`，也可指定其他可写目录。直接路径与解析后的路径都须位于 `/app/output` 和 `/input` 之外 |
| `--render-pages all\|scan\|none` | 默认 `none`。无值的 `--render-pages` 等同于 `all` |
| `--pages N [N …]` | 只渲染或 OCR 所选物理页，原生文本解析和页数仍覆盖 PDF |
| `--ocr` | 默认对低文字候选执行 OCR。显式给出 `--pages` 时也可复核有文字层的指定页，识别结果保存在 `ocr_alternative_blocks`。两种方式均输出预览 |
| `--lang CODE`、`--psm N`、`--dpi N` | 默认 `eng`、3、230，分别控制 OCR 语言、分区模式和渲染分辨率 |

默认调用在工作区生成四个底稿，可选预览名为 `sNNN-pNNNN.png`。重跑可另用工作子目录以保留前一次预览。

| 文件 | 用途 |
|---|---|
| `contract_summary.json` | 原始 `case_id`、完整 `output_contract`、可机械识别的顶层必填键、目标路径和任务原文命中行。遇到条件契约时按原文补核 |
| `tables_and_issues_digest.md` | 跨栏切换候选、表网格预览及跨度框、扫描或坏字形页和预览索引 |
| `parsed_structure.json` | 原文证据、物理页、块框、网格结构、占槽关系和风险标记 |
| `parsed_document.md` | 按候选块序排列的可编辑工作稿 |

解析退出 0 表示存在可用来源或物理页清单。无法取得可用来源时退出 2，安全工作目录仍留下四个底稿说明缺口。Agent 审校并写最终目录，解析器只生成工作文件。

校验器从原契约读取顶层声明与明确列出的文件。题目单独指定的其他附件以 `--artifact` 给出，路径相对于结果目录。无效 JSON、重复键、标识不符、顶层契约违例、声明文件缺失、最终字符损坏或 Markdown 围栏未闭合均返回 1。领域覆盖、缺页、候选表格和嵌套细节提示写入 `warnings[]`，接受附加字段。通过时报告含 `status="success"` 并退出 0，实际内容和嵌套契约仍按原文确认。独立用法见 [最小示例](examples/minimal_example.md)。

## 增益机理与维护

逐页几何与文本并存，使必要的两次核查集中在栏边、续表和可疑字形。结构表保留物理格的出处，用户复核数值时可直接定位单元格。扫描页先检测后渲染，长论文可只检查相关页。依次取得结构底稿、定向复核、契约门禁的流程可减少重跑和手工整理。增益大小应按同材料和同预算的实际对照测量，参见 [本地评测协议](references/self_eval_benchmark.md)。

当前自动策略优先处理左至右论文、具有可见格线的表和低文字扫描页。无边框复杂表、竖排、混合文字与图像、过窄栏沟、低质量 OCR、断裂线和高阶数学排版需要视觉复核。原文文档可能使用不同的字体映射，替换字或 CID 在原件中确认后再转写。加密材料需要用户提供可读原件。脚本保留可定位候选，人工根据任务核对章节树、证据值和期刊版本。更换引擎版本后重跑合成夹具及至少一份有公开许可的真实论文，记录物理页、表格跨度与列序的变化。
