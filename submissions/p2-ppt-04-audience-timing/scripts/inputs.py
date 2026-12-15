"""Read actual inputs and bind evidence to file fingerprints and excerpt locations."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import unicodedata

from pdf_text import extract_pages
from pathlib import Path


ROLES = ("problem", "insight", "method", "evidence", "limitations", "conclusion")
STRENGTHS = ("unverified_or_missing", "bounded_inference", "supporting_analysis", "direct_experiment")
TOPICS = ("assumptions", "mechanism", "baselines", "data", "limitations")
TEXT_EXTENSIONS = {".md", ".txt", ".csv", ".tsv", ".json", ".pdf", ".tex", ".rst"}
MATERIAL_KEYS = ("sources", "materials", "source_files", "input_files", "inputs", "input",
                 "provided_materials", "source_materials", "paper", "paper_path", "paper_file",
                 "assets", "files", "attachments", "material_files", "resources", "artifacts")
PATH_KEYS = ("path", "file", "file_path", "filename", "local_path", "relative_path", "source_path",
             "artifact_path", "material_path")
CONTAINERS = ("target", "presentation", "presentation_requirements", "talk", "brief", "requirements",
              "constraints", "parameters", "presentation_constraints", "slide_requirements",
              "audience_brief", "input", "inputs", "case", "task", "settings", "slides")
NUMBER = re.compile(r"(?<![A-Za-z\d_])(?<![A-Za-z]-)[-−+]?\d+(?:[.,]\d+)*(?:[eE][+-]?\d+)?(?:\s*[%％])?")
SECTION_ROLE = {
    "limitations": r"limit|caveat|threat|unknown|future work|局限|限制|边界|待验|展望",
    "conclusion": r"conclu|takeaway|summary|结论|总结|小结",
    "evidence": r"result|evaluat|finding|performance|实验结果|关键证据|评估|结果",
    "method": r"method|mechanis|protocol|procedure|implementation|方法|流程|机制|实现",
    "insight": r"insight|hypothe|contribution|novel|洞察|假设|创新|贡献",
    "problem": r"abstract|introduc|backgrou|problem|motiv|摘要|引言|背景|问题",
}
TOPIC_PATTERN = {
    "assumptions": r"assum|hypothe|precondition|假设|前提",
    "mechanism": r"mechanis|component|protocol|pipeline|机制|模块|流程|步骤",
    "baselines": r"baselin|compar|fair|control|基线|对照|比较|公平",
    "data": r"dataset|sample|denominator|metric|split|样本|数据|指标|分母|口径",
    "limitations": r"limit|caveat|unknown|ablat|generaliz|限制|局限|消融|外推|待验|边界",
}


def read_json(path):
    with Path(path).open(encoding="utf-8-sig") as stream:
        value = json.load(stream)
    check_keys(value)
    return value


def check_keys(value):
    if isinstance(value, dict):
        if "_".join(("unit", "id")) in value:
            raise ValueError("An input contains a reserved identifier key")
        for child in value.values():
            check_keys(child)
    elif isinstance(value, list):
        for child in value:
            check_keys(child)


def write_json(path, value):
    check_keys(value)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix=".p04-", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def issue(kind, message, **context):
    return {"kind": kind, "message": message, **context}


def fingerprint(path):
    with Path(path).open("rb") as stream:
        digest = hashlib.sha256()
        size = 0
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
            size += len(block)
    return {"sha256": digest.hexdigest(), "bytes": size}


def resolve_path(base, value):
    path = Path(value)
    return (base / path if not path.is_absolute() else path).resolve()


def configured(case, *keys):
    """Prefer structured settings and keep exact false/zero values for validation."""
    pending = [case]
    while pending:
        node = pending.pop(0)
        for key in keys:
            if key in node and node[key] is not None and node[key] != "":
                return node[key]
        pending.extend(node[key] for key in CONTAINERS if isinstance(node.get(key), dict))
    return None


def path_value(value):
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return next((value[key] for key in PATH_KEYS if isinstance(value.get(key), str)), None)
    return None


def normalize(value):
    return " ".join(value.split())


def numbers(value):
    result = set()
    for part in NUMBER.findall(str(value)):
        part = "".join(part.split()).replace("−", "-").replace("％", "%")
        part = re.sub(r"(?<=\d),(?=\d{3}(?:,|\.|[eE%]|$))", "", part)
        part = re.sub(r"\.(\d*?)0+(?=[eE%]|$)", lambda m: "." + m[1] if m[1] else "", part)
        result.add(part)
    return result


ROLE_ALIASES = {
    "background": "problem", "motivation": "problem", "question": "problem",
    "hypothesis": "insight", "innovation": "insight", "contribution": "insight",
    "approach": "method", "methods": "method", "methodology": "method",
    "result": "evidence", "results": "evidence", "findings": "evidence", "analysis": "evidence",
    "limitation": "limitations", "scope": "limitations", "caveats": "limitations",
    "summary": "conclusion", "conclusions": "conclusion", "takeaway": "conclusion",
}
STRENGTH_ALIASES = {
    "direct": "direct_experiment", "experimental": "direct_experiment",
    "analysis": "supporting_analysis", "supporting": "supporting_analysis",
    "tentative": "bounded_inference", "inference": "bounded_inference", "bounded": "bounded_inference",
    "missing": "unverified_or_missing", "unverified": "unverified_or_missing",
}


def _alias(value, aliases):
    key = re.sub(r"[\s-]+", "_", str(value).strip().lower())
    return aliases.get(key, key)


def material_records(value, label=""):
    if isinstance(value, str):
        if Path(value).suffix.lower() in TEXT_EXTENSIONS | {".png", ".jpg", ".jpeg", ".svg", ".pptx", ".potx", ".docx", ".xlsx"}:
            yield {"path": value, "role": label}
    elif isinstance(value, list):
        for item in value:
            yield from material_records(item, label)
    elif isinstance(value, dict):
        if path_value(value):
            yield {"role": label, **value}
        else:
            for key, item in value.items():
                yield from material_records(item, key)


def extract_text(path):
    """Return source pages as text after actual extraction; page breaks are preserved."""
    if path.suffix.lower() == ".pdf":
        tool = shutil.which("pdftotext")
        pages = []
        if tool:
            try:
                process = subprocess.run([tool, "-layout", str(path), "-"], capture_output=True, timeout=35)
                if not process.returncode:
                    pages = process.stdout.decode("utf-8").split("\f")
            except (OSError, UnicodeError, subprocess.TimeoutExpired):
                pass
        if not any(page.strip() for page in pages):
            pages = extract_pages(path)
        if not any(page.strip() for page in pages):
            raise ValueError("PDF has no extracted text; inspect the actual pages with OCR or visually")
        return pages
    if path.suffix.lower() not in TEXT_EXTENSIONS:
        return []
    return [path.read_text(encoding="utf-8-sig")]


def _source_inventory(case, case_path, task_path, evidence_path, template):
    root = case_path.parent
    explicit = []
    for key in MATERIAL_KEYS:
        for record in material_records(case.get(key), key):
            explicit.append(record)
    if not explicit:
        for container in ("input", "inputs", "resources"):
            value = case.get(container)
            if isinstance(value, dict):
                explicit.extend(material_records(value))
    # Discover adjacent files only when the case did not identify any textual material.
    # Adding a diagnostic or export beside an explicit manifest must not alter provenance.
    candidates = list(explicit)
    exclusions = {case_path, task_path, evidence_path, template}
    manifest = {"case.json", "task.md", "result.json", "schema.json", "evidence.json"}
    explicit_text = any(Path(path_value(record)).suffix.lower() in TEXT_EXTENSIONS for record in explicit)
    if not explicit_text:
        for path in sorted(root.iterdir()):
            if (path.is_file() and path.name.lower() not in manifest and path.resolve() not in exclusions
                    and path.suffix.lower() in TEXT_EXTENSIONS | {".png", ".jpg", ".jpeg", ".svg", ".docx", ".xlsx"}):
                candidates.append({"path": str(path)})
    for path, role, identifier in ((case_path, "case", "input-case"), (task_path, "task", "input-task"),
                                   (template, "template", "input-template"), (evidence_path, "evidence_manifest", "input-evidence")):
        if path is not None:
            candidates.insert(0, {"path": str(path), "role": role, "source_id": identifier})
    sources, pages, aliases, warnings = [], {}, {}, []
    paths_used = {}
    for record in candidates:
        path = resolve_path(root, path_value(record))
        requested = str(record.get("source_id") or record.get("id") or "")
        if path in paths_used:
            identifier = paths_used[path]
            if requested:
                aliases[requested] = identifier
            continue
        identifier = requested or "src-" + re.sub(r"[^\w.-]", "-", path.stem.lower())
        original_identifier = identifier
        counter = 2
        while identifier in pages:
            identifier = f"{original_identifier}-{counter}"
            counter += 1
        if requested and requested in aliases and aliases[requested] != identifier:
            warnings.append(issue("duplicate_source_id", f"Source identifier is ambiguous: {requested}", source_id=identifier))
        else:
            for alias in (requested, path.name, str(path), path_value(record)):
                if alias:
                    aliases.setdefault(alias, identifier)
        paths_used[path] = identifier
        role = record.get("role", "")
        if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".svg"}:
            role = "visual_asset"
        source = {"source_id": identifier, "path": str(path), "role": role or "material",
                  "version": str(record.get("version") or record.get("revision") or "unspecified"),
                  "publication_type": str(record.get("publication_type") or record.get("publication_status") or
                                          ("task_input" if role in {"case", "task", "template", "evidence_manifest"} else "unspecified"))}
        pages[identifier] = []
        if not path.is_file():
            source["status"] = "missing"
            warnings.append(issue("missing_source", f"Source file is absent: {path.name}", source_id=identifier))
        else:
            source.update(fingerprint(path), status="read")
            try:
                pages[identifier] = extract_text(path)
                if any("\ufffd" in page for page in pages[identifier]):
                    warnings.append(issue("source_glyph_loss", f"Replacement character in extracted text: {path.name}", source_id=identifier))
            except (UnicodeError, ValueError, OSError, subprocess.TimeoutExpired) as error:
                source["status"] = "text_unavailable"
                warnings.append(issue("source_extraction", str(error), source_id=identifier))
        sources.append(source)
    return sources, pages, aliases, warnings


def locate(source_pages, quote, locator, source_extension):
    """Find the quotation in the requested page/line span and record observed coordinates."""
    quotation = quote.strip()
    if not quotation:
        return None
    page_match = re.search(r"(?:\b(?:page|p\.?)\s*|第\s*(?=\d+\s*页))(\d+)", locator, re.I)
    line_match = re.search(r"(?:\blines?\s*|第\s*(?=\d+(?:\s*[-–—至]\s*\d+)?\s*行))(\d+)(?:\s*[-–—至]\s*(\d+))?", locator, re.I)
    for exact in (True, False):
        needle = quotation if exact else folded(quotation)
        matches = []
        for page_num, page in enumerate(source_pages, 1):
            if page_match and page_num != int(page_match[1]):
                continue
            lines = page.splitlines()
            first, last = 1, len(lines)
            if line_match:
                first = int(line_match[1])
                last = int(line_match[2] or first)
                if first < 1 or last < first or last > len(lines):
                    continue
            window = lines[first-1:last]
            if exact:
                joined = "\n".join(window)
                start = joined.find(needle)
                if start < 0:
                    continue
                if not line_match:
                    first += joined.count("\n", 0, start)
                    last = first + needle.count("\n")
            else:
                rows = [(i, folded(line)) for i, line in enumerate(window, first)]
                joined = " ".join(value for _, value in rows if value)
                start = joined.find(needle)
                if start < 0:
                    continue
                if not line_match:
                    offset = 0
                    for index, value in rows:
                        if not value:
                            continue
                        if offset <= start < offset + len(value):
                            first = index
                        if start + len(needle) <= offset + len(value):
                            last = index
                            break
                        offset += len(value) + 1
            matches.append({"page": page_num if source_extension == ".pdf" else None,
                            "line_start": first, "line_end": last})
        if matches:
            return matches[0] if len(matches) == 1 else None
    return None


def folded(text):
    return normalize(unicodedata.normalize("NFKC", text))


def search_sources(context, query, source, limit):
    needle = folded(query).casefold()
    if not needle or limit < 1:
        raise ValueError("Supply a nonempty query and a positive limit")
    for record in context["sources"]:
        key = record["source_id"]
        if source and source != key or record["role"] in {"case", "task", "evidence_manifest", "template"}:
            continue
        pdf = Path(record["path"]).suffix.lower() == ".pdf"
        for page, text in enumerate(context["pages"][key], 1):
            for line, raw in enumerate(text.splitlines(), 1):
                if needle in folded(raw).casefold():
                    locator = (f"p. {page}, " if pdf else "") + f"line {line}"
                    yield {"source_id": key, "locator": locator, "quote": raw.strip()}
                    limit -= 1
                    if not limit:
                        return


def infer_topics(value):
    return [topic for topic, pattern in TOPIC_PATTERN.items() if re.search(pattern, value, re.I)]


def _fallback_items(sources, pages):
    items = []
    title = ""
    for source in sources:
        identifier = source["source_id"]
        path = Path(source["path"])
        if (source["role"] in {"case", "task", "evidence_manifest", "template", "visual_asset"}
                or path.suffix.lower() in {".csv", ".tsv", ".json"}):
            continue
        role, section = None, ""
        for page_num, page in enumerate(pages[identifier], 1):
            for line_num, raw in enumerate(page.splitlines(), 1):
                line = normalize(raw)
                if not line or line.startswith(("|", ">", "!", "```")) or "\ufffd" in line:
                    continue
                heading = re.sub(r"^(?:#+\s*|\d+(?:\.\d+)*\.?\s+)", "", line)
                recognized = next((name for name, pattern in SECTION_ROLE.items()
                                   if len(heading) <= 65 and re.search(pattern, heading, re.I)), None)
                if line.startswith("#") or (recognized and not re.search(r"[。！？.!?]$", line)):
                    if not title and line.startswith("# "):
                        title = heading
                    if recognized:
                        role, section = recognized, heading
                    continue
                if len(line) < 20 or role is None:
                    continue
                candidates = re.split(r"(?<=[。！？])|(?<=[.!?])\s+(?=[A-Z])", line)
                for sentence in candidates:
                    sentence = sentence.strip()
                    if not 18 <= len(sentence) <= 165:
                        continue
                    location = (f"p. {page_num}, line {line_num}" if path.suffix.lower() == ".pdf"
                                else f"line {line_num}")
                    strength = "supporting_analysis"
                    if role in {"insight", "conclusion"}:
                        strength = "bounded_inference"
                    items.append({"evidence_id": f"extracted-{len(items) + 1:03}", "source_id": identifier,
                                  "role": role, "locator": location, "quote": sentence,
                                  "claim": sentence, "strength": strength,
                                  "qa_topics": infer_topics(section + " " + sentence)})
                if len(items) == 70:
                    return title, items
    return title, items[:70]


def visual_items(raw, item, base, warnings, retain):
    visuals = []
    for index, visual in enumerate(raw, 1):
        if not isinstance(visual, dict):
            continue
        kind = visual.get("kind")
        identifier = str(visual.get("element_id") or f"{item['evidence_id']}-visual-{index}")
        asset = {**visual, "element_id": identifier, "evidence_id": item["evidence_id"]}
        reason = ""
        if kind == "image":
            path = path_value(visual)
            if not path:
                reason = "source image path missing"
            else:
                asset["path"] = str(resolve_path(base, path))
                if not Path(asset["path"]).is_file():
                    reason = f"source image missing: {Path(asset['path']).name}"
        elif kind in {"chart", "table", "equation"}:
            if kind == "chart":
                payload = [row.get("values", ()) for row in visual.get("series", ()) if isinstance(row, dict)]
            elif kind == "table":
                payload = visual.get("rows", ())
            else:
                payload = visual.get("text", "")
            novel = numbers(payload) - numbers(item["quote"])
            # String representations of grids separate adjacent cells with spaces.
            if novel:
                reason = "numeric values absent from the verified excerpt: " + ", ".join(sorted(novel))
            if not payload:
                reason = "empty data"
        else:
            reason = "unsupported or unspecified visual kind"
        if reason or not retain:
            warnings.append(issue("visual_unverified", reason or "visual evidence anchor not verified",
                                  evidence_id=item["evidence_id"], element_id=identifier))
        else:
            visuals.append(asset)
    return visuals


def load_context(case_path, task_path, evidence_override=None, template_override=None):
    case_path = Path(case_path).resolve()
    task_path = Path(task_path).resolve()
    case = read_json(case_path)
    if not isinstance(case, dict) or case.get("case_id") in (None, ""):
        raise ValueError("case.json must be an object with the original case_id")
    task = task_path.read_text(encoding="utf-8-sig") if task_path.is_file() else ""
    root = case_path.parent
    material = configured(case, "evidence_file", "evidence_manifest", "curation_file")
    template_ref = configured(case, "template", "template_pptx", "template_path", "pptx_template",
                              "slide_template", "presentation_template", "template_file")
    if template_ref is None:
        candidates = [path for path in sorted(root.glob("*")) if path.suffix.lower() in {".pptx", ".potx"}
                      and re.search(r"template|模板", path.name, re.I)]
        if len(candidates) == 1:
            template_ref = str(candidates[0])
    evidence_path = (Path(evidence_override).resolve() if evidence_override else
                     resolve_path(root, path_value(material)) if path_value(material) else None)
    template = (Path(template_override).resolve() if template_override else
                resolve_path(root, path_value(template_ref)) if path_value(template_ref) else None)
    sources, pages, aliases, warnings = _source_inventory(case, case_path, task_path, evidence_path, template)
    by_id = {item["source_id"]: item for item in sources}
    evidence = {}
    if evidence_path and evidence_path.is_file():
        evidence = read_json(evidence_path)
    elif isinstance(case.get("evidence"), (list, dict)):
        evidence = case["evidence"]
    elif isinstance(case.get("evidence_items"), list):
        evidence = case["evidence_items"]
    if isinstance(evidence, list):
        evidence = {"items": evidence}
    if not isinstance(evidence, dict) or not isinstance(evidence.get("items", []), list):
        raise ValueError("Evidence input must contain an items array")
    raw_items = evidence.get("items", [])
    title = str(evidence.get("title") or configured(case, "presentation_title", "paper_title", "title") or "")
    mode = "source_linked"
    if not raw_items:
        fallback_title, raw_items = _fallback_items(sources, pages)
        title = title or fallback_title
        mode = "conservative_extraction"
        warnings.append(issue("curation_missing", "Curated evidence was unavailable; only source-anchored excerpts were harvested."))
    items = []
    seen = set()
    for index, raw in enumerate(raw_items, 1):
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        identifier = str(item.get("evidence_id") or f"evidence-{index:03}")
        base, suffix = identifier, 2
        while identifier in seen:
            identifier = f"{base}-{suffix}"
            suffix += 1
        seen.add(identifier)
        source_id = str(item.get("source_id") or "")
        source_id = aliases.get(source_id, source_id)
        if not source_id:
            text_ids = [source["source_id"] for source in sources if source["role"] not in
                        {"case", "task", "evidence_manifest", "template", "visual_asset"} and pages[source["source_id"]]]
            if len(text_ids) == 1:
                source_id = text_ids[0]
        role = _alias(item.get("role", "evidence"), ROLE_ALIASES)
        if role not in ROLES:
            raise ValueError(f"{identifier}: unknown narrative role {role!r}")
        strength = item.get("strength", item.get("evidence_strength", "unverified_or_missing"))
        strength = _alias(strength, STRENGTH_ALIASES)
        if strength not in STRENGTHS:
            raise ValueError(f"{identifier}: unknown evidence strength {strength!r}")
        quote, locator = str(item.get("quote") or ""), str(item.get("locator") or "")
        source = by_id.get(source_id, {})
        anchor = locate(pages.get(source_id, []), quote, locator, Path(source.get("path", "")).suffix.lower())
        missing = str(item.get("missing_reason") or "")
        if not anchor or missing:
            strength = "unverified_or_missing"
            missing = missing or "source excerpt or declared location could not be verified"
        claim = normalize(str(item.get("claim") or quote))
        plain_claim = normalize(str(item.get("plain_claim") or ""))
        detail = normalize(str(item.get("detail") or ""))
        if strength != "unverified_or_missing" and numbers(" ".join((claim, plain_claim, detail))) - numbers(quote):
            strength, missing = "unverified_or_missing", "numerical wording is absent from the verified excerpt"
        record = {"evidence_id": identifier, "source_id": source_id, "locator": locator,
                  "quote": quote, "anchor": anchor, "role": role, "strength": strength,
                  "claim": claim, "plain_claim": plain_claim, "detail": detail,
                  "qa_topics": [topic for topic in item.get("qa_topics", infer_topics(quote)) if topic in TOPICS],
                  "priority": item.get("priority", 0) if type(item.get("priority")) is int else 0,
                  "missing_reason": missing}
        record["visuals"] = visual_items(item.get("visuals") or [], record, root, warnings,
                                        bool(anchor) and strength != "unverified_or_missing")
        for visual in record["visuals"]:
            if visual["kind"] == "image":
                path = Path(visual["path"])
                asset_source = next((value for value in sources if value["path"] == str(path)), None)
                if asset_source is None:
                    asset_source = {"source_id": f"asset-{visual['element_id']}", "path": str(path),
                                    "role": "visual_asset", "version": "unspecified",
                                    "publication_type": "source_asset", "status": "read", **fingerprint(path)}
                    sources.append(asset_source)
                visual["asset_source_id"] = asset_source["source_id"]
        if strength == "unverified_or_missing":
            warnings.append(issue("evidence_unverified", missing or "item marked unverified", evidence_id=identifier,
                                  source_id=source_id, locator=locator))
        items.append(record)
    terms = []
    item_ids = {item["evidence_id"] for item in items if item["strength"] != "unverified_or_missing"}
    for term in evidence.get("terms") or []:
        if (isinstance(term, dict) and term.get("term") and term.get("definition")
                and term.get("evidence_id") in item_ids):
            terms.append({"term": str(term["term"]), "definition": str(term["definition"]),
                          "evidence_id": term["evidence_id"]})
    return {"case": case, "case_path": case_path, "task_path": task_path, "task": task,
            "input_dir": root, "template": template, "evidence_path": evidence_path, "sources": sources,
            "pages": pages, "items": items, "terms": terms, "title": title, "mode": mode, "uncertainty": warnings}
