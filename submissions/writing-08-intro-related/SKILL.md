---
name: academic-intro-related-writer
description: 依据实际科研材料撰写、改写或核查学术引言与相关工作，比较技术路线，追溯研究空白与贡献，核对引文和原文摘录，并交付可编辑的章节与结构化证据。
---

# 引言与相关工作写作

Harbor 把本 Skill 安装在 `/skills/weekly-skill`。运行时先读 `/input/task.md` 和 `/input/case.json`，在 `/app/work` 整理证据和暂存稿件，在 `/app/output` 交付可编辑稿与 `result.json`。逐项保留原样的 `case_id`、`status`、`sources`、`uncertainty`、`change_records`，以及案例 `output_contract` 所有要求的业务字段。状态、来源和修改记录写实际情况。素材以实际输入文件或论文原件为准。

`task.md` 决定写作动作、受众、语言、长度、体例、目标章节和修改范围。`output_contract` 决定结果键、结构、必填、类型、常量和文件声明，覆盖本页的示例字段与默认产物命名。案例要 LaTeX 时可直接交付 `\section{Introduction}` 和 `\section{Related Work}` 的完整内容。要 Markdown 时提供可编辑的对应章节。若要求内联正文，正文放入所指字段。若要求路径，先交付实际文件再引用路径。需要可编辑 Office、幻灯片或图表时，同时保留真实渲染预览。记录材料缺口、工具失败和任务未完成各自的影响。

每案预算为 **64 次模型请求、900 秒墙钟、每响应 16k tokens（16,384，含推理）**。第一次进 Shell 时保存统一的启动时间。按从开跑累计的秒数安排交付，随核心证据增量修订。

| 时点 | 应完成的工作 |
| --- | --- |
| **≤150s** | 读任务和契约，登记核心文献与本文锚点，选定可以复核的比较轴和空白。未读取的页列待查。 |
| **≤660s** | 写出任务要求的正文，保存依据已读证据完成的首版。关键材料仍缺时用案例允许的 `partial` 状态写明影响。 |
| **≤780s** | 用审计定位引文、元数据和摘录差异，优先修正会改动事实、空白推导或贡献强度的句子。 |
| **≤840s** | 保存当前最终稿，运行 `finalize` 和只读 `verify`，对照契约和产物。 |
| **841–900s** | 保留已核实的产物，处理影响可读性和契约的剩余硬伤。 |

## 在 Harbor 执行

### 1. 确认合同与可用证据

```bash
export PYTHONDONTWRITEBYTECODE=1
W08_SKILL=/skills/weekly-skill
W08_WORK=/app/work
W08_STARTED_AT=$(date +%s)
mkdir -p "$W08_WORK"
cd "$W08_WORK"
sed -n '1,160p' /input/task.md
python3 "$W08_SKILL/scripts/extract_lit_pro.py" probe --started-at "$W08_STARTED_AT"
python3 "$W08_SKILL/scripts/extract_lit_pro.py" read --section Contract --range 1:16
python3 "$W08_SKILL/scripts/extract_lit_pro.py" read --section Literature --range 1:35
python3 "$W08_SKILL/scripts/extract_lit_pro.py" read --section Paper --range 1:24
```

任务较长时继续分段读完，直接查看 `case.json` 中的任务相关字段。`source_index.json` 保存输入文件指纹、原合同、排版线索、文献卡和本文候选锚点。按案例或任务声明的路径找原件。材料未声明时，探针发现输入目录中支持的文件。摘要及材料角色仅作导航，实际证据来自对应原文、设计底稿、结果或图表。题录卡里缺失的作者、年份、方法、指标和局限保留空值。额外的候选来源和未处理文件可在 `Files` 或 `Issues` 中定位。

```bash
python3 "$W08_SKILL/scripts/extract_lit_pro.py" read --section Files --range 1:35
python3 "$W08_SKILL/scripts/extract_lit_pro.py" read --section Issues --range 1:25
python3 "$W08_SKILL/scripts/extract_lit_pro.py" read --section Literature --grep 'limitation|core' --range 1:24
python3 "$W08_SKILL/scripts/extract_lit_pro.py" clock --started-at "$W08_STARTED_AT"
```

原文过长时，把 `--source` 指向索引里的输入相对路径，再用 `--range 11:35` 读取。PDF 加 `--page 3` 读取第三个物理页。`--section` 可选标题，`--grep` 可作正则筛选，`--range` 按筛选后的匹配序号截取，打印的行号仍指原来源。PDF 抽取的行号是回找线索，正式引证优先附页、段、图表或节。复杂表格、图片型 PDF 或字体错映射需要在可用工具中检查原页。若页无法读取，将受影响的说法限定为其他材料能确认的范围。

### 2. 从证据写到正文

**背景漏斗。** 先给目标读者一个具体对象、输入和约束，接着写问题的重要后果、现有能力和剩余困难。每段应推进读者对同一研究问题的理解。开篇可从工作流断点、适用条件、待解释的不一致或评价目标进入，用材料提供的事实交代影响。一句同时涉及已知事实与本文判断时，分别给事实定位和推断措辞。沿旧稿修订时先辨认其中的有效证据及必须保留的术语。

