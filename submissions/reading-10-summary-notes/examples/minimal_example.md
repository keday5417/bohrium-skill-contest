# ILLUSTRATIVE EXAMPLE — NOT A FORMAL CASE OR ANSWER

本例用虚构的传感器研究演示本地 CLI、原文章节回链、五问卡片、可编辑产物和最终门禁。命令从 Skill 根目录运行。自行设定已存在的测试父目录，或使用系统临时目录。

## 1. 创建示例输入并解析

```sh
export PYTHONDONTWRITEBYTECODE=1
DEMO_ROOT=$(mktemp -d "${TMPDIR:-/tmp}/notes-demo.XXXXXX")
mkdir -p "$DEMO_ROOT/input" "$DEMO_ROOT/work" "$DEMO_ROOT/output"
cat > "$DEMO_ROOT/input/paper.md" <<'PAPER'
柜门光敏计数试验（虚构教学原稿）

## 1. 研究背景

输入是逐秒照度。固定阈值在侧光移动时可能把光变当成开门，误报增加人工复查。

## 2. 试验方法

两种方法使用同一传感器。视窗法要求连续两秒超阈，固定阈值法只需一秒。

### 2.1 录像与评价

使用八段有人工标签的录像，同一固定侧光组的八段均用两种方法处理。每段按是否出现过误报计数。

## 3. 结果与讨论

固定侧光对照的误报为视窗法 1/8 段，固定阈值法 3/8 段。
表 1：移动侧光对照中两种方案都出现过误报，小组样本量未列出。

作者指出实验只覆盖一扇柜门。文稿未提供计算预算、测量重复或误差区间。
PAPER
cat > "$DEMO_ROOT/input/task.md" <<'TASK'
按原节写可编辑笔记，记录固定侧光的误报比较，以及外推限制和待核查问题。
TASK
cat > "$DEMO_ROOT/input/case.json" <<'CASE'
{
  "case_id": "illustrative-light-study",
  "materials": [{"source_id": "S1", "path": "paper.md"}],
  "output_contract": {
    "direct_fields": {
      "title": {"type": "string"},
      "format": {"const": "structured-notes"},
      "main_findings": {
        "type": "array",
        "minItems": 1,
        "items": {
          "type": "object",
          "required": ["claim", "anchor"],
          "properties": {"claim": {"type": "string"}, "anchor": {"type": "string"}},
          "additionalProperties": false
        }
      },
      "artifacts": {"type": "object", "required": ["structured_notes"]}
    }
  }
}
CASE
python3 scripts/parse_paper_pro.py --case-json "$DEMO_ROOT/input/case.json" --work-dir "$DEMO_ROOT/work"
```

解析后打开 `work/clean_paper.md`、`work/paper_outline.json` 和原文。示例中的候选节顺序为「1. 研究背景 → 2. 试验方法 → 2.1 录像与评价 → 3. 结果与讨论」。`S1` 绑定实际样本。Markdown 定位使用原文行号，阅读副本顶部有额外来源标题。下方文稿示范了如何从材料得出完整交付。

## 2. 写笔记并核对关键主张

