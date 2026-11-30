# 疑难页处理与依赖

`probe_env.py` 报告可导入模块、可执行命令及版本。先使用运行环境已有依赖。这个 Skill 无网络调用，Python 3.9 以上可启动。在自行管理的本地环境可安装 PyMuPDF、pdfplumber、pypdf、Pillow，系统包需要 Poppler 和 Tesseract 及其语言数据。Harbor 公布 PDF 文本、渲染、OCR 工具资源，实际工具路径、版本和语言以该容器的探测结果为准。

| 功能 | 引擎与降级 |
| --- | --- |
| 原生文字和几何 | PyMuPDF、pdfplumber、Poppler `pdftotext -bbox-layout`、pypdf，按顺序尝试。失败页、低文字页或高乱码页会比较备用引擎结果。pypdf 提供原文但缺少可靠的文字框 |
| 扫描页和坏文字层 | `pdftoppm` 灰度渲染，缺失时尝试 PyMuPDF。Pillow 自动对比度增强。Tesseract 从逐词 TSV 恢复 PDF 坐标，按可读性选择 OCR 或原文字层 |
| 表格 | PyMuPDF 或 pdfplumber 的格线单元格优先。备用方法使用题注附近的行列对齐。多层表头与分面存在推断成分 |
| 公式 | 识别编号和数学字符密度，保留片段坐标、原始字形与字体信息（引擎提供时）。多行对齐、重叠字形、复杂上下标与图片公式需核查渲染页 |
| 纯标准库 | 保留可读错误和契约字段。PDF 内容需要至少一个 PDF 引擎。探测全部缺失时返回 `unverifiable` |

## 提取告警与处理

| 告警 | 怎么查 |
| --- | --- |
| `ENCRYPTED` | 请求可合法读取的副本或由材料提供者正常解锁 |
| `PDF_NOT_FOUND` / `PDF_AMBIGUOUS` | 对照材料字段和实际文件，缺失或同名歧义分别记录 |
| `CASE_ID_MISSING` / `OUTPUT_CONTRACT_MISSING` / `TASK_UNAVAILABLE` | 从原始 case 或任务文件核对运行约束。留下已提取的证据 |
| `PDF_HEADER_INVALID` / `PDF_UNREADABLE` | 检查文件长度、文件头和 `pdfinfo` 诊断，必要时请求完整副本 |
| `NO_TEXT_LAYER` / `LOW_TEXT_LAYER` | 查看实际页面是否为空、仅含图形或扫描件。已有 OCR 时查看同页 `OCR_PAGE` 和文本 |
| `HIGH_GARBLED_RATIO` / `GARBLED_GLYPHS` / `EQUATION_GLYPHS_UNCERTAIN` | 比较渲染图和原始 CID、PUA 或替换字形。关键数字、上下标和希腊字母直接核对原页 |
| `OCR_UNAVAILABLE` / `OCR_LANGUAGE_UNAVAILABLE` / `OCR_FAILED` / `OCR_TIMEOUT` | 探测可用渲染器及语言，按材料语言指定 `--ocr-lang`。复杂版式可从裁剪后的页图人工核对 |
| `LOW_OCR_CONFIDENCE` / `OCR_NO_IMPROVEMENT` | 对照原页纠正明确可读的词或数字，读不清则保留不确定性 |
| `IMAGE_OR_UNRESOLVED_TABLE` | 当前仅能定位题注。渲染并核对表格边界、行列、多级表头和单元格，必要时写入人工复核结果 |
| `CHECK_TABLE_GRID` | 优先比对首末行、列切分、续表列义和空白单元 |
| `CHECK_EQUATION_SYMBOLS` | 按公式号定位，核对分数、上下标、希腊字符与运算符 |
| `MISSING_DEPENDENCY` / `NO_COORDINATES` | 比较可用提取路线，有原文无几何时只给可靠页码和限制 |
| `TIME_BUDGET` / `PAGE_EXTRACT_ERROR` / `LAYOUT_EXTRACT_ERROR` | 查看已存阶段结果与受影响材料，优先补任务指定的页 |

混合版面以连续多行的留白与两侧文本支持确定局部沟槽。装饰线、很短的栏、交错文本基线和复杂浮动对象需要按页查看。底部小字只有在标号或分隔线等证据支持时才归为脚注。参考区的识别依赖明确标题，只有纯段落且无编号的文献条目应逐条查看。 `verify_parse.py --baseline-text` 提供同一 PDF 的对照代理指标。用保留换页符的纯文本，在匹配到同一物理页和双栏原文行时比较逆向切栏次数。规整率只检查二维表格维度及证据一致性，字段与原文的准确程度仍靠核查。
