# ILLUSTRATIVE EXAMPLE

以下为虚构的纯文本示例。请把文件放在独立运行目录。

`draft.md`

```markdown
# 图书目录试验

馆藏甲的索引设计使用示例指南 [@guide]。架号编排依据示例报告 [1]。

## 参考文献

[1] @shelves
```

`library.bib`

```bibtex
@article{shelves,
  author = {Wei, Li},
  title = {Illustrative shelf numbering},
  journal = {Example Library Journal},
  year = {2024},
  pages = {3--5}
}

@misc{guide,
  author = {{Example Library Team}},
  title = {Illustrative index guide},
  year = {2023},
  url = {https://example.org/guide},
  entrysubtype = {engineering}
}
```

在 Skill 根目录运行，示例需要 Python 3.9+。

```sh
export PYTHONDONTWRITEBYTECODE=1
python3 scripts/bib_manager.py --dedup --bib /tmp/citation-example/library.bib \
  --work-dir /tmp/citation-example/work
python3 scripts/sync_and_verify_citations.py --manuscript /tmp/citation-example/draft.md \
  --bib /tmp/citation-example/library.bib --style gbt7714 \
  --work-dir /tmp/citation-example/work --output-dir /tmp/citation-example/output
python3 scripts/sync_and_verify_citations.py --verify-only \
  --output-dir /tmp/citation-example/output
```

ILLUSTRATIVE EXAMPLE 的正文和文献表节选

```markdown
馆藏甲的索引设计使用示例指南 [1]。架号编排依据示例报告 [2]。

## 参考文献

[1] Example Library Team. Illustrative index guide[EB/OL]. 2023. https://example.org/guide.

[2] WEI L. Illustrative shelf numbering[J]. Example Library Journal, 2024: 3–5.
```

审计中首现编号映射为 `{"1":"guide","2":"shelves"}`，原来的 `[1]` 可回溯到 `shelves`。预期机械校验退出 `0`。
缺失 DOI 或卷期留在 `warnings[]`；逐句来源仍待核查，见 `citation_audit.json`。
按 `--style apa` 运行时，这两处引用改为作者—年份，文末按作者排序。`references_clean.bib` 仍随稿件输出。
