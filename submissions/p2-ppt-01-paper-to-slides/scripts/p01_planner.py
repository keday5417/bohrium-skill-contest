"""Assemble a source-grounded slide plan without changing reported facts."""

import json
import posixpath
import re
import unicodedata
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit

from p01_ingest import folded_text, physical_pages, source_window


OBSERVED = "observed_fact"
INFERENCE = "inference"
MISSING = "unverified_or_missing"

LABEL = re.compile(
    r"(?<![A-Za-z])(?P<kind>fig(?:ure)?\.?|tab(?:le)?\.?|图|表)"
    r"[\s._-]*(?P<number>[A-Z]?\d+(?:[.-]\d+)*(?:[a-z](?![a-z]))?)",
    re.IGNORECASE,
)
IMAGE = re.compile(r'!\[([^\]]*)\]\(\s*(?:<([^>]+)>|([^\s)]+))(?:\s+["\'][^"\']*["\'])?\s*\)')
IMAGE_PATH = re.compile(r"(?<![\w./-])([\w./-]+\.(?:png|jpe?g|svg))(?![\w.])", re.I)
CJK = re.compile(r"[\u3400-\u9fff]")
HEADING_INDEX = re.compile(r"^\s*(?:\d+(?:\.\d+)*\.?\s+|[IVX]{1,5}\.\s+|第\s*[一二三四五六七八九十\d]+\s*[章节]\s*)")
SENTENCE_BREAK = re.compile(r"(?<=[。！？])\s*|(?<=[!?])\s+|(?<!\d\.)(?<=\.)\s+(?=[A-Z\"“])")
UNITS = (
    r"%|％|percentage points?|pp\b|个百分点|milliseconds?\b|seconds?\b|minutes?\b|hours?\b|"
    r"ms\b|μs\b|µs\b|ns\b|s\b|min\b|h\b|°\s*[CF]\b|℃|°|dB\b|[kMG]?Hz\b|"
    r"[μµmck]?m[²³23]?\b|[μµmk]?g\b|[μµm]?L\b|(?:[KMG]i?)?B\b|"
    r"[kM]?Pa\b|W\b|kWh\b|mV\b|V\b|mA\b|A\b|mol(?:/L)?\b|[μµm]?M\b|"
    r"[kM]?bps\b|fps\b|tokens(?:/s)?\b|samples?\b|participants?\b|"
    r"倍|毫秒|秒|分钟|克|米|样本|名受试者"
)
NUMBER = r"[+\-−]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[Ee][+\-]?\d+)?"
QUANTITY = re.compile(rf"(?<![A-Za-z\d.,])(?P<value>{NUMBER})(?:\s*(?:±|–|〜|~|to)\s*{NUMBER})?\s*(?P<unit>{UNITS})(?![A-Za-z])")
METRICS = {
    "accuracy": r"\baccuracy\b|准确率|准确度",
    "top-1 accuracy": r"\btop[\s-]?1(?:\s+accuracy)?\b|一阶准确率",
    "top-5 accuracy": r"\btop[\s-]?5(?:\s+accuracy)?\b|五阶准确率",
    "precision": r"\bprecision\b|精确率|查准率",
    "recall": r"\brecall\b|召回率|查全率",
    "f1": r"\bf[\s-]?1(?:[\s-]score)?\b|F1分数",
    "auc": r"\b(?:auroc|roc[\s-]?auc|auc)\b|曲线下面积",
    "auprc": r"\b(?:auprc|pr[\s-]?auc)\b",
    "retrieval": r"\brecall@\d+\b|检索召回率",
    "latency": r"\b(?:latenc(?:y|ies)|response time)\b|延迟|响应时长",
    "sensitivity": r"\bsensitivity\b|灵敏度",
    "specificity": r"\bspecificity\b|特异度",
    "error": r"\b(?:error rate|error)\b|误差|错误率",
    "throughput": r"\bthroughput\b|吞吐量",
    "energy": r"\benergy(?: consumption)?\b|能耗",
    "loss": r"\bloss\b|损失值",
}
METRIC_PATTERNS = {name: re.compile(pattern, re.I) for name, pattern in METRICS.items()}
ROLE_PATTERN = {
    "problem": r"intro(?:duction)?|motivation|background|problem|objective|rationale|research question|引言|绪论|(?:研究)?背景(?:与动机)?|动机|研究问题|研究目的(?:与意义)?",
    "method": r"(?:materials? (?:and|&) )?methods?|methodology|approach|architecture|protocol|experimental setup|implementation|study design|(?:(?:材料|数据)与|研究|实验|试验)?方法|模型|(?:系统)?架构|试验设计|实验设置|研究设计",
    "results": r"(?:experimental |main |key )?results?|findings?|evaluation|experiments?|performance|observations?|(?:实验|试验|研究|主要)?结果(?:与(?:分析|讨论))?|主要发现|实验|性能|(?:结果|性能)?评估",
    "limits": r"limitations?|ablation(?: study)?|sensitivity analysis|robustness|threats to validity|error analysis|scope|discussion|局限(?:性)?|消融(?:实验)?|敏感性(?:分析)?|鲁棒性|适用边界|边界|讨论",
    "closing": r"conclusions?|concluding remarks|summary and outlook|takeaways?|(?:研究)?结论(?:与展望)?|总结(?:与展望)?|展望",
    "prior": r"related work(?:s)?|literature review|previous work|prior work|参考工作|相关工作|文献综述",
    "abstract": r"abstract|summary|摘要",
    "references": r"references|bibliography|acknowledg(?:e)?ments?|参考文献|致谢",
}
ROLE_WORDS = {k: re.compile(r"^(?:" + v + r")(?:$|[\s:：—–-])", re.I) for k, v in ROLE_PATTERN.items()}
PRIOR = re.compile(r"\b(?:prior|previous|published|external|historical) (?:work|study|studies|results?|baseline)|\bet al\.|\baccording to .{1,45}\(\d{4}\)|前人|既往|先前研究|此前研究", re.I)
SCHEMATIC = re.compile(r"\bschematic\b|\billustrative\b|\bconcept(?:ual)? diagram\b|\bmock(?:up)?\b|示意|概念图", re.I)
SIMULATION = re.compile(r"\bsimulat(?:e[ds]?|ion)\b|模拟数据|仿真实验", re.I)
CAPTION_VERB = re.compile(r"^\s+(?:is|are|was|were|shows?|reports?|gives?|compares?|summari[sz]es?|illustrates?|depicts?|lists?|presents?)\b|^\s*(?:显示|报告|列出|表明|呈现|展示|给出)", re.I)
LIMIT_SIGNAL = re.compile(r"\blimit(?:ed|ation|ations)?\b|generaliz|ablation|only tested|remains unknown|局限|仅在|仅限|消融|有待验证|尚未验证", re.I)
BOUNDARY = re.compile(
    r"\b(?:limitations?|limited to|restricted to|only (?:one|a single|tested|evaluated|valid)|"
    r"not (?:tested|evaluated|validated|generaliz\w*)|remains? (?:unknown|unverified)|outside the evaluation|"
    r"(?:tested|evaluated|validated) only|cannot be generalized|did not (?:test|evaluate|assess))\b"
    r"|局限|仅在|仅限|只适用|尚未|未验证|无法推广|不能外推|适用范围", re.I)
