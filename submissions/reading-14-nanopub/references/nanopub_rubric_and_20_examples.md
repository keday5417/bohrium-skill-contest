# 原子断言核查规则与 20 条可复用示例

以下全部为 **ILLUSTRATIVE EXAMPLES**。原文是合成教学文段，缺少真实 DOI、作者、年份和正式出版身份。使用时依据实际材料重新核查并绑定独立来源。示例各自保留可复制的原文片段与拆解依据。

## 五项核查

| 核查项 | 通过条件 | 不确定时采取的动作 |
| --- | --- | --- |
| 独立证伪 | 改变一个观察或判断就能推翻该主张。主体与范围明确 | 将独立谓词拆开，保留所有共享条件。条件一同限定同一个结论时保留组合 |
| 证据充分 | 引文或最小必要引文集合保留谓词、对象、口径、量值与限定 | 查相关方法、上下文或表注。缺项时缩小断言，记录待核查位置 |
| 语义守恒 | 原样保留否定、方向、单位、对照、模态、归属和证据类型 | 按原文重审实体与研究设计，推论补计算或推导 |
| 版本可追溯 | 确认实际文件、指纹、出版身份和元数据证据锚 | 无法确认的元数据留空，分别说明当前材料与候选出版物 |
| 可导出复核 | 结构满足案例契约，各格式断言与证据对应，最终只读门禁通过 | 修复最终结果或保留诚实状态，逐条追溯到原材料 |

### 受控关系及角色

| 谓词 | 主体 → 对象 | 选用依据 |
| --- | --- | --- |
| `increases` / `decreases` | 干预或变化因素 → 结局 | 原文支持明确方向。反向表述交换两端后用正向词 |
| `causes` | 原因 → 结果 | 研究设计和证据支持因果措辞。限定试验条件 |
| `correlates_with` / `associated_with` | 测量变量 → 另一变量 | 前者需要报告相关，后者容纳更一般的关联 |
| `outperforms` / `underperforms` | 被评估方法或组别 → 基线 | 在范围中给出指标、比较方向和实验设置 |
| `supports` / `contradicts` | 观察或结果 → 假说 | 记录结论归属、证据强度和适用数据 |
| `measured_as` | 测量量或结局 → 定义或值 | 记录测量操作、统计量类型及单位 |
| `requires` / `applicable_under` | 方法或结果 → 必要条件或适用条件 | 保留“每次”“仅在”等量词与范围 |
| `differs_from` / `compares_with` | 被评估实体 → 比较实体 | 前者需有差异证据。后者描述比较行为 |
| `uses` / `contains` | 分析或集合 → 资源或成员 | 资源的年份、版本和集合范围来自原文 |
| `observed_in` | 观察结果 → 人群、位置、数据或场景 | 记录实际观测发生的条件 |
| `predicts` / `estimates` | 预测器或估计程序 → 目标量 | 标清预测时间、测试设计或估计口径 |
| `enables` / `limits` | 可行条件或限制因素 → 受影响操作或结果 | 保留作用边界，核对影响方向 |
| `leads_to` | 先行过程 → 报告的后果 | 检查有无依据连接过程与后果，纯时间顺序用自定义关系 |
| `custom_relation` | 指明两端及方向或对称性 | 给出名称、角色定义和使用依据 |

### 十类常见失败模式

| 模式 | 审阅时的可见症状 | 处理方式 |
| --- | --- | --- |
| 1. 打包摘要 | 一个记录同时主张速度和精度 | 分开给出各自可推翻的观察，复制共享测试条件 |
| 2. 切掉必要条件 | 把“低温且稳定时”分成各自充分的命题 | 把联合条件绑定在同一判断，单因子效应需独立证据 |
| 3. 主语漂移 | 代表样本的变量被写成干预对象 | 查代词前件、组别、实验设计和受测实体身份 |
| 4. 方向颠倒 | 相比 B 的较低误差被写成 B 较优 | 查比较主语与基线，标方向、指标和阈值 |
| 5. 因果升级 | 把同时出现、相关或作者推测写成已证实机制 | 保留关联或归属，因果需要作者和研究设计依据 |
| 6. 取错数字 | 单独抄表格值，混用分母、单位或比较基期 | 绑定表行、表头、脚注和适用条件，原页复核 |
| 7. 统计否定变形 | “未报告”或“未显著”被写成无效或相等 | 记录检验口径、是否有等效检验与明确缺口 |
| 8. 归属混淆 | 把被引报告当作本论文自己的实验 | 保留实际引用标记，转述和原研究独立绑定 |
| 9. 版本串接 | 预印本的定位与正式版 DOI 绑定 | 从实际字节建立源记录，核实题首页或发布声明 |
| 10. 虚假合并 | 两个不同样本的差异被当作互相矛盾 | 比较全部条件和来源身份，分组或登记可复核冲突 |

