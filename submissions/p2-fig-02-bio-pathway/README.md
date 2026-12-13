# F02 生物机制与通路图

版本 2.0.0，赛题 `challenge-83d4f050`。核心使用 Python 3.9+ 标准库。在提交目录运行以下示例命令。测试产物写入 `/tmp/`。Harbor 默认从 `/input/` 读取，工作目录为 `/app/work`，交付目录为 `/app/output`。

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

结构化原材料中的记录可以直接锚定原 JSON。若原始材料是叙述性论文或图像，先由调用方读取原始证据，再通过 `--model` 传入通路 JSON，明确源 ID 和定位。推荐 `"mode": "replace"` 或 `--model-only`。原始模型、工作说明和原 PDF 都会保留指纹。审阅模型优先于自动抽取，替换时无合法图就报错。不要用模型自引或用裸数值代替源表。每条审阅边都要提供原始引文。已明确记载的无方向关联可给 `kind: "uncertain"`、`direction: "unknown"` 和 `documented_association: true`，须有可核对引文。缺方向、相反调控、无证据的猜测均保留待核实状态。

`inspect` 输出 inspection.json。PDF 调用可选的 `pdftotext -layout -enc UTF-8`，保存 pages 及按页顺序拼接的 text。`locate` 输出至多 100 个匹配，全文行号 line、页码 page 和页内行 page_line 从 1 起。证据用原 PDF 的 source_id 搭配 page:N 或全文 line:N-M 和 quote。核验只在指定窗口内做精确子串或 NFKC 加折叠空白匹配。扫描件或无提取工具时，亲自复核后可声明 `reviewed_original: true`、page:N 和 quote 或 paraphrase，结果标记 reviewed_by_caller 并说明限制。可读页上的错误引文不能用此声明覆盖。

命名字段保存输入给出的符号、别名和可选 `naming_authority`，缺少物种或官方符号时列入不确定性。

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
python3 -S scripts/f02.py locate --inspection /tmp/f02-work/inspection.json --query "SMAD"
# 分步处理原始结构化材料，如需模型则在 inspect 时加 --model FILE
python3 -S scripts/f02.py extract --inspection /tmp/f02-work/inspection.json --work /tmp/f02-work
python3 -S scripts/f02.py plan --work /tmp/f02-work
python3 -S scripts/f02.py render --work /tmp/f02-work --out /tmp/my-figure
python3 -S scripts/f02.py export --out /tmp/my-figure
python3 -S scripts/f02.py verify --case /tmp/my-case/case.json --out /tmp/my-figure
```

全文献建模可从 [SKILL.md](SKILL.md) 的模板 A 开始，替换为本次实际声明，运行以下命令。

```sh
python3 -S scripts/f02.py run --case /tmp/my-case/case.json --model /tmp/model.json --model-only --out /tmp/my-figure
python3 -S scripts/f02.py verify --case /tmp/my-case/case.json --out /tmp/my-figure
```

如需传入已复核字段，`run`、`edit`、`export` 接受 `--fields /tmp/fields.json`。脚本校验实际契约声明的必填、类型、嵌套数组最小项和文件。契约指定的 SVG、draw.io、PDF、PNG 文件名可由已有导出件产生。图稿完整、预览能力可用且无待核实事项时状态为 `success`。有科学歧义或预览降级时状态为 `partial`，根据实际产物和字段仍可通过独立门禁。字段缺失或图面门禁不通过时退出 `1`。

## 局部编辑

把待改字段写在 `operations` 中。修改边的方向或语义时，传入新 `source_id`、`locator`、`quote`，推断需要 `reasoning`。缺少可核对依据的边修订会降格为无方向虚线。使用 `--csv` 时，以行键更新有效数值，保留其他数据及之前的证据。

```json
{
  "reason": "Increase label clarity and show the sourced inhibition",
  "operations": [
    {"entity_id": "protein_b", "label": "Regulator B"},
    {"edge_id": "e1", "reverse": true, "kind": "inhibition", "feedback": true,
     "source_id": "paper1", "locator": "line:23", "quote": "B inhibits A", "evidence_status": "observed_fact"}
  ]
}
```

```sh
python3 -S scripts/f02.py edit --spec /tmp/my-figure/spec.json --svg /tmp/my-figure/pathway.svg \
  --patch /tmp/patch.json --csv /tmp/updated-expression.csv --out /tmp/edited-figure
