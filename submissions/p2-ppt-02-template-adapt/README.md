# p02-3.0 学术 PPT 模板与格式适配

对应赛题 `ppt-710fbc72`。PPTX 读写、主线抽取、整册迁移、静态验证与预览兜底使用 Python 3.9+ 标准库。可编辑成稿与预览在运行时生成。

## 运行

在 Harbor 的 `/app/work` 调用，读取 `/input/case.json`、`/input/task.md` 及实际附件，写入 `/app/output`。

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S /skills/weekly-skill/scripts/p02.py run
```

本地从本目录运行。以下路径是 **Illustrative Example**，使用时指向实际输入。

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S scripts/p02.py run \
  --input-dir /tmp/my-p02/input --work-dir /tmp/my-p02/work --output-dir /tmp/my-p02/output
```

| 参数 | 用途 |
| --- | --- |
| `--case`、`--task` | 单独指定任务文件，附件相对于 `case.json` 所在目录 |
| `--template`、`--starting` | 显式选择输入树内的 PPTX/POTX 模板和起始演示 |
| `--plan` | 经核对的页级 JSON，也可通过 `case.json` 的 `plan` 或 `slide_plan` 提供 |
| `--work-dir`、`--output-dir` | 工作报告、渲染临时目录及产物位置 |

分步可运行 `inspect → locate → map-template → adapt → render → verify`。各阶段沿用相同的路径参数。
`inspect` 写出附件 SHA-256、文本定位与目标版式。`map-template` 预览全册版式映射。`adapt` 先保存阶段性 PPTX 与结果。
最终 `verify` 校验保存后的实际文件和契约。通过的完整结果或有明确限制的部分结果可返回 `0`，发现门禁错误时返回 `1`。

### 检索证据

`python3 -S scripts/p02.py locate --input-dir /tmp/my-p02/input --query "Figure 2" --source paper --limit 6`（Illustrative Example）。
必填 `--query`，可选 `--source` 指定来源 ID，`--limit` 默认 8。仅向标准输出写入含 `case_id`、`query`、`hit_count`、`hits` 的 JSON。
按精确、忽略大小写、规范化排序。每条含 `source_id`、`path`、`locator`、`excerpt`。核读上下文后将片段和位置一起填回计划。
引文先折叠空白，再在声明的页、段或行范围内做 NFKC 规范化，去软连字符、合并英文断词并统一弯引号与长破折号。错页或数值不符会记录 `evidence_unverified`。

## 输入和页级计划

`case.json` 包含 `case_id`、附件、`constraints` 和实际 `output_contract`。常用键为 `target_template`、`starting_pptx` 和 `sources`。来源可声明 `source_id`、`publication_type`、`version`、`doi`。常用约束为 `slide_count`、`min_slides`、`max_slides`、`language`、`audience` 和 `duration_minutes`。

- 只有论文和模板时，`run` 可从原始材料形成问题、方法、结果、消融或局限和结论页，保留实际数字、单位、证据位置与独立备注。自动计划引用可回查的原文句子和能够对上的图表附件，识别不足会写明原因。
- 材料模式可用经人工或 Agent 核对的 `slides` 和 `evidence_map` 明确每页的主张、要点、讲稿、图片及表格。用 `Figure 2`、`Table 1` 等实际编号连接正文、图注与证据。SVG 可附同纵横比的 PNG 或 JPEG。
- 迁移模式读取并保留全部源页。用 `source_index` 从 1 开始追加版式、证据、`duration_seconds` 或 `extra_notes`。原备注优先。明确的目标总时长按页型分配给未设用时的页。
- 单页拥挤时先调整字号、折行、分栏和图组。页数允许时可续页，有精确页数时记录无法留在画面的文本与图件。可取回的长文本进入对应页备注。
- `output_contract` 支持字段列表、字段映射和 JSON Schema。已知别名依据实际产物生成，可保留任务特有的 `plan.contract_fields`。核查必填项、类型、数组或对象下限、嵌套字段、组合和本地引用。封闭契约另存 `adaptation_report.json`。

