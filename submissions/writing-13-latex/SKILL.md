---
name: latex-authoring-compiler
description: 依据原始材料生成或精修可编辑 LaTeX，适配期刊、会议及学位模板，核对公式、表格与引用，定位编译根因并交付可复现的源码和 PDF。
---

# LaTeX 写作与编译

读 `/input/task.md`、`/input/case.json` 和实际材料。确认写作动作、指定模板、输出路径和原始 `output_contract`。在 `/app/work` 内准备草稿，先保存可用的阶段稿及如实标注的结果，再按 64 次请求、900 秒预算增量完善。

先运行 `PYTHONDONTWRITEBYTECODE=1 python3 /skills/weekly-skill/scripts/latex_toolkit_pro.py`。从 `/app/work/compile_diagnostics.md` 取首批独立根因，从 `build_manifest.json` 查源指纹、依赖、轮次和 PDF 检查。入口有歧义时用 `--source` 和 `--main-tex`。按缺类或缺包 → 环境与括号 → 跨栏公式与宽表 → 文献后端及交叉引用的顺序收敛。修改实际稿件后重编译，最终运行加 `--pdf-stdout`，由调用方把该次 PDF 保存到工作区。

将可编辑工程、已经核对的 PDF 和案例要求的配套产物交付到 `/app/output`。写好结果后运行 `PYTHONDONTWRITEBYTECODE=1 python3 /skills/weekly-skill/scripts/verify_latex_pro.py`。命令、状态与路径覆盖见 [运行说明](README.md)。

## 迁移模板并固定出处

- 先确定输入是完整工程、单稿还是片段。从题目指定的类和可编译样稿找根文件、前置页、图件目录、引用后端和附录入口。目录即构建上下文，多入口时选择任务指定的主文件。只有片段时用 `--fragment-mode` 和来自实际模板的 `--host-preamble` 做局部诊断。
- 给每条关键论断、数值、符号、图表和引文留实物锚点。源稿指文件和行，原文 PDF 指物理页及表图编号，数据指列、行键和单位。引用同名实验或不同稿件版本时先对齐版本、对象与统计单位。材料冲突按证据记录两处位置和受影响的交付项。
- 在类文件和官方样稿中核对类选项、匿名或终稿模式、字号、纸张、栏数和封面顺序。先编通模板最小样稿，再迁入内容。将类标识、`\ProvidesClass` 版本、指定引擎和本地配套文件绑定到同一基线。只有成品 PDF 时，把可测的版式与待取得的原生模板分别落实到记录。
- 根据类原生接口填标题、作者、机构、通信和脚注。检查作者次序、单位上标、通讯符号和邮件所属人。常规 article 把摘要放在 `\maketitle` 之后，部分会议类先收集摘要、关键词或版权信息再生成首页。沿样稿的顺序生成首页并回看脚注、匿名信息、双栏起点和摘要是否落在预期位置。
- 把正文按章节迁入，保留旧源定位并先沿用原有标签。更新标题、短标题与目录时检查书签和页眉。进入 `\appendix` 后复核节、图、表、公式计数器及正文引用。声明、致谢、参考文献和作者信息按类的钩子排布。
- 包选项冲突时先定位类和导言区的首次加载点。能用类选项时从类接口配置，允许传包选项时把 `\PassOptionsToPackage{选项}{包}` 放到首次加载前。类中已设置的版芯、字体、标题与链接样式由其公共接口控制。对新宏用稿件专用名称和局部分组，查看最终链接、书签与字体。
- 区分输入编码、数学字体、正文 CJK 字体和 PDF 字体映射。传统英文稿先按模板用 pdfLaTeX。出现 `xeCJK`、`\setCJKmainfont` 或指定系统字体时核实 XeLaTeX 路径和字库。Unicode 类依文档允许的引擎执行。记录字体家族或文件、字体版本及合法的替换条件，切换引擎后核对字形和断行。
- 依赖文件保留真实相对布局，检查文件名大小写、路径中的空格及子文档入口所处目录。将 `.tex`、所需 `.bib`、允许随稿分发的类或宏包、图件及其源定位一起交付。编译和归档使用同一套相对路径。

## 多行数学、编号与语义

