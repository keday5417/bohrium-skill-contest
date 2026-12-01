# Academic Citation Manager v4.0

面向已经有稿件、书目或证据文件的科研写作。可用于插引、来源追溯、章节重排、书目消歧与格式转换。按照 [SKILL.md](SKILL.md) 完成语义核查和可编辑成品，按 [审校手册](references/citation_rubric_and_patterns.md) 核对体裁与字段。

## Harbor 与本地

| 环节 | Harbor | 本地 |
| --- | --- | --- |
| Skill 位置 | /skills/weekly-skill | 保持本目录布局，使用 Python 3.9+ 直接执行 |
| 输入 | /input/case.json、/input/task.md、实际稿件、书目和证据 | --case-json 可指定任意路径，任务文件默认同目录 task.md |
| 工作目录 | /app/work，可用其子目录 | --work-dir 指定独立工作目录 |
| 最终产物 | Agent 写入 /app/output，门禁读取 | 门禁使用 --output-dir 读取已保存成品 |
| 依赖 | Python 3.9+ 标准库 | Python 3.9+ 标准库。可用 python-docx 自行编辑及保存 DOCX，用 bibtexparser 独立检查复杂导出 |
| 网络或渲染 | 取决于案例工具与实际访问能力 | 两个 CLI 均离线。人工核验及提交所需的原生渲染用具依实际文档环境准备 |

脚本读取 OOXML 包中的正文、表格段落、脚注和尾注 XML，可读取 python-docx 生成的稿件，缺少外部库也可运行。Word 引用域、复杂浮动对象、原始注释和模板阅读顺序按实际稿件复核。普通 BibTeX 括号式与花括号式条目、字符串与连接有内置读取器。遇到项目特有的 TeX 宏或扩展格式时，用原工具导出 UTF-8 BibTeX 或 CSL-JSON，并把导出与原库都登记为来源。

## 两个入口

~~~sh
python3 scripts/parse_citations_pro.py --case-json input/case.json \
  --manuscript input/draft.md --bib input/library.bib input/export.ris \
  --source input/evidence.txt --work-dir work

python3 scripts/parse_citations_pro.py --case-json input/case.json \
  --manuscript input/draft.md --work-dir work --renumber

python3 scripts/verify_citations_pro.py --case-json input/case.json \
  --output-dir output --work-dir work --manuscript revised_manuscript.md \
  --refs references_formatted.md
~~~

所有本地路径按调用进程的工作目录解释，案例 JSON 声明的相对路径按 case.json 所在目录解释。

| 参数或默认发现 | 用法 |
| --- | --- |
| --case-json | 案例 JSON，哈希绑定实际读取字节 |
| --task-md | 解析器可显式指定任务说明 |
| --manuscript | 解析时选 .md、.txt、.tex 或 .docx。门禁参数可用相对输出目录的路径 |
| --bib | 允许一项或多项，选取所给的全部库，可重复 |
| --source | 允许一项或多项，登记证据原件，保存位置和字节指纹 |
| --work-dir | 两个 CLI 的中间文件目录。排除 `/input` 和 `/app/output` 及其子目录，包含符号链接解析后的路径 |
| --renumber | 同义参数 `--plan-renumber`。在工作目录附加正反编号映射和试排稿 |
| --output-dir | 仅门禁使用，含 result.json 与已保存的实际文件 |
| --refs | 仅门禁使用，可重复，给出实际书目或库路径 |
| 缺省发现 | 优先按案例顶层或 inputs、input、materials、files 中的稿件、文献库和证据声明查找。无声明时按 case.json 同目录下的扩展名与常见文件名筛选，稿件候选不唯一即提示显式选取 |
| 非默认产物 | 采用契约明确的产物路径。门禁支持 artifact/file/path 等常见路径字段和相对输出目录的显式参数 |

当输入有多个稿件或不寻常文件名，直接传入明确路径。CNKI 提供 UTF-8 的带标签文本，CSS/网页视觉呈现与压缩容器中的截取须打开真实原件校对。带替代题名的条目可以提供 BibTeX alternate_title、CSL-JSON translated-title 或表中相应导出标签。

## 四份工作文件与重排

| 工作文件 | 读法 |
| --- | --- |
| `contract_summary.json` | 案例 ID、原始契约、推得的顶层必选字段、体例及其推断依据、可提取的声明路径。任务文字可能提到多个体例，以真实要求为准 |
| `claim_audit_queue.md` | 用行列定位旧引文、含数字或其他证据线索的命题和可能的漏引点。列旧号、键、作者年份、题名和 DOI 候选、版本或元数据冲突及四种候选格式。文件名和题名或键一致的语料也可作为候选定位 |
| `citation_outline.json` | 文件与条目 SHA-256、原字段、源条目序号、归并和保留理由、旧号和键的候选、首现顺序和脚注锚点 |
| `citation_workbench.md` | 整库四种题录候选。数字视图优先排列已匹配的首现条目，APA 后缀按工作台整库生成，最终号码和后缀以成稿为准 |

带 `--renumber` 时同时生成 `renumber_plan.json` 和 `draft_renumbered.md`。范围先展开，再依旧号首现分配连续新号。数字试排保留上标外壳与组合次序。独立书目由编辑器按映射同步。单段单行内嵌数字书目随正文重排，未引条目保留在尾部并列在计划中。重复旧号、多套编号或无法展开的范围需查看 `blockers`，此时试排稿保留原文。TeX 保留源码文本，DOCX 试排是提取段落的审阅稿。键诊断报告孤引、正文重引、库中重复键、未引键和 `nocite`。

引文启发式按物理行内句段扫描。跨折行长句、叙述式引用、复合 TeX 宏、浮动图表及多个独立书目需要对照原件。工作队列中的元数据匹配和回链用于定位素材，逐句查证以实际内容为准。

`verify_report.json` 的 `status: success` 对应退出 0，即便仍有领域告警。`errors` 收录非法 JSON、标识与运行字段、契约顶层错误、产物路径、编码和明显的围栏或 LaTeX 结构问题。嵌套契约约束和闭合对象里的自定义字段在 `warnings` 提醒人工按原契约复核。合同支持常见 schema、字段对象、字段列表和包装写法。实际成品的发布状态由 `result.json` 自身记录。若产物字段是内联内容或自动识别不到路径，可用 `--manuscript` 和 `--refs` 指定已保存的文件继续做 QA。

## 增益、限制与维护

无工具时，Agent 通常要在每次修改后重新核对编号、范围和书目对应。此流程固定输入指纹、首现索引、字段映射和归并证据，再从最后保存的产物直接复扫。它把人工核查留给论断的原文支持、载体区别、缺项、语义迁移和排版。以 [自评协议](references/self_eval_benchmark.md) 对照运行，实际增益以同料对照和可复核记录衡量。

四种格式是以真实已知字段生成的候选。需复核刊名缩写、卷期和在线优先条目、机构作者、复杂姓名、出版社、URL 标点及引用管理器规则。自然语言作者—年份、图表号与数字引文的歧义、多个独立书目、跨文件编译、LaTeX 私有宏和 PDF 预览需人工核对。脚本工作台不解析证据 PDF 的内容，登记其字节并由 Agent 打开查看。

更新标签表时保留可读列与导入标记，增加格式覆盖时复跑最小示例和压力矩阵。记录同输入与同产物的哈希、工具版本和回归用例。新增未经覆盖的格式先做真实导出往返检查，再更新使用说明。
