---
name: latex-authoring-compiler
description: 适配期刊或学位 LaTeX 模板，精修多行公式、三线表和宽表，定位级联编译报错并验证可编辑交付。
---
# LaTeX 写作与编译 v4

## Harbor 四步节拍

在 64 次模型请求、900 秒内完成。工作在 `/app/work`，最终产物在 `/app/output`。

1. 读取 `/input/case.json`、`/input/task.md` 和实际材料。运行一次构建器，先看 `contract_summary.json` 与 `build_manifest.json` 的首轮根因。省略 `--source` 时从案例文件所在目录选入口，有多个工程入口时显式传 `--source` 和 `--main-tex`。无引擎时用 `static_diagnostics` 和依赖索引继续编辑。
   ~~~sh
   python3 /skills/weekly-skill/scripts/latex_toolkit_pro.py
   ~~~
2. 按模板、公式、表格、引用和编译根因分组修复。边修边保存可编辑阶段稿和实际状态。数字、公式、图表、引文和关键论断定位至来源文件及行、页或单元格。记录材料缺失、来源冲突与待确认项。
3. 对最终修改重新构建并打开 PDF/PNG。按案例命名将可编辑 `.tex` 工程、已验证的 PDF 和实际要求的其他产物放入 `/app/output`。由 Agent 写入 `result.json`，保留原 `case_id`、`output_contract` 所要求的字段、`status`、`sources`、`uncertainty` 和 `change_records`。可交付范围和状态必须匹配真实证据。
4. 保存后执行验证器。修复 `errors[]` 并重验，逐项复核 `warnings[]`。报告 `status="success"` 表示硬门禁通过。只有核实内容、模板、构建及交付契约后，Agent 才将结果本身标为成功。
   ~~~sh
   python3 /skills/weekly-skill/scripts/verify_latex_pro.py
   ~~~

构建器可从保护目录读取实际案例材料，构建报告与预览写入工作区。选择预览目录时同样避开输入与交付目录。独立运行可用可写工作路径以及显式案例文件。需要交付的预览由 Agent 从工作区复制，路径按案例约定写入结果。输出结构、工具要求和状态详见 [运行说明](README.md)。

## 期刊、会议和学位模板适配

- 先确定是完整工程、独立稿件还是公式/表格片段。查主文件的文档类、开文档位置、前置页、相对输入、图件和参考库。多个入口时以任务规定为准，用 --main-tex 指定。只有片段时记录预期宿主和原行号。
- 目录输入保留项目结构。直接传单文件可追踪静态依赖。片段宿主位于隔离工作区，原片段可重新插回模板。需要重现宿主宏时给出来自实际模板的 --host-preamble。
- 从 `build_manifest.json` 的 `source_files`、`dependencies`、`engine`、`backend` 和 `commands` 核对入口与构建配置。用 `build_dir`、日志路径和行号定位原始证据。遇到模板冲突时查对应排版范式。[排版与诊断范式](references/latex_rubric_and_patterns.md)

### 校对模板要求与迁移结果

- 先从样稿和 .cls 提炼版式约束。记录类选项、单/双栏、匿名模式、作者和单位接口、摘要位置、关键词、参考文献驱动、附录与声明位置。
- 将模板版本绑定源码或样稿指纹。用模板声明、字体配置和构建指令确定引擎。显式指定的引擎优先于自动探测。移植前先运行类自带的最小示例，确认空模板能产生 PDF。
- 逐组迁入标题、作者单位、摘要、正文、浮动体、参考文献、附录。每组结束复编译一次。类有原生接口时按示例调用，尤其检查 \maketitle 前后的摘要、通讯作者和篇题顺序。
- 核对作者排序、单位编号、电子邮件字段、ORCID 或匿名标识。材料缺失时在 uncertainty 中说明；只保留模板与任务允许的空位或占位符。
- 在模板已经加载宏包时，到类文件找首个加载点，核对选项能否兼容。确需预传的选项放在第一次加载之前。重名命令先换为局部、专用名称，避免改动公共命令的其他调用。
- 图表标题与 \label 跟随实际计数器。检查 \appendix 的编号、图表清单、声明顺序、图件路径和双栏跨栏权限。宽度优先取当前位置的 \linewidth。
- 有要求时用当前模板指定的 \bibliographystyle 或 biblatex 选项。检查所有引用键、引用位置、参考条目、样式与最终编号。保留要求提交的 .bib 和合法配套文件。
- 类或字体缺失时按依赖图核实实际文件、版本、大小写与加载位置。可做通用宿主的诊断性试编译，并记录它仅验证的范围。验收仍以指定模板编译证据为准。
- 将可编辑 .tex 与合法依赖交付到案例指定路径。源码与诊断区分源文件和构建中间件。不要把临时片段宿主当作稿件内容。

