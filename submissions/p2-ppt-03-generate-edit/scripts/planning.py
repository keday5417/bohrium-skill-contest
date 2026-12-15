"""Read case materials and prepare an evidence-bound, reviewable presentation plan."""

import csv
from decimal import Decimal
import hashlib
import io
import heapq
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unicodedata
import zipfile
from xml.etree import ElementTree as ET


ROLES = ("problem", "method", "result", "discussion", "conclusion")
ROLE_ALIASES = {
    "problem": ("problem", "background", "introduction", "motivation", "objective", "research question",
                "问题", "背景", "引言", "研究目标", "研究问题"),
    "method": ("method", "methods", "methodology", "materials and methods", "experimental setup",
               "方法", "材料与方法", "实验设计"),
    "result": ("result", "results", "findings", "evaluation", "结果", "研究结果", "实验结果"),
    "discussion": ("discussion", "limitation", "limitations", "scope", "interpretation", "讨论", "局限", "限制"),
    "conclusion": ("conclusion", "conclusions", "summary", "takeaways", "结论", "总结"),
}
TEXT_EXTENSIONS = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".tex", ".rst"}
FILE_EXTENSIONS = TEXT_EXTENSIONS | {".pdf", ".docx", ".pptx", ".potx", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".svg"}
REFERENCE_KEYS = (
    "sources", "source_materials", "materials", "attachments", "attachment_paths", "files", "input_files",
    "artifacts", "inputs", "input", "resources",
)
PATH_KEYS = ("path", "file", "file_path", "relative_path", "filename")
STARTER_KEYS = ("starter", "starting_pptx", "starter_pptx", "starting_deck", "starter_deck",
                "source_pptx", "input_pptx", "initial_pptx", "baseline_pptx", "starting_presentation")
TEMPLATE_KEYS = ("template", "template_pptx", "target_template", "presentation_template", "pptx_template")
PRIMARY_KEYS = ("paper", "paper_pdf", "source_pdf", "research_material", "outline", "results_file", "manuscript")
ASSET_LIMIT = 96 * 1024 * 1024
NUMBER = re.compile(
    r"(?<![A-Za-z0-9_.])(?:[+\-−])?(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+)"
    r"(?:[eE][+\-−]?\d+)?(?:[ \u00a0]*(?:%|‰))?",
)


class SourceDecimal(Decimal):
    def __new__(cls, literal):
        value = super().__new__(cls, literal)
        value.literal = literal
        return value

    def __str__(self):
        return self.literal


def issue(code, message, **context):
    return {"status": "unverified_or_missing", "code": code, "message": message, **context}


def read_json(path, *, source_decimals=True):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(f"duplicate JSON key {key!r} in {path}")
            result[key] = value
        return result

    def invalid_constant(value):
        raise ValueError(f"nonfinite JSON number {value} in {path}")

    return json.loads(Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=pairs,
                      parse_float=SourceDecimal if source_decimals else float, parse_constant=invalid_constant)


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Scientific chart/table cells have already been normalized to lexical strings.
    def encode(item):
        if isinstance(item, Path):
            return str(item)
        if isinstance(item, Decimal):
            return float(item)
        raise TypeError(f"cannot encode {type(item).__name__} to JSON")

    data = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False, default=encode) + "\n"
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(data)
            handle.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def fingerprint(path):
    checksum = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            checksum.update(block)
    return {"sha256": checksum.hexdigest(), "bytes": path.stat().st_size}


def safe_path(value, root):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("material path is missing")
    resolved = (root / value).resolve(strict=True)
    if root not in resolved.parents or not resolved.is_file():
        raise ValueError(f"path must be a file inside the case directory: {value}")
    if resolved.stat().st_size > ASSET_LIMIT:
        raise ValueError(f"material exceeds {ASSET_LIMIT} bytes: {value}")
    return resolved


def extract_text(path):
    if path.suffix.casefold() == ".pdf":
        executable = shutil.which("pdftotext")
        if not executable:
            raise ValueError("pdftotext is unavailable")
        result = subprocess.run([executable, "-layout", str(path), "-"], capture_output=True, timeout=45)
        if result.returncode:
            raise ValueError(result.stderr.decode("utf-8", errors="replace").strip() or "PDF text extraction failed")
        text = result.stdout.decode("utf-8")
        if not text.strip(" \t\n\r\f"):
            raise ValueError("PDF has no usable text layer")
    elif path.suffix.casefold() == ".docx":
        try:
            with zipfile.ZipFile(path) as package:
                if package.getinfo("word/document.xml").file_size > ASSET_LIMIT:
                    raise ValueError("DOCX document is too large")
                root = ET.fromstring(package.read("word/document.xml"))
        except (zipfile.BadZipFile, KeyError, RuntimeError, ET.ParseError) as exc:
            raise ValueError("unreadable DOCX document") from exc
        text = "\n".join("".join(node.text or "" if node.tag.endswith("}t") else " "
                                  for node in para.iter() if node.tag.endswith(("}t", "}tab", "}br")))
                         for para in root.iterfind(".//{*}p"))
    elif path.suffix.casefold() in TEXT_EXTENSIONS:
        text = path.read_text(encoding="utf-8-sig")
    else:
        raise ValueError(f"no text extraction for {path.suffix}")
    if chr(0xfffd) in text:
        raise ValueError("Unicode replacement character present in source text")
    return text


def path_value(value):
    if isinstance(value, str) and Path(value).suffix.casefold() in FILE_EXTENSIONS:
        return value
    if isinstance(value, dict):
        return next((value[key] for key in PATH_KEYS if isinstance(value.get(key), str)), None)
    return None


