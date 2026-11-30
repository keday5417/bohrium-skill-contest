# 最小调用示例

**ILLUSTRATIVE EXAMPLE — NOT FORMAL CASE OUTPUT**

在 Skill 根目录运行。输入为 [样例草稿和合成科研段落](sample_20_assertions_illustrative.json)，默认选取其中一条作为独立运行样例。

```sh
export PYTHONDONTWRITEBYTECODE=1
demo=$(mktemp -d /tmp/r14-example.XXXXXX)
python3 - "$demo" <<'PY'
import json
from pathlib import Path
import sys

root = Path(sys.argv[1])
sample = json.loads(Path("examples/sample_20_assertions_illustrative.json").read_text(encoding="utf-8"))
material = sample.pop("illustrative_material")
sample["assertions"] = [sample["assertions"][0]]
sample["conflicts"] = []
for name, value in (("illustrative_material.json", material), ("draft.json", sample)):
    (root / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY
python3 scripts/prepare_nanopub.py --input "$demo/illustrative_material.json" \
  --work-dir "$demo/work" --out-dir "$demo/out"
python3 scripts/build_and_verify_nanopub.py --draft-json "$demo/draft.json" \
  --work-dir "$demo/work" --out-dir "$demo/out"
python3 scripts/build_and_verify_nanopub.py --verify-only \
  --work-dir "$demo/work" --out-dir "$demo/out"
```

审计产物的示意摘录。

```json
{"case_id":"illustrative_material","passed":true,"assertion_count":1,"graph_count":4,"evidence_count":1}
```

删除 Python 片段中重设 `sample["assertions"]` 和 `sample["conflicts"]` 的两行，即可运行全部 20 条。全量样例覆盖直接证据、间接推论、引文转述、受控扩展和显式标记的矛盾。真实材料的来源和断言由每次运行单独生成。