COMPARISON = re.compile(
    r"\b(?:baseline|versus|vs|compared (?:with|to)|outperform\w*|relative to|from .{1,35} to)\b"
    r"|基线|相比|对照|优于|相较|从.{1,20}至", re.I)
METHOD_SIGNAL = re.compile(r"\b(?:we|this work|the study)\s+(?:propos|introduc|develop|us|implement|design|train|measur)|提出|采用|设计|构建|训练", re.I)
RESULT_SIGNAL = re.compile(r"\b(?:achiev|yield|outperform|result|increas|decreas|reduc|obtain|observ|demonstrat|improv)\w*|提高|降低|达到|结果表明|观察到", re.I)
PROBLEM_SIGNAL = re.compile(r"\b(?:problem|challenge|bottleneck|need|remain|gap|address|hinder|lack)\w*|难题|问题|挑战|不足|缺乏|受限", re.I)
CLOSING_SIGNAL = re.compile(r"\b(?:conclu|suggest|implicat|indicat)\w*|综上|这一结果表明|这表明|由此可见", re.I)


COPY = {
    "en": {
        "cover": ("Research presentation", "Open by naming the question and why this audience should care. Save the outcome for the results.", "bibliographic identity and study scope"),
        "problem": ("Research question and motivation", "State the obstacle before introducing the approach. Give the audience a reason to compare against the current practice.", "the scope of the motivating problem"),
        "method": ("Study design and method", "Walk through what enters the approach, what changes, and what is measured. Carry the measurement into the next page.", "workflow assumptions and measurement design"),
        "results": ("Key results", "Name the cohort, comparator and metric before interpreting the values. Pause so the audience can inspect the evidence.", "the comparator, denominator, or reported metric"),
        "limits": ("Limits and scope", "Pause on the boundary that changes how far this finding can be applied. Invite questions about a different setting.", "the observed scope and unresolved conditions"),
        "closing": ("Conclusion", "Return to the opening question and connect the method to the strongest supported answer. Offer the exact locator during discussion.", "the support for the closing statement"),
        "qa": ("Discussion and Q&A", "Invite a question about assumptions, evaluation, or transfer. Use the cited passage to orient the follow-up.", "the source passage behind the discussion"),
        "unavailable": "Source evidence unavailable or unresolved",
        "time": "Time",
        "question": "If asked about",
        "check": "check",
        "unresolved": "Keep this claim open until the supporting material has been checked.",
        "conflict": "Sources report conflicting measurements",
        "source": "Source",
        "discussion": "Discussion prompt",
    },
    "zh": {
        "cover": ("学术汇报", "先交代研究对象和问题，把核心结果留到证据页再展开。", "论文版本与研究范围"),
        "problem": ("研究问题与动机", "先交代已有做法在哪种场景受限，让听众理解为什么需要进行这项研究。", "问题的适用场景"),
        "method": ("研究设计与方法", "按输入、处理和测量三步口头说明，用测量项衔接结果页。", "方法假设与测量设计"),
        "results": ("关键结果", "口头先交代比较对象、样本及度量口径，停顿后请听众观察证据。", "比较对象、分母与指标"),
        "limits": ("局限与适用边界", "提示影响外推的条件，并邀请听众讨论条件变化后还需要哪些证据。", "已测范围与待查条件"),
        "closing": ("研究结论", "回扣开场的问题，说明证据支持到什么程度，再把细节留给问答。", "结论背后的研究证据"),
        "qa": ("讨论与问答", "邀请听众从假设、评价或外推中选一个追问，回到材料的具体位置展开。", "讨论所依据的原文"),
        "unavailable": "材料缺失或证据待核查",
        "time": "讲时",
        "question": "被问及",
        "check": "可查",
        "unresolved": "在核对支持材料前保留判断。",
        "conflict": "来源报告的测量值存在冲突",
        "source": "来源",
        "discussion": "讨论提示",
    },
}


def references(text):
    """Return stable figure/table identifiers without changing source excerpts."""
    labels = []
    for found in LABEL.finditer(text or ""):
        kind = found["kind"].lower()
        label = ("Figure " if kind.startswith("fig") or kind == "图" else "Table ") + found["number"].upper()
        if label not in labels:
            labels.append(label)
    return labels


def normalize(text):
    return re.sub(r"\W+", " ", unicodedata.normalize("NFKC", text).lower()).strip()


def tidy(text):
    cleaned = IMAGE.sub("", text)
    cleaned = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", cleaned)
    cleaned = re.sub(r"^\s*(?:[-+*]\s+|>\s*)", "", cleaned)
    cleaned = re.sub(r"(?<!\w)(\*{1,2}|\x60|_)([^*\x60_]+)\1(?!\w)", r"\2", cleaned)
    return " ".join(cleaned.split()).strip()


def role_for(heading):
    heading = HEADING_INDEX.sub("", heading).strip()
    return next((role for role, pattern in ROLE_WORDS.items() if pattern.match(heading)), None)


def inferred_roles(sentence):
    pairs = (
        (LIMIT_SIGNAL, "limits"),
        (METHOD_SIGNAL, "method"),
        (RESULT_SIGNAL, "results"),
        (PROBLEM_SIGNAL, "problem"),
        (CLOSING_SIGNAL, "closing"),
    )
    return [role for signal, role in pairs if signal.search(sentence)]


def make_atom(source, locator, text, role=None, *, raw=None, paragraph=None):
    return {
        "source_id": source["source_id"],
        "path": source["path"],
        "source_role": source.get("role"),
        "locator": locator,
        "text": text,
        "raw": text if raw is None else raw,
        "role": role,
        "paragraph": paragraph,
    }


def json_leaves(value, path="$"):
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from json_leaves(item, f"{path}[{index}]")
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from json_leaves(item, f"{path}.{key}")


def document_groups(source):
    """Yield paragraphs with original line/page or JSON-path locators."""
    text = source.get("text") or ""
    if PurePosixPath(source["path"]).suffix.lower() == ".json":
        try:
            value = json.loads(text)
        except ValueError:
            value = None
        if value is not None:
            for pointer, item in json_leaves(value):
                headings = [part.split("[", 1)[0].replace("_", " ") for part in pointer.split(".")[1:]]
                heading = next((part for part in reversed(headings) if role_for(part)), headings[-1] if headings else "")
                yield pointer, heading, item
            return

    words = []
    line_first, line_last, page = 0, 0, 1
    heading = ""
    markdown = PurePosixPath(source["path"]).suffix.lower() == ".md"

    def locator():
        prefix = f"page {page}, " if source["kind"] == "pdf" else ""
        lines = f"line {line_first}" if line_first == line_last else f"lines {line_first}–{line_last}"
        return prefix + lines

    fence = None
    for page_number, (_, lines) in enumerate(physical_pages(source), 1):
        if words:
            yield locator(), heading, " ".join(words)
            words = []
        page = page_number
        for line_number, raw in enumerate(lines, 1):
            line = raw.strip()
            if re.match(r"^(?:\x60{3,}|~{3,})", line):
                if words:
                    yield locator(), heading, " ".join(words)
                    words = []
                marker = line[0]
                if fence is None:
                    fence = marker
                elif fence == marker:
                    fence = None
                continue
            if fence:
                continue
            md_head = re.match(r"^#{1,6}\s+(.+?)(?:\s+#+)?$", line)
            plain_head = bool(line and len(line) <= 75 and role_for(line) and (
                not markdown or re.fullmatch(r"[\w .&-/]+", line) or line.endswith((":", "："))
            ) and not re.search(r"[.!?。！？]$", line))
            discrete = bool(re.match(r"^[-*+]\s+|^\|", line) or LABEL.match(line) or IMAGE.match(line))
            label = f"page {page}, line {line_number}" if source["kind"] == "pdf" else f"line {line_number}"
            if (not line or md_head or plain_head or discrete) and words:
                yield locator(), heading, " ".join(words)
                words = []
            if md_head or plain_head:
                heading = tidy(md_head[1] if md_head else line).rstrip(":：")
                yield label, heading, ""
            elif discrete:
                yield label, heading, line
            elif line:
                if not words:
                    line_first = line_number
                line_last = line_number
                words.append(line)
    if words:
        yield locator(), heading, " ".join(words)