## 教学题集

编号 01–20 也可作为盲评题的定位。每条输入一个合成段落，要求输出一条断言、谓词方向、限定与最小证据。基线与 Skill 组使用相同输入内容。若合并为 JSON 文档，以下定位使用 `/paragraphs/N`，N 从零起算。

### 01 材料固化

> In the sealed chamber, heating to 45 °C increased the treated resin’s cure rate.

- 断言为“在密闭腔体中，加热至 45 °C 提高了处理后树脂的固化速率。”
- 定位 `/paragraphs/0`，角色为 Heating to 45 °C → `increases` → Treated resin cure rate，附加范围与口径为 `{"chamber": "sealed"}`。
- 证据归类为 direct_evidence / author_claim。
- 复核点为保留密闭腔体与 45 °C 门槛。用相同条件下的固化速率是否上升反驳该主张。材料未提供未加热基线的数值或增幅，保留缺口。

### 02 重复试验的相反方向

> In the sealed chamber, the second trial found that heating to 45 °C decreased the treated resin’s cure rate.

- 断言为“在密闭腔体内的第二次试验中，加热至 45 °C 降低了处理后树脂的固化速率。”
- 定位 `/paragraphs/1`，角色为 Heating to 45 °C → `decreases` → Treated resin cure rate，附加范围与口径为 `{"chamber":"sealed","trial":"second"}`。
- 证据归类为 direct_evidence / author_claim。
- 复核点为保留第二次试验身份。两次报告方向相反，可登记为在已述范围内的结果差异。先核实配方与程序是否相同，再判定能否重复或构成严格冲突。

### 03 水文学模拟

> Added rainfall increased simulated runoff for the clay basin.

- 断言为“Added rainfall increased simulated runoff for the clay basin.”
- 定位 `/paragraphs/2`，角色为 Added rainfall → `increases` → Simulated runoff，附加范围与口径为 `{"basin": "clay"}`。
- 证据归类为 direct_evidence / author_claim。
- 复核点为核心是模拟输出，限定黏土流域。反例为相同模拟设定下增加降雨却不增加径流。现场外推需要观测证据。

### 04 现场相关性

> Salinity correlated with conductivity in the sampled reservoirs.

- 断言为“Salinity correlated with conductivity in the sampled reservoirs.”
- 定位 `/paragraphs/3`，角色为 Salinity → `correlates_with` → Conductivity，附加范围与口径为 `{"population": "sampled reservoirs"}`。
- 证据归类为 direct_evidence / author_claim。
- 复核点为限制为实测的水库样本。报告方向或强度时需要相关统计量，机制、普适性与干预效果均待实证。

### 05 光学替换试验

> Replacing the optical filter eliminated the attenuation above 710 nm, identifying the filter as its cause.

- 断言为“The optical filter produced the observed attenuation above 710 nm.”
- 定位 `/paragraphs/4`，角色为 Optical filter → `causes` → Observed attenuation，附加范围与口径为 `{"wavelength": "above 710 nm"}`。
- 证据归类为 direct_evidence / author_claim。
- 复核点为以更换过滤片使衰减消失为支持，保留大于 710 nm 的波段和作者的因果归属。检查替换时是否改变了其他光学条件。

### 06 求解器方向

> On the urban grid collection, Solver A beat Solver B on median runtime.

