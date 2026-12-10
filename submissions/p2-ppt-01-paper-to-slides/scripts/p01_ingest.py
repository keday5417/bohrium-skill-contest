"""Inventory concrete case files and extract source text without mandatory packages."""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import io
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import unquote

TEXT = {".md", ".txt", ".json"}
TABLE = {".csv", ".tsv"}
IMAGES = {".png", ".jpg", ".jpeg", ".svg"}
DECKS = {".pptx", ".potx"}
SUPPORTED = TEXT | TABLE | IMAGES | DECKS | {".pdf"}
UNSUPPORTED_MATERIAL = {".docx", ".xlsx", ".ppt", ".doc", ".xls", ".tex", ".webp", ".tif"}
FORBIDDEN_KEY = "unit" + "_id"
PATH_KEYS = {"path", "file", "filename", "file_name", "input_path", "local_path",
             "relative_path", "artifact_path", "material_path"}
META_NAMES = {"case.json", "task.md"}


def issue(code, message, **details):
    return {"code": code, "message": message, **details}


def object_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key == FORBIDDEN_KEY:
            raise ValueError("Disallowed identifier key in JSON")
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def invalid_constant(value):
    raise ValueError(f"Unsupported JSON constant: {value}")


def read_json(path):
    with Path(path).open(encoding="utf-8-sig") as handle:
        return json.load(handle, object_pairs_hook=object_pairs, parse_constant=invalid_constant)


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                     dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(value, handle, ensure_ascii=False, allow_nan=False, indent=2)
            handle.write("\n")
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def resolve_input(root, name):
    root = Path(root).resolve()
    candidate = Path(unquote(str(name).strip())).expanduser()
    if candidate.is_absolute():
        parts = candidate.parts
        if parts[:2] == ("/", "input"):
            candidate = root.joinpath(*parts[2:])
    else:
        candidate = root / candidate
    target = candidate.resolve()
    if target == root or root not in target.parents:
        raise ValueError(f"Input path is outside the case directory: {name}")
    return target


def fingerprint(path):
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            size += len(block)
            digest.update(block)
    return digest.hexdigest(), size


def broken_text(value):
    return any(character == "\ufffd" or unicodedata.category(character) in {"Co", "Cs"}
               or (ord(character) < 32 and character not in "\n\t\r\f")
               for character in value)


def svg_dimension(value):
    match = re.fullmatch(r"([+]?(?:\d+(?:\.\d*)?|\.\d+))(px|pt|pc|mm|cm|in)?", value)
    if not match:
        return None
    return float(match[1]) * {None: 1, "px": 1, "pt": 96 / 72, "pc": 16, "mm": 96 / 25.4,
                              "cm": 96 / 2.54, "in": 96}[match[2]]


def svg_size(path):
    data = path.read_bytes()
    if re.search(rb"<!\s*(?:DOCTYPE|ENTITY)\b", data, re.I):
        raise ValueError("SVG contains a document type or entity declaration")
    root = ET.fromstring(data)
    if root.tag != "{http://www.w3.org/2000/svg}svg":
        raise ValueError("Root is not SVG")
    for node in root.iter():
        if node.tag.rsplit("}", 1)[-1] in {"script", "foreignObject"}:
            raise ValueError("SVG contains active or foreign content")
        for key, value in node.attrib.items():
            local_key = key.rsplit("}", 1)[-1].lower()
            if local_key.startswith("on"):
                raise ValueError("SVG contains an event handler")
            if local_key == "href" and not value.startswith(("#", "data:image/png;", "data:image/jpeg;")):
                raise ValueError("SVG references an external resource")
        values = [*node.attrib.values(), node.text or ""]
        if any(re.search(r"@import|url\(\s*['\"]?(?!\s*#)", value, re.I) for value in values):
            # Whitelist fragment URLs even when quoted.
            for value in values:
                urls = re.findall(r"url\((.*?)\)", value, re.I)
                if "@import" in value.lower() or any(not url.strip(" '\"").startswith("#") for url in urls):
                    raise ValueError("SVG contains an external style resource")
    width = svg_dimension(root.get("width", ""))
    height = svg_dimension(root.get("height", ""))
    if width is None or height is None:
        view_box = re.split(r"[\s,]+", root.get("viewBox", "").strip())
        if len(view_box) == 4:
            box_width, box_height = map(float, view_box[2:])
            if box_width <= 0 or box_height <= 0:
                raise ValueError("SVG viewBox dimensions must be positive")
            if width is not None:
                height = width * box_height / box_width
            elif height is not None:
                width = height * box_width / box_height
            else:
                width, height = box_width, box_height
    return width, height


