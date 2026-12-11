"""Build a deterministic, extractive academic storyboard from actual source text."""

from collections import Counter, defaultdict
import csv
from dataclasses import dataclass
from pathlib import Path
import re
from urllib.parse import unquote

from assets import resolve_input
from layout import FIGURE_REF, figure_refs


SECTION = {
    "abstract": r"abstract|summary|摘要|概述",
    "problem": r"introduction|background|motivation|objectives?|research questions?|problem(?: statement)?|questions?|引言|绪论|背景|研究问题|动机|研究目的|目标",
    "methods": r"(?:materials? and )?methods?|methodology|approach|architecture|(?:study|experimental) design|methods and materials|材料与方法|研究方法|方法|技术路线|系统架构|实验设计",
    "results": r"results?(?: and discussion)?|experiments?|evaluation|findings|performance|结果(?:与讨论)?|实验结果|实验|实证|评估|主要发现",
    "ablation": r"ablation(?: study| studies| analysis)?|sensitivity analysis|消融(?:实验|分析)?|敏感性分析",
    "limitations": r"limitations?|discussion|scope|threats to validity|future work|局限(?:性)?|讨论|适用范围|展望",
    "conclusion": r"conclusions?|concluding remarks|takeaways?|结论|总结",
    "stop": r"references|bibliography|acknowledg(?:e)?ments?|参考文献|致谢",
}
SECTION_PATTERNS = {role: re.compile(rf"^(?:{names})(?:$|(?:[:：]\s*|\.\s+)(.*)|\s+\S.*)", re.I)
                    for role, names in SECTION.items()}
NUMBERING = re.compile(r"^\s*(?:\d+(?:\.\d+)*[.)]?|[IVXLCDM]+[.)]|[一二三四五六七八九十]+[、.])\s+", re.I)
NUMERIC = re.compile(r"(?<![\w.])[−+\-]?\d+(?:\.\d+)?")
MEASURE = re.compile(r"(?<![\w.])[−+\-]?\d+(?:\.\d+)?\s?"
                     r"(?:%|％|°[CF]|(?:percentage points?|mg|[μµ]g|[μµ]m|mm|cm|km|Hz|[kMG]Hz|kPa|ms|mL|kg)\b)")
SENTENCE = re.compile(r"(?<=[!?])\s+|(?<!\b[A-Za-z]\.)(?<!\bal\.)(?<!\b[Ff]ig\.)(?<!\b[Ee]q\.)"
                      r"(?<!\b[Mm]r\.)(?<=[.])\s+(?=[A-Z\d“\"(])|(?<=[。！？；])")
