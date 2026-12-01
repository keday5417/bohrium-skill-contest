# 科研文献翻译 v2.0

用两个 Python 命令把真实文献锚点和最终译稿关联起来。脚本 1 保全来源、切分可定位的原文、可选写阶段检查点。Agent 直接用目标语言写双语稿、锁定术语表和 structured result。脚本 2 读取保存后的文件和原始 output_contract，报告结构错误和科学复核线索。

## 安装与依赖

将本目录作为 Skill 安装，入口为 SKILL.md。Harbor 安装后的路径是 /skills/weekly-skill。两份脚本需留在同一目录共用 JSON、标记和编码处理。支持 Python 3.9 及更高版本，Python 侧仅需标准库。PDF 原生文字提取走 PATH 中的 Poppler pdftotext，可分别运行 python3 --version 和 pdftotext -v 探测现场环境。所有资源随 Skill 交付。材料内容来自调用时挂载的输入。

Harbor 入口执行如下命令。准备与验证之间由 Agent 直接编辑 /app/output 中的产物。命令各自支持 --help。

~~~bash
python3 /skills/weekly-skill/scripts/prepare_translation.py --init-checkpoint
python3 /skills/weekly-skill/scripts/verify_translation.py
~~~

## 本地调用

用 CLI 覆写路径可测试同样的案例契约。相对材料路径以 --input-dir 为基准，默认采用案例文件目录。--task-md 默认是案例文件同目录的 task.md。--material 可多次指定本次实际要读的相对或绝对本地路径。--translation 可指定输出目录下的实际 Markdown 译稿，或使用译稿绝对路径。work 与 out 应分开。

~~~bash
python3 scripts/prepare_translation.py --case-json /tmp/demo/input/case.json \
  --work-dir /tmp/demo/work --output-dir /tmp/demo/out --init-checkpoint
python3 scripts/verify_translation.py --case-json /tmp/demo/input/case.json \
  --work-dir /tmp/demo/work --output-dir /tmp/demo/out
~~~

单文件调用用 --input 替代 --case-json。此时 case_id 为材料文件主名，验证时用 --standalone 读取 source_units.json 中的 ID。独立模式显式传 --work-dir 和 --output-dir。完整的可运行输入、直写产物和验证命令见 [最小示例](examples/minimal_example.md)。

| 输入 | 提取与定位 |
|---|---|
| PDF | 默认用 pdftotext 的阅读顺序，--pdf-layout 可保留视觉空白，便于人工看表或排版。物理页从 1 起，行号基于该页提取文本。--pages FIRST[-LAST] 限定物理页。 |
| MD、TXT、TeX | UTF-8，支持 BOM。按空行、可见标题和围栏识别块，保留行号。TeX 源直接取文字与控制序列，可按源码核对公式和引用。 |
| JSON | 依对象、数组顺序读非空标量，JSON Pointer 保留键与索引。对字段用途和是否在翻译范围内由 Agent 核实。 |
| XML | 保留元素路径与可取得的 XML ID。文本段落保留内联文字，独立 MathML 或显示公式单元可带 XML 标记。需查原节点确认内联引用和图像。 |

材料路径可由 materials、documents、files、attachments、input_artifacts 等字段给出。path、file、local_path 等显式路径与 CLI 选定路径要求精确存在。仅有文件展示名时可以在挂载中匹配唯一的同名文件，重名则报告歧义。无声明时扫描输入目录里的受支持文件，Agent 结合任务确认正文与附录的角色。远程 URL 只有已挂载的对应本地文件才可提取。

## 输出与验收

| 位置 | 内容 |
|---|---|
| work/source_units.json | case_id、sources、units、issues、physical_page_scope、term_candidates。每个源的路径、字节数和 SHA-256 对应 source_id。每个单元有 anchor、source_text、保护标记及稳定的提取顺序。 |
| out/result.json | 作者依据原始契约直接保存。检查点只有真实已知的元数据和待补原因。重跑准备会保留已有结果。 |
| out/bilingual_translation.md | 可编辑双语稿。每单元使用二级标题和独立的三项字段行，按原文次序写。 |
| out/glossary.json | 直接维护的术语表。顶层可用 entries 或数组，默认名用于术语检测。 |
| work/verify_report.json | errors、warnings 和按准备索引计算的 coverage。退出 1 表示硬错误，退出 0 可以伴有待复核的科学警告。 |

校验原始 output_contract 的字段名列表、直接字段映射、direct_fields、properties、required、allOf、items、type、enum、const、minItems 和 additionalProperties。判断布尔、整数和数字时使用 JSON 值类型。直接声明的 title、format 都可成为产物字段。根闭合时保留 Harbor 强制的五个字段，其他顶层键和嵌套键按契约检查。标准 JSON Schema 中 properties 的可选字段按 required 判定。additionalProperties 作用于声明它的那一层 Schema。若有脚本提示的其他契约关键字，应按案例要求人工核实后再确认状态。

支持以相对输出路径或真实绝对路径声明文件。常用字段有 artifacts、output_files、translation_path、glossary_path。检查输出 UTF-8 文本的字符、Markdown 围栏和指向本地文件的常见内链。验证只写工作目录的报告，结果状态由作者在核对完成后显式保存。译稿包含尚不可核实的范围时，在 result.json 写明状态、缺页或单元、理由和接管步骤。

## 使用范围与维护

PDF 文字层可能有粘连、断行、页眉、脚注和跨栏顺序问题。准备脚本以物理页和可读块建立索引，靠原页确认语义段落和阅读顺序。pdftotext 缺失时会记录 pdftotext_unavailable，空页记录 pdf_page_no_text。视觉核对或 OCR 由 Agent 根据现场工具处理，记录页、来源和置信不足的字符。后续增补使用同一轮提取的单元 ID，重切分后重新确认全部对照关系。

保护标记检查适合找明显丢失，术语检查适合找词面漂移。术语候选来自英文词频，任何语种的锁定项都由 Agent 读原文确定。单位缩写的等价翻译、上下标、语序、替代引用方式和限定关系须逐句核验。同一装载材料、页范围、提取工具版本和模式下才可比较单元 ID。更新脚本时复跑正向、契约异常及警告路径，记录原始输入类型和版本，使用 [复核表](references/translation_rubric_and_failure_modes.md) 采集对照数据。

- Version note: `v2.0.1` — clean re-package after upstream Harbor evaluation infrastructure error.