def spans(text):
    for match in QUANTITY.finditer(LABEL.sub(" ", text)):
        yield {
            "value": match["value"],
            "unit": match["unit"],
            "reported": match[0],
        }


def metrics_in(text):
    found = {}
    for metric, pattern in METRIC_PATTERNS.items():
        for match in pattern.finditer(text):
            found[metric] = match.span()
    for generic, specific in (
        ("accuracy", "top-1 accuracy"), ("accuracy", "top-5 accuracy"), ("recall", "retrieval"),
    ):
        if specific in found:
            found.pop(generic, None)
    return found


def identify_table(rows):
    """Only compare explicitly reported nominal values with a known metric."""
    if len(rows) < 2:
        return []
    values = []
    for offset, row in enumerate(rows[1:], 2):
        for column, header in enumerate(rows[0]):
            if column >= len(row):
                continue
            text = row[column].strip()
            name = metrics_in(header)
            generic = normalize(header) in {"value", "score", "result", "mean", "数值", "结果"}
            if not name and generic:
                name = metrics_in(" ".join(row[:column]))
            if len(name) != 1:
                continue
            unit = re.search(rf"[\[(]\s*({UNITS})\s*[\])]", header)
            explicit_unit = re.fullmatch(rf"({NUMBER})\s*({UNITS})", text)
            if explicit_unit:
                value, unit_name = explicit_unit.groups()
            elif re.fullmatch(NUMBER, text):
                value, unit_name = text, unit[1] if unit else ""
            else:
                continue
            values.append({
                "metric": next(iter(name)),
                "unit": unit_name,
                "value": value,
                "row": offset,
                "column": column + 1,
                "context": " ".join(val for index, val in enumerate(row) if index != column),
            })
    return values


def table_quantities(rows):
    """Preserve visible numbers and their header units, including domain-specific labels."""
    metrics = {(item["row"], item["column"]): item for item in identify_table(rows)}
    quantities = []
    for row_number, row in enumerate(rows[1:], 2):
        for column_number, cell in enumerate(row, 1):
            value = cell.strip()
            coordinates = {"row": row_number, "column": column_number}
            known_metric = metrics.get((row_number, column_number))
            if known_metric:
                quantities.append({**known_metric, "reported": value})
                continue
            header = rows[0][column_number - 1] if column_number <= len(rows[0]) else ""
            header_unit = re.search(r"[\[(]([^\])]{1,32})[\])]\s*$", header)
            if re.fullmatch(NUMBER, value):
                quantities.append({"value": value, "unit": header_unit[1] if header_unit else "",
                                   "reported": value, **coordinates})
            else:
                quantities.extend({**item, **coordinates} for item in spans(value))
    return quantities


def source_origin(text, role):
    if SCHEMATIC.search(text):
        return "illustrative"
    if role == "prior" or PRIOR.search(text):
        return "prior_work"
    if SIMULATION.search(text):
        return "simulation"
    if role in {"method", "results", "limits", "closing"}:
        return "this_study"
    return "not_established"


def issue(code, message, **extra):
    return {"code": code, "message": message, **extra}


def usable_source(source):
    path = PurePosixPath(source["path"])
    return (
        source.get("kind") in {"text", "pdf"}
        and path.name.lower() not in {"case.json", "task.md"}
        and source.get("role") not in {"instructions", "template", "starting_deck", "task", "case"}
        and bool((source.get("text") or "").strip())
    )


def content_atoms(inventory):
    atoms, titles, links, captions, inline_tables = [], [], [], {}, []
    for source in filter(usable_source, inventory.get("sources", [])):
        subrole = None
        previous_table = None
        seen_content = False
        for location, heading, raw in document_groups(source):
            locator = f"{heading} · {location}" if heading else location
            section_role = role_for(heading)
            if not raw:
                if not seen_content and not section_role and len(heading) <= 240:
                    titles.append(make_atom(source, location, heading, "cover"))
                    seen_content = True
                subrole = section_role or subrole
                previous_table = None
                continue
            group_role = "prior" if source.get("role") in {"reference", "prior", "prior_work", "related_work"} else section_role or subrole
            if group_role == "references":
                continue
            if location.startswith("$.") and re.match(r"\$\.(?:paper_)?title$", location, re.I):
                titles.append(make_atom(source, location, tidy(raw), "cover"))
                continue
            if not seen_content and not heading:
                lead = tidy(raw)
                if 8 < len(lead) <= 150 and 2 <= len(lead.split()) <= 22 and not re.search(r"[.!?]$", lead):
                    titles.append(make_atom(source, location, lead, "cover", raw=raw))
                    seen_content = True
                    continue
            seen_content = True
            for match in IMAGE.finditer(raw):
                alt, url = match[1], match[2] or match[3]
                label = (references(alt) or references(url) or references(raw) or [None])[0]
                links.append((source, locator, url, label, tidy(alt)))
            line = tidy(raw)
            line_labels = references(line)
            starts_with_label = LABEL.match(line)
            if starts_with_label and line_labels and not CAPTION_VERB.match(line[starts_with_label.end():]):
                caption = make_atom(source, locator, line, group_role, raw=raw)
                captions.setdefault(line_labels[0], caption)
                if line_labels[0].startswith("Table "):
                    previous_table = (line_labels[0], caption)
                continue
            if raw.startswith("|") and raw.endswith("|"):
                parts = [cell.strip() for cell in raw.strip("|").split("|")]
                if previous_table and not all(re.fullmatch(r":?-{2,}:?", val) for val in parts):
                    table_label, caption = previous_table
                    if not inline_tables or (inline_tables[-1]["source_id"], inline_tables[-1]["label"]) != (source["source_id"], table_label):
                        inline_tables.append({
                            "source_id": source["source_id"], "path": source["path"], "label": table_label,
                            "locator": caption["locator"], "caption": caption["text"], "rows": [],
                        })
                    inline_tables[-1]["rows"].append(parts)
                continue
            previous_table = None
            if not line:
                continue
            sentence_text = re.sub(r"\b(Figs?|Tabs?|et al|e\.g|i\.e)\.", lambda match: match[1] + "\u2024", line, flags=re.I)
            for sentence in SENTENCE_BREAK.split(sentence_text):
                original = sentence.strip().replace("\u2024", ".")
                if 12 <= len(original) <= 850:
                    atoms.append(make_atom(source, locator, original, group_role, raw=raw, paragraph=location))
    return atoms, titles, links, captions, inline_tables