def infer_kind(declared, value):
    key = re.sub(r"[^a-z0-9]+", "_", str(declared or "").casefold()).strip("_")
    suffix = Path(value).suffix.casefold()
    if key in STARTER_KEYS or "start" in key or "baseline" in key:
        return "starter"
    if key in TEMPLATE_KEYS or "template" in key or suffix == ".potx":
        return "template"
    if suffix == ".pptx":
        stem = Path(value).stem.casefold()
        if re.search(r"(^|[-_ ])(?:start(?:er|ing)?|baseline|draft)(?:[-_ ]|$)", stem):
            return "starter"
        if "template" in stem:
            return "template"
        return "deck"
    if key in PRIMARY_KEYS or key in {"source", "primary", "main", "article", "paper", "result_text", "results"}:
        return "research"
    if suffix in {".png", ".jpg", ".jpeg", ".svg", ".tif", ".tiff"}:
        return "figure"
    if suffix in {".csv", ".tsv"} or "table" in key or key == "data":
        return "data"
    if suffix == ".pdf" or suffix in {".md", ".txt", ".rst", ".tex", ".docx"}:
        return "research"
    return "material"


def material_entries(value, label=None):
    if isinstance(value, dict):
        path = path_value(value)
        if path:
            yield value, path, label
        else:
            for key, item in value.items():
                if key not in {"output_contract", "constraints", "slide_plan", "slides", "edits", "result_fields"}:
                    yield from material_entries(item, key)
    elif isinstance(value, list):
        for item in value:
            yield from material_entries(item, label)
    else:
        path = path_value(value)
        if path:
            yield {}, path, label


def inventory(case, case_path, task_path, overrides=None):
    root = case_path.parent
    sources, warnings, seen = [], [], {}
    task = ""
    if task_path.is_file():
        try:
            task = extract_text(task_path)
            sources.append({"source_id": "case-task", "path": str(task_path), "kind": "task",
                            **fingerprint(task_path)})
        except (OSError, ValueError) as exc:
            warnings.append(issue("task_unreadable", str(exc)))
    else:
        warnings.append(issue("task_unavailable", f"Missing task instructions: {task_path}"))
    top = {key: value for key, value in case.items()
           if key in (*REFERENCE_KEYS, *STARTER_KEYS, *TEMPLATE_KEYS, *PRIMARY_KEYS)}
    entries = list(material_entries(top))
    if overrides:
        entries.extend(({}, value, key) for key, value in overrides.items() if value)
    for metadata, value, label in entries:
        kind = infer_kind(metadata.get("role") or metadata.get("kind") or label, value)
        try:
            path = safe_path(value, root)
        except (OSError, ValueError) as exc:
            warnings.append(issue("material_unavailable", f"{value}: {exc}",
                                  source_id=str(metadata.get("source_id") or Path(value).stem)))
            continue
        if path in seen:
            if kind in {"template", "starter"}:
                seen[path]["kind"] = kind
            continue
        source_id = str(metadata.get("source_id") or metadata.get("id") or path.stem)
        if source_id in {source["source_id"] for source in sources}:
            warnings.append(issue("source_id_collision", f"Assign unique source identifiers to {path.name}"))
            source_id = f"{source_id}-{len(sources) + 1}"
        record = {"source_id": source_id, "path": str(path), "kind": kind, **fingerprint(path)}
        for key in ("label", "caption", "unit", "publication_type", "version", "doi", "locator", "description", "chart_type", "visual_kind"):
            if metadata.get(key) is not None:
                record[key] = metadata[key]
        seen[path] = record
        sources.append(record)
    if not any(item["kind"] == "research" for item in sources):
        inline = case.get("outline") or case.get("research_text") or case.get("results_text")
        if (isinstance(inline, str) and not path_value(inline)) or isinstance(inline, (list, dict)):
            sources.append({"source_id": "case-research", "kind": "research", "path": str(case_path),
                            "inline": True, **fingerprint(case_path)})
    return {"sources": sources, "uncertainty": warnings, "task": task}


def role_of(text):
    heading = re.sub(r"^(?:#{1,6}\s+|\d+(?:\.\d+)*[.)]?\s+)", "", text.strip()).casefold()
    heading = re.split(r"[:：]", heading, maxsplit=1)[0].strip(" .-—")
    for role, aliases in ROLE_ALIASES.items():
        if heading in aliases:
            return role
    return None


def numbers(text):
    return [match.group().replace(" ", "").replace("\u00a0", "") for match in NUMBER.finditer(str(text))]


def compact(text):
    return " ".join(str(text).split())


def exact_cell(value):
    if isinstance(value, bool) or value is None or not isinstance(value, (int, Decimal, str)):
        raise ValueError("table and chart cells must be source strings or JSON numbers")
    return str(value)


def text_content(source, case):
    path = Path(source["path"])
    if source.get("inline"):
        data = case.get("outline") or case.get("research_text") or case.get("results_text")
        if isinstance(data, dict):
            return "\n\n".join(f"## {key}\n" + ("\n".join(map(str, value)) if isinstance(value, list) else str(value))
                               for key, value in data.items())
        if isinstance(data, list):
            sections = []
            for value in data:
                if isinstance(value, dict):
                    label = value.get("role") or value.get("heading") or value.get("title") or ""
                    body = value.get("text") or value.get("body") or value.get("bullets") or []
                    body = body if isinstance(body, list) else [body]
                    if value.get("title") and value["title"] != label and value["title"] not in body:
                        body = [value["title"], *body]
                    sections.append(f"## {label}\n" + "\n".join(map(str, body)))
                else:
                    sections.append(str(value))
            return "\n\n".join(sections)
        return str(data)
    return extract_text(path)


def normalized(text):
    text = re.sub(r"\u00ad[ \t]*\r?\n[ \t]*", "", text).replace("\u00ad", "")
    # Preserve scientific exponents and subscripts (10² and 102 differ).
    text = "".join(part if i % 2 else unicodedata.normalize("NFKC", part)
                   for i, part in enumerate(re.split(r"([⁰¹²³⁴⁵⁶⁷⁸⁹₀-₉]+)", text)))
    text = text.translate(str.maketrans("‘’“”‐‑‒–—―", "''\"\"------"))
    return compact(re.sub(r"(?<=[^\W\d_])-[ \t]*\r?\n[ \t]*(?=[^\W\d_])", "", text))


def json_leaves(value, pointer=""):
    if isinstance(value, (list, dict)):
        for key, child in (value.items() if isinstance(value, dict) else enumerate(value)):
            key = str(key).replace("~", "~0").replace("/", "~1")
            yield from json_leaves(child, pointer + "/" + key)
    else:
        yield "JSON #" + pointer, json.dumps(value) if value is None or type(value) is bool else str(value)


