# ILLUSTRATIVE EXAMPLE · 双篇 JATS 独立语料

以下文本为接口示例。将 `R15` 设为本 Skill 的绝对路径，然后执行。

```bash
export R15=/skills/weekly-skill
export DEMO=$(mktemp -d)
python3 - "$DEMO" <<'PY'
import json
from pathlib import Path
import sys

root = Path(sys.argv[1])
papers = root / "papers"
papers.mkdir()

def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")

a = {"source_id": "a", "doi": "10.99999/example-a", "title": "Ceramic panel A"}
b = {"source_id": "b", "doi": "10.99999/example-b", "title": "Ceramic panel B"}
a_text = "Panel A used edge smoothing at 55 °C."
b_text = "Panel B used edge smoothing at 70 °C."

def row(paper, text):
    return {"source_id": paper, "paragraph_id": "p1", "text": text}

save(papers / "corpus-manifest.json", {"papers": [
    {**a, "role": "primary"}, {**b, "role": "secondary"}]})
save(papers / "primary-material.json", {**a, "paragraphs": [row("a", a_text)]})
save(papers / "secondary-material.json", {**b, "paragraphs": [row("b", b_text)]})
save(papers / "material.json", {**a, "paragraphs": [row("a", a_text), row("b", b_text)]})

def clip(paper, text):
    return {**{k: v for k, v in row(paper, text).items() if k != "text"}, "quote": text}

nodes, edges, clips = [], [], []
for paper, text, temp in [("a", a_text, "55 °C"), ("b", b_text, "70 °C")]:
    ev = clip(paper, text)
    clips.append(ev)
    nodes.extend([
        {"id": paper, "label": f"Panel {paper.upper()}", "type": "sample",
         "scope": "paper_instance", "evidence": [ev]},
        {"id": f"smooth-{paper}", "label": "edge smoothing", "type": "method",
         "scope": "paper_instance", "evidence": [ev]},
    ])
    edges.append({"id": f"uses-{paper}", "source": paper, "target": f"smooth-{paper}",
                  "type": "uses", "conditions": [temp], "evidence": [ev]})
save(root / "draft.json", {"nodes": nodes, "edges": edges, "merge_decisions": [],
     "non_merge_decisions": [{"from_id": "smooth-b", "into_id": "smooth-a",
                              "reason": "Different panel treatments and temperatures.",
                              "evidence": clips}], "conflicts": []})
save(root / "queries.json", [
    {"id": "q1", "type": "neighbors", "node": "a", "direction": "out"},
    {"id": "q2", "type": "entity_profile", "node": "smooth-b"},
    {"id": "q3", "type": "cross_paper_shared", "entity_type": "method"},
])
PY

python3 "$R15/scripts/inspect_corpus.py" --input "$DEMO/papers" \
  --work-dir "$DEMO/work" --out-dir "$DEMO/output"
python3 "$R15/scripts/kg_engine.py" --work-dir "$DEMO/work" --out-dir "$DEMO/output" \
  --draft "$DEMO/draft.json" --query-spec "$DEMO/queries.json"
python3 "$R15/scripts/kg_engine.py" --work-dir "$DEMO/work" --out-dir "$DEMO/output" --verify
```

## ILLUSTRATIVE EXAMPLE · 输出摘录

```json
{
  "case_id": "papers",
  "status": "success",
  "counts": {"sources": 2, "nodes": 4, "edges": 2, "conflicts": 0, "queries": 3},
  "queries": [
    {"id": "q1", "status": "answered", "evidence": [
      {"source_id": "a", "paragraph_id": "p1", "quote": "Panel A used edge smoothing at 55 °C."}
    ]},
    {"id": "q2", "status": "answered"},
    {"id": "q3", "status": "insufficient_evidence"}
  ]
}
```

检查 `knowledge_graph.json` 中的查询子图和 `non_merge_decisions`，再打开 GraphML 或报告回查同名方法的独立用法。
