---
name: literature-kg-builder
description: 从论文抽取可回源的科研实体和有向关系，核对跨篇别名与同名冲突，执行多跳、条件对照和证据缺口查询。用于交付带 JATS 段落或 PDF 物理页定位的结构化文献图谱。
---

# 构建可回查的文献知识图谱

## Harbor 入口与时间预算

Harbor 把技能装在 `/skills/weekly-skill`。读 `/input/task.md`、`/input/case.json` 和实际材料。若有 `environment/resources.yaml`，据它定位资料和工具。依据实文识别主题和版本。

在 `/app/work` 暂存，在 `/app/output` 交付 `result.json` 和声明的产物。原 `output_contract` 覆盖本页的字段、类型、内嵌或外置形式、文件名和格式。保留原 `case_id`、`status`、`sources`、`uncertainty`、`change_records` 及所有契约字段。按契约映射工作图字段并保留回查 ID。任务若要求办公或图形产物，一并交付实际渲染预览。

预算为 **64 次模型请求、900 秒、每次响应 16k tokens（16,384，含推理）**。以运行时记录为准。工作台的阶段计时从第一次启动或传入的 Unix 时间起算。重跑同一工作区沿用该计时。

| 最晚时点 | 应已保存的进度 |
| --- | --- |
| `<=150s` | 识别论文与材料缺口，发布早期结果 |
| `<=660s` | 提取两篇关键节点与边，审阅跨篇身份 |
| `<=780s` | 实际查询入图并回放审计，修复错篇、错引、反向边和误并 |
| `<=840s` | 定稿并通过结构核验，留出修复时间 |

先保住一份诚实的 `partial`，再扩展覆盖。临近时限时交付已核实的图、已执行的查询和仍未覆盖的范围。

### 1. 启动探针，发布第一份结果

用 Bash 运行。路径按安装位置回退。可设 `SKILL_DIR` 或覆盖输入、工作和输出目录。

```bash
export PYTHONDONTWRITEBYTECODE=1
R15_START=$(date +%s)
S=/skills/weekly-skill/scripts
if [ ! -f "$S/kg_workbench_pro.py" ]; then
  for candidate in "${SKILL_DIR:-/app/submission}/scripts" /app/submission/scripts \
      "$PWD/scripts" "$PWD/submissions/reading-15-kg/scripts"; do
    if [ -f "$candidate/kg_workbench_pro.py" ]; then S="$candidate"; break; fi
  done
fi
test -f "$S/kg_workbench_pro.py" || { echo "Set SKILL_DIR to the installed skill"; exit 1; }
I=${R15_INPUT:-/input}
W=${R15_WORK:-/app/work}
O=${R15_OUTPUT:-/app/output}
C="$I/case.json"

cat "$I/task.md" "$C"
python3 "$S/kg_workbench_pro.py" probe --case-json "$C" --task-md "$I/task.md" \
  --work-dir "$W" --started-at "$R15_START"
```

探针写 `corpus_index.json` 和 `paper_units.md`。查看逐篇可用单元和缺件。来源声明哈希与文件 SHA-256 分别保存。

把当前结果写进 `$W/result-draft.json`，按契约填已知值、允许的空值和待补项。命令示范外置图 `graph.json`，先在工作区保存草图。契约要求内嵌时将图写入草稿并省略 `--copy`。

```bash
python3 "$S/verify_kg_pro.py" deliver --case-json "$C" --work-dir "$W" \
  --output-dir "$O" --draft "$W/result-draft.json" \
  --copy "$W/graph-draft.json" graph.json
python3 "$S/kg_workbench_pro.py" clock --work-dir "$W"
```

### 2. 逐篇读原文，先定实体和条件

先读每篇设计和对象，再按题目查结果与限制。下段默认取第一篇可读来源。设置 `R15_SOURCE`、`R15_SECTION`、`R15_GREP` 可缩小范围。

