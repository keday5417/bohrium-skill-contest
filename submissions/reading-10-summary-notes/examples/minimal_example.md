# ILLUSTRATIVE EXAMPLE — NOT A FORMAL CASE OR ANSWER

本例的传感器研究与数据均为虚构。以下命令从 Skill 根目录运行，可为 `TMPDIR` 指定已存在的测试目录。样例走带案例契约的 CLI。模拟材料的段落本身提供所有支撑据点，行号从 1 开始。

```sh
export PYTHONDONTWRITEBYTECODE=1
DEMO_ROOT=$(mktemp -d "${TMPDIR:-/tmp}/r10-example.XXXXXX")
mkdir -p "$DEMO_ROOT/input" "$DEMO_ROOT/work" "$DEMO_ROOT/output"
cat > "$DEMO_ROOT/input/paper.md" <<'PAPER'
柜门光敏计数试验，虚构教学原稿。

## 1. 研究背景

输入是逐秒照度。原有固定阈值在侧光变化时误报开门，增加人工复查。

## 2. 试验流程

两种方法沿用同一光敏传感器。滑动窗口连续两次均超过阈值才记为一次开门。

### 2.1 对照与指标

使用教具柜的八段录像，逐段人工标注。固定阈值为基线。每段只计是否出现误报。

## 3. 观察结果

侧光固定时，滑动窗口在 8 段中误报 1 段，固定阈值误报 3 段。
表 1：侧光移动分组两种方法均误报，但未列分组样本数。

作者指出实验仅覆盖一扇柜门。计算预算与重复次数未报告。
PAPER
cat > "$DEMO_ROOT/input/task.md" <<'TASK'
按原节顺序整理虚构论文的可编辑笔记，保留关键证据和限制。
TASK
cat > "$DEMO_ROOT/input/case.json" <<'CASE'
{
  "case_id": "illustrative-cabinet",
  "materials": [{"source_id": "S1", "path": "paper.md"}],
  "output_contract": {
    "type": "object",
    "required": ["main_findings", "artifacts"],
    "properties": {
      "main_findings": {
        "type": "array",
        "minItems": 1,
        "items": {"type": "object", "required": ["claim", "anchor"]}
      },
      "artifacts": {
        "type": "object",
        "required": ["structured_notes"],
        "properties": {"structured_notes": {"type": "string"}},
        "additionalProperties": false
      }
    }
  }
}
CASE
python3 scripts/extract_paper_skeleton.py \
  --case-json "$DEMO_ROOT/input/case.json" --work-dir "$DEMO_ROOT/work" \
  --out-dir "$DEMO_ROOT/output" --init-checkpoint
```

查看 `work/paper_skeleton.json` 和原文后直接写下编辑稿。该稿用原节名即可配对骨架，小节仍在父节之后。

```sh
cat > "$DEMO_ROOT/output/structured_notes.md" <<'NOTES'
# 柜门光敏计数试验（虚构教学示例）

范围为教学原稿全文，来源 S1，稿本身份为虚构教学原稿。

## 章节笔记

### 1. 研究背景

- observed_fact：固定阈值在侧光变化时产生误报，增加人工复查。[S1 L5]
- 该故障引出后续滑动窗口的比较。

### 2. 试验流程

- observed_fact：两种方案保留同一传感器，窗口方案要求两次均超过阈值。[S1 L9]
- 本节给出比较中的改动，下一小节定义评价单位。

#### 2.1 对照与指标

- observed_fact：对八段教具录像做人工标注。每段按出现或未出现误报计数，固定阈值作基线。[S1 L13]

### 3. 观察结果

- observed_fact：侧光固定时，窗口与基线分别有 1/8 和 3/8 段发生误报。[S1 L17]
- observed_fact：侧光移动分组两种方法均误报，表 1 缺分组样本数，分组误报率无法判断。[S1 L18]
- 推断的范围限于已报告的单柜门条件。[S1 L17–20]

## 五问论文卡片

1. 研究问题为如何减少逐秒照度触发的开门误报及人工复查。[S1 L5]
2. 已有方法采用固定阈值，侧光变化会触发误报。[S1 L5]
3. 核心改动为在同一传感器上增加两次连续超阈判定。[S1 L9]
4. 关键实验使用教具柜八段标注录像，以每段是否误报为单位，误报段数越少越好。侧光固定时窗口 1/8、基线 3/8，侧光移动时两者均误报，计算预算和重复次数未报告。[S1 L13] [S1 L17–20]
5. 限制和待核查问题如下。
   - author_acknowledged / observed_fact：仅覆盖一扇柜门。[S1 L20]
   - reader_observed / observed_fact：表 1 缺分组分母，侧光移动时的误报率无法计算。[S1 L18]
   - unverified_hypothesis / unverified_or_missing：在不同材质柜门上是否仍减轻误报，需要追加对照。[S1 L20]
   - open_verification_questions：取得表 1 的分组录像清单与人工标注，核对侧光移动组的样本数和重测结果。[S1 L18–20]

## 可检索知识点

| 规范词 | 原文别名 | 定义与条件 | 证据 |
| --- | --- | --- | --- |
| 每段误报 | 是否出现误报 | 录像级二元指示，单段只计一次 | [S1 L13] |
| 连续超阈判定 | 滑动窗口 | 两次均过阈值才记录开门，沿用同一传感器 | [S1 L9] |
NOTES
```

核对原文与笔记后，直接更新并写出 `result.json`。下面的演示保存最终文件时从检查点保留实际来源指纹，再补充真实的示例结果与 `success`。

```sh
python3 - "$DEMO_ROOT/output/result.json" <<'PY'
import json
from pathlib import Path
import sys

path = Path(sys.argv[1])
result = json.loads(path.read_text(encoding="utf-8"))
result["sources"][0]["publication_identity"] = "illustrative teaching note"
result.update(
    status="success",
    main_findings=[{
        "claim": "侧光固定时窗口组与基线组分别有 1/8 和 3/8 段发生误报。",
        "anchor": "[S1 L17]",
    }],
    artifacts={"structured_notes": "structured_notes.md"},
    uncertainty=["表 1 的侧光移动分组缺少分母，详见 [S1 L18]。"],
    change_records=["按原始节与子节排列笔记，核对比较口径及限制来源。"],
)
path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY
python3 scripts/verify_notes.py \
  --case-json "$DEMO_ROOT/input/case.json" --work-dir "$DEMO_ROOT/work" --out-dir "$DEMO_ROOT/output"
```

示意核验结果为 `{"ok": true, "errors": [], "warnings": []}`。报告保存至 `work/verify_report.json`。
找不到 `structured_notes.md`、把必填数组改成空数组或破坏围栏都会收到硬错误。把章节顺序改乱会收到复查提示。
