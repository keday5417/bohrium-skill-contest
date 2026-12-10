# F02 生物机制与通路图

版本 1.0.0，赛题 `challenge-83d4f050`。核心使用 Python 3.9+ 标准库。在提交目录运行以下示例命令。测试产物写入 `/tmp/`。Harbor 默认从 `/input/` 读取，工作目录为 `/app/work`，交付目录为 `/app/output`。

```sh
export PYTHONDONTWRITEBYTECODE=1
python3 -S scripts/f02.py run --case /tmp/my-case/case.json --out /tmp/my-figure
python3 -S scripts/f02.py verify --case /tmp/my-case/case.json --out /tmp/my-figure
python3 -S examples/run_examples.py
```

## 输入合同

`case.json` 需要非空字符串 `case_id`。提供原有 `output_contract`、标题、材料清单和通路实体关系。与案例同目录的 `task.md` 会被实际读取。清单可列本地相对路径，或使用含 `path`、`source_id`、`version`、`citation`、`publication_type` 的对象。可用 `--task`、重复 `--material`、重复 `--csv` 指定额外文件。指向源材料的路径应与写入目录分开。

| 集合 | 主要字段 |
|---|---|
| `compartments` | `compartment_id`、`label`、可选 `kind`。支持 `extracellular`、`plasma_membrane`、`cytoplasm`、`mitochondria`、`endoplasmic_reticulum`、`nucleus`。 |
| `entities` | `entity_id`、`label`、`kind`、`compartment_id`、`species`、`official_symbol`、`aliases`。类型包括 `gene`、`protein`、`complex`、`metabolite`、`small_molecule` 和 `cell_type`。跨质膜受体设 `transmembrane: true`，复合物可用 `members` 引用成员 ID。 |
| `edges` | `edge_id`、`source`、`target`、`kind`。关系取 `activation`、`inhibition`、`modification`、`binding`、`transport` 或 `uncertain`。修饰带 `modification`，反馈可带 `feedback: true`。方向未知时设 `direction: "unknown"`。 |
| `evidence` | 实体、边、区室可以内联 `evidence` 或引用 `evidence_id`。材料以 `source_id` 加 `locator` 绑定。JSON 使用 `#/...` 指针，文本用 `line:N`，SVG 可用 `#element-id`。可选 `quote` 用来检验源文本匹配。 `status` 可取 `observed_fact`、`inference`、`unverified_or_missing`。推断需 `reasoning`。 |

结构化原材料中的记录可以直接锚定原 JSON。若原始材料是叙述性论文或图像，先由调用方读取原始证据，再通过 `--model` 传入通路 JSON，明确源 ID 和定位。PDF 会被指纹化。调用方实际复核 PDF 原页后，可在证据中提供 `reviewed_original: true`、`page:N` 及 `quote` 或 `paraphrase`。这种证据标记为 `reviewed_by_caller`，页内容的机械核查限制仍记入不确定性。只有文字、JSON 或可定位 SVG 等本地可读材料支持自动核对相关锚点。命名字段保存输入给出的符号、别名和可选 `naming_authority`，缺少物种或官方符号时列入不确定性。

纯文本可用以下受控记录。末尾可选字段可以省去。

```text
entity | entity_id | kind | label | compartment_id | species | official_symbol | aliases separated by ; | transmembrane | member IDs separated by ;
edge | edge_id | source | kind | target | modification | direction | feedback | confidence
```

显式关系短句或符号包括 `A activates B`、`A phosphorylates B`、`A --| B` 和 `A o--o B`。受控 `edge | ...` 行使用 `inhibition`，以免与字段分隔符混用。复杂语句先整理为逐条带源记录，保留歧义和冲突。

表达表使用 `entity_id,log2FC,p_val`，边置信度表使用 `edge_id,confidence`。表达表也可用精确符号，并给出 `species` 或 `kind` 帮助消歧。色带把 −2 和 +2 以外值裁剪到端点颜色。 `p_val < 0.05` 用加粗边框与星号，`confidence` 从 0 到 1 映射至线宽 1.4 到 3.6。无数值对象保留基础样式。CSV 缺失值和列冲突会保留诊断，单位、统计显著性与实验条件由输入说明。