def existing_asset_path(base, url):
    try:
        url_parts = urlsplit(url)
    except ValueError:
        return None
    if url_parts.scheme or url_parts.netloc:
        return None
    path = unquote(url_parts.path)
    if path.startswith("/input/"):
        path = path[len("/input/"):]
    elif path.startswith("/"):
        return None
    else:
        path = posixpath.join(posixpath.dirname(base), path)
    path = posixpath.normpath(path)
    return path if path != ".." and not path.startswith("../") else None


def provided_visuals(inventory, atoms, links, captions, inline_tables):
    by_path = {source["path"]: source for source in inventory.get("sources", [])}
    figure_map = {}
    tables = {table["label"]: table for table in inline_tables if len(table["rows"]) > 1}
    uncertainty = []
    missing_assets = []
    task_source = by_path.get("task.md")
    if task_source:
        for line_number, line in enumerate(inventory.get("task_text", "").splitlines(), 1):
            for match in IMAGE_PATH.finditer(line):
                labels = references(line) or references(match[1])
                links.append((task_source, f"line {line_number}", match[1], labels[0] if labels else None, ""))
    for source, locator, url, label, alt in links:
        path = existing_asset_path(source["path"], url)
        item = by_path.get(path)
        if item is None or item.get("kind") != "image" or not item.get("width") or not item.get("height"):
            scope = {"source_id": source["source_id"], "locator": locator, "path": path or url}
            if label:
                scope["label"] = label
            uncertainty.append(issue("missing_figure", f"Referenced figure could not be loaded: {path or url}", **scope))
            missing_assets.append({**scope, "excerpt": alt})
            continue
        if label and label.startswith("Figure "):
            existing = figure_map.get(label)
            if existing and existing["path"] != item["path"]:
                uncertainty.append(issue("ambiguous_figure", f"Multiple files claim {label}.", label=label))
                figure_map[label] = {}
                continue
            if existing == {}:
                continue
            figure_map[label] = {
                **item, "label": label, "caption": alt,
                "caption_source_id": source["source_id"], "caption_locator": locator,
            }
    all_labels = set(captions)
    for atom in atoms:
        all_labels.update(references(atom["text"]))
    missing_labels = {asset.get("label") for asset in missing_assets}
    for source in by_path.values():
        declared = " ".join(str(source.get(key) or "") for key in ("label", "figure_id", "table_id"))
        labels_in_name = references(declared) or references(PurePosixPath(source["path"]).stem)
        if not labels_in_name:
            continue
        label = labels_in_name[0]
        if label not in all_labels:
            continue
        if source.get("kind") == "image" and source.get("width") and source.get("height") and label.startswith("Figure "):
            if label not in figure_map and label not in missing_labels:
                figure_map[label] = {**source, "label": label}
            elif figure_map.get(label) and figure_map[label]["path"] != source["path"] and not figure_map[label].get("caption_source_id"):
                uncertainty.append(issue("ambiguous_figure", f"Multiple files match {label}.", label=label))
                figure_map[label] = {}
        if source.get("kind") == "table" and source.get("rows") and label.startswith("Table "):
            if label in tables and tables[label]["rows"] != source["rows"]:
                uncertainty.append(issue("unverified_table_mapping", f"Two different datasets are associated with {label}.", label=label))
                tables[label].setdefault("alternates", []).append(source)
            else:
                tables[label] = {**source, "label": label}
    # A standalone table keeps its actual filename and acquires no invented table number.
    for source in by_path.values():
        if source.get("kind") != "table" or len(source.get("rows", [])) < 2:
            continue
        assigned = [item["path"] for table in tables.values() for item in [table] + table.get("alternates", [])]
        if source["path"] not in assigned:
            tables[source["path"]] = {**source, "label": source["path"]}
    for label, item in list(figure_map.items()) + list(tables.items()):
        if not item:
            continue
        caption = captions.get(label)
        if caption:
            item.update(caption=caption["text"], caption_source_id=caption["source_id"], caption_locator=caption["locator"])
        elif not item.get("caption"):
            item.update(caption="", caption_source_id=item["source_id"], caption_locator=item.get("locator", item["path"]))
    return figure_map, tables, uncertainty, missing_assets


def numeric(value):
    try:
        return Decimal(value.replace(",", "").replace("−", "-"))
    except InvalidOperation:
        return None


def normalized_unit(value):
    folded = value.lower().replace("％", "%")
    return {
        "milliseconds": "ms", "millisecond": "ms", "毫秒": "ms",
        "second": "s", "seconds": "s", "秒": "s",
        "minute": "min", "minutes": "min", "分钟": "min",
    }.get(folded, folded)


def matching_context(text, candidates):
    text = unicodedata.normalize("NFKC", text).lower()
    exact = [row for row in candidates if row["context"].strip() and
             re.search(r"(?<!\w)" + re.escape(row["context"].strip().lower()) + r"(?!\w)", text)]
    if len(exact) == 1:
        return exact[0]
    if candidates and all(numeric(row["value"]) == numeric(candidates[0]["value"]) for row in candidates):
        return candidates[0]
    return None


def matching_table_labels(lead, tables, blocked_tables):
    text = lead["text"]
    metrics = metrics_in(text)
    quantities = list(spans(text))
    if not metrics or not quantities:
        return []
    matched = []
    for label, table in tables.items():
        if label in blocked_tables:
            continue
        for row in identify_table(table["rows"]):
            if row["metric"] not in metrics:
                continue
            if row["context"].strip() and normalize(row["context"]) not in normalize(text):
                continue
            if any(normalized_unit(quantity["unit"]) == normalized_unit(row["unit"])
                   and numeric(quantity["value"]) == numeric(row["value"]) for quantity in quantities):
                matched.append(label)
                break
    return matched if len(matched) == 1 else []