def passages(source, text):
    suffix = Path(source["path"]).suffix.lower()
    if suffix == ".pdf":
        for index, page in enumerate(text.split("\f"), 1):
            yield f"PDF p. {index}", page
    elif suffix == ".json" and not source.get("inline"):
        yield from json_leaves(json.loads(text, parse_float=SourceDecimal))
    else:
        label = {".docx": "DOCX paragraph", ".csv": "CSV row", ".tsv": "TSV row"}.get(suffix, "line")
        lines = text.split("\n")
        for index, line in enumerate(lines, 1):
            yield f"{label} {index}", line
            if label == "line" and index < len(lines) and line.rstrip().endswith(("-", "‐", "\u00ad")):
                yield f"lines {index}–{index+1}", line + "\n" + lines[index]


def locate_text(case, sources, query, source_id=None, limit=8):
    needle = normalized(query).casefold()
    if not needle or limit < 1:
        raise ValueError("provide a nonblank query and positive limit")
    ranked, total = [], 0
    for source in sources:
        if source_id is not None and source["source_id"] != source_id:
            continue
        if source["kind"] not in {"research", "data", "material", "task"}:
            continue
        try:
            document = text_content(source, case)
            for locator, raw in passages(source, document):
                candidate = normalized(raw)
                folded = candidate.casefold()
                if needle not in folded:
                    continue
                rank = (0 if query in raw else 1 if query.casefold() in raw.casefold() else 2,
                        -folded.count(needle))
                excerpt = raw.strip()
                if len(excerpt) > 320:
                    # Keep the matching phrase in view even late on a long page.
                    offset = folded.index(needle)
                    if len(folded) != len(candidate):
                        for pos, char in enumerate(candidate):
                            offset -= len(char.casefold())
                            if offset < 0:
                                offset = pos
                                break
                    start = max(0, offset - 100)
                    end = start + max(320, len(needle) + 120)
                    excerpt = candidate[start:end].strip()
                hit = {"source_id": source["source_id"], "path": source["path"],
                       "locator": locator, "excerpt": excerpt}
                total += 1
                heapq.heappush(ranked, (-rank[0], -rank[1], -total, hit))
                if len(ranked) > limit:
                    heapq.heappop(ranked)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            continue
    ranked.sort(reverse=True)
    return {"case_id": case.get("case_id", case.get("id")), "query": query,
            "hit_count": total, "hits": [item[-1] for item in ranked]}


def evidence_window(source, document, locator):
    suffix = Path(source["path"]).suffix.lower()
    if suffix == ".pdf":
        match = re.fullmatch(r"(?:PDF\s*)?(?:page|p)\.?\s*(\d+)(?:\s*·.*)?", locator, re.I)
        pages = document.split("\f")
        if match and 1 <= int(match[1]) <= len(pages):
            return pages[int(match[1]) - 1]
        return ""
    if locator.startswith("JSON #"):
        return next((text for key, text in passages(source, document) if key == locator), "")
    match = re.fullmatch(r"(?:(CSV|TSV|DOCX)\s+)?(lines?|rows?|paragraphs?)\s+(\d+)"
                         r"(?:\s*[-–—]\s*(\d+))?(?:\s*·.*)?", locator, re.I)
    if match:
        if match[1] and "." + match[1].lower() != suffix:
            return ""
        first, last = int(match[3]), int(match[4] or match[3])
        lines = document.split("\n")
        return "\n".join(lines[first-1:last]) if 1 <= first <= last <= len(lines) else ""
    if suffix in {".docx", ".csv", ".tsv"} or (suffix == ".json" and not source.get("inline")):
        return ""
    if re.search(r"\b(?:PDF|pages?|lines?|rows?|CSV|TSV|paragraphs?|JSON)\b|\bp\.\s*\d", locator, re.I):
        return ""
    # Legacy named sections on plain-text materials.
    if locator.lower().endswith(" section"):
        heading = locator[:-8].strip().casefold()
        blocks = re.split(r"(?m)^#{1,6}\s+", document)
        if len(blocks) > 1:
            return next((block for block in blocks[1:] if block.partition("\n")[0].strip().casefold() == heading), "")
    return document


def quote_matches(source, document, locator, quote):
    window = evidence_window(source, document, locator)
    def contains(text, phrase):
        if not phrase or phrase not in text:
            return False
        # A substring must not shorten a decimal, drop its sign or omit its percent unit.
        left = r"(?<![\d.+−-])" if phrase[0].isdigit() else ""
        right = r"(?!\d|[.,]\d|[eE][+-]?\d|\s*[%‰])" if phrase[-1].isdigit() else ""
        return bool(re.search(left + re.escape(phrase) + right, text))
    return contains(window, quote.strip()) or contains(normalized(window), normalized(quote))


def sections(text, pdf):
    heading, buffer, start, page = "", [], 1, 1
    blocks = []
    def flush():
        if buffer:
            locator = f"PDF p. {page}" if pdf else f"lines {start}–{start + len(buffer) - 1}"
            if heading:
                locator += f" · {heading}"
            blocks.append((heading, locator, " ".join(buffer)))
            buffer.clear()
    for i, line_raw in enumerate(text.split("\n"), 1):
        for fragment_index, fragment in enumerate(line_raw.split("\f")):
            if fragment_index:
                flush()
                page += 1
            line = fragment.strip()
            explicit_heading = re.fullmatch(r"#{1,6}\s+(.+?)\s*#*", line)
            role = role_of(line) if len(line) < 65 else None
            split_heading = re.match(r"^([^：:]+)[：:]\s*(.+)$", line) if role else None
            if split_heading:
                flush()
                heading, line = split_heading.groups()
            elif explicit_heading or role:
                flush()
                heading = explicit_heading[1] if explicit_heading else line
                continue
            if not line:
                flush()
                continue
            if not buffer:
                start = i
            buffer.append(line)
    flush()
    return blocks


