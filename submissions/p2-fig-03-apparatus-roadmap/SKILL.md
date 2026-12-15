---
name: apparatus-and-technical-route-diagram
description: 从科研原件生成实验装置、编号流程与分阶段技术路线图，局部修订已有 SVG，核查接口、流向、证据、可编辑源与矢量 PDF 和 PNG 预览。
---

# F03 v4.0.0 · 实验装置图与技术路线图

适用工单 `apparatus_and_technical_route`。按案例决定图数、语言、尺寸、编辑范围和目标文件名。
使用 Python 3.9+ 标准库。不要安装依赖。所有命令在同一 shell 执行，或将变量换成绝对路径。

问“设备怎么接、样品往哪走”选 apparatus，逐端口核流向、参数和单位。
问“分几年、每阶段交付什么”选 technical_route，逐阶段核年份、里程碑和依赖。编号工序用 process_flow。
原图指定局部修改时，直接看第 3 阶段的 patch-svg。复合工单可用 diagrams 分图交付。

| Harbor 四阶段建议 | 请求上限 | 时间上限 | 保存点 |
| --- | ---: | ---: | --- |
| 1 读工单与原件 | 12 | 170 s | 来源、页行、原图 ID |
| 2 建立规格 | 20 | 280 s | work/spec.json |
| 3 渲染、目检与保源修订 | 25 | 360 s | 先存第一版，再存快照与差异 |
| 4 最终门禁 | 7 | 90 s | result.json 与验证结果 |

Harbor 共 64 req / 900s / 16,384 tokens 每次响应（含推理）。尽早保存可复核部分，保留最后一步时间。
输入只读。中间件放 /app/work，最终交付放 /app/output。禁止把示例或旧案例结果用作正式答案。

## 1. 盘点并定位材料

```sh
export PYTHONDONTWRITEBYTECODE=1
F=/skills/weekly-skill/scripts/f03.py
mkdir -p /app/work /app/output
cat /input/case.json /input/task.md
python3 -S "$F" inspect > /app/work/inventory.json
python3 -S "$F" locate --query "wavelength pressure temperature material"
python3 -S "$F" locate --query "阶段 里程碑 2028"
# 仅在原图和补丁已核对后执行
# python3 -S "$F" patch-svg --source-svg /input/starter.svg --patch /app/work/patch.json
```

把示例查询换成原文关键词、部件编号或图号。先列出 case_id、output_contract 的必填项、数组下限和工件路径。
inspect 给出 source_id、路径、版本、SHA-256、readable 和盘点问题。不要凭文件名或领域标签猜内容。
locate 按命中不同词的数量降序，完整短语加分。按 page、line_start、line_end 回看上下文，页行从 1 起。
将命中的 source_id、locator、excerpt 复制到 evidence，补 element_id 和 status。PDF 例为 page 2 line 7-8。
引文只在指定来源和页行内做 NFKC、空白、软连字符及断行断词处理。错页或改数值会记录 quote_mismatch。
仅用 Pointer 或单元格定位时，另行核读原件。要自动核验引文请给页行。核验通过仍须检查语义和单位。
PDF 用可选 pdftotext -layout -enc UTF-8 分页，页号按文件顺序。多栏、图注、公式、上下标要对照原页。
缺工具或抽取失败时自动尝试标准库 FlateDecode、Tj/TJ 与 ActualText。复杂字体、扫描页和图片须回看原件。
.xlsx 读取首张工作表的共享字符串、内联文本与缓存值，不执行公式。定位按实际行，另记工作表名和列。
文本命中不能证明接口方向。无法读取、图文冲突或缺少必需文件时保留待核对记录。
表格核对表头、行列、单位和脚注。JSON 用 Pointer。纯文本按行，非分页文件记第 1 页。
starter_svg 要查看图层、id、文字、箭头定义及 viewBox。仅需改原图时先读第 3 阶段的修订说明，保存原稿。
简单且明确的结构化清单可直接 run，再执行第 3 阶段检查。复杂材料由 Agent 完成逐项取证。

## 2. 将核对结论写入 /app/work/spec.json