```bash
SID=${R15_SOURCE:-$(python3 -c 'import json,sys; print(next(s["source_id"] for s in json.load(open(sys.argv[1],encoding="utf-8"))["sources"] if s["paragraphs"]))' "$W/corpus_index.json")}
python3 "$S/kg_workbench_pro.py" read --work-dir "$W" \
  --source "$SID" --section "${R15_SECTION:-}" --grep "${R15_GREP:-}" --range 1:6
python3 "$S/kg_workbench_pro.py" candidates --work-dir "$W" --range 1:8
```

`--grep` 忽略大小写按字面匹配。`--range` 是过滤后从 1 起的闭区间，从 `next_start` 续读。单元用 `--get SOURCE_ID UNIT_ID` 回查，长段按 `next_text_offset` 配合 `--offset` 读取。用 `--path` 或 `--variant` 选文本版，逐字复制短引，保留标点和内部空白。

#### 材料身份和锚点

- 用 `corpus-manifest.json` 对照分篇原件。汇总 `material.json` 根 DOI、作者和标题属于第一篇。汇总段按条目身份或唯一段落 ID 加正文匹配归属。相同段落 ID 用 `(source_id, paragraph_id)` 区分。
- JATS/XML 证据写 `{"source_id":"…","paragraph_id":"…","page":null,"quote":"…"}`。实际 PDF 证据写 `{"source_id":"…","unit_id":"pdf-page-2","page":2,"quote":"…"}`。PDF 页从文件第一页计数，空白页照计。原题修订包的正文是 JATS 段落，没有 PDF 页码。卷期页、印刷页标签和索引序号可只作为附注。
- 同一论文的 JSON 与 XML 共用来源。公式、上下标或空白变体查看 `secondary-publisher.xml`，引用时带 `path`。普通文本填生成的 `unit_id` 和 `page: null`。
- 若扫描页缺文本，可用已装的渲染或 OCR 工具按实页确认。图注只支持实际写出的信息。标明未附的图像、原始数据或补充材料影响哪些断言。

#### 分篇抽取

1. 节点给稳定 `id`、`label`、`type`、`scope`、`evidence[]` 与必要别名。样品、版本、切分、实验和数值结果用逐篇 `paper_instance`。类别用 `concept`，凭持久标识确认的对象用 `identified_object`。
2. 分别记录指标定义和实际测量。结果节点保留对象、组别、时间、单位、统计口径和原值。换算保留依据。
3. 短引保留否定、限制与指代。回指跨段时列两段并说明关系。原文否定、未达显著、材料未报告各有相应记录。

### 3. 建立有向边，审阅跨篇身份

`edges[]` 给 `id`、`source`、`relation`、`target`、`direction: "source_to_target"`、`conditions[]`、`evidence_strength` 和 `evidence[]`。从实际主体指向客体。比较边保留基线、指标方向、工况和原值。条件数组用边引文中的原文短语，逐篇保留。

`direct` 需要原文给出关系与方向。用 `witness` 记录同一短引的 `source_form`、`predicate`、`target_form`，两端登记为节点名或别名。被动语序用 `order: "target_first"` 及带被动标记的谓词。常用谓词有机械核对规则，仍需回原文确认。

`reported` 留陈述归属。共现和推测写入 `uncertainty[]`。`inferred` 用 `premise_edge_ids` 与 `reason` 解释推导。关系缺证可留在查询缺口或标 `insufficient`。查询传 `include_inferred: true` 可纳入有前提的推断边。

审阅 `merges[]` 时逐条保留原实体 ID 和原文。

- 别名依原文展开、定义或指代确认。跨篇核对对象层级、标识、定义和用途。用缩写候选定向找原文。
- 共享概念用 `decision: "merge"`、`node_id`、`scope: "concept"`、`basis: "shared_definition"` 和 `reason`。每条 `members[]` 带 `entity_id`、`source_id`、`surface_form`、`scope`、`evidence[]`。规范节点也保留双方证据。两篇的实例、工况、测量值和结论分别挂在逐篇对象上。
- 合并同一对象要有持久标识或明确互指。填 `scope: "same_object"`、`basis: "persistent_identifier"` 或 `"explicit_coreference"`，保留双方 `identity_key` 和原句。用原文核对版本、批次和配置。
- 对同名异义、同名不同实例和未能对齐的版本写 `decision: "keep_separate"`、双方 `node_ids`、`reason` 和逐篇成员证据。术语可共同指向上层概念，实验关系各自保留。
- 用 `conflicts[]` 保留可比口径下的原文分歧，写两侧 `evidence[]`、涉及的 `nodes[]` 或 `edges[]`、`reason` 和待补材料。由不同条件解释的观测并列保存。

