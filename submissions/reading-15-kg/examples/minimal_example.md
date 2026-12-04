# Illustrative Example / 可复跑示例

两篇相机短文、标注及结果均为原创示例。目录 `input/corpus/` 是原文和来源清单，`input/graph-draft.json` 是预先人工标注供复跑的工作图。实际案例需从新材料提取。以下从仓库根的 Bash 运行。

```bash
set -e
export PYTHONDONTWRITEBYTECODE=1
S="$PWD/submissions/reading-15-kg/scripts"
D="$PWD/submissions/reading-15-kg/examples"
T=$(mktemp -d)
cp -R "$D/input" "$T/input"
I="$T/input"
W="$T/work"
O="$T/output"
C="$I/case.json"

python3 "$S/kg_workbench_pro.py" probe --case-json "$C" --task-md "$I/task.md" \
  --input "$I/corpus" --work-dir "$W"
python3 "$S/kg_workbench_pro.py" read --work-dir "$W" --source bench-b \
  --section Methods --grep 'dim lighting' --range 1:2
python3 "$S/kg_workbench_pro.py" candidates --work-dir "$W"
python3 "$S/audit_and_query_kg.py" query --work-dir "$W" \
  --graph "$I/graph-draft.json" --queries "$I/query-specs.json"
python3 - "$I" "$W" <<'PY'
import json
from pathlib import Path
import sys

inputs, work = map(Path, sys.argv[1:])
graph = json.loads((inputs / "graph-draft.json").read_text(encoding="utf-8"))
queries = json.loads((work / "kg_queries.json").read_text(encoding="utf-8"))
graph["queries"] = queries["queries"]
(work / "graph.json").write_text(json.dumps(graph, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY
python3 "$S/audit_and_query_kg.py" audit --work-dir "$W" --graph "$W/graph.json"
python3 "$S/verify_kg_pro.py" deliver --case-json "$C" --work-dir "$W" \
  --output-dir "$O" --draft "$I/result-draft.json" --copy "$W/graph.json" graph.json
python3 "$S/verify_kg_pro.py" finalize --case-json "$C" --work-dir "$W" --output-dir "$O"
python3 "$S/verify_kg_pro.py" verify --case-json "$C" --work-dir "$W" --output-dir "$O"
```

输出有七个节点、四条边和两条消歧决策。三题分别返回两跳链、两篇条件子图和「材料未支持」。审计回放三个规格，30 次引文定位均命中。对照 [结构化结果](output/result.json) 和 [带查询的图](output/graph.json)。