def jpeg_size(handle):
    if handle.read(2) != b"\xff\xd8":
        raise ValueError("Invalid JPEG signature")
    size_markers = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
    while handle.read(1) == b"\xff":
        marker = handle.read(1)
        while marker == b"\xff":
            marker = handle.read(1)
        if not marker or marker[0] in {0xD9, 0xDA}:
            break
        if marker[0] in {0x01, *range(0xD0, 0xD8)}:
            continue
        size = handle.read(2)
        if len(size) != 2 or int.from_bytes(size, "big") < 2:
            break
        length = int.from_bytes(size, "big") - 2
        if marker[0] in size_markers and length >= 5:
            frame = handle.read(5)
            if len(frame) == 5:
                height, width = struct.unpack(">HH", frame[1:])
                return width, height
        handle.seek(length, 1)
    raise ValueError("JPEG frame dimensions not found")


def image_size(path):
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".svg":
        width, height = svg_size(path)
    else:
        with path.open("rb") as handle:
            if suffix in {".jpg", ".jpeg"}:
                width, height = jpeg_size(handle)
            else:
                header = handle.read(24)
                if len(header) != 24 or header[:16] != b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR":
                    raise ValueError("Invalid PNG signature or IHDR")
                width, height = struct.unpack(">II", header[16:])
    if any(value is None or not math.isfinite(value) or not 0 < value <= 100_000_000
           for value in (width, height)):
        raise ValueError("Missing or invalid image dimensions")
    return max(1, round(width)), max(1, round(height))


def tool_path(name):
    value = shutil.which(name)
    if value:
        return str(Path(value).resolve())
    if name == "pypdf":
        try:
            return "python-module" if importlib.util.find_spec("pypdf") else None
        except (ImportError, ValueError):
            return None
    return None


def tool_call(args, timeout=35):
    return subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          stdin=subprocess.DEVNULL, timeout=timeout, check=False)


def pdf_extract(path, tools):
    pages = None
    if tools["pdfinfo"]:
        info = tool_call([tools["pdfinfo"], str(path)])
        stdout = info.stdout.decode("utf-8", errors="ignore")
        count = re.search(r"^Pages:\s+(\d+)", stdout, re.M)
        pages = int(count[1]) if count else None
        if re.search(r"^Encrypted:\s+yes", stdout, re.M) or b"password" in info.stderr.lower():
            return {"pages": pages}, "Encrypted PDF requires explicit authorized access"
    if tools["pdftotext"]:
        text = tool_call([tools["pdftotext"], "-layout", "-enc", "UTF-8", str(path), "-"])
        if b"password" in text.stderr.lower():
            return {"pages": pages}, "Encrypted PDF requires explicit authorized access"
        if text.returncode == 0:
            extracted = text.stdout.decode("utf-8", errors="strict").rstrip("\f\n")
            if extracted.strip() and not broken_text(extracted):
                return {"text": extracted, "pages": pages or len(extracted.split("\f")),
                        "extraction": "pdftotext -layout",
                        "text_pages": [i for i, page in enumerate(extracted.split("\f"), 1) if page.strip()]}, None
    if tools["pypdf"]:
        script = ("import json,sys\nfrom pypdf import PdfReader\n"
                  "reader=PdfReader(sys.argv[1], strict=False)\n"
                  "if reader.is_encrypted: sys.exit(3)\n"
                  "print(json.dumps([page.extract_text() or '' for page in reader.pages]))\n")
        text = tool_call([sys.executable, "-c", script, str(path)])
        if text.returncode == 3:
            return {"pages": pages}, "Encrypted PDF requires explicit authorized access"
        if text.returncode == 0:
            page_texts = json.loads(text.stdout)
            extracted = "\f".join(page_texts)
            if extracted.strip() and not broken_text(extracted):
                return {"text": extracted, "pages": len(page_texts), "extraction": "optional pypdf",
                        "text_pages": [i for i, page in enumerate(page_texts, 1) if page.strip()]}, None
    return {"pages": pages}, "Usable PDF text could not be extracted. Check scan, glyph mapping or tool availability"