- 将模板提供的页面尺寸、字号、页边距和栏距与实际 PDF 比较。模板使用原生钩子时优先走原生选项。
- 检查实际图件大小、图中文字、宽度参数和标题标点。区分跨双栏图件与单栏图件，观察分页后是否仍与首次引用相邻。
- 对文件名和引用路径检查大小写。移动根文件后查每条相对输入路径、图件搜索前缀及 BibTeX 样式文件。
- 发现只有 PDF 样稿时，记录能够直接观察的版式；来源不含类文件时把准确模板复现列为待确认项。

## 多行公式、对齐、编号与字形

- 为每个公式确定左式、运算符、右式、变量定义、单位、取值域、条件及引用编号。迁移前锁定这些要素，并在改动记录中定位源公式与目标行。
- 多个需要各自引用的等式用 align，把 & 放在关系符前。一条长推导跨行且共享一号用 equation 加 split。嵌在外层显示式中的局部对齐用 aligned。单条长式无需共同对齐点时考虑 multline。
- 对齐点应表达数学关系。延续行显式提供等式或运算符的正确间距，例如 \mathrel{} 或 {}+。每行标签与计数器绑定清楚，使用 \notag 时同步核对引用。
- 避免在 \[...\] 内再嵌入 align，或在数学环境中叠加行内 $。用 \text{...} 表示条件说明，用 cases 表示分段分支，并逐行检查条件方向和等号。
- 用 \eqref 生成括号编号，校对正文指向、公式旁的符号定义、跨节或附录引用及 subequations 的父子号。任何重编号都核对正文、图注和表注。
- 按期刊对量和单位的规范处理正斜体。变量及变量性下标通常用数学斜体，描述性标签用 \mathrm 或 \text，函数用 \sin 或 \operatorname，单位用已加载的 siunitx 或模板要求的正体写法。
- 区分增量和微分、样本标签和索引、向量与标量、转置与指数、算子与普通乘积。模板对 \mathrm{d}、常数 e、i、粗体和希腊字母有指定时从其规范，并保留物理意义。
- 对比符号表和正文首定义。重点检查负号、上下标括号、绝对值与范数、区间闭开、重复变量以及多行拆分前后运算优先级。数值、符号或条件变更逐条绑定来源。
- 检查公式在实际栏宽内的行尾、编号碰撞与字号。可在关系符或主加减处分行。改稿后用 PDF 页码和公式标签复核，不能仅凭文本提取判定数学字形正确。

- 重读拆分点附近的分母、根号覆盖与正负号。\left 和 \right 必须在同一数学组配对，跨行用匹配的固定尺寸 \bigl/\bigr，或按各行语义配成 \left(...\right. 与 \left....\right)。内部布局用 aligned 再整体加定界符时，复查对齐点与编号。
- 单号推导可以用下面的结构。延续行开头的空组保留二元运算符间距。

  ~~~latex
  \begin{equation}\label{eq:derivation}
    \begin{split}
      a &= b+c+d \\
        &\quad {}+e+f
    \end{split}
  \end{equation}
  ~~~

- 如果仅有片段，先验证其局部语法。宿主另有编号与自定义宏时应补一次集成构建，并对比编号和引用。

## 三线表、宽表与跨页