CAPTION_PREFIX = re.compile(r"^(?:\!\[)?(?:\*\*|__)?")
MARKDOWN_IMAGE = re.compile(r"^!\[([^\]]+)\]\(\s*(?:<([^>]+)>|([^\s)]+))")
CJK = re.compile(r"[\u3400-\u9fff]")
HINTS = {
    "problem": r"\b(?:whether|aim|objective|investigat|challenge|question|gap|lack|test if)\w*|研究目的|旨在|检验|问题|尚未",
    "methods": r"\b(?:we use|we develop|we propose|random|recruit|measure|assign|collect|train|compared|estimate|protocol|pipeline)\w*|采用|设计|使用|测量|采集|训练|提出|模型|随机",
    "results": r"\b(?:results? show|increase|decreas|reduc|improv|outperform|achiev|observ|compared|yield|recover)\w*|结果表明|发现|提高|降低|显著|达到|相比",
    "ablation": r"\b(?:ablat|sensitivit|without component)\w*|消融|移除模块|敏感性",
    "limitations": r"\b(?:limitation|single.batch|single.site|restricted to|limited to|not evaluate|future work|cannot general)\w*|局限|仅限|未评估|尚未|无法推广",
    "conclusion": r"\b(?:we conclude|overall|in summary|our findings suggest|in conclusion)\b|综上|结论|总之",
}
HINTS = {role: re.compile(pattern, re.I) for role, pattern in HINTS.items()}
ORDER = ("problem", "methods", "results", "ablation", "limitations", "conclusion")
EN = {
    "cover": ("Study overview", "Open with the study question, then distinguish the study design from its outcome."),
    "problem": ("Research question", "Explain the motivating gap and what comparison would address it."),
    "methods": ("Study design", "Walk through the order of the measurements or analysis. Define the comparison and unit before giving results."),
    "results": ("Key results", "Identify the condition and comparison before reading the reported values. Explain how the cited evidence supports this page’s claim."),
    "ablation": ("Ablation and sensitivity", "Identify the changed component and the fixed comparison conditions before interpreting the difference."),
    "limitations": ("Scope and limitations", "State the conditions under which the reported evidence applies and what a follow-up would need to test."),
    "conclusion": ("Conclusion", "Return to the opening question. State the supported takeaway with its qualification, then invite questions at the cited source."),
    "review": ("Evidence to verify", "Leave this point open and return to the source before presenting an unsupported claim."),
}
ZH = {
    "cover": ("研究概览", "先交代论文所问的问题，再区分研究设计和实验发现。"),
    "problem": ("研究问题", "交代现有缺口，并说明什么比较才能回答这个问题。"),
    "methods": ("研究设计", "按顺序讲解测量或分析步骤，先定义对照和计量单位，再引出结果。"),
    "results": ("关键结果", "先说明工况和比较对象，再读出数据，解释证据与本页主张之间的联系。"),
    "ablation": ("消融与敏感性", "先指出改变的组件和保持固定的条件，再解释观察到的差异。"),
    "limitations": ("适用范围与局限", "说清证据适用的条件，以及哪些问题需要后续验证。"),
    "conclusion": ("结论", "回到开场问题，带着原文限定条件陈述有依据的结论，并指向可复核的位置。"),
    "review": ("待核查证据", "暂缓陈述缺少依据的主张，回到原文补证后再讲解。"),
}


@dataclass(frozen=True)
class Passage:
    source_id: str
    location_type: str
    first: int
    last: int
    role: str
    section: str
    text: str
    label: str = ""

    def locator(self):
        span = f"{self.first}-{self.last}" if self.last != self.first else str(self.first)
        return ", ".join(part for part in (f"{self.location_type} {span}", self.section, self.label) if part)


def matching_heading(line, explicit=False):
    heading = NUMBERING.sub("", line).strip().strip("*_").strip()
    for role, expression in SECTION_PATTERNS.items():
        match = expression.fullmatch(heading)
        if not match:
            continue
        inline = match[1] or ""
        if inline:
            return role, heading[:-len(inline)].strip(" .:："), inline.strip()
        if explicit or len(heading) <= 72 and not re.search(r"[.!?。！？]", heading):
            return role, heading, ""
    return None


def caption_label(line):
    match = FIGURE_REF.match(CAPTION_PREFIX.sub("", line))
    return match[0] if match else ""


def clean_title(line):
    return re.sub(r"^#{1,6}\s+", "", line).strip()


def sentence_parts(text):
    # Sentence boundaries retain the source punctuation, decimals and unit tokens.
    start = 0
    for match in SENTENCE.finditer(text):
        end = match.start() if match[0].isspace() else match.end()
        part = text[start:end].strip()
        if part:
            yield part
        start = match.end()
    if text[start:].strip():
        yield text[start:].strip()