计划可用 `id/source/location/quote` 代替证据标准字段，也可给出整数 `page`、`source_locator` 或 `text`。`verified` 等同于 `observed_fact`，`derived` 按推断核查，未知状态降为待核。
缺失证据 ID 按顺序生成，完全重复的同 ID 条目复用，冲突条目追加 `-2` 等后缀。原 ID 仍指向首条，引用后续条目时请明确填写新 ID。
页 ID 清洗并消除重名，时长接受正整数、整数值浮点数和 `"45"`、`"45s"`、`"45 sec"`。迁移附注可用 `notes` 或 `speaker_notes` 追加。

两种可复制的最小计划和三态证据规则见 [SKILL.md](SKILL.md)。

## 目标模板与真实导出

| 核对项 | 对应记录 |
| --- | --- |
| 每页的版式、母版、主题、占位符和目标画布 | `template_report`、`layout_mapping_records`、`static_report` |
| 标题折行、字号、分栏、多图与源页迁移 | `layout_fallback_records`、`page_deviation_records` |
| 原图比例、表格单元格、图表及嵌入数据 | `figure_records`、成品 PPTX |
| 页级来源、笔记、用时与未决事实 | `evidence_map`、`page_evidence_map`、`speaker_notes`、`uncertainty` |
| 实际预览后端、检查项、目标/导出字体和产物指纹 | `render_report`、`font_report`、`artifacts` |

从目标包保留设计关系闭包，逐页绑定真实版式，保留主题色、字体和页脚等模板设置，清除起始稿旧设计部件。
原生表格使用 `a:tbl`。内嵌图表和工作簿可继续编辑。普通标题、封面标题、正文、表格下限分别为 20、24、15、11 pt。
实际版心和字号阶梯远比按字符数压缩更可靠。门禁读回原生 XML 核验文字容量、边界、重叠、页脚和页码。

优先将实际 PPTX 交给隔离 HOME 和 profile 的 LibreOffice。不可用或导出失败时，通过标准库读取 OOXML 并绘制 PDF。
有 Poppler 时从 PDF 输出 144 dpi PNG 并检查文本和页面。缺少 `pdftoppm` 时标准库绘制逐页 PNG。
`render_report.backend` 示例为 `stdlib_pptx_pdf+poppler` 与 `stdlib_pptx_pdf+stdlib_png`。
字体探测、替换和兼容性限制可复查。三类文件真实且校验齐全、来源与证据完整时，结果可为 `success`。

## 适用边界

输入 PDF 优先用 `pdftotext -layout -enc UTF-8`。缺失、失败或空输出时，纯标准库按页面树读取普通对象、FlateDecode 内容流、常用文本操作符和简单 ToUnicode 映射。扫描页、加密文件、压缩对象流和复杂字形需另行核查，无可用文本时记录 `source_text_unavailable`。
标准库预览覆盖常见Transitional OOXML 文本、表格、基础 DrawingML 图表与内嵌图像。复杂动画、SmartArt、专有对象、外链媒体及部分复杂图层仍需原生软件核查。模板字体和实测本机字体分别记录。
同时缺少原文、图件或目标版式时保存可用成稿和实际预览，并记录 `partial` 的原因。

## Illustrative Example

```sh
PYTHONDONTWRITEBYTECODE=1 python3 examples/run_examples.py
PYTHONDONTWRITEBYTECODE=1 python3 -S examples/run_examples.py
```

两种 Python 模式各在 `/tmp/p02v3_example_test/` 下生成独立目录。七组本地自测场景覆盖材料定稿、跨尺寸五页迁移、无计划自动稿、清空 PATH 的标准库预览及缺资源退化、五个篡改哨兵，以及空 PATH 多页 PDF 检索与引文正反例、计划别名与迁移备注。用 `summary.json`、`commands.jsonl` 和各目录的 `verify_report.json` 复查实际产物和退出码。