def note_prompt(role, evidence, chinese):
    if chinese:
        prompts = {
            "problem": "先交代研究问题产生的条件，请听众留意待解释的现象。过渡到如何把问题转为可检验的比较。",
            "method": "按输入、处理和衡量的顺序讲解。指出哪个控制或假设决定后面结果能否解释。",
            "result": "先说明观众应核对的比较、指标与单位，再解读结果。把观察与机制解释留在各自的证据范围内。",
            "discussion": "先交代结论适用的条件，再说明哪些情形仍需要额外验证。",
            "conclusion": "将证据对应回研究问题，收束到听众可以带走的判断及其适用条件。",
        }
        return f"{prompts[role]}\n核对材料位置：{evidence}"
    prompts = {
        "problem": "Set up the observation the study needs to explain. Transition from the question to the comparison that can test it.",
        "method": "Walk through inputs, procedure and measurement. Identify the control or assumption that governs interpretation.",
        "result": "Orient listeners to the comparison and units before interpreting it. Distinguish the measured outcome from a mechanism.",
        "discussion": "Explain where the evidence applies. Identify the condition that would need a separate test.",
        "conclusion": "Link the evidence back to the research question. Finish with the conditions under which the takeaway holds.",
    }
    return f"{prompts[role]}\nCheck the material at {evidence}."


def count_constraint(constraints):
    for key in ("slide_count", "target_slide_count", "required_slide_count", "num_slides"):
        value = constraints.get(key)
        if type(value) is int and value > 0:
            return value
    return None


def allocate_timing(slides, constraints):
    """Distribute an explicit total across pages without changing authored slide text."""
    duration = constraints.get("duration_seconds")
    if duration is None:
        minutes = constraints.get("duration_minutes")
        if isinstance(minutes, (int, float, Decimal)) and not isinstance(minutes, bool):
            duration = minutes * 60
    if (not slides or not isinstance(duration, (int, float, Decimal)) or isinstance(duration, bool)
            or not len(slides) <= duration <= 86400 or int(duration) != duration):
        return
    weights = {"problem": 3, "method": 4, "result": 5, "discussion": 4, "conclusion": 2}
    known = [slide.get("duration_seconds") for slide in slides]
    if all(type(seconds) is int and seconds > 0 for seconds in known) and sum(known) == duration:
        return
    pages = [weights.get(slide.get("role"), 3) for slide in slides]
    total_weight = sum(pages)
    remaining = int(duration) - len(slides)
    assigned = 0
    cumulative = 0
    for slide, weight in zip(slides, pages):
        cumulative += weight
        end = remaining * cumulative // total_weight
        slide["duration_seconds"] = 1 + end - assigned
        assigned = end


def fallback_slides(case, sources, constraints, warnings):
    fragments = []
    for source in sources:
        if source["kind"] != "research":
            continue
        try:
            blocks = sections(text_content(source, case), Path(source["path"]).suffix.casefold() == ".pdf")
        except (OSError, UnicodeError, ValueError, subprocess.TimeoutExpired) as exc:
            warnings.append(issue("research_text_unavailable", str(exc), source_id=source["source_id"]))
            continue
        fragments.extend((source, heading, locator, body) for heading, locator, body in blocks if body)
    if not fragments:
        return []
    wanted = count_constraint(constraints)
    recognized = [item for item in fragments if role_of(item[1])]
    if not recognized:
        warnings.append(issue("role_needs_review", "Source has no recognized section roles; review the selected excerpt and framing"))
    selected = recognized or fragments
    requested_limit = wanted or constraints.get("max_slides")
    limit = min(requested_limit, 80) if type(requested_limit) is int and requested_limit > 0 else 8
    result = []
    chinese = str(constraints.get("language", "")).lower().startswith(("zh", "中文", "中"))
    first_by_role = {}
    for index, item in enumerate(selected):
        first_by_role.setdefault(role_of(item[1]), index)
    # Reserve room for an actual result and its scope when the deck is short.
    priority = ("result", "conclusion", "problem", "method", "discussion")
    indices = [first_by_role[role] for role in priority if role in first_by_role][:limit]
    for index in range(len(selected)):
        if len(indices) >= limit:
            break
        if index not in indices:
            indices.append(index)
    for index in sorted(indices, key=lambda i: (ROLES.index(role_of(selected[i][1]) or "result"), i)):
        source, heading, locator, body = selected[index]
        role = role_of(heading) or "result"
        sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+|(?<=[。！？])", body) if part.strip()]
        if not sentences:
            continue
        concise = [item for item in sentences if len(item) <= (105 if chinese else 180)]
        clean = [re.sub(r"^[-*•]\s+", "", item) for item in concise]
        title = (clean or [compact(heading) or str(source["source_id"])])[0]
        bullets = [item for item in clean if item != title][:3]
        evidence_id = f"E{len(result) + 1:02}"
        evidence = {"evidence_id": evidence_id, "source_id": source["source_id"], "locator": locator,
                    "quote": compact(body), "status": "observed_fact"}
        notes = note_prompt(role, locator, chinese)
        detail = [sentence for sentence in sentences if re.sub(r"^[-*•]\s+", "", sentence) not in [title, *bullets]]
        if detail:
            notes += "\n" + " ".join(detail)
        if not concise:
            warnings.append(issue("excerpt_exceeds_slide_density", f"Full excerpt retained in notes for {locator}"))
        result.append({"slide_id": f"p{len(result) + 1:02}", "role": role, "claim": title, "title": title, "bullets": bullets,
                       "notes": notes, "evidence": [evidence], "visuals": []})
    if not wanted or wanted < len(result):
        return result
    if len(result) != wanted:
        warnings.append(issue("fixed_count_needs_plan", f"Found {len(result)} evidence-backed slides for a request of {wanted}"))
    return result


def list_text(value, label):
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError(f"{label} must be an array of strings")
    return value


def clean_fields(item):
    if isinstance(item.get("slide_id"), str):
        item["slide_id"] = item["slide_id"].strip()
    value = item.get("duration_seconds")
    if isinstance(value, (str, Decimal, float)) and re.fullmatch(r"\d+(?:\.\d+)?\s*s?", str(value).strip(), re.I):
        seconds = Decimal(str(value).strip().lower().rstrip("s").strip())
        if 0 < seconds <= 86400:
            item["duration_seconds"] = max(1, int(seconds.to_integral_value(rounding="ROUND_HALF_UP")))


