# 最小调用示例

**ILLUSTRATIVE EXAMPLE — NOT A FORMAL CASE OR ANSWER**

示例验证一个可编辑工程的构建、预览和结果门禁。仅使用任意符号及演示文字。需要 article、amsmath、booktabs 和 Poppler。切换到 Skill 根目录，在可写临时目录创建下列文件。

## 输入

保存为 demo/source/paper.tex。

~~~latex
\documentclass{article}
\usepackage{amsmath,booktabs}
\begin{document}
The aligned relations in \eqref{eq:demo} illustrate formatting.
\begin{align}
a &= b+c, \label{eq:demo}\\
d &= e+f. \notag
\end{align}
\begin{tabular}{@{}lr@{}}
\toprule
Item & Display value\\
\midrule
A & 1\\
\bottomrule
\end{tabular}
\end{document}
~~~

保存为 demo/case.json。

~~~json
{
  "case_id": "illustrative-latex",
  "output_contract": {
    "type": "object",
    "required": ["title", "format", "compilation_summary", "artifacts"],
    "properties": {
      "title": {"type": "string"},
      "format": {"const": "latex"},
      "compilation_summary": {"type": "object"},
      "artifacts": {
        "type": "array",
        "minItems": 1,
        "items": {
          "type": "object",
          "required": ["path"],
          "additionalProperties": false,
          "properties": {"path": {"type": "string"}}
        }
      }
    }
  }
}
~~~

保存为 demo/task.md。

~~~text
Build the illustrative draft. Deliver editable LaTeX and retain a source location
for the alignment and the three-line table. Review the PDF if available.
~~~

## 构建与检查

~~~sh
export PYTHONDONTWRITEBYTECODE=1
python3 scripts/latex_toolkit_pro.py --source demo/source --case-json demo/case.json \
  --task-md demo/task.md --work-dir demo/work
mkdir -p demo/output
cp demo/source/paper.tex demo/output/paper.tex
~~~

在 demo/work/contract_summary.json 核对声明字段。从 build_manifest.json 读取 build_dir 和 pdf.path，查看 pdf_qa.json，并打开实际 PNG。按 [Skill 内联示意结果](../SKILL.md#结果-json-示例) 创建 demo/output/result.json，再依据实测填写构建状态、引擎和来源位置。若将 PDF 纳入交付，先复制此次真实 PDF，再在 artifacts 添加对应路径。

~~~sh
python3 scripts/verify_latex_pro.py --case-json demo/case.json --output-dir demo/output --work-dir demo/work
~~~

硬门禁通过时，示意报告为 {"errors":[],"warnings":[],"passed":true,"status":"success"}。真实报告来自 demo/work/verify_report.json。实例引用键、页数和字形应按实际日志及 PDF 判断。

## 单独检查片段

把以下内容保存为 demo/equation.tex，并从同一 Skill 根目录执行。此输入会由构建器识别并包裹在 align* 内。无需将中间宿主复制到稿件。

~~~latex
a &= b+c\\
d &= e+f
~~~

~~~sh
python3 scripts/latex_toolkit_pro.py --source demo/equation.tex --work-dir demo/fragment-work --render-pages 1
~~~
