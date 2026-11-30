---
name: literature-structured-notes
description: >-
  阅读科研论文，按原文章节生成带承接关系的摘要、标准化可比论文卡片及可检索知识点。
  区分作者承认的限制、读者发现和未验证假设，并用页码、段落、图表或原生字段锚点回链。
  适用于综述准备、精读与文献对照。逐句翻译、引文排版、联网查新和无材料写作使用对应工作流。
---

# 文献总结与结构化笔记

## Harbor 入口

1. 从磁盘读取 `/input/task.md` 和 `/input/case.json`。核对实际材料、`case_id`、原始 `output_contract`、交付语言和范围。以原文、图表和任务约束为准。挂载路径与展示名冲突时采用实际路径。笔记文字用任务指定语言，缺省时沿用请求语言。
2. 在 `/app/work` 中准备索引，先保存 `/app/output/result.json` 检查点。支持独立的 `--input` 模式，参数与演示见 [最小示例](examples/minimal_example.md)。

   ```sh
   mkdir -p /app/work /app/output
   cd /app/work
   PYTHONDONTWRITEBYTECODE=1 python3 /skills/weekly-skill/scripts/extract_structure.py \
     --case-json /input/case.json --task-md /input/task.md \
     --work-dir /app/work --out-dir /app/output
   ```

3. 读取 [字段与锚点](references/schema.md)。先看 `section_skeleton.json` 的 `sources`、`scope`、`sections` 和 `issues`，再按节读取 `paragraphs`。从原文或渲染页核对数值、分母、版面可疑处和最强实验。写 `/app/work/notes.json`。长文可按章填写同一份草稿并阶段组装，阶段状态写 `partial`。
4. 组装并修复核验报告中的问题。根据实际任务将额外契约字段填入 `contract_fields`。内容齐备且核对原文后设为 `success`。

   ```sh
   PYTHONDONTWRITEBYTECODE=1 python3 /skills/weekly-skill/scripts/build_and_verify_notes.py \
     --work-dir /app/work --out-dir /app/output --case-json /input/case.json \
     --notes-json /app/work/notes.json
   ```

5. **最后一次写入 `result.json` 后**执行纯核验。退出码 0 方可定稿。修订草稿后重新组装并再验。最终报告指出仍需核实的内容和接管位置。Harbor 预算为 64 次模型请求、900 秒，每次响应 16,384 tokens。

   ```sh
   PYTHONDONTWRITEBYTECODE=1 python3 /skills/weekly-skill/scripts/build_and_verify_notes.py \
     --verify-only --work-dir /app/work --out-dir /app/output --case-json /input/case.json
   ```

## 精读与成稿

- 按原文顺序覆盖摘要及各主要节和分节。每节说明它做了什么、关键发现或限定、如何承接前文或引出后文。若题目明确限于特定章节，在确认骨架后以 `--section SOURCE:SECTION` 重跑，并把任务中完整且逐字匹配的限定子句传给 `--scope-quote`，例如「只总结 Results 节」。有全文覆盖要求或范围不明确时保留全篇范围。核对 PDF 的标题诊断，缺节会影响覆盖率。
- 卡片对齐每篇论文的具体输入、失败现象和影响。把旧方法的机制缺口、沿用组件及新增机制落在具体操作上。选择最能回答研究问题的实验，写出数据、评价单位、比较基线、指标、预算、分母、结果和成立条件。复述证据类型及负结果。理论文献可记录关键论证，实验字段按原文如实标示不适用及原因。
- 限制分为 `author_acknowledged`、`reader_observed` 和 `unverified_hypothesis`，各条带原文定位。用 `open_verification_questions` 写明要复查的材料、变量或实验。空类保留空数组。对推断给出推导依据，对未报告或互相冲突的内容记录核查路径。
- 一个知识点对应一个能检索的概念、变量、方法、发现或条件。用规范词、原文别名和缩写，并说明适用口径。合并同口径重复项并保留全部证据。同术语的定义或数据有差异时回到原文确认条件、计量单位、版本和分母，保存真实冲突。
- 关键事实、推断和待核查项分别用 `observed_fact`、`inference`、`unverified_or_missing`。优先引用支持主张的最小充分片段。PDF 页码为物理页，保留原纸面页码作补充。全文外的预印本、附录或补充材料只在实际挂载并查阅后作为证据。

## 异常与状态

`success` 表示范围内的证据、笔记及契约齐备。 `partial` 保留已经核对的部分，指出缺节、错序、未解析位置或缺失附件。 `unverifiable` 表示虽有文件但材料损坏、画面不清或证据不足以核查。 `refused` 用于缺少可读材料、受控访问或输入不允许处理的情况。

遇到扫描页、加密 PDF、双栏错序、欠清晰的图表与公式、超长文或非中文材料，按 [解析与接管](references/troubleshooting.md) 处理。门禁可验证结构和定位，内容与原文的语义对应需要阅读核实。
