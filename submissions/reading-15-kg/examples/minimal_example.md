# 示例 / Illustrative Example

下面的两份短文、对象及观测值均为自造接口示例。这里用光学探头演示两研究的共同概念，各自实验和一处源内差异。

从仓库根目录运行。将整段 Bash 脚本一次复制执行，结束时清理创建的临时目录。标准输出包含查询子图与验证结果。

```bash
set -eu
export PYTHONDONTWRITEBYTECODE=1
R15="$PWD/submissions/reading-15-kg"
T=$(mktemp -d)
trap 'rm -rf "$T"' EXIT
mkdir -p "$T/input" "$T/work" "$T/output"
cat > "$T/input/task.md" <<'EOF'
Link evidence from both study texts and query the graph.
EOF
cat > "$T/input/case.json" <<'EOF'
{"case_id":"illustrative-optical-probe","output_contract":{"required":["queries"],"properties":{"queries":{"type":"array","minItems":3}}}}
EOF
cat > "$T/input/corpus-manifest.json" <<'EOF'
{"papers":[{"source_id":"study-a","role":"primary","title":"Illustrative chamber text"},{"source_id":"study-b","role":"secondary","title":"Illustrative chamber text B"}]}
EOF
cat > "$T/input/primary-material.json" <<'EOF'
{"source_id":"study-a","paragraphs":[{"paragraph_id":"p1","text":"The East test used an optical probe at 20 °C. Optical probes detect light."},{"paragraph_id":"p2","text":"The East test recorded a signal of 4 mV."},{"paragraph_id":"p3","text":"For the same East test, the recorded signal was 6 mV."}]}
EOF
cat > "$T/input/secondary-material.json" <<'EOF'
{"source_id":"study-b","paragraphs":[{"paragraph_id":"p1","text":"The West test used a newly assembled optical probe at 35 °C. Optical probes detect light."}]}
EOF
python3 "$R15/scripts/kg_workbench_pro.py" --case-json "$T/input/case.json" --work-dir "$T/work"
python3 "$R15/scripts/kg_workbench_pro.py" --index "$T/work/corpus_index.json" --get study-b p1

# 此处模拟 Agent 已按原文逐条审阅并构图。
python3 - "$T/work/graph.json" <<'PY'
import json
import sys
from pathlib import Path

def ref(source, paragraph, quote):
    return {"source_id": source, "paragraph_id": paragraph, "quote": quote}

a = ref("study-a", "p1", "The East test used an optical probe at 20 °C.")
b = ref("study-b", "p1", "The West test used a newly assembled optical probe at 35 °C.")
defined = [ref(s, "p1", "Optical probes detect light.") for s in ("study-a", "study-b")]
r1 = ref("study-a", "p2", "The East test recorded a signal of 4 mV.")
r2 = ref("study-a", "p3", "For the same East test, the recorded signal was 6 mV.")

def node(key, label, kind, refs, scope="paper_instance"):
    return dict(id=key, label=label, type=kind, scope=scope, evidence=refs)

def edge(key, source, target, kind, refs, conditions):
    return dict(id=key, source=source, target=target, type=kind, evidence=refs,
                conditions=conditions, attribution="author_observation", evidence_level="observed_fact")

graph = {
    "nodes": [node("a:test", "East test", "experiment", [a]),
              node("a:probe", "Optical probe", "method_instance", [a]),
              node("b:test", "West test", "experiment", [b]),
              node("b:probe", "Optical probe", "method_instance", [b]),
              node("probe", "Optical probe", "method", defined, "concept"),
              node("a:4mv", "4 mV", "result", [r1]),
              node("a:6mv", "6 mV", "result", [r2])],
    "edges": [edge("a:uses", "a:test", "a:probe", "uses", [a], ["20 °C"]),
              edge("b:uses", "b:test", "b:probe", "uses", [b], ["35 °C"]),
              edge("a:implements", "a:probe", "probe", "implements", [a, defined[0]], []),
              edge("b:implements", "b:probe", "probe", "implements", [b, defined[1]], []),
              edge("a:reports4", "a:test", "a:4mv", "reports", [r1], ["East test"]),
              edge("a:reports6", "a:test", "a:6mv", "reports", [r2], ["East test"])],
    "merge_decisions": [{"node_id": "probe", "scope": "concept",
                         "reason": "Both texts give the same definition.", "evidence": defined}],
    "non_merge_decisions": [{"from_id": "a:probe", "into_id": "b:probe",
                             "reason": "Separate experimental setups.", "evidence": [a, b]}],
    "conflicts": [{"id": "a:signal", "nodes": ["a:test"], "edges": ["a:reports4", "a:reports6"],
                   "reason": "Two readings are reported for the same test.", "evidence": [r1, r2]}],
    "query_specs": [{"id": "q1", "type": "path", "source": "a:test", "target": "probe",
                     "max_depth": 2, "question": "How does the East test link to the probe concept?"},
                    {"id": "q2", "type": "cross_paper_shared",
                     "question": "Which defined method concept is shared?"},
                    {"id": "q3", "type": "conflicts", "node": "a:test",
                     "question": "Which reported signal values conflict?"}]
}
Path(sys.argv[1]).write_text(json.dumps(graph, ensure_ascii=False), encoding="utf-8")
PY

python3 "$R15/scripts/kg_workbench_pro.py" --work-dir "$T/work" --analyze-graph "$T/work/graph.json"
cp "$T/work/knowledge_graph.graphml" "$T/output/"
python3 - "$T" <<'PY'
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])
work, output = root / "work", root / "output"

def read(path):
    return json.loads(path.read_text(encoding="utf-8"))

def write(name, value):
    (output / name).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")

index = read(work / "corpus_index.json")
graph = read(work / "graph.json")
graph["queries"] = read(work / "graph_analysis.json")["queries"]
for query, interpretation in zip(graph["queries"], (
    "Two directed hops connect the use to a method concept. The result describes graph reachability.",
    "Both passages define the same concept. The East and West instances remain separate.",
    "The East text reports 4 mV and 6 mV for one test. The correct value remains unclear.",
)):
    query["interpretation"] = interpretation
write("knowledge_graph.json", graph)
write("result.json", {
    "case_id": index["case_id"], "status": "success",
    "sources": [{"source_id": s["source_id"], "files": s["files"]} for s in index["sources"]],
    "queries": graph["queries"],
    "uncertainty": ["The East signal value requires source clarification."],
    "change_records": [{"action": "created", "nodes": len(graph["nodes"]), "edges": len(graph["edges"])}],
    "artifacts": {"graph": "knowledge_graph.json", "graphml": "knowledge_graph.graphml"},
})
for query in graph["queries"]:
    print(query["id"], query["evidence_level"], query["subgraph"])
PY
python3 "$R15/scripts/verify_kg_pro.py" --case-json "$T/input/case.json" \
  --work-dir "$T/work" --output-dir "$T/output"
```

预期读到独立的 `study-b/p1`。路径以 `a:uses`、`a:implements` 两条边依次到达共享概念，标为 `inference`。查询 `q2` 返回两篇对同一概念的定义和实例边，`q3` 保留两项冲突读数。给定的示例合同要求执行三条查询。验证报告的结构状态为 `success`。