按需查实体类型、边的方向和自查表。 [图谱字段与审阅参考](references/rubric.md)

### 4. 执行查询，回放审计

把草图存为 `$W/graph-draft.json`，把问题规格数组存为 `$W/query-specs.json`，每题给 `id`、`question`、`type` 和实际图节点 ID。至少设计三个对案例有用的问题。

| 类型 | 可用参数与返回意义 |
| --- | --- |
| `path` | `source`、`target`、`max_depth`。寻找最短有向链，同长按边 ID 遍历。多跳返回推理级别和逐跳依据 |
| `compare` | 共享概念 `node`，可选 `relation` 或 `entity_type`。按独立论文列出已审阅概念的相关边和条件 |
| `unsupported` | `source`、`relation`、`target`。找到正向支撑边就返回，缺证时以「材料未支持」标记请求 |
| `neighbors` | `node` 与 `direction: out/in/both`。追查直接作用对象或上游 |
| `conflicts` | 可选 `node` 或 `source_id`。检索已记录的原文分歧 |

`relation`、`condition` 和 `source_id` 可过滤边。`condition` 取完整条件值。`steps[].evidence_indices` 从 0 起索引查询的 `evidence[]`。用 `subgraph` 的 ID 和 `comparisons` 的逐篇分组核对每跳条件。无命中时说明已查范围与所缺证据。

```bash
python3 "$S/audit_and_query_kg.py" query --work-dir "$W" \
  --graph "$W/graph-draft.json" --queries "$W/query-specs.json"
python3 - "$W" <<'PY'
import json
from pathlib import Path
import sys

work = Path(sys.argv[1])
graph = json.loads((work / "graph-draft.json").read_text(encoding="utf-8"))
queries = json.loads((work / "kg_queries.json").read_text(encoding="utf-8"))
graph["queries"] = queries["queries"]
(work / "graph.json").write_text(json.dumps(graph, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY
python3 "$S/audit_and_query_kg.py" audit --work-dir "$W" --graph "$W/graph.json"
python3 "$S/kg_workbench_pro.py" clock --work-dir "$W"
```

用 `kg_audit.json` 的 `counts`、`findings` 和 `nearest_match` 定位问题。改图后重跑查询和审计。科学同一性、术语等价与因果判断需回原文审阅。

### 5. 定稿并执行只读门禁

按案例契约更新 `$W/result-draft.json`，交代实际查询、缺口和冲突，记录变更 ID 与来源。加入论文时沿用稳定 ID，记录必要映射并重跑查询。下面以外置图为例。

```bash
python3 "$S/verify_kg_pro.py" finalize --case-json "$C" --work-dir "$W" \
  --output-dir "$O" --draft "$W/result-draft.json" --copy "$W/graph.json" graph.json
python3 "$S/verify_kg_pro.py" verify --case-json "$C" --work-dir "$W" \
  --output-dir "$O" > "$W/verify_report.json"
cat "$W/verify_report.json"
```

`deliver` 发布草稿。`finalize` 可发布更新稿或省略 `--draft` 刷新已交付结果的自查。可重复 `--copy 源 交付相对路径`。助手带入原案例标识和契约常量，补充 `self_check` 并保留自定义字段。根据实读和实际交付设状态。可给查询加 `--graphml` 导出。

`verify` 只读，结构报告写到标准输出。先修 `errors[]` 中的无效 JSON、重复键、必填或类型问题、缺失的声明产物、替代字符或未闭合围栏。覆盖、图谱审阅与引文建议走 `warnings[]`。报告的 `status: "success"` 表示门禁通过。作品状态由 `result_status` 单列，可以是 `partial`。可本地复跑同一份示例。 [示例命令](examples/minimal_example.md)

