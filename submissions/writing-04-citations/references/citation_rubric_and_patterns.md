# 论断审校与书目格式手册

## 导入字段

导入器读取下表的行。字段名与导出标签按一对多映射，未知或冲突的字段仍可从 citation_outline.json 的 raw_fields 与原件核对。标签匹配时优先使用确切名称，APA、IEEE 和 GB/T 展示另按文献类型选模板。

<!-- import-fields -->
| 字段 | 导出标签 |
| --- | --- |
| title | TI T1 %T Title 题名 标题 篇名 |
| author | AU A1 %A authors 作者 |
| year | PY Y1 %D date publication_year 年 年份 出版年 |
| journal | JO JF T2 JA %J journaltitle container-title booktitle venue source 来源 刊名 期刊 刊物名称 |
| volume | VL %V Volume 卷 卷号 |
| number | IS %N Issue 期 期号 issue |
| sp | SP |
| ep | EP |
| pages | PG %P page 页码 |
| doi | DO %R DOI 数字对象唯一标识符 |
| url | UR %U 链接 |
| id | %F key citekey citation_key |
| type | TY %0 entrytype publication_type 文献类型 类型 |
| publisher | PB %I school institution 出版者 出版社 |
| address | CY %C publisher-place 出版地 |
| alternate_title | TT translated-title 英文题名 中文题名 OtherTitle |
| article | article-number eid articlenumber |
| archiveprefix | repository eprinttype |
| version | edition |
<!-- /import-fields -->

<!-- import-types -->
| 稿件书目类型 | 导出类型映射 |
| --- | --- |
| journal | article / article-journal / jour / jfull / journal / journal article / 期刊 / 期刊论文 / j |
| conference | inproceedings / proceedings / conference / paper-conference / conf / cpaper / conference paper / 会议 / c |
| thesis | phdthesis / mastersthesis / thesis / thes / dissertation / 学位论文 / 博士论文 / 硕士论文 / d |
| preprint | preprint / arxiv / biorxiv / medrxiv / posted-content / 预印本 |
| book | book / monograph / 图书 / m |
| engineering | manual / techreport / report / rprt / software / webpage / elec / web / computer program / 工程文档 / 标准 / r / eb/ol |
<!-- /import-types -->

## 案例路径字段

以下字段可出现在案例顶层或输入容器内。显式 CLI 参数也可选定稿件和库。

<!-- import-paths -->
| 输入角色 | 路径字段 |
| --- | --- |
| draft | manuscript manuscript_path manuscript_file draft draft_path draft_file |
| library | bib bib_files library library_path reference_library bibliography bibliography_files reference_files |
| evidence | source_files evidence_files corpus corpus_files |
<!-- /import-paths -->

## 候选格式的类型与字段映射

下表用于脚本展示。样式要求以具体刊物或引用处理器为准。

<!-- import-layouts -->
| 载体 | GB/T 类型标识、BibTeX 类型和容器字段 |
| --- | --- |
| journal | [J] article journal |
| conference | [C] inproceedings booktitle |
| book | [M] book publisher |
| thesis | [D] misc school |
| engineering | [R] misc institution |
| preprint | [EB/OL] misc howpublished |
<!-- /import-layouts -->

<!-- import-bib-fields -->
| BibTeX 字段 | 规范化字段 |
| --- | --- |
| title | title |
| volume | volume |
| number | issue |
| eid | article |
| doi | doi |
| url | url |
| address | address |
| eprint | eprint |
| archivePrefix | archiveprefix |
| version | version |
<!-- /import-bib-fields -->

## 四种输出的字段对照

表述适用于导入器生成的候选及随后人工复核。题目指定的版本、出版物类别或期刊模板优先。

