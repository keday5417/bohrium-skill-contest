---
name: academic-language-polisher
description: 润色中文、英文或双语科研稿件、摘要、学位论文、项目申请和审稿回复。按句改善语法、术语与学术语域，守住主张、数据、引文和公式，交付可编辑稿及可回查的修改记录。
metadata:
  version: "4.0"
---

# 学术语言润色

Harbor 将本技能安装到 `/skills/weekly-skill`。读取只读的 `/input/case.json`、`/input/task.md` 和实际材料，在 `/app/work` 暂存，在 `/app/output` 交付正文、附属产物与 `/app/output/result.json`。以 `task.md` 确定具体动作、编辑范围、语言、体裁和证据范围。以原始 `case.json.output_contract` 确定实际输出键名、类型和产物。契约指定的正文字段、术语表、变更详情或产物路径优先覆盖本页示范名称。始终保留原 `case_id` 及运行字段 `status`、`sources`、`uncertainty`、`change_records`。只把实有文件和原文当作事实依据。纯问答按问题作答。

预算为 **64 次模型请求、900 秒、单次回复 16384 tokens（16k，含推理）**。第一条探针开始记本工作区墙钟，平台时间可能已先开始，取两个时钟中较紧的余量。请求数按会话实际调用另行观察。

| 闸门 | 本次交付动作 |
| --- | --- |
| `<=150s` | 先交一份含已读来源、已处理正文和未完成范围的真实 `partial`，同时保存已有的可编辑稿。 |
| `<=660s` | 完成原定范围的批次和术语回扫，660 秒停止扩张，冻结新的改写范围。 |
| `<=780s` | 回读限定、否定、表述和术语例外，780 秒后只修 error，登记未解事项。 |
| `<=840s` | 完成终审并 `finalize`，复验最后版本。预留到 900 秒的时间处理落盘和门禁问题。 |

## 1. 探针和句索引

在同一 Bash 会话运行。若安装名不同，用列出的实际目录定位脚本。独立执行时换成已有的本地脚本、输入、工作区与交付目录。

~~~bash
export PYTHONDONTWRITEBYTECODE=1
S=/skills/weekly-skill/scripts
if [[ ! -r "$S/analyze_manuscript_pro.py" ]]; then
  ls -d /skills/*/scripts 2>/dev/null
  for candidate in /skills/*/scripts; do
    if [[ -r "$candidate/analyze_manuscript_pro.py" ]]; then
      S="$candidate"
      break
    fi
  done
fi
I=/input
W=/app/work
O=/app/output
C="$I/case.json"
T="$I/task.md"
mkdir -p "$W/stage"
python3 "$S/analyze_manuscript_pro.py" probe \
  --case-json "$C" --task-md "$T" --work-dir "$W"
~~~

先读任务原文与案例契约，按文件内容确认哪个版本是改稿目标。探针报告声明的材料、可用性、字段和产物约定。发现多个候选或标签可疑时，复读文件头、节名和任务描述，在数组中加入实际目标的 `--input "$文件路径"`。`--reference` 可重复传证据、术语表或风格指南，便于引文回查。只有一个明确声明的稿件时可保留空数组。长 PDF 先核实任务需要的页，必要时先交手工回查后完成的部分。

~~~bash
MANUSCRIPTS=()
REFERENCES=()
python3 "$S/analyze_manuscript_pro.py" analyze \
  --case-json "$C" --task-md "$T" --work-dir "$W" \
  "${MANUSCRIPTS[@]}" "${REFERENCES[@]}"
python3 "$S/analyze_manuscript_pro.py" slice --work-dir "$W" --batch 1 --batch-size 8
python3 "$S/analyze_manuscript_pro.py" slice --work-dir "$W" --range S001:S003
~~~

分析只保存 `manuscript_index.json`、`manuscript_units.md` 与工作区计时标记。原文句使用 `S001` 起的稳定编号，结合来源 `D001`、段 `P001`、节、行及实际页或键定位。固定输入顺序后复用原索引。按 `--section` 筛节，按 `--grep` 匹配正则，用 `next_batch` 继续同一筛选范围。遇到 `next_offset`，用 `--range` 单独选该 ID，传 `--offset` 续读。脚本限制切片的回复体积，改同一批前后句时保留邻段上下文。