- 可用 modules / components 表示 nodes，flows / connections 表示 edges，annotations / callouts 表示有目标的 insets。
- phases 或独立阶段列表 milestones 可表示 stages。阶段内的 milestones 仍为里程碑节点。
- 按材料逐个清点部件名称、数量、重复实例和参数单位。每个实例分配稳定唯一 ID。
- 逐边记录上游、出口、下游、入口与流道。严禁凭空补齐管路、端口、参数、分支或终止条件。
- 物料 material 为深蓝实线，能量 energy 为橙红虚线，控制 control_signal 为紫灰点划线。图例共用同一映射。
- 试剂 reagent、细胞 cells 归物料，光学 optical、电流 current 归能量，读出 readout、反馈 feedback 归控制。
- 原名留在 channel_label，优先展示自填 label。未知名称按图型回退，在 spec.json 的 normalization_notes 逐条复核。
- 不允许反向箭头。连接未决就删线，在 uncertainty 写清两端、原因和待查位置。禁止用回流标记掩盖倒序。
- 节点、边、阶段、放大框分别写 source_id 与 locator，或嵌入 evidence 对象。也可用顶层 evidence 数组。
- 以 element_id 对齐证据，跨图 ID 唯一。observed_fact 为实录，inference 补推导依据，未决记 unverified_or_missing。
- reviewed_sources 仅列已实际检查的来源。未引用辅助图仍可在盘点中查到。核实工单指定的每个文件。
- 缺参数列 required_parameters 并说明缺口。审阅声明不能消除缺文件、参数、冲突和无证据图元。

### 模板 A · 按工单任选一个单图 spec.json（Illustrative Example）

三个独立示例都可直接运行。示例 spec 指向合成输入自身。正式使用须替换为 inspect 实际 ID 和原件页行、表格坐标或 Pointer。
删除示例标记，重写全部实体、数量、数值和连接。需要多图时用 diagrams 数组装入各图，文件顺序与数组一致。

**装置图**。端口可写 A.out。按实际仪器选择 microscope、laser、microfluidic、detector 等图标。
```json
{
  "illustrative_example":true,"diagram_kind":"apparatus","diagram_id":"optics","title":"Illustrative Example - Optical bench",
  "nodes":[
    {"id":"L","kind":"laser","width":245,"label":"Laser","ports":{"out":"out"},"parameters":{"Wavelength":{"value":488,"unit":"nm"}},"source_id":"spec","locator":"/nodes/0"},
    {"id":"D","kind":"detector","x":440,"y":112,"label":"Detector","ports":{"in":"in"},"source_id":"spec","locator":"/nodes/1"}
  ],
  "edges":[{"id":"E","source":"L.out","target":"D.in","channel":"optical","source_id":"spec","locator":"/edges/0"}],
  "insets":[{"id":"Z","target":"D","label":"Detector inlet","source_id":"spec","locator":"/insets/0"}]
}
```

**流程图**。省略 step_order 时按出现顺序。body_order 独立抄录正文，分支可用 S2a/S2b 或 2.1/2.2。
分流、合流、循环条件和终止点应有原件支持。回流用 recycle 标识。
```json
{
  "illustrative_example":true,"diagram_kind":"process_flow","title":"Illustrative Example - Parallel review",
  "steps":[
    {"id":"S1","label":"Load","source_id":"spec","locator":"/steps/0"},
    {"id":"S2a","label":"Read A","source_id":"spec","locator":"/steps/1"},
    {"id":"S2b","label":"Read B","source_id":"spec","locator":"/steps/2"},
    {"id":"S3","label":"Compare","source_id":"spec","locator":"/steps/3"}
  ],
  "body_order":["S1","S2a","S2b","S3"],
  "edges":[
    {"source":"S1","target":"S2a","source_id":"spec","locator":"/edges/0"},
    {"source":"S1","target":"S2b","source_id":"spec","locator":"/edges/1"},
    {"source":"S2a","target":"S3","source_id":"spec","locator":"/edges/2"},
    {"source":"S2b","target":"S3","source_id":"spec","locator":"/edges/3"},
    {"source":"S3","target":"S1","label":"Mismatch","recycle":true,"source_id":"spec","locator":"/edges/4"}
  ]
}
```

