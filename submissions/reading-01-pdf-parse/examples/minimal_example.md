# 最小调用示例（Illustrative Example）

本例测试从实际 PDF 到最终 JSON 的接口。用一份可读取的 PDF 作材料，在技能根目录执行以下命令，先将 `/path/to/local.pdf` 替换为文件路径。

```bash
export PYTHONDONTWRITEBYTECODE=1
demo=/tmp/pdf-example
mkdir -p "$demo"/{input,work,output}
cp /path/to/local.pdf "$demo/input/sample.pdf"
DEMO="$demo" python3 - <<'PY'
import json
import os
from pathlib import Path

root = Path(os.environ["DEMO"])
types = dict(case_id="string", status="string", document="array",
             sources="array", uncertainty="array", change_records="array")
case = dict(case_id="illustrative-pdf", materials=[dict(path="sample.pdf")],
            output_contract=dict(type="object", required=list(types),
                                 properties={key: dict(type=value) for key, value in types.items()}))
(root / "input/case.json").write_text(json.dumps(case), encoding="utf-8")
(root / "input/task.md").write_text("Extract the document text with physical-page evidence.\n", encoding="utf-8")
PY
python3 scripts/parse_pdf_pro.py --case "$demo/input/case.json" --work-dir "$demo/work"
```

先读 `contract_summary.json` 和 `tables_and_issues_digest.md`，再在 `parsed_document.md` 找到原文，用块 ID 到 `parsed_structure.json` 核对页与行框。若正在审校，可把 [Skill 的示意结果](../SKILL.md#示意结果)保存为 `$demo/output/result.json`。该状态下 `document` 为空，`sources` 指向本例复制的材料。完成后用实际可验证的文本和页锚填充 `document`，更新状态和不确定性。

```bash
python3 scripts/verify_parse_pro.py --case "$demo/input/case.json" \
  --result "$demo/output/result.json" --work-dir "$demo/work"
```

验收报告写入 `$demo/work/verify_report.json`。需要交付表格附件的真实案例可在保存附件后增加 `--artifact tables.md`。在 Harbor 中使用实际 `/input`，底稿写 `/app/work`，交付写 `/app/output`。
