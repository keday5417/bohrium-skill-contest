"""Case discovery, real source extraction, and creation of evidence-linked slide plans."""

import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from xml.etree import ElementTree as ET
import unicodedata
import zipfile
import zlib

from assets import MIME, from_file, resolve_input
from autoplan import auto_plan
from content import read_starter
from layout import figure_refs
from opc import Deck, Package, parse


DOCUMENTS = {".pdf", ".docx", ".md", ".txt", ".json", ".csv", ".tsv"}
DECKS = {".pptx", ".potx"}
SUPPORTED = DOCUMENTS | DECKS | {"." + key for key in MIME}
PATH_FIELDS = {"path", "file", "filename", "file_name", "input_path", "local_path", "relative_path",
               "artifact_path", "material_path"}
SCHEMA_FIELDS = {"output_contract", "outputs", "result_fields", "contract_fields", "result_schema", "evidence_map"}
DENIED_KEY = "unit" + "_id"
BANNED_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff\ufffd]")
PRIVATE_USE = re.compile(r"[\ue000-\uf8ff\U000f0000-\U0010fffd]|\(cid:\d+\)")
NUMBERED_LOCATORS = {
    "line": r"\b(?:lines?|l\.)\s*[:#]?\s*(\d+)",
    "pdf_page": r"\b(?:pdf_page|pages?|pp?\.)\s*[:#]?\s*(\d+)",
    "docx_paragraph": r"\b(?:docx_paragraph|paragraphs?|para\.)\s*[:#]?\s*(\d+)",
}


def issue(kind, message, **details):
    return {"kind": kind, "message": message, **details}


def check_text(value, where):
    if isinstance(value, str):
        if BANNED_CHARS.search(value):
            raise ValueError(f"{where}: replacement character or invalid XML/Unicode code point")
    elif isinstance(value, dict):
        for key, child in value.items():
            if key == DENIED_KEY:
                raise ValueError(f"{where}: disallowed identifier field")
            check_text(key, where)
            check_text(child, where)
    elif isinstance(value, list):
        for child in value:
            check_text(child, where)
    elif isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"{where}: non-finite number")


def read_json(path, *, validate=True):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(f"Duplicate JSON key: {key}")
            result[key] = value
        return result
    with Path(path).open(encoding="utf-8-sig") as stream:
        result = json.load(stream, object_pairs_hook=pairs)
    if validate:
        check_text(result, str(path))
    return result


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".p02-", mode="w", encoding="utf-8", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def fingerprint(path):
    h = hashlib.sha256()
    length = 0
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
            length += len(block)
    return {"bytes": length, "sha256": h.hexdigest()}


def path_kind(name, role):
    suffix = Path(name).suffix.casefold()
    hint = f"{role} {Path(name).stem}".casefold()
    if suffix in DECKS:
        if re.search(r"(?:target|destination)[\s_-]*(?:template|pptx|deck|layout)|目标模板", role, re.I):
            return "target_template"
        if re.search(r"start|starter|origina[l]|existing|draft|source.deck|input.deck|旧稿|初稿|起始", hint):
            return "starting_deck"
        if suffix == ".potx" or re.search(r"template|theme|layout|master|target.deck|模板|母版", hint):
            return "target_template"
        return "presentation"
    if suffix[1:] in MIME:
        return "figure"
    if re.search(r"plan|outline|大纲", hint):
        return "outline"
    if re.search(r"preprint|arxiv|预印本", hint):
        return "preprint"
    if re.search(r"paper|manuscript|article|论文", hint):
        return "paper"
    return "table_data" if suffix in {".csv", ".tsv"} else "material"


def declarations(data):
    result = []

    def visit(value, hint):
        if isinstance(value, dict):
            path = next((value[key] for key in sorted(PATH_FIELDS) if isinstance(value.get(key), str)), None)
            if path and (Path(path).suffix.casefold() in SUPPORTED or "://" not in path):
                role = " ".join(str(part) for part in (value.get("role"), value.get("kind"), value.get("purpose"), hint) if part)
                result.append((path, role, value))
            for key, item in value.items():
                if key not in PATH_FIELDS | SCHEMA_FIELDS:
                    visit(item, key)
        elif isinstance(value, list):
            for item in value:
                visit(item, hint)
        elif (isinstance(value, str) and "\n" not in value and "://" not in value
              and Path(value).suffix.casefold() in SUPPORTED):
            result.append((value, hint, {}))

    visit(data, "")
    return result