python3 -S scripts/f02.py verify --out /tmp/edited-figure
```

模型编辑使用配对 spec 与 SVG，保留原框、原区室和未改组字节。每个操作用 op 和以下字段。操作按数组顺序执行，最后统一联接更新表，包括新 ID。改动需保留原件和请求文件供 verify 重放。

| op | 字段与效果 |
|---|---|
| rename_entity / update_entity | entity_id 加 label 或 aliases、state、attributes 等，改物种、符号、成员须补来源 |
| add_entity | 新 entity_id、kind、label、compartment_id、species、official_symbol 和证据。空位避开保留节点、连线和标注，放不下会拒绝 |
| remove_entity | entity_id，先删关联边并更新成员引用 |
| add_edge / update_edge | edge_id，加 source、target、kind、modification、feedback、label 或 reverse。语义改动提供证据 |
| remove_edge | edge_id |
| rename_compartment | compartment_id 与 label，明确改名时允许更新标题，区室几何仍锁定 |

### 独立 SVG

```sh
python3 -S scripts/f02.py patch-svg --case /tmp/my-case/case.json --svg /tmp/my-case/starter.svg --patch /tmp/patch.json --out /tmp/edited-svg
python3 -S scripts/f02.py verify --case /tmp/my-case/case.json --out /tmp/edited-svg
```

参见 SKILL.md 模板 B 的 svg_edits。用唯一 id 选中 UTF-8 SVG 元素。replace_text 给叶节点 text，set_attr 给 attr 和 value，recolor 给 fill 或 stroke，remove_element 删除整个子树。按字节位置拼接补丁，保留注释、未改元素和原始声明。edit 不传 --spec 时自动采用此路径。本地未指定 case 且无 Harbor 输入时采用底图文件名主干作为标识。外部补丁不重建通路语义或 draw.io，不能满足要求这两项的工单。
两类编辑均保存 edit_base.svg 和 edit_diff.json。模型编辑另存 edit_base.json。独立验收重新应用补丁，比对结果和 SHA-256。基线文件、输入材料、模型、更新表与编辑请求必须保持可读且内容一致。

## 输出与预览

- `spec.json` 保存可复用的布局和逐元素来源。 `pathway.svg` 的区室、边、实体和图例具有稳定分层，文字保持可编辑。 `pathway.drawio` 的每条连接均有 `source`、`target`。
- `pathway.pdf` 是原生矢量页面，按 SVG 的 96 CSS px/in 换算。PDF 使用标准字体，字体内嵌和少数字形替代情况由报告记录。
- `preview.png` 默认 120 DPI。可选 `pdftoppm` 和 `rsvg-convert` 提供真实栅格，`pdfinfo` 与 `pdftotext` 增强尺寸和文本检查。没有外部渲染器或执行失败时，stdlib_svg_png 从实际 SVG 扫描转换，生成带 CRC 的 24 位 RGB PNG。可选检查器缺失仅记 unavailable。支持 36–300 DPI，每边最多 10000 px，总量上限 4800 万像素，超过时需降低 DPI 后复验。 `render_report.json` 保存实测渲染器、文件尺寸及检查结果。
- `result.json` 返回证据、数据行映射、工件指纹、不确定性和修改记录。运行 `verify` 检查源工件几何、端点、图例、导出和契约后再交付。

`examples/run_examples.py` 动态生成 **Illustrative Example**，包含正常通路、局部修改、诚实降级和逐项负向门禁。TGF-beta 示例使用带文献标识的转述笔记，模板示例纯属模拟，CSV 仅用于验证图形编码。脚本把所有示例输入与产物保存至 `/tmp/f02v2_example_test/`。

## 支持范围与维护

脚本随目录独立运行，无网络安装步骤。光栅化器沿用同仓 F01 的扫描线、TrueType 轮廓与字形后备算法，适配 F02 的实际 SVG 绘图指令。自动尝试本机 Arial、Liberation Sans、DejaVu Sans，未附带字体文件。无相应字体时使用内置拉丁笔画，缺字显示占位并报告。PDF 使用标准字体和 Unicode 映射，汉字依赖阅读器的 STSong-Light 支持。复杂整形需人工复核。

外部图的保源操作与渲染能力分开。支持常见几何、路径、变换、基础样式和本地 marker。普通 DOCTYPE 可保留，拒绝自定义实体、活动脚本及外链。复杂 CSS、滤镜、渐变、嵌套文本定位和裁剪等可能近似或省略，检查渲染报告与底图。压缩 draw.io 和专有工程不作为编辑输入。符号大小写仅作常见规则提示，须结合原始命名资料确认特例。

更改视觉编码时同步更新 layout.py、drawing.py 和门禁示例。运行普通 Python 和 python3 -S 两次示例，检查输出含 18 个拒绝测试。示例有 Poppler 时实测 PDF 定位，无工具时验证人工复核限制。