| 可核字段 | GB/T 7714—2015 顺序编码候选 | APA 7 候选 | IEEE 候选 | BibTeX 库字段 |
| --- | --- | --- | --- | --- |
| 正文标记 | 按首现分配方括号序号，具体上标与标点看模板 | 叙述式或括号式作者与年份，可带页码，检查同年消歧 | 依首现分配方括号序号，组合和范围按模板 | 正文用稳定的键，由引用命令与样式渲染 |
| 作者 | 姓名次序按原件，常用模板列前三位后加等或 et al. | 姓与首字母，20 人内全列，超过 20 人列前 19 位与末位 | 首字母与姓，截断依模板和正式指南核对 | author 用 and 分隔，机构名保持整体 |
| 题名 | 保留副题、原文和可核别名，依约定加类型标识 | 文章与独立著作区分斜体，按规则审校句式大小写 | 文章与会议稿题名通常加引号，期刊名按要求缩写 | title 及必要的大小写保护 |
| 期刊 | [J]，刊名、年、卷（期）和页或电子定位符 | 刊名和卷斜体，期号括号，页段或 Article 加文章号 | 刊名、vol.、no.、pp. 或 Art. no. | journal、year、volume、number、pages、eid |
| 会议 | 区分会议论文、论文集和网络载体，查会议名称和出版事实 | 会议报告与已出版论文集适用各自模板 | 根据正式指南用 in Proc. 等范式，再核对年份、页段与所在地 | inproceedings、booktitle、organization、pages |
| 学位 | [D]，学校、出版地、年按能证明的字段著录 | 明确学位类别、机构及数据库或存档位置 | 按论文种类和学校地点核查 | phdthesis、mastersthesis 或保留未知学位类型的 misc，school |
| 预印本 | 可按电子资源模板给出仓库、版本、标识和预印本明示 | 加 [Preprint]，指向仓库和实际版本 | 在仓库条目标注预印本及定位 | misc、eprint、archivePrefix、note、url |
| 工程文档与图书 | 按报告、标准、网络资料或图书使用适用类型标识 | 核对机构、文档版本、日期和发布方 | 使用报告或手册模板，核对报告编号和发布方 | techreport、manual、book 等按实际类型，保留机构或发布者 |
| 页量 | 原页范围、文章号、引述页码分开 | 页段使用连接号，正文引述页码只指引句者所在页 | 区分 p.、pp. 与文章号 | 页范围双连字符，文章号按样式支持 |
| 标识 | DOI 或访问定位按用户的模板，卷期事实以出版材料为准 | DOI 用 https://doi.org/ 形式，URL 尾部避免附加句号 | DOI 及在线资料字段依刊物指南 | doi 保留裸标识，url 独立 |
| 缺项 | 用模板容许的省略或明确占位，记录待查字段 | 确无日期时可按指南用 n.d.，先区分缺失与核查失败 | 核对给定模板的字段要求，登记已查范围 | 省略未知字段，原始值和冲突留审校记录 |

- 按文献类别选 APA 7 模板，分别核对期刊文、预印本、已发表学位论文及报告。[APA Style 引文示例](https://apastyle.apa.org/style-grammar-guidelines/references/examples/)
- IEEE 的期刊、会议、报告、预印本与在线资料有不同模板，常见序号与题录格式在参考指南中列出。[IEEE Author Center 编辑手册与参考文献指南](https://journals.ieeeauthorcenter.ieee.org/your-role-in-article-production/ieee-editorial-style-manual/)
- BibTeX 的字段可原样保留供下游样式消费，最终呈现取决于 .bst、BibLaTeX 或期刊模板。[BibTeX 基础文档](https://www.ctan.org/tex-archive/biblio/bibtex/base?lang=en)

## 审稿人工作单

先以段号和句内范围定位原稿。唯一定位至少应让第二位读者能独立找到需修订的一句话。每个检查项可使用下列字段，具体 JSON 形状遵照案例契约。

| 记录 | 抄取或判定 |
| --- | --- |
| 目标位置 | 文件、章节、段或行号、句内短片段，必要时给图表 ID 或脚注锚点 |
| 原断言 | 主语、关系、比较对象、数值口径、条件、时间及不确定性 |
| 候选和角色 | 稳定键与旧号，标记其是原始结果、方法来源、相关工作、反证或转引 |
| 可重现定位 | source_id、实际文件 SHA-256、页或结构锚点、表的行和列、版本 |
| 对照结论 | 明确说出哪些部分得到直接支持，哪些部分需要推导，哪里存在冲突 |
| 缺口 | 未报告、访问失败、识别不清、版本冲突或需作者确认，记录已核材料 |
| 改稿动作 | 插入、移动、替换、删去、保留、收窄；给出原句和最终短句 |
| 最终回链 | 新位置、新显示标记、对应稳定键、适用证据状态、书目行 |

一段有三项证据时可建立三个记录并共用同一段号。行文使用「该条件下」「在该数据集上」等可回查限定。对改写后的数值先读表下注释，再按单位和对照方式复算；记录推算和起始数，不把推算标成原文直接报告。

引用规范核查关注同一篇文章的题名、年份和载体一致性。实质核查关注该版本的原文和精确定位。在线 DOI 查询可记录请求的标识、获取的出版页、核对过的字段与时间；无法解析、无权查看与解析至不相干记录各有不同结果。

老编号因同章多篇合并而映到同一键时，要逐处确认其定位仍有效。若老编号在两个独立章都为 [2]，以章节加旧号查映射，最后按任务规定选择通篇或分章重新编码。对图表、公式、脚注自身编号先圈定其范围，避免误当引文。

把跳号、孤引、缺项和疑似重复先当作定位线索。期刊允许的缺期、文章号、单独的保留书目和 LaTeX nocite 均可合理存在；确认稿件规则和结果记录后再处理。