def conflicts_for(atoms, tables):
    problems = {}
    blocked_tables = set()
    seen = set()
    uncertainties = []
    table_entries = [(table, identify_table(table["rows"])) for table in tables.values()]
    for table in tables.values():
        if table.get("alternates"):
            blocked_tables.add(table["label"])
            table_entries.extend((dict(alternate, label=table["label"]), identify_table(alternate["rows"]))
                                 for alternate in table["alternates"])
    for atom in atoms:
        sentence = atom["text"]
        metrics = metrics_in(sentence)
        labels = references(sentence)
        if not metrics or source_origin(sentence, atom["role"]) in {"prior_work", "illustrative"}:
            continue
        prose_values = list(spans(sentence))
        if len(prose_values) != 1 or len(metrics) != 1:
            continue
        stated = prose_values[0]
        if re.search(r"±|–|〜|~|\bto\b", stated["reported"]):
            continue
        before = sentence.split(stated["reported"], 1)[0][-34:]
        if re.search(r"\b(?:by|increase|decrease|gain|difference)\s*(?:of\s*)?$|提高了|降低了|提升了", before, re.I):
            continue
        for table, entries in table_entries:
            if any(label.startswith("Table ") for label in labels) and table["label"] not in labels:
                continue
            if not any(label.startswith("Table ") for label in labels) and len(table_entries) != 1:
                continue
            candidates = [
                row for row in entries if row["metric"] in metrics
                and normalized_unit(row["unit"]) == normalized_unit(stated["unit"])
            ]
            related = matching_context(sentence, candidates)
            if not related or numeric(related["value"]) == numeric(stated["value"]):
                continue
            # Without an explicit table reference, match the named condition before declaring a conflict.
            if table["label"] not in labels and related["context"].strip():
                if normalize(related["context"]) not in normalize(sentence):
                    continue
            atom_key = (atom["source_id"], atom["locator"], atom["text"])
            location = f"{table['label']} · row {related['row']}, column {related['column']}"
            uncertainty = issue(
                "numeric_conflict",
                f"Prose reports {stated['reported']} but {location} reports {related['value']}{related['unit']} for {related['metric']}.",
                source_id=atom["source_id"], locator=atom["locator"],
                conflicting_source_id=table["source_id"], conflicting_locator=location,
                label=table["label"], quantities=[stated, related],
            )
            key = (atom["source_id"], atom["locator"], table["source_id"], location)
            if key not in seen:
                uncertainties.append(uncertainty)
                seen.add(key)
            problems.setdefault(atom_key, []).append(uncertainty)
            blocked_tables.add(table["label"])
    for atom in atoms:
        if source_origin(atom["text"], atom["role"]) in {"prior_work", "illustrative"}:
            continue
        atom_key = (atom["source_id"], atom["locator"], atom["text"])
        if atom_key in problems:
            continue
        measured = list(spans(atom["text"]))
        metrics = metrics_in(atom["text"])
        for uncertainty in uncertainties:
            stated, related = uncertainty["quantities"]
            if atom["source_id"] != uncertainty["source_id"] or related["metric"] not in metrics:
                continue
            contested = {numeric(stated["value"]), numeric(related["value"])}
            if any(normalized_unit(item["unit"]) == normalized_unit(stated["unit"])
                   and numeric(item["value"]) in contested for item in measured):
                problems.setdefault(atom_key, []).append(uncertainty)
    return problems, blocked_tables, uncertainties


def display_units(text):
    return sum(1.9 if unicodedata.east_asian_width(char) in {"W", "F"} else 1 for char in text)


def choose_language(constraints, atoms, titles, uncertainty):
    requested = str(constraints.get("language") or "").strip().lower()
    if re.search(r"^(?:zh\b|chinese\b|mandarin\b|中文|汉语|简体|繁体)", requested):
        selected = "zh"
    elif re.search(r"^(?:en\b|english\b|英语|英文)", requested):
        selected = "en"
    else:
        selected = None
    sample = [atom["text"] for atom in (atoms or titles)[:20]]
    source_language = "zh" if sample and sum(len(CJK.findall(text)) for text in sample) > sum(map(len, sample)) * 0.16 else "en"
    if requested and (selected is None or (sample and selected != source_language)):
        uncertainty.append(issue("language_review_needed",
                                 "Presentation framing follows the detected or requested language where supported. Review source excerpts for translation fidelity.",
                                 language=requested, detected_source_language=source_language))
    return selected or source_language


def quantitative_comparison(text):
    # Figure and table numbers alone do not establish a quantitative comparison.
    return bool(COMPARISON.search(text) and re.search(r"(?<![A-Za-z])\d", LABEL.sub("", text)))


def role_candidates(atoms, titles):
    pools = {role: [] for role in ("cover", "problem", "method", "results", "limits", "closing", "qa")}
    pools["cover"] = titles.copy()
    for atom in atoms:
        direct = atom["role"]
        text = atom["text"]
        semantic = inferred_roles(text)
        origin = source_origin(text, direct)
        if direct in pools and direct != "cover":
            pools[direct].append(atom)
        if direct in {None, "abstract"}:
            for role in semantic:
                pools[role].append(atom)
        if direct == "prior" or origin == "prior_work":
            pools["problem"].append(atom)
        if origin not in {"prior_work", "illustrative"}:
            if direct != "limits" and (BOUNDARY.search(text) or (direct == "results" and "limits" in semantic)):
                if atom not in pools["limits"]:
                    pools["limits"].append(atom)
            if direct != "results" and quantitative_comparison(text):
                if atom not in pools["results"]:
                    pools["results"].append(atom)
        if direct in {"method", "results", "limits", "closing"} and origin != "prior_work":
            pools["qa"].append(atom)
    return pools


def atom_score(atom, role, figures, tables, audience):
    text = atom["text"]
    labels = references(text)
    origins = source_origin(text, atom["role"])
    audience = str(audience or "").lower()
    general = re.search(r"non.?specialist|general|lay |public|跨学科|入门|公众|本科", audience)
    expected_weight = 2 if general else 1
    return (
        50 * (role == atom["role"])
        + 90 * (role == "results" and quantitative_comparison(text))
        + 85 * (role == "limits" and bool(BOUNDARY.search(text)) and origins not in {"prior_work", "illustrative"})
        + 12 * (atom["source_role"] in {"paper", "primary", "manuscript", "primary_material"})
        + 28 * (role in inferred_roles(text))
        + 24 * (role == "results" and origins == "this_study")
        + 16 * (role == "results" and any(label in figures or label in tables for label in labels))
        + 12 * (role == "results" and bool(list(spans(text))))
        - 30 * (role in {"results", "closing"} and origins in {"prior_work", "illustrative"})
        - 22 * (role == "method" and LABEL.match(text) is not None)
        - expected_weight * max(0, display_units(text) - 130) / 5
        - 60 * bool(re.match(r"^(?:this|it|they|these|those|such|here|该|此|这|其)\b", text, re.I))
    )


def slide_roles(count, pools):
    initial = {
        1: ["results"],
        2: ["problem", "results"],
        3: ["problem", "method", "results"],
        4: ["cover", "problem", "method", "results"],
        5: ["cover", "problem", "method", "results", "closing"],
    }
    if count in initial:
        return initial[count]
    roles = ["cover", "problem", "method", "results", "limits", "closing"]
    repeat = ("results", "method", "limits", "problem")
    if count >= 8:
        roles.append("qa")
    remaining = count - len(roles)
    for _ in range(remaining):
        selected = max(repeat, key=lambda role: (len(pools[role]) / (1 + roles.count(role)), -repeat.index(role)))
        if len(pools[selected]) <= roles.count(selected):
            selected = "qa"
        index = roles.index(selected) + roles.count(selected) if selected in roles else len(roles)
        roles.insert(index, selected)
    return roles


def positive_integer(value):
    if isinstance(value, bool):
        return None
    try:
        numeric_value = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return int(numeric_value) if 1 <= numeric_value <= 10000 and numeric_value.is_integer() else None


