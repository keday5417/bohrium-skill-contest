# ILLUSTRATIVE EXAMPLE ／ 示例

将以下两句话存为工作目录中的 `draft.md`。

~~~md
The sensor may detects a shift of 5 mg in Fig. 1 [1]. It was calibrated at 50 Hz.
~~~

从技能根目录运行。先读取 `/tmp/polish-example/work/manuscript_index.json` 中实际的句子 ID。

~~~sh
python3 scripts/analyze_manuscript.py --input /tmp/polish-example/draft.md \
  --work-dir /tmp/polish-example/work --out-dir /tmp/polish-example/output
~~~

将以下内容存为 `/tmp/polish-example/revisions.json`。

~~~json
{
  "revisions": [
    {
      "sentence_id": "M001-S0001",
      "original": "The sensor may detects a shift of 5 mg in Fig. 1 [1].",
      "revised": "The sensor may detect a shift of 5 mg in Fig. 1 [1].",
      "edit_type": "grammar",
      "reason": "Use the base form detect after may to repair the verb phrase and preserve tentativeness."
    }
  ]
}
~~~

~~~sh
python3 scripts/verify_polish.py --work-dir /tmp/polish-example/work \
  --out-dir /tmp/polish-example/output --revisions /tmp/polish-example/revisions.json
python3 scripts/verify_polish.py --work-dir /tmp/polish-example/work \
  --out-dir /tmp/polish-example/output --verify-only
~~~

示例产物 `polished_manuscript.md`

~~~md
The sensor may detect a shift of 5 mg in Fig. 1 [1]. It was calibrated at 50 Hz.
~~~

示例门禁输出

~~~json
{"status":"success","case_id":"standalone","warnings":[],"errors":[]}
~~~

`revision_log.md` 记录 M001-S0001 的原句、改句、类型及理由。
`polish_audit.json` 还保留 50 Hz 所在的未改句证据。删掉 mg 会报告 `QUANTITY_CHANGED`。
仅将 may detect 改成 proves 时，`HEDGE_STRENGTH` 提示回读上下文。
