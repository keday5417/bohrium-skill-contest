# 示例 / Illustrative Examples

目录内是合成文本和可运行的示意结果。示例 A 润色合成光学记录，示例 B 只收到方法节。每个案例的输入、契约和目标输出相互独立。

从技能目录执行以下 Bash。临时目录内复制示例，所有工具针对副本运行。

~~~bash
export PYTHONDONTWRITEBYTECODE=1
S="$PWD/scripts"
D="$(mktemp -d "${TMPDIR:-/tmp}/polish-example.XXXXXX")"
cp -R examples/input "$D/input"
cp -R examples/output "$D/stage"
C="$D/input/success/case.json"
W="$D/work-a"
O="$D/delivery-a"
R="$D/stage/success/result.json"
P="$D/stage/success/polished.md"

python3 "$S/analyze_manuscript_pro.py" probe --case-json "$C" --work-dir "$W"
python3 "$S/analyze_manuscript_pro.py" analyze --case-json "$C" --work-dir "$W" --term "reference trace"
python3 "$S/analyze_manuscript_pro.py" slice --work-dir "$W" --section Methods --batch 1
python3 "$S/audit_polish_pro.py" --work-dir "$W" --result "$R" --polished "$P" \
  --glossary "$D/input/success/glossary.json"
python3 "$S/verify_polish_pro.py" deliver --case-json "$C" --output-dir "$O" \
  --artifact "$P=polished.md" --result "$R"
python3 "$S/verify_polish_pro.py" finalize --case-json "$C" --work-dir "$W" --output-dir "$O" \
  --audit "$W/polish_audit.json"
python3 "$S/verify_polish_pro.py" verify --case-json "$C" --work-dir "$W" --output-dir "$O" \
  --audit "$W/polish_audit.json"
~~~

应对齐五句原稿，逐字命中三个引文。方法节的 “control” 是动词，账本将该次出现记为一条 `TERM_EXCEPTION`，同时保留首选名 reference trace。终审报告为 `status="success"`。在临时稿件中将 `2.50 mV` 改成 `2.50 V` 并重跑审计，可看到 `NUMERIC_DRIFT`。相同测试也会指出阶段 JSON 的 `after` 已过期。

示例 B 的 `limitations.md` 是案例里明确声明却缺少的输入。分析与终审可以继续基于当前正文。

~~~bash
C="$D/input/partial/case.json"
W="$D/work-b"
O="$D/delivery-b"
R="$D/stage/partial/result.json"
python3 "$S/analyze_manuscript_pro.py" analyze --case-json "$C" --work-dir "$W"
python3 "$S/audit_polish_pro.py" --work-dir "$W" --result "$R" --text-field edited_text
python3 "$S/verify_polish_pro.py" deliver --case-json "$C" --output-dir "$O" --result "$R"
python3 "$S/verify_polish_pro.py" verify --case-json "$C" --work-dir "$W" --output-dir "$O" \
  --audit "$W/polish_audit.json"
~~~

示例 B 保留一处实际修订和一项材料缺口。终审时 `result_status` 为 `partial`，验证报告的 `status` 为 `success`。工作区仍可查缺失的文件名和已处理句。涉及的完整 JSON 与原文在 [完整案例输入](input/success/case.json)、[完整案例输出](output/success/result.json)、[缺节案例输入](input/partial/case.json)、[缺节案例输出](output/partial/result.json)。
