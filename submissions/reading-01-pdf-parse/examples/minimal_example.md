# ILLUSTRATIVE EXAMPLE — NOT FORMAL CASE OUTPUT

以任意有权读取的本地科研 PDF 替换 `/tmp/example-paper.pdf`。

## Standalone

在 Skill 根目录中运行。

```bash
export PYTHONDONTWRITEBYTECODE=1
python3 scripts/probe_env.py
python3 scripts/parse_pdf.py --pdf /tmp/example-paper.pdf --out-dir /tmp/example-pdf-output
python3 scripts/verify_parse.py --out-dir /tmp/example-pdf-output
```

## Harbor

示意输入由平台提供，`/input/task.md` 描述实际任务。

```json
{
  "case_id": "example-case",
  "materials": [{"path": "materials/example-paper.pdf"}],
  "output_contract": {
    "type": "object",
    "required": ["title", "page_count", "sections"],
    "properties": {
      "title": {"type": "string"},
      "page_count": {"type": "integer"},
      "sections": {"type": "array"}
    }
  }
}
```

```bash
mkdir -p /app/work /app/output
cd /app/work
export PYTHONDONTWRITEBYTECODE=1
python3 /skills/weekly-skill/scripts/probe_env.py
python3 /skills/weekly-skill/scripts/parse_pdf.py \
  --case-json /input/case.json --task-md /input/task.md \
  --work-dir /app/work --out-dir /app/output
python3 /skills/weekly-skill/scripts/verify_parse.py \
  --out-dir /app/output --case-json /input/case.json
```

查看 [示意结果片段](sample_output_illustrative.json) 对照段落锚点和缺项记录。正式运行时从平台的原始材料生成完整产物。