def constraints_from(case, task):
    values = {}
    aliases = {
        "slide_count": ("slide_count", "exact_slides", "num_slides", "required_slides", "target_slide_count", "slides"),
        "min_slides": ("min_slides", "min_slide_count"),
        "max_slides": ("max_slides", "max_slide_count", "slide_limit"),
        "audience": ("audience", "target_audience", "intended_audience"),
        "language": ("language", "presentation_language", "output_language", "locale"),
        "duration_seconds": ("duration_seconds", "time_seconds", "talk_seconds", "time_limit_seconds"),
        "duration_minutes": ("duration_minutes", "minutes", "talk_minutes", "time_limit_minutes", "duration"),
    }

    def walk(item):
        for field, keys in aliases.items():
            for key in keys:
                value = item.get(key)
                if field in {"audience", "language"} and isinstance(value, str) and value.strip():
                    values.setdefault(field, value.strip())
                elif field not in {"audience", "language"}:
                    match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(slides?|pages?|页|s|seconds?|秒|m|min|minutes?|分钟)?\s*",
                                         str(value), re.I)
                    if match:
                        output_key, multiplier = field, 1
                        if field.startswith("duration"):
                            output_key = "duration_seconds"
                            unit = match[2].casefold() if match[2] else None
                            if unit in {"m", "min", "minute", "minutes", "分钟"} or (not unit and field.endswith("minutes")):
                                multiplier = 60
                        number = int(float(match[1]) * multiplier)
                        if number > 0:
                            values.setdefault(output_key, number)
                    elif field == "slide_count" and isinstance(value, str):
                        interval = re.fullmatch(r"\s*(\d+)\s*[-–至到~]\s*(\d+)\s*(?:slides?|页)?\s*", value, re.I)
                        if interval:
                            values.setdefault("min_slides", int(interval[1]))
                            values.setdefault("max_slides", int(interval[2]))
        for key, value in item.items():
            if key not in SCHEMA_FIELDS | {"sources", "materials", "inputs"} and isinstance(value, dict):
                walk(value)

    walk(case)
    for key, pattern in (
        ("max_slides", r"(?:at most|no more than|max(?:imum)? slides:|不超过|最多)\s*(\d+)\s*(?:slides?|页)"),
        ("min_slides", r"(?:at least|不少于|至少)\s*(\d+)\s*(?:slides?|页)"),
        ("slide_count", r"(?:exactly|共计|共|固定为|slide count\s*[:：])\s*(\d+)\s*(?:slides?|页)"),
    ):
        match = re.search(pattern, task, re.I)
        if match:
            values.setdefault(key, int(match[1]))
    match = re.search(r"(\d+)\s*[-–至到~]\s*(\d+)\s*(?:slides?|页)", task, re.I)
    if match:
        values.setdefault("min_slides", int(match[1]))
        values.setdefault("max_slides", int(match[2]))
    for key, label in (("audience", "audience|听众|受众"), ("language", "language|语言|输出语言")):
        match = re.search(rf"^\s*[-*]?\s*(?:{label})\s*[:：]\s*([^\n]+)", task, re.I | re.M)
        if match:
            values.setdefault(key, match[1].strip())
    match = re.search(r"(\d+(?:\.\d+)?)\s*[- ]?\s*(minutes?|min\b|seconds?|sec\b|分钟|秒)", task, re.I)
    if match:
        multiplier = 60 if match[2].casefold().startswith("min") or match[2] == "分钟" else 1
        values.setdefault("duration_seconds", round(float(match[1]) * multiplier))
    return values


PDF_REF = rb"(\d+\s+\d+)\s+R\b"


def pdf_stream(obj):
    header, sep, body = obj.partition(b"stream")
    if not sep:
        return b""
    body = re.sub(rb"^[ \t]*(?:\r\n?|\n)", b"", body).rsplit(b"endstream", 1)[0]
    if b"/Filter" not in header:
        return body
    if not re.search(rb"/Filter\s*(?:/FlateDecode\b|\[\s*/FlateDecode\s*\])", header):
        return b""
    try:
        decoder = zlib.decompressobj()
        data = decoder.decompress(body, 16 * 1024**2)
        return data if decoder.eof else b""
    except zlib.error:
        return b""