def requested_slots(constraints, uncertainty):
    count = positive_integer(constraints.get("exact_slides") or constraints.get("slide_count"))
    minimum = positive_integer(constraints.get("min_slides"))
    maximum = positive_integer(constraints.get("max_slides"))
    duration = positive_integer(constraints.get("duration_seconds"))
    if count and ((minimum and count < minimum) or (maximum and count > maximum)):
        uncertainty.append(issue("slide_constraints_conflict", "Exact slide count contradicts a slide-count bound.",
                                 slide_count=count, min_slides=minimum, max_slides=maximum))
    if minimum and maximum and minimum > maximum:
        uncertainty.append(issue("slide_constraints_conflict", "Minimum slide count is larger than the maximum.",
                                 min_slides=minimum, max_slides=maximum))
    if count is None:
        count = positive_integer(constraints.get("starter_slide_count"))
        if count is None and duration:
            count = min(9, max(1, round(duration / 48)))
        count = count or 7
        count = max(count, minimum or 1)
        count = min(count, maximum or count)
    if count > 200:
        uncertainty.append(issue("slide_constraints_excessive", "The requested slide count exceeded the planner limit.", requested=count))
        count = 200
    if duration is not None and duration < count:
        uncertainty.append(issue("speaking_budget_infeasible", "Duration allows less than one second per slide.",
                                 duration_seconds=duration, slide_count=count))
    return count, duration if duration is not None else count * 45


def schedule(roles, total):
    weights = {"cover": 2, "problem": 4, "method": 5, "results": 7, "limits": 4, "closing": 3, "qa": 2}
    numeric_weights = [weights[role] for role in roles]
    reserve = int(total >= len(roles))
    remaining = total - reserve * len(roles)
    denominator = sum(numeric_weights)
    allocations = [divmod(weight * remaining, denominator) for weight in numeric_weights]
    off_by = remaining - sum(seconds for seconds, _ in allocations)
    ranked = sorted(range(len(roles)), key=lambda index: -allocations[index][1])
    extra = set(ranked[:off_by])
    return [seconds + reserve + (index in extra) for index, (seconds, _) in enumerate(allocations)]


def visible_table(table):
    rows = table["rows"]
    if not rows or max(map(len, rows)) > 5:
        return None
    shown = [list(map(str, row)) for row in rows[:5]]
    if any(display_units(cell) > 26 for row in shown for cell in row):
        return None
    result = {key: table[key] for key in ("label", "source_id", "path")}
    result.update(rows=shown, source_rows=[1, len(shown)], total_rows=len(rows))
    caption = table.get("caption", "")
    if len(shown) < len(rows):
        result["caption"] = f"{table['label']} · rows 1–{len(shown)} of {len(rows)}"
    else:
        result["caption"] = caption if display_units(caption) <= 95 else table["label"]
    return result


def add_atom(evidence_items, atom, *, role=None, status=OBSERVED, label=None, reason=None):
    text = atom["text"]
    row = {
        "source_id": atom["source_id"],
        "locator": atom["locator"],
        "status": status,
        "excerpt": text,
        "role": role or atom["role"] or "source",
        "origin": source_origin(text, atom["role"]),
        "quantities": list(spans(text)),
    }
    if label:
        row["label"] = label
    if reason:
        row["reason"] = reason
    evidence_items.append(row)


def add_missing(evidence_items, role, reason, *, source_id=None, locator=None, label=None, excerpt=None):
    evidence = {
        "source_id": source_id,
        "locator": locator or reason,
        "role": role,
        "status": MISSING,
        "reason": reason,
        "quantities": [],
    }
    if label:
        evidence["label"] = label
    if excerpt:
        evidence["excerpt"] = excerpt
    evidence_items.append(evidence)


def add_visual(evidence_items, item, slide_role, *, table=False):
    caption = item.get("caption") or ""
    label = item["label"]
    origin = source_origin(caption, slide_role if caption else None)
    if table:
        rows = item["source_rows"]
        locator = f"{item['path']} · rows {rows[0]}–{rows[1]}"
        quantities = table_quantities(item["rows"])
        row = {
            "source_id": item["source_id"], "locator": locator, "label": label,
            "status": OBSERVED, "role": "table", "origin": origin,
            "excerpt": " | ".join(item["rows"][0]), "quantities": quantities, "path": item["path"],
        }
    else:
        row = {
            "source_id": item["source_id"], "locator": item["path"], "label": label,
            "status": OBSERVED, "role": "figure", "origin": origin,
            "excerpt": caption or label, "quantities": list(spans(caption)), "path": item["path"],
        }
    evidence_items.append(row)
    if item.get("caption_source_id") != item["source_id"] and caption:
        evidence_items.append({
            "source_id": item["caption_source_id"], "locator": item["caption_locator"],
            "label": label, "status": OBSERVED, "role": "caption", "origin": origin,
            "excerpt": caption, "quantities": list(spans(caption)),
        })


def acquire_visuals(slide, evidence_items, labels, figures, tables, blocked_tables, captions, language, uncertainty):
    for label in labels:
        caption = captions.get(label)
        if label in blocked_tables:
            add_missing(evidence_items, "table", "Table values are unresolved.", label=label,
                        source_id=tables[label]["source_id"], locator=tables[label].get("locator", tables[label]["path"]))
            continue
        if label.startswith("Table ") or label in tables:
            selected = tables.get(label)
            shown = visible_table(selected) if selected else None
            if shown and not slide["tables"]:
                shown.update({key: selected[key] for key in ("caption_source_id", "caption_locator")})
                slide["tables"].append(shown)
                add_visual(evidence_items, shown, slide["role"], table=True)
                if shown["total_rows"] > len(shown["rows"]):
                    evidence_items[-1]["selection_note"] = "Only the indicated row range is displayed."
            elif shown and slide["tables"]:
                add_visual(evidence_items, dict(shown, caption_source_id=shown["source_id"]), slide["role"], table=True)
                evidence_items[-1]["selection_note"] = "Linked as supplementary evidence; this slide has one display table."
            else:
                short_reason = "Table was not available as readable, slide-sized cells."
                add_missing(evidence_items, "table", short_reason, label=label,
                            source_id=selected["source_id"] if selected else (caption["source_id"] if caption else None),
                            locator=selected.get("locator", selected["path"]) if selected else (caption["locator"] if caption else None))
                uncertainty.append(issue("table_not_displayed", f"{label}: {short_reason}", label=label))
        else:
            selected = figures.get(label)
            if selected:
                visible = {key: selected[key] for key in ("path", "width", "height", "source_id", "label", "caption", "caption_source_id", "caption_locator")}
                add_visual(evidence_items, visible, slide["role"])
                if not slide["figures"]:
                    caption_text = visible["caption"]
                    origin = source_origin(caption_text, slide["role"] if caption_text else None)
                    if display_units(caption_text) > 95:
                        caption_text = ""
                    if origin == "illustrative" and not SCHEMATIC.search(caption_text):
                        caption_text = "示意图" if language == "zh" else "Schematic"
                    if origin == "prior_work" and not PRIOR.search(caption_text):
                        caption_text = "前人工作" if language == "zh" else "Prior work"
                    if origin == "simulation" and not SIMULATION.search(caption_text):
                        caption_text = "仿真结果" if language == "zh" else "Simulation results"
                    visible["caption"] = caption_text
                    slide["figures"].append(visible)
                else:
                    evidence_items[-1]["selection_note"] = "Linked as supplementary evidence; this slide has one display figure."
            else:
                add_missing(evidence_items, "figure", "Referenced figure was not available for embedding.", label=label,
                            source_id=caption["source_id"] if caption else None, locator=caption["locator"] if caption else None,
                            excerpt=caption["text"] if caption else None)
                uncertainty.append(issue("figure_not_displayed", f"{label}: no verified embeddable asset.",
                                         label=label))


