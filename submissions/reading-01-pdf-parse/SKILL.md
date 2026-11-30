---
name: literature-pdf-parser
description: >-
  解析实际科研 PDF，供全文结构化、问答取证与原文核验。恢复多栏阅读顺序，提取复杂表格与跨页续表、章节、图表题注、脚注、参考文献，按需用 OCR 处理扫描页并保留公式符号与字形风险。输出 PDF 物理页码、印刷页码及区块坐标。适用于已提供 PDF 的任务。纯文献检索、无源 PDF 的内容问答、可编辑办公文件制作或科学推导应使用对应流程。
---

# 科研 PDF 解析与证据核验

## Harbor 执行

1. 阅读磁盘上的 `/input/task.md` 和 `/input/case.json`。确认题目要交付的主结果、`case_id`、原始 `output_contract` 和每份实际 PDF。类别标签仅用于导航。材料内容以文件为准。
2. 在 `/app/work` 执行环境探测和确定性解析。平台将本 Skill 安装到 `/skills/weekly-skill`。脚本先保存初步结果，再覆盖为解析完成的产物。解析器默认预留时间供 Agent 审核，平台总预算为 64 次请求、900 秒、每次响应 16384 tokens。

   ```bash
   mkdir -p /app/work /app/output
   cd /app/work
   export PYTHONDONTWRITEBYTECODE=1
   python3 /skills/weekly-skill/scripts/probe_env.py
   python3 /skills/weekly-skill/scripts/parse_pdf.py \
     --case-json /input/case.json --task-md /input/task.md \
     --work-dir /app/work --out-dir /app/output
   ```

3. 先读取 `/app/output/result.json` 与 `quality_report.json` 的 `handoff_points`、`pages[].flags` 和契约缺口。按任务所需核查相关页、区块、表格单元格和公式。用 `parsed_document.json` 的 `reading_order` 查正文，`element_order` 查含图表与公式的页内顺序。长文件可用脚本按 `source_id`、`page` 或 `block_id` 筛选，避免把全文放进上下文。
4. 对低置信度 OCR、表头合并与续表、图片表和公式符号做定点核查。用已探测到的渲染器在 `/app/work` 生成待查页图像。示例命令中的 PDF 路径和页码取自锚点。

   ```bash
   pdftoppm -f "$page" -l "$page" -r 220 -png -singlefile "$pdf_path" "/app/work/review-page-$page"
   ```

   按实际任务补全 `/app/output/result.json` 的答案、结构或证据。每条重要结论关联定位，优先携带原句、表格行列或公式号。对材料未报告、材料冲突、图像读不清、缺材料分别说明。修正已提取字段时保留来源，更新 `uncertainty` 和 `change_records`，写明修正内容与依据。把用户所需的可编辑产物一起保存到 `/app/output`。无需因解析 PDF 而生成办公文件预览。

5. 对照 `task.md` 和 `output_contract` 定稿，确认必填字段有内容、集合满足最小条数，再写入最终 `status`。仍有缺项或契约告警时保留相应的不确定性和接管点。最后一次保存 `result.json` 后运行校验作为交付门禁。查看 `verification_report.json`，修正发现的问题并在再次保存后重跑，直至最终文件通过。科学内容由原文核查。

   ```bash
   python3 /skills/weekly-skill/scripts/verify_parse.py \
     --out-dir /app/output --case-json /input/case.json
   ```

## 异常与接管

- `success` 表示当前阶段的结构结果可用。Harbor 的最终状态还需对照任务和契约。契约允许为空的元素可用空数组，任务明确询问该类型时记录是否已从原文核查。
- `partial` 表示有可用证据且仍有缺项或无法复核的部分。保留提取成功的页和单元；从 `handoff_points` 定位剩余工作。
- `unverifiable` 表示有输入但无法得到可用证据，例如损坏结构、所有页面均不可读、所需工具缺失或预算耗尽。保留原始错误和可定位的页。
- `refused` 表示输入前提未满足，例如材料缺失、空文件、PDF 路径歧义或要求密码。优先取得明确授权的可读副本。
- 扫描页或高乱码页会尝试逐页 OCR。语言由材料内容决定，必要时指定 `--ocr-lang eng+chi_sim`。图片型表格先保留题注和定位，人工读出后再填写单元格及证据。保留 CID、私用区和替换字符的原始迹象，公式实例以可查的字形及坐标为准。

阅读 [字段和来源字典](references/schema.md) 了解扩展契约与输出结构，阅读 [疑难页处理](references/troubleshooting.md) 了解引擎差异、依赖和接管办法。[最小示例](examples/minimal_example.md) 包含本机和 Harbor 调用。
