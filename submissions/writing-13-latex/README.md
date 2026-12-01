# LaTeX 写作与编译 v4

面向期刊或学位模板迁移、公式与表格精修，以及可复现编译。Skill 指挥编辑与核对，构建器提供可追溯的运行证据，验证器检测保存后的结果契约与明显交付缺陷。参见 [Skill 入口](SKILL.md)、[排版与日志参考](references/latex_rubric_and_patterns.md)、[复用自测协议](references/self_eval_benchmark.md) 和 [最小示例](examples/minimal_example.md)。

## 运行链路

1. Agent 查看实际任务、材料、适用模板和 output_contract，保存阶段性结构化结果。Harbor 从 /skills/weekly-skill 加载 Skill，输入位于 /input，工作与交付目录分别为 /app/work 和 /app/output。
2. 构建器识别入口并进行快照编译。工程目录按原结构复制，直传 .tex 则递归带入静态识别的依赖。只有局部内容时生成宿主，保留可编辑片段及其原相对位置。
3. 基线与改稿分别编译。每次构建有独立 build_tmp/run-*，命令、原生日志、PDF、提取文本、布局 XML 和预览可对应复核。顶层 contract_summary.json、build_manifest.json、pdf_qa.json 和 latex_diagnostics.md 对应最近一次执行。一次调用默认生成这些报告，得到 PDF 时渲染前五个物理页。
4. Agent 按案例约定交付可编辑稿件及配套文件，核对出处、语义和编译证据。结果保存后运行验证器。若改动结果，按同样规则重验。

增益可从三个行为测量。一次调用选择工程或片段路径，减少手工拼接目录。日志聚合以类别、位置与证据排序，使多个独立根因能在一轮里得到定位。原生编译日志、辅助文件收敛与 PDF QA 统一归档，使「语法通过」「可编辑」和「提交契约通过」分别可复核。与基础 Agent 的质量与效率差异需在同输入、同预算与同环境下实测。

## 外部命令

脚本用 Python 3.9 及以上的标准库。先使用任务环境已有工具。显式选定引擎、模板或字体版本时，以任务指定值作复现依据。离线 Tectonic 需预备相应缓存或传入本地 bundle。运行清单记录 PATH 命中及主要工具版本。

| 命令 | 选择或用途 | 缺失时的行为 |
| --- | --- | --- |
| pdflatex | 传统 LaTeX 首选 | 在语义允许时选择其他现有引擎 |
| xelatex | fontspec、xeCJK、ctex 等线索触发优先选择 | Tectonic 或 LuaLaTeX 是候选，仍应核对模板与字体 |
| lualatex | 任务指定或已知兼容的 Unicode 稿件 | 显式指定时报告 tool_unavailable |
| tectonic | 离线可用时的原生收敛与内置 BibTeX | 缺缓存资源或字体时从实际日志诊断 |
| bibtex、biber | 原生多遍构建中的文献后端 | 生成控制文件后按需执行，缺失报告 backend_unavailable |
| latexmk | 探测复现环境有无此入口 | 构建器自行调度原生轮次 |
| kpsewhich、fc-list | 探测 TeX 与字体调查工具 | 可用时由 Agent 核实实际文件与字体映射 |
| pdfinfo | 总页数 | QA 标记缺工具 |
| pdftotext | UTF-8 提取与乱码检查 | QA 标记缺工具 |
| pdftohtml | 1 倍缩放的 XML 文本边框 | QA 标记缺工具 |
| pdffonts | PDF 字体嵌入情况 | QA 标记缺工具 |
| pdftoppm | 渲染 PNG | QA 记录缺工具或渲染失败 |

## CLI

~~~sh
python3 scripts/latex_toolkit_pro.py --source /app/work/draft --main-tex paper.tex
python3 scripts/latex_toolkit_pro.py --source /app/work/derivation.tex --fragment-mode math
python3 scripts/verify_latex_pro.py --case-json /input/case.json --output-dir /app/output --work-dir /app/work
~~~

| 参数 | 含义 |
| --- | --- |
| --source | 工程目录或 .tex。省略时扫描 --case-json 所在目录 |
| --main-tex | 目录输入中的入口路径。入口并列时按实际任务显式指定 |
| --work-dir | 工作根，默认 /app/work。支持任意可写工作路径，/input 与 /app/output 及其子目录禁止作为写入目的地 |
| --case-json、--task-md | 原始契约和任务文本。构建器保存两份输入指纹及 case_id，抽取契约顶层必填键、引擎和产物路径声明。独立模式可省略文件 |
| --engine | 明确指定 pdflatex、xelatex、lualatex 或 tectonic。然后依次考虑案例中唯一的明确引擎、TeX program 声明与源码线索 |
| --backend | 明确指定 bibtex、biber 或 none。省略则从导言区线索选择，原生路径依据控制文件触发 |
| --fragment-mode | auto、body、math 或 align。math 加显示数学外壳，align 加 align* 外壳，body 直接读入正文 |
| --host-preamble | 片段使用的真实导言。建议放入源目录并随依赖一起构建 |
| --tectonic-bundle | 本机离线 bundle 的路径 |
| --max-passes、--timeout | 原生 TeX 轮数上限 3–10，默认 6。TeX 与后端共享时限，默认 150 秒 |
| --render-pages [N]、--preview-dir | 默认渲染前 5 页，指定 0 跳过。PNG 位于本轮构建目录或指定的非保护预览目录 |
| --output-dir、--tex-dir | 验证器的交付根与源码扫描范围。默认从 /app/output 查找，扫描根须在交付目录内 |

构建达到 compiled 时退出 0。失败时保留实际状态，缺引擎时 diagnostics 含 TOOL_UNAVAILABLE，复用 static_diagnostics 定位字面环境与括号问题、包宏和字体线索。pdf_qa.status 给出 passed、findings、incomplete 或 not_run，已生成 PDF 时报告物理页码、边界、文字、字体、日志发现与预览。Agent 核对证据后发布交付物并保存 result.json。

验证器只读 case.json、result.json 和声明产物，报告写入 work-dir/verify_report.json。结构、编码、契约顶层、文件缺失和明显的环境或花括号失配会退出 1。公式、引用、溢出、缩放、构建证据和嵌套 schema 建议进入 warnings[]，软告警退出 0。允许自定义字段。机械门禁通过时报告 status="success"，结果本身的状态由 Agent 依据实际产物填写。

## 证据范围和维护

- 静态依赖覆盖可识别的字面写法。动态路径、生成文件、类在运行期间加载的资源以及自定义宏，应检查 .log 或原生 .fls。工程包含非标准资源时优先传目录，并从实际工程构建根组织相对路径。
- 片段宿主验证可排版性。需要模板特有页宽、引用和字形时，在真实宿主重新构建。含复杂宏、代码清单或条件分支的环境检查依赖最终日志和人工审阅。
- 页面越界按 Poppler 可见的文本盒和页边界计算，有 1 pt 舍入容差。栏边、非文本图形、整块不可见内容和语义正确性由日志与预览补充检查。
- 源码指纹覆盖复制项。发行版、包和字体可在原生日志、.fls 或模板声明中补录。保持相同环境与输入可复现编辑材料，PDF 字节可能随时间戳或工具版本变化。
- 构建命令禁用 TeX shell escape，Tectonic 使用 untrusted 和离线缓存。构建前检查源码中指向保护路径的字面 TeX 文件操作。动态宏展开及主动脚本的文件访问依赖执行环境的外层沙箱。
- 新增诊断规则应带正反例，保留日志上下文与行号。升级后复跑最小示例、自测协议以及实际 TeX、Poppler 和 Python 3.9 组合。
