# ILLUSTRATIVE EXAMPLE | 最小完整调用

本页使用合成材料演示一条比较断言和可选 RDF 导出。先进入 Skill 根目录并运行下面命令。本地变量均由当前演示定义，产物位于新建临时目录。

```sh
export PYTHONDONTWRITEBYTECODE=1
D="$(mktemp -d)"
mkdir "$D/final"
cat > "$D/paper.md" <<'EOF'
# Synthetic timing report
At a batch size of 64, Solver A had a lower median runtime than Solver B on the urban grid collection.
EOF
cat > "$D/task.md" <<'EOF'
Extract one checkable claim about median runtime and preserve the comparison scope.
EOF
cat > "$D/case.json" <<'EOF'
{
  "case_id": "illustrative-timing",
  "output_contract": {
    "type": "object",
    "required": ["case_id", "status", "assertions", "sources", "uncertainty", "change_records"],
    "properties": {
      "assertions": {"type": "array", "minItems": 1, "items": {"type": "object"}}
    }
  }
}
EOF
python3 scripts/parse_nanopub_pro.py --case-json "$D/case.json" --task-md "$D/task.md" \
  --input "$D/paper.md" --work-dir "$D/work"
```

打开工作索引并核对原第 2 行。最小引文保留批量、指标、两个算法和数据集。用 `outperforms` 记录方向，并保留耗时越低越好这个指标含义。原材料只报告比较方向，记录缺失的绝对耗时信息。以下写入是本地 Agent 角色的示范。正式运行时将断言映射到实际 `output_contract`，由 Agent 保存最终产物。

```sh
python3 - "$D" <<'PY'
import json
from pathlib import Path
import sys

root = Path(sys.argv[1])
index = json.loads((root / "work/source_outline.json").read_text(encoding="utf-8"))
source = index["sources"][0]
assertion = {
    "id": "a1",
    "statement": "At a batch size of 64, Solver A had a lower median runtime than Solver B on the urban grid collection.",
    "subject": "Solver A",
    "relation": "outperforms",
    "object": "Solver B",
    "conditions": {"batch_size": 64, "dataset": "urban grid collection"},
    "qualifiers": {"metric": "median runtime", "direction": "lower"},
    "confidence": "high",
    "confidence_basis": "Line 2 explicitly names both methods, the median statistic and the test setting.",
    "evidence": [{
        "source_id": source["source_id"],
        "locator": "L2",
        "evidence_quote": "At a batch size of 64, Solver A had a lower median runtime than Solver B on the urban grid collection.",
        "evidence_type": "direct_evidence",
        "attribution": "author_claim"
    }]
}
result = {
    "case_id": "illustrative-timing",
    "status": "success",
    "assertions": [assertion],
    "sources": [{
        **{k: source[k] for k in ("source_id", "file", "sha256", "bytes")},
        "title": "Synthetic timing report",
        "authors": None,
        "year": None,
        "doi": None,
        "publication_identity": "synthetic teaching note",
        "version": None,
        "metadata_basis": {"title": "L1"}
    }],
    "uncertainty": [{"reason": "The fixture reports comparative direction. Absolute runtimes and bibliographic IDs are unreported."}],
    "change_records": [{"assertion_id": "a1", "action": "Bound the comparison to line 2 and recorded the batch size."}]
}
(root / "final/result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
PY
python3 scripts/verify_nanopub_pro.py --case-json "$D/case.json" --source-outline "$D/work/source_outline.json" \
  --result "$D/final/result.json" --work-dir "$D/work"
```

工作目录的 `verify_report.json` 与 stdout 提供同一报告。此处示意报告为 `{"ok":true,"errors":[],"warnings":[],"assertions":1,"rdf":null}`。逐条审阅时仍要核对引文是否蕴含断言。比如把 `median` 换为 `mean` 应当退回，保留现有引文并修改断言中的指标。

## 可选 RDF 导出

下例开放本地结果对象供导出。断言图描述一条判断及其范围，来源图把断言图连接到证据和实际源，发布图记录此条结果的生成信息。用真实语义词表时需核查词义与两端类型。每条断言应单独拥有四个不同的图 IRI。同批导出可在同一 RDF 数据集中放多条。根据断言 ID 与实质内容生成稳定的本地 IRI，记录标识规则。下列用 JSON 转义写可由 TriG 解释的字符串字面量。署名仅在有真实依据时写入。

```sh
python3 - "$D" <<'PY'
import hashlib
import json
from pathlib import Path
import sys

root = Path(sys.argv[1])
result = json.loads((root / "final/result.json").read_text(encoding="utf-8"))
row, source = result["assertions"][0], result["sources"][0]
evidence = row["evidence"][0]
lit = lambda v: json.dumps(v, ensure_ascii=False)
identity = json.dumps([row, source], ensure_ascii=False, sort_keys=True).encode("utf-8")
base = "urn:example:r14:" + hashlib.sha256(identity).hexdigest()
trig = f"""@prefix np: <http://www.nanopub.org/nschema#> .
@prefix prov: <http://www.w3.org/ns/prov#> .
@prefix ex: <https://example.invalid/r14/vocab/> .
<{base}#head> {{
  <{base}> a np:Nanopublication ;
    np:hasAssertion <{base}#assertion> ;
    np:hasProvenance <{base}#provenance> ;
    np:hasPublicationInfo <{base}#pubinfo> .
}}
<{base}#assertion> {{
  <{base}#methodA> ex:outperforms <{base}#methodB> .
  <{base}#methodA> ex:claim {lit(row["statement"])} .
}}
<{base}#provenance> {{
  <{base}#assertion> prov:wasDerivedFrom <{base}#evidence> .
  <{base}#evidence> prov:wasDerivedFrom <{base}#source> ;
    ex:quote {lit(evidence["evidence_quote"])} ;
    ex:locator {lit(evidence["locator"])} .
  <{base}#source> ex:sha256 {lit(source["sha256"])} .
}}
<{base}#pubinfo> {{
  <{base}> ex:generatedWith "R14 v3.0 illustrative export" ;
    ex:confidenceBasis {lit(row["confidence_basis"])} .
}}
"""
(root / "final/claims.trig").write_text(trig, encoding="utf-8")
PY
python3 scripts/parse_nanopub_pro.py --validate-rdf "$D/final/claims.trig"
python3 scripts/verify_nanopub_pro.py --case-json "$D/case.json" --source-outline "$D/work/source_outline.json" \
  --result "$D/final/result.json" --work-dir "$D/work" --rdf "$D/final/claims.trig"
```

示意 RDF 报告为 `{"ok":true,"engine":"stdlib","nanopublications":1,"graphs":4}`，有 rdflib 时引擎显示 `rdflib`。RDF 文件中的断言、引文、声明的源和 JSON 主记录逐一对齐后交付。