- 冻结表头、单元格、列单位、脚注、缺测值和精度。按行列定位所有数据，核对合并表头覆盖的列数与 \cmidrule 的区间。
- 模板允许时用 booktabs 的 \toprule、\midrule、\bottomrule，加 \cmidrule 表达组列。依据模板调整规则的间距，避免把网格竖线、重复 \hline 和 booktabs 混用。
- 以表格实际落点的 \linewidth 估算可用宽度。数值列先保留符号位、最宽整数、精度和指数，文字列承担可换行内容。给窄列短表头，单位放在表头或表注，并保留含义。
- 单栏使用 tabularx 的 X 列分配剩余空间。给文本列配置 \raggedright\arraybackslash 或模板原生列型。按格检查换行后的行高、段落对齐、可读性和脚注锚点。
- 使用 siunitx 的 S 列时用最宽数据的符号位、整数位、小数位与指数设 table-format。表头或材料已有的缺测符号用 \multicolumn 或保护内容的模板写法。检查正负数、有效位、指数和不确定度的对齐。
- 下面的列声明展示文本列换行和数值列对齐，表体应填原始材料。

  ~~~latex
  \begin{tabularx}{\linewidth}{@{}>{\raggedright\arraybackslash}X S[table-format=-2.3]@{}}
  \toprule
  {Metric} & \multicolumn{1}{c}{Value}\\
  \midrule
  % Insert source rows here.
  \bottomrule
  \end{tabularx}
  ~~~

- 宽表按顺序尝试可读的换行、列宽分配、缩减重复信息和适度模板许可的列间距。横跨双栏先核对 table* 和版位规则。仍放不下时根据案例许可评估拆表或横向页。
- 长表用 longtable 的首表头、续表头、续表尾和总尾，核对跨页断点和重复单位。避免把 longtable 放进 table 浮动体。双栏下先查类是否支持所选跨页方案。
- 用以下骨架核对首表头、续表头与两个页尾。Caption 和 label 仅在首表头定义，续页沿用单位及列定义。

  ~~~latex
  \begin{longtable}{@{}p{.58\linewidth}p{.32\linewidth}@{}}
  \caption{Caption from the source}\label{tab:continued}\\
  \toprule
  Description & Value with unit\\
  \midrule
  \endfirsthead
  \multicolumn{2}{@{}l}{\tablename~\thetable\ (continued)}\\
  \toprule
  Description & Value with unit\\
  \midrule
  \endhead
  \midrule
  \multicolumn{2}{r}{Continued on the next page}\\
  \endfoot
  \bottomrule
  \endlastfoot
  % Insert source rows here.
  \end{longtable}
  ~~~

- 仅在许可且字号仍可读时使用局部缩放。涉及 \resizebox 时验证图文比例、边距和读者可读性，并记录理由。
- 将 overfull_hbox 对应到表、公式、段落或标题的原行。改动后同时核对栏宽和整页边缘，以及行数、列数、所有单位、脚注、续表头和正文引用。

- 宽度预算包含各列自然宽度或 p/X 列宽、每列两侧的 \tabcolsep 以及自定义列间材料。@{} 可移除外侧填充。调整 \tabcolsep 时用局部分组，重算合并表头及脚注占用，在真实浮动位置核对 \linewidth。
- \multicolumn 会覆盖该格的原列格式。检查居中表头对齐线、数值列小数点及合并单元格后的行走向。
- 检查表题位于模板要求的上方或下方。改浮动位置后重新检查 \label、引用编号和表目录。

## 根因次序与多轮收敛

