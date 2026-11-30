---
name: academic-citation-manager
description: 管理论文正文、题注、脚注和附录的论断级引文，按首次出现顺序重排并同步正文与文末，去重或转换 BibTeX、RIS、CNKI、CSL-JSON，按 GB/T 7714—2015、APA 7 或 IEEE 整理文献，核验出版身份和论断匹配。用于有稿件、文献记录或明确来源的学术引文任务。纯语言润色、无来源的事实写作和通用排版由对应工作流处理。
---

# 参考文献与引用管理

用实际稿件和来源完成引文编辑。将文献身份、显示编号、论断证据分别追踪，使插引和重排可复核。
脚本依赖 Python 3.9+ 标准库，离线完成解析、归并、格式化和结构校验。Agent 负责读原文、判定支持度和定位插引。
需要规则、证据输入格式或契约示例时，读 [规范与接口](references/citation_styles.md)。
独立运行的示例见 [最小调用示例](examples/minimal_example.md)。

## 1. 核对输入并保存阶段结果

- Harbor 从 `/skills/weekly-skill` 加载本 Skill。读 `/input/case.json` 和 `/input/task.md`，列出实际材料并打开稿件、库及证据文件。
- 保留原始 `case_id`、`output_contract`、文体、目标格式、保留书目规则和所有指定动作。领域标签只作导航，以实际材料为准。
- 路径以 `case.json` 所在目录为基准。发现多个稿件或无法识别的库时，通过 `--manuscript` 和可重复的 `--bib` 指定文件。
- 依据实际要求确定 `gbt7714`、`apa` 或 `ieee`。题面同时提到多种规范时，显式指定稿件所用规范，另生成要求的转换文件。
- 在 `/app/work` 放稿件工作副本、原始编号映射、文献索引、证据核对表和自定义字段。预算紧时先保存有边界的阶段结果。
- 逐项核对 `output_contract` 声明及 `minItems`。未取得的证据保持待核状态；部分结果要定位缺口。

```sh
python3 /skills/weekly-skill/scripts/sync_and_verify_citations.py \
  --case-json /input/case.json --task-md /input/task.md --checkpoint
```

## 2. 建索引并确定文献身份

先运行库解析和去重。示例路径要替换为实际输入，`--bib` 可重复指定。

```sh
python3 /skills/weekly-skill/scripts/bib_manager.py --dedup \
  --bib /input/library.bib --bib /input/export.ris --work-dir /app/work
```

- 查看 `dedup_report.json`，用 `library_index.json` 查候选条目、正式版和预印本标识、别名、来源行及 SHA-256。
- 同 DOI 及同一条目冲突要查出版者或注册机构记录。题名、年份、作者或页码与 DOI 对不上时，回查原始导出和出版页面。
- 中英文间优先用相同 DOI 或明确的双语题名和作者对照。题名意思相近、同名作者、同一年或同一会议系列不足以单独归并。
- 预印本及其正式版证据一致且任务允许时，用正式版作规范条目，并保留两个版本身份。涉及版本特有内容时加 `--keep-versions`，引用实际版本。
- 核对期刊、会议、预印本、学位论文、图书、工程文档的实际类型。保留 DOI、文章号与页码的区别；缺项用 `missing_fields`。
- 限定补齐范围。可从可核实的同版来源补齐缺项；保留字段来源、证据位置和更改理由。无法核实的年份、卷期、页码及 DOI 留空。
- 已有数字标记优先用文末条目的明确键、DOI 或唯一题名映射。旧编号另有依据时，在工作区用 `--number-map` 提供映射。
- 仅当题目或库快照确认记录次序就是旧编号，才直接使用脚本的输入次序回退。材料有歧义时逐条补映射或留下待核项。

## 3. 逐句插引并核验来源

1. 通读全部正文、章节、题注、真实脚注和附录。标出外部事实、归属、比较、方法来源、数值与图表衍生论断。
2. 给每个论断找最小充分的原文段、规则、页、图或表。优先使用实际材料和原始来源；记下版本、条件、比较对象、数据范围、结论方向及限定词。
3. 区分题名相关、摘要表述和原文确证。综述转述与原研究实证、模型示例与外部测量分别核对。常数、单位、年份、引用版本跟随原文。
4. 把标记放在真正受支持的句子或分句后。并列论断分别挂证据，一句多引时让每条文献的支持范围明确。保留引文页码或节号。
5. 保持脚注、题注和附录位置。已有上标保留其载体，例如 Markdown 的 `<sup>[2]</sup>`，已有 LaTeX `\cite` 组合保留命令和定位参数。
6. 在工作稿中插入稳定键。Markdown 用 `[@ref_id]` 或 `[@ref1; @ref2]`，LaTeX 用原有引用命令和键。实际编辑记录原稿和工作稿。
7. 对不足的证据标 `unverified_or_missing`。可直接回溯的表述用 `observed_fact`，由多条证据推导的结论用 `inference` 并写明推导依据。
8. 同步一次后，按最终行号、列和规范键填写 `review.json`。句中有多条引文时独立填写每个论断与来源的匹配记录。
9. 作者、题名、出版类型、年、卷期、页码/文章号和 DOI 与出版者、注册机构或馆藏原始记录对照。保存核对定位。
10. 脚本只检查字符串、来源身份和证据定位。确认 DOI 解析目标对应同一篇文献，并实际阅读能支持论断的内容。