def evidence_target(lead, evidence_items, sources, language):
    item = lead or (evidence_items[0] if evidence_items else None)
    if not item:
        return "核对原始输入" if language == "zh" else "the original input"
    source = sources.get(item.get("source_id"), {})
    label = item.get("locator")
    file = source.get("path")
    return " · ".join(value for value in (file, label) if value) or "original input"


def render_notes(role, elapsed, lead, evidence_items, sources, language, followup_index=None):
    copy = COPY[language]
    title, transition, subject = copy[role]
    target = evidence_target(lead, evidence_items, sources, language)
    if role == "qa" and followup_index is not None:
        prompts = {
            "en": ("what would change under a different comparator", "which untested condition matters most", "how the evidence could be replicated"),
            "zh": ("改变比较对象后可能发生什么", "哪个尚未测试的条件最关键", "如何独立复核当前证据"),
        }
        subject = prompts[language][followup_index % len(prompts[language])]
    if language == "zh":
        notes = f"{transition}\n{copy['time']}约 {elapsed} 秒。{copy['question']}{subject}，{copy['check']} {target}。"
    else:
        notes = f"{transition}\n{copy['time']} about {elapsed} seconds. {copy['question']} {subject}, {copy['check']} {target}."
    if any(entry["status"] == MISSING for entry in evidence_items):
        notes += "\n" + copy["unresolved"]
    return notes


def matching_claim(pool, used, conflicts, role, figures, tables, audience):
    candidates = [
        atom for atom in pool
        if (atom["source_id"], atom["locator"], atom["text"]) not in conflicts
        and normalize(atom["text"]) not in used
        and (role in {"cover", "qa"} or display_units(atom["text"]) <= 205)
        and not (role == "results" and source_origin(atom["text"], atom["role"]) in {"prior_work", "illustrative"})
    ]
    return max(candidates, key=lambda atom: atom_score(atom, role, figures, tables, audience), default=None)


def display_claim(slide, lead, evidence_items, text, role, uncertainty):
    claim = lead["text"]
    slide["claim"] = claim
    if display_units(claim) <= (85 if role == "cover" else 76):
        slide["title"] = claim
    elif display_units(claim) <= 205:
        slide["bullets"].append(claim)
    else:
        slide["claim"] = text
        uncertainty.append(issue("text_needs_review", "Source wording exceeds the slide text budget.", source_id=lead["source_id"], locator=lead["locator"]))
    add_atom(evidence_items, lead, role="claim")


def support_line(slide, lead, atoms, conflicts, evidence, role):
    signals = {
        "problem": r"\b(?:question|objective|why|whether|motivat\w*)\b|问题|研究目的|动机|能否",
        "method": r"\b(?:using|under|on|with|sample|measure|train)\b|使用|在.{1,16}条件|样本|测量",
        "limits": r"\b(?:outside|scope|evaluate|assess|condition)\b|外推|范围|条件|评估",
        "closing": r"\b(?:further|future|field|limitation|larger|needs?)\b|需进一步|仍需|局限",
    }
    if not lead.get("paragraph") or slide["bullets"] or role not in signals:
        return
    for atom in atoms:
        original = atom["text"]
        if (atom["source_id"], atom["locator"], original) in conflicts:
            continue
        if (atom["source_id"], atom.get("paragraph")) != (lead["source_id"], lead.get("paragraph")):
            continue
        if original == lead["text"] or display_units(original) > 118 or references(original):
            continue
        if re.search(signals[role], original, re.I):
            slide["bullets"].append(original)
            add_atom(evidence, atom, role="support")
            return


def record_conflicts(evidence_items, conflicts):
    for conflict in conflicts:
        label = conflict["label"]
        for source_key, locator_key, quantity in (
            ("source_id", "locator", conflict["quantities"][0]),
            ("conflicting_source_id", "conflicting_locator", conflict["quantities"][1]),
        ):
            add_missing(evidence_items, "numeric_conflict", conflict["message"], source_id=conflict[source_key],
                        locator=conflict[locator_key], label=label)
            evidence_items[-1]["quantities"] = [quantity]


def de_duplicate_records(records):
    seen = set()
    unique = []
    for record in records:
        key = json.dumps(record, ensure_ascii=False, sort_keys=True)
        if key not in seen:
            seen.add(key)
            unique.append(record)
    return unique


def unique_points(slide):
    def key(value):
        return folded_text(value).rstrip("。.!！")
    seen = {key(slide["title"])}
    points = []
    for point in slide.get("bullets", []):
        if key(point) and key(point) not in seen:
            points.append(point.strip())
            seen.add(key(point))
    slide["bullets"] = points


def seconds(value):
    raw = re.fullmatch(r"(\d+(?:\.\d+)?)\s*s?", str(value).strip(), re.I)
    if not raw or not 0 < float(raw[1]) <= 10000:
        raise ValueError(f"Invalid duration: {value}")
    return max(1, int(float(raw[1]) + 0.5))


def slide_key(value):
    key = re.sub(r"[^\w.-]+", "-", str(value or "").strip()).strip("-.")
    if not key:
        raise ValueError("Empty slide_id")
    return key


def alias(record, name, *keys):
    for key in keys:
        if key in record:
            value = record.pop(key)
            if record.get(name) in (None, "", []):
                record[name] = value


def contains_quote(window, quote):
    # A substring cannot start or end in the middle of a number.
    def matches(text, part):
        if not part or part not in text:
            return False
        left = r"(?<![\d.+−-])(?<!\d,)" if part[0].isdigit() else ""
        right = r"(?!\d|[.,]\d)" if part[-1].isdigit() else ""
        return bool(re.search(left + re.escape(part) + right, text))
    return matches(window, quote.strip()) or matches(folded_text(window), folded_text(quote))


def excerpt_window(source, locator):
    pointer = locator.rsplit(" · ", 1)[-1]
    if pointer.startswith("$") and "data" in source:
        return next((text for path, text in json_leaves(source["data"]) if path == pointer), "")
    return source_window(source, locator)


def validate_quotes(plan, inventory):
    sources = {src["source_id"]: src for src in inventory["sources"]}
    visuals = None
    for row in plan["evidence_map"]:
        if row.get("status") == MISSING:
            continue
        source = sources.get(row.get("source_id"))
        locator, quote = row.get("locator"), row.get("excerpt")
        if not source or not isinstance(locator, str) or not isinstance(quote, str) or not quote.strip():
            raise ValueError(f"{row.get('evidence_id')}: source, locator and excerpt required")
        window = excerpt_window(source, locator)
        if contains_quote(window, quote):
            continue
        # Generated asset labels and joined table headers are not literal text lines.
        if row.get("role") in {"figure", "table", "caption"}:
            if visuals is None:
                visuals = make_plan(inventory)["evidence_map"]
            keys = ("role", "source_id", "locator", "excerpt", "label", "status")
            if any(all(row.get(k) == original.get(k) for k in keys) for original in visuals):
                continue
        raise ValueError(f"{row.get('evidence_id')}: excerpt does not match {source['source_id']} at {locator}")