def pdf_cmap(data):
    table = {}
    for kind, block in re.findall(rb"begin(bfchar|bfrange)\b(.*?)end\1", data, re.S):
        tokens = iter(re.findall(rb"<([\da-fA-F]+)>|(\[|\])", block))
        try:
            for code, _ in tokens:
                start = bytes.fromhex(code.decode())
                last = next(tokens)[0] if kind == b"bfrange" else code
                target, bracket = next(tokens)
                count = int(last, 16) - int(code, 16) + 1
                if count < 1 or len(table) + count > 65536:
                    return {}
                for offset in range(count):
                    key = (int(code, 16) + offset).to_bytes(len(start), "big")
                    if bracket:
                        value = bytes.fromhex(next(tokens)[0].decode())
                    else:
                        value = (int(target, 16) + offset).to_bytes(len(target) // 2, "big")
                    table[key] = value.decode("utf-16-be")
                if bracket:
                    next(tokens)
        except (ValueError, OverflowError, StopIteration):
            return {}
    return table


def pdf_tokens(data):
    # Keep literal strings opaque, including balanced parentheses and escaped operators.
    token = re.compile(rb"%[^\r\n]*|<<|>>|<[\da-fA-F\s]*>|\(|/[^][()<>\s/%]+|[^][()<>\s/%]+|[][]")
    escapes = {ord(k): v for k, v in zip("nrtbf", b"\n\r\t\b\f")}
    pos = 0
    while True:
        match = token.search(data, pos)
        if not match:
            return
        word, pos = match[0], match.end()
        if word.startswith(b"%"):
            continue
        if word == b"(":
            depth, buf = 1, bytearray()
            while depth and pos < len(data):
                c = data[pos]
                pos += 1
                if c == 92 and pos < len(data):
                    c = data[pos]
                    pos += 1
                    if c in (10, 13):
                        pos += int(c == 13 and data[pos:pos+1] == b"\n")
                        continue
                    if 48 <= c <= 55:
                        digits = re.match(rb"[0-7]{1,3}", data[pos-1:pos+2])[0]
                        pos += len(digits) - 1
                        c = int(digits, 8) % 256
                    else:
                        c = escapes.get(c, c)
                elif c == 40:
                    depth += 1
                elif c == 41:
                    depth -= 1
                    if not depth:
                        break
                buf.append(c)
            if depth:
                return
            yield bytes(buf)
        elif word.startswith(b"<") and word != b"<<":
            digits = b"".join(word[1:-1].split())
            yield bytes.fromhex((digits + b"0" * (len(digits) % 2)).decode())
        else:
            yield word.decode("latin-1")


def pdf_decode(raw, cmap):
    if raw.startswith((b"\xfe\xff", b"\xff\xfe")):
        return raw.decode("utf-16", "ignore")
    if cmap is not None:
        widths = sorted({len(key) for key in cmap}, reverse=True)
        result, pos = [], 0
        while pos < len(raw):
            for width in widths:
                key = raw[pos:pos+width]
                if key in cmap:
                    result.append(cmap[key])
                    pos += len(key)
                    break
            else:
                return ""  # Unknown glyphs cannot substantiate a quotation.
        return "".join(result)
    if len(raw) % 2 == 0 and b"\0" in raw[::2]:
        return raw.decode("utf-16-be", "ignore")
    return raw.decode("latin-1")


def pdf_content(data, fonts):
    pieces, args, active, font = [], [], False, None
    for token in pdf_tokens(data):
        if token == "BI":
            break  # Do not tokenize inline image bytes as operators.
        if token == "BT":
            active = True
            pieces.append("\n")
        elif token == "ET":
            active = False
        elif token == "Tf" and len(args) >= 2:
            font = args[-2]
        elif active and token in ("Td", "TD", "T*", "Tm"):
            pieces.append("\n")
        elif active and token in ("Tj", "TJ", "'", '"'):
            if token in ("'", '"'):
                pieces.append("\n")
            for part in (args if token == "TJ" else args[-1:]):
                if isinstance(part, bytes):
                    pieces.append(pdf_decode(part, fonts.get(font)))
                elif re.fullmatch(r"-(?:\d+(?:\.\d*)?|\.\d+)", part) and float(part) <= -120:
                    pieces.append(" ")
        elif isinstance(token, bytes) or token.startswith("/") or re.fullmatch(r"[-+.\d]+", token):
            args.append(token)
            continue
        elif token in ("[", "]"):
            continue
        args.clear()
    return BANNED_CHARS.sub(" ", "".join(pieces)).strip()


def pdf_pages(path):
    data = path.read_bytes()
    if re.search(rb"/Encrypt\b", data):
        return []
    objects = {b" ".join(key.split()): body for key, body in
               re.findall(rb"(?<!\d)(\d+\s+\d+)\s+obj\b(.*?)\bendobj\b", data, re.S)}

    def refs(body):
        return [b" ".join(key.split()) for key in re.findall(PDF_REF, body)]

    def field(body, name):
        match = re.search(rb"/" + name + rb"\s*" + PDF_REF, body)
        return b" ".join(match[1].split()) if match else None

    def children(body, name):
        indirect = field(body, name)
        if indirect:
            body = objects.get(indirect, b"").strip()
            return refs(body) if body.startswith(b"[") else [indirect]
        array = re.search(rb"/" + name + rb"\s*\[(.*?)\]", body, re.S)
        return refs(array[1]) if array else []

    root = next((field(obj, b"Pages") for obj in objects.values()
                 if re.search(rb"/Type\s*/Catalog\b", obj)), None)
    roots = [root] if root else [key for key, obj in objects.items()
                                if re.search(rb"/Type\s*/Pages\b", obj) and not field(obj, b"Parent")]
    if len(roots) != 1:
        return []
    stack = [(key, b"") for key in reversed(roots)]
    pages, seen, maps = [], set(), {}
    while stack:
        key, resources = stack.pop()
        if key in seen or key not in objects:
            return []  # A broken tree cannot establish subsequent page numbers.
        seen.add(key)
        obj = objects[key]
        if b"/Resources" in obj:
            resources = objects.get(field(obj, b"Resources"), obj)
        if re.search(rb"/Type\s*/Pages\b", obj):
            stack.extend((child, resources) for child in reversed(children(obj, b"Kids")))
            continue
        if not re.search(rb"/Type\s*/Page\b", obj):
            return []
        fonts = {}
        dictionary = objects.get(field(resources, b"Font"), resources)
        for name, ref in re.findall(rb"/([^\s/<>[\]()]+)\s+" + PDF_REF, dictionary):
            cmap = field(objects.get(b" ".join(ref.split()), b""), b"ToUnicode")
            if cmap:
                if cmap not in maps:
                    maps[cmap] = pdf_cmap(pdf_stream(objects.get(cmap, b"")))
                fonts["/" + name.decode("latin-1")] = maps[cmap]
        streams = [pdf_stream(objects.get(ref, b"")) for ref in children(obj, b"Contents")]
        pages.append(pdf_content(b"\n".join(streams), fonts))
    return pages


def extract_text(path):
    suffix = path.suffix.casefold()
    if suffix == ".pdf":
        tool = shutil.which("pdftotext")
        if tool:
            try:
                proc = subprocess.run([tool, "-layout", "-enc", "UTF-8", str(path), "-"],
                                      stdin=subprocess.DEVNULL, capture_output=True, timeout=30, check=False)
                if not proc.returncode and proc.stdout.strip():
                    pages = proc.stdout.decode("utf-8").split("\f")
                    if len(pages) > 1 and not pages[-1].strip():
                        pages.pop()
                    if any(page.strip() for page in pages):
                        return "pdf_page", list(enumerate(pages, 1))
            except (OSError, subprocess.TimeoutExpired, UnicodeDecodeError):
                pass
        pages = pdf_pages(path)
        if not any(page.strip() for page in pages):
            raise ValueError("No usable text was extracted")
        return "pdf_page", list(enumerate(pages, 1))
    if suffix == ".docx":
        with zipfile.ZipFile(path) as archive:
            entry = archive.getinfo("word/document.xml")
            if entry.file_size > 16 * 1024**2:
                raise ValueError("DOCX XML exceeds extraction limit")
            root = parse(archive.read(entry))
        ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
        return "docx_paragraph", [(i, "".join(node.text or "" for node in para.iter(f"{{{ns}}}t")))
                                  for i, para in enumerate(root.iter(f"{{{ns}}}p"), 1)]
    if path.stat().st_size > 16 * 1024**2:
        raise ValueError("Source text exceeds extraction limit")
    content = path.read_text(encoding="utf-8-sig")
    return "line", list(enumerate(content.splitlines(), 1))


class Case:
    def __init__(self, path, task_path=None, plan_path=None, template=None, starting=None):
        self.path = Path(path).resolve(strict=True)
        self.root = self.path.parent
        self.task_path = Path(task_path).resolve(strict=True) if task_path else self.root / "task.md"
        self.task = self.task_path.read_text(encoding="utf-8-sig") if self.task_path.is_file() else ""
        check_text(self.task, str(self.task_path))
        self.case = read_json(self.path)
        if not isinstance(self.case, dict):
            raise ValueError("case.json must contain an object")
        self.case_id = self.case.get("case_id", self.case.get("id"))
        if not isinstance(self.case_id, str) or not self.case_id.strip():
            raise ValueError("Case identifier is missing")
        self.contract = self.case.get("output_contract", {})
        self.constraints = constraints_from(self.case, self.task)
        self.plan_path = Path(plan_path).resolve(strict=True) if plan_path else None
        self.sources, self.issues, self.inputs = [], [], {}
        self.task_fingerprint = fingerprint(self.task_path) if self.task_path.is_file() else None
        self.add_path(self.path, "case_manifest", requested_id="case-manifest")
        if self.task_fingerprint:
            self.add_path(self.task_path, "task_instructions", requested_id="task-instructions")
        else:
            self.issues.append(issue("task_instructions_unavailable", "No task.md was present alongside case.json"))
        for name, role, item in declarations(self.case):
            if Path(name).suffix.casefold() not in SUPPORTED:
                continue
            try:
                actual = resolve_input(self.root, name)
            except (ValueError, OSError) as exc:
                self.issues.append(issue("input_file_unavailable", str(exc), path=name))
                continue
            if actual not in {self.path, self.task_path}:
                self.add_path(actual, path_kind(name, role), item.get("source_id"), item)
        # Many cases use a small attachment directory without a manifest for every file.
        # Explicit declarations always determine the role of files already inventoried.
        for path in sorted(self.root.rglob("*")):
            if path.is_file() and path.suffix.casefold() in SUPPORTED and not any(
                fragment.startswith(".") for fragment in path.relative_to(self.root).parts
            ):
                actual = path.resolve()
                if self.root in actual.parents and actual not in {self.path, self.task_path}:
                    self.add_path(actual, path_kind(path.name, ""))
        if self.plan_path:
            self.add_path(self.plan_path, "reviewed_plan", requested_id="reviewed-plan")
        self.template = self.select("target_template", template)
        self.starting = self.select("starting_deck", starting)
        self._texts = None

    def add_path(self, path, role, requested_id=None, meta=None):
        path = Path(path).resolve()
        if path in self.inputs:
            return self.inputs[path]
        if len(self.inputs) >= 160:
            raise ValueError("More than 160 input sources; supply a scoped case folder")
        used = {entry["source_id"] for entry in self.sources}
        source_id = requested_id.strip() if isinstance(requested_id, str) else ""
        if source_id in used:
            raise ValueError(f"Duplicate source_id for different files: {source_id}")
        if not source_id:
            index = len(used) + 1
            while f"source-{index:03}" in used:
                index += 1
            source_id = f"source-{index:03}"
        displayed = path.relative_to(self.root).as_posix() if self.root in path.parents else str(path)
        record = {"source_id": source_id, "path": displayed, "role": role, **fingerprint(path)}
        for field in ("title", "version", "publication_type", "doi", "label"):
            if meta and isinstance(meta.get(field), str):
                record[field] = meta[field]
        self.inputs[path] = record
        self.sources.append(record)
        return record

    def select(self, role, override):
        if override:
            path = resolve_input(self.root, override)
            entry = self.add_path(path, role)
            entry["role"] = role
            return path
        exact = [path for path, value in self.inputs.items() if value["role"] == role]
        unidentified = [path for path, value in self.inputs.items() if value["role"] == "presentation"]
        if len(exact) > 1:
            raise ValueError(f"Multiple {role} candidates; specify the case path explicitly")
        if exact:
            return exact[0]
        known_roles = {value["role"] for value in self.inputs.values()}
        migration = re.search(r"migrat|start(?:ing)?[\s_-]*(?:deck|pptx|presentation)|旧稿|起始稿|迁移", self.task, re.I)
        use_unidentified = (role == "target_template" and ("starting_deck" in known_roles or not migration)
                            or role == "starting_deck" and "target_template" in known_roles and migration)
        if use_unidentified and len(unidentified) == 1:
            self.inputs[unidentified[0]]["role"] = role
            return unidentified[0]
        if unidentified and (role == "target_template" or migration):
            raise ValueError(f"Ambiguous {role} in case attachments; specify its path explicitly")
        return None

    def texts(self):
        if self._texts is not None:
            return self._texts
        result = {}
        for path, source in self.inputs.items():
            if (path.suffix.casefold() not in DOCUMENTS or
                    source["role"] in {"case_manifest", "task_instructions", "reviewed_plan"}):
                continue
            try:
                basis, chunks = extract_text(path)
                if not any(text.strip() for _, text in chunks):
                    raise ValueError("No usable text was extracted")
                for _, text in chunks:
                    check_text(text, f"extracted {path.name}")
                if any(PRIVATE_USE.search(text) for _, text in chunks):
                    self.issues.append(issue("source_glyph_uncertainty", f"Private-use or CID text in {path.name}",
                                             source_id=source["source_id"]))
                result[source["source_id"]] = {"type": basis, "locations": chunks, "path": source["path"]}
            except (ValueError, OSError, KeyError, ET.ParseError, zipfile.BadZipFile,
                    UnicodeDecodeError, subprocess.TimeoutExpired) as exc:
                self.issues.append(issue("source_text_unavailable", str(exc), source_id=source["source_id"]))
        self._texts = result
        return self._texts

    def plan(self):
        if self.plan_path:
            return read_json(self.plan_path), "reviewed_plan"
        embedded = self.case.get("plan", self.case.get("slide_plan"))
        if isinstance(embedded, dict):
            return embedded, "case_plan"
        if isinstance(self.case.get("slides"), list):
            return self.case, "case_plan"
        for path, source in self.inputs.items():
            if path.suffix.casefold() == ".json" and source["role"] == "outline":
                plan = read_json(path)
                if isinstance(plan, dict) and isinstance(plan.get("slides"), list):
                    return plan, "case_outline"
        return {}, "absent"

    def view(self):
        return {"case_id": self.case_id, "mode": "migration" if self.starting else "materials",
                "target_template": self.inputs.get(self.template), "starting_deck": self.inputs.get(self.starting),
                "constraints": self.constraints, "sources": self.sources,
                "task_path": str(self.task_path) if self.task_fingerprint else None,
                "output_contract": self.contract, "uncertainty": self.issues}


def string(value):
    return "" if value is None else str(value)


def strings(value):
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list) and all(isinstance(item, (str, int, float)) and not isinstance(item, bool) for item in value):
        return list(map(string, value))
    raise ValueError("Expected text or a list of text values")


