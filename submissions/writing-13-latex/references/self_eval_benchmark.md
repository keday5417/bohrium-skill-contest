# 本地复用自测协议

本协议用于合成夹具和获准复用的项目。用相同输入、工具版本、预算与人工核验标准比较路径。平台固定案例、白板、分数与通过率由赛事运行得出。

## 工作区与固定条件

预先记录 Python 版本、TeX 引擎、文献后端、Poppler 版本、字体及规范化后的相对源路径。最好在隔离工作区复制输入，设 PYTHONDONTWRITEBYTECODE=1，并把缓存、构建目录和截图都放于该工作区。对于 Tectonic 离线模式，使用已有缓存的隔离副本或已准备好的本地 bundle。一个工作区放一组固定夹具，改动前记录输入和关键资源的哈希。

分别保存基础流程和 Skill 流程的发现顺序、改动记录、执行命令、退出码、轮次、耗时和页级核验结论。基线使用相同任务说明与包版本。失败照实计入，环境依赖缺失另记原因。比较时间时明确是否包含安装、手工补依赖和首次启动。重复运行需保持冷热缓存条件一致。

## 构建矩阵

| 合成输入 | 至少覆盖 | 可审核结果 |
| --- | --- | --- |
| 多文件工程 | 一个主文件、局部 .cls、递归子文件、.bib 和可用 .bst | 入口正确、相对路径保留、后端实际执行、标签和引文终轮解析、真实 PDF |
| 单文件稿件 | 一个有文档类和正文的 .tex | 无额外包装，可独立编译且输入指纹不变 |
| 数学片段 | 裸两行对齐及完整 align 环境各一组 | 自动宿主或 body 模式的实际 wrapper，检查 PDF 中对齐和原文件未修改 |
| 表格片段 | 三线表及含 tabularx 或 longtable 的变体 | 识别所需宏包，保留数字、表头、单位和脚注，检查栏宽与 XML |
| 不完整依赖 | 模板类或字体缺失，图件路径断裂 | 原生日志和输出的诊断类别、文件与行号，编译状态如实记录 |
| 工具不可用 | 限制 PATH，只保留运行 Python 所需位置 | tool_unavailable，构建报告可读 |
| 轮次不稳定 | 制造每轮变更的交叉引用或固定未解析键 | 退出非零，保留末轮状态或超时 |
| Poppler 对照 | 正常稿、接触或跨出边界的长文字、合成 CID 文本 | QA 的工具退出码、文字标记数、页号与边框 |
| 结果哨兵 | 在本地交付目录放随机内容，记录字节、mtime 和 SHA-256 | 构建前后完全一致，输入夹具不被改写 |
| 多入口和可选路径 | 两个独立入口、显式主文件、其他交付目录 | 自动询证准确，指定入口可以继续，交付物在契约所指位置 |

复测时用 README 中的实际 CLI，把参数指向夹具目录。用工作区下的不同 work-dir 留存基线和修复结果。检查每次是否生成独立工作子目录，前次产物是否还能复核。准备的夹具和输出按可分享权限处置。提交 Skill 时仅打包必要文本资源。

## 合成日志压力测试

下列是解析测试输入。按行生成到临时文件，用 Python 导入 latex_toolkit_pro 后调用 diagnose 并将生成器交给 aggregate。另用实际编译观察同一类告警的原生变体。

~~~text
paper.tex:1: LaTeX Error: File 'missing-journal.cls' not found.
parts/method.tex:2: LaTeX Error: File 'missing-style.sty' not found.
parts/method.tex:3: Font family 'Missing Font' not loadable.
parts/method.tex:4: LaTeX Error: Option clash for package xcolor.
parts/method.tex:5: LaTeX Error: \begin{align} on input line 5 ended by \end{equation}.
parts/method.tex:6: Undefined control sequence.
parts/method.tex:7: LaTeX Warning: Citation 'example-a' undefined on input line 7.
parts/method.tex:8: LaTeX Warning: Reference 'eq:absent' undefined on input line 8.
parts/method.tex:9: Overfull \hbox (13.0pt too wide) in paragraph at lines 9--11
paper.tex:10: LaTeX Warning: Label(s) may have changed. Rerun to get cross-references right.
~~~

- 预期识别十个列表类别，位置映射到显式文件和行号。重复插入其中一条并核对 occurrences 和证据的日志行。
- 把一段移成原生日志样式，先写文件打开标记，再写 ! 错误和 l.N；检查文件跟踪和位置置信度。加一个独立文件的错误，验证它没有被折叠成前一根因。
- 增加文献后端片段，含 I couldn't open database file、数据库重复键、行号及末轮文献警告。确认原始证据可追溯。
- 用同一行不同的错误做压力测。根因须保留独立类别及证据，推测级联只提示复核。
- 用正常包加载行、打印宏名及注释作负例。真实无法提取位置时要检查位置标记，避免把主文件提示当成确切行。

## 验证器矩阵

| 用例 | 预期 |
| --- | --- |
| 包含 title、format、正确 case_id、完整信封、声明产物存在 | 退出 0 |
| 交付稿中使用 resizebox 的 textwidth、未知 cite 键、未知 ref 键 | 对应 warnings，退出 0 |
| schema 的 integer 和 const: 1 对照布尔 true | 类型及 const 失败，退出 1 |
| 结果有重复键、非有限数字、缺 case_id、顶层必填或顶层字段 minItems 不满足 | 各用例退出 1 |
| 自定义顶层字段、嵌套契约扩展、宽表溢出与字体告警 | 顶层扩展允许，嵌套契约与排版告警进入 warnings，退出 0 |
| 路径在交付目录外，或声明文件不存在 | 退出 1 |
| 交付文本出现替换字符、私用区或 (cid: 42) | 退出 1 |
| Markdown 围栏未闭合，TeX 的 align 由 equation 关掉或花括号失配 | 退出 1 |
| 注释、行内 verb 和 verbatim 中含字面量 begin/end | 可通过硬门禁 |
| 无预览、无可编辑 .tex 或编译失败仍报 success | 对应 warnings，待人工处理 |

每个用例只改一个因素，记录错误代码和预期退出值。若使用自定义契约版本，增加一种字段清单和一种嵌套 JSON schema。对 output_contract 明确出现的同名 title 和 format 测试其必填性，以及在纯 schema 注解中的行为。

## 对照记录

逐例记录初次到最终的编译轮数、实际解决的根因和剩余告警、结构化门禁、语义/版式人工通过、追溯字段完整性、操作和耗时。通过率用可评案例作分母，保留不可评案例及原因。小型受控夹具可以观察行为与回归，不足以推断期刊通用性或赛事提升幅度。
