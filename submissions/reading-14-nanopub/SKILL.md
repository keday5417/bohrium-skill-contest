---
name: nanopublication-extractor
description: 从科研原件拆分可单独检验的断言，逐字定位证据，核对论文版本，再按案例契约交付结构化结果或 Nanopublication 四图。
---

# 原子断言与逐字证据

Harbor 将 Skill 安装到 `/skills/weekly-skill`。读取 `/input/case.json`、`/input/task.md` 和实际材料。索引、审计和草稿放在 `/app/work`，最终 `result.json` 和要求的产物放在 `/app/output`。本地可覆盖路径。

`output_contract` 决定原字段名、必填项、形态和文件名。保留原 `case_id` 及 `status`、`sources`、`uncertainty`、`change_records`。四图字段在契约允许时使用。案例要求 RDF 时按指定格式交付。

总预算 **64 次模型请求 / 900 秒 / 每次最多 16,384 tokens（约 16k，含推理）**。按实际耗时进入下一闸门。首次探针前已消耗的秒数可通过 `--elapsed` 传入，`clock` 从工作索引的起点累计。

| 闸门 | 到点应有的结果 |
| --- | --- |
| ≤150s | 已读契约和任务，明确材料清单、待回答问题及已知缺口。契约允许时交付可解析的诚实 `partial`。 |
| ≤660s | 完成核心结论的拆分、最小证据与来源版本绑定。材料缺失时保留已完成范围和接管点。 |
| ≤780s | 跑审计，修正关键引文、定位和图链接。生成任务指定的机读产物。 |
| ≤840s | `finalize` 后运行只读 `verify`，回读实际结果及声明文件。 |
| 840–900s | 只处理影响交付的缺项或失败，保留已核对的可用版本。 |

## 1. 探针和早期交付

在同一个 Bash 会话执行。需要指定材料时，在完整 `probe` 的 `--input` 后依序列出真实文件。

```bash
export PYTHONDONTWRITEBYTECODE=1
S=${NANOPUB_SCRIPTS:-/skills/weekly-skill/scripts}
CASE=${NANOPUB_CASE:-/input/case.json}
TASK=${NANOPUB_TASK:-$(dirname "$CASE")/task.md}
W=${NANOPUB_WORK:-/app/work}
O=${NANOPUB_OUTPUT:-/app/output}
D="$W/draft.json"
BASE=(--case-json "$CASE" --work-dir "$W" --output-dir "$O")
ROWS=()
if [[ -n ${NANOPUB_ASSERTIONS_KEY:-} ]]; then ROWS=(--assertions-key "$NANOPUB_ASSERTIONS_KEY"); fi
python3 "$S/parse_nanopub_pro.py" probe "${BASE[@]}" --task-md "$TASK" --inventory-only
cat "$TASK"
```

根据契约把已完成的观察或材料缺口写到 `$D`，用案例允许的部分状态和真实来源。若首批输出暂缺契约硬性要求的字段或产物，先把草稿保存在工作目录。补齐后再交付。

```bash
test -s "$D" && python3 "$S/verify_nanopub_pro.py" deliver "${BASE[@]}" "${ROWS[@]}" --draft "$D"
```

## 2. 标引原文，按问题阅读

```bash
python3 "$S/parse_nanopub_pro.py" probe "${BASE[@]}" --task-md "$TASK"
python3 "$S/parse_nanopub_pro.py" read --work-dir "$W" --output-dir "$O" --candidates --range 1:30
python3 "$S/parse_nanopub_pro.py" clock --work-dir "$W" --output-dir "$O"
```

`--section` 与 `--grep` 匹配不区分大小写的子串，`--page` 用 PDF 物理页。`--range 1:30` 包含过滤后的首尾序号。`source_outline.json` 保留逐字锚点、候选句和来源指纹，`clean_paper.md` 便于扫读。

先定位结果，再从方法与图表核对对象、单位、分母和脚注。多栏重排、OCR 与表格回原页确认。文本层不可读时记录能直接观察的页和图表，字形或位置无法确认时标明缺口。

## 3. 用反例决定一条断言的边界

