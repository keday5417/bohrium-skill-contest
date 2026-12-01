# LaTeX 写作与编译

在科研材料和原模板的约束下修订可编辑项目，诊断真实编译，保存逐轮证据并复核最终结果。入口见 [SKILL.md](SKILL.md)，可复制的独立命令见 [最小示例](examples/minimal_example.md)。

## 环境和路径

脚本使用 Python 3.9+ 标准库。按项目要求准备 TeX Live 或兼容发行版（pdfLaTeX、XeLaTeX、LuaLaTeX 之一），BibTeX 或 Biber、指定的类包与字体。Tectonic 可作为允许的 XeTeX 系兼容入口，使用已缓存资源，也可给 `--tectonic-bundle` 传入既有本地包路径。复用评测镜像中的工具，按 PATH 探测。Poppler 提供页数、文字、文字边框、嵌入字体和 PNG 预览检查。`kpsewhich` 和 Fontconfig 提供附加依赖证据。

Harbor 默认路径为 `/input/{case.json,task.md}`、`/app/work` 和 `/app/output`。独立实测可用 `--case-json`、`--task-md`、`--work-dir`、`--output-dir` 替换路径。构建可单独运行，生成检查点或最终门禁时提供实际案例 JSON。项目目录须与输出及 `work/build` 分开。构建命令在每次生成的 `work/build/run-*/project` 根目录执行，嵌套主文件可用项目相对路径指明，按该工作目录解析工程依赖。基线可加 `--baseline`，产物留在 work。同时加 `--init-checkpoint` 时可早期创建 result。

## 文件与状态

- `output/project/` 是可继续编辑的项目快照。项目附带的图、文献库等资源一并保留。工具忽略隐藏文件、符号链接和常见中间文件。所需资源可在暂存区复制成普通文件。
- `output/build_manifest.json` 指向主文件、工具版本、输入哈希、命令和原始日志，`output/build_logs/` 保存逐轮输出。基线清单为 `work/baseline_manifest.json`。
- `output/compiled.pdf` 和 `output/previews/` 为实际产物。可通过 `--preview-dir` 指定输出内独立预览目录。构建替换所管理的项目、日志和预览目录。后续编辑应在工作工程中进行。
- `output/result.json` 由调用方依据原始案例填写。检查点中的空位待补。产物引用用 output 相对路径或其绝对路径。自定义源码目录用 `--tex-dir` 告知门禁。
- `work/verify_report.json` 中 `errors` 导致退出 1，`warnings` 可继续复核。完成最终编辑后复跑门禁。

`compiled` 表示脚本观察到真实 PDF、最终日志无待运行或未定义引用信号，并满足所用引擎的收敛条件。仍需检查 PDF QA 和任务验收。 `unresolved`、`not_converged` 可伴随诊断用 PDF。`no_pdf`、`build_failed`、`timeout`、`tool_unavailable`、`backend_unavailable` 和 `input_or_io_error` 各保留相应证据。脚本可记录失败状态后继续供 Agent 处理。自动化流水线可加 `--require-compile`，所有非 `compiled` 结果返回非零。

## 约定与限制

构建支持常规主文件、BibTeX 或 Biber 及后续多遍 TeX，默认最多六遍传统 TeX。Tectonic 原生 BibTeX 调度由 CLI 管理，需要 Biber 时使用相容的传统引擎。latexmk 在环境清单中探测。应按项目说明手工调用定制的构建规则并保存对应证据。脚本关闭 shell escape。遇到需要外部转换、Make、多文档独立参考文献或自定义辅助文件布局的工程，由调用者按原工程入口验证。

合同兼容直接字段、字段列表、`direct_fields`、`properties`、`required`、`allOf`、`items`、`minItems`、`additionalProperties`、类型、`const` 和 `enum`。闭合检查作用于声明它的对象分支，根层额外保留 Harbor 必需字段。推荐用 `properties` 或 `direct_fields` 无歧义声明与注解同名的业务字段。遇到未支持的 Schema 规则，依据错误路径人工复核并保留验收限制。

宏生成依赖、宏内环境、条件展开、引用和 PDF 文本边框属于启发式检查。源码、原始日志和实际 PDF 页均为复核依据。输入身份和差异仍由调用方追溯到案例材料。