def manifest_sources(case):
    """Gather explicit in-case paths while excluding output definitions."""
    entries = []

    def visit(value, label="", inherited=None):
        if isinstance(value, dict):
            kind = value.get("role") or value.get("kind") or value.get("type") or value.get("purpose") or label
            chosen = next((value[key] for key in sorted(PATH_KEYS) if isinstance(value.get(key), str)), None)
            if chosen and Path(chosen).suffix.lower() in SUPPORTED | UNSUPPORTED_MATERIAL:
                requested_id = value.get("source_id")
                entries.append((chosen, str(kind), requested_id, value))
            for key, item in value.items():
                if key not in PATH_KEYS and key not in {"output_contract", "result_fields", "evidence_map", "outputs"}:
                    visit(item, key, value)
        elif isinstance(value, list):
            for item in value:
                visit(item, label, inherited)
        elif isinstance(value, str) and Path(value).suffix.lower() in SUPPORTED | UNSUPPORTED_MATERIAL:
            if (label in PATH_KEYS or re.search(r"material|source|paper|manuscript|input|asset|template|layout|deck|figure|table|file|supplement|document|reference", label, re.I)
                    or (inherited is not None and isinstance(inherited.get(label), str) and value.startswith("/input/"))):
                entries.append((value, label, None, {}))

    visit(case)
    return entries


def source_role(path, hint):
    combined = f"{hint} {path.stem}".lower().replace("-", "_")
    if path.suffix.lower() in DECKS:
        if re.search(r"start|existing|draft|original|source_deck|edit_deck|旧稿|初稿|起始", combined):
            return "starting_deck"
        if re.search(r"template|theme|layout|master|模板|母版", combined) or path.suffix.lower() == ".potx":
            return "template"
    if re.search(r"paper|manuscript|研究论文|论文", combined):
        return "paper"
    if re.search(r"figure|chart|diagram|图表", combined):
        return "figure"
    if re.search(r"data|table|数据|数据表", combined):
        return "data"
    return hint or None