- 把句中各个结果换成相反的观察。某项可单独被推翻时，为它单独写主体、关系、对象和范围。共同使用的样本、时间、干预和测量条件复制到每条相关断言。只有同一检验支持的联合效应保持联合对象。
- 分别定位主体和比较对象。原句的“分别”先展开指标与组的对应关系。负号、大小方向、基准组、分母、单位和测量时点一起核对。两组取值和它们的差值是不同判断，派生值要留下运算和口径。
- 保留否定、量词和模态。“仅在 A 且 B”保留联合前提。“无显著差异”写明样本、检验和阈值。作者提出的解释保留归属与可能性。相关、先后或并发只能支持原文对应的关系强度。
- 用 `confidence_basis` 给出证据强度的理由。主体、方向、数值、范围、归属和版本一致时才合并重复断言，保留证据锚和修订理由。

## 4. 绑定最短充分证据及出版信息

- 先给能支持关系、对象和量值的最短原文，引文逐字写入 `quote`。单个片段缺少条件或实体指代时，分别补必要的定义、表头或上文锚。逐个删减证据，删后仍可独立核查的片段可以去掉。多锚分别记录，保留能够复原的顺序。
- 每段证据记录 `source_id`、`locator` 和实际 `page`（有 PDF 页时）。源内重复的同一引文补 `char_start`。索引按源版本核对大小写、标点、空格和数值。表格与 OCR 补 `visual_review`。失配先查审计给出的 `nearest`，再回原件确认写法和位置。
- 区分本论文直接测量、作者推论、转引的前人结果和可复算的衍生值。写 `evidence_type` 与 `attribution`。对于推论给出依据，转述保留原引文标识或脚注。来源变动时保留不同版本的指纹和锚点，冲突记录双方、比较口径及仍受影响的问题。
- 以原件题首页、出版标记或随料记录核对论文标识、作者、年份、版本。每个已填值给 `metadata_evidence`。查过仍未报告的项用 `not_reported`，材料不可访问或版本冲突则另记原因和接管点。任务已覆盖、科学结论已复核且审计无错误时，可按契约给 `success`，并如实保留未报告字段。

`head` 引向三个命名图，`provenance.assertion` 回连断言图，`pubinfo.nanopublication` 回连本条 ID。用 `--assertions-key` 选择案例指定的断言数组。字段与判据见 [审阅量表](references/rubric.md)。

## 5. 审计、按需导出和终审

更新 `$D` 后运行审计。按案例实际需要在运行前给 `NANOPUB_JSONLD_PATH` 或 `NANOPUB_TRIG_PATH` 设置输出目录下的相对文件名。默认只审计契约 JSON 草稿。

```bash
FORMATS=()
COPIES=()
RDF=()
if [[ -n ${NANOPUB_JSONLD_PATH:-} ]]; then
  FORMATS+=(--format json-ld)
  COPIES+=(--artifact "$W/nanopubs.json=$NANOPUB_JSONLD_PATH")
  RDF+=(--rdf "$O/$NANOPUB_JSONLD_PATH")
fi
if [[ -n ${NANOPUB_TRIG_PATH:-} ]]; then
  FORMATS+=(--format trig-text)
  COPIES+=(--artifact "$W/nanopubs.txt=$NANOPUB_TRIG_PATH")
  RDF+=(--rdf "$O/$NANOPUB_TRIG_PATH")
fi
python3 "$S/audit_and_export_nanopub.py" audit "${BASE[@]}" "${ROWS[@]}" --result "$D" "${FORMATS[@]}"
```

先处理 `nanopub_audit.json` 的 `errors[]`。按提示重新定位或缩小主张，逐条判定 `warnings[]` 中的复合谓词候选和证据充分性。审计成功还需人工回原件确认语义。阶段缺口写进 `uncertainty`，在 `status` 保留真实覆盖情况。若修稿或改范围，重跑上段审计再交付。

```bash
python3 "$S/verify_nanopub_pro.py" finalize "${BASE[@]}" "${ROWS[@]}" --draft "$D" "${COPIES[@]}" &&
  python3 "$S/verify_nanopub_pro.py" verify "${BASE[@]}" "${ROWS[@]}" "${RDF[@]}" > "$W/verify_report.json"
cat "$W/verify_report.json"
```

