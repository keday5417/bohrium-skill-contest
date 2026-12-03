# LaTeX 写作与编译

面向模板迁移、公式与表格精修、文献收敛和可编辑交付。写作与证据核对见 [Skill 入口](SKILL.md)。准备独立运行时可照 [最小示例](examples/minimal_example.md) 创建临时工程。

## 运行条件

| 工具 | 作用 |
| --- | --- |
| Python 3.9+ | macOS 或 Linux，两个脚本使用标准库 |
| pdfLaTeX、XeLaTeX、LuaLaTeX | 用本地已有的发行版、模板及字体。CLI 和明确的案例引擎优先，其次是 TeX program 指令，再据 CJK 和字体线索选择 |
| Tectonic | XeTeX 后备路径。使用已缓存资源或 `--tectonic-bundle` 指定本地资源包，内置 BibTeX 及重跑 |
| BibTeX、Biber | 独立 TeX 构建按文献控制文件触发。Biber 工程选择可调用 Biber 的 TeX 引擎 |
| pdfinfo、pdftotext、pdftohtml | 页数、提取字形检查和 XML 文本边界。缺失某项时报告覆盖缺口 |

类和宏包来自案例或本地发行版。按实际源文件的许可交付配套文件。Tectonic 使用已配置缓存的临时副本。可用 `TECTONIC_CACHE_DIR` 指向预置缓存。编译时关闭 shell escape，连续构建使用全新的辅助文件。

## 调用

Harbor 的工作区为 `/app/work`，输入为 `/input/{task.md,case.json}`，最终产物由 Agent 放入 `/app/output`。无参数时构建器从案例文件所在目录选入口。通过 `--source` 传工程目录或单个源文件，通过 `--main-tex` 从工程内选主文件。独立 CLI 可覆盖输入和工作路径。

~~~sh
export PYTHONDONTWRITEBYTECODE=1
python3 scripts/latex_toolkit_pro.py --source "$draft_dir" --main-tex paper.tex \
  --case-json "$case_file" --task-md "$task_file" --work-dir "$work_dir"

# 调用方保存与最终构建清单对应的 PDF
mkdir -p "$work_dir" "$delivery_dir"
if python3 scripts/latex_toolkit_pro.py --source "$draft_dir" --main-tex paper.tex \
    --case-json "$case_file" --task-md "$task_file" --work-dir "$work_dir" \
    --pdf-stdout > "$work_dir/checked.pdf"; then
  cp "$work_dir/checked.pdf" "$delivery_dir/paper.pdf"
fi

python3 scripts/verify_latex_pro.py --case-json "$case_file" \
  --output-dir "$delivery_dir" --work-dir "$work_dir"
~~~

构建器接受任意可写且位于保护输入和交付树之外的工作路径。项目快照、日志、辅助文件及原生 PDF 暂存在工作区的独立临时目录，调用结束自动清理。构建器持久写入 `build_manifest.json` 和 `compile_diagnostics.md` 两份报告。启用 `--pdf-stdout` 时，收敛构建的 stdout 只包含 PDF 字节，状态写入 stderr。

显式指定引擎或后端时使用 `--engine`、`--backend`。默认最多 6 遍独立 TeX，`--max-passes` 用于长稿。默认编译时限 120 秒，可由 `--timeout` 调整。片段用 `--fragment-mode body|math|align` 指定宿主中的位置，`--host-preamble` 可提供来自案例的类声明、包和宏。模板稿验收使用实际完整工程。

## 读取证据

- 先读 `compile_diagnostics.md` 处理独立根因，余下诊断和静态候选见 `build_manifest.json`。`source_files` 中保存相对路径、大小和 SHA-256。依赖索引列出字面声明与本地命中。由类、搜索路径或自定义宏动态载入的资源结合实际模板复核。
- `commands` 记录命令和返回码。原生诊断带文件、可得行号、日志位置和出现次数。用标为 `entry_hint` 或 `log_context` 的位置回找源码。原生失败、末轮未解析、未收敛或工具缺失时构建退出 1。报告保留 `TOOL_UNAVAILABLE`、静态结构或引用候选及已有证据。收敛时退出 0，版面告警保留在报告。
- `pdf_qa` 的页数和边界来自 Poppler。越界数统计可提取文本盒，样例盒以物理页号和 pt 记录。乱码计入替换字符、私用区和 CID 等线索。版芯内碰撞、图件裁切以及公式语义用真实 PDF 和原件判断。需要图像时，调用方仅在工作区渲染命中页。
- 验证器在工作区写 `verify_report.json`。JSON、身份与必填、明确声明的产物、严重结构错配、U+FFFD、未闭合围栏及布尔值与数值常量冲突属于硬门禁。版面、未解析引用、字形线索及其余契约细节进入 `warnings[]`。额外字段允许通过。报告的 `success` 表示硬门禁过关，案例结果的状态由实际完成度决定。
- 对主动 TeX 宏展开的访问限制依赖平台沙箱，路径护栏覆盖项目输入、报告目标及源码可辨认的文件访问。路径和复验矩阵见 [自测协议](references/self_eval_benchmark.md)。
