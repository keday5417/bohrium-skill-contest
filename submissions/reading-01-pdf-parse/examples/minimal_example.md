# ILLUSTRATIVE EXAMPLE — NOT A FORMAL CASE OR ANSWER

这个例子展示从读取 PDF 到最终机械验证的接口。所有值和坐标均为示意。将有权读取的 PDF 放在测试目录，或者用[本地评测协议](../references/self_eval_benchmark.md)生成纯合成夹具。

## 准备本地输入

在 Skill 根目录运行。示意的任务要求是登记一个文档标题及其来源，并说明仍待校对的字段。实际运行按阅读到的任务和契约交付。

```bash
export PYTHONDONTWRITEBYTECODE=1
mkdir -p /tmp/r01v4_test/example/{input,work,output}
export TMPDIR=/tmp/r01v4_test/example/work TMP=/tmp/r01v4_test/example/work TEMP=/tmp/r01v4_test/example/work
```

将待解析原件复制到 `/tmp/r01v4_test/example/input/paper.pdf`。示意 `/tmp/r01v4_test/example/input/case.json` 如下。

```json
{
  "case_id": "illustrative-pdf",
  "materials": [{"path": "paper.pdf"}],
  "output_contract": {
    "type": "object",
    "required": ["case_id", "status", "title", "sources", "uncertainty", "change_records"],
    "properties": {
      "case_id": {"const": "illustrative-pdf"},
      "status": {"enum": ["partial", "success"]},
      "title": {"type": ["string", "null"]},
      "sources": {"type": "array", "minItems": 1},
      "uncertainty": {"type": "array"},
      "change_records": {"type": "array", "minItems": 1}
    },
    "additionalProperties": false
  }
}
```

## 解析与核查

```bash
python3 scripts/parse_pdf_pro.py --case /tmp/r01v4_test/example/input/case.json \
  --work-dir /tmp/r01v4_test/example/work --render-pages all --pages 1
```

先打开工作目录的 `parsed_structure.json`。对照所引用的物理页原图或 PNG，核实候选是否是真实题名。结构和全文底稿包含页号和块 ID，可同时打开契约摘要和问题摘要缩小核查范围。若原件破损或内容不足，则记录该项无法判断。可选 OCR 可加 `--ocr --lang eng`，引擎需要已安装语言。

以下示意工作结构片段展示应查阅的中间字段。真实提取可能有多个来源、多个物理页和更多块。

```json
{
  "source_id": "s001",
  "total_pages": 1,
  "scanned_pages": [],
  "pages": [{
    "page": 1,
    "preview": "s001-p0001.png",
    "blocks": [{
      "kind": "heading_candidate",
      "source_id": "s001",
      "page": 1,
      "block_id": "s001:p0001:b0001",
      "bbox": [44, 83, 315, 103],
      "method": "fitz",
      "text": "Illustrative document title"
    }]
  }]
}
```

Agent 核对原件后按实际契约保存 `/tmp/r01v4_test/example/output/result.json`。以下是部分完成的示意，某些题名字符需要更清晰的原件。若能确认真实完整题名，填入相应原文，记录校对变更并核查剩余要求，再设成功状态。

```json
{
  "case_id": "illustrative-pdf",
  "status": "partial",
  "title": null,
  "sources": [{
    "source_id": "s001",
    "page": 1,
    "block_id": "s001:p0001:b0001",
    "bbox": [44, 83, 315, 103]
  }],
  "uncertainty": [{
    "kind": "unverified_or_missing",
    "field": "title",
    "page": 1,
    "reason": "The title region is visible. Some glyphs require a higher quality source."
  }],
  "change_records": [{
    "action": "reviewed title candidate at the documented region"
  }]
}
```

上例为最小接口。生产输出应登记实际源的 SHA-256 和字节数，字段位置与类型由案例契约决定。

## 验证保存后的最终文件

```bash
python3 scripts/verify_parse_pro.py --case /tmp/r01v4_test/example/input/case.json \
  --result /tmp/r01v4_test/example/output/result.json --work-dir /tmp/r01v4_test/example/work
```

若最终输出还包括题目指定的 `tables.md`，增加 `--artifact tables.md` 同步验收。机器报告写在工作目录下的 `verify_report.json`，机械门禁通过时报告 `status="success"`，QA 提醒在 `warnings[]`。更改最终文件并保存后再次运行验证。

在 Harbor 中，先读 `/input/task.md` 和实际 `/input/case.json`，用 `/app/work` 保存工作文件，用 `/app/output` 保存实际交付，详情见 [Skill](../SKILL.md)。