def paper_passages(source_id, material, declared_title=""):
    location_type = material["type"]
    lines = [(position, " ".join(line.split())) for position, chunk in material["locations"]
             for line in chunk.splitlines() or [""]]
    blocks, table_blocks, title = [], [], None
    role, heading = "abstract", ""
    pending, grid, grid_caption = [], [], None

    def flush():
        if pending:
            text = " ".join(line for _, line in pending)
            for sentence in sentence_parts(text):
                if len(sentence) >= 13:
                    blocks.append(Passage(source_id, location_type, pending[0][0], pending[-1][0],
                                          role, heading, sentence))
            pending.clear()

    def flush_grid():
        if grid:
            table_blocks.append((grid_caption, list(grid)))
            grid.clear()

    for position, line in lines:
        explicit = line.startswith("#")
        clean = clean_title(line)
        if not line:
            flush()
            flush_grid()
            continue
        as_heading = matching_heading(clean, explicit)
        title_minimum = 1 if line.startswith("# ") else 9
        if title is None and not heading and (not as_heading and not line.startswith("|")
                and title_minimum <= len(clean) <= 290
                and not re.match(r"(?:arxiv\b|https?://|doi[: ]|page \d|original article$|research article$)", clean, re.I)):
            title = Passage(source_id, location_type, position, position, "cover", "", clean)
            continue
        if line.startswith("|") and line.count("|") >= 2:
            flush()
            grid.append((position, line))
            continue
        flush_grid()
        if as_heading:
            flush()
            grid_caption = None
            role, heading, inline = as_heading
            if role == "stop":
                break
            if inline:
                pending.append((position, inline))
            continue
        label = caption_label(clean)
        if label:
            flush()
            caption = Passage(source_id, location_type, position, position,
                              role if role in {"methods", "results", "ablation"} else "results",
                              heading, clean, label)
            blocks.append(caption)
            grid_caption = caption if any(kind == "table" for kind, _ in figure_refs(label)) else None
            continue
        if explicit:
            flush()
            heading = clean
            grid_caption = None
            continue
        if pending and pending[-1][0] != position and (location_type != "pdf_page" or len(pending[-1][1]) < 30):
            flush()
        pending.append((position, line))
        grid_caption = None
    flush()
    flush_grid()
    wanted_title = " ".join(declared_title.split())
    if wanted_title:
        for position, chunk in material["locations"]:
            if wanted_title in " ".join(chunk.split()):
                title = Passage(source_id, location_type, position, position, "cover", "", wanted_title)
                break
    return title, list(dict.fromkeys(blocks)), table_blocks


def source_rank(source, material):
    role = source["role"]
    file = Path(material["path"])
    return (role in {"paper", "preprint"}, file.suffix.casefold() in {".pdf", ".docx"},
            min(source["bytes"], 2_000_000))


def score(passage, role):
    text = passage.text
    method_or_result = role in {"methods", "results", "ablation"}
    return (bool(HINTS[role].search(text)) if role in HINTS else False,
            method_or_result and bool(NUMERIC.search(text)), len(text) <= 125, not passage.label, -passage.first)


def figure_key(text):
    if not isinstance(text, str):
        return None
    label = re.sub(r"(?i)\b(fig(?:ure)?s?\.?|tables?)[_-]+(?=[A-Za-z]?\d)", r"\1 ", text)
    return next(figure_refs(label), None)


