# 模板、公式、表格与编译排查范式

按任务关注点查阅相应章节。示例使用中性符号和任意数据说明排版。把实际内容、字段与版本取自本案材料。

## 模板移植工作表

| 检查位置 | 从原始材料取得 | 迁入后检查 |
| --- | --- | --- |
| 文档类 | 实际 .cls、选项、发行日期、样稿 | 引擎、页边距、单/双栏、版头、字体、书签 |
| 前置材料 | 标题、短标题、作者列表、单位、摘要、关键词 | 次序、空字段、作者索引、通讯作者、匿名模式 |
| 正文结构 | 标题级别、原图表名与编号、引用对象 | 计数器、分栏、跨栏、编号和表格续页 |
| 后置材料 | Bib 库、样式、致谢、附录、许可与声明 | 样式、标签锚点、声明位置、缺失字段状态 |
| 复现环境 | 包清单、引擎、字体来源、样稿提交规约 | 命令、实际日志、必需附件与授权 |

### 首个加载点决定选项

~~~text
主文件在 documentclass 前传入已确认的选项
  → 文档类 LoadClass / RequirePackage
     → 基础类及其依赖在首次加载时读取选项
  → 主导言区加载需要的新包
  → 按类与包的次序加载链接及引用辅助包
  → 用正文样例检验计数、字体和链接锚点
~~~

先用源码或原生日志找第一次加载。若类已加载 xcolor，后续自带选项的 usepackage 可能触发 option clash。保留模板指定的驱动和色表，确认能否在类加载前使用 PassOptionsToPackage。若类提供类选项或 setup 钩子，走该接口，并比较样稿编译结果。

~~~latex
% Illustrative placement. Check whether the option is allowed by the actual class.
\PassOptionsToPackage{table}{xcolor}
\documentclass{article}
\usepackage{xcolor}
~~~

| 组合或线索 | 首要核对 | 建议验证 |
| --- | --- | --- |
| amsmath 与数学字体包 | 类是否已加载 amsmath、支持的字号和引擎 | 多行公式、粗体向量、上下标、公式号 |
| mathtools 与 amsmath | mathtools 会加载 amsmath，先确定 amsmath 选项 | 公式标签、对齐和分隔符 |
| unicode-math 与 fontspec | XeLaTeX/LuaLaTeX 的字体配置及字体授权 | 符号、粗体、希腊字母、编码和 PDF 提取 |
| ctex 与 xeCJK | 类或 ctex 已装载的设置和实际字体 | 中英混排、前置页、行距、缺字告警 |
| graphicx 与 xcolor | 类选择的驱动和适用选项 | 图件、表格底色、路径和页边 |
| array、tabularx 与 siunitx | 列型重定义和表头保护 | X 列段落、S 列正负号、小数点和指数 |
| booktabs 与 longtable | 横线间距及首尾块 | 续页表头、行断点、跨栏限制 |
| natbib 与 biblatex | 实际引文驱动及模板样式 | 引用宏、后端、.bbl、文献编号 |
| hyperref、cleveref 与引用包 | 模板指定次序。通常先链接驱动再加载 cleveref | 公式、图表、附录链接和书签 |
| geometry、caption、titlesec 与强版式类 | 类的布局接口与样稿要求 | 页码、标题、图表题注和边距 |
| fontenc/inputenc 与 Unicode 引擎 | pdfLaTeX 编码路径、Unicode 字体路径 | 字形、连字、提取和搜索 |

把版头和文献适配独立出来。前置材料完成真模板构建后，再迁入正文。遇到重复声明，比较两处调用的参数和导出宏。只定位到最终错误时，用最小样稿抽掉正文建立可观察的加载链。用 .log 的 Document Class 和 Package 声明或 .fls 佐证载入资源。

1. 前置页按样稿输入顺序排列。期刊要求摘要位于标题前时，检查视觉位置和源码调用。
2. 类选择匿名模式时，确认正文、致谢、PDF 元数据、图像水印及文件名满足任务要求。
3. 要求作者名或基金号时查实际材料。缺项进入 uncertainty，保留许可的占位或模板自然空位。
4. 题注之后写图表 label，方程行的 label 与编号行绑定。
5. 用实际宽度和单双栏选项核对长表或跨栏浮动体。
6. 为已迁移项目建立旧行号与新行号映射。拆分文件时附上新位置及来源身份。