- 先抄全原式的左右项、关系符、取值域、单位与定义位置。复核负号、分母作用域、指数、微分、下标花括号及条件取等。拆行之前确定同一长式中哪些行共用一个编号，正文需要直接指向哪些行。每条数学内容的改动在 `change_records` 记录原式位置和理由。
- 多个可单独引用的关系用 amsmath 的 `align`，通常把 `&` 放在关系符前。长推导共用一号用 `equation` 配 `split`，内嵌子对齐块用 `aligned`。单式无共享对齐点可用 `multline`。外层显示数学由当前环境负责。用 `\notag` 控制未引用的中间行并回查旧标签。
- 续行优先选外层等号或加减号。必要时用 `{}+` 恢复二元运算符间距。用 `cases` 对齐表达式和条件，以 `\text{...}` 排文字；核对分段区间、空缺和重叠。按源式意义选择 `\cdot`、相邻乘积、点乘和矩阵乘法。
- `\left` 与 `\right` 在同一数学组内成对。长式跨行时可用对应的 `\bigl`、`\bigr`，或使用成对的不可见点定界符完成各行。将 `aligned` 放入一对外部括号时，复查内部符号、分式高度与外部编号在栏内的位置。
- 数学变量和变量性下标通常用斜体。名称性下标视规范选 `\mathrm` 或 `\text`，函数名用 `\log`、`\sin` 或 `\operatorname`。量和单位采用模板指定的 siunitx 接口或正体单位，核对数值与单位间距。向量、矩阵、转置、差分、常数和微分按学科及模板的符号约定逐处对照。
- 用 `\eqref{eq:...}` 引公式，以组标签和行标签区分 `subequations` 的父号与子号。迁移完成后从正文实际引用跳到对应式，核对改页或改节后编号及附录前缀。标签放在计数器已生效的位置，避免从无编号的行引用来自上一式的号。

~~~latex
\begin{equation}\label{eq:balance}
  \begin{split}
    z &= x-y \\
      &= 3-1 .
  \end{split}
\end{equation}
~~~

- 双栏公式在所在列的 `\linewidth` 上检查最长行、分式、编号和行间标点。若公式只在单栏预览通过，打开双栏最终页核对等号、括号边界和编号留白。模板提供跨栏数学环境时核对适用版位和编号，裁切或字体过小则继续按语义拆分。

## 三线表、宽表与浮动体

- 固定每行对应的对象、版本、数值、单位、有效位和缺测标记。用表注说明统计口径、符号和分母；单位换算拿源数值复算，并把舍入放在显示阶段。零值、未测与不适用各有来源。迁移后逐行核对表头分组与跨列覆盖宽度。
- 按模板选择 booktabs 的 `\toprule`、`\midrule`、`\bottomrule` 和分组 `\cmidrule(lr){i-j}`。合并表头用 `\multicolumn`，记住它会替换该格原列型及列边界。核对表头、组线、首列、脚注和列内文本的垂直间距。
- 列宽用实际插入位置的 `\linewidth`。先扣去数值列自然宽度、`\tabcolsep`、列间材料和脚注空间，再分配文本列。边缘可用 `@{}` 去掉外侧空白。窄列保留简短表头，长描述用 `tabularx` 的 `X` 列，按需用 `\raggedright\arraybackslash` 控制换行并恢复行尾命令。
- 数值列用 siunitx 的 `S[table-format=...]` 按最大整数位、小数精度、符号和指数设置预算。标题可用 `\multicolumn{1}{c}{...}` 避开数字解析，缺测与括号不确定度采用模板支持的写法。核对负值、小数点、最宽一行和合并表头对齐。业务精度保留在底表，显示精度只作用于最终表格。
- 溢出先改断行、列分配、表头和局部 `\tabcolsep`。两栏通栏用类支持的 `table*`，查看首次提及顺序、顶部版位及前后页提及点。仍超宽时按案例允许拆表或横向排版。若许可局部缩放，则核对字号、线宽、脚注和原版可读性。
- 长表用 `longtable` 的 `\endfirsthead` 和 `\endhead` 定义第一页及续页表头，再用 `\endfoot` 和 `\endlastfoot` 分配续页及总尾。首表头放 caption 与 label，续页重复单位及列名。直接放在正文页列流中，双栏选模板提供的单栏页或跨页方案。实看首次出现、一次断页及最终一页。
- 图表编号以模板的 `\caption` 与计数器为准，`\label` 随后绑定。在 minipage、双栏浮动体和子图中取当前位置列宽。保留源图图例、轴单位、比例和图注。编辑后复核最右列、公式号、浮动体引用与页脚在物理页中的位置。[局部排版与日志范式](references/latex_rubric_and_patterns.md)

## 消除独立根因并收敛引用