def proof_fields(raw):
    proof = dict(raw)
    for key, aliases in {"evidence_id": ("id",), "source_id": ("source",),
                         "locator": ("source_locator", "location", "page"), "excerpt": ("quote", "text")}.items():
        for alias in aliases:
            if key not in proof and alias in raw:
                proof[key] = raw[alias]
    if type(proof.get("locator")) is int:
        proof["locator"] = f"PDF p. {proof['locator']}"
    if "excerpt" in proof:
        if "quote" in proof and proof["quote"] != proof["excerpt"]:
            raise ValueError("conflicting quote and excerpt")
        proof["quote"] = proof["excerpt"]
    status = str(proof.get("status", "observed_fact")).strip().lower()
    proof["status"] = {"verified": "observed_fact", "observed": "observed_fact", "fact": "observed_fact",
                       "inferred": "inference", "derived": "inference", "missing": "unverified_or_missing",
                       "unverified": "unverified_or_missing"}.get(status, status)
    return proof


def prepared_evidence(value, slide_id, source_index, documents, warnings):
    items = []
    reserved = {str(row.get("evidence_id") or row.get("id")) for row in value or [] if isinstance(row, dict)}
    for idx, raw in enumerate(value or [], 1):
        if not isinstance(raw, dict):
            raise ValueError(f"{slide_id}: evidence entries must be objects with source_id and locator")
        proof = proof_fields(raw)
        if not str(proof.get("evidence_id") or "").strip():
            ident = f"{slide_id}-e{idx}"
            while ident in reserved:
                ident += "-auto"
            proof["evidence_id"] = ident
            reserved.add(ident)
        key = proof.get("source_id")
        source = source_index.get(key) if isinstance(key, str) else None
        document = documents.get(key) if source else None
        quote = proof.get("quote") or ""
        locator = proof.get("locator")
        if proof.get("status") not in {"observed_fact", "inference", "unverified_or_missing"}:
            raise ValueError(f"{slide_id}: unknown evidence status")
        if (not source or not isinstance(locator, str) or not locator.strip() or not isinstance(quote, str)
                or (document is None and (quote or source["kind"] in {"research", "data", "material", "task"}))
                or (quote and not quote_matches(source, document, locator.strip(), quote))):
            proof["status"] = "unverified_or_missing"
            warnings.append(issue("evidence_locator_unverified", "Evidence source, location or quoted text could not be matched",
                                  slide_id=slide_id, evidence_id=proof["evidence_id"]))
        elif proof["status"] == "inference" and not (isinstance(proof.get("reasoning"), str) and proof["reasoning"].strip()):
            proof["status"] = "unverified_or_missing"
            warnings.append(issue("inference_basis_missing", "Inference needs a reasoning field",
                                  slide_id=slide_id, evidence_id=proof["evidence_id"]))
        elif document is not None and not quote:
            proof["status"] = "unverified_or_missing"
            warnings.append(issue("evidence_quote_missing", "Provide the exact supporting excerpt from the material",
                                  slide_id=slide_id, evidence_id=proof["evidence_id"]))
        items.append(proof)
    return items


def preserve_numeric(texts, evidence, documents, warnings, slide_id, *, prior=()):
    corpus = set(prior)
    for proof in evidence:
        if proof["status"] != "unverified_or_missing":
            if proof.get("quote") and proof.get("source_id") in documents:
                corpus.update(numbers(proof["quote"]))
    unsupported = sorted({token for text in texts for token in numbers(text)} - corpus)
    if unsupported:
        warnings.append(issue("numeric_source_unverified", "Exact displayed tokens lack a matched source excerpt",
                              slide_id=slide_id, tokens=unsupported))
    return set(unsupported)


