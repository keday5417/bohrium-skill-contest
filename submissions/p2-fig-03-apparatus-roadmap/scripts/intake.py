"""Read real case materials and normalize case-independent F03 models."""
from __future__ import annotations

import csv
from copy import deepcopy
from decimal import Decimal, InvalidOperation
from hashlib import sha256
from html.parser import HTMLParser
import io
import math
import unicodedata
import shutil
import subprocess
import json
from pathlib import Path
import re
from xml.etree import ElementTree as ET
import zipfile
import zlib


KINDS = {
    "apparatus": ("apparatus", "apparatus_diagram", "equipment", "setup", "experimental_setup", "实验装置", "实验装置图"),
    "process_flow": ("process_flow", "process", "workflow", "flowchart", "process_diagram", "工艺流程", "工艺流程图", "流程图"),
    "technical_route": ("technical_route", "technical_roadmap", "research_roadmap", "roadmap", "research_workflow",
                        "技术路线", "技术路线图", "研究路线"),
}
CHANNELS = {
    "material": ("material", "material_flow", "mass", "mass_flow", "fluid", "gas", "liquid", "pipe", "物料",
                 "物料流", "管路", "流体", "物料流向", "样品流", "样品",
                "sample", "reagent", "buffer", "solution", "cell", "cells", "dna", "rna", "protein", "ligand",
                "substrate", "product", "eluate", "lysate", "medium", "media", "tissue", "specimen", "flow",
                "stream", "transport", "feed", "effluent", "waste", "试剂", "缓冲液", "样本", "细胞", "溶液", "产物", "流路",
                "主流程"),
    "energy": ("energy", "energy_flow", "heat", "heat_flow", "thermal", "thermal_flow", "power", "热流", "热量", "能量流", "能量",
                "optical", "light", "laser", "excitation", "emission", "fluorescence", "photon", "beam", "uv",
                "ir", "electrical", "electric", "current", "voltage", "rf", "microwave", "acoustic",
                "ultrasound", "magnetic", "radiation", "光路", "激光", "荧光", "激发光", "发射光", "电学", "电流", "电压", "供电"),
    "control_signal": ("control_signal", "control", "signal", "information", "data", "control_flow",
                       "dependency", "signal_flow", "control_signal_flow", "信号", "控制", "控制信号", "信息流", "依赖", "控制信息",
                "readout", "measurement", "detection", "acquisition", "analysis", "decision", "feedback",
                "trigger", "sync", "clock", "workflow", "step", "sequence", "progression", "stage_link",
                "milestone", "output", "input", "检测", "读出", "采集", "分析", "反馈", "触发", "推进", "阶段衔接", "数据流"),
}
MODEL_KEYS = {
    "nodes": ("nodes", "components", "modules", "equipment", "apparatus_components", "parts", "units", "elements", "steps",
              "process_steps", "operations", "activities", "research_tasks", "tasks", "milestones", "terminals",
              "部件", "装置", "设备", "元件", "节点", "步骤", "工序", "任务", "里程碑", "终点"),
    "edges": ("edges", "connections", "links", "flows", "pipes", "connections_list", "routes", "transitions",
              "dependencies", "relationships", "wires", "arrows", "连接", "管路", "关系", "流向", "依赖", "连线"),
    "stages": ("stages", "phases", "swimlanes", "lanes", "work_packages", "阶段", "研究阶段", "泳道"),
    "insets": ("insets", "callouts", "annotations", "zoom_insets", "details", "放大框", "局部放大"),
}
NODE_IDS = ("id", "component_id", "step_id", "element_id", "node_id", "item_id", "tag", "code", "identifier", "编号", "代号")
SOURCE_KEYS = ("source", "from", "from_id", "source_component", "from_component", "upstream", "upstream_id",
               "start", "origin", "起点", "上游", "来源", "source_id")
TARGET_KEYS = ("target", "to", "to_id", "target_component", "to_component", "target_id", "downstream", "downstream_id",
               "end", "destination", "终点", "下游", "去向")
LABELS = ("label", "name", "title", "display_name", "description", "text", "component_name", "equipment_name", "operation",
          "名称", "标签", "内容")
TEXT_LIMIT = 24_000_000
SOURCE_LIMIT = 500
NUMERIC_FIELDS = ("x", "y", "width", "height")
NONSTEPS = {"terminal", "waste", "outlet", "junction", "merge", "split", "start", "end", "input", "output"}
SYMBOLS = {
    "reactor": ("reactor", "reaction vessel", "反应器", "反应釜"),
    "microscope": ("microscope", "显微镜"),
    "laser": ("laser", "light source", "激光器", "光源"),
    "incubator": ("incubator", "培养箱"),
    "centrifuge": ("centrifuge", "离心机"),
    "microfluidic": ("microfluidic", "microfluidic chip", "flow cell", "flowcell", "微流控芯片", "流室"),
    "chamber": ("chamber", "reaction chamber", "sample chamber", "反应腔", "样品室"),
    "spectrometer": ("spectrometer", "mass spectrometer", "flow cytometer", "光谱仪", "质谱仪", "流式细胞仪"),
    "sequencer": ("sequencer", "测序仪"),
    "plate": ("plate", "microplate", "well plate", "sample tray", "孔板", "样品盘"),
    "detector": ("detector", "camera", "探测器", "相机"),
    "computer": ("computer", "workstation", "analyzer", "工作站", "分析仪", "计算机"),
    "pump": ("pump", "泵"),
    "flow_meter": ("flow meter", "flowmeter", "mass flow controller", "mfc", "质量流量计", "质量流量控制器", "流量计"),
    "valve": ("valve", "阀门", "阀"),
    "sensor": ("sensor", "probe", "thermocouple", "传感器", "探针", "热电偶"),
    "heater": ("heater", "furnace", "heating furnace", "oven", "加热炉", "加热器", "炉"),
    "condenser": ("condenser", "cooler", "冷凝器", "冷却器"),
    "filter": ("filter", "filtration", "过滤器", "滤器", "过滤"),
    "collector": ("collector", "collection flask", "receiver", "收集器", "收集瓶", "接收瓶"),
    "cylinder": ("gas cylinder", "cylinder", "气瓶", "钢瓶"),
    "electrode": ("electrode", "电极", "阴极", "阳极"),
    "controller": ("controller", "控制器"),
    "terminal": ("terminal", "outlet", "waste", "废液", "废气", "终态"),
    "split": ("split", "splitter", "分流"),
    "merge": ("merge", "junction", "合流", "汇合"),
    "milestone": ("milestone", "里程碑"),
}


def key(value):
    value = re.sub(r"([a-z\d])([A-Z])", r"\1_\2", str(value))
    return re.sub(r"[\s-]+", "_", value.strip().casefold())


def text(value):
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return ""


def pick(row, *aliases, default=None):
    normalized = {key(name): value for name, value in row.items()}
    for name in aliases:
        if key(name) in normalized and normalized[key(name)] is not None:
            return normalized[key(name)]
    return default


def matching(row, aliases):
    wanted = {key(name) for name in aliases}
    return [(name, value) for name, value in row.items() if key(name) in wanted]


def named(value, options, fallback=""):
    value = key(value)
    return next((canonical for canonical, aliases in options.items()
                 if value in {key(alias) for alias in (*aliases, canonical)}), fallback)


def issue(code, message, **details):
    return {"code": code, "message": message, "status": "unverified_or_missing", **details}


def distinct(items):
    output, seen = [], set()
    for value in items:
        identity = json.dumps(value, sort_keys=True, ensure_ascii=False)
        if identity not in seen:
            output.append(value)
            seen.add(identity)
    return output