def normalize_quote(text):
    text = unicodedata.normalize("NFKC", text).replace("\u00ad", "")
    text = re.sub(r"(?<=[A-Za-z])-\s+(?=[A-Za-z])", "", text)
    return " ".join(text.translate(str.maketrans("‘’“”–—", "''\"\"--")).split())


def locate_text(ctx, query, source_id=None, limit=8):
    query = " ".join(query.split())
    if not query or limit < 1:
        raise ValueError("A nonempty query and a positive limit are required")
    labels = {"pdf_page": "PDF p.", "docx_paragraph": "paragraph", "line": "line"}
    hits = []
    for source, material in ctx.texts().items():
        if source_id is not None and source != source_id:
            continue
        for pos, text in material["locations"]:
            original = " ".join(text.split())
            for rank, transform in enumerate((str, str.casefold, lambda v: normalize_quote(v).casefold())):
                needle, haystack = transform(query), transform(original)
                start = haystack.find(needle)
                if not needle or start < 0:
                    continue
                # Map a transformed match back to original characters, including ligatures.
                left, right = start, start + len(needle)
                if rank and len(haystack) != len(original):
                    def offset(target):
                        lo, hi = 0, len(original)
                        while lo < hi:
                            mid = (lo + hi) // 2
                            if len(transform(original[:mid])) < target:
                                lo = mid + 1
                            else:
                                hi = mid
                        return lo
                    left, right = offset(left), offset(right)
                excerpt = original[max(0, left - 70):right + 90].strip()
                hit = {"source_id": source, "path": material["path"],
                       "locator": f"{labels[material['type']]} {pos}", "excerpt": excerpt}
                hits.append(((rank, -haystack.count(needle), start), hit))
                break
    return [hit for _, hit in sorted(hits, key=lambda pair: pair[0])[:limit]]


