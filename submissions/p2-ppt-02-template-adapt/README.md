# P02 学术 PPT 模板与格式适配

对应赛题 `ppt-710fbc72`。PPTX 的读写、继承、可编辑表格与备注、静态核验使用 Python 3.9+ 标准库。适配产物和示例二进制文件在运行时生成。

## 用法

在 Harbor 中，从 `/app/work` 调用安装目录中的脚本。

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -S /skills/weekly-skill/scripts/p02.py run
```

本地使用自己的 UTF-8 `case.json`、`task.md` 和附件。可通过 `--plan` 提供经核对的计划。默认模板输入支持 `.pptx` 和 `.potx`。

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -S scripts/p02.py run \
  --input-dir /tmp/my-p02/input --plan /tmp/my-p02/work/plan.json \
  --work-dir /tmp/my-p02/work --output-dir /tmp/my-p02/output
```

| 参数 | 用途 |
|---|---|
| `--case`、`--task` | 单独指定任务文件，附件相对于 `case.json` 所在目录 |
| `--template`、`--starting` | 显式指定输入目录内的目标模板或起始演示 |
| `--plan` | 经核对的页级计划 JSON，也可通过 `case.json` 的 `plan` 或 `slide_plan` 传入 |
| `--work-dir`、`--output-dir` | 中间记录和交付产物的位置 |

`inspect` 输出附件 SHA-256、实际文本定位和版式清单。`map-template` 输出逐页映射预览。`adapt` 先写可编辑演示和结构化结果。`render` 对当前成稿尝试导出。`verify` 读回实际 ZIP 部件和最终结果，失败返回 `1`。可核验的 `partial` 结果返回 `0`，例如本机缺少 Office 渲染命令但其余契约与静态检查通过。

## 输入和计划

`case.json` 提供 `case_id`、附件路径、`constraints` 和原始 `output_contract`。常用附件键为 `target_template`、`starting_pptx`、`sources`。源材料可声明 `source_id`、`publication_type`、`version` 和 `doi`。同名模板候选时显式传参。约束支持页数上下限、语言、听众和时长。

材料模式下用 `inspect` 确认来源 ID 和位置，再按实际证据规划每页。下面是一段仅说明接口的 **Illustrative Example**。

```json
{
  "evidence_map": [
    {
      "evidence_id": "e1",
      "source_id": "paper",
      "locator": "PDF p. 4, Results, Figure 2",
      "status": "observed_fact",
      "excerpt": "Recovery increased from 18.4% to 21.7%."
    }
  ],
  "slides": [
    {
      "slide_id": "results",
      "role": "results",
      "title": "Recovery increased in the test batch",
      "claim": "Recovery increased from 18.4% to 21.7%.",
      "bullets": ["Figure 2 reports the batch-level result."],
      "figures": [{"path": "figures/recovery.png", "label": "Figure 2", "caption": "Batch recovery"}],
      "tables": [{"label": "Table 1", "rows": [["Arm", "Recovery"], ["Control", "18.4%"], ["Treatment", "21.7%"]]}],
      "notes": ["Explain the intervention and the single-batch limitation."],
      "duration_seconds": 45,
      "evidence_ids": ["e1"],
      "layout_name": "Results"
    }
  ]
}
```

- 证据可标记 `observed_fact`、`inference`、`unverified_or_missing`。推断提供 `reasoning` 或 `basis_evidence_ids`。文本型来源可用 `line 12`、`PDF p. 4` 或 `paragraph 6` 定位，脚本将 `excerpt` 与对应位置的提取文字比对。图表标签、正文引用和来源定位应一致。SVG 可指定同纵横比的 `fallback_path`。
- 迁移模式由实际起始稿决定源页顺序。计划里的 `slides` 可用 `source_index` 从 1 开始定位源页，填写 `layout_name`、`evidence_ids`、`duration_seconds` 或 `extra_notes`。原有备注在附加内容之前保留。
- 材料模式在页数可变时自动使用续页。迁移默认保留源页数。无固定页数时可显式启用 `allow_slide_split`。固定页数下的容量问题会保留可取回的讲稿和数据并写入偏差记录。
- 已指定的单页 `duration_seconds` 保持原值。任务给定总时长时，将剩余时长分配给未指定的源页，预算不符时记录差异。
- 契约可用 JSON Schema 结构、字段列表或字段映射表达。脚本对已知字段写入实际结果。任务专有的结构字段可通过 `plan.contract_fields` 补充，运行记录、文件和证据以实测值为准。门禁检查必填字段、类型、嵌套属性、数组上下限、枚举、组合和本地引用。封闭的顶层 Schema 使用 `adaptation_report.json` 保留额外运行记录。未知断言或缺少字段会产生可定位的错误。

## OOXML 和验收

- 从目标包复制设计部件与其关系闭包，按目标页面尺寸重新排版。每页建立 `slide → slideLayout → slideMaster → theme`，同锚点文本通过原生占位符继承坐标。母版、版式、主题及关联资源与目标模板逐字节比对。
- 文本按 EMU 容器、字形宽度、内边距和行距估算，先用模板字号阶梯，再分栏或续页。常规标题、封面标题、正文、表格字号下限分别为 20、24、15、11 pt。检查同版式标题、页脚和页码锚点以及重叠、越界和替换字符。
- 图像居中装入容器，比例取宽和高缩放倍数的较小值。图片保留完整画幅，区分像素与矢量尺寸。表格写入 `a:tbl`。迁移可处理常见内嵌 DrawingML 图表并保留图表数据关系。结果记录逐页证据、来源指纹和差异。
- 使用 `shutil.which` 探测 LibreOffice 和 Poppler。存在可用命令时导出真实 PDF 和 PNG，并检查页数、标题锚点、尺寸及可用的字体与位图记录。缺工具时记录 `unavailable` 或 `partial`。本地字体通过 `fc-list` 探查，保留目标主题对字体替换的控制。
- `result.json` 包含实际产物、内容和版本记录。重点查看 `slide_records`、`layout_mapping_records`、`layout_fallback_records`、`page_deviation_records`、`render_report`、`static_report`。

## 边界

适用于 Transitional OOXML 学术演示。扫描 PDF 需要上游读取或 OCR。专有嵌入对象、外链媒体、动画、复杂 SmartArt 和自定义字体度量可能需要人工处理，对可识别的丢失记录不确定性。静态 EMU 容量为保守估算。实渲染还需目检复杂矢量、字形回退、裁切和动画效果。

## 动态示例

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -S examples/run_examples.py
```

四个 **Illustrative Example** 场景均在 `/tmp/p02_example_test/` 现场生成。涵盖论文和模板、含原生表格与图表的五页迁移、缺失资源退化和四个门禁哨兵。`summary.json` 与 `commands.jsonl` 可复查实测。

