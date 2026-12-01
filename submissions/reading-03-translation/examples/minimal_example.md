# ILLUSTRATIVE EXAMPLE — NOT A FORMAL CASE OR ANSWER

虚构的两段科研文字，示范直接保存译稿、术语表和结果，再检查覆盖与术语。以下命令从 Skill 根目录运行。

~~~bash
export PYTHONDONTWRITEBYTECODE=1
T=/tmp/r03v2_test/demo
mkdir -p "$T/input"
cat > "$T/input/note.txt" <<'EOF'
Tracer diffusion and diffusion were measured in 2.5 mL [1].

The change was not detected in Fig. 2. \(D=k\) applies only to the control.
EOF
cat > "$T/input/task.md" <<'EOF'
将两段译为简体中文，采用双语对照，保留公式、引文和量值。
EOF
cat > "$T/input/case.json" <<'EOF'
{
  "case_id": "demo-translation",
  "materials": [{"path": "note.txt", "source_id": "demo-source"}],
  "output_contract": {
    "direct_fields": {"title": "string", "format": "string"},
    "properties": {
      "artifacts": {"type": "array", "minItems": 2, "items": {"type": "string"}},
      "status": {"enum": ["partial", "success"]}
    },
    "required": ["artifacts"]
  }
}
EOF
python3 scripts/prepare_translation.py --case-json "$T/input/case.json" \
  --work-dir "$T/work" --output-dir "$T/out" --init-checkpoint
~~~

直接保存示意成果。例中的复核依据来自虚构的原文与示例任务。

~~~bash
cat > "$T/out/bilingual_translation.md" <<'EOF'
# 示意双语译稿

## S01-U0001

**原文**

Tracer diffusion and diffusion were measured in 2.5 mL [1].

**译文**

在 2.5 mL 样品中测量了示踪扩散和扩散 [1]。

**依据**

observed_fact，demo-source，第 1 行。保留两个不同术语、体积和引用。

## S01-U0002

**原文**

The change was not detected in Fig. 2. \(D=k\) applies only to the control.

**译文**

图 2 中未检测到该变化。\(D=k\) 仅适用于对照组。

**依据**

observed_fact，demo-source，第 3 行。“未检测到”保留检出边界，“仅”限定公式。
EOF
cat > "$T/out/glossary.json" <<'EOF'
{"entries": [
  {"source_term": "tracer diffusion", "target_term": "示踪扩散", "reason": "第 1 行并列项"},
  {"source_term": "diffusion", "target_term": "扩散", "reason": "第 1 行并列项"}
]}
EOF
python3 - "$T/out/result.json" <<'PY'
import json
from pathlib import Path
import sys

path = Path(sys.argv[1])
result = json.loads(path.read_text(encoding="utf-8"))
result.update(title="扩散样例", format="markdown",
              artifacts=["bilingual_translation.md", "glossary.json"],
              status="partial", uncertainty=[],
              coverage_record={"expected": ["S01-U0001", "S01-U0002"],
                               "translated": ["S01-U0001", "S01-U0002"], "unresolved": []})
result["change_records"].append({"action": "translate", "units": 2})
path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY
python3 scripts/verify_translation.py --case-json "$T/input/case.json" \
  --work-dir "$T/work" --output-dir "$T/out"
~~~

示意预检报告的 coverage 为 {"expected": 2, "translated": 2}。实际操作时读取 errors 与 warnings，逐句对照来源。确认范围、术语和限定均正确后，保存最终结果并再次门禁。

~~~bash
python3 - "$T/out/result.json" <<'PY'
import json
from pathlib import Path
import sys

path = Path(sys.argv[1])
result = json.loads(path.read_text(encoding="utf-8"))
result["status"] = "success"
path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY
python3 scripts/verify_translation.py --case-json "$T/input/case.json" \
  --work-dir "$T/work" --output-dir "$T/out"
~~~