- 断言为“在城市路网集合上，Solver A 的耗时中位数低于 Solver B。”
- 定位 `/paragraphs/5`，角色为 Solver A → `outperforms` → Solver B，附加范围与口径为 `{"dataset": "urban grid collection", "metric": "median runtime"}`。
- 证据归类为 direct_evidence / author_claim。
- 复核点为耗时中位数给出单一比较，保留城市路网集合和 A 对 B。均值、尾延迟与准确率各需额外引文。

### 07 估计器方向

> In the coastal benchmark, radar estimator C had higher median error than estimator D.

- 断言为“Radar estimator C underperformed estimator D on median error.”
- 定位 `/paragraphs/6`，角色为 Radar estimator C → `underperforms` → Estimator D，附加范围与口径为 `{"dataset": "coastal benchmark"}`。
- 证据归类为 direct_evidence / author_claim。
- 复核点为均方、均值和中位数各有定义，证据指向中位误差。误差较高所支持的是 C 在此指标上表现较差。

### 08 支持假说

> The observed isotope pattern supports the mixing hypothesis for the lake sediments.

- 断言为“The observed isotope pattern supports the mixing hypothesis.”
- 定位 `/paragraphs/7`，角色为 Observed isotope pattern → `supports` → Mixing hypothesis，附加范围与口径为 `{"sample": "lake sediments"}`。
- 证据归类为 direct_evidence / author_claim。
- 复核点为陈述限定为湖泊沉积物中的同位素结果，并保留支持力度。可以用不支持混合机制的同一观测解释质疑此判断。

### 09 分析者分歧

> A second analyst reports that the observed isotope pattern contradicts the mixing hypothesis for the lake sediments.

- 断言为“对于湖泊沉积物，第二位分析者认为观测到的同位素模式与混合假说不符。”
- 定位 `/paragraphs/8`，角色为 Observed isotope pattern → `contradicts` → Mixing hypothesis，附加范围与口径为 `{"sample":"lake sediments","analyst":"second"}`。
- 证据归类为 direct_evidence / author_claim。
- 复核点为保留第二位分析者的归属。将与上一条的不同解释绑定各自引文，比较方法和同位素模式，记录证据不足之处。

### 10 可见度定义

> The observers measured visibility as the distance to the farthest visible marker.

- 断言为“Visibility was measured as the distance to the farthest visible marker.”
- 定位 `/paragraphs/9`，角色为 Visibility → `measured_as` → Distance to farthest visible marker，附加范围与口径为 `{}`。
- 证据归类为 direct_evidence / author_claim。
- 复核点为这是一条方法定义，记录最远可见标志物。对照程序若使用光学衰减推算而非观察标志物，则此方法断言应被修订。

### 11 逐次校准

> Camera calibration requires a reference target in each session.

- 断言为“每次会话中的相机校准都需要参考靶。”
- 定位 `/paragraphs/10`，角色为 Camera calibration → `requires` → Reference target，附加范围与口径为 `{"frequency": "each session"}`。
- 证据归类为 direct_evidence / author_claim。
- 复核点为保留必要性和每次会话的范围。若程序另有不需参考靶的同条件许可，应重新界定这里的必要条件。

### 12 稳定流适用范围

> The authors restrict use of the linear model to steady flow.

- 断言为“作者将线性模型的使用范围限制在稳定流。”
- 定位 `/paragraphs/11`，角色为 Linear model → `applicable_under` → Steady flow，附加范围与口径为 `{}`。
- 证据归类为 direct_evidence / author_claim。
- 复核点为保存原文的仅限稳定流，将此条表述为作者限制。非稳态的有效性需要独立分析，适用条件与排除边界均须保留。

### 13 合金组织差异

> The recycled alloy differs from the virgin alloy in grain size after heat treatment.

- 断言为“The recycled alloy differs from the virgin alloy in grain size.”
- 定位 `/paragraphs/12`，角色为 Recycled alloy → `differs_from` → Virgin alloy，附加范围与口径为 `{"stage": "after heat treatment"}`。
- 证据归类为 direct_evidence / author_claim。
- 复核点为热处理后是限定，晶粒尺寸是指标，两个材料是比较实体。大小方向、幅度和处理前差异需另查。

