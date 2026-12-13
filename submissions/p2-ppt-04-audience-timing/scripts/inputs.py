"""Read actual inputs and bind evidence to file fingerprints and excerpt locations."""

from __future__ import annotations

import csv
from decimal import Decimal, InvalidOperation
import unicodedata
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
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
NUMBER = re.compile(r"[-+]?(?:\d{1,3}(?:,\d{3})+(?!\d)|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?(?:\s*%)?")
ROLE_ALIAS = {word: role for role, words in zip(ROLES, (
    "background motivation intro introduction", "hypothesis contribution novelty",
    "approach pipeline architecture mechanism methods", "result results evaluation experiment finding findings",
    "limitation caveat boundary future_work risk", "summary takeaway conclusions")) for word in words.split()}
GRADE_ALIAS = {word: grade for grade, words in zip(STRENGTHS, (
    "unverified missing unknown", "inference bounded tentative", "supporting analysis secondary",
    "direct experimental empirical")) for word in words.split()}
SECTION_ROLE = {
    "limitations": r"only tested|not yet|remains? unclear|尚未|仅在|不足|limit|caveat|threat|unknown|future work|局限|限制|边界|待验|展望",
    "conclusion": r"therefore|in sum|overall|综上|总之|因此|下一步|conclu|takeaway|summary|结论|总结|小结",
    "evidence": r"result|evaluat|finding|performance|实验结果|关键证据|评估|结果",
    "method": r"we use|we implement|采用|算法|method|mechanis|protocol|procedure|implementation|方法|流程|机制|实现",
    "insight": r"we propose|we hypothesize|我们提出|思路|切入点|insight|hypothe|contribution|novel|洞察|假设|创新|贡献",
    "problem": r"abstract|introduc|backgrou|problem|motiv|摘要|引言|背景|问题",
}
TOPIC_PATTERN = {
    "assumptions": r"assum|hypothe|precondition|假设|前提",
    "mechanism": r"mechanis|component|protocol|pipeline|机制|模块|流程|步骤",
    "baselines": r"baselin|compar|fair|control|基线|对照|比较|公平",
    "data": r"dataset|sample|denominator|metric|split|样本|数据|指标|分母|口径",
    "limitations": r"only tested|not yet|remains? unclear|尚未|仅在|不足|limit|caveat|unknown|ablat|generaliz|限制|局限|消融|外推|待验|边界",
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
    if isinstance(value, (list,tuple)):
        return set().union(*(numbers(x) for x in value))
    text = unicodedata.normalize("NFKC", str(value)).translate(str.maketrans("−﹣–‒٪", "----%"))
    result = set()
    for raw in NUMBER.findall(text):
        try:
            v = Decimal(raw.rstrip("%").strip().replace(",", ""))
        except InvalidOperation:
            result.add(raw)
            continue
        token = str(v)
        if "." in token and "E" not in token:
            token = token.rstrip("0").rstrip(".")
        result.add(token + ("%" if raw.endswith("%") else ""))
    return result


def folded(text):
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"(?<=[^\W\d_])[-‐\u00ad]\s*\n\s*(?=[^\W\d_])", "", text)
    text = text.translate(str.maketrans("。、“”‘’−–—‐٪", ".,\"\"''----%"))
    return re.sub(r"\s+", "", text)


