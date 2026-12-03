# 排版与根因范式

按当前改动查相应结构。下列 LaTeX 均为 Illustrative Examples，渲染与字段采用实际案例。

## 模板接口

| 信息 | 首选证据 | 回读位置 |
| --- | --- | --- |
| 文档类、版本、选项 | 类头、作者指南、可编译样稿 | 纸张、版头、单/双栏、编号 |
| 前置页 | 模板示例与原始作者信息 | 标题、摘要、单位、通讯、页脚 |
| 后置材料 | 原稿、类接口、参考库与声明 | 参考样式、附录号、致谢和匿名信息 |
| 依赖与字体 | 发行版、相对工程路径、字体授权 | 相同编译环境、链接、字形、页序 |

模板首次加载某包时决定选项。类或模板提供 setup 钩子时从该接口配置。由主文件传入许可的选项时，把选项放到首次加载之前。

~~~latex
% Illustrative placement for a class that loads xcolor.
\PassOptionsToPackage{table}{xcolor}
\documentclass{article}
\usepackage{xcolor}
~~~

- amsmath 与 mathtools 要对照首次加载和选项，逐一复验对齐、间距、公式号及组标签。Unicode 数学字体则检查 XeLaTeX 或 LuaLaTeX 的字形和希腊字母。
- 类可能已选择链接驱动、色表、版芯、题注和字体。定位 xcolor、geometry、hyperref、cleveref 的加载关系，确认类和包要求的顺序。检查链接到公式、图表和附录的真实落点。
- 位于 PDF 元数据、致谢、图件、附件和文件名中的作者身份也受匿名模式影响。以任务允许的材料与模式逐项核对。

## 数学排版

| 语义 | 选型 | 验收 |
| --- | --- | --- |
| 多式各自引用 | align | 关系符前对齐，label 对应可编号行 |
| 单式共享编号 | equation 内 split | 标签绑定外层计数器 |
| 公式内部配对 | aligned | 定界符覆盖子块，外层分配编号 |
| 单条长式 | multline | 检查首尾行位置和编号 |
| 分段条件 | cases | 表达式、条件、边界和互斥性 |

~~~latex
% Illustrative. Requires amsmath.
\begin{align}
  a_i &= b_i + c, \label{eq:step}\\
  d &= \sin(\theta) + \operatorname{Var}(x). \label{eq:summary}
\end{align}
\begin{equation}\label{eq:piecewise}
  v(x) = \begin{cases}
    x, & \text{if } x \ge 0,\\
    0, & \text{otherwise}.
  \end{cases}
\end{equation}
~~~

排版改动后逐项对比关系符、括号、上标、分母覆盖范围和变量定义。写成 `x_i` 或 `x_{\mathrm{ref}}` 取决于下标是否参与计算。微分和数量单位按期刊规范。siunitx v3 中可用 `\qty{3.0}{\milli\second}`，v2 稿件沿用支持的 `\SI` 写法。

## 宽表与跨页

~~~latex
% Illustrative. Requires booktabs, tabularx, array, siunitx v3.
\begin{table}
  \caption{Illustrative measurements}\label{tab:measure}
  \centering
  \begin{tabularx}{\linewidth}{@{}l>{\raggedright\arraybackslash}X S[table-format=-2.2]@{}}
    \toprule
    Item & Condition & \multicolumn{1}{c}{Value (\unit{\milli\second})}\\
    \midrule
    A & Reference setting & 1.20\\
    B & Description that can wrap in the X column & -11.00\\
    C & Unavailable by design & \multicolumn{1}{c}{--}\\
    \bottomrule
  \end{tabularx}
\end{table}
~~~

`-2.2` 预留负号、两位整数、两位小数。混合单位的表先整理原始单位或拆列，再规划对齐。描述列以 `X` 分配剩宽，末列依数值需要取足空间。按版芯和页落点核对表头、小数点和右边界。

~~~latex
% Illustrative. Use in a class/region that supports longtable.
\begin{longtable}{@{}lp{.60\linewidth}@{}}
  \caption{Illustrative continuation table}\label{tab:continued}\\
  \toprule
  Item & Description\\
  \midrule
  \endfirsthead
  \multicolumn{2}{l}{Table \thetable\ continued}\\
  \toprule
  Item & Description\\
  \midrule
  \endhead
  \midrule
  \multicolumn{2}{r}{Continued on the next page}\\
  \endfoot
  \bottomrule
  \endlastfoot
  A & First example row\\
  B & Second example row\\
\end{longtable}
~~~

用足够的合成行触发跨页后，查看首表头、续表头、最后一行、脚注及表目录。真实稿件另查单位、数据行和引用。双栏模板里，单页通栏用支持的 `table*`，跨页长表按类支持的单栏区段或其他专用环境落地。

## 根因安排

| 信号 | 处理与复验 |
| --- | --- |
| 缺 class、style 或 font | 确认实际文件、族名、版本和入口搜索路径。重跑模板最小稿 |
| Option clash | 查第一次加载及已生效选项。按模板接口配置后复查对应包及受影响功能 |
| Runaway argument、结束环境错配 | 先看疑似错行前一组的括号、行末、对子文件调用和嵌套数学环境 |
| Undefined control sequence | 在源文件中回找首次调用和定义。判断引擎、包、宏作用域或拼写 |
| Overfull hbox/vbox | 用源码行和超出点数定位，限制在实际栏宽内，重跑后检查物理页 |
| Undefined citation/reference | 核对字面键、库和计数器，在最终轮回读编号与文献表 |
| Rerun | 比对控制文件与辅助文件的变化，识别未装后端、输出失败或持续变化的宏 |

先解决加载链首个错误。例如 xcolor 选项冲突后出现 `\rowcolor` 未定义，先恢复表格需要的选项，再看后一个错误能否重现。源文件同一处多次出现的根因合并追踪。其他位置的独立结构错误逐个验证。工具报 `entry_hint` 时，以当前入口回查实际包含关系，优先采用原生文件行号。

PDF 验证按变更影响选页。用提取文本定位标题和关键编号、用 XML 识别物理页边界、用实际页面复核公式、图形和列内布局。报告记录原件位置、产物物理页和本次命令。将同次源码指纹与 PDF 指纹绑定到交付。