### 14 传感资料来源

> The authors used the municipal sensor archive for the 2024 analysis.

- 断言为“2024 年的分析使用了市政传感器档案。”
- 定位 `/paragraphs/13`，角色为 Analysis → `uses` → Municipal sensor archive，附加范围与口径为 `{"year": 2024}`。
- 证据归类为 direct_evidence / author_claim。
- 复核点为2024 年限定分析，档案创建日期需要独立证据。资料使用也无法单独证明覆盖全部传感器。

### 15 目录内容与版本

> The revised earthquake catalog contains offshore events.

- 断言为“修订版地震目录包含海上事件。”
- 定位 `/paragraphs/14`，角色为 Earthquake catalog → `contains` → Offshore events，附加范围与口径为 `{"edition": "revised"}`。
- 证据归类为 direct_evidence / author_claim。
- 复核点为把修订版的范围和包含关系绑定。核查能否找到海上事件条目。事件计数与目录完整性需要额外证据。

### 16 地理与时间范围

> The field team observed the dust plume in the southern valley during the dry season.

- 断言为“野外团队在旱季于南部谷地观察到尘羽。”
- 定位 `/paragraphs/15`，角色为 Dust plume → `observed_in` → Southern valley，附加范围与口径为 `{"season": "dry"}`。
- 证据归类为 direct_evidence / author_claim。
- 复核点为保留南部谷地和旱季。田野记录可反驳位置或观测时段，季节相关性与持续性保持待查。

### 17 可计算的组内变化

> The score was 31 before training and 36 after training for the same cohort.

- 断言为“The extractor calculated a five-point increase from the authors’ reported scores.”
- 定位 `/paragraphs/16`，角色为 Posttraining score change → `measured_as` → 5 points，附加范围与口径为 `{"comparator": "within-cohort before and after", "interpretation": "observed change"}`。
- 证据归类为 indirect_inference / author_claim。
- 复核点为31 与 36 来源相同队列，36 − 31 = 5 分。原文直接给出两个值，差量是抽取者推论。因果解释需要设计与比较组支持。

### 18 对前人野外研究的转述

> River velocity was associated with suspended sediment load in the earlier field study [7].

- 断言为“Prior work linked river velocity to suspended sediment load.”
- 定位 `/paragraphs/17`，角色为 River velocity → `associated_with` → Suspended sediment load，附加范围与口径为 `{"study": "earlier field study"}`。
- 证据归类为 direct_evidence / cited_prior_work，引文标记 `[7]`。
- 复核点为绑定 [7]。只凭该片段可核实作者转述了一般关联。若获取原研究，独立替换证据并核实其样本。

### 19 带编号的外部仪器评估

> The earlier field evaluation found that haze limits the instrument’s detection range [11].

- 断言为“Prior work reports that haze limits the instrument’s detection range.”
- 定位 `/paragraphs/18`，角色为 Haze → `limits` → Instrument detection range，附加范围与口径为 `{"study": "earlier field evaluation"}`。
- 证据归类为 direct_evidence / cited_prior_work，引文标记 `[11]`。
- 复核点为绑定 [11] 与评价边界。此处只能回到引用转述，无法推出仪器型号、能见度阈值和定量影响。

### 20 时间交叠

> The simulated heatwave overlaps the reported outage interval during the regional event.

- 断言为“The simulated heatwave overlaps the reported outage interval.”
- 定位 `/paragraphs/19`，角色为 Simulated heatwave → `custom_relation` → Reported outage interval，附加范围与口径为 `{"scope": "regional event"}`。
- 证据归类为 direct_evidence / author_claim，扩展名称 `temporally_overlaps`。
- 复核点为用扩展谓词 temporally_overlaps 表示两区间共享时间，并标明其对称性。空间重叠、持续时长与因果关系需额外证据。

## 复用步骤

把选定原文放入实际输入，按解析索引取引文定位。复制例中的拆分、归属或比较方法，依据新资料填写出版来源与哈希。两条结果涉及不同试验或解读者时，分别追踪各自证据。
