# 文献总结与结构化笔记 v2.0

这个 Skill 把论文按原节顺序整理成可编辑 Markdown，配套五问卡片、三类限制、可检索术语和精确证据。一个脚本读取实际论文并给出定位，另一个检查两份已经保存的交付文件。阅读 Agent 负责论文理解、证据核对与状态定稿。

## 开始使用

使用 Python 3.9 或更新版本，两个脚本只使用标准库。PDF 文本索引可使用 Poppler 的 `pdftotext`。无工具或无文本页时，索引保存事实诊断，可以在有条件时查看页面图像或使用运行环境提供的 OCR。
Harbor 从 `/skills/weekly-skill` 加载，按 [SKILL.md](SKILL.md) 的四步执行。独立模式可从 Skill 目录运行。以下命令中的目录应由调用者选为可写位置，示例用独立目录：

```sh
PYTHONDONTWRITEBYTECODE=1 python3 scripts/extract_paper_skeleton.py \
  --input /path/to/paper.md --case-id local-reading \
  --work-dir /path/to/run/work --out-dir /path/to/run/output --init-checkpoint
# 读取原文，写 structured_notes.md，并按内容核验进度更新 result.json。
PYTHONDONTWRITEBYTECODE=1 python3 scripts/verify_notes.py \
  --work-dir /path/to/run/work --out-dir /path/to/run/output
```

[最小示例](examples/minimal_example.md) 包含完整材料、案例契约、直接成稿和核验命令。
本地带契约运行时传 `--case-json /path/to/input/case.json`，省略 `--task-md` 时读取案例文件同目录的 `task.md`。
独立模式的合适用途是自选材料精读和格式调试。需要验证案例字段时，使用原始案例文件执行脚本。

## 命令参数

| 参数 | 提取 | 校验 | 缺省行为 |
| --- | --- | --- | --- |
| `--case-json PATH` | ✓ | ✓ | Harbor 用 `/input/case.json`。校验可复用骨架记录的原始案例路径 |
| `--task-md PATH` | ✓ | | 同目录 `task.md`。独立模式可选 |
| `--input PATH` | ✓ | | 可重复指定精确材料路径。相对路径从当前目录解析 |
| `--case-id ID` | ✓ | | 仅在独立模式采用，缺省为 `local-input` |
| `--work-dir DIR` | ✓ | ✓ | `/app/work` |
| `--out-dir DIR` | ✓ | ✓ | `/app/output` |
| `--init-checkpoint` | ✓ | | 尚无结果文件时写含来源清单的 `partial` |
| `--notes PATH` | | ✓ | `structured_notes.md`。相对路径从输出目录解析，绝对路径也须位于输出目录内 |

不用 `--input` 时优先按 case 中明示的材料路径定位，案例内的相对路径从 `case.json` 所在目录解析。本地 `file:` URI 也可作为定位。
材料对象同时提供 `path` 和 `filename` 时使用 `path`。明示路径缺失时记录诊断，只有案例没有任何材料定位时才扫描输入目录。
若材料清单使用未被脚本识别的形状，由 Agent 核对真实挂载，再逐个传 `--input`。可同时提供 `--case-json` 保留原契约。

## 读写文件

| 文件 | 用途 |
| --- | --- |
| `work/paper_skeleton.json` | 原始来源指纹与身份线索、逐篇章节及父节、段落、图表和数字候选、抽取诊断 |
| `output/structured_notes.md` | 最终可编辑正文，按原节顺序写笔记、五问卡片、待核查问题与知识点 |
| `output/result.json` | 保留真正的 `case_id`、状态、来源、证据、实际产物路径与契约字段 |
| `work/verify_report.json` | `ok`、`errors` 和 `warnings`，每次核验重新生成 |

骨架按篇提供 `sections`、`paragraphs` 和 `clues`。章节条目包含 `id`、`title`、`level`、`parent_id` 与 `anchor`。段落带 `section_id`，位于首节之前的材料可为 `null`。PDF 的 `page_count` 来自保留换页符的抽取结果，段落位置在每页从 1 起计数。候选数字为便于查找保留的原始词元，需回原版确认语义、单位及分母。指纹来自实际读到的文件字节。
`identity_hints` 只给出前部文本中的 DOI 或 arXiv 线索。最终稿本身份须查题名页、出版标记、日期和版本说明。

## 支持格式及限制

| 格式 | 可用定位 | 精读时复核 |
| --- | --- | --- |
| PDF | 物理页、页内段落与原图表编号 | 图表、公式、OCR、跨栏、页脚或未编号标题 |
| Markdown | ATX 标题层级、段落行与题注行 | 非 ATX 标题、任务范围、引用与围栏 |
| TXT | 行号、常见标题或编号标题 | 自定义标题、断行及分栏 |
| JSON | RFC 6901 Pointer，已提供的段落 ID | 非标准结构由字段定位，章节需结合实际层级 |
| XML | 常见论文节、段落原生 ID 与元素路径 | 命名空间重名、混排元素、表格与公式语义 |

`pdftotext` 使用布局模式。未编号的自定义标题、跨页和双栏需要人工复核页图；扫描页、密码保护和坏页以诊断进入接管流程。
Markdown 机械检查覆盖常用行内链接和引用定义、反引号与波浪线围栏，包括常见引用块。复杂 Markdown 写法可同时在渲染器中查看。

## 契约和结束状态

校验支持直接字段映射、必填字段清单、常见 schema 包装，及 `required`、`type`、`properties`、`items`、`minItems`、`const`、`enum`、`allOf`、`additionalProperties`。直接字段映射的字段视为必填，schema 的 `properties` 用 `required` 指定必填。闭合约束按它所在的对象或分支检查。布尔值与数字区分，数值相等的整数和整值浮点数按 JSON 数值比较。红线类型错误或缺少声明的本地产物会使校验失败。
复杂 schema 关键字会生成待人工核对提示。收到提示时读回原契约，确认剩余约束并如实决定状态。如果封闭契约与题面必需字段直接冲突，记录具体冲突与需裁定的位置。

最终编辑并保存笔记和 JSON 后，运行一次校验。退出码 `0` 允许继续核对科学提示，退出码 `1` 指向必须修正的错误。
有范围约束、标题候选歧义或页码版本差异时，结合任务与原文判断提示。确认范围内原文、笔记、证据及契约全部核实后，必须在保存的 JSON 中把 `status` 设置为 `"success"`，并对这次保存执行校验。
需要接管时指出位置及下一步。定位与写法可查 [卡片与失分处理](references/notes_rubric_and_failure_modes.md)。