## 数学环境与正斜体

| 结构 | 环境 | 编号与端点 |
| --- | --- | --- |
| 单个独立公式 | equation | 一个计数器，通常用 label 与 eqref |
| 多行共享关系符且各行可引用 | align | 每行独立编号，用 notag 排除省略行 |
| 同一公式跨行且共享一号 | equation 内 split | 在外层绑定标签 |
| 公式内部局部对齐 | aligned | 嵌在显示数学环境中，编号由外层处理 |
| 单条长式跨行 | multline | 首行左、末行右，中间按默认位置 |
| 无共同对齐点的多行式 | gather | 每行各自居中 |
| 分段函数 | cases | 两列是表达式与条件，外层决定编号 |
| 父子编号关系 | subequations | 父子标签分别绑定 |

~~~latex
% Illustrative. Requires amsmath.
\begin{align}
a &= b + c, \label{eq:first}\\
d &= \sin(\theta) + \operatorname{Var}(x). \label{eq:second}
\end{align}
\begin{equation}
\begin{split}
Q &= a+b+c+d\\
  &\quad {}+e+f.
\end{split}\label{eq:total}
\end{equation}
\begin{equation}
v = \begin{cases}
x, & \text{if } x \geq 0,\\
0, & \text{otherwise}.
\end{cases}
\end{equation}
~~~

检查第二行开头的二元运算间距、标点和说明文字。aligned 依赖外层数学模式。外层显示式和 align 叠加时，两个环境会同时试图建立显示数学。需要单编号时选 equation 加 split，或保留原模板接口。

~~~latex
% Illustrative placement of a varying index and a descriptive label.
x_i,\qquad x_{\mathrm{ref}},\qquad f(x)=\sin(x)
% Check font conventions against the target template.
\int_0^T f(t)\,\mathrm{d}t
% When siunitx v3 is available in the template.
\qty{3.0}{\milli\second}
~~~

检查变量、下标、希腊字母、单位和函数字形。变量性下标与描述性标签有不同语义。源材料规定常数、转置、向量或微分格式时，追踪其声明。PDF 提取可辅助定位字形异常，公式审阅以目标版面和源式为准。

| 回归点 | 源码 | 产物 |
| --- | --- | --- |
| 对齐 | & 前的关系符、行末换行、延续行运算符 | 同一竖线、标点和编号碰撞 |
| 括号 | 分组、范数、行间括号覆盖范围 | 分式、根号和上下标可辨识 |
| 初始值与定义域 | 源式与正文的相同限定条件 | 分段标签、条件边界和计算式一致 |
| 标签 | 计数器走在正确的一行 | eqref、式号、链接跳转 |
| 正斜体 | 变量表、计量单位或模板格式 | 变量、单位、函数及向量 |
| 断行 | 换行位置和对齐层级 | 栏宽、字距和下一段起首位置 |

## 三线表、可换行宽表和跨页

先列出每格的源位置、类型、对齐、精度和缺失约定。列设计先分固定数字宽度、短标签和伸缩说明列，再加横线和分组。按实际栏内的 linewidth 检查最宽行。内容、列间距和表头共同决定列宽，逐项改动便于追踪。

~~~latex
% Illustrative. Requires booktabs, array, tabularx, siunitx v3.
\begin{table}
  \caption{Illustrative measurements}
  \label{tab:illustrative}
  \centering
  \begin{tabularx}{\linewidth}{@{}l>{\raggedright\arraybackslash}X S[table-format=-2.2]@{}}
    \toprule
    Item & Condition & \multicolumn{1}{c}{Value (\unit{\milli\second})}\\
    \midrule
    A & Short description & 1.20\\
    B & A longer description with room to wrap & -11.00\\
    C & Missing by design in this example & \multicolumn{1}{c}{--}\\
    \bottomrule
  \end{tabularx}
\end{table}
~~~