`deliver` 和 `finalize` 显式登记并复制声明产物，在契约允许时写入 `self_check`。`verify` 输出 JSON 到 stdout，报告的 `status="success"` 表示门禁通过，`result_status` 是原有的案例状态。引文、粒度和 RDF 图问题在终审进入 `warnings[]`。结构、重复键、必填、类型常量、声明文件、U+FFFD 和围栏问题参照 `errors[]`。本地完整复跑见 [最小示例](examples/minimal_example.md)。

## Example A · Illustrative Example

同一个教学句包含可独立核查的冷却时长和峰值温度，各引文另绑定共同的环境条件。出版字段取自同一教学原件的第 3–6 行，`custom_extra` 展示开放契约的扩展字段。

```json
{
  "case_id": "illustrative-cooling",
  "status": "success",
  "contract_revision": 1,
  "custom_extra": {"context": "Illustrative Example A"},
  "sources": [
    {
      "source_id": "source-001",
      "file": "note.md",
      "bytes": 268,
      "sha256": "6ceb1e24a6dadc3a1451be6701e443e94f0ef91d409bf6ca14d8d30ca805dd6b"
    }
  ],
  "uncertainty": [],
  "change_records": [{"anchor": "note.md:L9", "action": "Separated the time-to-target and peak-temperature observations."}],
  "nanopublications": [
    {
      "id": "urn:example:cooling",
      "head": {
        "id": "urn:example:cooling:head",
        "assertion": "urn:example:cooling:assertion",
        "provenance": "urn:example:cooling:provenance",
        "pubinfo": "urn:example:cooling:pubinfo"
      },
      "assertion": {
        "id": "urn:example:cooling:assertion",
        "statement": "At 22 °C in still air, the ribbed housing reached 30 °C in 8 min.",
        "subject": "Time for the ribbed housing to reach 30 °C",
        "relation": "measured_as",
        "object": "8 min",
        "conditions": ["22 °C ambient temperature", "still air"],
        "confidence_basis": "The supplied note reports the value under the stated conditions."
      },
      "provenance": {
        "id": "urn:example:cooling:provenance",
        "assertion": "urn:example:cooling:assertion",
        "evidence": [
          {
            "source_id": "source-001",
            "locator": "L9",
            "quote": "At 22 °C in still air",
            "evidence_type": "direct_observation",
            "attribution": "paper_authors"
          },
          {
            "source_id": "source-001",
            "locator": "L9",
            "quote": "the ribbed housing reached 30 °C in 8 min",
            "evidence_type": "direct_observation",
            "attribution": "paper_authors"
          }
        ]
      },
      "pubinfo": {
        "id": "urn:example:cooling:pubinfo",
        "nanopublication": "urn:example:cooling",
        "paper_id": "demo:cooling-note",
        "authors": ["Mira Ren"],
        "year": 2025,
        "version": "teaching-v1",
        "metadata_evidence": {
          "paper_id": {"source_id": "source-001", "locator": "L3", "quote": "Paper ID: demo:cooling-note"},
          "authors": {"source_id": "source-001", "locator": "L4", "quote": "Authors: Mira Ren"},
          "year": {"source_id": "source-001", "locator": "L5", "quote": "Year: 2025"},
          "version": {"source_id": "source-001", "locator": "L6", "quote": "Version: teaching-v1"}
        }
      }
    },
    {
      "id": "urn:example:peak",
      "head": {
        "id": "urn:example:peak:head",
        "assertion": "urn:example:peak:assertion",
        "provenance": "urn:example:peak:provenance",
        "pubinfo": "urn:example:peak:pubinfo"
      },
      "assertion": {
        "id": "urn:example:peak:assertion",
        "statement": "At 22 °C in still air, the ribbed housing's surface temperature peaked at 42 °C.",
        "subject": "Peak surface temperature of the ribbed housing",
        "relation": "measured_as",
        "object": "42 °C",
        "conditions": ["22 °C ambient temperature", "still air"],
        "confidence_basis": "The supplied note reports the value under the stated conditions."
      },
      "provenance": {
        "id": "urn:example:peak:provenance",
        "assertion": "urn:example:peak:assertion",
        "evidence": [
          {
            "source_id": "source-001",
            "locator": "L9",
            "quote": "At 22 °C in still air",
            "evidence_type": "direct_observation",
            "attribution": "paper_authors"
          },
          {
            "source_id": "source-001",
            "locator": "L9",
            "quote": "the ribbed housing's surface temperature peaked at 42 °C",
            "evidence_type": "direct_observation",
            "attribution": "paper_authors"
          }
        ]
      },
      "pubinfo": {
        "id": "urn:example:peak:pubinfo",
        "nanopublication": "urn:example:peak",
        "paper_id": "demo:cooling-note",
        "authors": ["Mira Ren"],
        "year": 2025,
        "version": "teaching-v1",
        "metadata_evidence": {
          "paper_id": {"source_id": "source-001", "locator": "L3", "quote": "Paper ID: demo:cooling-note"},
          "authors": {"source_id": "source-001", "locator": "L4", "quote": "Authors: Mira Ren"},
          "year": {"source_id": "source-001", "locator": "L5", "quote": "Year: 2025"},
          "version": {"source_id": "source-001", "locator": "L6", "quote": "Version: teaching-v1"}
        }
      }
    }
  ],
  "artifacts": ["nanopubs.json", "nanopubs.txt"],
  "self_check": {
    "contract": "passed",
    "assertions": 2,
    "quotes_checked": 12,
    "quote_matches": 12,
    "audit_errors": 0,
    "audit_warnings": 0,
    "verified_artifacts": ["nanopubs.json", "nanopubs.txt", "result.json"]
  }
}
```