## 2. 锁定术语和体裁

从索引查候选全称、缩写和跨节复用，再到原文和实际术语表确认概念。优先解决摘要、结果、图注和跨章频繁出现的术语。写入 `$W/glossary.json` 的 `terms` 与 `exceptions`。每一术语可声明 `id`、`preferred`、`accepted`、`variants` 和定义适用的 `section`。缩写首次出现核实全称，摘要、图注等独立阅读单元按目标体例安排。中英文短称逐个对齐到概念，大小写和连字符按指定形式锁定。词形相同而义项不同的例外要指向原句 ID、实际词形和理由，必要时附改文中的精确短语限定该次出现。

体裁以实有样式文件为先。论文结果把指标贴近参照，学位论文核对章节的局部首次定义。申请书区分已观测、拟开展和预期产出，审稿回复对齐意见号和实际改稿位置。目标不明时沿用稿件中一致的体例，记明假设。

## 3. 分批编辑和增量交付

1. **改得对。** 先修主谓、时态、词性、搭配、冠词、标点和逻辑主语。长句先标条件、动作、观察及其关系，必要时拆句。处理指代时沿上一句和事实底稿找唯一对象。译文先确定主语与谓语，再安排信息顺序。中文将空泛的“开展……工作”还原到动作及对象，保留有特定含义的程序名称。
2. **说得像。** 每批先选一段对齐目标期刊或读者的语气，随后按同一标准推进。段首先给读者已知的比较对象或研究环节，再展开核心发现。每个小节头分开通读，独立可读的摘要和图注核对缩写、主体与组别。
3. **没改坏。** 在回读时列原句的对象、条件、方向、时间、分母和证据姿态。核实改后每项仍能指回原句。按句回查符号、精度、上下限、显著性与负结果。保持观察、相关、解释、因果和推广的边界。保留代码、公式、图表与参考文献的归属。参数冲突时记录两处原始位置和对应条件，只有证据支持的更正才写入主稿。
4. **讲得清。** 每条实质改动关联原句 ID，并写精确 `before`、落盘 `after`、`edit_type` 和具体 `reason`。把施事的澄清、单位的保留、第一人称的体例或否定的范围写成可复核理由。合并连续原句时用 `sentence_ids`，按原稿段落里的实际跨度记录 `before`。拆句对应同一原 ID，`after` 覆盖最终稿连续改句。同一源域内未改句仍保留在全文。

优先修任务点名的位置和最易误读的主张，每批完成后按原文顺序合入全文。确认哪一词限定哪一断言，尤其是 `not all`、`not significant`、`may only`、`under`、`unless` 和“提示”。同一数值在两个组别互换时，词形可以完全一致，回读要按组别、指标、时间和分母配对。修改引文排版后核对引用内容、邻近断言及实际图表面板。PDF 提取遇到错列、缺页或数学字符不清就回看实际页，中英日混排保留需作者确认的名称。相关句型和人工复核见 [润色工艺](references/polish_rubric_and_patterns.md)。

在工作区保存真实草稿和阶段 JSON。以下命令适用于案例要求普通 Markdown 的情况。文件名按契约设置，内联文本场景只发布阶段 JSON。提交首份阶段结果时，将实际读过的来源、已改内容、未处理范围与原因写入 `result.json`。记录 `sources` 中的 `path`、`sentence_id`、节、行、页或 JSON 键等。带 `quote` 时逐字引用原件，包括标点和空格。缺文件、证据冲突和工具失败分别写明位置、影响和需要的材料。

~~~bash
R="$W/stage/result.json"
P="$W/stage/polished.md"
A="$W/polish_audit.json"
# Agent saves the actual partial JSON and the editable draft at R and P.
python3 "$S/verify_polish_pro.py" deliver --case-json "$C" --output-dir "$O" \
  --result "$R" --artifact "$P=polished.md"
