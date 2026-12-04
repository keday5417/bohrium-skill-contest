# Illustrative Examples · 本地复跑

两个教学案例分别测试同一原句的谓词拆分和已核观测的出版信息缺口。`input/` 中是合成材料。`output/` 仅含预期教学结果，用作回归草稿与对照。以下代码块在 Skill 根目录运行，也可用 `NANOPUB_DEMO_SKILL` 指定根目录，用 `NANOPUB_DEMO_DIR` 指定空的临时目录。

```bash
set -e
export PYTHONDONTWRITEBYTECODE=1
P=${NANOPUB_DEMO_SKILL:-"$PWD"}
ROOT=${NANOPUB_DEMO_DIR:-$(mktemp -d "/tmp/nanopub-demo.XXXXXX")}
mkdir -p "$ROOT"
cp -R "$P/examples/input" "$ROOT/input"
cp -R "$P/examples/output" "$ROOT/expected"
S="$P/scripts"

for example in success partial; do
  I="$ROOT/input/$example"
  W="$ROOT/$example/work"
  O="$ROOT/$example/output"
  D="$ROOT/expected/$example.json"
  ARGS=(--case-json "$I/case.json" --work-dir "$W" --output-dir "$O")
  python3 "$S/parse_nanopub_pro.py" probe "${ARGS[@]}" --task-md "$I/task.md" > "$ROOT/$example-probe.json"

  if [[ $example == success ]]; then
    python3 "$S/parse_nanopub_pro.py" read --work-dir "$W" --output-dir "$O" \
      --section Results --grep peaked --candidates --range 1:1 > "$ROOT/cooling-slice.json"
    python3 "$S/audit_and_export_nanopub.py" export "${ARGS[@]}" --result "$D" \
      --format contract-json --format json-ld --format trig-text > "$ROOT/$example-audit.json"
    python3 "$S/verify_nanopub_pro.py" deliver "${ARGS[@]}" --draft "$D" \
      --artifact "$W/nanopubs.json=nanopubs.json" --artifact "$W/nanopubs.txt=nanopubs.txt" > "$ROOT/$example-deliver.json"
    python3 "$S/verify_nanopub_pro.py" verify "${ARGS[@]}" --rdf "$O/nanopubs.json" --rdf "$O/nanopubs.txt" \
      > "$ROOT/$example-verify.json"
  else
    ROWS=(--assertions-key findings)
    python3 "$S/audit_and_export_nanopub.py" audit "${ARGS[@]}" "${ROWS[@]}" --result "$D" > "$ROOT/$example-audit.json"
    python3 "$S/verify_nanopub_pro.py" finalize "${ARGS[@]}" "${ROWS[@]}" --draft "$D" > "$ROOT/$example-deliver.json"
    python3 "$S/verify_nanopub_pro.py" verify "${ARGS[@]}" "${ROWS[@]}" > "$ROOT/$example-verify.json"
  fi
  diff -u "$D" "$O/result.json"
done

printf 'Demo directory %s\n' "$ROOT"
```

实例 A 预期核对两条断言和 12 次逐字匹配，两个 RDF 格式各含 8 个命名图。`custom_extra` 与数值常量保留。实例 B 的 `findings` 有一条断言，其中作者、年份与版本都标为 `not_reported`。两例的只读报告均通过，实例 B 的 `result_status` 保持 `partial`。

在临时目录修改引文里的数字并重跑审计，可看到相同锚附近的逐字提示。把实例 A 的数值 `contract_revision` 改成 `true` 后另跑门禁，应出现 `contract_const`。使用新目录可避免保留先前产生的导出。
