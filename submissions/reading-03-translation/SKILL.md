---
name: literature-translation-aligner
description: >-
  为科研文献提供中英互译、术语表抽取与全篇锁定、长文分段续译和段落级双语对照，
  核验数字、单位、公式、引用、图表编号及否定限定。科研文献翻译任务触发此技能。
  非文献纯问答、纯润色、无原文的摘要生成属于其他任务。
---

# 文献翻译与段落对照

## Harbor 工作流

1. 读取 `/input/task.md` 与 `/input/case.json`，核对挂载材料、`case_id`、`output_contract`、原文和目标语，以及所需章节、段落、题注、表头或参考文献。用实际材料确定语言和领域。若任务只要求一段范围，用 `--pages`、`--section` 或首次提取后确认的 `--unit-id` 重跑准备。节名用提取后的完整名称，标题可用 `@title`。
2. 运行准备脚本。按任务补 `--source-lang` 和 `--target-lang`，例如中译英用 `--source-lang zh --target-lang en`。安装位置为 `/skills/weekly-skill`。

   ```sh
   python3 /skills/weekly-skill/scripts/prepare_translation.py \
     --case-json /input/case.json --task-md /input/task.md \
     --work-dir /app/work --out-dir /app/output
   ```

   脚本先写 `/app/output/result.json` 检查点，再生成 `translation_units.json`、`glossary_draft.json` 和 `protected_tokens.json`。以 `source_id` 回查原文件、字节数和 SHA-256。显式路径失效时核实挂载位置。检查提取缺口、页码和段落顺序。Harbor 上限为 64 次模型请求、900 秒，每次响应最多 16384 tokens。按实际范围及时保存已完成的交付。

3. 在 `/app/work/glossary.json` 锁定本任务的核心术语。结合题目指定译名、候选词上下文和缩写首现定义，填写 `target_term`，统一全称与缩写规则。按原单元顺序分批翻译，使用前后相邻段落辨认指代、跨页续句和术语的不同义项。逐段保留句意和逻辑，核对否定的作用域、限定范围、因果、让步和指代。逐字保留可核验的公式、DOI、URL、引用标记，保持有效位数、量纲和图表编号。每段记录具体译法依据和待查位置。已确认的专名、公式等按字段词典保留。每批保存单独的 JSON，按批次顺序累计组装。修订时替换原批次中的记录，保持同一 ID 仅出现一次。

4. 组装并查看 `translation_audit.json`。处理漏段、术语漂移、受保护标记、定位错误及未复核的否定限定。遇到 `SENTENCE_REVIEW`，逐句核对多项数值各自的组别、单位和分母，同一年份不同作者的引文各自支撑的论断，以及多处否定各自的对象和作用域。词面计数相同也要回查这些对应关系。影响所需范围的扫描、图片公式或表格缺口可写入译文单元的 `uncertainty`。未抽取成单元的材料缺口写入 `/app/work/source_notes.json`，以便组装时保留原文定位和接管说明。按案例契约补充有原文依据的专用字段，可保存到 `/app/work/contract_values.json` 后重新组装。

   ```sh
   python3 /skills/weekly-skill/scripts/assemble_and_verify.py \
     --work-dir /app/work --out-dir /app/output --case-json /input/case.json \
     --translated-json /app/work/batch-01.json
   ```

   多批时重复 `--translated-json`。每个已完成的批次都可更新 `result.json`、双语对照 Markdown/JSON、锁定术语表和审计报告。结果中的译文记录须写明 `unit_id`，并使用已审计的原样译文和 PDF 定位。修复替换字符、PUA/CID 乱码、围栏以及表格或内部链接问题后重新组装。最后一次修改并保存 `/app/output/result.json` **之后**运行下列只读门禁。退出码 0 时交付 `success`。预算耗尽或仍有缺口时交付已有产物与诚实状态。

   ```sh
   python3 /skills/weekly-skill/scripts/assemble_and_verify.py \
     --verify-only --out-dir /app/output --case-json /input/case.json
   ```

## 状态和接管

- `success` 表示范围内的对照、定位和受支持的契约校验通过。否定与限定的匹配是词面提示，语义仍需按原句复核。
- `partial` 保留已译内容，指出缺失单元、范围截断、契约缺项或仍待人工处理的段落、表格和图像。
- `unverifiable` 表示材料存在但可用原文无法恢复，例如密文、损坏文件或无可用文字层且 OCR 失败。
- `refused` 表示任务、案例标识或全部声明的材料缺失等输入前提未满足。

遇到跨栏断句、扫描模糊、图片表格与公式、参考文献断裂或语言混杂时参见 [异常处理](references/troubleshooting.md)。编写批次、术语表和案例字段前查阅 [字段词典](references/schema.md)。[最小示例](examples/minimal_example.md) 包含 Standalone 与 Harbor 调用。

运行需要 Python 3.9+。文本可直接处理。PDF 按 PyMuPDF（`fitz`）、`pdfplumber`、Poppler `pdftotext -bbox-layout`、`pypdf` 的顺序探测可用后端。扫描回退使用 Poppler `pdftoppm` 和 Tesseract。依赖选择与本地故障诊断见异常处理。
