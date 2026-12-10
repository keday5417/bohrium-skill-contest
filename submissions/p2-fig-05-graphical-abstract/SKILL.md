---
name: editable-graphical-abstract
description: 从科研材料制作有证据映射的四面板图形摘要，交付可编辑 SVG、draw.io、PDF 和 PNG，支持局部修订与独立校验。
---

# 制作可编辑的科研图形摘要

适用于需要在一页串联研究问题、方法路线、核心结果和结论的科研图稿。研究材料、数据表、图稿及其修订证据都可能作为输入。

## 快速运行

Harbor 加载后在 `/app/work` 中运行，读取 `/input/case.json`、`/input/task.md` 和实际材料，写入 `/app/output/`。

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S /skills/weekly-skill/scripts/f05.py run
```

使用本地文件时给 `run` 传 `--case`、`--task` 和 `--out`。核心流程只依赖 Python 标准库。

## 拆解、制图与修订

1. 用 `inspect` 核对任务、来源文件和输出契约。检查实际材料及其版本，定位可复核的段落、页码和 CSV 数据行。PDF 优先读实际页面。文本提取失败时记录来源缺口，并保留可确认的内容。
2. 用 `extract` 收集四要素，以 `plan` 检视取舍。问题面板交代研究对象和约束，方法面板按证据编码实体及方向，结果面板突出与单位、条件和原值绑定的主结果，结论面板写明有证据支持的结论与适用范围。用短语上图，把参数、背景和限定条件放入 `panel_point_map.json` 对应图注。影响结果解释的条件仍应出现在图面。
3. 自动规划满足任务时可直接执行 `run`。材料复杂时由 Agent 审阅证据后编写规格，再执行 `render --case … --task … --spec … --out …`。规格用 `panels` 列出 `p1` 至 `p4`，可填写面板短语、图注、实体和有向关系。科学声明使用 `source_id` 与可定位引文绑定。定量值绑定原始 CSV 的列和行，精确保留数值及单位。规格接口和画布选项见 `README.md`。
4. 打开分层 SVG 或 draw.io 源文件，复核实体、方向、图例、单位及条件。用图形、边框或线型辅助颜色识别。缺关键数据时改用定性提示，标为 `partial` 并在 `uncertainty` 写明 `unverified_or_missing`。
5. 用 `edit --base … --patch … --out …` 修订指定面板，提交修订依据并核对 `change_records` 中的原始和修订 SHA-256。用 `export --out …` 从当前源图更新矢量 PDF 和 PNG。检查 `render_report` 中的尺寸、分辨率、字体和可选工具结果。
6. 最后保存 `result.json`，保留输入 `case_id`、原 `output_contract` 必填项及 `status`、`sources`、`uncertainty`、`change_records`，再跑 `verify --out …`。根据诊断修正四要素缺失、无据数值、文字溢出、图例失配、悬空连线或契约缺字段，再重新验证。

Harbor 预算为 64 次模型请求、900 秒、每响应 16,384 tokens。优先完成实际材料读取和可核查的阶段输出，再修订语义、布局和导出。科学因果和结论强度需对照原材料复核。工具不足或证据缺失时，及时保存诚实的阶段结果及其范围。
