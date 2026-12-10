---
name: scientific-schematic-generator-editor
description: Create or locally edit a source-grounded scientific relationship, process, or mechanism schematic. Extract entities, directions, groups, and table mappings from the supplied materials, then deliver editable layered SVG and draw.io with vector PDF, a real PNG when available, and checkable evidence.
---

# Scientific Schematic Generator and Editor

Use this skill for Harbor `editable_relationship_schematic`. Read the actual `/input/task.md`, `/input/case.json`, linked materials, and any supplied artwork. Use the science and constraints in the workorder and source files. Keep the exact case ID and output contract.

From `/app/work`, generate and verify the case in one call.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S /skills/weekly-skill/scripts/f01.py run
```

The default output is `/app/output`. For local runs, pass `--input /tmp/<case> --output /tmp/<result>` after the subcommand. The core requires only Python 3.9+ and its standard library.

1. Use `inspect` to locate real source files and check their fingerprints and readability. Read the relevant original text, page or table rows. Use `extract` to produce `schematic_spec.json` with ordered entities, directed and undirected relationships, groups, values, units, and an explicit mapping from categories to color and line style.
2. Review identities, direction, sign, nesting and quantitative annotations against their locators. Use a workdir JSON supplement with `--curated` for details that the conservative parser misses. Give each curated record a real `source_id`, exact excerpt and locator, and a rationale for `inference`. Preserve both claims when sources conflict and mark the relationship `unverified_or_missing`. Record unreported units as missing.
3. Use `plan` then `render` for the layout, layered `schematic.svg` with native text, and `schematic.drawio` with attached connectors. Check panel labels, routes, category mappings, and the source footnotes.
4. Use `edit --base <original-bundle> --edits <operations.json> --data <revised-table>` for a local revision. Use `--base-svg` to patch an annotated original SVG alongside its specification and layout. Keep old and updated source versions available. Review `edit_diff.json` and confirm that protected coordinates and original XML subtrees are retained. See the [edit and input reference](README.md).
5. Use `export` to generate real vector PDF and, when a renderer is present, real PNG. Inspect the rendered artifacts and `render_report.json`, including font, dimensions, line widths, color space, extraction and any skipped checks. Store evidence and explicit limitations in `result.json`. Use `--fields` for reviewed case-specific contract values when required.

Harbor allows **64 model requests / 900 seconds / 16,384 tokens per response**. Index and extract early to save a partial result. Spend model requests on source ambiguities and visual review. Reuse the existing spec and layout for focused revisions. After the final save of `/app/output/result.json`, **always run `verify` as the last step**. A valid partial result may pass this gate with documented gaps. A missing required field, unmet `minItems`, or invalid diagram must not be reported as success.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S /skills/weekly-skill/scripts/f01.py verify
```