def prepared_visual(raw, root, source_index, warnings, slide_id, idx):
    if not isinstance(raw, dict):
        raise ValueError(f"{slide_id}: visuals must be objects")
    value = dict(raw)
    value.setdefault("element_id", f"{slide_id}-v{idx}")
    kind = value.get("kind")
    if kind not in {"image", "chart", "table"}:
        raise ValueError(f"{slide_id}: visual kind must be image, chart or table")
    source = value.get("source")
    if isinstance(source, str):
        source = {"source_id": source}
    if source is None:
        source = {}
    if not isinstance(source, dict):
        raise ValueError(f"{slide_id}: visual source must be an object")
    if any(key in source for key in ("quote", "excerpt", "text")):
        source = proof_fields(source)
    record = source_index.get(source.get("source_id"))
    if record is None and value.get("path"):
        try:
            path = safe_path(value["path"], root)
            record = next((item for item in source_index.values() if item["path"] == str(path)), None)
        except (OSError, ValueError):
            pass
    if record:
        source.setdefault("source_id", record["source_id"])
        source.setdefault("locator", record.get("locator") or Path(record["path"]).name)
    if not record or not source.get("locator"):
        warnings.append(issue("visual_source_unverified", "Visual needs a resolvable source and locator",
                              slide_id=slide_id, element_id=value["element_id"]))
    value["source"] = source
    if any(not value.get(key) for key in ("label", "caption", "unit")):
        warnings.append(issue("visual_caption_incomplete", "Visual needs original number, full caption and units or explicit “not applicable”",
                              slide_id=slide_id, element_id=value["element_id"]))
    if kind == "chart" and record and record["kind"] == "figure":
        warnings.append(issue("raster_only", "A bitmap cannot supply editable series. Cite the original image.",
                              source_id=record["source_id"], slide_id=slide_id))
        value.pop("series", None)
        value.pop("categories", None)
        value.pop("data_path", None)
        value.update(kind="image", path=record["path"])
        kind = "image"
    if kind == "image":
        path_name = value.get("path") or (record["path"] if record else None)
        if path_name:
            try:
                value["path"] = str(safe_path(path_name, root))
            except (OSError, ValueError) as exc:
                # Preserve a missing image request so the writer can report its actual omission.
                warnings.append(issue("image_unavailable", f"{path_name}: {exc}", slide_id=slide_id,
                                      element_id=value["element_id"]))
                value.pop("path", None)
        else:
            warnings.append(issue("image_unavailable", "Image file was not supplied", slide_id=slide_id,
                                  element_id=value["element_id"]))
        return value
    csv_value = value.get("data_path")
    if not csv_value and record and Path(record["path"]).suffix.lower() in {".csv", ".tsv"}:
        csv_value = record["path"]
    rows = None
    if csv_value:
        try:
            csv_path = safe_path(csv_value, root)
            delim = "\t" if csv_path.suffix.casefold() == ".tsv" else ","
            rows = list(csv.reader(io.StringIO(extract_text(csv_path)), delimiter=delim))
            if not rows or len(rows[0]) < 2 or any(len(row) != len(rows[0]) for row in rows):
                raise ValueError("data attachment must be a rectangular table with two or more columns")
            value["data_path"] = str(csv_path)
            value["data_sha256"] = fingerprint(csv_path)["sha256"]
        except (OSError, ValueError, csv.Error) as exc:
            warnings.append(issue("visual_data_unavailable", str(exc), slide_id=slide_id,
                                  element_id=value["element_id"]))
    if kind == "table" and rows is not None and "rows" not in value:
        value["rows"] = rows
    if kind == "table" and "rows" in value:
        value["rows"] = [[exact_cell(cell) for cell in row] for row in value["rows"]]
        if rows is not None and value["rows"] != rows:
            value["rows"] = []
            warnings.append(issue("table_source_mismatch", "Declared table cells differ from the exact attachment",
                                  slide_id=slide_id, element_id=value["element_id"]))
    if kind == "chart" and rows is not None and "series" not in value and "categories" not in value:
        value["categories"] = [row[0] for row in rows[1:]]
        value["series"] = [{"name": name, "values": [row[index] for row in rows[1:]]}
                           for index, name in enumerate(rows[0][1:], 1)]
    if kind == "chart" and "series" in value:
        value["categories"] = list(map(exact_cell, value.get("categories", [])))
        value["series"] = [{"name": exact_cell(series["name"]), "values": list(map(exact_cell, series["values"]))}
                           for series in value["series"]]
        if rows is not None:
            header = rows[0][1:]
            cells = rows[1:]
            series_matches = all(series["name"] in header and series["values"] ==
                                 [row[header.index(series["name"]) + 1] for row in cells]
                                 for series in value["series"])
            if not series_matches or value["categories"] != [row[0] for row in cells]:
                value["series"] = []
                warnings.append(issue("chart_source_mismatch", "Exact chart values or category order differ from the attachment",
                                      slide_id=slide_id, element_id=value["element_id"]))
    if rows is None and kind in {"chart", "table"}:
        # An extracted data table may be native when its complete numeric cells can be traced to the cited excerpt.
        quote = source.get("quote", "")
        provided = ([cell for row in value.get("rows", []) for cell in row] if kind == "table" else
                    [cell for series in value.get("series", []) for cell in series.get("values", [])])
        known = set(numbers(quote))
        has_digits = {part for cell in provided for part in numbers(cell)}
        verified_quote = False
        if (record and isinstance(quote, str) and quote and isinstance(source.get("locator"), str)
                and record["kind"] in {"research", "material", "data"}):
            try:
                verified_quote = quote_matches(record, extract_text(Path(record["path"])), source["locator"], quote)
            except (ValueError, OSError, subprocess.TimeoutExpired):
                pass
        if not provided or not verified_quote or not has_digits <= known:
            value.pop("rows", None)
            value.pop("series", None)
            warnings.append(issue("native_data_unverified", "No real data table or exact cited source excerpt supports this visual",
                                  slide_id=slide_id, element_id=value["element_id"]))
    return value


def normalize_language(value):
    text = str(value or "en-US").strip()
    if text.casefold() in {"chinese", "zh", "中文", "简体中文"}:
        return "zh-CN"
    if text.casefold() in {"english", "en", "英文", "英语"}:
        return "en-US"
    return text if re.fullmatch(r"[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,8})*", text) else "en-US"