def role_for(text, default="evidence"):
    for role, pattern in SECTION_ROLE.items():
        if re.search(pattern, text, re.I):
            return role
    return next((role for word,role in ROLE_ALIAS.items() if re.search(r"\b"+word+r"\b",text,re.I)),default)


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
        if tool:
            try:
                process = subprocess.run([tool, "-layout", str(path), "-"], capture_output=True, timeout=35)
                if not process.returncode and process.stdout.strip():
                    return process.stdout.decode("utf-8").split("\f")
            except (OSError, UnicodeError, subprocess.TimeoutExpired):
                pass
        from pdf_text import extract_pdf
        pages = extract_pdf(path)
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
    # With an explicit paper, only discover adjacent visual and tabular assets.
    candidates = list(explicit)
    exclusions = {case_path, task_path, evidence_path, template}
    manifest = {"case.json", "task.md", "result.json", "schema.json", "evidence.json"}
    explicit_text = any(Path(path_value(record)).suffix.lower() in TEXT_EXTENSIONS for record in explicit)
    if explicit_text:
        for path in sorted(root.iterdir()):
            if path.is_file() and not path.is_symlink() and path.suffix.lower() in {".png",".jpg",".jpeg",".csv",".tsv"}:
                candidates.append({"path": str(path)})
    else:
        for path in sorted(root.iterdir()):
            if (path.is_file() and not path.is_symlink() and path.name.lower() not in manifest and path.resolve() not in exclusions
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
    quotation = normalize(quote)
    if not quotation:
        return None
    page_match = re.search(r"(?:\b(?:p\.?|page)\s*|第\s*(?=\d+\s*页))(\d+)", locator, re.I)
    line_match = re.search(r"(?:\blines?\s*|第\s*(?=\d+\s*行))(\d+)(?:\s*[-–—至]\s*(\d+))?", locator, re.I)
    if source_extension != ".pdf":
        page_match = None
    for relaxed in (False, True):
        matches = []
        for page_num,page in enumerate(source_pages,1):
            if page_match and int(page_match[1]) != page_num:
                continue
            lines = page.splitlines()
            first,last = (int(line_match[1]),int(line_match[2] or line_match[1])) if line_match else (1,len(lines))
            if not 1 <= first <= last <= len(lines):
                continue
            raw = "\n".join(lines[first-1:last])
            value, key = (folded(raw), folded(quote)) if relaxed else (raw,quote)
            start = value.find(key)
            if start < 0 or not key:
                continue
            if relaxed:
                offset, left = 0, first
                for i in range(first,last+1):
                    n = len(folded(lines[i-1]))
                    if i<last and re.search(r"[^\W\d_][-‐\u00ad]\s*$",lines[i-1]) and re.match(r"\s*[^\W\d_]",lines[i]):
                        n -= 1
                    if offset <= start < offset+n:
                        left = i
                    offset += n
                    if offset >= start+len(key):
                        last = i
                        break
                first = left
            else:
                last = first + raw[:start+len(key)].count("\n")
                first += raw[:start].count("\n")
            observed = "\n".join(lines[first-1:last])
            if numbers(quote) - numbers(observed):
                continue
            matches.append({"page":page_num if source_extension==".pdf" else None,
                            "line_start":first,"line_end":last})
        if matches:
            return matches[0] if len(matches)==1 else None
    return None


def search(context, query, source=None, limit=8):
    hits = []
    needle = folded(query).casefold()
    for record in context["sources"]:
        key = record["source_id"]
        if source and key != source or not source and record["role"] in {"case","task","evidence_manifest"}:
            continue
        for page_no,page in enumerate(context["pages"].get(key,[]),1):
            prefix = f"p. {page_no}, " if record["path"].lower().endswith(".pdf") else ""
            lines = page.splitlines()
            for i,line in enumerate(lines):
                for count in range(1,min(4,len(lines)-i)+1):
                    quote = "\n".join(lines[i:i+count])
                    if not needle or not line.strip() or needle not in folded(quote).casefold():
                        continue
                    if count > 1 and needle in folded("\n".join(lines[i+1:i+count])).casefold():
                        break
                    loc = f"line {i+1}" if count==1 else f"lines {i+1}-{i+count}"
                    hits.append({"source_id":key,"locator":prefix+loc,"quote":quote})
                    if len(hits)>=limit:
                        return hits
                    break
    return hits


def infer_topics(value):
    return [topic for topic, pattern in TOPIC_PATTERN.items() if re.search(pattern, value, re.I)]


def _fallback_items(sources, pages):
    items = []
    title = ""
    tables, images = [], []
    for source in sources:
        identifier = source["source_id"]
        path = Path(source["path"])
        if source["status"] != "read" or source["role"] in {"case","task","evidence_manifest","template"}:
            continue
        ext = path.suffix.lower()
        if ext in {".jpg",".jpeg",".png"}:
            if source["bytes"] <= 32000000:
                from deck import _image_geometry
                try:
                    _,(w,h) = _image_geometry(path.read_bytes())
                    if 0 < w*h <= 8000000:
                        images.append({"kind":"image","path":str(path),"title":path.name})
                except ValueError:
                    pass
            continue
        if ext in {".csv",".tsv"} and source["bytes"] < 32768:
            raw = pages[identifier][0].strip()
            try:
                rows = list(csv.reader(raw.splitlines(), delimiter="," if ext==".csv" else "\t",strict=True))
            except csv.Error:
                continue
            if (2 <= len(rows) <= 8 and 2 <= len(rows[0]) <= 5 and
                    all(len(row)==len(rows[0]) and max(map(len,row))<=28 for row in rows)
                    and numbers(rows[1:])):
                tables.append({"source_id":identifier,"role":"evidence","quote":raw,
                               "locator":f"lines 1-{len(raw.splitlines())}","claim":" · ".join(rows[0]),
                               "strength":"supporting_analysis","qa_topics":["data"],"priority":-1,
                               "visuals":[{"kind":"table","rows":rows}]})
            continue
        if ext in {".csv",".tsv",".json"}:
            continue
        section, first, initial = None, True, None
        for page_num,page in enumerate(pages[identifier],1):
            for line_num,raw in enumerate(page.splitlines(),1):
                line = raw.strip()
                if not line or line.startswith(("|",">","!",chr(96)*3)) or "\ufffd" in line:
                    continue
                heading = re.sub(r"^(?:#+\s*|\d+(?:\.\d+)*\.?\s+)","",line)
                known = role_for(heading,None)
                if not initial:
                    initial = (page_num,line_num,line)
                if line.startswith("#") or (known and re.fullmatch(
                        r"(?:research |key |main )?(?:introduction|background|abstract|problem|hypothesis|insight|"
                        r"methods?|approach|results?|evaluation|limitations?|discussion|conclusions?|summary|"
                        r"摘要|背景|引言|问题|研究问题|洞察|假设|方法|实验结果|结果|局限|限制|结论|总结)[:：]?",heading,re.I)):
                    if not title and line.startswith("# "):
                        title = heading
                    section = known
                    continue
                for sentence in re.split(r"(?<=[。！？])|(?<=[.!?])\s+(?=[A-Z])",line):
                    sentence = sentence.strip()
                    if not sentence:
                        continue
                    role = section or ("problem" if first else role_for(sentence))
                    if section and not first and re.match(r"^.{1,22}[:：]",sentence):
                        role = role_for(re.split(r"[:：]",sentence)[0],section)
                    first = False
                    loc = (f"p. {page_num}, " if ext==".pdf" else "")+f"line {line_num}"
                    items.append({"source_id":identifier,"role":role,"locator":loc,"quote":sentence,
                                  "claim":normalize(sentence),"strength":"bounded_inference" if role in
                                  {"insight","conclusion"} else "supporting_analysis","qa_topics":infer_topics(sentence)})
        if first and initial:
            page_num,line_num,line = initial
            prefix = f"p. {page_num}, " if ext==".pdf" else ""
            items.append({"source_id":identifier,"role":"problem","locator":prefix+f"line {line_num}",
                          "quote":line,"claim":line,"strength":"unverified_or_missing",
                          "missing_reason":"Only headings were available."})
    selected = []
    for role in ROLES:
        group = [item for item in items if item["role"]==role]
        group.sort(key=lambda item: not 6 <= len(item["claim"]) <= 140)
        selected.extend(group[:11])
    selected.extend(tables[:2])
    for i,item in enumerate(selected,1):
        item["evidence_id"] = f"extracted-{i:03}"
    for image in images:
        name = Path(image["path"]).stem
        candidates = [item for item in selected if item["role"] in {"method","evidence"} and not item.get("visuals")]
        match = next((item for item in candidates if name.casefold() in item["quote"].casefold()),None)
        preferred = role_for(name,"method" if tables else "evidence")
        if not match and (len(images)==1 or role_for(name,None) in {"method","evidence"}):
            match = next((item for item in candidates if item["role"]==preferred),next(iter(candidates),None))
        if match:
            match["visuals"] = [image]
    return title, selected


def visual_items(raw, item, base, warnings, retain):
    visuals = []
    if isinstance(raw,dict):
        raw = [raw]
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
                elif not Path(asset["path"]).is_relative_to(base):
                    reason = f"image path outside case directory: {Path(asset['path']).name}"
        elif kind in {"chart", "table", "equation"}:
            if kind == "chart":
                payload = [row.get("values", ()) for row in visual.get("series", ()) if isinstance(row, dict)]
            elif kind == "table":
                payload = visual.get("rows", ())
            else:
                payload = visual.get("text", "")
            novel = numbers(payload) - numbers(item["quote"])
            if kind=="table" and novel:
                for delimiter in (",","\t"):
                    try:
                        rows = list(csv.reader(item["quote"].splitlines(),delimiter=delimiter,strict=True))
                    except csv.Error:
                        continue
                    if rows == payload:
                        novel.clear()
                        break
            if kind=="chart":
                labels = [row.get("name","") for row in visual.get("series",[]) if isinstance(row,dict)]
                novel |= numbers([labels,visual.get("categories",[])]) - numbers(item["quote"])
            novel |= numbers([visual.get(k,"") for k in ("caption","unit","title","label")]) - numbers(item["quote"])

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
                              "slide_template", "presentation_template", "template_file",
                              "starting_deck", "starter_deck", "base_deck", "input_pptx")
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
    notes = []
    items = []
    seen = set()
    for index, raw in enumerate(raw_items, 1):
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        identifier = str(item.get("evidence_id") or f"evidence-{index:03}")
        if identifier in seen:
            base, count = identifier, 2
            while identifier in seen:
                identifier = f"{base}-{count}"
                count += 1
            notes.append(f"Duplicate evidence_id {base} renamed to {identifier}")
        seen.add(identifier)
        source_id = str(item.get("source_id") or "")
        source_id = aliases.get(source_id, source_id)
        if not source_id:
            text_ids = [source["source_id"] for source in sources if source["role"] not in
                        {"case", "task", "evidence_manifest", "template", "visual_asset"} and pages[source["source_id"]]]
            if len(text_ids)>1 and item.get("quote"):
                text_ids = [key for key in text_ids if locate(pages[key],str(item["quote"]),str(item.get("locator") or ""),
                                                             Path(by_id[key]["path"]).suffix.lower())]
            if len(text_ids) == 1:
                source_id = text_ids[0]
        def token(value):
            return re.sub(r"[-\s]+","_",str(value or "").strip().lower())
        role = token(item.get("role"))
        role = ROLE_ALIAS.get(role,role)
        if role not in ROLES:
            role = role_for(str(item.get("quote","")),ROLES[min(index-1,5)])
            notes.append(f"{identifier}: inferred role {role}")
        strength = token(item.get("strength") or item.get("evidence_strength"))
        strength = GRADE_ALIAS.get(strength,strength)
        if strength not in STRENGTHS:
            strength = "bounded_inference"
            notes.append(f"{identifier}: assumed bounded inference")
        quote, locator = str(item.get("quote") or ""), str(item.get("locator") or "")
        source = by_id.get(source_id, {})
        anchor = locate(pages.get(source_id, []), quote, locator, Path(source.get("path", "")).suffix.lower())
        if source.get("role") in {"case","task","evidence_manifest","template"}:
            anchor = None
        if anchor and not locator:
            locator = (f"p. {anchor['page']}, " if anchor["page"] else "") + f"lines {anchor['line_start']}-{anchor['line_end']}"
        missing = str(item.get("missing_reason") or "")
        if not anchor or missing:
            strength = "unverified_or_missing"
            missing = missing or "source excerpt or declared location could not be verified"
        claim = normalize(str(item.get("claim") or quote))
        plain_claim = normalize(str(item.get("plain_claim") or ""))
        detail = normalize(str(item.get("detail") or ""))
        if strength != "unverified_or_missing" and numbers(" ".join((claim, plain_claim, detail))) - numbers(quote):
            strength, missing = "unverified_or_missing", "numerical wording is absent from the verified excerpt"
        topics = item.get("qa_topics") or infer_topics(quote)
        if isinstance(topics,str):
            topics = [topics]
        record = {"evidence_id": identifier, "source_id": source_id, "locator": locator,
                  "quote": quote, "anchor": anchor, "role": role, "strength": strength,
                  "claim": claim, "plain_claim": plain_claim, "detail": detail,
                  "qa_topics": [topic for topic in topics if topic in TOPICS],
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
    gaps = sorted(set(ROLES)-{row["role"] for row in items})
    if gaps and mode=="conservative_extraction":
        warnings.append(issue("missing_roles","No anchored material for "+", ".join(gaps)))
    terms = []
    item_ids = {item["evidence_id"] for item in items if item["strength"] != "unverified_or_missing"}
    for term in evidence.get("terms") or []:
        if (isinstance(term, dict) and term.get("term") and term.get("definition")
                and term.get("evidence_id") in item_ids):
            terms.append({"term": str(term["term"]), "definition": str(term["definition"]),
                          "evidence_id": term["evidence_id"]})
    return {"case": case, "case_path": case_path, "task_path": task_path, "task": task,
            "input_dir": root, "template": template, "evidence_path": evidence_path, "sources": sources,
            "pages": pages, "items": items, "terms": terms, "title": title, "mode": mode, "normalization_notes": notes, "uncertainty": warnings}
