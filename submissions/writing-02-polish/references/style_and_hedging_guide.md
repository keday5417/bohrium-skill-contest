# 体裁、术语与证据核对

## 全文装订之前

- 区分稿件正文、参考文献和同行素材。给原句保留来源位置和编辑范围。正文中的事实以原稿或指定事实底稿为依据。
- 在期刊稿的讨论中，把实验观察写在解释之前。方法部分的时态按目标期刊与作者现有惯例处理。
- 学位论文全篇检查术语、符号、单位和章节交接。涉及形式模型时，保留变量域、量词和条件。
- 基金申请用计划动词表达拟开展工作。用原资料表述已有成果。
- 审稿回复逐项回答评论，引用实际改文，并核对已执行的动作和位置。
- 英文摘要优先具体动词和清晰主语。摘要和正文分别定义缩写时，遵循目标出版物的要求。

## 限定语与语法

| 原句上的信号 | 回读问题 |
| --- | --- |
| `may`、`could`、`suggests`、`可能` | 改后是否仍表达同一证据强度？ |
| `associated with`、`correlated`、`相关` | 是否仍是相关关系？是否移除了限制因果推断的研究条件？ |
| `only`、`at least`、`approximately`、`仅`、`未见` | 谁受限定？比较方向、数值精度和量词范围是否相同？ |
| 名词串或中英直译 | 能否用清楚的主语和动作呈现，把从句移到对应条件附近？ |
| 公式、引文、图表号 | 对应的变量、引文键、子图编号和主张是否仍然相配？ |

示例（ILLUSTRATIVE EXAMPLE）。`The samples were subjected to an evaluation of stability` 可改为
`We evaluated sample stability`，前提是研究者确为施事且体裁允许第一人称。
`The proxy may be associated with yield` 可改为 `The proxy may correlate with yield` 的前提是
材料描述的关联确为相关性。对观察性关联的最小编辑通常保留 `associated with`。

## 术语表与契约接口

`--glossary` 读取术语数组或带 `terms` 的对象。每行字段 `canonical` 为首选形式，`aliases`
为同一概念需要排查的表达，`abbreviation` 为可选缩写。按任务范围提供术语表，对不可互换的概念
分别列项。脚本定位剩余别名及已知缩写的使用，句义和学科例外由编辑者核对。

索引保留文件来源指纹，使用文稿行号、真实 PDF 页或 JSON 路径作为回查位置。`.json` 材料支持
字符串、含 `text`/`content`/`body`/`abstract` 等键的对象，以及 `sections`/`chapters` 下的
章节正文。其余键保留原值。完整候选模式下，PDF 提取文本之间保留 Unix 换页符。
对于稿件以外的附件，按任务读原文件。

契约支持字段映射、字段名或描述符列表、常见 schema 包装、`properties`、`required`、`type`、
`items`、`minItems` 和 `allOf`。未支持的约束在检查时报告，交付前按实际任务人工核对。
自动值包括 `polished_text`（主稿正文）、`polished_manuscript_path`、`revision_log_path`、
`polish_audit_path`、`sentence_revisions`（详细记录）、`terminology_table`（术语数组）。
不同含义或类型的字段使用实际契约值覆盖自动值；运行时身份、证据和修改记录由脚本填充。

脚本按常见书写形式识别数值及单位、引用和图表标记。领域缩写、自定义宏、跨句指向和 OCR 字符
需对照原稿。LaTeX 配对检查用于定位基础语法错误，完整编译按任务所需环境验证。
全文词频和缩写统计供审校参考。完整文本对齐使用句子匹配，句级 JSON 可精确给出句子拆分和合并的对应关系。