- **先恢复环境。** 缺类、包、字体和图件时，查 `diagnostics` 的位置、消息和 `dependencies` 的目标。确认模板声明及版本，区分项目配套文件和发行版提供的资源。检查首次加载点、相对目录和大小写。主文件提示用来回查导言区和调用位置，原生报告的文件行号优先。
- **再修 TeX 结构。** 从首个独立错误回看 `\begin`、`\end`、组边界、漏写的 `&` 或 `\\`。TeX 报告的行常是读到错误的位置。遇到 runaway argument 时向前找未闭合参数。遇到 undefined control sequence，定位触发 token，检查源宏定义、包、条件分支和引擎。完成一组修复就复编译，保留仍能重现的独立错误。
- **随后回到版芯。** 按 `overfull_hbox` 的 `overflow_pt`、文件和行定位最长公式、宽表、URL 或段落。对会撞栏、压号或裁切的项目先重排。对小幅告警以实际页可读性和模板门槛裁决。underfull、字体替换或孤行有任务要求时逐项回到对应页面确认。
- **最后查编号与文献。** 对齐 `\cite` 和源 `.bib` 的键、作者、题名、日期、页码及 DOI。核对来源真实存在，保留当前模板指定的 bst、natbib 或 biblatex 样式。区分引文不存在、已有条目键误拼、库未加载及运行后端错误。用 `\nocite` 时说明案例是否要求显示未引用条目。
- 首遍 TeX 生成 `.aux` 或 `.bcf`。传统 BibTeX 按 `.aux` 的条目、库和样式声明运行；biblatex 通常从 `.bcf` 调 Biber，模板指定 `backend=bibtex` 时随之调整。后端运行后至少两轮原生 TeX，直至控制输入和辅助摘要稳定。Tectonic 用内置轮次和 BibTeX，Biber 工程选择兼容的独立 TeX 引擎。
- 查看最终未解析键、重复标签、`??`、rerun 告警与参考文献列表。旧辅助文件曾来自其他引擎、模板或文件名时，使用干净构建比对最终编号。逐条抽查正文中曾失败或改名的标签，注意被包含文件、浮动体和附录的计数作用域。静态扫描给出字面候选，渲染和最终日志决定实际状态。
- 把入口、类和宏包版本、字体、引擎版本、后端、命令和轮次与最终源码指纹对应。指定引擎或资源不可用时先交可编辑的已完成稿，记录失败诊断、受影响产物和复现时需要的具体文件或环境。通用宿主的成功可作为片段语法证据。

## 回读 PDF 并完成交付

- 用 `pdf_qa` 读物理页数、可疑字形数和越界文本盒。越界坐标描述提取文本相对物理页边缘的位置。列内碰撞及非文字图形则回看原页。工具缺失或提取失败时记录实际覆盖范围，页数未知时保留未知值。
- 结合变更和告警选页检查。通常查看首页、命中的公式或宽表、长表断页和参考文献页。用提取文本定位节标题，按 PDF 物理页号检查，印刷页号可以另列。逐页核对负号、上下标、括号、公式编号、最右列、横线末端、链接和可搜索的关键文字。
- 从最终源码版本生成 PDF。按清单 SHA-256 对应保存的 PDF 与入口、改动章节、活跃的引用资源和必要图件。目标模板和约定产物均完成，内容与来源核对通过，且构建和核查支撑时，把结果设为 `success`。依赖或材料缺口影响目标交付时，设为案例允许的 `partial` 并写明可用范围。
- 在 `result.json` 保留原 `case_id`、契约字段与 `status`、`sources`、`uncertainty`、`change_records`。用输出目录内的实际相对路径登记产物。校验报告的 `success` 表示保存结果过硬门禁，按原案例继续处理 `warnings[]`。案例要求与复验方法见 [最小调用示例](examples/minimal_example.md) 和 [复验参考](references/self_eval_benchmark.md)。

## Illustrative Examples

### Example A — success

示例契约要求 `tex_path`、`compiled_pdf_path`、`compilation_summary`。示例工程的本地离线构建使用随稿的演示类，公式编号、单位和两页 PDF 已核对。

~~~json
{
  "case_id": "illustrative-balance",
  "status": "success",
  "tex_path": "paper.tex",
  "compiled_pdf_path": "paper.pdf",
  "artifacts": [{"path": "balance.tex"}, {"path": "illustrative.cls"}],
  "compilation_summary": {
    "status": "compiled", "entry": "paper.tex", "class": "illustrative.cls",
    "engine": "tectonic", "engine_version": "Tectonic 0.17.0", "backend": "none",
    "tex_passes": 2, "backend_runs": 0, "page_count": 2,
    "unresolved_citations": [], "garbled_text_count": 0, "outside_page_bounds_count": 0
  },
  "sources": [
    {"claim": "平衡式与关系符", "path": "project/balance.tex", "anchor": "1–4"},
    {"claim": "列单位与原始表格行", "path": "project/paper.tex", "anchor": "14–21"}
  ],
  "uncertainty": [],
  "change_records": [{"target": "paper.tex / eq:balance", "action": "保留原式与标签，对齐两行并核对正文编号。"}]
}
~~~

### Example B — partial

示例契约同上，允许环境受阻时 PDF 路径为 null。可编辑稿已保存，指定模板依赖缺失。

~~~json
{
  "case_id": "illustrative-template",
  "status": "partial",
  "tex_path": "paper.tex",
  "compiled_pdf_path": null,
  "compilation_summary": {
    "status": "build_failed", "entry": "paper.tex", "engine": "tectonic",
    "reason": "LaTeX 找不到指定的 lab-report.cls", "location": "paper.tex:1"
  },
  "sources": [{"claim": "必须使用指定模板", "path": "task.md", "anchor": "第 1 行"}],
  "uncertainty": ["取得 lab-report.cls 及其配套文件后需复验首页、编号和 PDF。"],
  "change_records": [{"target": "paper.tex / eq:balance", "action": "保存已校对的公式与原始标签。"}]
}
~~~
