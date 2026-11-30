---
name: nanopublication-extractor
description: "从科研论文、结构化材料或给定文献段落拆解可独立验证的原子断言，把最小充分原文证据对齐到页码、段落、句子或 JSON Pointer，绑定来源指纹与出版元数据，映射受控关系词并校验 JSON 和 RDF/TriG Nanopublication。适用于需要逐条回到来源的科研阅读、断言抽取与证据核查。普通摘要、全文翻译、缺乏可访问依据的开放问答使用相应阅读或检索流程。"
---

# Nanopublication

## Harbor 运行

1. 读取 `/input/task.md` 与 `/input/case.json`。核对 `case_id`、实际挂载材料、指定问题和证据范围，以及 `output_contract` 的全部字段。材料正文和输入文件给出事实依据。遇到标签错配，记录具体差异并跟随正文。资源清单可用时查看 `/input` 中的平台挂载和赛题指定的 `environment/resources.yaml`，工具能力以本次探测为准。
2. 先运行以下命令，尽早保留 `/app/output/result.json` 的部分完成检查点。读取 `/app/work/source_index.json` 的 `sources`、`sections` 和 `issues`，依任务范围筛选 `paragraphs`，用句子及必要上下文作锚点。索引可按 section、物理页、关键词或原生 JSON Pointer 过滤，长稿分批读取。缺失材料、无法定位和图表数值待人工复查时，记录对应问题和接管位置。

   ```sh
   python3 /skills/weekly-skill/scripts/prepare_nanopub.py \
     --case-json /input/case.json --task-md /input/task.md \
     --work-dir /app/work --out-dir /app/output
   ```

3. 在 `/app/work/draft.json` 创建断言草稿，接口见[字段和结构](references/schema.md)。处理顺序为任务目标、原子拆分、最小证据、方向与归属、去重与冲突。64 次模型请求、900 秒内优先处理核心断言，先保存可核查的部分工作，再补齐覆盖和契约字段。每次可在同一目录重建完整产物。
4. 组装 JSON、TriG、Markdown 审阅报告、审计和结果文件。遇到门禁错误，修复草稿、扩展产物或原始材料定位，再运行组装。科学上证据不足时用 `partial` 或 `unverifiable` 明确未覆盖范围和原因。

   ```sh
   python3 /skills/weekly-skill/scripts/build_and_verify_nanopub.py \
     --draft-json /app/work/draft.json --work-dir /app/work --out-dir /app/output
   ```

5. **最后一次写入或修改 `result.json` 之后**运行下面的只读门禁，退出 0 才能交付 `success`。若手动添加契约字段或调整内容，把变更写入草稿并重新组装，以便各格式一致。契约未通过时保留诚实的阶段性结果和审计。

   ```sh
   python3 /skills/weekly-skill/scripts/build_and_verify_nanopub.py \
     --verify-only --work-dir /app/work --out-dir /app/output
   ```

## 断言与证据取舍

- 每条断言使用一个能独立判断真假的主张。分别写每个结果、变量、对照和方向，保留时间、样本、实验条件、分母、单位、否定、模态与作者声明的范围。统计相关性用相关关系，因果关系需要原文及方法支持。
- 对照[受控词表](references/relation_vocabulary.json)选择主语、关系、宾语和各自角色。确无合适谓词时用 `custom_relation`，明确名字、两端角色和采用依据。
- 先选能支撑主张且保留限定词的连续原文，优先句子锚。代词、比较分母、图表表头和条件跨位置时，添加另一个短证据片段。将作者直接报告标为 `direct_evidence`，计算或归纳标为 `indirect_inference` 并写出推理。区分 `author_claim` 和 `cited_prior_work`，后者保留见于原始材料的引文标记。证据应保留原始语言。
- 逐条复核主体、关系方向、限定条件和证据是否足够支撑主张。中文含“并提高”“同时”“从而”等连接词时，检查是否需要拆成独立断言。只引用“45”之类的数值时，从同一段、题注或表头补上指标、对象、单位和条件的锚点。审计的 `semantic_review` 列出可机械识别的可疑条目，人工核查仍覆盖每条断言。
- 给出可复核的置信度依据。把多处证据并入等价断言，区分条件不同的结果。确有冲突时保留双方原文并在 `conflicts` 写清因何相冲突。图像中无法读出的刻度、可能错位的表格、出版身份缺失等情况写入 `uncertainty`。
- 要求机械校验粒度、关系、逐字引文、锚点与物理页、来源指纹、重复与冲突、TriG 语法与四图、Markdown 及输出契约。断言蕴含、范围覆盖、视觉证据和科学推理仍由阅读步骤逐条复核。

本地使用 `--input` 替代 Harbor 的 `--case-json` 与 `--task-md`，将工作和输出目录指向临时路径。参见[可运行示例](examples/minimal_example.md)和[工具及异常处理](references/troubleshooting.md)。