## 分步调用

```sh
python3 -S scripts/f02.py inspect --case /tmp/my-case/case.json --work /tmp/f02-work
python3 -S scripts/f02.py extract --inspection /tmp/f02-work/inspection.json --work /tmp/f02-work
python3 -S scripts/f02.py plan --work /tmp/f02-work
python3 -S scripts/f02.py render --work /tmp/f02-work --out /tmp/my-figure
python3 -S scripts/f02.py export --out /tmp/my-figure
python3 -S scripts/f02.py verify --case /tmp/my-case/case.json --out /tmp/my-figure
```

如需传入已复核字段，`run`、`edit`、`export` 接受 `--fields /tmp/fields.json`。脚本校验实际契约声明的必填、类型、嵌套数组最小项和文件。契约指定的 SVG、draw.io、PDF、PNG 文件名可由已有导出件产生。图稿完整、预览能力可用且无待核实事项时状态为 `success`。有科学歧义或预览降级时状态为 `partial`，根据实际产物和字段仍可通过独立门禁。字段缺失或图面门禁不通过时退出 `1`。

## 局部编辑

把待改字段写在 `operations` 中。修改边的方向或语义时，传入新 `source_id`、`locator`，推断需要 `reasoning`。缺少可核对依据的边修订会降格为无方向虚线。使用 `--csv` 时，以行键更新有效数值，保留其他数据及之前的证据。

```json
{
  "reason": "Increase label clarity and show the sourced inhibition",
  "operations": [
    {"entity_id": "protein_b", "label": "Regulator B"},
    {"edge_id": "e1", "reverse": true, "kind": "inhibition", "feedback": true,
     "source_id": "paper1", "locator": "line:23", "evidence_status": "observed_fact"}
  ]
}
```

```sh
python3 -S scripts/f02.py edit --spec /tmp/my-figure/spec.json --svg /tmp/my-figure/pathway.svg \
  --patch /tmp/patch.json --csv /tmp/updated-expression.csv --out /tmp/edited-figure
python3 -S scripts/f02.py verify --out /tmp/edited-figure
```

保护原始 SVG 字节范围和固定坐标。与旧 spec 相匹配的图层、节点及边可局部留存，独立的手工 SVG 内容保留在原位置。新文件中的 `edit_diff.json` 记录原稿及输出哈希、保留或更新的 SVG ID、几何与字段变更。Draw.io 从更新后的同一 spec 生成。经第三方任意变形或缺少配对 spec 的 SVG、压缩 draw.io 和专有绘图工程需要先在原编辑器或经人工定位做适配。

## 输出与预览

- `spec.json` 保存可复用的布局和逐元素来源。 `pathway.svg` 的区室、边、实体和图例具有稳定分层，文字保持可编辑。 `pathway.drawio` 的每条连接均有 `source`、`target`。
- `pathway.pdf` 是原生矢量页面，按 SVG 的 96 CSS px/in 换算。PDF 使用标准字体，字体内嵌和少数字形替代情况由报告记录。
- `preview.png` 默认 120 DPI。可选 `pdftoppm` 和 `rsvg-convert` 提供真实栅格，`pdfinfo` 与 `pdftotext` 增强尺寸和文本检查。预览缺失时保留向量 PDF、可编辑源及降级说明。 `render_report.json` 保存实测渲染器、文件尺寸及检查结果。
- `result.json` 返回证据、数据行映射、工件指纹、不确定性和修改记录。运行 `verify` 检查源工件几何、端点、图例、导出和契约后再交付。

`examples/run_examples.py` 动态生成 **Illustrative Example**，包含正常通路、局部修改、诚实降级和逐项负向门禁。通路示例引用原始生物文献，CSV 仅用于验证图形编码。脚本把所有示例输入与产物保存至 `/tmp/f02_example_test/`。