**主题聚类与比较。** 以实际研究问题、可用信息或方法路线分组。先说明各组如何处理共同任务，再用同一维度比较，例如输入假设、标注依赖、适用范围、评价对象或资源条件。将代表性文献接到各自的具体论断，并写清组内变体或例外。两个看似相同的指标也要核实样本、分母、协议和方向。无法对齐实验时，可比较论文明确报告的条件和能力。避免跨来源挪用数值、改写时丢失限定词，或在段尾堆放无对应论断的引用。论文版本、作者、年份、发表场所和证据位置都需保留。

**由已引限制推出空白。** 在稿中落实「这类工作能做什么 → 适用在哪些条件 → 哪个条件或评价对象仍缺证据 → 本文如何处置」。把作者原文的限制、根据材料读出的边界以及写作者提出的研究问题分别定位与措辞。做一次反事实核对。假设已有方法完整解决了本稿定义的问题，回到已引材料定位哪一个前提、目标或结果证据与该假设不相容。如果只读到部分公开章节，措辞限定为“所给材料未报告”，并说明要验证的后续材料。优先采用能证明的场景空白、评价空白或尚未解消的条件差异。声明整领域的缺失、首创或普适性需要案例材料确实覆盖该断言。

**贡献逐项绑定。** 每项用具体动词说明交付对象、目标条件和可以验证的范围，并连接本文方法、实验、图表或可编辑产物。将每项贡献映射到前述空白，并区分已实现的机制、已完成的实验与待验证的计划。型号、样本数、指标、提升幅度、显著性、适用集合按原来源逐一核对。仅有设计底稿时可写流程或可交付的设计。仅有单一工况的观测时，把贡献限定于该工况。对数值作换算时保留分母、原精度和上下文。证据不足的贡献或比较写入 `uncertainty`，记录删除、弱化或待办位置到 `change_records`。

引文用任务指定的命令或样式。LaTeX 用输入存在的键，保持命令、环境、花括号和跨文件路径完整。数字式逐一给标签与作品的显式映射，并检查正文编号、范围与清单一致。作者年份式复核姓、多人格式、年和同年后缀，核实预印本与发表版使用了对应的日期和来源。Markdown 按任务选择 Pandoc 键、明确编号或作者年份。双语稿共享引文和证据表，逐句检查条件、比较方向、语气、专名和单位。案例只需其中一个片段时以给定范围完成编辑，并注明全文衔接需要的材料。

记录对照时，用 `sources` 把正文句段或贡献项连接到材料里的可定位文本。每个需要审计的贡献或转述记录 `kind`、`claim`、`anchor` 和逐字 `quote`，他人工作与空白尽量补 `cite_key`。中文原文保持标点。跨行原文保留实际换行。把正文转述写在稿中，把材料原句写入摘录字段。页、行、文件路径和 JSON Pointer 的可接受形式见使用说明。逐字命中以后，继续核实命中句是否确实支持稿件的范围、因果强度与比较关系。 [使用说明](README.md) · [写作与复核量规](references/rubric.md)

### 3. 保存已写出的稿件

按案例实际体例在 `/app/work` 保存可编辑章节和 `delivery.json`。下面第一组命令适用于分文件 Markdown 章节。假设结果已用 `sections` 声明两个路径，并含原合同字段及实际查到的证据。文件名和目标字段以当案合同为准。第二组适用于内联交付，两组按实际产物择一使用。

```bash
python3 "$W08_SKILL/scripts/verify_intro_pro.py" deliver \
  --payload "$W08_WORK/delivery.json" \
  --artifact "$W08_WORK/introduction.md=sections/introduction.md" \
  --artifact "$W08_WORK/related_work.md=sections/related_work.md"
```

```bash
python3 "$W08_SKILL/scripts/verify_intro_pro.py" deliver --payload "$W08_WORK/delivery.json"
```

同一案例增量交付时，payload 顶层字段更新已有对应字段，其他字段继续保留。在写入前，交付助手检查结构与引用的文件是否实际存在；字段或文件有硬伤时先修成可验的真实稿。若契约限制了可用状态或要求当前还不可提供的产物，先在工作区保存真实正文和缺项，等具备合法的实际交付再发布。完成度由写作者判断并写入主结果。

### 4. 审计、修稿和终审

```bash
python3 "$W08_SKILL/scripts/audit_intro_related.py"
python3 -m json.tool "$W08_WORK/intro_audit.json" | sed -n '1,120p'
python3 "$W08_SKILL/scripts/extract_lit_pro.py" clock --started-at "$W08_STARTED_AT"
```