# Inline-only contract:
# python3 "$S/verify_polish_pro.py" deliver --case-json "$C" --output-dir "$O" --result "$R"
~~~

每批同步修改正文、记录、来源和完成范围，再发布同名产物。产物路径相对于 `/app/output`。Office、幻灯片及图形按题面附实际渲染的 PDF / PNG 预览。

## 4. 逐句审计并处理发现

~~~bash
python3 "$S/audit_polish_pro.py" --work-dir "$W" --polished "$P" \
  --result "$R" --glossary "$W/glossary.json" --report "$A"
# Inline text uses --text-field with the exact top-level contract key in place of --polished.
# Inspect A and apply fixes to the same staged manuscript and result before rerunning.
~~~

审计按记录和真实落盘文本对齐，回查段句顺序。查看 `counts`、`by_code`、`metrics` 及前若干条 `issues`。发现漏句或顺序错位时先恢复可读全文。数值或引文公式变化按原件纠正。变体和词性经过原件确认后，按句登记可说明的术语例外。限定、因果、显著性和否定命中 `warn` 时，复述其管辖命题，并在修改理由或 `uncertainty` 说明决定。补齐实质改动记录，按报告中的最接近原文校正 `quote` 和定位，复跑审计确认修订与记录同步。

先遮住记录通读成稿，再对照原文复核证据。经授权调整句序或引用体例时，记录原位置、落盘位置和依据。表格、多栏 PDF、同名缩写、译文主体和限定辖域回到原件核实。

## 5. 显式终结和只读验收

~~~bash
python3 "$S/verify_polish_pro.py" deliver --case-json "$C" --output-dir "$O" \
  --result "$R" --artifact "$P=polished.md"
python3 "$S/verify_polish_pro.py" finalize --case-json "$C" --work-dir "$W" \
  --output-dir "$O" --audit "$A"
python3 "$S/verify_polish_pro.py" verify --case-json "$C" --work-dir "$W" \
  --output-dir "$O" --audit "$A"
~~~

`deliver` 发布明确列出的文件及阶段 JSON。调用前检查阶段状态和实际路径。全部原定范围、来源与格式要求已经核实后，在阶段结果显式记录 `success`。还缺关键材料、章节、引用核实或可编辑文件时，使用 `partial` 或契约指定的对应状态。若只需调整最后的状态，可对 `finalize` 明确传入 `--status`。它核对候选结果及产物，将可用的分析、逐句审计和验收统计合入 `self_check`。门禁未过时保留前一版本。审核时确认本次 `--audit` 对应落盘的版本。产物、来源或变更记录指纹不同会产生回读提示，重新审计并复验。

只读 `verify` 报告写在工作区。报告 `status="success"` 表示门禁通过，`result_status` 仍反映编辑完成度。结构硬伤包括损坏或重复键的 JSON、缺少运行键或契约必填项、原案例标识错配、显式类型或常量不合规、声明产物不存在或越界、替换字符 U+FFFD 以及未闭合 Markdown 围栏。额外字段可保留。对话残留、语域、术语、LaTeX 环境、疑似字形异常和审计发现进入 `warnings[]`，门禁可退出 0。先修 `errors[]`，再按原文处理每项 `warnings[]`，最后核对实际交付中的正文、记录、来源和边界一致。

本地调用与契约、对齐字段说明见 [README](README.md)。[可运行示例](examples/minimal_example.md) 包含完整案例和文件。[评分证据索引](references/rubric.md) 对应题面验收项，[同材料对照](references/self_eval_benchmark.md) 提供可复查评阅口径。

## Illustrative Example A · 完整润色

合成光学稿覆盖摘要及方法。原句、术语账和可编辑 Markdown 见 [示例源稿](examples/input/success/draft.md) 与 [示例成稿](examples/output/success/polished.md)。审计定位了动词 control 的一次合法复用。以下结果按示例契约保存完整正文和修改记录。