## 4. 联动重排和交付

下例假定编辑稿及审阅 JSON 已保存。按实际材料增加 `--bib`、`--number-map`、`--source` 等选项。

```sh
python3 /skills/weekly-skill/scripts/sync_and_verify_citations.py \
  --case-json /input/case.json --task-md /input/task.md \
  --original-manuscript /input/draft.md --manuscript /app/work/draft.md \
  --review-json /app/work/review.json --style gbt7714
```

- `/app/output/revised_manuscript.<ext>` 保持可编辑，顺序编码按正文、题注、脚注和附录在源稿里的首次出现排列。
- `references_formatted.md` 是可读文献表，`references_clean.bib` 是清理后的确定性 BibTeX。完整规范映射见 [规范与接口](references/citation_styles.md)。
- `citation_audit.json` 记录旧新引用位置、归并来源、未报告字段、逐句证据、编辑差异、异常及产物指纹。
- `result.json` 保留原始标识、完整契约、阶段状态、来源、不确定性、改动摘要与产物定位；大型库与去重日志留在 `/app/work`。
- 因目标契约需要自定义字段时，按实际证据写入 `/app/work/result-fields.json`，使用 `--result-fields` 再运行。若字段要求主产物正文或对象，按契约给值。
- LaTeX 保留可编辑 `.tex` 及相关库。根据 `task.md` 和现有模板检查编译后的编号、交叉引用、上标和布局。
- Office、幻灯片和图表产物按 Harbor 附上真实渲染预览。仅有文本抽取时说明原格式处理范围；保留原文件，核对引用字段和排版。
- 契约不确定、材料不足、局部失败等问题应分别有具体定位。处理损坏文件或不可用工具后，用已获得的证据继续完成其余动作。

## 5. 定稿核查

- 先逐句回读稿件和审计中的支持证据，再检查参考文献身份、文末双向对应、少量歧义条目以及版式。
- 默认清除原书目里的未引用行。明确要求保留阅读书目时用 `--keep-uncited`，审计继续提示未引用条目。
- 同步命令能修复有明确身份映射的移位或缺号。独立检查使用空输出目录的 `--verify-only`，它会报告首现跳号、重复或找不到来源的旧稿位置。
- 检查 `warnings[]` 中的缺字段、DOI 申报和待复核论断。缺页码或 DOI 由材料决定，不能以伪值消除提示。
- 硬校验退出 `1`，警告可退出 `0`；读取、产物完整性或运行失败退出 `2`。结构通过与来源确认分别检查。
- 在**最后保存 `/app/output/result.json` 后**运行下列最终门禁。按原始 `output_contract` 核对必填字段和状态，重新读取实际产物。
- 手稿或文献表在门禁后有改动时重新同步。最终回复简明列出产物、完成状态、证据定位及尚待确认事项。

```sh
python3 /skills/weekly-skill/scripts/sync_and_verify_citations.py --verify-only \
  --case-json /input/case.json --task-md /input/task.md --output-dir /app/output
```

## 6. 材料边界

- Case 内联了文献记录时，将实际记录复制为工作区的 `.json` 库并保存出处，使用 `--bib` 显式传入。
- 只有手稿旧书目时，先把可定位条目整理为带原始引用号的库。保留条目原文和未识别字段，避免用题名推测 DOI。
- 多个文件构成一篇 LaTeX 稿时，核对 `\input`/`\include` 展开顺序并保留文件位置映射，以实际编译产物复核。
- 若输出需要特定模板或上标宏，确认可编辑稿和预览使用同一组文献身份及序号。

可用 `--format bibtex` 单独转换完整库，或用 `--format apa` 导出排好序的可读表。
指定 `--out` 可在工作区保存对照版本。正式产物只带任务要求的文件和证据。

同一材料的新一轮修改应从确定过身份的稿件和库开始。更新映射、证据行号及产物后，再执行最后一次门禁。
