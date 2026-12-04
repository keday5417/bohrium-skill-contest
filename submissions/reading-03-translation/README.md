# R03v7 文献翻译

用于科研长文续译、双语对照和既有译文核改。Agent 提供译文，五个脚本完成取证、批次接收、排版、自检和显式发布。运行案例使用实际输入文件。示例是原创合成材料。

## 使用

Harbor 使用 /input 与 /app/work、/app/output。执行 init 和 next，按 reply_path 交 JSON，accept 自动续批。已有可用译文时 finalize，末版执行 review、finalize、verify。

~~~bash
PYTHONDONTWRITEBYTECODE=1 python3 examples/run_examples.py
python3 scripts/r03.py --root "$CASE_DIRECTORY" init
~~~

本地需 Python 3.9+ 与 POSIX 锁。PDF 优先用 Poppler，PyMuPDF 可用时回退。OCR 用 pdftoppm 与 Tesseract。--root 对应 input、work、output 三个并列目录，也可分别指定 --case-json、--task-md、--work-dir、--output-dir。当前目录有 case.json 且无 Harbor 输入时，工作和输出为其同级的目录名加 -work 和 -output。materials 可声明 path、source_id、role、required、物理 pages、ocr 和 ocr_language。缺件进入缺口记录。

## 计划与工作文件

source_index.json 保存原文、锚点及逐格索引。progress.json 保存验收译槽与活动批。重复键或未知槽退整份 JSON，空译、错令牌和错格只退对应项。真实材料补到后用 init --refresh，复用源码锚点和语向仍一致的验收译文。

可选的 work/plan.json 支持以下字段。

| 字段 | 用途 |
| --- | --- |
| mode、operation、layout、container | 从四个预设选择，或明确指定 translate/revise、bilingual/monolingual、markdown/plain/latex |
| source_language、target_language、unit_ids | 指定语向和实际父单元 ID |
| glossary、term_exceptions | 锁定术语，并登记精确到词次的多义例外 |
| translate_references、join_continuations | 显式翻译 References，或关闭保守跨栏跨页合并 |
| quotes、checked、uncertainty | 逐字证据、已回读告警以及实质未解决范围 |
| previous_map | 以译槽 ID 映射旧稿 line、end_line、reason。给旧稿材料指定 role=previous |
| field_values、json_pointer_values | 给定真实契约值。后者可定点补候选对象里的字段 |
| artifacts | 将 output 相对路径映射到已存在的 work 相对文件 |

术语条目使用 term_id、source_forms、target，可含 accepted_targets 和 unit_ids。source_span 是槽内左闭右开偏移。引文填写 source_id、locator、quote，必要时带 unit_id。

## 发布与边界

finalize 动态绑定正文、对齐、术语、自检及声明的工件。先准备候选和工件，再原子替换 result.json。中断后的下一次 finalize 按事务记录恢复。verify 只读，结构通过时退出 0。查看 work 中的 review.json、alignment.json 和 publication-candidate.json 追踪候选。常见本地 JSON Schema 可执行，额外字段可定点绑定。复杂布局、图内数据、未知 TeX 宏和预览按原件及任务实查。