def normalize_plan(plan, inventory):
    states = {"verified": OBSERVED, "observed": OBSERVED, "fact": OBSERVED,
              "inferred": INFERENCE, "derived": INFERENCE, "missing": MISSING, "unverified": MISSING}
    if "duration_seconds" in plan:
        plan["duration_seconds"] = seconds(plan["duration_seconds"])
    ids = set()
    for slide in plan["slides"]:
        slide["slide_id"] = slide_key(slide["slide_id"])
        if slide["slide_id"] in ids:
            raise ValueError("Duplicate normalized slide_id")
        ids.add(slide["slide_id"])
        alias(slide, "bullets", "points", "body")
        alias(slide, "notes", "speaker_notes")
        alias(slide, "seconds", "duration_seconds")
        slide["seconds"] = seconds(slide["seconds"])
        if isinstance(slide.get("bullets"), str):
            slide["bullets"] = slide["bullets"].splitlines()
        if isinstance(slide.get("notes"), list):
            slide["notes"] = "\n".join(slide["notes"])
        unique_points(slide)
    for row in plan["evidence_map"]:
        row["slide_id"] = slide_key(row["slide_id"])
        alias(row, "evidence_id", "id")
        alias(row, "source_id", "source")
        alias(row, "locator", "source_locator", "location", "page")
        alias(row, "excerpt", "quote", "text")
        if str(row.get("locator")).isdigit():
            row["locator"] = f"page {row['locator']}"
        state = str(row.get("status", "")).strip().lower()
        row["status"] = states.get(state, state)
    validate_quotes(plan, inventory)
    return plan


def make_plan(inventory):
    """Return an editable plan and evidence rows for the supplied inventory."""
    constraints = dict(inventory.get("constraints") or {})
    if inventory.get("starter_path"):
        constraints["starter_slide_count"] = len(inventory.get("starter_info", {}).get("slides", []))
    uncertainty = []
    atoms, titles, links, captions, inline_tables = content_atoms(inventory)
    language = choose_language(constraints, atoms, titles, uncertainty)
    copy = COPY[language]
    figures, tables, visual_issues, missing_assets = provided_visuals(inventory, atoms, links, captions, inline_tables)
    uncertainty.extend(visual_issues)
    conflicts, blocked_tables, conflict_issues = conflicts_for(atoms, tables)
    uncertainty.extend(conflict_issues)
    pools = role_candidates(atoms, titles)
    count, duration = requested_slots(constraints, uncertainty)
    roles = slide_roles(count, pools)
    elapsed = schedule(roles, duration)
    slides, evidence_map, used = [], [], set()
    by_id = {source["source_id"]: source for source in inventory.get("sources", [])}
    targets = constraints.get("target_slides") or inventory.get("case", {}).get("target_slides")
    if inventory.get("starter_path") and isinstance(targets, list):
        targets = [positive_integer(value) for value in targets]
    else:
        targets = []
    main_source = (titles or atoms or [None])[0]
    seen_roles = Counter()
    for index, role in enumerate(roles, 1):
        evidence = []
        title = copy[role][0]
        slide = {
            "slide_id": f"slide-{index:02d}", "role": role, "title": title, "claim": title,
            "bullets": [], "seconds": elapsed[index - 1], "evidence_ids": [], "figures": [], "tables": [],
        }
        if index <= len(targets) and targets[index - 1]:
            slide["target_slide"] = targets[index - 1]
        lead = matching_claim(pools[role], used, conflicts, role, figures, tables, constraints.get("audience"))
        if role == "closing" and lead is None:
            results = pools["results"]
            lead = matching_claim(results, set(), conflicts, "results", figures, tables, constraints.get("audience"))
            if lead:
                slide["claim"] = lead["text"]
                slide["bullets"].append(lead["text"])
                add_atom(evidence, lead, role="conclusion_support", status=INFERENCE,
                         reason="The close is framed around a directly reported result; it is a presentation synthesis.")
        elif role == "qa" and not lead:
            lead = matching_claim(pools["qa"], set(), conflicts, "qa", figures, tables, constraints.get("audience"))
            if lead:
                slide["claim"] = title
                add_atom(evidence, lead, role="discussion_support", status=INFERENCE,
                         reason="This passage is the basis for a follow-up question, not an additional result.")
        elif lead:
            display_claim(slide, lead, evidence, title, role, uncertainty)
            support_line(slide, lead, atoms, conflicts, evidence, role)
        if lead:
            used.add(normalize(lead["text"]))
            labels = references(lead["text"])
            if not labels and role == "method" and not seen_roles[role]:
                related = {
                    label: atom for atom in pools[role]
                    if atom["source_id"] == lead["source_id"] and atom["role"] == "method"
                    for label in references(atom["text"])
                    if label.startswith("Figure ")
                }
                if len(related) == 1:
                    label, atom = next(iter(related.items()))
                    labels = [label]
                    add_atom(evidence, atom, role="support", label=label)
            if not labels and role == "results" and not seen_roles[role]:
                labels = matching_table_labels(lead, tables, blocked_tables)
            acquire_visuals(slide, evidence, labels, figures, tables, blocked_tables, captions, language, uncertainty)
        else:
            explanation = "No distinct supported source statement for this slide role."
            slide["claim"] = copy["unavailable"]
            slide["bullets"].append(copy["unavailable"])
            add_missing(evidence, "claim", explanation, source_id=main_source["source_id"] if main_source else None)
            uncertainty.append(issue("missing_claim", explanation, slide_id=slide["slide_id"], role=role))
        if role == "results" and not seen_roles[role]:
            if conflict_issues:
                record_conflicts(evidence, conflict_issues)
                slide["bullets"].append(copy["conflict"])
            for missing in missing_assets:
                add_missing(evidence, "figure", f"Referenced figure is unavailable: {missing['path']}",
                            source_id=missing["source_id"], locator=missing["locator"],
                            label=missing.get("label"), excerpt=missing.get("excerpt"))
        if role == "closing" and "limits" not in roles and len(slide["bullets"]) < 2:
            limit = matching_claim([a for a in pools["limits"] if BOUNDARY.search(a["text"])
                                    and not references(a["text"]) and display_units(a["text"]) <= 118],
                                   used, conflicts, "limits", figures, tables, constraints.get("audience"))
            if limit:
                slide["bullets"].append(limit["text"])
                add_atom(evidence, limit, role="limits")
        if role == "qa" and lead:
            question = COPY[language]["qa"][2]
            slide["bullets"] = [f"{copy['discussion']} · {question}"]
        slide["notes"] = render_notes(role, slide["seconds"], lead, evidence, by_id, language, seen_roles[role])
        for row in evidence:
            # Markdown styling and wrapped words may differ from the visible claim.
            # Keep the physical passage for a later review of the automatic draft.
            if row["status"] != MISSING and row["role"] not in {"figure", "table", "caption"}:
                window = excerpt_window(by_id[row["source_id"]], row["locator"])
                if window and not contains_quote(window, row["excerpt"]):
                    row["excerpt"] = window
            row["slide_id"] = slide["slide_id"]
            row["evidence_id"] = f"evidence-{len(evidence_map) + 1:03d}"
            slide["evidence_ids"].append(row["evidence_id"])
            evidence_map.append(row)
        seen_roles[role] += 1
        unique_points(slide)
        slides.append(slide)
    return {
        "case_id": inventory["case_id"],
        "language": language,
        "audience": constraints.get("audience"),
        "duration_seconds": duration,
        "slides": slides,
        "evidence_map": evidence_map,
        "uncertainty": de_duplicate_records(uncertainty),
    }