def labeled_visuals(ctx, captions, markdown_tables, mentioned):
    """Only pair files with an explicit label or a label-bearing filename."""
    indexed = defaultdict(list)
    explicitly_linked = defaultdict(set)
    source_paths = {source["source_id"]: path for path, source in ctx.inputs.items()}
    for key, caption in captions.items():
        link = MARKDOWN_IMAGE.match(caption.text)
        if not link:
            continue
        name = unquote(link[2] or link[3])
        if "://" in name or name.startswith("#"):
            continue
        try:
            actual = resolve_input(ctx.root, (source_paths[caption.source_id].parent / name).as_posix())
        except (ValueError, OSError) as exc:
            ctx.issues.append({"kind": "auto_figure_unavailable", "message": str(exc), "label": caption.label})
        else:
            if ctx.inputs.get(actual, {}).get("role") == "figure":
                explicitly_linked[actual].add(key)
    for path, source in ctx.inputs.items():
        if source["role"] != "figure" and path.suffix.casefold() not in {".csv", ".tsv"}:
            continue
        declared = figure_key(source.get("label"))
        labeled = (declared or figure_key(path.stem))
        linked = explicitly_linked[path]
        if linked and labeled and labeled not in linked:
            ctx.issues.append({"kind": "auto_visual_source_conflict", "message": "Source labels disagree with the paper link",
                               "path": source["path"]})
            continue
        for key in sorted(linked or ({labeled} if labeled else set())):
            if declared or key in mentioned:
                indexed[key].append((path, source))
    visuals = defaultdict(list)
    for key, matches in indexed.items():
        formats = defaultdict(list)
        for path, source in matches:
            formats[path.suffix.casefold()].append((path, source))
        raster = [item for ext in (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff") for item in formats[ext]]
        vectors = [item for ext in (".svg", ".emf", ".wmf") for item in formats[ext]]
        tabular = [*formats[".csv"], *formats[".tsv"]]
        caption = captions.get(key)
        label = caption.label if caption else f"{key[0].capitalize()} {key[1].upper()}"
        link = MARKDOWN_IMAGE.match(caption.text) if caption else None
        detail = link[1] if link else caption.text if caption else ""
        if (len(raster) > 1 and len({entry["sha256"] for _, entry in raster}) > 1 or len(vectors) > 1
                or len(tabular) > 1 or bool(tabular) and bool(raster or vectors)):
            ctx.issues.append({"kind": "auto_visual_source_conflict", "message": f"Multiple source files claim {label}",
                               "paths": [source["path"] for _, source in matches]})
            continue
        if tabular:
            path, source = tabular[0]
            try:
                with path.open(encoding="utf-8-sig", newline="") as stream:
                    rows = list(csv.reader(stream, delimiter="\t" if path.suffix.casefold() == ".tsv" else ",", strict=True))
            except (OSError, UnicodeError, csv.Error) as exc:
                ctx.issues.append({"kind": "auto_table_unavailable", "message": str(exc), "path": source["path"]})
                continue
            if rows and 1 <= len(rows[0]) <= 5 and all(len(row) == len(rows[0]) for row in rows):
                selection = rows[:7]
                locator = f"{label}, rows 1-{len(selection)} in {source['path']}"
                notes = [f"{label}: {len(selection)} of {len(rows)} records shown, including the heading."] if len(selection) < len(rows) else []
                visuals[key].append(("tables", {"label": label, "caption": detail, "rows": selection},
                                     [(source["source_id"], locator)], notes))
            else:
                ctx.issues.append({"kind": "auto_table_unavailable", "message": "Table columns require manual selection",
                                   "path": source["path"]})
        elif raster or vectors:
            selected = vectors[0] if vectors else raster[0]
            source = selected[1]
            spec = {"label": label, "caption": detail, "path": source["path"]}
            proofs = [(source["source_id"], f"{label}, embedded asset {source['path']}")]
            if vectors and raster:
                fallback = raster[0][1]
                spec["fallback_path"] = fallback["path"]
                proofs.append((fallback["source_id"], f"{label}, raster fallback {fallback['path']}"))
            visuals[key].append(("figures", spec, proofs, []))
    for caption, grid in markdown_tables:
        if not caption:
            continue
        key = figure_key(caption.label)
        rows = [[cell.strip().replace(r"\|", "|") for cell in re.split(r"(?<!\\)\|", line.strip("|"))] for _, line in grid]
        rows = [row for row in rows if not all(re.fullmatch(r":?-+:?", cell) for cell in row)]
        if rows and 1 <= len(rows[0]) <= 5 and all(len(row) == len(rows[0]) for row in rows):
            if visuals.get(key):
                continue
            selection = rows[:7]
            first, last = grid[0][0], grid[min(len(grid), len(selection) + 1) - 1][0]
            span = f"{first}-{last}" if first != last else str(first)
            locator = f"{caption.location_type} {span}, {caption.label}"
            notes = [f"{caption.label}: {len(selection)} of {len(rows)} records shown, including the heading."] if len(selection) < len(rows) else []
            visuals[key].append(("tables", {"label": caption.label, "caption": caption.text, "rows": selection},
                                 [(caption.source_id, locator)], notes))
    return visuals


def page_groups(count, pools):
    """Keep the main argument in order and reserve separate evidence pages when space permits."""
    small = {1: [list(ORDER)], 2: [[], list(ORDER)],
             3: [[], ["problem", "methods"], ["results", "ablation", "limitations", "conclusion"]],
             4: [[], ["problem", "methods"], ["results", "ablation"], ["limitations", "conclusion"]],
             5: [[], ["problem"], ["methods"], ["results", "ablation"], ["limitations", "conclusion"]]}
    if count in small:
        return small[count]
    groups = [[], ["problem"], ["methods"], ["results"], ["limitations"], ["conclusion"]]
    if count > 6 and pools["ablation"]:
        groups.insert(-2, ["ablation"])
    elif pools["ablation"]:
        groups[-2].append("ablation")
    next_roles = ["results", "methods", "results", "limitations", "problem", "ablation", "conclusion"]
    while len(groups) < count:
        planned = {role: sum(group.count(role) for group in groups) for role in ORDER}
        candidate = next((role for role in next_roles if len(pools[role]) > planned[role]), None)
        if candidate is None:
            break
        index = max((index for index, group in enumerate(groups) if candidate in group), default=len(groups) - 2)
        groups.insert(index + 1, [candidate])
    return groups


def auto_plan(ctx):
    constraints = ctx.constraints
    exact, upper = constraints.get("slide_count"), constraints.get("max_slides")
    minimum = constraints.get("min_slides", 1)
    count = exact or max(minimum, min(8, upper or 8))
    if not 1 <= count <= 150:
        raise ValueError("Requested slide count is outside supported bounds")
    evidence, evidence_keys, slides = [], {}, []
    source_lookup = {source["source_id"]: source for source in ctx.sources}
    papers = [(source_id, material) for source_id, material in ctx.texts().items()
              if Path(material["path"]).suffix.casefold() in {".pdf", ".docx", ".md", ".txt"}
              and source_lookup[source_id]["role"] != "outline"]
    requested = str(constraints.get("language") or "").casefold()
    chinese = requested.startswith("zh") or requested in {"中文", "chinese", "mandarin", "simplified chinese"}
    if papers:
        source_id, material = max(papers, key=lambda pair: source_rank(source_lookup[pair[0]], pair[1]))
        title, passages, markdown_tables = paper_passages(source_id, material, source_lookup[source_id].get("title", ""))
        captions = {figure_key(part.label): part for part in reversed(passages) if part.label}
        if title is None:
            path = Path(material["path"])
            title = Passage(source_id, material["type"], 1, 1, "cover", "", path.stem)
            title_unverified = True
        else:
            title_unverified = False
        plain = title.text + " ".join(part.text for part in passages[:8])
        source_chinese = len(CJK.findall(plain)) > len(plain) * 0.2
        if not requested and source_chinese:
            chinese = True
        requested_english = requested.startswith("en") or requested == "english"
        if requested_english and source_chinese or chinese and not source_chinese:
            ctx.issues.append({"kind": "auto_language_requires_review",
                               "message": "The source language differs from the requested deck language. Quotations preserve the source wording."})
    else:
        source_id, title, passages, markdown_tables, captions = None, None, [], [], {}
        title_unverified = True
    terms = ZH if chinese else EN
    pools, abstract_pools = defaultdict(list), defaultdict(list)
    for part in passages:
        if part.role in ORDER:
            pools[part.role].append(part)
        elif part.role == "abstract":
            for role, hints in HINTS.items():
                if hints.search(part.text):
                    abstract_pools[role].append(part)
    for role in ORDER:
        if not pools[role]:
            pools[role] = abstract_pools[role]
        pools[role].sort(key=lambda part: score(part, role), reverse=True)
    mentioned = {ref for part in passages for ref in figure_refs(part.text)}
    visuals = labeled_visuals(ctx, captions, markdown_tables, mentioned)
    groups = page_groups(count, pools)
    wanted = exact or minimum
    groups.extend([["review"]] * max(0, wanted - len(groups)))
    used_passages, used_visuals = set(), set()
    remaining_roles = Counter(role for group in groups for role in group)

    def cite(src, locator, excerpt=None, *, status="observed_fact", label=None, scope=None):
        key = (src, locator, excerpt, status, label, scope)
        if key not in evidence_keys:
            ident = f"auto-e{len(evidence) + 1:03d}"
            extra = {name: item for name, item in (("excerpt", excerpt), ("label", label), ("scope", scope)) if item}
            evidence.append({"evidence_id": ident, "source_id": src, "locator": locator, "status": status, **extra})
            evidence_keys[key] = ident
        return evidence_keys[key]

    def cite_passage(part):
        return cite(part.source_id, part.locator(), part.text, label=part.label)

    def record_gap(slide, role):
        gap = f"未定位有依据的{terms[role][0]}。" if chinese else f"Source coverage for {terms[role][0].lower()} remains to be verified."
        slide["notes"].append(gap)
        slide["evidence_ids"].append(cite(source_id, f"Source section search: {role}", status="unverified_or_missing", scope=role))

    for number, group in enumerate(groups, 1):
        role = "cover" if number == 1 else group[0]
        slide = {"slide_id": f"auto-s{number:03d}", "role": role, "title": terms[role][0],
                 "bullets": [], "notes": [terms[role][1]], "evidence_ids": [], "figures": [], "tables": []}
        if number == 1:
            if title and not title_unverified:
                slide["title"] = title.text
                slide["claim"] = title.text
                slide["evidence_ids"].append(cite_passage(title))
            else:
                record_gap(slide, role)
            if constraints.get("audience"):
                slide["notes"].append(("汇报对象 " if chinese else "Audience guidance for ") + constraints["audience"])
        selected = []
        for category in group:
            remaining_roles[category] -= 1
            available = [part for part in pools[category] if part not in used_passages]
            primary = available[0] if available else None
            if primary is None and category == "conclusion" and pools["results"]:
                # A recap of a reported result preserves the original qualification.
                primary = pools["results"][0]
            if primary is None:
                if category != "ablation":
                    record_gap(slide, category)
                continue
            selected.append(primary)
            used_passages.add(primary)
            if len(group) == 1 and len(available) > 1 + remaining_roles[category]:
                support = next((part for part in available[1:] if part.section == primary.section and len(part.text) <= 250), None)
                if support:
                    selected.append(support)
                    used_passages.add(support)
        if number != 1 and selected:
            lead = selected[0].text
            if len(lead) <= (52 if len(CJK.findall(lead)) > len(lead) * .2 else 105):
                slide["title"] = lead
            slide["claim"] = lead
        displayed = selected if number == 1 else selected[1:]
        slide["bullets"] = [part.text for part in displayed[:2]]
        if len(displayed) > 2:
            slide["notes"].extend(part.text for part in displayed[2:])
        slide["evidence_ids"].extend(cite_passage(part) for part in selected)
        if selected:
            locator = selected[0].locator()
            quantities = list(dict.fromkeys(match[0] for part in selected for match in MEASURE.finditer(part.text)))
            if quantities and role in {"methods", "results", "ablation"}:
                detail = "、".join(quantities[:4]) if chinese else ", ".join(quantities[:4])
                slide["notes"].append(f"解释 {detail} 的报告口径，追问时回到 {locator}。" if chinese else
                                      f"Explain how the source defines {detail}. For questions, open {locator}.")
            else:
                slide["notes"].append(f"追问时回到 {locator}。" if chinese else f"For questions, open {locator}.")
        for part in selected:
            for reference in figure_refs(part.text):
                caption = captions.get(reference)
                if caption:
                    slide["evidence_ids"].append(cite_passage(caption))
        eligible_roles = set(group) & {"methods", "results", "ablation"}
        if eligible_roles:
            ordered_keys = list(dict.fromkeys([*(ref for part in selected for ref in figure_refs(part.text)), *visuals]))
            for ref in ordered_keys:
                caption = captions.get(ref)
                belongs = (caption is None and "results" in eligible_roles or
                           caption is not None and caption.role in eligible_roles)
                if ref in used_visuals or not belongs or not visuals.get(ref):
                    continue
                field, data, proofs, remarks = visuals[ref][0]
                slide[field].append(data)
                slide["evidence_ids"].extend(cite(src, locator, label=data["label"]) for src, locator in proofs)
                if caption:
                    slide["evidence_ids"].append(cite_passage(caption))
                slide["notes"].extend(remarks)
                used_visuals.add(ref)
                if len(slide["figures"]) + len(slide["tables"]) == 2:
                    break
        slide["evidence_ids"] = list(dict.fromkeys(slide["evidence_ids"]))
        slides.append(slide)
    return {"slides": slides, "evidence_map": evidence, "lock_slide_count": False,
            **({"language": "zh-CN"} if chinese and not requested else {})}