def collect_constraints(case, task):
    constraints = {}
    aliases = {
        "slide_count": {"slide_count", "slides", "num_slides", "exact_slides", "required_slides", "page_count",
                        "target_slide_count"},
        "min_slides": {"min_slides", "minimum_slides", "min_slide_count"},
        "max_slides": {"max_slides", "maximum_slides", "slide_limit", "max_slide_count"},
        "duration_seconds": {"duration_seconds", "time_seconds", "max_duration_seconds", "time_limit_seconds",
                             "talk_seconds", "presentation_seconds"},
        "duration_minutes": {"duration", "duration_minutes", "minutes", "time_minutes", "talk_minutes",
                             "presentation_minutes", "time_limit", "time_limit_minutes", "max_duration_minutes"},
        "audience": {"audience", "target_audience", "intended_audience"},
        "language": {"language", "output_language", "presentation_language", "deck_language", "locale"},
    }

    def scan(mapping):
        for field, candidates in aliases.items():
            for key, value in mapping.items():
                if key.lower().replace("-", "_").replace(" ", "_") not in candidates:
                    continue
                if field in {"audience", "language"}:
                    if isinstance(value, str) and value.strip():
                        constraints.setdefault(field, value.strip())
                    continue
                factor = 60 if field == "duration_minutes" else 1
                if isinstance(value, str):
                    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(minutes?|min|seconds?|sec|s|分钟|秒|页|slides?)?\s*", value, re.I)
                    if not match:
                        if field == "slide_count" and (bounds := re.fullmatch(r"\s*(\d+)\s*[-–~至到]\s*(\d+)\s*(?:页|slides?)?\s*", value)):
                            constraints.setdefault("min_slides", int(bounds[1]))
                            constraints.setdefault("max_slides", int(bounds[2]))
                        continue
                    value = float(match[1])
                    if match[2] and field.startswith("duration"):
                        factor = 60 if match[2].lower().startswith("min") or match[2] == "分钟" else 1
                if type(value) in (int, float) and math.isfinite(value) and value * factor >= 1:
                    constraints.setdefault("duration_seconds" if field == "duration_minutes" else field,
                                           int(value * factor))
        for key, value in mapping.items():
            if isinstance(value, dict) and key.lower() not in {"output_contract", "materials", "sources", "schema"}:
                scan(value)

    scan(case)
    for pattern in (r"(?:no more than|at most|up to|maximum(?: of)?|限于|不超过|最多|至多)\s*(\d+)\s*(?:slides?|页)",
                    r"(?:slide limit|max(?:imum)? slides)\s*[:：]\s*(\d+)"):
        if match := re.search(pattern, task, re.I):
            constraints.setdefault("max_slides", int(match[1]))
    if source := re.search(r"(?:至少|at least)\s*(\d+)\s*(?:slides?|页)", task, re.I):
        constraints.setdefault("min_slides", int(source[1]))
    if match := re.search(r"(\d+)\s*[-–~至到]\s*(\d+)\s*(?:slides?|页)", task, re.I):
        constraints.setdefault("min_slides", int(match[1]))
        constraints.setdefault("max_slides", int(match[2]))
    if not {"slide_count", "min_slides", "max_slides"} & constraints.keys():
        pattern = r"(?:exactly|make|create|deliver|生成|制作|共计|共|固定为)\s*(\d+)\s*(?:-\s*)?(?:slides?|页)|(?:页数|slide count)\s*[:：]\s*(\d+)"
        if match := re.search(pattern, task, re.I):
            constraints["slide_count"] = int(match[1] or match[2])
    if "duration_seconds" not in constraints:
        pattern = r"(\d+(?:\.\d+)?)\s*[- ]?\s*(minutes?|min|seconds?|sec|分钟|秒)(?:\b|(?<=分钟)|(?<=秒))"
        if match := re.search(pattern, task, re.I):
            factor = 60 if match[2].lower().startswith("min") or match[2] == "分钟" else 1
            constraints["duration_seconds"] = int(float(match[1]) * factor)
    for key, pattern in {
        "audience": r"^\s*(?:[-*]\s*)?(?:audience|听众|受众)\s*[:：]\s*([^\n]+)",
        "language": r"^\s*(?:[-*]\s*)?(?:language|语言|输出语言)\s*[:：]\s*([^\n]+)",
    }.items():
        if key not in constraints and (match := re.search(pattern, task, re.I | re.M)):
            constraints[key] = match[1].strip()
    return constraints


def publication_info(text):
    result = {}
    front = text[:14000]
    preprint = re.search(r"(?im)^\s*(?:doi\s*:\s*)?(?:arxiv\s*:\s*)(\d{4}\.\d{4,5}(?:v\d+)?)", front)
    doi = re.search(r"(?i)\b10\.\d{4,9}/[\w./;()\-]+", front)
    if doi:
        result["doi_candidate"] = doi[0].rstrip(".,;)")
    if preprint:
        result.update(identity="preprint_marker", version=preprint[1])
    elif re.search(r"(?im)^\s*(?:doctoral|master'?s|phd) (?:thesis|dissertation)\b", front):
        result["identity"] = "thesis_marker"
    else:
        result["identity"] = "not_established"
    return result


