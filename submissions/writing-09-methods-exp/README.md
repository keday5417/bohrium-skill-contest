# W09 方法与实验章节写作 v3.0

使用论文原件、源码、配置、生效日志和实验表，为可编辑方法与实验稿件建立逐条可追溯的证据。适合成稿、核改、格式化与重构。可按同一流程处理完整章节或任务指定的小节。

## 调用

Harbor 加载 /skills/weekly-skill/SKILL.md，提供 /input/case.json、/input/task.md 和输入材料。按以下顺序执行，尾部命令按稿件格式和位置调整。

```bash
export PYTHONDONTWRITEBYTECODE=1
python3 /skills/weekly-skill/scripts/extract_exp_pro.py
# Agent 按案例生成并保存可编辑稿与 /app/output/result.json。
python3 /skills/weekly-skill/scripts/verify_methods_pro.py --manuscript methods.md
```

本地调用时使用各脚本 --help。提取器接受 --input-dir、--case-json、--task-md、--work-dir 和可重复的 --material。校验器接受 --case-json、--work-dir、--output-dir 和可重复的 --manuscript。内联稿可以省略 --manuscript。案例声明非预置字段名的文件时，用 --manuscript 明确传入实际路径。

[最小调用示例](examples/minimal_example.md) 可独立运行，包含自建材料、案例契约、可编辑稿及示意结果。Python 3.9+ 可处理文本，无第三方依赖。PDF 按 PyMuPDF（fitz）、pdfplumber、Poppler（pdftotext）顺序调用可用后端。可在具备安装权限的环境选配其一。Harbor 的工具以案例资源清单和实际可用情况为准。

## 输出和边界

| 位置 | 作用 |
| --- | --- |
| work/exp_outline.json | 路径、哈希、来源状态、带锚点的抽取候选和同上下文候选冲突 |
| work/exp_workbench.md | 同一候选数据导出的 Markdown 与 LaTeX 参数／实验比对底表，以及命令和冲突定位 |
| output/result.json 及声明稿件 | Agent 根据真实材料、case_id、output_contract 和运行时四键交付 |
| work/verify_report.json | 校验状态 status、正式结果状态 result_status、阻断项 errors 和非阻断 warnings |

提取脚本只在工作目录写入两个中间文件。工作目录可在合法可写位置选择，/input、/app/output 及其子目录和符号链接别名受保护。文本锚点用文件与行号，PDF 锚点用页和提取行。提取有前缀与候选上限，报告中的缺口是回读原件的线索。源码和命令作为文本读取。扫描件或缺少后端时，从 source_gaps 定位，按案例条件通过可用渲染或 OCR 工具复核原页。

校验器遇到 JSON、运行标识、必需顶层契约、显式文件或严重排版错误时返回 1。启发式科学检查和嵌套契约疑点进入 warnings，通过门禁时返回 0，报告的 status 为 success。它检查常见的 Schema 及直接字段声明，复杂分支、对象闭合和领域取舍由 Agent 对照原始契约核实。显示为 success 的报告仍可能对应正式结果的 partial。LaTeX 环境检查辅助定位失配。编译、渲染、引文证据、部分缺口和实验可比性由作者复核。

[方法写作参考](references/methods_rubric_and_patterns.md) 包含证据取舍和表格模板。[自评参考](references/self_eval_benchmark.md) 包含检查项、可重做的对照流程与证据留存方法。
