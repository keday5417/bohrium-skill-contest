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
    "required": ["title", "format", "artifacts"],
    "properties": {
      "title": {"type": "string"},
      "format": {"const": "latex"},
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
    },
    "additionalProperties": false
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
  --task-md demo/task.md --work-dir demo/work --render-pages 1
mkdir -p demo/output
cp demo/source/paper.tex demo/output/paper.tex
~~~

从 demo/work/build_manifest.json 中读取 build_dir 和 pdf.path。复核实际构建状态及 PDF QA，打开生成的 PNG 看对齐、横线和列宽。记录 demo/source/paper.tex 的实际指纹。用以下命令取得示例文件的十六进制 SHA-256，实跑时用该值填入来源字段。

~~~sh
python3 -c 'import hashlib,pathlib; p=pathlib.Path("demo/source/paper.tex"); b=p.read_bytes(); print(len(b), hashlib.sha256(b).hexdigest())'
~~~

以下是 **示意结果结构**，其中来源字节数和哈希应取自本次实际文件。经实际核实后，Agent 保存到 demo/output/result.json。

~~~json
{
  "case_id": "illustrative-latex",
  "status": "success",
  "title": "Illustrative alignment",
  "format": "latex",
  "artifacts": [{"path": "paper.tex"}],
  "sources": [{"source_id": "draft", "bytes": 322, "sha256": "057a37962e6fbb42318dfd1f7e644eed3707cd6b1b781e1fa96d7a31a041e9d4", "location": "source/paper.tex:4-15"}],
  "uncertainty": [],
  "change_records": [
    {"target": "paper.tex:5-15", "source_id": "draft", "action": "Retained aligned equation and table."}
  ]
}
~~~

~~~sh
python3 scripts/verify_latex_pro.py --case-json demo/case.json --output-dir demo/output --work-dir demo/work
~~~

硬门禁通过时，示意报告为 {"errors":[],"warnings":[],"passed":true}。真实报告来自 demo/work/verify_report.json。实例引用键、页数和字形应按实际日志及 PDF 判断。

## 单独检查片段

把以下内容保存为 demo/equation.tex，并从同一 Skill 根目录执行。此输入会由构建器识别并包裹在 align* 内。无需将中间宿主复制到稿件。

~~~latex
a &= b+c\\
d &= e+f
~~~

~~~sh
python3 scripts/latex_toolkit_pro.py --source demo/equation.tex --work-dir demo/fragment-work --render-pages 1
~~~