- 出现缺类、缺包、缺字体时先还原依赖。查诊断中的 file、line、location 和原生日志。如果位置是 main_hint，用源文件与失败 token 核实具体归属。
- option clash 时找到首次加载的类或包和后加载的导言区。记录选项来源，按模板允许的方法前置选项。编译后检查链接、字体、标题和交叉引用。
- 环境失配先从报错处回看开始环境与被 \input 的文件边界。定位提前闭合的大括号、丢失的 & 或 \\、缺 \end、嵌套显示数学、漏写 \endgroup。
- undefined_control_sequence 对照日志的 l.N 和宏展开。先确认宏来源、大小写、转义、引擎和加载顺序；同一输入附近的后续缺括号、断言或 Emergency stop 作为待验证的级联线索。
- 按每个独立根因修复并重跑。查看聚合记录中的 possible_cascade_from、相邻日志与其他文件的独立错误，保留仍复现的告警。
- 先让 TeX 生成 aux 或 bcf。以实际控制文件触发 BibTeX 或 Biber，再至少两轮 TeX，核对 .aux 等摘要和末轮告警。Tectonic 走内置轮次及 BibTeX，按最终日志验证。
- 未解析引用优先查键和本轮后端日志。交叉引用核对 label 与作用域，尤其子文件与浮动体。重复标签先定位两处声明，修改时同步所有引用点。
- 对工具缺失、超时、后端失败、依赖缺失和未收敛，保留原始证据与已完成的编辑。按任务要求区分环境障碍、待核验项和内容缺口。
- 复编译最终源码。检查最终构建的 source_files 指纹确实覆盖交付版本，记录实际命令、引擎、关键包、字体来源、后端和轮次。检查 change_records 能逐项追回原始材料。

- 如果只有 PDF 且缺可编辑原件，从任务明确提供的内容创作可编辑稿件，记录重建与原始文件身份。

## PDF 与 PNG 复核

- 用 `pdf_qa.json` 核对 pdfinfo 页数、pdftotext 的乱码线索、pdftohtml 的文本盒出界与 pdffonts 的字体嵌入情况。构建日志中的 missing_font、font_warning 和 overfull_hbox/vbox 分别定位字形替代或版芯溢出。
- 打开命中的 PNG 和受改动影响的首尾页，确认实际渲染页码与 PDF 页序一致。页眉上的印刷页码可能不同。找不到源码行对应的页时，先用 PDF 文本或相邻标题定位，再打开该页。
- 构建默认渲染前五页。关键位置在范围以外时，对同一版 PDF 用 `pdftoppm -f N -l N -r 144 -png INPUT.pdf PREFIX` 取物理页。对长表检查首次出现、至少一个跨页断点、最后一页和最宽数据行。必要时提高 DPI 核对上下标和细横线。
- 页边界几何仅覆盖可提取的文本。放大核对栏间距、表格右沿、页脚、公式编号碰撞、分隔符和图形文字。用源值、公式标签和物理页号记录人工复核。
- 从日志的文件、源码行和超出点数回看实际类及局部宽度。按根因重排后，以相同物理页或相同段落的位置对照前后图。接受的局部告警需记录其范围和理由。
- 从最终构建目录取 PDF 及需要的预览，从已核对的快照取可编辑工程。用指纹确认源码与 PDF 属于同一轮，保留相对输入、活跃的引用资源及交付所需的图件。保留命令和关键诊断供复验。

## 结果 JSON 示例

用原契约核实类型、嵌套值和状态枚举，依据任务文本和材料消解引擎或路径冲突。构建待验证时记录缺失条件和可用的阶段产物。

**示例 / Illustrative Example。** 下列标识、源位置及构建状态为占位。示例契约要求 `title`、`format`、`compilation_summary` 和 `artifacts`。实际运行依据原契约填值及列出真实文件。配套输入及调用见 [最小示例](examples/minimal_example.md)，回归矩阵见 [本地自测](references/self_eval_benchmark.md)。

~~~json
{
  "case_id": "illustrative-latex",
  "status": "partial",
  "title": "Illustrative alignment",
  "format": "latex",
  "sources": [{"source_id": "draft", "location": "source/paper.tex:5-15"}],
  "uncertainty": ["Illustrative placeholder for pending build verification."],
  "change_records": [{"target": "paper.tex:5-15", "source_id": "draft", "action": "Reflowed equation and table."}],
  "compilation_summary": {"status": "pending", "engine": null},
  "artifacts": [{"path": "paper.tex"}]
}
~~~
