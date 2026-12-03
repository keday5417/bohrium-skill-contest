# 最小调用示例

**Illustrative Example**

用两页中性工程验证前向公式引用和三线表。以下类仅用于演示。需预置 Tectonic 资源，包含 amsmath、booktabs 及样例使用的 Latin Modern、Linux Libertine 字体和度量。Poppler 提供页数和文字边界证据。

在 Skill 根目录设置临时目录。例如 `demo=$(mktemp -d /tmp/latex-demo.XXXXXX)`，再用 `mkdir -p "$demo/project" "$demo/work" "$demo/delivery"`。按下面的相对路径保存文件。

## `project/illustrative.cls`

~~~latex
\NeedsTeXFormat{LaTeX2e}
\ProvidesClass{illustrative}[2025/01/01 Minimal example]
\renewcommand\normalsize{\@setfontsize\normalsize{10}{12}}
\DeclareFontShape{TU}{lmr}{b}{n}{<-> "[lmroman9-bold.otf]"}{}
\DeclareFontShape{TU}{lmr}{bx}{n}{<-> ssub * lmr/b/n}{}
\normalsize
\DeclareOption*{}
\ProcessOptions\relax
\setlength\textwidth{345pt}
\setlength\textheight{550pt}
\setlength\oddsidemargin{20pt}
\setlength\topmargin{10pt}
\pagenumbering{arabic}

\pagestyle{empty}
~~~

## `project/paper.tex`

~~~latex
\documentclass{illustrative}
\usepackage[cmex10]{amsmath}
\usepackage{booktabs}
\DeclareFontFamily{TU}{specimen}{}
\DeclareFontShape{TU}{specimen}{m}{it}{<-> "[LinLibertine_RI.otf]"}{}
\DeclareSymbolFont{letters}{TU}{specimen}{m}{it}
\DeclareSymbolFont{operators}{OT1}{minlibertine}{m}{n}
\begin{document}
\font\bodyfont="[lmroman10-regular.otf]" at 10pt
\bodyfont See relation~\eqref{eq:balance}. The terms use a common unit.
\input{balance}
\newpage
\bodyfont
\begin{tabular}{@{}lr@{}}
\toprule
\bodyfont Term & \bodyfont Value (m)\\
\midrule
\bodyfont Input & \bodyfont 3\\
\bodyfont Loss & \bodyfont 1\\
\bottomrule
\end{tabular}
\end{document}
~~~

## `project/balance.tex`

~~~latex
\begin{align}
  z+y &= x \label{eq:balance}\\
  x &= z+y \notag
\end{align}
~~~

## `case.json`

~~~json
{"case_id":"illustrative-balance","output_contract":{"direct_fields":{"tex_path":"string","compiled_pdf_path":{"type":["string","null"]},"compilation_summary":"object"}}}
~~~

## `task.md`

~~~text
Deliver editable LaTeX and a compiled PDF for this illustrative balance equation and table.
Preserve source locations for the equation and the displayed measurements.
~~~

## 构建、交付和验证

~~~sh
export PYTHONDONTWRITEBYTECODE=1
if python3 scripts/latex_toolkit_pro.py --source "$demo/project" --main-tex paper.tex \
    --case-json "$demo/case.json" --task-md "$demo/task.md" --engine tectonic \
    --work-dir "$demo/work" --pdf-stdout > "$demo/work/checked.pdf"; then
  cp "$demo/project/paper.tex" "$demo/project/balance.tex" "$demo/project/illustrative.cls" "$demo/delivery/"
  cp "$demo/work/checked.pdf" "$demo/delivery/paper.pdf"
fi
~~~

打开 `work/compile_diagnostics.md`，核对 `work/build_manifest.json` 的构建状态、源码和 PDF 指纹。查第一页实际式号和第二页表格的两行值。使用 [Skill 的 Example A](../SKILL.md#example-a--success) 组织结果，按此次实际状态填字段并保存 `delivery/result.json`。若指定的类缺失，可保留稿件和 [Example B](../SKILL.md#example-b--partial) 对应的限制说明。

~~~sh
python3 scripts/verify_latex_pro.py --case-json "$demo/case.json" \
  --output-dir "$demo/delivery" --work-dir "$demo/work"
~~~

无错误时的示意报告为 `{"errors":[],"warnings":[],"passed":true,"status":"success"}`。实际报告保存在 `work/verify_report.json`。需要独立检查片段时，可传 `--source "$demo/project/balance.tex" --fragment-mode body`，并以 `--host-preamble` 提供片段所需的类和导言区。
