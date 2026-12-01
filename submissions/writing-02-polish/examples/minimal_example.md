# 示例 / Illustrative Example

本例为虚构装置与合成句子。它演示常用契约、来源、稿件和修改记录的关系。

## 输入

在自选工作目录创建 `case.json` 和 `draft.md`。设当前目录为本例的输入与输出根目录，`SKILL` 指向技能根目录。

`case.json`

~~~json
{
  "case_id": "example-sensor",
  "manuscript": "draft.md",
  "output_contract": {
    "type": "object",
    "required": ["case_id", "status", "sources", "uncertainty", "change_records", "artifacts"],
    "properties": {
      "case_id": {"const": "example-sensor"},
      "status": {"enum": ["partial", "success"]},
      "sources": {"type": "array", "minItems": 1},
      "uncertainty": {"type": "array"},
      "change_records": {
        "type": "array",
        "minItems": 1,
        "items": {
          "type": "object",
          "required": ["sentence_id", "original", "revised", "edit_type", "reason"]
        }
      },
      "artifacts": {"type": "array", "minItems": 1}
    }
  }
}
~~~

`draft.md`

~~~md
# Abstract

The sensor may detects a shift of 5.0 mg in Fig. 1 [1]. It was calibrated at 50 Hz.
~~~

本例任务为修正英文主谓与指代，保留可能性、计量与图表引用。若另有任务文件或术语材料，可用 `--task-md` 或 `--reference` 记录其指纹。

## 调用

~~~sh
mkdir -p work output
PYTHONDONTWRITEBYTECODE=1 python3 "$SKILL/scripts/analyze_manuscript_pro.py" \
  --case-json case.json --work-dir work --term sensor
~~~

打开 `work/manuscript_workbench.md` 和 `work/invariants.json`。第一句应有句 ID `S001-S00001`，小数位数为 1，单位 mg，包含 `may`、`Fig. 1` 和 `[1]`。第二句应包含 `50 Hz` 并给出首读指代线索。工作台中也有案例和实际稿件的 SHA-256。

## 编辑及保存

把经核对的改文保存为 `output/polished.md`。

~~~md
# Abstract

The sensor may detect a shift of 5.0 mg in Fig. 1 [1]. The sensor was calibrated at 50 Hz.
~~~

保存 `output/result.json`。初次保存时用 `partial` 检查材料与契约。下面展示人工完成证据核对后的完整示意结果，实际来源对象可从分析器补入 SHA-256，并使用与材料一致的路径。

~~~json
{
  "case_id": "example-sensor",
  "status": "success",
  "sources": [
    {
      "source_id": "S001",
      "path": "draft.md",
      "span": "Abstract, line 3",
      "evidence_status": "observed_fact"
    }
  ],
  "uncertainty": [],
  "change_records": [
    {
      "sentence_id": "S001-S00001",
      "source_id": "S001",
      "line": 3,
      "original": "The sensor may detects a shift of 5.0 mg in Fig. 1 [1].",
      "revised": "The sensor may detect a shift of 5.0 mg in Fig. 1 [1].",
      "edit_type": "grammar",
      "reason": "Use the base form after may and preserve the claim's tentativeness, precision, unit and references."
    },
    {
      "sentence_id": "S001-S00002",
      "source_id": "S001",
      "line": 3,
      "original": "It was calibrated at 50 Hz.",
      "revised": "The sensor was calibrated at 50 Hz.",
      "edit_type": "referent",
      "reason": "Name the sensor as the object of calibration and retain the specified frequency."
    }
  ],
  "artifacts": [{"path": "polished.md", "role": "polished_manuscript"}]
}
~~~

这两处修订以原句和落盘改句为准。编辑者从成品中能指出传感器、两项计量及假设强度，并从记录定位到原稿。实际任务若要求图像本身或参考文献，完整结果需要覆盖那些材料并记录其来源。

## 验证

~~~sh
PYTHONDONTWRITEBYTECODE=1 python3 "$SKILL/scripts/verify_polish_pro.py" \
  --case-json case.json --work-dir work --out-dir output --polished output/polished.md
~~~

示意 `work/verify_report.json`

~~~json
{"passed": true, "errors": [], "warnings": []}
~~~

验证器的命令行摘要还会给出错误和警告的数量。把稿件中 `5.0 mg` 改成 `5.0` 会得到 `INVARIANT_DIFF`，硬门禁仍可通过。移走 `polished.md` 会得到 `ARTIFACT_MISSING`。发现任何需修复的内容时还原或完成核对，再重跑验证。最后一次保存 `result.json` 后的报告才对应最终交付。