def list_values(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def pointer(parent, token):
    return parent + "/" + str(token).replace("~", "~0").replace("/", "~1")


def entries(value, base, id_field):
    if isinstance(value, list):
        return [(pointer(base, index), entry) for index, entry in enumerate(value)]
    if isinstance(value, dict):
        known = (*NODE_IDS, *LABELS, *SOURCE_KEYS, *TARGET_KEYS, "stage_id", "edge_id", "port_id", "element_id")
        if matching(value, known) and any(not isinstance(item, dict) for item in value.values()):
            return [(base, value)]
        return [(pointer(base, name), {id_field: name, **entry} if isinstance(entry, dict)
                 else {id_field: name, "label": entry}) for name, entry in value.items()]
    return [(base, value)] if text(value) else []


class HTMLText(HTMLParser):
    """Read ordinary HTML blocks while skipping styles and scripts."""

    BLOCKS = {"p", "li", "tr", "br", "div", "section", "article", "h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = None

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.hidden = tag
        elif not self.hidden and tag in self.BLOCKS:
            self.parts.append("\n")
            if re.fullmatch(r"h[1-6]", tag):
                self.parts.append("## ")
        elif not self.hidden and tag in ("td", "th"):
            self.parts.append(" | ")

    def handle_endtag(self, tag):
        if tag == self.hidden:
            self.hidden = None
        elif not self.hidden and tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def xml_tree(data):
    if re.search(rb"<!\s*ENTITY", data, re.I):
        raise ValueError("XML declarations with external or custom entities require manual inspection.")
    return ET.fromstring(data)


def xml_document(data):
    root = xml_tree(data)

    def local(element):
        return element.tag.split("}")[-1]

    if local(root) in {"svg", "mxfile", "mxGraphModel"}:
        return {"format": local(root), "text": data.decode("utf-8"), "problem": "Editable artwork requires visual inspection and an explicit edit workorder."}

    def convert(element):
        children = {}
        for child in element:
            children.setdefault(local(child), []).append(convert(child))
        fields = {**{name.split("}")[-1]: value for name, value in element.attrib.items()},
                  **{name: values if len(values) > 1 else values[0] for name, values in children.items()}}
        content = (element.text or "").strip()
        return {**fields, **({"text": content} if content else {})} if fields else content

    paragraphs = []
    for element in root.iter():
        tag = local(element)
        if tag in {"title", "heading", "h", "p", "paragraph", "list-item", "caption"}:
            content = " ".join("".join(element.itertext()).split())
            if content:
                paragraphs.append(("## " if tag in {"title", "heading", "h"} else "") + content)
    return {"format": "xml", "data": {local(root): convert(root)}, "text": "\n".join(paragraphs)}


def delimited_document(content, delimiter):
    reader = csv.DictReader(io.StringIO(content), delimiter=delimiter)
    rows = [dict(row) for row in reader if None not in row and any(text(value) for value in row.values())]
    if not rows:
        raise ValueError("No structured rows could be read from the delimited material.")
    return {"format": "table", "data": rows, "text": content}


def tabular_header(fields):
    fields = dict.fromkeys(fields)
    return (matching(fields, SOURCE_KEYS) and matching(fields, TARGET_KEYS) or
            matching(fields, (*NODE_IDS, "step_number", "step")) and matching(fields, LABELS))


def workbook_document(data):
    """Read cached cell values from the first workbook sheet, preserving sparse coordinates."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        def read(name):
            if archive.getinfo(name).file_size > TEXT_LIMIT:
                raise ValueError("Worksheet XML exceeds the extraction limit.")
            return xml_tree(archive.read(name))

        def rich(element):
            return "".join(t.text or "" for t in element.findall(".//{*}t"))

        files = set(archive.namelist())
        shared = [rich(si) for si in read("xl/sharedStrings.xml")] if "xl/sharedStrings.xml" in files else []
        sheet = "xl/worksheets/sheet1.xml"
        rels = "xl/_rels/workbook.xml.rels"
        if {"xl/workbook.xml", rels} <= files:
            first = read("xl/workbook.xml").find(".//{*}sheet")
            if first is None:
                raise ValueError("No worksheet in workbook.")
            rid = next((v for k, v in first.attrib.items() if k.split("}")[-1] == "id"), None)
            target = next((r.get("Target") for r in read(rels) if r.get("Id") == rid), None)
            if not target:
                raise ValueError("Missing first worksheet relationship.")
            sheet = target[1:] if target.startswith("/") else "xl/" + target
        lines, rows, headers = [], [], None
        budget = TEXT_LIMIT
        for row in read(sheet).findall(".//{*}row"):
            index = int(row.get("r", len(lines)+1))
            if not len(lines) < index <= 1048576:
                raise ValueError("Invalid worksheet row.")
            cells = {}
            for cell in row.findall("{*}c"):
                ref = re.match(r"([A-Z]{1,3})\d+$", cell.get("r", ""))
                column = 0
                if ref:
                    for letter in ref[1]:
                        column = column * 26 + ord(letter) - 64
                else:
                    column = max(cells, default=0) + 1
                if column > 16384:
                    raise ValueError("Invalid worksheet column.")
                kind = cell.get("t")
                value = cell.findtext("{*}v", "")
                if kind == "s":
                    if not value.isdigit() or int(value) >= len(shared):
                        raise ValueError("Invalid shared string index.")
                    value = shared[int(value)]
                elif kind == "inlineStr":
                    value = rich(cell)
                budget -= len(value)
                if budget < 0:
                    raise ValueError("Worksheet exceeds the extraction limit.")
                cells[column] = " ".join(value.split())
            width = max(cells, default=0)
            budget -= width
            lines.extend([""] * (index - len(lines) - 1))
            lines.append("\t".join(cells.get(i, "") for i in range(1, width+1)))
            if any(cells.values()):
                if headers is None:
                    headers = cells
                else:
                    rows.append({headers[k]: v for k, v in cells.items() if headers.get(k)})
        if not headers:
            raise ValueError("Empty worksheet.")
        return {"format": "table", "data": rows, "text": "\n".join(lines)}


PDF_STRING = rb"\((?:\\(?:\r\n|.)|[^()\\]|\((?:\\.|[^()\\])*\))*\)|<[0-9a-fA-F\s]+>"
PDF_SHOW = re.compile(rb"/ActualText\s*(" + PDF_STRING + rb")\s*>>\s*BDC.*?\bEMC\b|("
                      + PDF_STRING + rb")\s*Tj\b|\[([^\]]*)\]\s*TJ\b", re.S)


def pdf_string(token):
    if token.startswith(b"<"):
        hexdata = b"".join(token[1:-1].split())
        raw = bytes.fromhex((hexdata + b"0" * (len(hexdata) % 2)).decode("ascii"))
    else:
        def unescape(match):
            code = match[1]
            if re.fullmatch(rb"[0-7]+", code):
                return bytes([int(code, 8) % 256])
            return {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f",
                    b"\n": b"", b"\r": b"", b"\r\n": b""}.get(code, code)
        raw = re.sub(rb"\\([0-7]{1,3}|\r\n|.)", unescape, token[1:-1], flags=re.S)
    if raw.startswith((b"\xfe\xff", b"\xff\xfe")):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8")
    except UnicodeError:
        return raw.decode("cp1252")


def pdf_pages(data):
    """Bounded fallback for simple PDF page trees and unfiltered or Flate text streams."""
    if b"/Encrypt" in data:
        raise ValueError("Encrypted PDF")
    objects = dict(re.findall(rb"(\d+)\s+\d+\s+obj\b(.*?)\bendobj\b", data, re.S))
    if not objects and b"stream" in data:
        objects = {b"0": data}
    ref = rb"(\d+)\s+\d+\s+R\b"
    pages = []
    visited = set()

    def walk(number):
        if number in visited:
            raise ValueError("Repeated page tree reference")
        visited.add(number)
        body = objects[number]
        if re.search(rb"/Type\s*/Page\b", body):
            contents = re.search(rb"/Contents\s*(\[[^]]*\]|\d+\s+\d+\s+R)", body)
            pages.append(re.findall(ref, contents[1]) if contents else [])
        else:
            kids = re.search(rb"/Kids\s*\[([^]]*)\]", body)
            if not kids:
                raise ValueError("Unsupported page tree")
            for child in re.findall(ref, kids[1]):
                walk(child)

    catalog = next((body for body in objects.values() if re.search(rb"/Type\s*/Catalog\b", body)), b"")
    root = re.search(rb"/Pages\s*" + ref, catalog)
    if root:
        walk(root[1])
    else:
        for number, body in objects.items():
            if re.search(rb"/Type\s*/Page\b", body):
                walk(number)
    if not pages:
        pages = [[n] for n, body in objects.items() if b"stream" in body and b"/Image" not in body]
    remaining = TEXT_LIMIT
    result = []
    for references in pages:
        lines = []
        for number in references:
            body = objects[number]
            stream = re.search(rb"\bstream[ \t]*(?:\r\n?|\n)(.*?)endstream", body, re.S)
            if not stream:
                raise ValueError("Missing content stream")
            header, content = body[:stream.start()], stream[1]
            if b"/FlateDecode" in header:
                decoder = zlib.decompressobj()
                content = decoder.decompress(content, remaining+1)
                if not decoder.eof:
                    raise ValueError("Truncated or excessive PDF stream")
            elif b"/Filter" in header:
                raise ValueError("Unsupported filter")
            remaining -= len(content)
            if remaining < 0:
                raise ValueError("PDF extraction limit")
            for actual, literal, array in PDF_SHOW.findall(content):
                tokens = [actual or literal] if not array else re.findall(PDF_STRING, array, re.S)
                line = "".join(map(pdf_string, tokens))
                if any(ord(c) < 32 and c not in "\r\n\t" for c in line):
                    raise ValueError("Unsupported PDF font encoding")
                lines.append(line)
        result.append("\n".join(lines))
    return result


def read_document(data, path):
    suffix = path.suffix.casefold()
    if data.startswith(b"%PDF-") or suffix == ".pdf":
        doc = {"format": "pdf", "pages": []}
        tool = shutil.which("pdftotext")
        if tool:
            try:
                run = subprocess.run([tool, "-layout", "-enc", "UTF-8", str(path), "-"],
                                     capture_output=True, timeout=30, check=False)
                if not run.returncode and len(run.stdout) <= TEXT_LIMIT:
                    pages = run.stdout.decode("utf-8").removesuffix("\f").split("\f")
                    if any(page.strip() for page in pages):
                        doc.update(pages=pages, text="\f".join(pages))
            except (OSError, UnicodeError, subprocess.TimeoutExpired):
                pass
        if not doc["pages"]:
            try:
                pages = pdf_pages(data)
                doc.update(pages=pages, text="\f".join(pages))
            except (KeyError, ValueError, zlib.error, RecursionError):
                pass
        blank = [i for i, page in enumerate(doc["pages"], 1) if not page.strip() or "\ufffd" in page]
        if blank or not doc["pages"]:
            doc["problem"] = f"Unreadable or scanned PDF pages {blank or 'unknown'}. Inspect manually."
        return doc
    if suffix == ".xlsx":
        return workbook_document(data)
    if suffix in (".docx", ".odt"):
        member = "word/document.xml" if suffix == ".docx" else "content.xml"
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if archive.getinfo(member).file_size > TEXT_LIMIT:
                raise ValueError("Expanded document XML exceeds the extraction limit.")
            doc = xml_document(archive.read(member))
        doc["format"] = suffix[1:]
        return doc
    if suffix in (".png", ".jpeg", ".jpg", ".webp", ".tif", ".tiff", ".bmp", ".gif", ".emf", ".vsdx",
                  ".xls", ".pptx", ".zip", ".gz", ".dmg"):
        return {"format": suffix.lstrip("."), "problem": "This material format requires Agent inspection."}
    encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    content = data.decode(encoding)
    if "\x00" in content or any(ord(character) < 32 and character not in "\t\n\r\f" for character in content):
        raise ValueError("Input contains binary data or unsupported text encoding.")
    if suffix == ".json" or content.lstrip().startswith(("{", "[")) and suffix not in (".jsonl", ".ndjson"):
        try:
            return {"format": "json", "data": json.loads(content), "text": content}
        except ValueError:
            if suffix == ".json":
                raise
    if suffix in (".jsonl", ".ndjson"):
        records = [json.loads(line) for line in content.splitlines() if line.strip()]
        return {"format": "jsonl", "data": records, "text": content}
    if suffix in (".csv", ".tsv"):
        return delimited_document(content, "\t" if suffix == ".tsv" else ",")
    if suffix not in (".md", ".rst"):
        first = next((line for line in content.splitlines() if line.strip()), "")
        for delimiter in ("\t", ","):
            if delimiter in first and tabular_header(next(csv.reader([first], delimiter=delimiter))):
                return delimited_document(content, delimiter)
    if suffix in (".html", ".htm") or re.match(r"\s*(?:<!doctype html|<html[\s>])", content, re.I):
        parser = HTMLText()
        parser.feed(content)
        return {"format": "html", "text": "".join(parser.parts)}
    if suffix in (".jats", ".xml", ".svg", ".drawio") or content.lstrip().startswith(("<", "<?xml")):
        try:
            return xml_document(content.encode("utf-8"))
        except ET.ParseError:
            if suffix in (".xml", ".jats", ".svg", ".drawio"):
                raise
    return {"format": "text", "text": content}


def manifest_paths(value, enabled=False):
    groups = {"materials", "inputs", "input_files", "artifacts", "files", "attachments", "assets", "sources",
              "documents", "references", "supporting_materials", "baseline", "editable_source", "source_files"}
    path_names = {"path", "file", "filename", "relative_path", "file_path", "source_path", "local_path"}
    if isinstance(value, dict):
        for name, item in value.items():
            field = key(name)
            if field in path_names and isinstance(item, str) and (
                    enabled or item.startswith("/input/") or re.search(r"\.[A-Za-z0-9]{1,10}$", item)):
                yield item, value
            elif isinstance(item, (dict, list)) or field in groups:
                yield from manifest_paths(item, enabled or field in groups)
    elif isinstance(value, list):
        for item in value:
            yield from manifest_paths(item, enabled)
    elif enabled and isinstance(value, str) and ("." in value.rsplit("/", 1)[-1] or value.startswith("/input/")):
        if len(value) < 512 and "\n" not in value:
            yield value, {}


def file_document(path, role, root, metadata, identifiers):
    name = path.relative_to(root).as_posix() if path.is_relative_to(root) else path.name
    requested = text(pick(metadata, "source_id", "id"))
    identifier = requested or (role if role in ("case", "task") else "source-" + sha256(name.encode()).hexdigest()[:10])
    if identifier in identifiers:
        identifier = "source-" + sha256(name.encode()).hexdigest()[:16]
    identifiers.add(identifier)
    digest = sha256()
    content = bytearray()
    size = 0
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(256 * 1024), b""):
            digest.update(block)
            size += len(block)
            if size <= TEXT_LIMIT:
                content.extend(block)
    source = {
        "source_id": identifier, "path": str(path), "name": name, "role": role, "bytes": size, "sha256": digest.hexdigest(),
        "publication_type": text(pick(metadata, "publication_type", "source_type", "publication_status")) or "unverified",
        "version": text(pick(metadata, "version", "source_version", "edition")) or "unreported",
    }
    for name in ("doi", "title", "url"):
        value = text(pick(metadata, name))
        if value:
            source[name] = value
    if path.suffix.lower() == ".svg":
        source["role"] = "starter_svg"
    if size > TEXT_LIMIT and not (path.suffix.lower() == ".pdf" or content.startswith(b"%PDF-")):
        return {"source": source, "format": path.suffix.lstrip("."), "problem": "File exceeds the text extraction limit."}
    try:
        return {"source": source, **read_document(bytes(content), path)}
    except (ValueError, ET.ParseError, zipfile.BadZipFile, KeyError, LookupError, RuntimeError) as error:
        return {"source": source, "format": path.suffix.lstrip("."), "problem": str(error)}


def load_case(case_path=None, task_path=None, extra_paths=(), exclude=()):
    """Read the declared case, prompt, and real neighboring or explicitly supplied materials."""
    case_path = Path(case_path).resolve() if case_path is not None else None
    root = case_path.parent if case_path else Path(task_path or "task.md").resolve().parent
    explicit_task = task_path is not None
    task_path = Path(task_path).resolve() if explicit_task else root / "task.md"
    identifiers, documents, issues = set(), [], []
    visited = set()

    def add(path, role, metadata=None, strict=False, discovered=False):
        path = path.resolve()
        if path in visited:
            return None
        visited.add(path)
        try:
            doc = file_document(path, role, root, metadata or {}, identifiers)
        except OSError as error:
            if strict:
                raise ValueError(f"{role} input {path}: {error}") from error
            issues.append(issue("source_unavailable", str(error), path=str(path)))
            return None
        doc["source"].update(format=doc["format"], readable=bool(doc.get("text", "").strip() or "data" in doc))
        if role == "material":
            doc["source"]["discovered"] = discovered
            if metadata and (metadata.get("required") is False or
                             metadata.get("required") is not True and metadata.get("role") in
                             ("decorative", "auxiliary", "optional")):
                doc["source"]["optional"] = True
        if "pages" in doc:
            doc["source"]["page_count"] = len(doc["pages"]) or None
        documents.append(doc)
        if doc.get("problem"):
            issues.append(issue("material_requires_review", doc["problem"],
                                source_id=doc["source"]["source_id"], path=str(path)))
        return doc

    case = {}
    if case_path:
        case_document = add(case_path, "case", strict=True)
        case = case_document.get("data")
        if not isinstance(case, dict):
            raise ValueError(f"case.json must contain a JSON object. {case_document.get('problem', '')}".strip())
        if not isinstance(case.get("case_id"), str) or not case["case_id"].strip():
            raise ValueError("case.json requires a nonempty string case_id.")
    if explicit_task or task_path.is_file():
        add(task_path, "task")
    else:
        issues.append(issue("task_unavailable", "No task.md was supplied.", path=str(task_path)))
    for raw_name, metadata in manifest_paths({name: value for name, value in case.items() if name != "output_contract"}):
        declared = Path(raw_name)
        if declared.is_absolute() and declared.is_relative_to(Path("/input")) and root != Path("/input"):
            declared = declared.relative_to("/input")
        path = (root / declared).resolve()
        if not path.is_relative_to(root):
            issues.append(issue("material_outside_input", "Declared material escapes the case directory.", path=raw_name))
            continue
        add(path, "material", metadata)
    for path in extra_paths:
        add(Path(path), "material")
    excluded = [Path(path).resolve() for path in exclude]
    if str(root) not in ("/", "/tmp", "/private/tmp"):
        candidates = sorted(root.rglob("*"))
        for path in candidates:
            relative = path.relative_to(root)
            if (path.is_symlink() or not path.is_file() or
                    any(part.startswith(".") or part == "__pycache__" for part in relative.parts) or
                    any(path.resolve().is_relative_to(folder) for folder in excluded)):
                continue
            if len(visited) >= SOURCE_LIMIT:
                issues.append(issue("material_count_limit", "Automatic discovery reached its file-count limit."))
                break
            add(path, "material", discovered=True)
    return case, {"sources": [doc["source"] for doc in documents], "documents": documents, "uncertainty": issues}


def canonical_symbol(value, label, default):
    name = named(value, SYMBOLS)
    if name:
        return name
    if text(value):
        return key(value)
    label = label.casefold()
    phrases = sorted(((alias, kind) for kind, aliases in SYMBOLS.items() for alias in aliases),
                     key=lambda pair: -len(pair[0]))
    for phrase, kind in phrases:
        if (phrase in label if not phrase.isascii() else re.search(r"\b" + re.escape(phrase) + r"\b", label)):
            return kind
    return default


def direction(value, port):
    match = named(value, {"in": ("input", "inlet", "incoming", "sink", "进", "入"), "out": ("output", "outlet", "outgoing",
                            "source", "出"), "both": ("bidirectional", "either", "inout", "io", "双向")})
    if match:
        return match
    if text(value):
        return key(value)
    if re.search(r"inlet|input|^in$|进|入口", port, re.I):
        return "in"
    if re.search(r"outlet|output|^out$|exhaust|vent|出|排", port, re.I):
        return "out"
    return "both"


def numeric(value):
    if not isinstance(value, str) or not re.fullmatch(
            r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", value.strip()):
        return value
    number = float(value)
    try:
        return number if math.isfinite(number) and Decimal(value) == Decimal(str(number)) else value
    except InvalidOperation:
        return value


def with_geometry(output, row, *fields):
    nested = pick(row, "geometry", "position", "bounds", default={})
    for field in fields:
        value = pick(row, field, default=pick(nested, field) if isinstance(nested, dict) else None)
        if value is not None:
            output[field] = numeric(value)
    return output


def normalize_ports(value):
    if isinstance(value, dict) and matching(value, ("port_id", "id", "name", "port")):
        value = [value]
    elif isinstance(value, dict):
        ports = []
        for name, item in value.items():
            if key(name) in ("inlets", "inputs", "outlets", "outputs", "probes", "exhausts"):
                for _, entry in entries(item, "", "port_id"):
                    port = entry if isinstance(entry, dict) else {"port_id": entry}
                    ports.append({"direction": {"inlets": "in", "inputs": "in", "outlets": "out",
                                                "outputs": "out", "exhausts": "out"}.get(key(name), "both"), **port})
            else:
                ports.append({"port_id": name, **(item if isinstance(item, dict) else {"direction": item})})
        value = ports
    elif isinstance(value, str):
        value = re.split(r"\s*[,;，；]\s*", value)
    output = []
    for item in list_values(value):
        row = item if isinstance(item, dict) else {"port_id": item}
        port = text(pick(row, "port_id", "id", "name", "label", "port", "端口"))
        if not port:
            continue
        normalized = {"port_id": port, "direction": direction(pick(row, "direction", "role", "type"), port)}
        label = text(pick(row, "label", "display_name"))
        if label:
            normalized["label"] = label
        side = text(pick(row, "side", "position"))
        if side:
            normalized["side"] = key(side)
        offset = pick(row, "offset", "fraction")
        if offset is not None:
            normalized["offset"] = numeric(offset)
        output.append(normalized)
    return output


def normalize_node(raw, kind, count, role=""):
    row = raw if isinstance(raw, dict) else {"label": raw}
    label = text(pick(row, *LABELS))
    identifier = text(pick(row, *NODE_IDS))
    number = pick(row, "step_number", "step", "number", "order_number", "sequence_number", "ordinal")
    if isinstance(number, str) and STEP_ID.fullmatch(number):
        number = number.lstrip("Ss")
    source_label = text(pick(row, "source_label")) or label
    numbered = STEP_PREFIX.match(label)
    explicit_kind = pick(row, "kind", "type", "symbol", "component_type", "node_type", "类型")
    explicit_special = named(explicit_kind, SYMBOLS, key(explicit_kind) if text(explicit_kind) else role)
    if kind == "process_flow" and explicit_special not in NONSTEPS | {"milestone"}:
        if number is None and numbered:
            number = numbered[1] or numbered[2]
        if not identifier:
            identifier = f"S{number if number is not None else count}"
        if numbered:
            label = label[numbered.end():]
    if kind == "apparatus" and not identifier:
        tag = re.search(r"\b[A-Z]{1,6}[-_]?\d+\b", label)
        if tag:
            identifier = tag[0]
    identifier = identifier or f"N{count}"
    if not label:
        label = text(explicit_kind) or identifier
    symbol = canonical_symbol(explicit_kind, "" if kind == "process_flow" else label,
                              role or {"apparatus": "component", "process_flow": "step", "technical_route": "method"}[kind])
    output = {"id": identifier, "label": label, "kind": symbol}
    if kind == "apparatus":
        output["component_id"] = text(pick(row, "component_id")) or identifier
    if kind == "process_flow" and (symbol not in NONSTEPS or number is not None or STEP_ID.fullmatch(identifier)
                                   or pick(row, "step_id") is not None):
        output["step_id"] = text(pick(row, "step_id")) or identifier
        if source_label and source_label != label:
            output["source_label"] = source_label
    if number is not None:
        normalized_number = number if isinstance(number, str) and "." in number else numeric(number)
        output["step_number"] = int(normalized_number) if isinstance(normalized_number, float) and normalized_number.is_integer() else normalized_number
    stage = text(pick(row, "stage_id", "phase_id", "lane_id", "stage", "phase", "阶段"))
    if stage:
        output["stage_id"] = stage
    raw_ports = pick(row, "ports", "interfaces", "connections_points", "端口", "接口")
    if raw_ports is None:
        raw_ports = {name: value for name, value in matching(row, ("inlets", "outlets", "probes", "exhausts"))}
    if raw_ports:
        output["ports"] = normalize_ports(raw_ports)
    for field, aliases in {
        "parameters": ("parameters", "settings", "specifications", "parameter", "参数"),
        "notes": ("notes", "note", "注释"), "role": ("role", "function", "用途"),
        "input": ("input", "inputs", "输入"), "method": ("method", "methods", "方法"),
        "output": ("output", "outputs", "deliverables", "输出"),
    }.items():
        value = pick(row, *aliases)
        if value is not None:
            output[field] = value
    if role and "role" not in output:
        output["role"] = role
    return with_geometry(keep_metadata(output, row, "display_identifier", "required_parameters"), row, *NUMERIC_FIELDS)


def keep_metadata(output, row, *fields):
    for field in ("element_id", "source_id", "evidence_id", "evidence_status", *fields):
        if field in row and row[field] is not None:
            output[field] = deepcopy(row[field])
    return output


STEP_ID = re.compile(r"S?(\d+)([a-z]|\.\d+)?", re.I)
STEP_PREFIX = re.compile(
    r"^\s*(?:(?:step|s|步骤)\s*(\d+(?:[a-z]|\.\d+)?)(?=\s|[.、:：)·\-–—]|$)"
    r"|(\d+(?:[a-z]|\.\d+)?)(?=\s*[、:：)·]|\.(?!\d)))"
    r"\s*(?:[.、:：)·\-–—]\s*)?", re.I)


def endpoints(raw):
    if isinstance(raw, dict):
        return text(pick(raw, *NODE_IDS, "node", "component", "ref")), text(pick(raw, "port", "port_id", "interface"))
    value = text(raw)
    if re.fullmatch(r"S?\d+\.\d+", value, re.I):
        return value, ""
    if ("." in value or ":" in value) and not any(marker in value for marker in ("http://", "https://")):
        match = re.fullmatch(r"([^.:]+)[.:]([\w\-]+)", value)
        if match:
            return match[1].strip(), match[2]
    return value, ""


ARROW = re.compile(r"\s*(-->|->|→|⇒|⟶|<--|<-|←|⟵)\s*")


def unlabel_arrow(value):
    channel, label = "", ""
    head = re.match(r"^([^:：]{1,30})[:：]\s*(.+)$", value)
    if head and named(head[1], CHANNELS):
        channel, value = head[1], head[2]
    tail = re.search(r"\s+[(（\[]([^\]()（）]+)[)）\]]\s*$", value)
    if tail:
        label, value = tail[1], value[:tail.start()]
        channel = channel or named(label, CHANNELS)
    return value, channel, label


def arrow_records(value):
    expression, channel, label = unlabel_arrow(value)
    parts = ARROW.split(expression)
    if len(parts) < 3:
        return []
    rows = []
    for position in range(1, len(parts), 2):
        start, end = parts[position - 1].strip(), parts[position + 1].strip()
        if parts[position] in ("<--", "<-", "←", "⟵"):
            start, end = end, start
        starts, ends = branch_endpoints(start), branch_endpoints(end)
        if len(starts) > 1 and len(ends) > 1:
            starts, ends = [start], [end]
        for upstream in starts:
            for downstream in ends:
                rows.append({"source": upstream, "target": downstream, "channel": channel, "label": label})
    return rows


def branch_endpoints(expression):
    branches = re.split(r"\s*(?:,|、|\+)\s*", expression)
    if len(branches) > 1 and all(re.fullmatch(r"(?:[A-Z][A-Z0-9_\-]*(?:[.:][\w\-]+)?|S?\d+(?:[a-z]|\.\d+))", item) for item in branches):
        return branches
    return [expression]


def flag(value):
    return value is True or key(value) in ("true", "yes", "1", "是", "recycle", "feedback", "loop", "回流")


def normalize_edge(raw, kind, count, notes=None):
    row = raw if isinstance(raw, dict) else {}
    start, start_port = endpoints(pick(row, *SOURCE_KEYS))
    end, end_port = endpoints(pick(row, *TARGET_KEYS))
    channel_input = pick(row, "channel", "flow_type", "flow", "type", "kind", "medium", "流型", "流类")
    default = "control_signal" if kind == "technical_route" else "material"
    channel = named(channel_input, CHANNELS)
    output = {"edge_id": text(pick(row, "edge_id", "id", "connection_id", "link_id", "identifier", "编号")) or f"E{count}",
              "source": start, "target": end, "channel": channel or default}
    original = text(channel_input)
    if original and original != channel:
        output["channel_label"] = original
        if not channel and notes is not None:
            notes.append({"code": "channel_fallback", "edge_id": output["edge_id"],
                          "channel_label": original, "channel": default})
    elif text(row.get("channel_label")):
        output["channel_label"] = text(row["channel_label"])
    for side, split_port, aliases in (
        ("source_port", start_port, ("source_port", "from_port", "outlet", "出口")),
        ("target_port", end_port, ("target_port", "to_port", "inlet", "入口")),
    ):
        port = text(pick(row, *aliases)) or split_port
        if port:
            output[side] = port
    label = text(pick(row, *LABELS))
    if label:
        output["label"] = label
    if flag(pick(row, "recycle", "is_recycle", "feedback", "loop", "回流")) or re.search(r"\brecycle\b|回流", label, re.I):
        output["recycle"] = True
    waypoints = pick(row, "waypoints", "points", "route_points")
    if isinstance(waypoints, list):
        output["waypoints"] = [[p.get("x"), p.get("y")] if isinstance(p, dict) else p for p in waypoints]
    for field in ("expected_source", "expected_target", "direction"):
        expected = pick(row, field)
        if expected is not None:
            output[field] = expected
    output = keep_metadata(output, row, "feedback")
    if output.get("source_id") == start and not matching(row, SOURCE_KEYS[:-1]):
        output.pop("source_id")
    return output


def normalize_stage(raw, count):
    row = raw if isinstance(raw, dict) else {"label": raw}
    identifier = text(pick(row, "stage_id", "phase_id", "lane_id", "id", "tag", "编号")) or f"P{count}"
    output = {"stage_id": identifier, "label": text(pick(row, *LABELS)) or f"Phase {count}"}
    for field, aliases in {
        "input": ("input", "inputs", "resources", "输入"),
        "method": ("method", "methods", "approach", "方法"),
        "output": ("output", "outputs", "deliverables", "milestone", "输出", "交付物"),
    }.items():
        value = pick(row, *aliases)
        if value is not None:
            output[field] = value
    return with_geometry(keep_metadata(output, row), row, *NUMERIC_FIELDS)


def identifying_content(raw, aliases):
    return any(text(value) for _, value in matching(raw, aliases)) if isinstance(raw, dict) else bool(text(raw))


def normalize_inset(raw, count):
    row = raw if isinstance(raw, dict) else {"target": raw}
    target, _ = endpoints(pick(row, "target", "component_id", "node_id", "node", "component", "detail_of", "放大对象"))
    output = {"element_id": text(pick(row, "element_id", "inset_id", "id")) or f"I{count}",
              "target": target, "label": text(pick(row, *LABELS)) or f"Detail · {target}"}
    note = text(pick(row, "note", "notes", "caption"))
    if note:
        output["note"] = note
    return with_geometry(keep_metadata(output, row), row, *NUMERIC_FIELDS)


def model_kind(row, inherited=""):
    explicit = pick(row, "diagram_kind", "diagram_type", "kind", "figure_type", "type", "图型", "图种")
    if named(explicit, KINDS):
        return named(explicit, KINDS)
    if matching(row, (*MODEL_KEYS["stages"], "milestones", "research_tasks", "里程碑")):
        return "technical_route"
    if matching(row, ("steps", "process_steps", "step_order", "body_order", "operations", "工序", "步骤")):
        return "process_flow"
    if matching(row, ("components", "equipment", "apparatus_components", "parts", "units", "部件", "装置", "设备")):
        return "apparatus"
    return inherited


def record_status(value):
    token = key(value)
    return {"observed": "observed_fact", "verified": "observed_fact", "fact": "observed_fact",
            "inferred": "inference", "derived": "inference", "missing": "unverified_or_missing", "unverified": "unverified_or_missing"
            }.get(token, token if token in ("observed_fact", "inference", "unverified_or_missing") else "unverified_or_missing")


class Model:
    """Collect located observations for one drawing before resolving IDs."""

    FIELDS = ("nodes", "edges", "stages", "insets")
    IDENTIFIERS = {"nodes": "id", "edges": "edge_id", "stages": "stage_id", "insets": "element_id"}

    def __init__(self, kind="", source=None):
        self.kind = kind
        self.source = source or {}
        self.rows = {name: [] for name in self.FIELDS}
        self.options = {}

    def append(self, field, raw, locator, source=None, role="", stage=""):
        self.rows[field].append((raw, locator, source if source is not None else self.source, role, stage))

    def find_options(self, row):
        for field, aliases in {
            "diagram_id": ("diagram_id", "figure_id"), "title": ("title", "figure_title", "diagram_title", "标题"),
            "subtitle": ("subtitle", "caption"), "orientation": ("orientation", "layout_direction", "direction"),
            "step_order": ("step_order", "sequence", "numbered_order", "reference_order"),
                "body_order": ("body_order", "source_step_order", "body_steps", "text_order", "text_step_order"),
            "required_parameters": ("required_parameters",), "legend": ("legend", "legend_items"),
            "width": ("width", "canvas_width"), "height": ("height", "canvas_height"), "dpi": ("dpi", "resolution"),
            "canvas": ("canvas",), "legend_y": ("legend_y",),
            "status": ("status",), "illustrative": ("illustrative", "illustrative_example"),
        }.items():
            value = pick(row, *aliases)
            if value is not None and field not in self.options:
                if field == "canvas" and isinstance(value, dict):
                    value = {k: numeric(v) if k in ("width", "height") else v for k, v in value.items()}
                self.options[field] = numeric(value) if field in ("width", "height", "legend_y", "dpi") else value

    def add_container(self, row, location):
        self.find_options(row)
        for field, names in MODEL_KEYS.items():
            for member, raw in matching(row, names):
                role = {"milestones": "milestone", "里程碑": "milestone", "terminals": "terminal",
                        "终点": "terminal"}.get(key(member), "")
                # Standalone roadmap milestones may describe whole phases. Keep
                # milestones attached to an existing stage as activity nodes.
                if (key(member) == "milestones" and self.kind == "technical_route"
                        and not matching(row, MODEL_KEYS["stages"])
                        and not any(isinstance(item, dict) and matching(item, ("stage", "phase", "lane_id"))
                                    for item in list_values(raw))):
                    self.add_rows("stages", raw, pointer(location, member))
                    continue
                leaf = pointer(location, member)
                if isinstance(raw, dict):
                    singular = {"nodes": ("node", "component", "step", "activity", "task", "milestone", "equipment"),
                                "edges": ("connection", "edge", "flow", "link", "transition", "dependency"),
                                "stages": ("stage", "phase", "lane"), "insets": ("inset", "detail")}[field]
                    wrappers = matching(raw, singular)
                    if wrappers and len(wrappers) == len(raw):
                        for name, child in wrappers:
                            self.add_rows(field, child, pointer(leaf, name), role)
                        continue
                self.add_rows(field, raw, leaf, role)
        for channel, names in CHANNELS.items():
            for member, raw in matching(row, [f"{name}_connections" for name in names] + [
                    "material_flows" if channel == "material" else
                    "energy_flows" if channel == "energy" else "control_signals"]):
                for locator, entry in entries(raw, pointer(location, member), "edge_id"):
                    if isinstance(entry, str):
                        for edge in arrow_records(entry) or [{"unparsed_connection": entry}]:
                            self.append("edges", {**edge, "channel": channel}, locator)
                    elif isinstance(entry, dict):
                        self.append("edges", {"channel": channel, **entry}, locator)

    def add_rows(self, field, raw, leaf, role=""):
        for locator, entry in entries(raw, leaf, self.IDENTIFIERS[field]):
            if field == "edges" and isinstance(entry, str):
                arrows = arrow_records(entry) or [{"unparsed_connection": entry}]
                for edge in arrows:
                    self.append(field, edge, locator)
                continue
            if field == "edges" and isinstance(entry, list) and len(entry) == 2:
                entry = {"source": entry[0], "target": entry[1]}
            if field == "edges" and isinstance(entry, dict) and text(pick(entry, "label")) and not matching(entry, (*SOURCE_KEYS, *TARGET_KEYS)):
                expression = text(pick(entry, "label"))
                arrows = arrow_records(expression)
                if arrows:
                    for edge in arrows:
                        self.append(field, {"edge_id": pick(entry, "edge_id"), **edge}, locator)
                    continue
            self.append(field, entry, locator, role=role)

    def attach(self, other):
        self.options = {**other.options, **self.options}
        for field, values in other.rows.items():
            self.rows[field].extend(values)

    def has_data(self):
        return any(self.rows.values())

    def assemble(self, inferred_kind, automatic, title_fallback):
        kind = self.kind or inferred_kind or "apparatus"
        evidence, uncertainties = [], []
        output = {"diagram_kind": kind, **deepcopy(self.options)}
        output["title"] = text(output.get("title")) or title_fallback or kind.replace("_", " ").title()
        output["orientation"] = named(output.get("orientation"), {"horizontal": ("left_to_right", "lr", "landscape", "横向"),
                                              "vertical": ("top_to_bottom", "tb", "portrait", "纵向")}, "horizontal")
        for field in self.FIELDS:
            output[field] = []
        stage_records = self.rows["stages"]
        accepted_stages = []
        stage_seen = {}
        for raw, locator, source, _, _ in stage_records:
            if not identifying_content(raw, (*LABELS, "stage_id", "phase_id", "id", "input", "method", "output", "milestone")):
                uncertainties.append(issue("stage_identity_unverified", "A stage entry has no reported identity or label.",
                                           source_id=source.get("source_id"), locator=locator))
                continue
            stage = normalize_stage(raw, len(output["stages"]) + 1)
            previous = stage_seen.get(stage["stage_id"])
            if automatic and previous:
                if previous != stage:
                    uncertainties.append(issue("conflicting_stage", f"Conflicting phase descriptions for {stage['stage_id']}.",
                                               source_id=source.get("source_id"), locator=locator, element_id=stage["stage_id"]))
                continue
            stage_seen[stage["stage_id"]] = stage
            output["stages"].append(stage)
            accepted_stages.append((raw, locator, source))
            self.note(evidence, stage["stage_id"], raw, locator, source)
        node_records = list(self.rows["nodes"])
        for stage, (raw, locator, source) in zip(output["stages"], accepted_stages):
            if not isinstance(raw, dict):
                continue
            for member, value in matching(raw, MODEL_KEYS["nodes"]):
                role = "milestone" if key(member) in ("milestones", "里程碑") else ""
                for anchor, entry in entries(value, pointer(locator, member), "id"):
                    node_records.append((entry, anchor, source, role, stage["stage_id"]))
            marker = pick(raw, "milestone", "里程碑")
            if marker:
                for anchor, entry in entries(marker, pointer(locator, "milestone"), "id"):
                    node_records.append((entry, anchor, source, "milestone", stage["stage_id"]))
        step_count = 0
        next_step = 1
        for raw, locator, source, role, stage in node_records:
            if not identifying_content(raw, (*LABELS, *NODE_IDS, "kind", "type", "symbol", "component_type", "node_type", "类型")):
                uncertainties.append(issue("entity_identity_unverified", "A diagram entry has no reported identity or label.",
                                           source_id=source.get("source_id"), locator=locator))
                continue
            recorded = raw if isinstance(raw, dict) else {}
            recorded_kind = text(pick(recorded, "kind", "type", "node_type"))
            special = named(recorded_kind, SYMBOLS, key(recorded_kind)) or role
            explicit_step = (pick(recorded, "step_id", "step_number") is not None or
                             bool(STEP_ID.fullmatch(text(pick(recorded, *NODE_IDS)))))
            numbered = kind == "process_flow" and (special not in NONSTEPS or explicit_step)
            step_count += int(numbered)
            count = next_step if numbered else len(output["nodes"]) + 1
            node = normalize_node(raw, kind, count, role)
            if stage and not node.get("stage_id"):
                node["stage_id"] = stage
            if numbered:
                step_id = STEP_ID.fullmatch(node.get("step_id", ""))
                if step_id:
                    major, branch = step_id.groups()
                    if branch and str(node.get("step_number", major)) == major:
                        node["step_number"] = major + branch
                    node.setdefault("step_number", int(major))
                elif "step_number" not in node:
                    node["step_number"] = next_step
                    node["step_id"] = f"S{next_step}"
                match = STEP_ID.fullmatch(str(node["step_number"]))
                next_step = int(match[1]) + 1 if match else step_count + 1
            previous = next((existing for existing in output["nodes"] if existing["id"] == node["id"]), None)
            if automatic and previous:
                if previous != node:
                    uncertainties.append(issue("conflicting_definition", f"Conflicting observations for {node['id']}.",
                                               source_id=source.get("source_id"), locator=locator, element_id=node["id"]))
            else:
                output["nodes"].append(node)
                self.note(evidence, node["id"], raw, locator, source)
            if isinstance(raw, dict):
                for port in node.get("ports", []):
                    self.note(evidence, f"{node['id']}.{port['port_id']}", raw, locator, source)
                if isinstance(node.get("parameters"), dict):
                    for name, value in node["parameters"].items():
                        parameter_id = f"{node['id']}.{name}"
                        if value is None or isinstance(value, str) and key(value) in {
                                "unknown", "missing", "tbd", "not_reported", "not_provided", "未报告", "未提供", "待确认"}:
                            uncertainties.append(issue("parameter_missing", f"{parameter_id} is unverified or missing.",
                                                       element_id=parameter_id, source_id=source.get("source_id"), locator=locator))
                uncertainty = pick(raw, "uncertainty", "missing", "missing_parameters")
                for item in list_values(uncertainty):
                    uncertainties.append(self.unknown(item, "parameter_unverified", locator, source, node["id"]))
                self.missing_parameters(node, row_required=pick(raw, "required_parameters"), issues=uncertainties,
                                        locator=locator, source=source)
        node_lookup = {}
        for node in output["nodes"]:
            for alias in (node["id"], node.get("step_id"), node.get("component_id"), node["label"]):
                if alias:
                    node_lookup.setdefault(key(alias), set()).add(node["id"])
        stages = {key(stage["stage_id"]): stage["stage_id"] for stage in output["stages"]}
        for stage in output["stages"]:
            stages.setdefault(key(stage["label"]), stage["stage_id"])
        for stage in output["stages"]:
            if re.fullmatch(r"P\d+", stage["stage_id"], re.I):
                number = stage["stage_id"][1:]
                for prefix in ("Phase ", "Stage ", "阶段", "阶段 "):
                    stages.setdefault(key(prefix + number), stage["stage_id"])
        for node in output["nodes"]:
            if node.get("stage_id"):
                node["stage_id"] = stages.get(key(node["stage_id"]), node["stage_id"])
        ids = {node["id"]: node for node in output["nodes"]}
        declared_ports = {node_id for node_id, node in ids.items() if node.get("ports")}
        phases = {stage["stage_id"]: stage for stage in output["stages"]}
        stage_anchors = {}
        if kind == "technical_route":
            for phase, stage in phases.items():
                members = [n for n in output["nodes"] if n.get("stage_id") == phase]
                if not members:
                    identifier = phase + "-anchor"
                    while identifier in ids or identifier in phases:
                        identifier += "-main"
                    node = {"id": identifier, "stage_id": phase, "kind": "activity",
                            "label": text(stage.get("method")) or stage["label"], "derived_from_stage": phase}
                    ids[identifier] = node
                    output["nodes"].append(node)
                    members = [node]
                markers = [n for n in members if "milestone" in (n["kind"], n.get("role"))]
                activities = [n for n in members if n not in markers]
                stage_anchors[phase] = {"source": (markers or activities)[-1]["id"],
                                        "target": (activities or markers)[0]["id"]}

        def resolve(endpoint, side):
            if endpoint in ids:
                return endpoint
            if endpoint in stage_anchors:
                return stage_anchors[endpoint][side]
            matches = node_lookup.get(key(endpoint), ())
            if len(matches) == 1:
                return next(iter(matches))
            phase = stages.get(key(endpoint))
            return stage_anchors[phase][side] if not matches and phase in stage_anchors else endpoint

        accepted_edges = {}
        for raw, locator, source, _, _ in self.rows["edges"]:
            if isinstance(raw, dict) and raw.get("unparsed_connection"):
                uncertainties.append(issue("connection_description_unverified", raw["unparsed_connection"],
                                           source_id=source.get("source_id"), locator=locator))
                continue
            edge = normalize_edge(raw, kind, len(output["edges"]) + 1, output.setdefault("normalization_notes", []))
            for side in ("source", "target"):
                edge[side] = resolve(edge[side], side)
                expected = f"expected_{side}"
                if expected in edge:
                    edge[expected] = resolve(endpoints(edge[expected])[0], side)
            if automatic and (not edge["source"] or not edge["target"] or
                              edge["source"] not in ids or edge["target"] not in ids):
                uncertainties.append(issue("connection_unresolved",
                                           f"Could not establish both ends of {edge['source']} → {edge['target']}.",
                                           source_id=source.get("source_id"), locator=locator))
                continue
            if automatic and kind == "apparatus":
                unresolved = []
                unspecified = []
                for side, expected in (("source", "out"), ("target", "in")):
                    selected = edge.get(side + "_port")
                    named_ports = ids[edge[side]].get("ports", [])
                    if selected:
                        found = next((port for port in named_ports if key(port["port_id"]) == key(selected)), None)
                        if found and found["direction"] in (expected, "both"):
                            edge[side + "_port"] = found["port_id"]
                        elif not found and edge[side] not in declared_ports and direction(None, selected) in (expected, "both"):
                            port = {"port_id": selected, "direction": expected}
                            ids[edge[side]].setdefault("ports", []).append(port)
                            self.note(evidence, f"{edge[side]}.{selected}", raw, locator, source)
                        else:
                            unresolved.append(f"{edge[side]}.{selected}")
                    elif edge[side] in declared_ports:
                        unresolved.append(edge[side])
                    else:
                        unspecified.append(edge[side])
                if unresolved:
                    uncertainties.append(issue("connection_ports_unresolved",
                                               f"Could not establish compatible named ports for {', '.join(unresolved)}.",
                                               source_id=source.get("source_id"), locator=locator))
                    continue
                if unspecified:
                    uncertainties.append(issue("connection_ports_unreported",
                                               f"The component connection is stated. Named interfaces are missing for {', '.join(unspecified)}.",
                                               source_id=source.get("source_id"), locator=locator, element_id=edge["edge_id"]))
            if automatic and any(all(edge.get(name) == seen.get(name) for name in
                                     ("source", "target", "source_port", "target_port", "label", "channel", "channel_label", "recycle"))
                                 for seen in output["edges"]):
                continue
            if automatic and edge["edge_id"] in accepted_edges:
                uncertainties.append(issue("conflicting_connection", f"Conflicting edges share {edge['edge_id']}.",
                                           source_id=source.get("source_id"), locator=locator, element_id=edge["edge_id"]))
                continue
            output["edges"].append(edge)
            accepted_edges[edge["edge_id"]] = edge
            self.note(evidence, edge["edge_id"], raw, locator, source, edge=True)
        for raw, locator, source, _, _ in self.rows["insets"]:
            inset = normalize_inset(raw, len(output["insets"]) + 1)
            matches = node_lookup.get(key(inset["target"]), ())
            if len(matches) == 1:
                inset["target"] = next(iter(matches))
            if automatic and not matches:
                uncertainties.append(issue("inset_target_unresolved", "The requested inset target is ambiguous or absent.",
                                           source_id=source.get("source_id"), locator=locator))
                continue
            output["insets"].append(inset)
            self.note(evidence, inset["element_id"], raw, locator, source)
        for field in ("step_order", "body_order"):
            if field in output:
                raw_order = output[field]
                values = re.split(r"\s*(?:[,;、，]|->|→)\s*", raw_order) if isinstance(raw_order, str) else list_values(raw_order)
                output[field] = []
                for item in values:
                    raw_id = endpoints(item)[0]
                    matches = node_lookup.get(key(raw_id), ())
                    output[field].append(next(iter(matches)) if len(matches) == 1 else raw_id)
        if kind == "process_flow" and "step_order" not in output:
            output["step_order"] = [node["id"] for node in output["nodes"] if node["kind"] not in NONSTEPS or "step_number" in node]
        if automatic and not output["edges"] and len(output["nodes"]) > 1:
            uncertainties.append(issue("connections_unverified", "No explicit, fully resolved connections were available."))
        if automatic and not output["nodes"]:
            uncertainties.append(issue("entities_unverified", "No source-bound drawing elements were extracted automatically."))
        requirements = output.get("required_parameters")
        if isinstance(requirements, dict):
            for node in output["nodes"]:
                self.missing_parameters(node, requirements.get(node["id"]), uncertainties, "", {})
        output["evidence"], output["uncertainty"] = distinct(evidence), distinct(uncertainties)
        return output

    @staticmethod
    def note(evidence, identifier, raw, locator, source, edge=False):
        row = raw if isinstance(raw, dict) else {}
        info = pick(row, "provenance", "evidence", "citation", default={})
        references = list_values(info) or [{}]
        for reference in references:
            reference = reference if isinstance(reference, dict) else {"locator": reference}
            explicit_location = evidence_locator(reference) or evidence_locator(row)
            explicit_source = text(pick(reference, "source_id", "file", "source", default=pick(row, "evidence_source_id")))
            # source_id alone may be the upstream endpoint of a legacy edge.
            if not explicit_source and (not edge or matching(row, SOURCE_KEYS[:-1])):
                explicit_source = text(pick(row, "source_id"))
            if not edge and explicit_location and not explicit_source:
                explicit_source = text(pick(row, "source"))
            source_id = explicit_source or source.get("source_id", "")
            location = text(explicit_location) or (locator if not explicit_source or explicit_source == source.get("source_id") else "")
            status = pick(reference, "status", "evidence_status", default=pick(row, "evidence_status", "status")
                          if explicit_source else pick(row, "evidence_status"))
            if not source_id and not matching(reference, ("quote", "excerpt")) and not matching(row, ("quote", "excerpt")):
                continue
            record = {"evidence_id": text(pick(reference, "evidence_id", "id", default=pick(row, "evidence_id"))) or
                      "EV" + sha256(f"{source_id}:{location}:{identifier}".encode()).hexdigest()[:12],
                      "element_id": identifier, "source_id": source_id, "locator": location,
                      "status": record_status(status) if status else "observed_fact" if location else "unverified_or_missing"}
            quote = text(pick(reference, "quote", "excerpt", default=pick(row, "quote", "excerpt")))
            if quote or matching(reference, ("quote", "excerpt")) or matching(row, ("quote", "excerpt")):
                record["quote"] = quote
            evidence.append(record)

    @staticmethod
    def unknown(item, code, locator, source, identifier):
        details = {"element_id": identifier, "locator": locator, "source_id": source.get("source_id", "")}
        if isinstance(item, dict):
            return {**issue(code, text(pick(item, "message", "reason", "note")) or code, **details),
                    **item, "status": "unverified_or_missing"}
        return issue(code, text(item) or code, **details)

    @staticmethod
    def missing_parameters(node, row_required, issues, locator, source):
        parameters = node.get("parameters")
        for parameter in list_values(row_required):
            if not isinstance(parameter, str):
                continue
            value = pick(parameters, parameter) if isinstance(parameters, dict) else None
            if isinstance(value, dict):
                value = value.get("value")
            if value is None or key(value) in ("", "unknown", "missing", "tbd", "未报告", "未提供", "待确认"):
                issues.append(issue("parameter_missing", f"{node['id']}: {parameter} is unverified or missing.",
                                    element_id=node["id"], source_id=source.get("source_id", ""), locator=locator))


def structured_models(data, source, fallback_kind=""):
    """Recognize drawing vocabulary at arbitrary JSON/XML nesting and in tabular records."""
    models = []

    def scan(value, location, inherited_kind, depth, field_hint=""):
        if depth > 24:
            return
        if isinstance(value, list):
            rows = [row for row in value if isinstance(row, dict)]
            if rows:
                model = Model(inherited_kind, source)
                for index, row in enumerate(value):
                    if not isinstance(row, dict):
                        continue
                    anchor = pointer(location, index)
                    if matching(row, SOURCE_KEYS) and matching(row, TARGET_KEYS):
                        model.append("edges", row, anchor)
                    elif matching(row, ("stage_id", "phase_id")) and matching(row, ("methods", "deliverables", "outputs")):
                        model.kind = "technical_route"
                        model.append("stages", row, anchor)
                    elif (matching(row, NODE_IDS) and matching(row, (*LABELS, "type", "kind"))
                          and not matching(row, ("publication_type", "doi", "path", "filename"))):
                        model.append("nodes", row, anchor, role="milestone" if field_hint == "milestones" else "")
                    else:
                        scan(row, anchor, inherited_kind, depth + 1)
                if model.has_data():
                    models.append(model)
            return
        if not isinstance(value, dict):
            return
        kind = model_kind(value, inherited_kind)
        source_model = Model(kind, source)
        source_model.add_container(value, location)
        if source_model.has_data():
            models.append(source_model)
        consumed = {key(alias) for names in MODEL_KEYS.values() for alias in names}
        metadata = {"output_contract", "result_fields", "evidence", "sources", "uncertainty", "change_records",
                    "expected_result", "rubric", "scoring", "export_requirements", "material_requirements"}
        for name, item in value.items():
            normalized = key(name)
            if normalized in metadata or normalized in consumed and not isinstance(item, dict):
                continue
            child_kind = named(name, KINDS, kind)
            if normalized == "equipment" and source_model.rows["nodes"]:
                continue
            if normalized not in consumed or named(name, KINDS):
                scan(item, pointer(location, name), child_kind, depth + 1, normalized)

    scan(data, "", fallback_kind, 0)
    return models


SECTIONS = {
    "nodes": ("components", "apparatus components", "equipment", "equipment list", "parts", "component list",
              "nodes", "装置部件", "部件", "装置清单", "部件清单", "设备", "设备清单", "元件", "节点"),
    "steps": ("steps", "process", "workflow", "procedure", "process steps", "operating procedure", "实验步骤", "步骤",
              "工艺步骤", "工艺流程", "流程", "操作步骤", "方法步骤"),
    "stages": ("stages", "phases", "technical route", "roadmap", "research phases", "技术路线", "研究阶段", "阶段", "路线图"),
    "edges": ("connections", "flows", "flow direction", "relationships", "dependencies", "links", "piping", "物料流",
              "装配关系", "管路连接", "连线", "连接", "流向", "依赖", "管路"),
    "insets": ("insets", "zoom insets", "details", "局部放大", "放大框"),
}


def text_model(content, source, fallback_kind, line_offset=0):
    """Read explicit headings, tables, numbered steps and matched directional expressions."""
    model = Model(fallback_kind, source)
    section, phase, header = "", "", None
    lines = content.splitlines()
    for line_number, raw in enumerate(lines, line_offset + 1):
        loc = f"line:{line_number}"
        line = raw.strip()
        if not line:
            header = None
            continue
        heading = re.match(r"^#{1,6}\s+(.+)$", line)
        section_name = named((heading[1] if heading else line).rstrip(":：").strip(), SECTIONS)
        if section_name:
            section, phase, header = section_name, "", None
            if not model.kind:
                model.kind = {"nodes": "apparatus", "steps": "process_flow", "stages": "technical_route"}.get(section, "")
            continue
        candidate = (heading[1] if heading else re.sub(r"^[-*+]\s+", "", line)).strip("*_ `")
        stage = re.match(r"^(?:Phase|Stage|阶段|第)\s*(\d+)(?:\s*阶段)?\s*[.、:：–-]?\s*(.+)$", candidate, re.I)
        if stage and not ARROW.search(candidate) and (heading or section == "stages" or len(candidate) < 140):
            phase = f"P{stage[1]}"
            model.append("stages", {"stage_id": phase, "label": f"Phase {stage[1]} · {stage[2]}"}, loc)
            model.kind = "technical_route"
            section, header = "stages", None
            continue
        if heading:
            section, phase, header = "", "", None
            continue
        if "|" in candidate:
            fields = [field.strip() for field in candidate.strip("| ").split("|")]
            if len(fields) > 1:
                if all(re.fullmatch(r":?-{2,}:?", field) for field in fields):
                    continue
                if not header and (matching(dict.fromkeys(fields), (*NODE_IDS, *SOURCE_KEYS, *TARGET_KEYS, *LABELS, "stage_id")) or
                                   ("step" in [key(field) for field in fields] and "operation" in [key(field) for field in fields])):
                    header = fields
                    continue
                if header and len(fields) == len(header):
                    row = dict(zip(header, fields))
                    if matching(row, SOURCE_KEYS) and matching(row, TARGET_KEYS):
                        model.append("edges", row, loc)
                    elif section == "stages":
                        model.append("stages", row, loc)
                    else:
                        if matching(row, ("step", "step_number")):
                            row["step_id"] = "S" + text(pick(row, "step", "step_number")).lstrip("Ss")
                        if not pick(row, *LABELS):
                            label = pick(row, "operation", "operation_name", "procedure", "parameter")
                            if label:
                                row["label"] = label
                        model.append("nodes", row, loc, stage=phase)
                    continue
        if ARROW.search(candidate) and (section or re.match(r"^[\w.:-]+\s*(?:->|-->|→|←|<-)", candidate)):
            for edge in arrow_records(candidate):
                model.append("edges", edge, loc)
            continue
        if section == "edges":
            relationship = re.fullmatch(r"(?:from|由|从)\s+(.+?)\s+(?:to|流向|流入|进入|输送至)\s+(.+?)[。.]?", candidate, re.I)
            relationship = relationship or re.fullmatch(r"(.+?)\s+(?:feeds|connects to|flows to|returns to)\s+(.+?)[。.]?", candidate, re.I)
            relationship = relationship or re.fullmatch(r"(?:由|从)?(.+?)(?:流向|流入|输送至|连接至)(.+?)。?", candidate)
            if relationship:
                model.append("edges", {"source": relationship[1], "target": relationship[2],
                                       "recycle": "returns to" in candidate.casefold() or "回流" in candidate}, loc)
                continue
        explicit_missing = re.search(r"\b(?:not reported|not specified|not supplied|missing|unknown|ambiguous|TBD)\b|缺失|未报告|未提供|未说明|不明确|待确认",
                                     candidate, re.I)
        if explicit_missing and (not heading and not source.get("role") == "task" or section):
            model.options.setdefault("_uncertainty", []).append(issue("reported_gap", candidate,
                                                     source_id=source.get("source_id"), locator=loc))
            if not section or section == "edges":
                continue
        if section == "edges" and re.match(r"^\s*[-*+]\s+", raw):
            model.append("edges", {"unparsed_connection": candidate}, loc)
            continue
        step = STEP_PREFIX.match(candidate)
        if step and (section == "steps" or re.match(r"^(?:S\d|step\s*\d|步骤\s*\d)", candidate, re.I)):
            model.append("nodes", {"step_id": "S" + (step[1] or step[2]), "label": candidate}, loc)
            model.kind = model.kind or "process_flow"
            continue
        if phase and section == "stages":
            role, separator, label = re.split(r"([:：])", candidate, maxsplit=1) if re.search(r"[:：]", candidate) else ("", "", "")
            current_stage = model.rows["stages"][-1][0]
            role = named(role, {"input": ("inputs", "输入"), "method": ("methods", "方法"),
                               "output": ("outputs", "deliverables", "输出", "交付物"), "milestone": ("milestones", "里程碑")})
            if separator and role and label.strip():
                if role == "milestone":
                    model.append("nodes", label.strip(), loc, role="milestone", stage=phase)
                else:
                    existing = list_values(current_stage.get(role))
                    current_stage[role] = existing + [label.strip()]
                continue
        if section == "nodes" and re.match(r"^\s*[-*+]\s+", raw):
            definition = re.match(r"^([\w.-]{1,20})\s*[:：]\s*(.+)$", candidate)
            if definition:
                identifier, label = definition.groups()
            else:
                label = candidate
                token = re.search(r"\b[A-Z]{1,6}[-_]?\d+\b", candidate)
                identifier = token[0] if token else ""
            ports = re.search(r"(?:ports?|端口|接口)\s*[:：]\s*([^;；)）]+)", label, re.I)
            node = {"label": label[:ports.start()].strip(" (,（，;；") if ports else label}
            if identifier:
                node["component_id"] = identifier
            if ports:
                node["ports"] = ports[1]
            model.append("nodes", node, loc)
        elif section == "insets" and re.match(r"^\s*[-*+]\s+", raw):
            first, _, label = candidate.partition(":")
            model.append("insets", {"target": first, "label": label} if label else first, loc)
    return model


def text_models(content, source, fallback_kind):
    """Keep mixed explicit diagram sections distinct and retain document line numbers."""
    types = {"nodes": "apparatus", "steps": "process_flow", "stages": "technical_route"}
    boundaries, lines = [], content.splitlines()
    for index, line in enumerate(lines):
        heading = re.match(r"^\s*#{1,6}\s+(.+?)\s*$", line)
        section = (heading[1] if heading else line.strip()).rstrip(":：")
        kind = named(section, KINDS) or types.get(named(section, SECTIONS))
        if kind and (not boundaries or boundaries[-1][1] != kind):
            boundaries.append((index, kind))
    if len({kind for _, kind in boundaries}) < 2:
        kind = boundaries[0][1] if boundaries else fallback_kind
        return [text_model(content, source, kind)]
    stops = [index for index, _ in boundaries[1:]] + [len(lines)]
    return [text_model("\n".join(lines[index:stop]), source, kind, line_offset=index)
            for (index, kind), stop in zip(boundaries, stops)]


def inline_models(data, source, fallback_kind):
    """Read prose embedded in structured material and retain its field and line locator."""
    excluded = {"output_contract", "result_fields", "evidence", "sources", "uncertainty", "change_records"}

    def scan(value, anchor, depth):
        if depth > 24:
            return
        if isinstance(value, dict):
            for name, item in value.items():
                if key(name) not in excluded:
                    yield from scan(item, pointer(anchor, name), depth + 1)
        elif isinstance(value, list):
            for index, item in enumerate(value):
                yield from scan(item, pointer(anchor, index), depth + 1)
        elif isinstance(value, str) and "\n" in value:
            for model in text_models(value, source, fallback_kind):
                if model.has_data() or model.options.get("_uncertainty"):
                    for field, rows in model.rows.items():
                        model.rows[field] = [(raw, f"{anchor}#{locator}", src, role, stage)
                                             for raw, locator, src, role, stage in rows]
                    for uncertainty in model.options.get("_uncertainty", []):
                        uncertainty["locator"] = f"{anchor}#{uncertainty['locator']}"
                    yield model

    return scan(data, "", 0)


def normalize_uncertainty(value):
    normalized = []
    for record in list_values(value):
        if isinstance(record, dict):
            normalized.append({**record, "status": "unverified_or_missing"})
        elif text(record):
            normalized.append(issue("input_uncertainty", text(record)))
    return normalized


def model_groups(models, fallback_kind):
    result = {}
    distinct_kinds = {model.kind for model in models if model.kind}
    for model in models:
        kind = model.kind or fallback_kind or (next(iter(distinct_kinds)) if len(distinct_kinds) == 1 else "apparatus")
        ident = text(model.options.get("diagram_id"))
        identity = (kind, ident)
        if identity not in result:
            result[identity] = Model(kind)
        result[identity].attach(model)
    return list(result.values())


def canonical_sources(base, explicit):
    """Use hashed inputs when IDs or paths name material already read."""
    records = {source["source_id"]: source for source in base}
    names = {source[attr]: source["source_id"] for source in base for attr in ("path", "name") if source.get(attr)}
    aliases = dict(names)
    for source in list_values(explicit):
        if not isinstance(source, dict):
            continue
        identifier = text(pick(source, "source_id", "id"))
        path = text(pick(source, "path", "file", "name"))
        if not identifier:
            continue
        actual_id = identifier if identifier in records else names.get(path)
        if actual_id:
            records[actual_id] = {**source, **records[actual_id]}
            aliases[identifier] = actual_id
        else:
            records[identifier] = {**source, "source_id": identifier}
    return list(records.values()), aliases


def folded(value):
    """Normalize typography only after selecting a physical source window."""
    # Preserve numeric superscripts/subscripts so 10² cannot verify as 102.
    value = "".join(part if i % 2 else unicodedata.normalize("NFKC", part)
                    for i, part in enumerate(re.split(r"([⁰¹²³⁴⁵⁶⁷⁸⁹₀-₉]+)", value)))
    value = re.sub(r"(?<=[^\W\d_])[-‐\u00ad][ \t]*\r?\n[ \t]*(?=[^\W\d_])", "", value)
    return " ".join(value.replace("\u00ad", "").split())


def physical_pages(doc):
    return doc.get("pages", [doc.get("text", "")])


def locate(materials, query):
    phrase = folded(query).casefold()
    terms = list(dict.fromkeys(re.split(r"[\s,、;；|/]+", phrase)))
    terms = [term for term in terms if term]
    if not terms:
        raise ValueError("locate requires a nonempty query")
    hits = []
    for doc in materials["documents"]:
        for page, body in enumerate(physical_pages(doc), 1):
            lines = body.splitlines()
            end = 0
            while end < len(lines):
                start = end = end + 1
                while (end < len(lines) and re.search(r"[^\W\d_][-‐\u00ad]\s*$", lines[end-1])
                       and re.match(r"\s*[^\W\d_]", lines[end])):
                    end += 1
                content = folded("\n".join(lines[start-1:end]))
                locator = f"page {page} line {start}" + (f"-{end}" if end != start else "")
                # A compact JSON line may cover the entire document. Score only
                # words present in the returned contiguous, citable excerpt.
                lowered = content.casefold()
                positions = sorted({pos for term in terms if (pos := lowered.find(term)) >= 0})
                stop = 0
                for at in positions:
                    if at < stop:
                        continue
                    left, stop = max(0, at-150), min(len(content), at+len(phrase)+150)
                    while left and left < len(content) and content[left].isdigit():
                        left -= 1
                    while stop < len(content) and content[stop-1].isdigit():
                        stop += 1
                    excerpt = content[left:stop]
                    snippet = excerpt.casefold()
                    found = [term for term in terms if term in snippet]
                    if found:
                        hits.append(dict(source_id=doc["source"]["source_id"], page=page,
                                         line_start=start, line_end=end, locator=locator,
                                         excerpt=excerpt, snippet=excerpt, matched_terms=found,
                                         score=2 * len(found) + int(phrase in snippet)))
    return sorted(hits, key=lambda hit: -hit["score"])


WINDOW = re.compile(r"(?:(?:page|p)\s*[:=.]?\s*([0-9]{1,9}))?"
                    r"(?:[\s,;:#]*(?:lines?|l)\s*[:=]?\s*([0-9]{1,9})(?:\s*[-–]\s*([0-9]{1,9}))?)?", re.I)


def evidence_locator(row):
    value = pick(row, "locator", "anchor", "source_locator", "pointer")
    page = text(pick(row, "page"))
    start = text(pick(row, "line_start", "line"))
    end = text(pick(row, "line_end"))
    if value is not None:
        anchor = evidence_locator(value) if isinstance(value, dict) else text(value)
        match = WINDOW.fullmatch(anchor)
        if not match or not (page or start or end):
            return anchor
        if any(a and b and a != b for a, b in zip((page, start, end), match.groups())):
            return "conflicting location"
        page, start, end = page or match[1], start or match[2], end or match[3]
    if end and not start:
        return "incomplete location"
    return " ".join(filter(None, ["page " + page if page else "",
                                   "line " + start + ("-" + end if end else "") if start else ""]))


def quote_matches(lines, locator, quote, pdf):
    match = WINDOW.fullmatch(locator)
    if not match or not (match[1] or match[2]) or (pdf and not match[1]) or not quote:
        return False
    page = int(match[1] or 1)
    if not 1 <= page <= len(lines):
        return False
    body = lines[page-1]
    first = int(match[2] or 1)
    last = int(match[3] or first) if match[2] else len(body)
    if not 1 <= first <= last <= len(body):
        return False
    window = folded("\n".join(body[first-1:last]))
    needle = folded(quote)
    # A substring of a signed value, decimal or longer integer is not that value.
    left = r"(?<![\d.+−⁰¹²³⁴⁵⁶⁷⁸⁹₀-₉-])" if needle[:1].isdigit() else ""
    right = r"(?![\d⁰¹²³⁴⁵⁶⁷⁸⁹₀-₉]|[.,]\d|[eE][+-]?\d)" if needle[-1:].isdigit() else ""
    return bool(needle and re.search(left + re.escape(needle) + right, window))


def check_quotes(records, materials, uncertainties):
    docs = {doc["source"]["source_id"]: doc for doc in materials.get("documents", [])}
    cache = {}
    for record in records:
        if "quote" not in record:
            continue
        source = record["source_id"]
        doc = docs.get(source, {})
        if source not in cache:
            cache[source] = [page.splitlines() for page in physical_pages(doc)]
        if not quote_matches(cache[source], record["locator"], record["quote"], doc.get("format") == "pdf"):
            record["status"] = "unverified_or_missing"
            uncertainties.append(issue("quote_mismatch", "Quote not confirmed at the declared source and location.",
                                       element_id=record["element_id"], source_id=source, locator=record["locator"]))


def evidence_records(value, aliases):
    output = []
    for record in list_values(value):
        if not isinstance(record, dict):
            continue
        source = text(pick(record, "source_id", "source", "file"))
        element = text(pick(record, "element_id", "item_id", "node_id", "edge_id", "stage_id", "component_id", "step_id"))
        locator = evidence_locator(record)
        normalized = {**record, "element_id": element, "source_id": aliases.get(source, source), "locator": locator,
                      "status": record_status(pick(record, "status", "evidence_status", default="observed_fact"))
                      if source and locator else "unverified_or_missing"}
        if matching(record, ("quote", "excerpt")):
            normalized["quote"] = text(pick(record, "quote", "excerpt"))
        normalized["evidence_id"] = text(pick(record, "evidence_id", "id")) or (
            "EV" + sha256(f"{normalized['source_id']}:{locator}:{element}".encode()).hexdigest()[:12])
        output.append(normalized)
    return output


def requested_gaps(diagrams, materials):
    requests = [doc for doc in materials.get("documents", []) if doc["source"].get("role") == "task"]
    requirement = re.compile(r"\b(?:(?:heat(?:er|ing)|furnace)\s+(?:rated\s+)?power|power of the heater)\b|加热(器|炉)?功率", re.I)
    power_names = {"heating_power", "heater_power", "furnace_power", "power", "rated_power", "加热功率", "加热器功率", "功率"}
    unreported = {"", "unknown", "missing", "tbd", "not_reported", "not_provided", "未报告", "未提供", "待确认"}
    result = []
    for doc in requests:
        line = next((index for index, value in enumerate(doc.get("text", "").splitlines(), 1) if requirement.search(value)), None)
        if line is None:
            continue
        for diagram in diagrams:
            for node in diagram["nodes"]:
                if canonical_symbol(node.get("kind"), node["label"], "") != "heater":
                    continue
                parameters = node.get("parameters", {})
                has_power = isinstance(parameters, dict) and any(
                    value is not None and (not isinstance(value, str) or key(value) not in unreported)
                    for _, value in matching(parameters, power_names))
                has_power = has_power or bool(re.search(r"\b\d+(?:\.\d+)?\s*(?:mW|W|kW|MW)\b",
                                                       " ".join(str(node.get(name, "")) for name in ("label", "notes", "parameters"))))
                if not has_power:
                    result.append(issue("requested_heating_power_unverified", f"Heating power is unverified for {node['id']}.",
                                        source_id=doc["source"]["source_id"], locator=f"line:{line}", element_id=node["id"]))
    return result


def remaining_issues(materials, checked, cited):
    """Keep discovery warnings visible in inspect, without claiming unused files were reviewed."""
    sources = {item["source_id"]: item for item in materials.get("sources", [])}
    primary = any(s.get("readable") and s["source_id"] in cited for s in sources.values())
    prompt = "\n".join(d.get("text", "") for d in materials.get("documents", [])
                       if d["source"]["role"] in {"task", "case"}).casefold()
    remaining = []
    for note in normalize_uncertainty(materials.get("uncertainty")):
        if note.get("code") == "material_requires_review":
            identifier = note.get("source_id")
            if identifier in checked:
                continue
            src = sources.get(identifier, {})
            auxiliary = (src.get("discovered") and src.get("role") == "material"
                         and src.get("format") in {"png", "jpeg", "jpg", "webp", "tif", "tiff", "bmp", "gif",
                                                   "emf", "zip", "gz", "pptx", "vsdx", "dmg"}
                         and Path(src["name"]).name.casefold() not in prompt)
            if primary and (auxiliary or src.get("optional")):
                continue
        remaining.append(note)
    return remaining


def build_spec(raw, case=None, materials=None):
    """Normalize reviewed structure or build the readable subset of the original inputs."""
    case, materials = case or {}, materials or {}
    if raw is not None and not isinstance(raw, (dict, list)):
        raise ValueError("A drawing specification must be a JSON object or list.")
    explicit = raw if isinstance(raw, dict) else {}
    base_kind = model_kind(explicit, model_kind(case))
    provisional_title = text(pick(case, "title", "task_title", "name"))
    file_issues = normalize_uncertainty(materials.get("uncertainty"))
    uncertainties = normalize_uncertainty(case.get("uncertainty")) + normalize_uncertainty(explicit.get("uncertainty"))
    sources, aliases = canonical_sources(materials.get("sources", []), explicit.get("sources"))
    autom = raw is None
    models = []
    if autom:
        unmatched = []
        for doc in materials.get("documents", []):
            source = doc["source"]
            selected = structured_models(doc.get("data"), source, base_kind)
            if doc.get("format") in ("pdf", "svg", "mxfile", "mxGraphModel"):
                parsed = []  # Page layout and artwork are evidence for reviewed specifications.
            elif doc.get("format") in ("json", "jsonl", "table"):
                parsed = list(inline_models(doc.get("data"), source, base_kind)) if not selected else []
            else:
                parsed = text_models(doc["text"], source, base_kind) if "text" in doc else []
            if parsed:
                for candidate in parsed:
                    uncertainties.extend(candidate.options.pop("_uncertainty", []))
                if not selected:
                    selected.extend(candidate for candidate in parsed if candidate.has_data())
            if selected:
                models.extend(selected)
            elif source.get("role") == "material" and not doc.get("problem"):
                unmatched.append(source["source_id"])
        if not materials.get("documents"):
            models.extend(structured_models(case, {}, base_kind))
        if unmatched:
            uncertainties.append(issue("materials_need_extraction",
                                       "Some readable materials have no recognized diagram structure. Review and cite relevant passages.",
                                       source_ids=unmatched))
        models = model_groups(models, base_kind)
    else:
        embedded = pick(explicit, "diagrams", "figures", "drawings")
        data = embedded if embedded is not None else raw
        if isinstance(embedded, dict):
            data = []
            for name, row in embedded.items():
                if isinstance(row, dict):
                    kind = named(name, KINDS)
                    data.append({"diagram_id": name, **({"diagram_kind": kind} if kind else {}), **row})
        if isinstance(data, list) and all(isinstance(row, dict) for row in data) and any(
                model_kind(row) or any(matching(row, names) for names in MODEL_KEYS.values()) for row in data):
            for row in data:
                parts = structured_models(row, {}, base_kind)
                if parts:
                    combined = parts[0]
                    for part in parts[1:]:
                        combined.attach(part)
                else:
                    combined = Model(model_kind(row, base_kind))
                    combined.find_options(row)
                models.append(combined)
        else:
            parts = structured_models(data, {}, base_kind)
            if parts:
                combined = parts[0]
                for part in parts[1:]:
                    combined.attach(part)
                models.append(combined)
    if not models:
        models = [Model(base_kind)]
        models[0].find_options(explicit)
        uncertainties.append(issue("spec_no_drawable_model", "No supported drawing entities were extracted. Supply a reviewed diagram specification."))
    diagrams = []
    seen_diagram_ids = set()
    for index, model in enumerate(models, 1):
        diagram = model.assemble(base_kind, autom, provisional_title)
        if diagram.get("status") in ("partial", "failed", "unverified_or_missing"):
            uncertainties.append(issue("source_marked_partial", "Source diagram is incomplete.", diagram=index))
        if not diagram["nodes"] and not diagram["stages"] and not autom:
            uncertainties.append(issue("spec_no_entities", "The provided specification contains no recognized drawing nodes or stages."))
        diagram_id = text(diagram.get("diagram_id")) or diagram["diagram_kind"]
        if diagram_id in seen_diagram_ids:
            diagram_id = f"{diagram_id}-{index}"
        seen_diagram_ids.add(diagram_id)
        diagram["diagram_id"] = diagram_id
        uncertainties.extend(diagram["uncertainty"])
        diagrams.append(diagram)
    reviewed = evidence_records(explicit.get("evidence"), aliases)
    if isinstance(embedded := pick(explicit, "diagrams", "figures", "drawings"), list):
        for diagram, original in zip(diagrams, embedded):
            if isinstance(original, dict):
                diagram["evidence"].extend(evidence_records(original.get("evidence"), aliases))
    for diagram in diagrams:
        diagram["evidence"] = evidence_records(diagram["evidence"], aliases)
        for node in diagram["nodes"]:
            phase = node.get("derived_from_stage")
            if phase:
                inherited = [{**record, "element_id": node["id"], "evidence_id": record["evidence_id"] + "/" + node["id"]}
                             for record in reviewed + diagram["evidence"] if record["element_id"] == phase]
                diagram["evidence"].extend(inherited)
    all_evidence = distinct([*reviewed, *(record for diagram in diagrams for record in diagram["evidence"])])
    check_quotes(all_evidence, materials, uncertainties)
    used_sources = {record["source_id"] for record in all_evidence
                    if record["status"] != "unverified_or_missing" and record["element_id"] and record["locator"]}
    if not autom:
        actual = {source["source_id"] for source in materials.get("sources", [])}
        for record in all_evidence:
            identifier = record["source_id"]
            if identifier not in actual | {"spec", "spec.json", "structured_spec"} or not record["element_id"]:
                uncertainties.append(issue("evidence_source_unverified", "Missing element or unknown source.",
                                           source_id=identifier, element_id=record["element_id"]))
        cited = used_sources.copy()
        for item in list_values(explicit.get("reviewed_sources")):
            if isinstance(item, dict):
                if item.get("reviewed") is False or record_status(item.get("status", "verified")) == "unverified_or_missing":
                    uncertainties.append(issue("unresolved_review", "Review incomplete.", source_id=item.get("source_id")))
                    continue
                item = item.get("source_id")
            identifier = aliases.get(item, item)
            if identifier in actual:
                used_sources.add(identifier)
            else:
                uncertainties.append(issue("review_source_unknown", "Reviewed source absent.", source_id=identifier))
        file_issues = remaining_issues(materials, used_sources, cited)
    uncertainties = distinct(uncertainties + file_issues + requested_gaps(diagrams, materials))
    output = {**diagrams[0],
              "case_id": case.get("case_id") or text(explicit.get("case_id")) or "f03-local",
              "output_contract": deepcopy(case.get("output_contract", explicit.get("output_contract", {}))),
              "sources": sources, "evidence": all_evidence, "uncertainty": uncertainties}
    if not autom:
        output["reviewed_sources"] = sorted(used_sources & actual)
    if len(diagrams) > 1:
        output["diagrams"] = diagrams
        output["normalization_notes"] = [dict(note, diagram_id=d["diagram_id"])
                                         for d in diagrams for note in d.get("normalization_notes", [])]
    for field in ("result_fields", "change_records", "requested_exports", "version"):
        if field in explicit:
            output[field] = deepcopy(explicit[field])
        elif field in case:
            output[field] = deepcopy(case[field])
    return output