def source_payload(path, kind, tools):
    if kind == "image":
        width, height = image_size(path)
        return {"width": width, "height": height}, None
    if kind == "pdf":
        return pdf_extract(path, tools)
    if kind == "table":
        with path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle, delimiter="\t" if path.suffix.lower() == ".tsv" else ",",
                                   strict=True))
        if any(broken_text(cell) for row in rows for cell in row):
            raise ValueError("Invalid or replacement characters in table")
        return {"rows": rows}, None if rows else "Table has no rows"
    if kind != "text":
        return {}, None
    text = path.read_text(encoding="utf-8-sig")
    if broken_text(text):
        raise ValueError("Invalid or replacement characters in text")
    payload = {"text": text}
    if path.suffix.lower() == ".json":
        payload["data"] = read_json(path)
    return payload, None if text.strip() else "Text file is empty"


def read_case(input_dir):
    case_path = Path(input_dir) / "case.json"
    case = read_json(case_path)
    if not isinstance(case, dict):
        raise ValueError("case.json must contain an object")
    identifier = case.get("case_id")
    if identifier is None:
        identifier = case.get("id")
    if type(identifier) not in (str, int) or not str(identifier).strip():
        raise ValueError("case.json must supply a nonempty case_id or id")
    return case, identifier


def inventory_inputs(input_dir):
    root = Path(input_dir).resolve()
    case, identifier = read_case(root)
    uncertainty = []
    task_path = root / "task.md"
    task = ""
    if not task_path.is_file():
        uncertainty.append(issue("missing_task", "Input task.md is absent", path="task.md"))
    else:
        try:
            task = task_path.read_text(encoding="utf-8-sig")
            if broken_text(task):
                raise ValueError("Invalid or replacement characters in task text")
        except (OSError, ValueError) as exc:
            uncertainty.append(issue("unreadable_task", str(exc), path="task.md"))
            task = ""
    declared = {}
    manifest = manifest_sources(case)
    for match in re.finditer(r"(?i)(?:/input/[^\s`'\")，；]+|[^\s`'\"()]+)\.(?:pptx|potx)", task):
        prefix = task[max(0, match.start() - 55):match.start()].rsplit("\n", 1)[-1]
        if re.search(r"start|existing|起始|原稿|草稿|adapt|修改", prefix, re.I):
            manifest.append((match[0], "starting_deck", None, {}))
        elif re.search(r"template|layout|master|模板|母版", prefix, re.I):
            manifest.append((match[0], "template", None, {}))
    for name, hint, requested_id, descriptor in manifest:
        try:
            actual = resolve_input(root, name)
        except (OSError, ValueError) as exc:
            uncertainty.append(issue("invalid_input_path", str(exc), path=name))
            continue
        relative = actual.relative_to(root).as_posix()
        if not actual.is_file():
            if not any(item.get("path") == relative for item in uncertainty):
                uncertainty.append(issue("missing_declared_source", "Declared input file is absent", path=relative,
                                         role=source_role(actual, hint)))
            continue
        previous = declared.get(relative, ("", None, {}))
        declared[relative] = (hint or previous[0], requested_id or previous[1], descriptor or previous[2])
    tools = {name: tool_path(name) for name in ("soffice", "libreoffice", "pdftoppm", "pdftotext", "pdfinfo", "pypdf")}
    records = []
    used_ids = set()
    discovered = sorted(root.rglob("*"))
    for path in discovered:
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        suffix = path.suffix.lower()
        if any(part.startswith(".") for part in Path(relative).parts):
            continue
        if suffix not in SUPPORTED | UNSUPPORTED_MATERIAL and relative not in declared:
            continue
        if path.is_symlink() or root not in path.resolve().parents:
            uncertainty.append(issue("unsafe_source", "Linked input file skipped", path=relative))
            continue
        hint, requested_id, descriptor = declared.get(relative, ("", None, {}))
        role = source_role(path, hint)
        kind = "metadata" if relative in META_NAMES else (
            "table" if suffix in TABLE else "image" if suffix in IMAGES else "presentation" if suffix in DECKS
            else "pdf" if suffix == ".pdf" else "text" if suffix in TEXT else "other")
        valid_id = isinstance(requested_id, str) and re.fullmatch(r"[\w.-]{1,80}", requested_id)
        source_id = requested_id if valid_id and requested_id not in used_ids else (
            "src-" + hashlib.sha256(relative.encode()).hexdigest()[:12])
        if valid_id and requested_id in used_ids:
            uncertainty.append(issue("duplicate_source_id", "Duplicate declared source ID was remapped", path=relative))
        try:
            sha256, size = fingerprint(path)
        except OSError as exc:
            uncertainty.append(issue("unreadable_source", str(exc), path=relative))
            continue
        used_ids.add(source_id)
        source = {"source_id": source_id, "path": relative, "kind": kind, "bytes": size,
                  "sha256": sha256}
        if role:
            source["role"] = role
        for key in ("label", "caption", "figure_id", "table_id", "version", "publication_type"):
            if isinstance(descriptor.get(key), str) and not broken_text(descriptor[key]):
                source[key] = descriptor[key]
        try:
            payload, problem = source_payload(path, kind, tools)
            source.update(payload)
            if kind == "other":
                problem = "Input format is inventoried but has no built-in text extractor"
            if problem:
                uncertainty.append(issue("source_extraction_incomplete", problem, source_id=source_id, path=relative))
            elif kind == "pdf" and source.get("pages", 0) > len(source.get("text_pages", [])):
                uncertainty.append(issue("pdf_text_coverage", "Some PDF pages have no extracted text",
                                         source_id=source_id, path=relative, text_pages=source["text_pages"]))
        except (OSError, ValueError, ET.ParseError, csv.Error, subprocess.SubprocessError) as exc:
            uncertainty.append(issue("source_extraction_incomplete", str(exc), source_id=source_id, path=relative))
        if source.get("text") and kind in {"pdf", "text"}:
            source["publication"] = publication_info(source["text"])
        records.append(source)

    decks = [entry for entry in records if entry["kind"] == "presentation"]
    starts = [entry for entry in decks if entry.get("role") == "starting_deck"]
    templates = [entry for entry in decks if entry.get("role") == "template"]
    if len(decks) == 1 and not starts and not templates:
        selected = decks[0]
        if re.search(r"\b(?:edit|adapt|revise|reorganize)\b.{0,45}\b(?:existing|starting|draft|deck)\b|改编|改动.*幻灯片|起始演示", task, re.I):
            selected["role"] = "starting_deck"
            starts = [selected]
        else:
            selected["role"] = "template"
            templates = [selected]
    if len(templates) > 1 or len(starts) > 1 or (len(decks) > 1 and not starts and not templates):
        uncertainty.append(issue("ambiguous_decks", "Multiple candidate decks require explicit role selection",
                                 candidates=[entry["path"] for entry in decks]))
    if not any(entry["kind"] in {"pdf", "text", "table"} for entry in records):
        uncertainty.append(issue("missing_research_material", "No concrete paper, text or tabular research material found"))
    return {"case_id": identifier, "case": case, "task_text": task,
            "output_contract": case.get("output_contract", {}), "constraints": collect_constraints(case, task),
            "input_dir": str(root), "sources": records, "uncertainty": uncertainty, "tools": tools,
            "template_path": templates[0]["path"] if len(templates) == 1 else None,
            "starter_path": starts[0]["path"] if len(starts) == 1 else None}