def normalize_slide(raw, index, root, sources, documents, constraints, warnings):
    if not isinstance(raw, dict):
        raise ValueError("each slide must be an object")
    slide = dict(raw)
    clean_fields(slide)
    slide_id = slide.setdefault("slide_id", f"p{index:02}")
    if not isinstance(slide_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", slide_id):
        raise ValueError("slide_id must be a nonempty identifier")
    role = role_of(str(slide.get("role", "")))
    if role is None:
        raise ValueError(f"{slide_id}: role must be problem, method, result, discussion or conclusion")
    slide["role"] = role
    raw_title = slide.get("title", slide.get("claim"))
    if not isinstance(raw_title, str) or not raw_title.strip():
        raise ValueError(f"{slide_id}: title is required")
    slide["title"] = compact(raw_title)
    slide["language"] = normalize_language(slide.get("language") or constraints.get("language"))
    slide["bullets"] = [compact(line) for line in list_text(slide.get("bullets", []), "bullets") if line.strip()]
    notes = slide.get("notes", "")
    if isinstance(notes, list):
        notes = "\n".join(list_text(notes, "notes"))
    if not isinstance(notes, str):
        raise ValueError(f"{slide_id}: notes must be text")
    slide["evidence"] = prepared_evidence(slide.get("evidence"), slide_id, sources, documents, warnings)
    if not slide["evidence"]:
        warnings.append(issue("slide_evidence_missing", "Page needs a source locator", slide_id=slide_id))
    for proof in slide["evidence"]:
        if proof["status"] == "unverified_or_missing":
            warnings.append(issue("slide_evidence_partial", "Page contains unverified evidence", slide_id=slide_id,
                                  evidence_id=proof["evidence_id"]))
    note_lines = [line for line in notes.splitlines() if not line.startswith(("Check the material at ", "核对材料位置："))]
    unsupported = preserve_numeric([slide["title"], *slide["bullets"], *note_lines, slide.get("claim", "")],
                                   slide["evidence"], documents, warnings, slide_id)
    if unsupported:
        allowed = lambda line: not set(numbers(line)) & unsupported
        if not allowed(slide["title"]):
            localized = dict(zip(ROLES, ("研究问题", "研究方法", "研究结果", "讨论与限制", "研究结论")))
            slide["title"] = localized[role] if slide["language"].startswith("zh") else role.title()
        if not allowed(slide.get("claim", "")):
            slide.pop("claim", None)
        slide["bullets"] = [line for line in slide["bullets"] if allowed(line)]
        notes = "\n".join(line for line in notes.splitlines()
                          if line.startswith(("Check the material at ", "核对材料位置：")) or allowed(line))
    shown, summary = slide["bullets"][:4], slide["bullets"][4:]
    visible = {slide["title"], *shown}
    notes = "\n".join(line for line in notes.splitlines() if compact(line) not in visible).strip()
    if not notes:
        locator = next((e.get("locator") for e in slide["evidence"] if e.get("locator")), None)
        if locator:
            notes = note_prompt(role, locator, slide["language"].startswith("zh"))
    if summary:
        notes = "\n".join([notes, *summary]).strip()
    slide["bullets"], slide["notes"] = shown, notes
    assets = slide.get("visuals", [])
    if not isinstance(assets, list):
        raise ValueError(f"{slide_id}: visuals must be a list")
    slide["visuals"] = [prepared_visual(item, root, sources, warnings, slide_id, i)
                        for i, item in enumerate(assets, 1)]
    asset_ids = [item["element_id"] for item in slide["visuals"]]
    if len(set(asset_ids)) != len(asset_ids):
        raise ValueError(f"{slide_id}: visual element identifiers must be unique")
    return slide


def constraints_of(case, provided):
    result = dict(case.get("constraints") or {})
    for key in ("audience", "language", "duration_seconds", "duration_minutes",
                "slide_count", "target_slide_count", "min_slides", "max_slides"):
        if key in case:
            result.setdefault(key, case[key])
    result.update(provided.get("constraints") or {})
    clean_fields(result)
    return result


def deck_source(inventory_data, role, explicit, root, warnings):
    if explicit:
        try:
            return str(safe_path(explicit, root))
        except (OSError, ValueError) as exc:
            warnings.append(issue(f"{role}_unavailable", str(exc)))
            return None
    matches = [item["path"] for item in inventory_data["sources"] if item["kind"] == role]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        warnings.append(issue(f"{role}_ambiguous", f"Select an explicit {role} path from the case attachments",
                              candidates=matches))
    return None


def mode_of(case, provided, inventory_data):
    mode = str(provided.get("mode") or case.get("mode") or "").casefold()
    if mode in {"generate", "generation", "create", "a"}:
        return "generate"
    if mode in {"edit", "editing", "revision", "iterate", "b"}:
        return "edit"
    if provided.get("edits") or case.get("edits") or any(item["kind"] == "starter" for item in inventory_data["sources"]):
        return "edit"
    return "generate"


def normalize_edit(raw, idx, root, sources, documents, constraints, baseline, warnings):
    if not isinstance(raw, dict):
        raise ValueError("each edit must be an object")
    edit = dict(raw)
    clean_fields(edit)
    names = [str(edit[key]).strip().lower() for key in ("op", "operation", "action", "type") if key in edit]
    if not names or len(set(names)) != 1:
        raise ValueError("missing or conflicting edit operation")
    edit["op"] = names[0]
    if "asset" in edit and "visual" not in edit:
        edit["visual"] = edit["asset"]
    edit_id = edit.setdefault("edit_id", f"edit-{idx:02}")
    if not isinstance(edit_id, str) or not edit_id.strip():
        raise ValueError("edit_id must be a nonempty string")
    operation = edit.get("op")
    if operation == "insert":
        edit["slide"] = normalize_slide(edit.get("slide"), idx, root, sources, documents, constraints, warnings)
        return edit
    target = str(edit.get("slide_id") or edit.get("slide_number") or edit_id)
    if operation in {"update_chart", "update_table", "update_image", "add_visual"}:
        visual = dict(edit.get("visual") or {})
        visual.setdefault("element_id", edit_id + "-visual")
        if operation != "add_visual":
            visual.setdefault("kind", operation.removeprefix("update_"))
        edit["visual"] = prepared_visual(visual, root, sources, warnings, target, 1)
        if operation == "update_chart" and edit["visual"]["kind"] != "chart":
            warnings.append(issue("edit_not_applied", "Retained starting chart pending real source data", edit_id=edit_id))
            return None
        return edit
    if edit.get("language"):
        edit["language"] = normalize_language(edit["language"])
    texts = []
    for key in ("title", "notes", "text", "claim", "bullets", "texts", "new_text", "new_paragraphs"):
        value = edit.get(key)
        if isinstance(value, list):
            texts.extend(list_text(value, key))
        elif isinstance(value, str):
            texts.append(value)
    if not texts:
        return edit
    proofs = edit.get("evidence") or []
    if not proofs and isinstance(edit.get("source"), dict) and ("source_id" in edit["source"] or "source" in edit["source"]):
        proof = proof_fields(edit["source"])
        source = sources.get(proof["source_id"])
        if source and source["kind"] != "task":
            proofs = [proof]
    edit["evidence"] = prepared_evidence(proofs, target, sources, documents, warnings)
    original = next((page for page in baseline.get("slides", []) if
                     (edit.get("slide_id") and page.get("slide_id") == edit["slide_id"])
                     or (not edit.get("slide_id") and edit.get("slide_number") == page.get("slide_number"))), {})
    # Restrict the prior-deck exemption to visible/notes contents, not internal shape IDs and transforms.
    allowed = set(numbers(original.get("title", "") or ""))
    original_notes = original.get("notes") or ""
    allowed.update(numbers(" ".join(original_notes) if isinstance(original_notes, list) else original_notes))
    for shape in original.get("elements", []) or []:
        for key in ("text", "texts", "paragraphs"):
            contents = shape.get(key) or ""
            allowed.update(numbers(" ".join(contents) if isinstance(contents, list) else contents))
    unsupported = preserve_numeric(texts, edit["evidence"], documents, warnings, target, prior=allowed)
    if unsupported:
        warnings.append(issue("edit_not_applied", "Preserved the prior page because proposed text introduced unverified numbers",
                              edit_id=edit_id, slide_id=target, tokens=sorted(unsupported)))
        return None
    return edit


def prepare_plan(case, given, info, root, starter_inspection=None):
    if not isinstance(given, dict):
        raise ValueError("the execution plan must be a JSON object")
    warnings = list(info["uncertainty"])
    constraints = constraints_of(case, given)
    mode = mode_of(case, given, info)
    starter = deck_source(info, "starter", given.get("starter"), root, warnings)
    template = deck_source(info, "template", given.get("template"), root, warnings)
    candidates = [item["path"] for item in info["sources"] if item["kind"] == "deck"]
    if mode == "edit" and not starter and len(candidates) == 1:
        starter = candidates[0]
    if mode == "edit" and not starter:
        warnings.append(issue("starter_required", "Editing requires an explicitly identified starting PPTX"))
    if mode == "generate" and not template and candidates:
        warnings.append(issue("template_role_unconfirmed", "Available PPTX role needs confirmation before template use",
                              candidates=candidates))
    if mode == "edit" and template and template != starter:
        candidate = info.get("decks", {}).get("template", {})
        baseline = starter_inspection or {}
        designs = set(candidate.get("design_parts", {}).values())
        existing = set(baseline.get("design_parts", {}).values())
        if not designs or not designs <= existing or candidate.get("size_emu") != baseline.get("size_emu"):
            warnings.append(issue("separate_template_requires_scope",
                                  "The separate template design differs from the starting deck. The scoped edit retains the starting design."))
    source_index = {item["source_id"]: item for item in info["sources"]}
    documents = {}
    for source in info["sources"]:
        if source["kind"] not in {"research", "data", "material", "task"}:
            continue
        try:
            documents[source["source_id"]] = text_content(source, case)
        except (OSError, ValueError, UnicodeError, subprocess.TimeoutExpired) as exc:
            if source["kind"] == "research":
                warnings.append(issue("source_text_unverified", str(exc), source_id=source["source_id"]))
            continue
    metadata = given.get("slide_metadata") or case.get("slide_metadata") or []
    if not isinstance(metadata, list):
        raise ValueError("slide_metadata must be an array")
    edits, slides = [], []
    if mode == "generate":
        specs = given.get("slides") or case.get("slides") or []
        if not specs:
            specs = fallback_slides(case, info["sources"], constraints, warnings)
            # Case-labelled visual assets may be assigned by their exact figure/table mention only.
            for source in info["sources"]:
                label = source.get("label")
                if not label or source["kind"] not in {"figure", "data"}:
                    continue
                mention = re.compile(r"(?<![A-Za-z0-9])" + re.escape(str(label)) + r"(?![A-Za-z0-9])", re.I)
                candidates = [slide for slide in specs if mention.search(" ".join([slide["title"], *slide["bullets"]]))]
                if len(candidates) != 1:
                    warnings.append(issue("visual_assignment_needed", "Give an explicit slide for this exhibit",
                                          source_id=source["source_id"], label=label))
                    continue
                requested = source.get("visual_kind") or ("chart" if source.get("chart_type") else "table")
                kind = "image" if source["kind"] == "figure" else requested
                if kind == "image" and (source.get("chart_type") or source.get("visual_kind") == "chart"):
                    warnings.append(issue("raster_only", "No source table for chart reconstruction. Retained original image.",
                                          source_id=source["source_id"]))
                candidates[0]["visuals"].append({"kind": kind, "chart_type": source.get("chart_type") or "column",
                                                "source": {"source_id": source["source_id"]}, "label": label,
                                                "caption": source.get("caption"), "unit": source.get("unit")})
        if not isinstance(specs, list) or len(specs) > 80:
            raise ValueError("generation requires a list of up to 80 slides")
        slides = [normalize_slide(spec, i, root, source_index, documents, constraints, warnings)
                  for i, spec in enumerate(specs, 1)]
        if len({slide["slide_id"] for slide in slides}) != len(slides):
            raise ValueError("slide_id must be unique across the deck")
        allocate_timing(slides, constraints)
    else:
        normalized_metadata = []
        for page in metadata:
            if not isinstance(page, dict):
                raise ValueError("each slide_metadata entry must be an object")
            page = dict(page)
            clean_fields(page)
            target = str(page.get("slide_id") or page.get("slide_number") or "")
            page["evidence"] = prepared_evidence(page.get("evidence"), target, source_index, documents, warnings)
            if page.get("role"):
                page["role"] = role_of(page["role"]) or page["role"]
            normalized_metadata.append(page)
        # A starter reference documents inherited content, never independent scientific verification.
        origin = next((item for item in info["sources"] if item["path"] == starter), None)
        if origin:
            for page in (starter_inspection or {}).get("slides", []):
                normalized_metadata.append({"slide_id": page["slide_id"], "evidence": [{
                    "source_id": origin["source_id"], "evidence_id": "origin-" + page["slide_id"],
                    "locator": f"Original slide {page['slide_number']} · {page['part']}",
                    "status": "observed_fact", "scope": "starting slide only"}]})
        metadata = normalized_metadata
        instructions = given.get("edits") or case.get("edits") or []
        if not isinstance(instructions, list) or len(instructions) > 240:
            raise ValueError("edit mode accepts a list of up to 240 localized instructions")
        edits = [normalize_edit(raw, i, root, source_index, documents, constraints,
                                starter_inspection or {}, warnings) for i, raw in enumerate(instructions, 1)]
        edits = [edit for edit in edits if edit is not None]
        if len({edit["edit_id"] for edit in edits}) != len(edits):
            raise ValueError("edit_id must be unique within a round")
        if not edits:
            warnings.append(issue("localized_plan_required", "Provide the requested pages, operations and source-backed replacements in an edit plan"))
    # Preserve gaps when a normalized plan is used for a subsequent build or edit.
    for warning in given.get("uncertainty", []):
        if isinstance(warning, dict) and warning not in warnings:
            warnings.append(warning)
    return {"mode": mode, "starter": starter, "template": template, "constraints": constraints,
            "sources": info["sources"], "slides": slides, "edits": edits, "slide_metadata": metadata,
            "uncertainty": warnings, "result_fields": given.get("result_fields") or case.get("result_fields") or {}}
