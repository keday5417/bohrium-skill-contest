---
name: apparatus-and-technical-route-diagram
description: 从科研原件生成实验装置、编号流程与分阶段技术路线图，局部修订已有 SVG，核查接口、流向、证据、可编辑源与矢量 PDF 和 PNG 预览。
---

# F03 v2.0 · 实验装置图与技术路线图

适用工单 `apparatus_and_technical_route`。按案例决定图数、语言、尺寸、编辑范围和目标文件名。
使用 Python 3.9+ 标准库。不要安装依赖。所有命令在同一 shell 执行，或将变量换成绝对路径。
平台记录模型、版本、时间与对照结果。不要预测分数或虚构人工确认。

| 五步工作流 | 请求上限 | 时间上限 | 保存点 |
| --- | ---: | ---: | --- |
| 1 读工单与原件 | 12 | 170 s | 来源、页行、原图 ID |
| 2 建立规格 | 20 | 280 s | work/spec.json |
| 3 渲染与核对 | 12 | 175 s | 第一版真实交付 |
| 4 保源修订 | 13 | 185 s | 快照与差异 |
| 5 最终门禁 | 7 | 90 s | result.json 与验证结果 |

Harbor 共 64 req / 900s / 16,384 tokens 每次响应（含推理）。尽早保存可复核部分，保留最后一步时间。
输入只读。中间件放 /app/work，最终交付放 /app/output。禁止把示例或旧案例结果用作正式答案。

## 1. 盘点并定位材料

```sh
export PYTHONDONTWRITEBYTECODE=1
F=/skills/weekly-skill/scripts/f03.py
mkdir -p /app/work /app/output
cat /input/case.json /input/task.md
python3 -S "$F" inspect > /app/work/inventory.json
cat /app/work/inventory.json
python3 -S "$F" locate --query "Methods"
```

把 Methods 换成原文关键词、部件编号或图号。先列出 case_id、output_contract 的必填项、数组下限和工件路径。
inspect 给出 source_id、路径、版本、SHA-256、readable 和盘点问题。不要凭文件名或领域标签猜内容。
locate 返回 matches，按 source_id、page、line_start、line_end 和 snippet 回看上下文。页与行均从 1 起。
PDF 用可选 pdftotext -layout -enc UTF-8 分页，页号按文件顺序。多栏、图注、公式、上下标要对照原页。
无工具、扫描页或图片须直接看原件。无法读取时保留待核对记录。文本命中不能证明接口方向。
表格核对表头、行列、单位和脚注。JSON 用 Pointer。纯文本按行，非分页文件记第 1 页。
starter_svg 要查看图层、id、文字、箭头定义及 viewBox。仅需改原图时先读第 4 步，保存原稿。
简单且明确的结构化清单可直接 run，再执行第 3 步检查。复杂材料由 Agent 完成逐项取证。

## 2. 将核对结论写入 /app/work/spec.json

- 按材料逐个清点部件名称、数量、重复实例和参数单位。每个实例分配稳定唯一 ID。
- 逐边记录上游、出口、下游、入口与流道。严禁凭空补齐管路、端口、参数、分支或终止条件。
- 物料 material 为深蓝实线，能量 energy 为橙红虚线，控制 control_signal 为紫灰点划线。图例共用同一映射。
- 工艺 S1…Sn 对照正文 step_order，另存 body_order 便于校验。并行与合流用明确边，回流标 recycle: true。
- 技术路线按阶段列输入、方法、输出，再连活动与里程碑。上阶段输出如何进入下一阶段必须能回查。
- 证据按元素 ID 对齐，跨图用不同 ID。observed_fact 为直接记录，inference 要补推导依据和证据范围。
- 未验证、冲突或缺失用 unverified_or_missing 和 uncertainty 写明元素、原因与待查位置。删去无法确定的线。
- 确已读过的图像可列入 reviewed_sources。有效 evidence 也可解除同一来源的通用盘点提示。
- 只登记真实 source_id。审阅声明不能消除缺文件、缺参数、冲突和无证据的图元。

### 模板 A · spec.json（Illustrative Example）