~~~json
{
  "case_id": "illustrative-optical-edit",
  "status": "success",
  "sample_label": "Illustrative Example A",
  "polished_text": "# Abstract\n\nThe optical bench may detect a 2.50 mV shift in the reference trace (RT) at 40 Hz (Fig. 2) [4]. We did not observe a significant shift in the comparison trace.\n\n# Methods\n\nThe reference trace was acquired at 40 Hz. A shutter was used to control stray light. For each trace, the offset is computed as $d = y - y_0$.\n",
  "manuscript_path": "polished.md",
  "evidence_version": 1,
  "sources": [
    {
      "path": "draft.md",
      "sentence_id": "S001",
      "section": "Abstract",
      "line": 3,
      "quote": "a 2.50 mV shift in the reference trace (RT) at 40 Hz (Fig. 2) [4]"
    },
    {
      "path": "draft.md",
      "sentence_id": "S002",
      "section": "Abstract",
      "line": 3,
      "quote": "We did not observe a significant shift in the comparison trace."
    },
    {
      "path": "draft.md",
      "sentence_id": "S005",
      "section": "Methods",
      "line": 7,
      "quote": "$d = y - y_0$"
    }
  ],
  "uncertainty": [],
  "change_records": [
    {
      "sentence_id": "S001",
      "before": "The optical bench may detects a 2.50 mV shift in the reference trace (RT) at 40 Hz (Fig. 2) [4].",
      "after": "The optical bench may detect a 2.50 mV shift in the reference trace (RT) at 40 Hz (Fig. 2) [4].",
      "edit_type": "grammar",
      "reason": "Use the base form after may and preserve the reported precision and references."
    },
    {
      "sentence_id": "S003",
      "before": "The control trace was acquired at 40 Hz.",
      "after": "The reference trace was acquired at 40 Hz.",
      "edit_type": "term",
      "reason": "Apply the task glossary to the same reference trace in Methods."
    },
    {
      "sentence_id": "S005",
      "before": "For each trace, the offset are computed as $d = y - y_0$.",
      "after": "For each trace, the offset is computed as $d = y - y_0$.",
      "edit_type": "grammar",
      "reason": "Match the verb to the singular offset, preserving the defining expression."
    }
  ],
  "self_check": {
    "analysis": {
      "sources": 3,
      "documents": 1,
      "paragraphs": 2,
      "sentences": 5,
      "diagnostics": 0
    },
    "verify": {
      "status": "success",
      "errors": 0,
      "warnings": 0,
      "artifacts": 1
    },
    "audit": {
      "ok": true,
      "counts": {
        "error": 0,
        "warn": 0,
        "info": 1
      },
      "metrics": {
        "source_sentences": 5,
        "revised_sentences": 5,
        "aligned_sentences": 5,
        "changed_sentences": 3,
        "change_records_valid": 3,
        "quotes_checked": 3,
        "quotes_valid": 3
      },
      "by_code": {
        "TERM_EXCEPTION": 1
      }
    }
  }
}
~~~

## Illustrative Example B · 材料缺失

示例案例要求合并方法与局限。输入仅有方法原文，分析发现案例列出的 `limitations.md` 缺失，已核实部分保留可编辑文本及原句。

~~~json
{
  "case_id": "illustrative-missing-section",
  "status": "partial",
  "sample_label": "Illustrative Example B",
  "edited_text": "# Methods\n\nThe holder was positioned 8 mm from the screen.\n",
  "scope_remaining": [
    "Limitations"
  ],
  "sources": [
    {
      "path": "available.md",
      "sentence_id": "S001",
      "section": "Methods",
      "line": 3,
      "quote": "The holder were positioned 8 mm from the screen."
    }
  ],
  "uncertainty": [
    {
      "kind": "missing_material",
      "path": "limitations.md",
      "scope": "Limitations",
      "detail": "The case lists this section and the input directory has no corresponding file. Request the original section."
    }
  ],
  "change_records": [
    {
      "sentence_id": "S001",
      "before": "The holder were positioned 8 mm from the screen.",
      "after": "The holder was positioned 8 mm from the screen.",
      "edit_type": "grammar",
      "reason": "Use the singular form for the holder and retain the distance and reference point."
    }
  ]
}
~~~
