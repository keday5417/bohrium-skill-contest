# ILLUSTRATIVE EXAMPLE — NOT FORMAL CASE OUTPUT

以下为人造短文。将材料和批次保存为 UTF-8，使用仓库中的 Skill 路径作为 `skill`。

```sh
skill="$PWD/submissions/reading-03-translation"
example_dir="$(mktemp -d)"
mkdir -p "$example_dir/input" "$example_dir/work"
cat > "$example_dir/input/notes.md" <<'EOF'
# Tracer diffusion

The tracer diffusion experiment used 2.5 mL of buffer [1]. No drift was detected.
EOF
PYTHONDONTWRITEBYTECODE=1 python3 "$skill/scripts/prepare_translation.py" \
  --input "$example_dir/input/notes.md" --source-lang en --target-lang zh \
  --work-dir "$example_dir/work" --out-dir "$example_dir/standalone"
cat > "$example_dir/work/glossary.json" <<'EOF'
{"locked":true,"entries":[{"source_term":"tracer diffusion","target_term":"示踪剂扩散"}]}
EOF
cat > "$example_dir/work/translations.json" <<'EOF'
{"translations":[
  {"unit_id":"S01:u0001","translation":"示踪剂扩散","rationale":"采用锁定的现象名称。"},
  {"unit_id":"S01:u0002","translation":"示踪剂扩散实验使用了 2.5 mL 缓冲液 [1]。未检测到漂移。","rationale":"保留体积与引用；未检测到限定观测结果。"}
]}
EOF
PYTHONDONTWRITEBYTECODE=1 python3 "$skill/scripts/assemble_and_verify.py" \
  --work-dir "$example_dir/work" --out-dir "$example_dir/standalone"
PYTHONDONTWRITEBYTECODE=1 python3 "$skill/scripts/assemble_and_verify.py" \
  --verify-only --out-dir "$example_dir/standalone"
```

用同一材料模拟 Harbor。生产运行中 `input`、`harbor-work`、`harbor-output` 分别对应 `/input`、`/app/work`、`/app/output`。

```sh
cat > "$example_dir/input/case.json" <<'EOF'
{"case_id":"illustrative-translation","source_lang":"en","target_lang":"zh","materials":[{"path":"notes.md","filename":"Lab notes"}],"output_contract":{"title":"string","translations":{"type":"array","minItems":2}}}
EOF
printf '%s\n' '将标题与段落译成中文，保留原文定位。' > "$example_dir/input/task.md"
PYTHONDONTWRITEBYTECODE=1 python3 "$skill/scripts/prepare_translation.py" \
  --case-json "$example_dir/input/case.json" --task-md "$example_dir/input/task.md" \
  --work-dir "$example_dir/harbor-work" --out-dir "$example_dir/harbor-output"
PYTHONDONTWRITEBYTECODE=1 python3 "$skill/scripts/assemble_and_verify.py" \
  --work-dir "$example_dir/harbor-work" --out-dir "$example_dir/harbor-output" \
  --case-json "$example_dir/input/case.json" --translated-json "$example_dir/work/translations.json" \
  --glossary "$example_dir/work/glossary.json"
PYTHONDONTWRITEBYTECODE=1 python3 "$skill/scripts/assemble_and_verify.py" \
  --verify-only --out-dir "$example_dir/harbor-output" --case-json "$example_dir/input/case.json"
```

`result.json` 保存案例字段、来源和段落对照。参见 [示意 JSON](sample_output_illustrative.json)。`bilingual_alignment.md` 提供可浏览的同序对照表。