## Example B · Illustrative Example

单条位移观察有逐字支撑。任务要求核实作者、年份和版本，但当前材料只给了论文标识。`partial` 保留已有观察和具体接管材料。

```json
{
  "case_id": "illustrative-fixture",
  "status": "partial",
  "custom_extra": {"context": "Illustrative Example B"},
  "sources": [
    {
      "source_id": "source-001",
      "file": "note.md",
      "bytes": 130,
      "sha256": "8ee691885ce844f0a9fb548d2e2af3fe97fde342d65af4ad8697814874092199"
    }
  ],
  "uncertainty": [
    {"kind": "not_reported", "fields": ["authors", "year", "version"], "effect": "Publication attribution remains unresolved."}
  ],
  "change_records": [{"anchor": "note.md:L6", "action": "Kept the load and deflection linked to the reported observation."}],
  "attribution_gap": "Obtain the title page or a versioned release record for demo:fixture-note.",
  "findings": [
    {
      "id": "urn:example:clamp",
      "head": {
        "id": "urn:example:clamp:head",
        "assertion": "urn:example:clamp:assertion",
        "provenance": "urn:example:clamp:provenance",
        "pubinfo": "urn:example:clamp:pubinfo"
      },
      "assertion": {
        "id": "urn:example:clamp:assertion",
        "statement": "The clamp deflected 2 mm at a load of 10 N.",
        "subject": "Clamp deflection",
        "relation": "measured_as",
        "object": "2 mm",
        "conditions": ["10 N load"],
        "confidence_basis": "The supplied note reports the value under the stated conditions."
      },
      "provenance": {
        "id": "urn:example:clamp:provenance",
        "assertion": "urn:example:clamp:assertion",
        "evidence": [
          {
            "source_id": "source-001",
            "locator": "L6",
            "quote": "The clamp deflected 2 mm at a load of 10 N",
            "evidence_type": "direct_observation",
            "attribution": "paper_authors"
          }
        ]
      },
      "pubinfo": {
        "id": "urn:example:clamp:pubinfo",
        "nanopublication": "urn:example:clamp",
        "paper_id": "demo:fixture-note",
        "authors": "not_reported",
        "year": "not_reported",
        "version": "not_reported",
        "metadata_evidence": {"paper_id": {"source_id": "source-001", "locator": "L3", "quote": "Paper ID: demo:fixture-note"}}
      }
    }
  ],
  "self_check": {
    "contract": "passed",
    "assertions": 1,
    "quotes_checked": 2,
    "quote_matches": 2,
    "audit_errors": 0,
    "audit_warnings": 0,
    "verified_artifacts": []
  }
}
```
