# ILLUSTRATIVE EXAMPLE — NOT A FORMAL CASE OR ANSWER

下列人名、材料和研究设置仅用于展示接口。示例任务要求写一段相关工作及空白，并标明方法证据和未测条件。先把 `SKILL_DIR` 设为 Skill 目录的绝对路径。

## 准备输入并建立索引

```sh
CASE_ROOT=$(mktemp -d /tmp/w08-example.XXXXXX)
mkdir "$CASE_ROOT/input"
cat > "$CASE_ROOT/input/case.json" <<'JSON'
{
  "case_id": "illustrative-queue",
  "materials": [{"path": "/input/notes.md"}, {"path": "/input/library.bib"}],
  "output_contract": {
    "type": "object",
    "properties": {
      "title": {"type": "string"},
      "manuscript_path": {"type": "string"}
    },
    "required": ["title", "manuscript_path"],
    "additionalProperties": false
  }
}
JSON
cat > "$CASE_ROOT/input/task.md" <<'TEXT'
用中文写引言和相关工作，比较记录迟到时的处理，限定贡献的证据范围。保留 Pandoc 引文键。
TEXT
cat > "$CASE_ROOT/input/notes.md" <<'TEXT'
# 证据底稿
- 归档法（FictionA，方法摘录）：批次到齐后再校验，并保留原始顺序。
- 暂存法（FictionB，预印本摘要摘录）：缺项可进入暂存，报告限于单一迟到批次。
- 本文草稿 §方法：新增跨批次回填队列，迟到记录到达后按标识回填。
- 本文实验尚未运行，多个迟到批次的表现待测。
TEXT
cat > "$CASE_ROOT/input/library.bib" <<'BIB'
@article{FictionA,
  author = {Example, A.},
  title = {A fictional archival method},
  journal = {Illustrative Journal},
  year = {2020}
}
@misc{FictionB,
  author = {Example, B.},
  title = {A fictional staging method},
  howpublished = {arXiv preprint},
  year = {2022}
}
BIB
export PYTHONDONTWRITEBYTECODE=1
python3 "$SKILL_DIR/scripts/inspect_sources.py" --init-checkpoint \
  --case-json "$CASE_ROOT/input/case.json" --task-md "$CASE_ROOT/input/task.md" \
  --input-dir "$CASE_ROOT/input" --work-dir "$CASE_ROOT/work" --output-dir "$CASE_ROOT/output"
```

## 写入示意正文和结果

实际任务由 Agent 按真实材料写文件。下列示意把证据表放在稿件末尾，展示一项设计贡献与尚未验证的效果如何落稿。

```sh
cat > "$CASE_ROOT/output/intro_related.md" <<'TEXT'
<!-- ILLUSTRATIVE EXAMPLE — NOT A FORMAL CASE OR ANSWER -->
# 引言

按批次接收记录的流程需要在存在缺项时决定何时启动校验。本文关注记录跨批次迟到时的回填步骤。

## 相关工作

按缺项处理时点比较，归档法在批次到齐后开始校验并保留原始顺序 [@FictionA]，暂存法允许缺项先进入暂存 [@FictionB]。两类机制分别依赖到齐条件与暂存环节。

### 覆盖对比矩阵

| 工作 | 缺项处理 | 测试或证据边界 |
| --- | --- | --- |
| 归档法 [@FictionA] | 到齐后校验 | 所给方法摘录未报告迟到测试 |
| 暂存法 [@FictionB] | 先暂存 | 所给预印本摘要报告单一迟到批次 |

## 研究空白

若沿用已知的暂存设置，多个批次先后缺项时的回填仍需验证。所给材料中的暂存结果只覆盖单一迟到批次 [@FictionB]。

## 贡献

本文草稿设计了跨批次回填队列，按记录标识定位迟到记录的目标。本文据此界定多批次迟到的待测场景。

### 贡献–证据对照

| 主张 | 证据与状态 |
| --- | --- |
| 按记录标识跨批次回填 | `notes.md` 第 4 行，本文的方法设计 |
| 多批次条件下的表现 | 人工确认项，实验待运行 |
TEXT
python3 - "$CASE_ROOT" <<'PY'
import json
from pathlib import Path
import sys

root = Path(sys.argv[1])
case = json.loads((root / "input/case.json").read_text(encoding="utf-8"))
index = json.loads((root / "work/source_index.json").read_text(encoding="utf-8"))
materials = {Path(row["path"]).name: row for row in index["sources"] if row["role"] == "material"}
sources = []
for name, anchor, claim in [
    ("notes.md", "lines 2–3", "单批次证据边界及两类处理"),
    ("notes.md", "line 4", "队列设计"),
    ("library.bib", "FictionA / FictionB", "期刊与预印本元数据"),
]:
    row = materials[name]
    sources.append({k: row[k] for k in ("source_id", "path", "sha256")})
    sources[-1].update(locator=anchor, claim=claim)
result = {
    "case_id": case["case_id"],
    "status": "partial",
    "output_contract": case["output_contract"],
    "title": "示例｜记录迟到时的相关工作",
    "manuscript_path": "intro_related.md",
    "sources": sources,
    "uncertainty": ["多批次实验尚未运行，正文只保留设计证据。"],
    "change_records": ["按缺项处理时点组织相关工作，限定空白和贡献范围。"],
}
(root / "output/result.json").write_text(
    json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
)
PY
python3 "$SKILL_DIR/scripts/verify_intro_related.py" \
  --case-json "$CASE_ROOT/input/case.json" --work-dir "$CASE_ROOT/work" \
  --output-dir "$CASE_ROOT/output" --manuscript intro_related.md
```

示意检查结果为 `PASS | 0 error(s), 0 warning(s)`。稿件可继续编辑，`result.json` 的 `partial` 记录实验尚未运行。检查结束后可清理自己的示例目录 `"$CASE_ROOT"`。