## Example A · Illustrative Example · 成功

相机记录输出摘录。各次实施保留局部 ID 和原照明。完整节点、关系和查询证据见 [示例输出图](examples/output/graph.json)。

```json
{
  "case_id": "illustrative-amber-slate",
  "status": "success",
  "sources": [{"source_id": "bench-a"}, {"source_id": "bench-b"}],
  "uncertainty": ["Slate 试验使用 Amber averaging pass 的关系在材料中未得到支持。"],
  "change_records": [{"action": "align", "node_id": "concept:frame-averaging"}],
  "edges": [{
    "id": "bench-a:uses-averaging", "source": "bench-a:trial", "relation": "uses",
    "target": "bench-a:averaging-pass", "direction": "source_to_target",
    "conditions": ["fixed lighting"], "evidence_strength": "direct",
    "evidence": [{"source_id":"bench-a","paragraph_id":"p1","page":null,
      "quote":"The Amber trial used the Amber averaging pass under fixed lighting."}]
  }],
  "merges": [{
    "decision": "merge", "node_id": "concept:frame-averaging",
    "reason": "两处都用 combines consecutive camera frames 定义概念。",
    "members": [
      {"source_id":"bench-a","entity_id":"bench-a:frame-averaging","surface_form":"Frame Averaging"},
      {"source_id":"bench-b","entity_id":"bench-b:frame-averaging","surface_form":"Frame Averaging"}
    ]
  }, {
    "decision": "keep_separate", "node_ids": ["bench-a:rsc", "bench-b:rsc"],
    "reason": "RSC 在两篇分别展开为 Residual Signal Check 和 Reference Scale Calibration。"
  }],
  "queries": [
    {"id":"q-path","executed":true,"status":"answered","evidence_level":"inference","subgraph":{
      "nodes":["bench-a:averaging-pass","bench-a:trial","concept:frame-averaging"],
      "edges":["bench-a:uses-averaging","bench-a:implements-averaging"]}},
    {"id":"q-compare","executed":true,"status":"answered","subgraph":{
      "nodes":["bench-a:averaging-pass","bench-b:averaging-pass","concept:frame-averaging"],
      "edges":["bench-a:implements-averaging","bench-b:implements-averaging"]}},
    {"id":"q-gap","executed":true,"status":"insufficient_evidence","unsupported_relations":[
      {"source":"bench-b:trial","relation":"uses","target":"bench-a:averaging-pass","status":"材料未支持"}]}
  ],
  "self_check": {"status":"success","warnings":[],"graph_checks":[
    {"citations_checked":30,"citations_matched":30,"queries_replayed":3}
  ]}
}
```

## Example B · Illustrative Example · 部分完成

转查同一示例记录的相机增益。Amber 的方案和日志有分歧，Slate 文本未报告增益。下面是该问题的结构化输出示意。

```json
{
  "case_id": "illustrative-camera-gain",
  "status": "partial",
  "sources": [{"source_id":"bench-a"}, {"source_id":"bench-b"}],
  "uncertainty": ["Amber 运行时增益无法确定，需核对相机生效配置。","Slate 材料未报告增益，无法完成跨篇对照。"],
  "change_records": [{"action":"record_conflict","id":"amber-gain","reason":"同一试验的方案和日志对设置表述不同。"}],
  "conflicts": [{
    "id":"amber-gain","nodes":["bench-a:trial"],
    "reason":"两处描述分别声称使用 manual gain 与 automatic gain，缺生效配置。",
    "evidence":[
      {"source_id":"bench-a","paragraph_id":"p4","page":null,"quote":"The Amber trial protocol says the camera used manual gain."},
      {"source_id":"bench-a","paragraph_id":"p5","page":null,"quote":"The Amber trial log says the camera used automatic gain."}
    ]
  }],
  "queries_pending":["跨篇增益可比性待取得 Slate 增益和 Amber 生效配置。"]
}
```