**技术路线**。上阶段输出须能追溯到下一阶段输入。阶段直连从里程碑或末活动出发，指向首活动或里程碑。
只写阶段时自动生成代表该阶段的活动并沿用阶段证据。有多条依赖时按原件分别连接具体活动。
```json
{
  "illustrative_example":true,"diagram_kind":"technical_route","title":"Illustrative Example - Review",
  "stages":[
    {"id":"P1","label":"Record","input":"Image","method":"Index","output":"Log","source_id":"spec","locator":"/stages/0",
     "activities":[{"id":"A","label":"Index image","source_id":"spec","locator":"/stages/0/activities/0"}]},
    {"id":"P2","label":"Review","input":"Log","method":"Cross-check","output":"Report","source_id":"spec","locator":"/stages/1",
     "milestone":{"id":"K","label":"Report ready","source_id":"spec","locator":"/stages/1/milestone"}}
  ],
  "edges":[{"source":"P1","target":"P2","channel":"stage_link","evidence":{"source_id":"spec","locator":"/edges/0","status":"observed_fact"}}]
}
```

## 3. 尽早渲染，逐图检查

以下两条生成命令按输入选择一条。已有外部 SVG 优先用第 3 阶段的 patch-svg 保源局部修改，禁止整图重绘。
```sh
python3 -S "$F" render --spec /app/work/spec.json
# 仅结构化输入可改用
# python3 -S "$F" run
```

用 result_fields 或 --fields /app/work/fields.json 补案例专属字段。不要覆盖实测状态、证据或指纹。
读取 result.json 的 diagrams，打开每张 preview.png、diagram.svg、diagram.pdf 和对应 render_report.json。
检查部件数、标签、重复实例、箭头尖端、回路、图例、阶段顺序、缩放框及导出后字体。
核对画布宽高、分辨率、颜色和裁边。默认 120 dpi，可指定 --dpi 300。第二张起按 -2、-3 编号。
缺可选外部检查时看 checks 和 tool_availability。stdlib-svg 共享矢量场景。字形替代、复杂整形及降采样需复核。
若只得到部分交付，先读 uncertainty，再补取证或调整规格。勿靠删记录强改状态。

### 保源修订

### 模板 B · patch.json（Illustrative Example）

模型读 operations，独立底图读 svg_edits。示例外部元素 ID 对应 examples/run_examples.py 构造的底图。
```json
{
  "diagram_id":"optics",
  "operations":[
    {"op":"set_label","target":"D","label":"Camera"},
    {"op":"set_parameter","target":"L","name":"Wavelength","value":{"value":532,"unit":"nm"}},
    {"op":"update_inset","target":"Z","note":"Camera inlet"}
  ],
  "svg_edits":[
    {"op":"replace_text","target":"caption","text":"Water flow"},
    {"op":"set_attr","target":"frame","attr":"rx","value":5},
    {"op":"recolor","target":"pipe","stroke":"#18476f"},
    {"op":"remove_element","target":"obsolete"}
  ]
}
```

将模板按工单改写后存为 /app/work/patch.json。以下命令按来源二选一。
```sh
python3 -S "$F" edit --base /app/output --patch /app/work/patch.json
# 外部原图用实际路径
# python3 -S "$F" patch-svg --source-svg /input/starter.svg --patch /app/work/patch.json
```

模型另支持 set_parameters、add_node、remove_node、reverse_edge、update_edge、add_edge、remove_edge、update_stage。
新增用 node 或 edge 对象。更新字段放 changes。移除节点同时显式处理关联边，禁止留下悬空端口。
reverse_edge 交换端口，方向不合法时须依据原件修订。更改阶段的 input、method、output 需同步核对依赖。
保留节点锁定原框。检查长标签溢出、自动分配空位、未选中组字节和 revisions 下两份快照。
外图按唯一 id 选取，文字选叶元素。无对应模型时 edit --source-svg 自动切换。不要重绘整图代替局部补丁。
遇到不支持的滤镜、图像、复杂路径或布局，报告未能保真导出的内容。修订后重复第 3 阶段目检。

## 4. 最后一次保存后必跑 verify

```sh
python3 -S "$F" verify --case /input/case.json --out /app/output
```

核对 result.json 保留 case_id、原 output_contract、sources、evidence、status、uncertainty 和 change_records。
模型交付另含 spec.json 和 diagram.drawio。外部补丁提供原 SVG 快照、修订版、ID 差异和 SHA-256。
退出 1 时根据错误修复并重新导出，再跑 verify。不得手改清单掩盖图件变化。
最终必须跑到 verify 退出码 0，且这只代表机械检查通过。材料缺失、无法判断和运行失败分别说明。partial 须附具体限制。
最终答复指向实际文件和未决项。不要声称未做过的目检、软件验证或平台评测。