若任务使用自定义产物路径，通过 `--manuscript` 传递实际文稿路径。若交付独立文献库，可加 `--bib` 校对导出库。先读 `counts` 与 `warnings`，再沿 `location` 对照原件。检查背景、比较、空白和贡献四部分的实际承接关系，处理 `UNKNOWN_CITATION`、`MISSING_CORE_CITATION`、作者年份差异和数字标签歧义。回到源行处理 `QUOTE_MISMATCH`。最近匹配仅供搜寻，替换摘录前确认说法是否仍得到支持。标题或摘要缺少的事实留在待确认项中。修改稿件、引文清单或证据表后，再以 `deliver` 保存当前版本并重跑审计。

```bash
python3 "$W08_SKILL/scripts/verify_intro_pro.py" finalize
python3 "$W08_SKILL/scripts/verify_intro_pro.py" verify > "$W08_WORK/verify_report.json"
sed -n '1,140p' "$W08_WORK/verify_report.json"
```

`finalize` 在显式调用时保存结果及匹配本轮正文和证据的 `self_check`，遵循合同允许的字段。若尚未运行审计或审计对应旧文稿，摘要记录实际状态。`verify` 只读取产物并把 JSON 报告输出到标准输出。报告的 `status="success"` 表示结构通过。正则识别的套话、覆盖、缺引与证据提示进入 `warnings[]`，退出码为 0。修复 `errors[]` 的实际结构、重复键、常量类型、缺失产物、替换字符或未闭合排版。最后确认稿件可继续编辑，主结果按完成度写 `success` 或 `partial` 等合同允许的真实状态，并保留未确定内容的影响和来源。用本地示例可复现从探针到终审的完整 CLI 路径。 [本地示例](examples/minimal_example.md) · [复核对照](references/self_eval_benchmark.md)

## Example A · Illustrative Example / 示例

馆内标签的案例要求两份 Markdown 章节和引文台账。流程与观测条件均有落点，两个比较来源各给出能够核对的限制。此处保留两个空白来源和两条贡献映射，完整可运行版本还包含背景、转述及完整的审计计数。

```json
{
  "case_id": "illustrative-label-lines",
  "status": "success",
  "example_tag": "Illustrative Example",
  "style_code": 1,
  "sections": [
    {"name": "引言", "path": "sections/introduction.md"},
    {"name": "相关工作", "path": "sections/related_work.md"}
  ],
  "citations": [
    {"cite_key": "qiu2020", "authors": ["Qiu, Lina", "Rao, Devi"], "year": "2020", "venue": "Illustrative Museum Imaging Notes"},
    {"cite_key": "marin2022", "authors": ["Marin, Eva"], "year": "2022", "venue": "Illustrative Label Digitization Workshop"}
  ],
  "gap_sources": [
    {"kind": "gap", "cite_key": "qiu2020", "anchor": "route_notes.md:L6", "quote": "作者未在有色标签边框上验证行投影。"},
    {"kind": "gap", "cite_key": "marin2022", "anchor": "route_notes.md:L11", "quote": "作者只检查掩膜范围，未评估文本行边界。"}
  ],
  "sources": [
    {"kind": "contribution", "claim": "固定色域掩膜接续行投影", "anchor": "paper_notes.txt:L3", "quote": "先生成固定色域掩膜，再计算行投影。"},
    {"kind": "contribution", "claim": "固定灯位样张的逐图边界误差", "anchor": "paper_notes.txt:L4", "quote": "在 24 张固定灯位的样张上记录每图行边界绝对像素误差。"}
  ],
  "uncertainty": ["变化灯位及路线间误差差值未评估。"],
  "change_records": [{"location": "引言 / 研究空白", "reason": "用有色边框条件和行边界指标界定研究问题。"}],
  "self_check": {"verification": "success", "audit_status": "passed", "warning_count": 0, "files_checked": 2,
    "sections_covered": ["background", "related_work", "gap", "contributions"]}
}
```

## Example B · Illustrative Example / 示例

任务要求撰写城市街牌图像索引的英文 LaTeX 章节，并对比两个工作的方法。所给附件只确认一篇作品的题录。先交付可编辑的背景和已经核实的相关工作范围，记录对比与贡献还需补入哪些证据。

```json
{
  "case_id": "illustrative-street-sign-catalog",
  "status": "partial",
  "manuscript_latex": "\\section{Introduction}\nThe proposed catalog is intended to link each sign image to its street segment.\n\n\\section{Related Work}\nThe supplied bibliography lists a catalog of sign photographs \\cite{mendez2021}. Its method and evaluation are pending review of the full text.",
  "sources": [
    {"kind": "background", "claim": "Catalog links images to street segments", "anchor": "scope.txt:L2",
     "quote": "Each sign image will be linked to its street segment."},
    {"kind": "bibliography", "cite_key": "mendez2021", "claim": "Bibliographic title",
     "anchor": "references.bib:L3", "quote": "A catalog of sign photographs"}
  ],
  "uncertainty": ["Only the title record for mendez2021 was supplied. The method, evaluation and proposed comparison require the paper or its method and result excerpts."],
  "change_records": [{"location": "Related Work", "reason": "Retained the bibliographic fact and deferred a methods comparison."}],
  "self_check": {"verification": "success", "audit_status": "review"}
}
```