def evidence_location_error(material, locator, excerpt):
    if material is None:
        return None
    pattern = NUMBERED_LOCATORS[material["type"]] + r"(?:\s*(?:[-–—]|to)\s*(\d+))?"
    match = re.search(pattern, locator, re.I)
    if not match:
        return None
    first = int(match[1])
    last = int(match[2] or match[1])
    located = [text for position, text in material["locations"] if first <= position <= last]
    if first < 1 or len(located) != last - first + 1 or not located:
        return "The declared source position is outside the extracted material"
    if isinstance(excerpt, str) and excerpt.strip():
        window = " ".join(located)
        if " ".join(excerpt.split()) not in " ".join(window.split()):
            quote = normalize_quote(excerpt)
            if not quote or quote not in normalize_quote(window):
                return "The quoted excerpt differs from the text at the declared source position"
    return None


def normalized_evidence(plan, ctx):
    raw = plan.get("evidence_map", plan.get("evidence", []))
    if isinstance(raw, dict):
        raw = [{"evidence_id": name, **item} for name, item in raw.items() if isinstance(item, dict)]
    if not isinstance(raw, list):
        raise ValueError("evidence_map must be a list or keyed object")
    result, dependencies = {}, {}
    source_ids = {item["source_id"] for item in ctx.sources}
    extracted = ctx.texts() if raw else {}
    aliases = {name: state for state, names in (
        ("observed_fact", "observed_fact observed fact verified supported"),
        ("inference", "inference inferred derived interpretation"),
    ) for name in names.split()}
    originals = {}
    for index, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            raise ValueError("Every evidence entry must be an object")
        base = string(item.get("evidence_id") or item.get("id")).strip() or f"ev-{index:03d}"
        ident, suffix = base, 2
        while ident in originals and item != originals[ident]:
            ident = f"{base}-{suffix}"
            suffix += 1
        if ident in originals:
            continue
        originals[ident] = item
        source = item.get("source_id") or item.get("source")
        locator = item.get("locator") or item.get("source_locator") or item.get("location")
        if not locator:
            page = item.get("page")
            if isinstance(page, str) and page.strip().isdecimal():
                page = int(page)
            locator = f"PDF p. {page}" if type(page) is int else page
        excerpt = item.get("excerpt") or item.get("quote") or item.get("text")
        item = {**item, "evidence_id": ident}
        if excerpt is not None:
            item["excerpt"] = excerpt
        state = string(item.get("status", item.get("classification"))).strip().casefold()
        classification = aliases.get(state, "unverified_or_missing")
        usable = isinstance(source, str) and source in source_ids and isinstance(locator, str) and locator.strip()
        reasoning, basis = item.get("reasoning"), item.get("basis_evidence_ids")
        has_reasoning = isinstance(reasoning, str) and reasoning.strip()
        has_basis = isinstance(basis, list) and bool(basis) and all(isinstance(ref, str) and ref for ref in basis)
        traceable = classification != "inference" or has_reasoning or has_basis
        mismatch = evidence_location_error(extracted.get(source), locator, excerpt) if usable else None
        if usable and excerpt and source not in extracted and any(
                entry.get("kind") == "source_text_unavailable" and entry.get("source_id") == source
                for entry in ctx.issues):
            mismatch = "The quoted source has no extractable text"
        if not usable or not traceable or mismatch:
            classification = "unverified_or_missing"
        if classification == "unverified_or_missing":
            ctx.issues.append(issue("evidence_unverified", mismatch or "Evidence requires source review",
                                    evidence_id=ident, source_id=source, locator=locator))
        elif classification == "inference" and not has_reasoning:
            dependencies[ident] = set(basis)
        result[ident] = {**item, "status": classification, "source_id": source, "locator": locator}
    verified = {ident for ident, item in result.items()
                if item["status"] != "unverified_or_missing" and ident not in dependencies}
    while dependencies:
        resolved = {ident for ident, basis in dependencies.items() if basis <= verified}
        if not resolved:
            break
        verified.update(resolved)
        for ident in resolved:
            del dependencies[ident]
    for ident in dependencies:
        item = result[ident]
        item["status"] = "unverified_or_missing"
        ctx.issues.append(issue("evidence_unverified", "Inference basis is missing, unverified, or circular",
                                evidence_id=ident, source_id=item["source_id"], locator=item["locator"]))
    return result