可原样另存运行。示例的 spec 指向合成规格自身，正式任务替换为 inspect 的 ID 和真实定位，移除示例标记。
单图可只保留对应图对象及其证据。多图数组顺序决定文件后缀。端口可用 A.out 简写。
```json
{
  "illustrative_example": true,
  "case_id": "illustrative-water",
  "reviewed_sources": [],
  "diagrams": [
    {
      "diagram_id": "bench", "diagram_kind": "apparatus", "title": "Illustrative Example - Water bench",
      "components": [
        {"id":"A","label":"Pump","kind":"pump","ports":[{"port_id":"out","direction":"out","side":"right"},{"port_id":"cmd","direction":"in","side":"top"}]},
        {"id":"B","label":"Tank","kind":"collector","parameters":{"Volume":{"value":2,"unit":"L"}},"required_parameters":["Volume"],
         "ports":[{"port_id":"in","direction":"in","side":"left"},{"port_id":"heat","direction":"in","side":"bottom"},{"port_id":"sig","direction":"out","side":"top"}]},
        {"id":"H","label":"Heater","kind":"heater","ports":[{"port_id":"power","direction":"out","side":"top"}]}
      ],
      "edges":[
        {"edge_id":"M","source":"A.out","target":"B.in","channel":"material"},
        {"edge_id":"E","source":"H.power","target":"B.heat","channel":"energy"},
        {"edge_id":"C","source":"B.sig","target":"A.cmd","channel":"control_signal"}
      ],
      "zoom_insets":[{"element_id":"Z","target":"B","label":"Tank ports","note":"Heat inlet below"}]
    },
    {
      "diagram_id":"cycle","diagram_kind":"process_flow","title":"Illustrative Example - Cycle",
      "steps":[{"step_id":"S1","label":"Fill"},{"step_id":"S2","label":"Check level"}],
      "step_order":["S1","S2"],"body_order":["S1","S2"],
      "edges":[
        {"edge_id":"F","source":"S1","target":"S2","channel":"material"},
        {"edge_id":"R","source":"S2","target":"S1","channel":"material","label":"Below mark","recycle":true}
      ]
    },
    {
      "diagram_id":"review","diagram_kind":"technical_route","title":"Illustrative Example - Validation",
      "stages":[
        {"stage_id":"P1","label":"Measure","input":"Bench","method":"Read gauge","output":"Log","activities":[{"id":"N","label":"Record level"}]},
        {"stage_id":"P2","label":"Review","input":"Log","method":"Cross-check","output":"Report","milestone":{"id":"K","label":"Report approved"}}
      ],
      "edges":[{"edge_id":"D","source":"N","target":"K","channel":"control_signal"}]
    }
  ],
  "evidence":[
    {"element_id":"A","source_id":"spec","locator":"/diagrams/0/components/0","status":"observed_fact"},
    {"element_id":"B","source_id":"spec","locator":"/diagrams/0/components/1"},
    {"element_id":"H","source_id":"spec","locator":"/diagrams/0/components/2"},
    {"element_id":"M","source_id":"spec","locator":"/diagrams/0/edges/0"},
    {"element_id":"E","source_id":"spec","locator":"/diagrams/0/edges/1"},
    {"element_id":"C","source_id":"spec","locator":"/diagrams/0/edges/2"},
    {"element_id":"Z","source_id":"spec","locator":"/diagrams/0/zoom_insets/0"},
    {"element_id":"S1","source_id":"spec","locator":"/diagrams/1/steps/0"},
    {"element_id":"S2","source_id":"spec","locator":"/diagrams/1/steps/1"},
    {"element_id":"F","source_id":"spec","locator":"/diagrams/1/edges/0"},
    {"element_id":"R","source_id":"spec","locator":"/diagrams/1/edges/1"},
    {"element_id":"P1","source_id":"spec","locator":"/diagrams/2/stages/0"},
    {"element_id":"P2","source_id":"spec","locator":"/diagrams/2/stages/1"},
    {"element_id":"N","source_id":"spec","locator":"/diagrams/2/stages/0/activities/0"},
    {"element_id":"K","source_id":"spec","locator":"/diagrams/2/stages/1/milestone"},
    {"element_id":"D","source_id":"spec","locator":"/diagrams/2/edges/0"}
  ]
}
```

## 3. 尽早渲染，逐图检查

以下两条生成命令按输入选择一条。外部底图局部修改直接执行第 4 步的 patch-svg。
```sh
python3 -S "$F" render --spec /app/work/spec.json
# 仅结构化输入可改用
# python3 -S "$F" run
cat /app/output/render_report.json
```

用 result_fields 或 --fields /app/work/fields.json 补案例专属字段。不要覆盖实测状态、证据或指纹。
读取 result.json 的 diagrams，打开每张 preview.png、diagram.svg、diagram.pdf 和对应 render_report.json。
检查部件数、标签、重复实例、箭头尖端、回路、图例、阶段顺序、缩放框及导出后字体。
核对画布宽高、分辨率、颜色和裁边。默认 120 dpi，可指定 --dpi 300。第二张起按 -2、-3 编号。
缺可选外部检查时看 checks 和 tool_availability。stdlib-svg 共享矢量场景。字形替代、复杂整形及降采样需复核。
若只得到部分交付，先读 uncertainty，再补取证或调整规格。勿靠删记录强改状态。

## 4. 按需做保源修订

### 模板 B · patch.json（Illustrative Example）

模型读 operations，独立底图读 svg_edits。示例外部元素 ID 对应 examples/run_examples.py 构造的底图。
```json
{
  "diagram_id":"bench",
  "operations":[
    {"op":"set_label","target":"A","label":"Feed pump"},
    {"op":"set_parameter","target":"B","name":"Volume","value":{"value":3,"unit":"L"}},
    {"op":"update_inset","target":"Z","note":"Revised volume"}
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
遇到不支持的滤镜、图像、复杂路径或布局，报告未能保真导出的内容。修订后重复第 3 步目检。

## 5. 最后一次保存后必跑 verify

```sh
python3 -S "$F" verify --case /input/case.json --out /app/output
```

核对 result.json 保留 case_id、原 output_contract、sources、evidence、status、uncertainty 和 change_records。
模型交付另含 spec.json 和 diagram.drawio。外部补丁提供原 SVG 快照、修订版、ID 差异和 SHA-256。
退出 1 时根据错误修复并重新导出，再跑 verify。不得手改清单掩盖图件变化。
退出 0 只代表机械检查通过。材料缺失、无法判断和运行失败分别说明。partial 须附具体限制。
最终答复指向实际文件和未决项。不要声称未做过的目检、软件验证或平台评测。
