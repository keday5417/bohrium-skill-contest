# F01 · Source-grounded scientific schematics

`challenge-98e5a474` · `editable_relationship_schematic`

Run from this directory with Python 3.9+.

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S scripts/f01.py run --input /tmp/f01-case --output /tmp/f01-result
PYTHONDONTWRITEBYTECODE=1 python3 -S scripts/f01.py verify --input /tmp/f01-case --output /tmp/f01-result
PYTHONDONTWRITEBYTECODE=1 python3 -S examples/run_examples.py
```

The example runner constructs all inputs and results under `/tmp/f01_example_test/`. Every scenario is an **Illustrative Example**. The submission contains the skill and source code.

## Input and evidence

Place `case.json`, `task.md` and material files in the input directory. Set `case_id` and any `output_contract` in `case.json`. Manifest paths may point to files inside that directory. The inspector also discovers supported files recursively. Use `--material <path>` for additional reviewed sources. The original case, task, and materials are retained in the input manifest with a SHA-256, size, and source ID. Structured publication metadata is preserved when supplied.

- JSON supports `nodes`, `edges`, `groups`, `categories` and `data_rows` in a root object or a named graph wrapper. Nodes use `node_id`, `label`, `type` and optionally `group_id`, `category`, `quantity`, `value` and `unit`. Edges use `edge_id`, `source`, `target` and `kind`. Groups use `group_id`, `label` and optionally `parent_id` and `color`.
- CSV and TSV support node data rows such as `node_id,category,value,unit,color,linestyle,quantity`. Edge rows use `edge_id,source,target,kind` and can carry the same mapping fields. `status` is a category alias. Use hex RGB and `solid`, `dashed` or `dotted`. Categories inherit deterministic visual defaults when the source supplies no style. Categorical values preserve the units supplied with the rows.
- Markdown and plain text support explicit, short relation clauses such as `Reservoir feeds into Metering pump.` and entity declarations such as `Node: Reservoir (type=container; volume=5 mL)`. The parser handles selected English and Chinese relation terms. PDF text is read when `pdftotext` is present. Page and line locators refer to its extracted text. Scanned or unreadable pages require review of the actual source.
- Use `inspect` to read `input_index.json`. Use `--curated reviewed.json` with `run` or `extract` for source-reviewed additions. Use the same graph collections, plus `source_id`, `evidence_status`, and `anchor` on each curated record. An anchor contains `locator` and an exact `quote`. Use `{"json_pointer":"/nodes/0"}` for a JSON value, or `{"line_start":3,"line_end":3}` for text. Add `page` for PDF. The JSON quote is the original source slice, including whitespace. Include `reasoning` for an inference.
- `observed_fact` describes an explicit source assertion. `inference` retains its reasoning. `unverified_or_missing` identifies gaps or competing claims. Activation and inhibition of the same ordered pair render as one unresolved link with both anchors, with the arrowhead omitted. Dimensioned quantities with unreported units preserve the supplied value and flag the gap.

The stepwise commands are `inspect`, `extract`, `plan`, `render`, `export`, and `verify`. Use the same input and output arguments throughout. Cases with additional contract fields can provide reviewed values via `--fields <path>`. The verifier checks the actual case identity, required fields, artifact references and supported JSON Schema constraints such as `type`, `required`, `minItems`, `enum` and `const`. Unresolved contract requirements remain visible and fail the gate.

## Source-preserving edit

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -S scripts/f01.py edit \
  --input /tmp/f01-case --output /tmp/f01-revision \
  --base /tmp/f01-result --edits /tmp/edits.json --data /tmp/updated.tsv
```

Use either edit operations, a versioned data table, or both. For an annotated source use `--base-svg /tmp/original.svg`. Supply its matching baseline spec and layout with `--base`, or with `--base-spec` and `--base-layout`. The baseline draw.io is patched when available. Keep original inputs at their recorded paths for independent anchor and fingerprint checks. Use a fresh output directory for each revision to maintain a clear version history.

An operations file contains an `edits` array with the operations below.

| Operation | Target and arguments |
| --- | --- |
| `rename_node` | `node_id`, new `label` |
| `recolor_group` | `group_id`, hex RGB `color` |
| `reverse_edge` | `edge_id`, optional scientific evidence |
| `add_edge` | New `edge_id`, existing `source` and `target`, optional `kind`, `label`, existing `category` and evidence |
| `remove_edge` | `edge_id` |

Relationship kinds are `activation`, `inhibition`, `causal`, `containment`, `parallel`, `sequence`, `directed`, and `uncertain`. For an observed edge revision, provide `source_id`, `anchor` and `evidence_status: "observed_fact"`. To cite a newly supplied source, index it with `inspect --material <path>` and supply the same `--material` to `edit`. Without scientific evidence, a requested revision is recorded as unverified and the case remains partial. A display label revision keeps the original sourced label in the model.

The editor merges model changes into the original XML using stable IDs. Unchanged subtrees retain their bytes. All original node boxes are locked. Legend items keep their slots where possible, and updated rows change only their linked mappings. The diff records changed model items, protected node coordinates, and fingerprints for baseline and edited artifacts. If a requested change cannot fit or route with the protected geometry, the edit fails before publishing the changed artwork. Arbitrary unbound starter SVGs, compressed draw.io diagrams, rasterized text and third-party filter stacks need manual preparation.

## Artifacts and checks

| Artifact | Purpose |
| --- | --- |
| `schematic_spec.json`, `layout.json` | Source-grounded graph and independent geometry |
| `schematic.svg`, `schematic.drawio` | Editable layers, native text, group hierarchy and attached edges |
| `schematic.pdf` | Vector path and selectable/searchable text export in DeviceRGB |
| `preview.png` | Real rendered preview when an optional rasterizer succeeds |
| `render_report.json` | Actual dimensions, DPI, font embedding, minimum stroke, checks, uncertainty and fingerprints |
| `edit_diff.json`, `edit_base.svg`, `edit_base.drawio` | Revision audit and verifiable originals, when editing |
| `result.json` | Case status, contract values, sources, uncertainty, change records and artifact pointers |

The exporter handles the schematic SVG vocabulary and supports an ordered sequence of SVGs through `scripts/exporter.py`'s `export` function. The case CLI exports its generated canvas as a single page. The default PNG resolution is 144 DPI and `--dpi` supports 36–600. PDF geometry uses 0.75 points per SVG pixel. Available system TrueType fonts can be embedded as subsets. The report compares explicit case export settings for `page_width_pt`, `page_height_pt`, `color_space`, `require_embedded_fonts` and `min_stroke_width_pt` to the exported file. Unsupported settings or mismatches require review. Font fallback, unavailable glyphs and unsupported complex shaping are recorded.

`pdftoppm`, `rsvg-convert`, `inkscape` and the CairoSVG executable are optional PNG backends. When available, `pdfinfo` and `pdftotext` check actual page geometry and searchable text. The core independently checks SVG bounds, overlap, obstructed paths, draw.io attachments, legend mappings, source anchors, PDF structure, and output contracts. Review that each quoted passage actually supports the scientific claim. Missing optional tools produce a documented partial result with the core vector outputs. If an input contract explicitly requires an unavailable artifact, its requirement remains unresolved.
