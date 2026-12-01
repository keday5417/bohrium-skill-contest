# Methods & Experiments Writer v1.5

加载 [SKILL.md](SKILL.md)，从代码、配置、日志和数据说明回查方法、设置、对照和限制。工具负责索引与门禁，Agent 依据原件编辑稿件和结果。

## 调用

Harbor 将本目录安装于 `/skills/weekly-skill`，从 `/input` 读取案例，工作文件保存在 `/app/work`，最终产物保存于 `/app/output`。工具使用 Python 3.9+ 标准库。PDF 文本层可用 Poppler `pdftotext`，工具缺失或文本不可读时记录来源状态。

独立运行时，`$skill` 为本目录，`$demo` 为输入、工作和输出目录的共同上级。完整演示见 [最小示例](examples/minimal_example.md)。

```bash
export PYTHONDONTWRITEBYTECODE=1
python3 "$skill/scripts/extract_exp_facts.py" \
  --case-json "$demo/input/case.json" --task-md "$demo/input/task.md" \
  --input-dir "$demo/input" --work-dir "$demo/work" --output-dir "$demo/output" \
  --init-checkpoint
# 按契约完成并保存稿件与 result.json，再验证
python3 "$skill/scripts/verify_methods_exp.py" \
  --case-json "$demo/input/case.json" --work-dir "$demo/work" \
  --output-dir "$demo/output" --manuscript methods_experiments.md
```

## 来源与契约

- 材料路径以输入根为基准，`/input/…` 映射到 CLI 指定的根目录。有显式声明时只读对应文件或目录，缺失路径原样记录。可用多个 `--material` 补入经案例确认的路径。无声明时递归索引已支持的普通文件。控制文件单独指纹化。
- 扫描 YAML、JSON、TOML、INI、CFG、Python、Shell、LOG、TXT、CSV、TSV、Markdown、TeX 和可选的 PDF 文本层。每份最多索引 2 MiB 文本和 300 条候选，文件指纹覆盖全部字节。PDF 行号来自实际页的布局文本。长日志、复杂配置、扫图 PDF 和缺失的间接附件需要回查原件或使用案例提供的工具。
- `extracted_facts.json` 提供来源指纹、锚点候选、候选冲突、来源缺口与未索引项。`--init-checkpoint` 仅在缺少 `result.json` 时创建初始 `partial`。阶段可用于减少冲突误报。日志数值词形可能出自其它运行或注释，须回到实际使用条件。
- `--manuscript` 可重复，接受输出目录中的相对或绝对路径。命名特殊的产物可显式传入。Markdown 本地链接须能解析到输出文件。引用输入时用文字或行内代码保留锚点。二进制附件做存在性检查，所需预览由 Agent 真实渲染。
- 契约支持直接字段映射与列表、`direct_fields`、`properties`、`required`、`allOf`、`items`、`minItems`、`maxItems`、`minLength`、`type`、`const`、`enum`、`additionalProperties: false`。直接字段与 `properties` 保留 `title` 和 `format`。整数和布尔分别检查。根层保留 Harbor 强制结果字段。契约显式声明时该字段也参与校验。闭合约束按所在对象分支应用。其它关键词需复核原始契约。
- `verify_report.json` 中的 `errors` 对应退出码 1，包括非法 JSON、案例标识、必填字段、`minItems`、产物缺失或不可读、U+FFFD、Markdown 未闭合围栏。`contract_violations` 记录类型、闭合等其它约束。`warnings` 提醒核查数值、冲突和覆盖。结果拟标 `success` 时还须检查 `ready_for_success` 并核对正文与证据。

更新同义键前核实语义和统计口径。修改脚本后在独立目录复跑样例、缺字段、空数组、布尔整数、配置信息冲突和同名路径干扰。
