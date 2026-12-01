# 本地可复用科研 PDF 解析评测协议

以下协议只用于公开、获授权或自建材料上的本地评测。所有夹具、答案与指标示意均与平台固定案例独立。本地结果应附输入指纹、命令与版本。平台成绩由平台运行和记录。

## 1. 建立盲审可用的真值

先从原 PDF 图像建立页表，再标注真实物理页、段落、原行顺序和每个重点表格格子。两个评审分别看图，随后协调分歧。识别困难的像素区域标为不可判定，统计时保留其覆盖影响。公开材料记录来源、版本、许可和文件 SHA-256。微型合成页可从生成参数验证格线和字符，仍要打开渲染页检查视觉是否如设计。

| 夹具 | 设计与验证目标 |
|---|---|
| 两栏与跨栏 | 先放宽标题，再让两栏在相同高度交错写入，随后放全宽跨栏行和第二组两栏。检查栏内顺序、两个横向边界、每次切换和同页锚 |
| 三栏与窄栏 | 三个稳定左边缘，一个狭窄右栏；插入边注和较短末行。检查未被当成第四栏、实际三栏是否分出、短栏是否触发人工审阅 |
| 结构表 | 将字面 `0`、`NA`、`-` 和一个视觉空白放在不同格。加横向合并表头、纵向分组标签和至少一个跨页续片 |
| 不规则网格 | 在外格内放子网格，断开一小段边线，设置多行单元格。记录已知拥有格、未归属槽、待确认关系及重叠候选 |
| 图、公式与脚注 | 设置行末独立公式编号、上标和相似运算字符，留一处轻度模糊。设置同页重复脚注符的不同作用域 |
| 扫描与混合页 | 无文本层的整页图像、窄栏扫描和一页稀薄但原生可选中文字。固定语言、DPI、倾角和对比度，记录哪页为扫描候选及其实际类别 |
| 损坏与异常 | 复制缺层、损坏和加密夹具；另测声明路径不存在、有同名诱饵的挂载。检查只处理能从原件确认的范围 |

### 评测真值字段

- 页项记录物理页、印刷页标签、裁剪后的坐标范围、实际文字层和阅读方向。
- 行项记录稳定 ID、页、预期正文序、区、栏、原字形与区域。按此计算顺序和覆盖率。
- 表项记录表号、物理分片、外框、格的起始行列和两个跨度。用单独字段区分原字面、真实空格、合并覆盖和未解槽。
- 扫描文本项记录可辨字符、行词框与关键单位。低可辨字符不计入逐字分母，同时单列未知面积或不可辨字符比例。
- 公式项记录原文符号、视觉关系、编号及框。仅比较从源材料可核查的视觉结构。

## 2. 生成三页压力夹具

ILLUSTRATIVE EXAMPLE — NOT A FORMAL CASE OR ANSWER

下例需要可用的 PyMuPDF。独立执行时先确认指定测试目录为空或使用其中专用子目录。脚本生成两页原生文本和一页嵌入 PNG 的无文字层页面。公式、脚注和图注精细真值可按上一节另行增加。

```bash
export PYTHONDONTWRITEBYTECODE=1
mkdir -p /tmp/r01v4_test/benchmark
export TMPDIR=/tmp/r01v4_test/benchmark TMP=/tmp/r01v4_test/benchmark TEMP=/tmp/r01v4_test/benchmark
python3 - <<'PY'
from pathlib import Path
import fitz

root = Path("/tmp/r01v4_test/benchmark")
doc = fitz.open()
page = doc.new_page(width=612, height=792)

def text(x, y, value, size=11):
    page.insert_text((x, y), value, fontsize=size)

def columns(y, tag):
    for row in range(5):
        text(339, y + row * 20, f"{tag} right {row + 1} in an independent reading flow")
        text(48, y + row * 20, f"{tag} left {row + 1} in an independent reading flow")

text(48, 72, "A synthetic cross-column title spanning both reading columns", 18)
columns(130, "Upper")
text(50, 250, "A cross-column transition marks the boundary of the following zone", 15)
columns(290, "Lower")
text(48, 420, "f(x) = x + 1")
text(244, 420, "(3)")
text(48, 748, "* A small footnote", 8)

page = doc.new_page(width=612, height=792)
text(50, 90, "2 Results", 17)
text(50, 135, "Table 1. Literal values")
for x in (50, 150, 250, 350):
    page.draw_line((x, 160), (x, 256))
for y in (160, 192, 224, 256):
    page.draw_line((50, y), (350, y))
for r, row in enumerate((("ID", "Value", "Flag"), ("A", "0", "NA"), ("B", "-", ""))):
    for c, value in enumerate(row):
        if value:
            text(56 + c * 100, 181 + r * 32, value)

text(50, 312, "Table 2. Spans")
for x, top in ((50, 340), (150, 375), (250, 340), (350, 340)):
    page.draw_line((x, top), (x, 445))
for y, start, end in ((340, 50, 350), (375, 50, 250), (410, 150, 350), (445, 50, 350)):
    page.draw_line((start, y), (end, y))
for x, y, value in ((56, 362, "Conditions"), (256, 393, "Notes"), (56, 398, "Repeat"),
                    (156, 398, "Dose"), (156, 432, "2"), (256, 432, "-")):
    text(x, y, value)

with fitz.open() as raster:
    target = raster.new_page(width=612, height=792)
    target.insert_text((45, 175), "RASTER CONTROL PAGE", fontsize=24)
    target.insert_text((45, 233), "The specimen number is 42.", fontsize=21)
    pix = target.get_pixmap(dpi=150, alpha=False)
    page = doc.new_page(width=612, height=792)
    page.insert_image(page.rect, stream=pix.tobytes("png"))

doc.save(root / "layout-fixture.pdf")
doc.close()
PY
```