- 多层表头用 \multicolumn 声明跨度，组线用 \cmidrule(lr){i-j}。核对列数和统计口径。
- 保留源精度。S 列 table-format 按实际最大范围估算。科学计数法、正负与括号误差需要相应字段宽度。
- 长字符串优先在自然分隔点换行，缩写与脚注要有读者可见的依据。减小 \tabcolsep 时限定分组，检查左右边距。
- 包主版本提供不同单位命令。模板已有 v2 时参考 \SI 或 \si 的现有风格，并在同一模板验证。
- 修改列或拆表后重新核对数据排列。跨表重复的单位、表题和引用编号仍要易读。
- 数据列存在混合量纲时，保留原单位信息，并检查相关口径的来源依据。

~~~latex
% Illustrative. Check longtable support and single-column mode in the target class.
\begin{longtable}{@{}lp{0.60\linewidth}@{}}
\caption{Illustrative continuation table}\label{tab:continued}\\
\toprule
Item & Description\\
\midrule
\endfirsthead
\multicolumn{2}{@{}l}{Table \thetable\ continued}\\
\toprule
Item & Description\\
\midrule
\endhead
\midrule
\multicolumn{2}{r@{}}{Continued on the next page}\\
\endfoot
\bottomrule
\endlastfoot
A & Example row\\
B & Example row\\
\end{longtable}
~~~

使用足够的合成行制造跨页，再看续页、重复标题、尾部、脚注和表目录。双栏模板的 table* 可处理跨双栏单页浮动。长表跨页可能需要类提供的单栏区段或专用环境。横向页需要核对方向、旋转标题、页眉和跨页规则。

## 十类常见失败及修复次序

| 类别 | 根因线索 | 第一处改动与验证 |
| --- | --- | --- |
| missing_cls | 首次 LoadClass 或 documentclass 指向的文件无法打开 | 恢复正式类、路径和版本，重编最小模板 |
| missing_package | 缺 .sty/.def 等，随后出现很多未定义命令 | 找类或包的首次依赖，核对 TeX 路径与发行版 |
| missing_font | XeTeX/xdvipdfmx 报字体族、字形映射或 TFM 缺失 | 识别引擎和字体，核对允许的替代 |
| package_conflict | 重复选项、同名命令或兼容错误 | 查首次加载，编译原版模板和最小差分 |
| environment_mismatch | begin/end 失配、align 错嵌或多了对齐符 | 回查分组、环境和子文件，检查 &、\\ 和标签 |
| undefined_control_sequence | 错拼、错误引擎、缺包或宏超出作用域 | 查 l.N 与展开上下文，确认定义与首次加载 |
| undefined_citation | 引文未解析或 Bib 后端找不到键 | 查 .bib/Bibitem、后端、样式与最终轮 |
| undefined_reference | 名称不符、计数器不对或 aux 尚未稳定 | 核对目标 label、计数器和最终编号 |
| overfull_hbox | 不可断内容宽于当前栏 | 定位源码行与栏，重排表列、公式或文字 |
| rerun_needed | 辅助状态变化，文献需继续处理 | 对比末轮和 aux 摘要，定位反复变化的状态 |

类先报 xcolor 选项冲突时，随后发生的 \rowcolor 未定义可能和同一加载链有关。记录两处证据和先后，先让同一模板中的颜色配置一致。重新运行，核实第二处告警是否消失。其他文件中有独立上下文的 \unknownmacro 和未解析引用仍分别处理。

日志报告 paper.tex:36 时，核对该行附近的参数和前一行。传统 TeX 的 l.36 中，同一行号也可能属于当前打开的 .sty 或子文件。工具标记 log_context 或 main_hint 时，以文件打开/关闭标记和原生错误展开确认。BibTeX 的 line N of file records.bib 指向数据库，样式错误可能指向 .bst。

## 重现证据与 PDF 核对

1. 按命令顺序读日志。初轮无 aux 或 bbl 是可预期的临时状态。检查后端是否实际执行，并以最后一轮核对未解决问题。
2. 记录工程清单、源指纹、类版本、包版本、字体及来源、引擎、后端版本和命令退出码。
3. 用 pdfinfo 查页数。用 pdftotext 查乱码，也可核对关键编号和稳定锚点。
4. 用 pdftohtml 输出每页 XML 文本盒。把文字矩形与页边界对照。对于过窄列、图形裁切和页内重叠，读日志与预览。
5. 比对 .tex、构建输入哈希和最终页面。源文件缺失、仅部分编译或无法验证模板的情形，按结果结构保存证据。
