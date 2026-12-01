# academic-intro-related-writer v1.5

从科研材料起草或核对引言、分组相关工作、研究空白和贡献。两条命令处理文件索引与最终检查，Agent 依据材料直接写正文。将 Skill 目录作为整体安装，Harbor 挂载点为 `/skills/weekly-skill`。

| 资源 | 用途 |
| --- | --- |
| [SKILL.md](SKILL.md) | Agent 入口和运行流程 |
| [inspect_sources.py](scripts/inspect_sources.py) | 读取真实输入、记录指纹、定位文献候选和图表，按需预存检查点 |
| [verify_intro_related.py](scripts/verify_intro_related.py) | 检查结果合同、文件、编码、围栏并报告写作提示 |
| [清单和模板](references/rubric_and_templates.md) | 相关工作覆盖、空白推导、贡献与证据核对 |
| [最小示例](examples/minimal_example.md) | 示意输入、可编辑输出和结果接口 |

## 独立 CLI

将 `SKILL_DIR` 设为本目录绝对路径，将 `CASE_ROOT` 设为独立运行目录，放置实际 `input/case.json`、`input/task.md` 和材料。竞赛本地测试把整个运行目录放在 `/tmp/` 并设置 `PYTHONDONTWRITEBYTECODE=1`。

```sh
PYTHONDONTWRITEBYTECODE=1 python3 "$SKILL_DIR/scripts/inspect_sources.py" \
  --case-json "$CASE_ROOT/input/case.json" --task-md "$CASE_ROOT/input/task.md" \
  --input-dir "$CASE_ROOT/input" --work-dir "$CASE_ROOT/work" --output-dir "$CASE_ROOT/output" \
  --init-checkpoint
```

读原文后写 `output/intro_related.md`（或指定文件）和 `output/result.json`。填入案例合同字段，保留同一 `case_id`，标明运行状态以及每条重要主张的证据。覆盖矩阵和贡献表可另存可编辑文件。最后运行：

```sh
PYTHONDONTWRITEBYTECODE=1 python3 "$SKILL_DIR/scripts/verify_intro_related.py" \
  --case-json "$CASE_ROOT/input/case.json" --work-dir "$CASE_ROOT/work" \
  --output-dir "$CASE_ROOT/output" --manuscript intro_related.md
```

`--manuscript` 可省略。正文或附表用 `artifacts`、`manuscript_path` 或案例指定文件字段声明。路径相对输出目录或位于其中的绝对路径；同一文件描述器中真实 `path` 优先于展示名。先保存全部产物再运行门禁。输入更新时重新索引。

## 接口与边界

- 标准库 Python 3.9+。可选 Poppler `pdftotext`，检查 PATH 中是否可用。扫描件、加密 PDF、空文本和抽取错误在索引中留记录，需回看原页或经环境可用的 OCR 复查。
- 输入索引涵盖 `.md`、`.txt`、`.json`、`.bib`、`.tex`、`.csv`、`.pdf`。先解析明确的案例路径，其次查找任务提及的 `/input/` 路径；无声明时发现输入树内的支持文件。路径相对于输入根目录，CLI 模式将 `/input/` 前缀映射到实际输入根。显式缺档单独报告。只读输入树内真实文件。若目录发现模式列出额外材料，Agent 依据任务范围选用。
- `work/source_index.json` 用路径派生的 `source_id` 标识文件，用 SHA-256 和字节数区分内容版本。记录元数据、引用和图表候选，PDF 抽取副本以 `S-….pdf.txt` 保存于 work。明确的 JSON 元数据含 JSON Pointer，文本与 BibTeX 含行定位，PDF 含物理页及抽取行。BibTeX 宏与深层嵌套、跨行引文、非标准元数据、纯图像页面或公式需要人工回读。文献版本归类和引用键检查采用候选信号。
- `--init-checkpoint` 只在 `result.json` 尚不存在时创建 `partial` 检查点。此时必填业务字段可能还缺失，待写稿后补齐。保留已写结果支持重复检查。
- 合同支持直接字段映射、字段名列表、`direct_fields`、`properties`、`required`、`allOf`，以及嵌套 `items`、`minItems`、`maxItems`、`minLength`、`type`、`const`、`enum` 和 `additionalProperties: false`。使用 `direct_fields` 或 `properties` 可无歧义地声明 `title`、`format` 等字段；裸字段映射也保留这些名称。关闭的对象按该层声明检查额外字段。根层仍保留 Harbor 必要的运行字段；仅当这些字段被合同明确声明时才参与业务模式的闭合检查。自定义 Schema 特性需对照原始合同复核。
- `work/verify_report.json` 的 `errors` 表示阻塞性问题（退出 1），`warnings` 表示待复查提示（无错误时退出 0），报告不可写时退出 2。未知键提示以源索引中的词项与显式 LaTeX、Pandoc 引用为主，数字编号或作者年份由 Agent 逐条反查。校验可覆盖中文和英文常见节名，并支持按案例采用其它语言或节名。
- 脚本校验是可复现的机械检查。学术准确性、来源支持、范围适配、Office/图示渲染质量和参考文献最终版式根据真实材料和目标刊物复核。没有安装步骤或第三方 Python 依赖。维护时在临时运行目录复查代表性合同形态、缺档、类型边界、编码和引用告警。