```sh
cat > "$DEMO_ROOT/output/structured_notes.md" <<'NOTES'
# 柜门光敏计数试验（虚构）

范围为教学原稿全文 [S1 L1–20]。

## 章节笔记

### 1. 研究背景 <!-- section: S1:s001 -->

研究问题是逐秒照度中的侧光变化可能触发开门误报，误报增加人工复查。后续比较考察连续触发判定。[S1 L5]

### 2. 试验方法 <!-- section: S1:s002 -->

沿用同一传感器。核心改动是将单秒超阈改为连续两秒超阈。两种判定的评价单位见 §2.1。[S1 L9]

#### 2.1 录像与评价 <!-- section: S1:s003 -->

对人工标注的录像按段评价。每段即使出现多次误报，也只落入“出现过误报”一类。固定侧光下两种方案处理同一组八段录像，为结果提供相同输入。[S1 L13]

### 3. 结果与讨论 <!-- section: S1:s004 -->

固定侧光对照的误报计数由 3/8 段降至 1/8 段。表 1 的移动侧光组仍有误报且缺分母，不能复算误报率。研究仅涉及一扇柜门，重复和误差区间均未报告。[S1 L17–20]

## 五问论文卡片

1. **研究问题。** 光变会被当成开门事件，从而增加复查。[S1 L5]
2. **已有方法。** 单秒超阈足以报开门，因此侧光变化可能触发误报。[S1 L5] [S1 L9]
3. **核心改动。** 同一传感器增加连续两秒超阈判定。[S1 L9]
4. **关键证据与定量比较。** 固定侧光组使用相同的八段人工标注录像，每段只计是否误报。硬件仅报告沿用同一传感器，运行预算、重复与误差区间未报告。[S1 L9] [S1 L13] [S1 L17–20]
5. **限制。** 原文与审计范围见下。

| 条件与分析单位 | 指标与方向 | 固定阈值 | 视窗法 | 同口径差及边界 | 定位 |
| --- | --- | --- | --- | --- | --- |
| 固定侧光，8 段标注录像 | 有误报的段比例，越低越好 | 3/8 | 1/8 | inference：12.5% − 37.5% = −25 个百分点 | [S1 L13] [S1 L17] |
| 移动侧光，分母未列 | 是否出现过误报 | 有 | 有 | observed_fact：两者均有误报。unverified_or_missing：误报率及差值无法复算 | [S1 L18] |

- author_acknowledged / observed_fact：实验只覆盖一扇柜门。[S1 L20]
- reader_observed / observed_fact：表 1 没有移动侧光的分组样本量，支持范围只到“出现过误报”。[S1 L18]
- unverified_hypothesis / unverified_or_missing：换材质可能改变两种方案的误报差，需要同样的标注和工况对照。[S1 L9] [S1 L20]
- open_verification_questions：取得表 1 移动侧光组的逐段标签和两组报警记录，以各组有误报段数除以实际组大小，检查两种方案有无可比较的差异。[S1 L18]

## 可检索知识点

| canonical_term | aliases | category | definition_or_finding | applicable_conditions | exact_anchor |
| --- | --- | --- | --- | --- | --- |
| 录像级误报 | 是否出现过误报 | 指标 | 每段按有或无误报计一次 | 人工标注录像，固定侧光分母 8 | [S1 L13] |
| 连续两秒超阈 | 视窗法 | 方法 | 连续两秒过阈才报开门 | 采用同一光敏传感器 | [S1 L9] |
NOTES
```

## 3. 保存正式形状的示意结果并运行门禁

示例的成功状态表示这项示意任务已经完成。“计算预算未报告”在可核对的缺失项中保留。Agent 在真实案例中按实际契约调整字段、结构和状态。

```sh
python3 - "$DEMO_ROOT" <<'PY'
import json
from pathlib import Path
import sys

root = Path(sys.argv[1])
outline = json.loads((root / "work/paper_outline.json").read_text(encoding="utf-8"))
source = outline["sources"][0]
result = {
    "case_id": "illustrative-light-study",
    "status": "success",
    "title": "柜门光敏计数试验（虚构）",
    "format": "structured-notes",
    "sources": [{
        "source_id": source["source_id"],
        "sha256": source["sha256"],
        "bytes": source["bytes"],
        "identity": "虚构教学原稿",
    }],
    "main_findings": [{
        "claim": "固定侧光组中视窗法有误报的段为 1/8，固定阈值法为 3/8。",
        "anchor": "[S1 L13] [S1 L17]",
    }],
    "artifacts": {"structured_notes": "structured_notes.md"},
    "uncertainty": [
        "移动侧光对照缺分母 [S1 L18]。",
        "计算预算、重复和误差区间未报告 [S1 L20]。",
    ],
    "change_records": ["按原文章节核过顺序和行号，复算固定侧光的百分点差。"],
}
(root / "output/result.json").write_text(
    json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
)
PY
python3 scripts/verify_notes_pro.py \
  --case-json "$DEMO_ROOT/input/case.json" --work-dir "$DEMO_ROOT/work" --output-dir "$DEMO_ROOT/output"
```

示意输出为 `{"ok": true, "errors": [], "warnings": []}`，报告在 `work/verify_report.json`。把 `main_findings` 复制成空数组可检查 `minItems` 门禁。复现实验时请在隔离工作区保留示例输入及过程日志以便核对。