def distribute_seconds(slides, indices, remaining, *, weighted):
    weights = {"cover": 2, "problem": 4, "methods": 6, "results": 9, "ablation": 6,
               "limitations": 4, "conclusion": 3, "review": 2}
    by_page = {page: weights.get(slides[page]["role"], 4) if weighted else 1 for page in indices}
    total = sum(by_page.values())
    extras = remaining - len(indices)
    shares = {page: divmod(extras * weight, total) for page, weight in by_page.items()}
    timing = {page: share + 1 for page, (share, _) in shares.items()}
    leftovers = remaining - sum(timing.values())
    for page in sorted(indices, key=lambda page: (-shares[page][1], page))[:leftovers]:
        timing[page] += 1
    return timing


def prepare(ctx, starter):
    plan, basis = ctx.plan()
    if not isinstance(plan, dict):
        raise ValueError("Slide plan must be a JSON object")
    if not starter and not plan.get("slides"):
        plan, basis = auto_plan(ctx), "source_grounded_auto"
    evidence = normalized_evidence(plan, ctx)
    constraints = ctx.constraints.copy()
    for key, value in constraints_from(plan, "").items():
        constraints.setdefault(key, value)
    language = str(constraints.get("language") or "en-US")
    if language.casefold() in {"中文", "chinese", "mandarin", "simplified chinese", "zh"}:
        language = "zh-CN"
    if language.casefold() in {"english", "en"}:
        language = "en-US"
    if not re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*", language):
        language = "en-US"
    slides, seen = [], set()
    if starter:
        exact = read_starter(starter)
        if not exact:
            raise ValueError("Starting deck has no slides")
        attachments = {}
        for item in plan.get("slides", []):
            if not isinstance(item, dict):
                raise ValueError("Migration slide annotations must be objects")
            key = item.get("source_index", item.get("starting_slide", item.get("target_slide", item.get("slide_id"))))
            if isinstance(key, str) and re.fullmatch(r"(?:s)?\d+", key):
                key = int(key.removeprefix("s"))
            if type(key) is not int or not 1 <= key <= len(exact) or key in attachments:
                ctx.issues.append(issue("migration_annotation_unmatched", f"Unknown or duplicate starting-slide selector: {key}"))
            else:
                attachments[key] = item
        source = ctx.inputs[ctx.starting]["source_id"]
        for slide in exact:
            index = slide["source_index"]
            annotate = attachments.get(index, {})
            ident = f"starter-slide-{index}"
            while ident in evidence:
                ident = "source-" + ident
            evidence[ident] = {"evidence_id": ident, "source_id": source, "locator": f"slide {index}, {slide['source_part']}",
                               "status": "observed_fact", "scope": "starting_deck_content"}
            slide["evidence_ids"] = [ident, *strings(annotate.get("evidence_ids"))]
            slide["layout"] = string(annotate.get("layout_id", annotate.get("layout", annotate.get("layout_name"))))
            slide["duration_seconds"] = annotate.get("duration_seconds")
            if annotate.get("role"):
                slide["role"] = str(annotate["role"]).casefold()
            extra = annotate.get("extra_notes") or annotate.get("notes") or annotate.get("speaker_notes")
            if extra:
                slide["notes"] = [*slide["notes"], *strings(extra)]
            slides.append(slide)
    else:
        for index, item in enumerate(plan["slides"], 1):
            if not isinstance(item, dict):
                raise ValueError("Each slide must be an object")
            base = re.sub(r"[^\w.-]+", "-", string(item.get("slide_id"))).strip("-")[:75] or f"s{index:03d}"
            slug, suffix = base, 2
            while slug in seen:
                tail = f"-{suffix}"
                slug = base[:75-len(tail)] + tail
                suffix += 1
            seen.add(slug)
            title = string(item.get("title") or item.get("claim")).strip()
            if not title:
                raise ValueError(f"{slug} has no title or claim")
            claim = string(item.get("claim"))
            body = strings(item.get("bullets", item.get("paragraphs", item.get("body"))))
            body = [text for text in ([claim] if claim and claim != title else []) + body if text.strip()]
            role = string(item.get("role") or ("cover" if index == 1 else "content")).casefold()
            role = {"封面": "cover", "opening": "cover", "title": "cover", "分节": "section"}.get(role, role)
            slides.append({
                "slide_id": slug, "role": role, "title": title, "claim": claim or None, "paragraphs": body,
                "visuals": [], "notes": strings(item.get("notes", item.get("speaker_notes"))),
                "evidence_ids": strings(item.get("evidence_ids")), "layout": string(item.get("layout_id", item.get("layout", item.get("layout_name")))),
                "duration_seconds": item.get("duration_seconds"), "issues": [], "missing_visuals": [],
            })
            for figure in item.get("figures", item.get("images", [])):
                if not isinstance(figure, dict):
                    raise ValueError(f"{slug}: figure entry must be an object")
                label, caption = string(figure.get("label")), string(figure.get("caption"))
                try:
                    blob = from_file(ctx.root, figure)
                    for field in ("path", "fallback_path"):
                        if figure.get(field):
                            ctx.add_path(resolve_input(ctx.root, figure[field]), "figure")
                    slides[-1]["visuals"].append({"kind": "image", "label": label, "caption": caption, "blob": blob})
                except (OSError, ValueError, ET.ParseError) as exc:
                    slides[-1]["missing_visuals"].append({"label": label, "path": figure.get("path")})
                    slides[-1]["issues"].append(issue("figure_unavailable", str(exc), label=label))
                    note = " · ".join(filter(None, (label, caption, str(figure.get("path") or ""))))
                    if note:
                        slides[-1]["notes"].append(note)
            for table in item.get("tables", []):
                if not isinstance(table, dict) or not isinstance(table.get("rows"), list):
                    raise ValueError(f"{slug}: native table requires rows")
                rows = [strings(row) if isinstance(row, list) else [] for row in table["rows"]]
                slides[-1]["visuals"].append({"kind": "table", "label": string(table.get("label")),
                                              "caption": string(table.get("caption")), "rows": rows})
            if not slides[-1]["notes"]:
                slides[-1]["issues"].append(issue("speaker_notes_missing", "The slide plan did not supply talking points"))
    planned_duration = constraints.get("duration_seconds")
    unspecified = [index for index, slide in enumerate(slides) if slide.get("duration_seconds") is None]
    timing = {}
    for slide in slides:
        seconds = slide.get("duration_seconds")
        if isinstance(seconds, float) and seconds.is_integer():
            seconds = int(seconds)
        elif isinstance(seconds, str):
            match = re.fullmatch(r"\s*(\d+)\s*(?:s|sec|seconds?)?\s*", seconds, re.I)
            if match:
                seconds = int(match[1])
        slide["duration_seconds"] = seconds
        if seconds is not None and (type(seconds) is not int or seconds < 1):
            raise ValueError(f"{slide['slide_id']}: duration_seconds must be a positive integer")
    if planned_duration and unspecified:
        remaining = planned_duration - sum(slide.get("duration_seconds") or 0 for slide in slides)
        if remaining >= len(unspecified):
            timing = distribute_seconds(slides, unspecified, remaining, weighted=basis == "source_grounded_auto")
    assigned = 0
    for index, slide in enumerate(slides):
        ids = []
        for ref in slide["evidence_ids"]:
            if ref in evidence:
                ids.append(ref)
            else:
                slide["issues"].append(issue("evidence_reference_missing", f"No evidence entry for {ref}"))
        slide["evidence_ids"] = list(dict.fromkeys(ids))
        if not ids:
            slide["issues"].append(issue("evidence_missing", "No verified locator supplied for this slide"))
        slide["evidence_notes"] = [" · ".join(str(evidence[ref].get(k) or "?") for k in
                                               ("evidence_id", "source_id", "locator", "status")) for ref in ids]
        seconds = slide.get("duration_seconds")
        if seconds is None:
            seconds = timing.get(index)
        if seconds is not None:
            assigned += seconds
            slide["evidence_notes"].append(f"Duration / 时长: {seconds} s")
        slide["duration_seconds"] = seconds
    if not slides:
        raise ValueError("No slides are available")
    exact = constraints.get("slide_count")
    if exact and exact != len(slides):
        ctx.issues.append(issue("slide_count_mismatch", f"Case requests {exact} slides; actual plan has {len(slides)} source pages"))
    if planned_duration and assigned != planned_duration:
        ctx.issues.append(issue("duration_budget_mismatch", f"Assigned {assigned}s of the case's {planned_duration}s"))
    for key, condition in (("min_slides", lambda n: len(slides) < n), ("max_slides", lambda n: len(slides) > n)):
        if constraints.get(key) and condition(constraints[key]):
            ctx.issues.append(issue("slide_count_constraint", f"Plan has {len(slides)} pages; {key}={constraints[key]}"))
    citations = {key for item in evidence.values() for detail in (item.get("label"), item.get("locator"))
                 if isinstance(detail, str) for key in figure_refs(detail)}
    labels = {key for slide in slides for asset in [*slide["visuals"], *slide.get("missing_visuals", [])]
              for key in figure_refs(asset["label"])}
    for slide in slides:
        missing = sorted({ref for text in [slide["title"], *slide["paragraphs"]] for ref in figure_refs(text)} - labels - citations)
        if missing:
            slide["issues"].append(issue("figure_reference_unresolved", "References lack a figure/table label or a source locator",
                                         references=[list(ref) for ref in missing]))
    split = not starter and not exact and not plan.get("lock_slide_count")
    if plan.get("allow_slide_split") and not exact:
        split = True
    return slides, evidence, constraints, language, split, basis, plan