预期物理页数为 3。第一页各组的 `left 1 … left 5` 先于对应的 `right 1 … right 5`，第二组应在跨栏过渡后。第二页的第一个表为 3×3，`0`、`NA`、`-` 与拥有格空串分别占不同槽。第二个表含跨两列组头、跨两行表头和跨两行标签。物理第三页应没有原生文字层，OCR 产生含 `42` 的行。将这些预期与版面核对后作为夹具真值。

## 3. 对照运行

对照有两个层次。第一层是软件工程对照，直接比较固定版本 Poppler 文本顺序与 Skill 工作表。第二层是 Agent 对照，要求同模型、同题目、同原件、同预算，分别运行基础 Agent 与加载 Skill 的 Agent。两种对照应分别标注条件和结果。

```bash
pdftotext -enc UTF-8 -layout /tmp/r01v4_test/benchmark/layout-fixture.pdf /tmp/r01v4_test/benchmark/baseline.txt
python3 scripts/parse_pdf_pro.py --input /tmp/r01v4_test/benchmark/layout-fixture.pdf \
  --work-dir /tmp/r01v4_test/benchmark/work --render-pages all --ocr
```

基线页依据换页符分割。匹配时只用页面范围内唯一的原行标识，测试中明确处理连字符、换行和软空格。字符指标可使用受限的 Unicode 规范化，但保留全部原始评分数据。表格应按单元格读取，基线若没有格框能力，应记录该能力缺失或先固定同一人工填格方法，再进行对照。长文档记录首次可用底稿、最终质量与两者间人工步骤的时间。

压力可按相同生成种子将双栏切换推到页高 1/4，缩小栏沟，把同高度的两行错开 8–15 点。另用物理页旋转、连页重复表头、带原生脚注的扫描图像、无 OCR 语言、路径缺失、包装型契约、领域附加字段和告警退出码。每个条件记录安装差异，并在同样输入上至少运行三次。预处理只允许在测试工作区保存副本。

## 4. 可以复算的指标

| 指标 | 计算与分母 |
|---|---|
| 正文覆盖 | 成功匹配的正文真值单元 / 所有可辨且任务要求的真值单元。页眉页脚另计 |
| 阅读顺序 | 同一文档中匹配到且有真值顺序的行对，计算反序对 / 可判定行对；一并报告匹配覆盖 |
| 表格结构 | 行列和跨度均正确的拥有格 / 任务范围内可判定拥有格。另记录多归属与漏归属 |
| 字面数值保真 | 符号、单位、字符和实际格均正确的单元 / 核对格。视觉空格、零、短横和 NA 分开计 |
| OCR 字符错误率 | 可判定文字的插入、删除、替换的编辑距离 / 真值字符数；另报关键数值、单位及页检测覆盖 |
| 锚点可复现 | 评审能用原页与区域成功定位的输出条目 / 被检查条目。无坐标的降级单列 |
| 效率 | 记录解析、首次阶段交付、最终门禁时间，以及重复调用次数、视觉核查页数、人工用时 |
| 稳定性 | 同来源各次物理页数、表格格数、状态和错项变化。后端缺失场景单列 |

测量总耗时应标注墙钟时间、CPU 和用户操作的范围。保留全部固定条件的结果，包括未识别、工具失败、超时和人工修正。合成夹具分数只描述相应夹具。用公开真实论文复测时，按照相同可判定标准定义分母。

## 5. 完成记录

建议保存文档指纹、许可、参与后端版本、命令、时间、结果文件哈希、保证无法识别项列表、原始统计和复核说明。运行门禁的负例至少包含：缺文件、重复 JSON 键、错误 case_id、缺契约、嵌套 minItems、布尔冒充整数、错误 const、闭合对象合法的 title/format、额外字段、坏字形和漏闭合围栏。QA 用只包含不合理物理页码、漏表和未复核扫描页的合规 JSON 单独验证，应有告警且能通过机械层。

记录阶段性和最终结果使用的快照。比较工具结果时始终使用相同的实际文件及材料版本，具体质量由原件复核。合成夹具和本地结果不会进入 Skill 提交目录。
