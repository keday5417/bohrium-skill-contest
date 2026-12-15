"""Read F01 materials, extract conservative graph records and verify their anchors."""

from __future__ import annotations

import copy
import csv
import hashlib
import io
import json
import math
import re
import shutil
import subprocess
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

SUPPORTED = {".md", ".txt", ".json", ".csv", ".tsv", ".pdf", ".svg"}
EVIDENCE_STATES = {"observed_fact", "inference", "unverified_or_missing"}
RELATION_TERMS = {
    "activation": (
        "activation", "activate", "activates", "activated", "stimulates",
        "promotes", "upregulates", "激活", "促进", "上调",
    ),
    "inhibition": (
        "inhibition", "inhibit", "inhibits", "inhibited", "suppresses",
        "blocks", "downregulates", "抑制", "阻断", "下调",
    ),
    "causal": ("causal", "cause", "causes", "leads to", "results in", "导致", "引起"),
    "containment": ("containment", "contains", "includes", "comprises", "包含", "含有"),
    "parallel": (
        "parallel", "associated with", "in parallel with", "is parallel to",
        "alongside", "并列", "平行于", "并行于", "相关",
    ),
    "sequence": (
        "sequence", "precedes", "followed by", "then", "before", "feeds into", "is upstream of",
        "先于", "随后进入", "然后",
    ),
    "directed": (
        "directed", "direction", "flows to", "transfers to", "connects to", "→",
        "->", "流向", "进入", "指向",
    ),
    "uncertain": ("uncertain", "conflict", "待核查"),
}
RELATIONS = {
    term: kind for kind, terms in RELATION_TERMS.items() for term in terms
}
TERM_PATTERNS = [
    re.escape(term) if any(ord(char) > 127 for char in term) or term == "->"
    else r"(?<![\w-])" + re.escape(term) + r"(?![\w-])"
    for term in sorted(RELATIONS, key=lambda item: (-len(item), item))
    if term not in RELATION_TERMS
]
RELATION_PATTERN = re.compile("|".join(TERM_PATTERNS), re.IGNORECASE)
PASSIVE_PATTERN = re.compile(
    r"\b(?:is|are|was|were)\s+(activated|inhibited|suppressed|stimulated|"
    r"blocked|upregulated|downregulated)\s+by\b",
    re.IGNORECASE,
)
REVERSE_CLAUSE = re.compile(
    r"\b(?:is\s+|was\s+)?(preceded by|follows|results from|"
    r"is (?:part of|contained in|downstream of)|belongs to)\b|(?:隶属于|属于|←|<-)",
    re.IGNORECASE,
)
CHINESE_PASSIVE = re.compile(r"^(.+?)\s*(?:被|由)\s*(.+?)\s*(激活|抑制|促进|阻断|上调|下调)$")
BAD_CLAUSE = re.compile(
    r"\b(?:no|not|never|neither|might|may|possibly|could|would|"
    r"hypothesized|unclear|unknown|whether|test whether)\b|"
    r"未见|没有|并未|不曾|不一定|是否|可能|假设|尚未|无证据",
    re.IGNORECASE,
)
ACTION_REQUEST = re.compile(
    r"^(?:illustrate|draw|show|add|delete|remove|change|rename|reverse|"
    r"compare|create|complete|produce|render|depict|connect)\b|"
    r"^(?:请|绘制|画出|显示|新增|删除|移除|将|把|改为|反转|完成)",
    re.IGNORECASE,
)
PALETTE = (
    "#236A8A", "#A14D25", "#39734E", "#775293", "#8B6626", "#3B639D",
    "#9D3E59", "#52726A", "#6E536F", "#52637D", "#AA4E17", "#1E7674",
)
LINESTYLES = {"solid", "dashed", "dotted"}
DIMENSIONAL = {
    "concentration", "concentrations", "duration", "time", "temperature",
    "pressure", "mass", "volume", "length", "dose", "浓度", "时间", "温度",
    "压力", "质量", "体积", "长度", "剂量",
}
NUMBER = r"[+−-]?\d+(?:\.\d+)?(?:[eE][+−-]?\d+)?"
MAGNITUDE = rf"{NUMBER}(?:\s*(?:±|–|—|-|~|至|\bto\b)\s*{NUMBER})?"
QUANTITY_RE = re.compile(rf"^({MAGNITUDE})(?:\s*([^\W\d_].*|[%°℃℉‰].*))?$")
GRAPH_COLLECTIONS = {
    "nodes": "node", "entities": "node", "components": "node",
    "steps": "step", "edges": "edge", "relationships": "edge", "relations": "edge",
    "connections": "edge", "links": "edge", "groups": "group",
    "compartments": "group", "panels": "group", "categories": "category",
    "legend": "category", "legend_entries": "category", "data_rows": "row",
    "rows": "row", "records": "row",
}
GRAPH_WRAPPERS = {
    "graph", "diagram", "schematic", "schematic_spec", "figure", "data",
    "input", "inputs", "materials", "material", "sources", "tables", "table",
    "workorder", "extraction", "document", "supplement",
}
TEXT_FIELDS = {"text", "content", "methods", "notes", "description", "caption", "abstract"}
MAX_FILES = 128
MAX_TEXT_BYTES = 8 * 1024 * 1024
MAX_PDF_BYTES = 64 * 1024 * 1024


@dataclass
class Document:
    path: Path
    source_id: str
    sha256: str
    byte_count: int
    role: str
    text: str = ""
    pages: list[str] = field(default_factory=list)
    data: object = None
    spans: dict[str, tuple[int, int]] = field(default_factory=dict)
    issues: list[dict] = field(default_factory=list)
    readable: bool = True


def issue(code, message, **context):
    return {"code": code, "message": message, **context}


def text_value(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return ""
    return str(value).strip()


def first(record, *keys):
    for key in keys:
        if key in record and record[key] is not None and record[key] != "":
            return record[key]
    return None


def identifier(prefix, value):
    base = re.sub(r"[^a-zA-Z0-9_.-]+", "-", text_value(value)).strip("-.")
    if not base or not re.search(r"[a-zA-Z0-9]", base):
        base = hashlib.sha256(text_value(value).encode("utf-8")).hexdigest()[:12]
    return f"{prefix}-{base.lower()}"


def pointer(parent, token):
    escaped = str(token).replace("~", "~0").replace("/", "~1")
    return f"{parent}/{escaped}"


def json_with_spans(text):
    """Walk valid JSON once more to retain exact spans for RFC 6901 pointers."""
    def unique_object(pairs):
        output = {}
        for key, value in pairs:
            if key in output:
                raise ValueError(f"Duplicate JSON key {key!r}")
            output[key] = value
        return output

    def reject_nonfinite(value):
        raise ValueError(f"Nonfinite JSON literal {value!r}")

    def finite_float(value):
        result = float(value)
        if not math.isfinite(result):
            reject_nonfinite(value)
        return result

    result = json.loads(
        text, object_pairs_hook=unique_object, parse_constant=reject_nonfinite, parse_float=finite_float
    )
    spans = {}
    decoder = json.JSONDecoder()
    whitespace = re.compile(r"\s*")

    def advance(pos):
        return whitespace.match(text, pos).end()

    def visit(pos, where):
        start = advance(pos)
        pos = start
        char = text[pos]
        if char == "{":
            pos = advance(pos + 1)
            while text[pos] != "}":
                key, pos = decoder.raw_decode(text, pos)
                pos = visit(advance(pos) + 1, pointer(where, key))
                pos = advance(pos)
                if text[pos] != ",":
                    break
                pos = advance(pos + 1)
            pos += 1
        elif char == "[":
            pos = advance(pos + 1)
            index = 0
            while text[pos] != "]":
                pos = advance(visit(pos, pointer(where, index)))
                if text[pos] != ",":
                    break
                pos = advance(pos + 1)
                index += 1
            pos += 1
        else:
            _, pos = decoder.raw_decode(text, pos)
        spans[where] = (start, pos)
        return pos

    visit(0, "")
    return result, spans


def read_document(path, role="material", identity=None):
    path = Path(path).resolve()
    limit = MAX_PDF_BYTES if path.suffix.lower() == ".pdf" else MAX_TEXT_BYTES
    with path.open("rb") as handle:
        data = handle.read(limit + 1)
        size = len(data)
        digest = hashlib.sha256(data)
        if size > limit:
            for chunk in iter(lambda: handle.read(65536), b""):
                size += len(chunk)
                digest.update(chunk)
            data = None
    sha256 = digest.hexdigest()
    unique = f"{identity or path}\0{sha256}".encode("utf-8")
    source_id = "src-" + hashlib.sha256(unique).hexdigest()[:14]
    document = Document(path, source_id, sha256, size, role)
    if size > limit:
        document.readable = False
        document.issues.append(issue(
            "material_size_limit", f"Material exceeds the {limit} byte processing limit.",
            source_id=source_id, path=str(path),
        ))
        return document

    def unavailable(code, message):
        document.readable = False
        document.issues.append(issue(code, message, source_id=source_id, path=str(path)))

    try:
        if path.suffix.lower() == ".pdf":
            tool = shutil.which("pdftotext")
            if tool is None:
                unavailable("pdf_reader_unavailable", "pdftotext is unavailable for this PDF source.")
                return document
            process = subprocess.run(
                [tool, "-layout", "-enc", "UTF-8", "-", "-"],
                input=data, capture_output=True, timeout=20, check=False,
            )
            if process.returncode != 0:
                unavailable("pdf_extraction_failed", "PDF text extraction failed.")
                return document
            if len(process.stdout) > MAX_TEXT_BYTES:
                unavailable("pdf_text_size_limit", "PDF extracted text exceeds the processing limit.")
                return document
            document.text = process.stdout.decode("utf-8")
            if not document.text.strip():
                unavailable("pdf_has_no_text", "PDF has no detectable text. A visual source check is required.")
                return document
            document.pages = document.text.rstrip("\f").split("\f")
        else:
            document.text = data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
        if "\ufffd" in document.text:
            unavailable("material_replacement_character", "Source contains Unicode replacement characters.")
            return document
        if path.suffix.lower() == ".json":
            document.data, document.spans = json_with_spans(document.text)
    except (OSError, ValueError, RecursionError, subprocess.TimeoutExpired) as error:
        unavailable("material_read_failed", str(error))
    return document


def source_records(documents):
    records = []
    for document in documents:
        record = {
            "source_id": document.source_id,
            "path": str(document.path),
            "name": document.path.name,
            "role": document.role,
            "format": document.path.suffix.lower().lstrip("."),
            "sha256": document.sha256,
            "bytes": document.byte_count,
            "readable": document.readable,
        }
        data = document.data if isinstance(document.data, dict) else {}
        publication = data.get("publication", data.get("metadata", {}))
        if isinstance(publication, dict):
            for key in ("doi", "version", "publication_type", "published_at", "title"):
                value = text_value(publication.get(key))
                if value:
                    record[key] = value
        records.append(record)
    return records


def inspect_inputs(input_dir, case_path=None, task_path=None, extra_paths=()):
    root = Path(input_dir).resolve()
    case_path = Path(case_path or root / "case.json").resolve()
    task_path = Path(task_path or root / "task.md").resolve()
    documents = []
    warnings = []
    seen = set()

    def read(path, role):
        path = Path(path).resolve()
        if path in seen:
            return None
        seen.add(path)
        if not path.is_file():
            warnings.append(issue(
                "source_file_missing", f"Missing {role} source {path.name}.", path=str(path)
            ))
            return None
        try:
            document = read_document(path, "starter_svg" if path.suffix.lower() == ".svg" else role)
        except OSError as error:
            warnings.append(issue("material_read_failed", str(error), path=str(path)))
            return None
        documents.append(document)
        warnings.extend(document.issues)
        return document

    case_doc = read(case_path, "case")
    case = case_doc.data if case_doc and isinstance(case_doc.data, dict) else {}
    if case_doc and case_doc.readable and not isinstance(case_doc.data, dict):
        warnings.append(issue("case_not_object", "case.json must contain an object."))
    read(task_path, "workorder")

    def declared_paths(value):
        if isinstance(value, str):
            path = Path(value)
            if path.suffix.lower() in SUPPORTED and "\n" not in value and "://" not in value:
                yield path
        elif isinstance(value, list):
            for item in value:
                yield from declared_paths(item)
        elif isinstance(value, dict):
            for key, item in value.items():
                if key in {"path", "file", "file_path", "filename", "local_path", "source",
                           "material_path", "data_path"}:
                    yield from declared_paths(item)
                elif isinstance(item, (dict, list)):
                    yield from declared_paths(item)

    declared = {"materials", "material", "files", "input_files", "source_files",
                "sources", "inputs", "attachments", "data_files", "tables"}
    for key in sorted(declared):
        for path in declared_paths(case.get(key)):
            candidate = (root / path).resolve()
            if not candidate.is_relative_to(root):
                warnings.append(issue("source_outside_input", "Source path escapes the input root.", path=str(path)))
                continue
            read(candidate, "material")
    for path in extra_paths:
        read(path, "material")
    if root.is_dir():
        candidates = sorted(
            path for path in root.rglob("*")
            if path.suffix.lower() in SUPPORTED and path.is_file()
            and not any(part.startswith(".") for part in path.relative_to(root).parts)
            and path.resolve().is_relative_to(root)
        )
        for path in candidates:
            if len(documents) >= MAX_FILES:
                warnings.append(issue("material_file_limit", "Additional input files exceeded the processing limit."))
                break
            read(path, "material")
    if not any(document.role in {"material", "starter_svg"} and document.readable for document in documents):
        # Structured case.json may itself provide the complete material.
        material_keys = set(GRAPH_COLLECTIONS).union(GRAPH_WRAPPERS)
        if not material_keys.intersection(case):
            warnings.append(issue("no_material_files", "No separate or structured material file was located."))
    return case, documents, warnings


def json_anchor(document, where, excerpt=None):
    if where not in document.spans:
        return {}
    start, end = document.spans[where]
    result = {"locator": {"json_pointer": where}, "quote": document.text[start:end]}
    if excerpt:
        result["excerpt"] = excerpt
    return result


def line_anchor(quote, line_start, line_end=None, page=None):
    locator = {"line_start": line_start, "line_end": line_start if line_end is None else line_end}
    if page is not None:
        locator["page"] = page
    return {"locator": locator, "quote": quote}


def evidence(document, anchor, state="observed_fact", reasoning=None):
    result = {"source_id": document.source_id, "anchor": anchor, "evidence_status": state}
    if reasoning:
        result["reasoning"] = reasoning
    return result


def unknown_evidence(reason):
    return {
        "source_id": None, "anchor": None, "evidence_status": "unverified_or_missing",
        "reasoning": reason,
    }


# Join only alphabetic word breaks. Keep signs, ranges and inline hyphens.
WORD_BREAK = re.compile(r"(?<=[^\W\d_])[-‐\u00ad][ \t]*\r?\n[ \t]*(?=[^\W\d_])")


def evidence_text(value):
    text = unicodedata.normalize("NFKC", value)
    return " ".join(WORD_BREAK.sub("", text).replace("\u00ad", "").split())


def anchor_matches(document, anchor):
    if not document.readable or not isinstance(anchor, dict):
        return False
    locator = anchor.get("locator")
    quote = anchor.get("quote")
    if not isinstance(locator, dict) or not isinstance(quote, str) or not quote:
        return False
    if not quote.strip() or (document.pages and "page" not in locator):
        return False
    if "json_pointer" in locator:
        if len(locator) != 1:
            return False
        where = locator["json_pointer"]
        if not isinstance(where, str):
            return False
        expected = json_anchor(document, where)
        return bool(expected) and evidence_text(expected["quote"]) == evidence_text(quote)
    start, end = locator.get("line_start"), locator.get("line_end")
    if type(start) is not int or type(end) is not int or not (1 <= start <= end):
        return False
    if "page" in locator:
        page = locator["page"]
        if type(page) is not int or not (1 <= page <= len(document.pages)):
            return False
        lines = document.pages[page - 1].splitlines()
    else:
        lines = document.text.splitlines()
    if end > len(lines):
        return False
    window = "\n".join(lines[start - 1:end])
    # Preserve literal substrings even if a word continues on the next line.
    if scoped_match(normalized_name(quote), normalized_name(window)) and evidence_text(quote):
        return True
    return scoped_match(evidence_text(quote), evidence_text(window))


def scoped_match(literal, window):
    if not literal:
        return False
    # A shortened quote must not turn 35 into 5, or 5.2 into 5.
    if literal[0].isdigit() or literal[-1].isdigit():
        left = r"(?<![\d.+−-])" if literal[0].isdigit() else ""
        right = r"(?!\d|\.\d|[eE][+−-]?\d)" if literal[-1].isdigit() else ""
        return bool(re.search(left + re.escape(literal) + right, window))
    return literal in window


def verify_sources(spec):
    """Reopen source snapshots for an independent verification run."""
    documents = {}
    errors = []
    for record in spec.get("sources", []):
        if not isinstance(record, dict):
            errors.append("Invalid source record")
            continue
        source_id = record.get("source_id")
        path = record.get("path")
        if not isinstance(source_id, str) or not source_id or source_id in documents:
            errors.append(f"Missing or duplicate source ID {source_id!r}")
            continue
        documents[source_id] = None
        if not isinstance(path, str) or not path:
            errors.append(f"{source_id}: missing source path")
            continue
        try:
            document = read_document(path, record.get("role", "material"))
        except (OSError, RuntimeError, ValueError) as error:
            errors.append(f"{source_id}: cannot reopen source {path}: {error}")
            continue
        if document.source_id != source_id or document.sha256 != record.get("sha256") or document.byte_count != record.get("bytes"):
            errors.append(f"{source_id}: source snapshot fingerprint mismatch")
            continue
        document.source_id = source_id
        documents[source_id] = document
    return documents, errors


def validate_evidence(spec, documents=None):
    errors = []
    known = {source.get("source_id") for source in spec.get("sources", []) if isinstance(source, dict)}
    if documents is not None and not isinstance(documents, dict):
        documents = {document.source_id: document for document in documents}

    def check(record, label, nesting=0):
        if not isinstance(record, dict):
            errors.append(f"{label}: invalid evidence record")
            return
        state, source_id, anchor = (record.get(key) for key in ("evidence_status", "source_id", "anchor"))
        if not isinstance(state, str) or state not in EVIDENCE_STATES:
            errors.append(f"{label}: invalid evidence status")
        if state == "inference" and not record.get("reasoning"):
            errors.append(f"{label}: missing inference rationale")
        if source_id is None and anchor is None and state == "unverified_or_missing":
            pass
        elif not isinstance(source_id, str) or source_id not in known:
            errors.append(f"{label}: unrecognized provenance source {source_id!r}")
        elif not isinstance(anchor, dict) or not anchor.get("locator") or not anchor.get("quote"):
            errors.append(f"{label}: missing source locator or quote")
        elif documents is not None and (
            documents.get(source_id) is None or not anchor_matches(documents[source_id], anchor)
        ):
            errors.append(f"{label}: anchor quote or locator does not resolve")
        for field_name in ("evidence", "mapping_evidence", "quantitative_evidence", "label_evidence", "measurements"):
            proofs = record.get(field_name, [])
            if isinstance(proofs, dict):
                proofs = [proofs]
            if not isinstance(proofs, list) or (proofs and nesting >= 4):
                errors.append(f"{label}: invalid {field_name}")
                continue
            for index, proof in enumerate(proofs, 1):
                check(proof, f"{label}/{field_name}[{index}]", nesting + 1)

    for key, identifier_key in (
        ("nodes", "node_id"), ("edges", "edge_id"), ("groups", "group_id"),
        ("categories", "category_id"), ("data_rows", "node_id"),
    ):
        for index, record in enumerate(spec.get(key, []), 1):
            label = record.get(identifier_key, index) if isinstance(record, dict) else index
            check(record, f"{key}/{label}")
    return errors


FIELD_ALIASES = {
    "node_id": ("entity_id", "component_id", "节点id", "实体id"),
    "edge_id": ("relation_id", "relationship_id", "连线id"),
    "group_id": ("panel_id", "compartment_id", "分组id"),
    "category_id": ("class_id", "state_id", "分类id"),
    "label": ("name", "entity", "node", "component", "sample", "step", "节点", "名称", "实体", "样品"),
    "source": ("from", "from_id", "upstream", "subject", "source_node", "起点", "来源节点", "上游"),
    "target": ("to", "to_id", "downstream", "object", "target_node", "终点", "目标节点", "下游"),
    "kind": ("relation", "relationship", "relation_type", "relationship_type", "interaction",
             "effect", "predicate", "关系", "作用"),
    "type": ("entity_type", "node_type", "类型"),
    "group": ("panel", "compartment", "分组", "区室"),
    "parent_id": ("parent", "parent_group_id", "上级分组"),
    "category": ("status", "class", "condition", "state", "状态", "分类", "类别"),
    "category_label": ("class_label", "state_label", "分类名称"),
    "value": ("measurement", "numeric_value", "数值", "值"),
    "unit": ("units", "measurement_unit", "单位"),
    "quantity": ("parameter", "metric", "量", "指标"),
    "color": ("colour", "hex_color", "颜色", "配色"),
    "linestyle": ("line_style", "dash", "线型", "线条"),
}
ALIASES = {
    alias: key for key, alternatives in FIELD_ALIASES.items()
    for alias in (key, *alternatives)
}
KNOWN_ID = re.compile(r"^[a-zA-Z0-9_][a-zA-Z0-9_.:-]{0,95}$")
HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
NAMED_COLORS = {
    "black": "#000000", "white": "#FFFFFF", "red": "#FF0000", "green": "#008000",
    "blue": "#0000FF", "yellow": "#FFFF00", "orange": "#FFA500", "purple": "#800080",
    "gray": "#808080", "grey": "#808080", "brown": "#A52A2A", "pink": "#FFC0CB",
    "teal": "#008080", "navy": "#000080", "cyan": "#00FFFF", "magenta": "#FF00FF",
    "黑色": "#000000", "白色": "#FFFFFF", "红色": "#FF0000", "绿色": "#008000",
    "蓝色": "#0000FF", "黄色": "#FFFF00", "橙色": "#FFA500", "紫色": "#800080",
    "灰色": "#808080", "棕色": "#A52A2A",
}
STYLE_ALIASES = {
    "-": "solid", "实线": "solid", "--": "dashed", "dash": "dashed", "虚线": "dashed",
    ":": "dotted", "dot": "dotted", "点线": "dotted",
}
QUANTITY_HEADER = re.compile(r"^([^(/\[]+?)\s*(?:\(([^)]+)\)|\[([^\]]+)\]|/\s*(\S.+))?$")
ENTITY_DECLARATION = re.compile(
    r"^(?:node|entity|component|sample|step|group|category|节点|实体|组件|样品|步骤|分组|分类)"
    r"\s*[:：]\s*(.+)$", re.IGNORECASE
)
ATTRIBUTE = re.compile(r"([^=：:;；]+)\s*[=：:]\s*([^;；]+)")
BULLET = re.compile(r"^\s*(?:[-*+]\s+|\d+[.)、]\s+)")
ATTR_BLOCK = re.compile(r"\s*\(([^()]*(?:=|：)[^()]*)\)\s*$")
WORD_CLAUSE = re.compile(r"^(?:note|figure|table|output|result|export|materials?|case)\s*[:：]", re.I)
PROSE_CONTEXT = re.compile(
    r"\b(?:and|or|while|because|whereas|which|although|where|after|before|"
    r"during|at|if|under|compared|according|via)\b|"
    r"并且|而且|但是|的条件下|的情况下|同时|或者",
    re.IGNORECASE,
)


def normalize_fields(record):
    fields = {}
    for key, value in record.items():
        cleaned = unicodedata.normalize("NFKC", str(key)).strip().lower()
        normalized = re.sub(r"[\s-]+", "_", cleaned)
        canonical = ALIASES.get(normalized, str(key))
        if canonical not in fields or canonical == key:
            fields[canonical] = value
    if "value" not in fields:
        for key, value in record.items():
            match = QUANTITY_HEADER.fullmatch(str(key).strip())
            if match and match[1].strip().lower() in DIMENSIONAL:
                fields["value"] = value
                fields.setdefault("quantity", match[1].strip())
                if any(match.groups()[1:]):
                    fields.setdefault("unit", next(unit for unit in match.groups()[1:] if unit))
                break
    return fields


def normalize_color(value):
    value = text_value(value).lower()
    if HEX_COLOR.fullmatch(value):
        return value.upper()
    if re.fullmatch(r"#[0-9a-f]{3}", value):
        return "#" + "".join(char * 2 for char in value[1:].upper())
    return NAMED_COLORS.get(value, "")


def normalize_linestyle(value):
    value = text_value(value).lower()
    return value if value in LINESTYLES else STYLE_ALIASES.get(value, "")


def record_kind(record, default=None):
    keys = normalize_fields(record).keys()
    if {"source", "target"}.issubset(keys) or "edge_id" in keys:
        return "edge"
    if default:
        return default
    if "category_id" in keys and ({"color", "linestyle"}.intersection(keys)):
        return "category"
    if "category" in keys or ("value" in keys and ("label" in keys or "node_id" in keys)):
        return "row"
    if "node_id" in keys:
        return "node"
    if "group_id" in keys and ("parent_id" in keys or ("label" in keys and "type" not in keys)):
        return "group"
    return None


def csv_rows(document):
    delimiter = "\t" if document.path.suffix.lower() == ".tsv" else ","
    # Preserve the original physical lines even for cells spanning multiple lines.
    lines = document.text.splitlines()
    reader = csv.reader(io.StringIO(document.text, newline=""), delimiter=delimiter, strict=True)
    try:
        headers = list(next(reader, []))
        previous = reader.line_num
        for values in reader:
            start, end = previous + 1, reader.line_num
            previous = end
            if not values:
                continue
            if len(values) != len(headers) or len(headers) != len(set(headers)):
                yield None, evidence(document, line_anchor("\n".join(lines[start - 1:end]), start, end))
                continue
            yield dict(zip(headers, values)), evidence(
                document, line_anchor("\n".join(lines[start - 1:end]), start, end)
            )
    except csv.Error:
        yield None, evidence(document, line_anchor(lines[0], 1)) if lines else None


def markdown_rows(lines):
    index = 0
    while index + 1 < len(lines):
        header, rule = lines[index:index + 2]
        if "|" not in header or not re.fullmatch(r"[\s|:-]+", rule) or "-" not in rule:
            index += 1
            continue

        def cells(line):
            return [cell.strip() for cell in line.strip().strip("|").split("|")]

        headers = cells(header)
        if len(cells(rule)) != len(headers):
            index += 1
            continue
        index += 2
        while index < len(lines) and "|" in lines[index]:
            row = cells(lines[index])
            if len(row) == len(headers):
                yield index + 1, dict(zip(headers, row))
            index += 1


def trimmed_endpoint(value):
    value = value.strip(" \t\"“”‘’`*。，,;；")
    value = re.sub(r"^(?:the|an?)\s+", "", value, flags=re.I)
    return value.strip()


def endpoint_ok(value):
    return (
        0 < len(value) <= 96
        and len(value.split()) <= 7
        and any(char.isalpha() or char.isdigit() for char in value)
        and not PROSE_CONTEXT.search(value)
        and not re.search(r"\s{3,}|[:：!?？=]|(?:^|\s)(?:legend|figure|table|export)\b", value, re.I)
    )


def prose_records(line, proof):
    cleaned = BULLET.sub("", line.strip()).strip("* `")
    if not cleaned or cleaned.startswith(("#", "|", ">", "```")):
        return
    decl = ENTITY_DECLARATION.fullmatch(cleaned.rstrip(".。"))
    if decl:
        label = decl[1]
        attributes = {}
        block = ATTR_BLOCK.search(label)
        if block:
            attributes = {match[1].strip(): match[2].strip() for match in ATTRIBUTE.finditer(block[1])}
            label = label[:block.start()]
        keyword = re.split("[:：]", cleaned, maxsplit=1)[0].lower()
        kind = {"group": "group", "分组": "group", "category": "category",
                "分类": "category", "step": "step", "步骤": "step"}.get(keyword, "node")
        yield kind, {"label": trimmed_endpoint(label), **attributes}, proof
        return
    if ACTION_REQUEST.search(cleaned) or WORD_CLAUSE.search(cleaned):
        return
    clauses = re.split(r"[。；;]|(?<!\d)\.(?=\s|$)", cleaned)
    for clause in clauses:
        clause = clause.strip(" .。")
        if not clause:
            continue
        # Repeated explicit arrows are a chain. Repeated prose terms are ambiguous.
        arrows = re.split(r"\s*(?:->|→)\s*", clause)
        if len(arrows) > 2 and all(endpoint_ok(name.strip()) for name in arrows):
            for source, target in zip(arrows, arrows[1:]):
                yield "edge", {"source": source, "target": target, "kind": "directed"}, proof
            continue
        chinese_passive = CHINESE_PASSIVE.fullmatch(clause)
        passive = PASSIVE_PATTERN.search(clause)
        reverse = REVERSE_CLAUSE.search(clause)
        matches = list(RELATION_PATTERN.finditer(clause))
        if BAD_CLAUSE.search(clause) or clause.endswith(("?", "？")):
            if chinese_passive or passive or reverse or matches:
                yield "warning", {"code": "unverified_prose_relation", "message": clause}, proof
            continue
        if chinese_passive:
            source, target, kind = chinese_passive[2], chinese_passive[1], RELATIONS[chinese_passive[3]]
            if endpoint_ok(source) and endpoint_ok(target):
                yield "edge", {"source": source, "target": target, "kind": kind}, proof
            continue
        if passive:
            relation = passive
            kind = RELATIONS[passive[1].lower()]
            flipped = True
        elif reverse:
            relation = reverse
            term = reverse[0].strip().lower()
            if any(word in term for word in ("part of", "contained in", "belongs", "属于")):
                kind = "containment"
            elif term in {"←", "<-"}:
                kind = "directed"
            else:
                kind = "causal" if "results from" in term else "sequence"
            flipped = True
        elif len(matches) == 1:
            relation = matches[0]
            kind = RELATIONS[relation[0].lower()]
            flipped = False
        else:
            continue
        subject = clause[:relation.start()].strip().rstrip(",，").strip()
        object_name = clause[relation.end():].strip()
        source, target = map(trimmed_endpoint, (object_name, subject) if flipped else (subject, object_name))
        if not endpoint_ok(source) or not endpoint_ok(target):
            yield "warning", {"code": "ambiguous_prose_relation", "message": clause}, proof
            continue
        yield "edge", {"source": source, "target": target, "kind": kind}, proof


def document_records(document):
    if not document.readable or document.role == "starter_svg":
        return
    suffix = document.path.suffix.lower()
    if suffix in {".csv", ".tsv"}:
        for record, proof in csv_rows(document):
            if record is None:
                yield "warning", {"code": "invalid_table_row", "message": "Table row does not match the header."}, proof
            else:
                yield record_kind(record, "row"), record, proof
        return

    def structured(value, where, default=None):
        if isinstance(value, list):
            for index, item in enumerate(value):
                yield from structured(item, pointer(where, index), default)
            return
        if isinstance(value, str) and default in {"node", "step", "group", "category"}:
            yield default, {"label": value}, evidence(document, json_anchor(document, where))
            return
        if not isinstance(value, dict):
            return
        kind = record_kind(value, default)
        collections = set(value).intersection(GRAPH_COLLECTIONS)
        if kind and not collections:
            proof = evidence(document, json_anchor(document, where))
            yield kind, value, proof
            return
        for key, item in value.items():
            position = pointer(where, key)
            if key in GRAPH_COLLECTIONS and isinstance(item, (dict, list)):
                child_kind = GRAPH_COLLECTIONS[key]
                if isinstance(item, dict) and record_kind(item) is None and not set(item).intersection(FIELD_ALIASES):
                    id_key = {"node": "node_id", "group": "group_id", "edge": "edge_id",
                              "category": "category_id", "row": "node_id", "step": "node_id"}[child_kind]
                    for name, child in item.items():
                        child_pos = pointer(position, name)
                        if isinstance(child, dict):
                            yield child_kind, {id_key: name, **child}, evidence(document, json_anchor(document, child_pos))
                        elif isinstance(child, str):
                            yield child_kind, {id_key: name, "label": child}, evidence(
                                document, json_anchor(document, child_pos)
                            )
                else:
                    yield from structured(item, position, child_kind)
            elif key in GRAPH_WRAPPERS and isinstance(item, (dict, list)):
                yield from structured(item, position)
            elif (key in TEXT_FIELDS or key in {"material", "source_text"}) and isinstance(item, str):
                for line in item.splitlines():
                    yield from prose_records(line, evidence(document, json_anchor(document, position, line)))

    if suffix == ".json":
        yield from structured(document.data, "")
        return
    for page, chunk in enumerate(document.pages or [document.text], 1):
        lines = chunk.splitlines()
        page_num = page if document.pages else None
        table_indices = set()
        for line_number, record in markdown_rows(lines):
            proof = evidence(document, line_anchor(lines[line_number - 1], line_number, page=page_num))
            yield record_kind(record, "row"), record, proof
            table_indices.add(line_number)
        fenced = False
        for line_number, line in enumerate(lines, 1):
            if line.strip().startswith(("```", "~~~")):
                fenced = not fenced
                continue
            if not fenced and line_number not in table_indices:
                yield from prose_records(line, evidence(document, line_anchor(line, line_number, page=page_num)))


def declared_identifier(prefix, raw):
    raw = text_value(raw)
    return raw if KNOWN_ID.fullmatch(raw) else identifier(prefix, raw)


def normalized_name(value):
    return " ".join(unicodedata.normalize("NFKC", text_value(value)).split())


def scientific_value(record):
    value = first(record, "value")
    unit = text_value(first(record, "unit"))
    if value is None or isinstance(value, bool):
        return None, unit or None
    literal = text_value(value)
    match = QUANTITY_RE.fullmatch(literal)
    if match and match[2] and not unit:
        unit = match[2].strip()
        value = match[1]
    return value if isinstance(value, (str, int, float)) else None, unit or None


class GraphBuilder:
    def __init__(self, spec):
        self.spec = spec
        self.nodes = {item["node_id"]: item for item in spec["nodes"]}
        self.groups = {item["group_id"]: item for item in spec["groups"]}
        self.categories = {item["category_id"]: item for item in spec["categories"]}
        self.edges = {item["edge_id"]: item for item in spec["edges"]}
        self.rows = {item["node_id"]: item for item in spec["data_rows"]}

    def warn(self, code, message, proof=None, **context):
        if proof and proof.get("source_id"):
            context["source_id"] = proof["source_id"]
            context["anchor"] = proof["anchor"]
        record = issue(code, message, **context)
        if record not in self.spec["uncertainty"]:
            self.spec["uncertainty"].append(record)

    def resolve(self, collection, identifier_key, raw, prefix=None):
        name = normalized_name(raw)
        if name in collection:
            return name
        if prefix and declared_identifier(prefix, name) in collection:
            return declared_identifier(prefix, name)
        matches = [
            item[identifier_key] for item in collection.values()
            if name and name in {normalized_name(item.get("label")), normalized_name(item.get("name"))}
        ]
        return matches[0] if len(matches) == 1 else None

    def group(self, item, proof, inferred=False):
        raw_id = text_value(first(item, "group_id", "id"))
        label = text_value(first(item, "label")) or raw_id
        if not label:
            return None
        group_id = (
            declared_identifier("group", raw_id) if raw_id else self.resolve(self.groups, "group_id", label)
        ) or identifier("group", label)
        parent = first(item, "parent_id")
        group = {"group_id": group_id, "label": label, **proof}
        if inferred:
            if group_id in self.groups:
                return group_id
            group["implicit"] = True
        if parent is not None:
            group["parent_id"] = text_value(parent)
        color = first(item, "color")
        if color:
            if normalize_color(color):
                group["color"] = normalize_color(color)
            else:
                self.warn("invalid_group_color", f"Invalid group color for {label}.", proof, group_id=group_id)
        self.groups[group_id] = group
        return group_id

    def category(self, item, proof, derived=False):
        raw_id = text_value(first(item, "category_id", "id"))
        label = text_value(first(item, "label", "category")) or raw_id
        if not label:
            return None
        if raw_id:
            category_id = declared_identifier("category", raw_id)
        else:
            category_id = self.resolve(self.categories, "category_id", label) or (
                label if KNOWN_ID.fullmatch(label) else identifier("category", label)
            )
            if category_id not in self.categories:
                alias = self.resolve(self.categories, "category_id", label, "category")
                category_id = alias or category_id
        existing = self.categories.get(category_id)
        if existing and not raw_id and derived:
            label = existing["label"]
        color = first(item, "color")
        style = first(item, "linestyle")
        explicit_color = normalize_color(color)
        explicit_style = normalize_linestyle(style)
        if color and not explicit_color:
            self.warn("invalid_category_color", f"Invalid category color for {label}.", proof, category=category_id)
        if style and not explicit_style:
            self.warn("invalid_category_linestyle", f"Invalid line style for {label}.", proof, category=category_id)
        if existing and derived:
            for key, explicit in (("color", explicit_color), ("linestyle", explicit_style)):
                if explicit and existing.get(f"explicit_{key}") and existing[key] != explicit:
                    self.warn(f"conflicting_category_{key}", f"Category {label} has conflicting {key} values.",
                              proof, category=category_id)
                elif explicit:
                    existing[key] = explicit
                    existing[f"explicit_{key}"] = True
                    existing["mapping_evidence"] = proof
            return category_id
        offset = len(self.categories)
        category = {
            "category_id": category_id, "label": label,
            "color": explicit_color or (existing or {}).get("color", PALETTE[offset % len(PALETTE)]),
            "linestyle": explicit_style or (existing or {}).get("linestyle", ("solid", "dashed", "dotted")[offset // len(PALETTE) % 3]),
            "values": [], "derived": derived,
            "explicit_color": bool(explicit_color), "explicit_linestyle": bool(explicit_style),
            **proof,
        }
        values = item.get("values")
        if isinstance(values, list):
            category["declared_values"] = [text_value(value) for value in values if text_value(value)]
        self.categories[category_id] = category
        return category_id

    def node(self, item, proof, step=False, implicit=False):
        raw_id = text_value(first(item, "node_id", "id"))
        label = text_value(first(item, "label")) or raw_id
        if not label:
            self.warn("node_label_missing", "Entity record has no name or identifier.", proof)
            return None
        known = self.resolve(self.nodes, "node_id", label)
        node_id = declared_identifier("node", raw_id) if raw_id else known or identifier("node", label)
        existing = self.nodes.get(node_id)
        if implicit and existing is not None:
            return node_id
        if not raw_id and existing is not None and normalized_name(existing["label"]) != normalized_name(label):
            node_id = f"{node_id}-{hashlib.sha256(label.encode('utf-8')).hexdigest()[:8]}"
            existing = self.nodes.get(node_id)
        node = dict(existing or {}, node_id=node_id, label=label, name=label, **proof)
        node["type"] = text_value(first(item, "type")) or node.get("type", "step" if step else "entity")
        if existing and existing.get("source_id") and existing.get("anchor") and existing["anchor"] != proof.get("anchor"):
            node["evidence"] = existing.get("evidence", []) + [
                {key: existing[key] for key in ("source_id", "anchor", "evidence_status", "reasoning") if key in existing}
            ]
        raw_group = first(item, "group_id", "group")
        if raw_group:
            group_id = self.resolve(self.groups, "group_id", raw_group, "group")
            if group_id is None:
                group_id = self.group(
                    {"group_id": raw_group, "label": raw_group}, proof, inferred=True
                )
            node["group_id"] = group_id
        raw_category = first(item, "category_id", "category")
        if raw_category:
            category_id = self.resolve(self.categories, "category_id", raw_category, "category")
            if category_id is None:
                category_id = self.category({"label": raw_category}, proof, derived=True)
            node["category"] = category_id
        self.attach_value(node, item, proof)
        self.nodes[node_id] = node
        return node_id

    def attach_value(self, target, item, proof):
        value, unit = scientific_value(item)
        quantity = text_value(first(item, "quantity")) or text_value(target.get("quantity"))
        previous = {
            key: target[key] for key in ("value", "unit", "quantity") if key in target
        }
        previous_proof = target.get("quantitative_evidence")
        if quantity:
            target["quantity"] = quantity
        if value is None and unit is None:
            return
        if (
            value is not None and not unit and quantity.lower() in DIMENSIONAL
            and QUANTITY_RE.fullmatch(text_value(value))
        ):
            context = {
                key: target[key] for key in ("node_id", "edge_id") if key in target
            }
            self.warn("missing_measurement_unit", f"{quantity} value {value!s} has no source unit.", proof,
                      **context)
            measurement_proof = {**proof, "evidence_status": "unverified_or_missing",
                                 "reasoning": "The dimensional measurement is incomplete because its unit is absent."}
            target["quantitative_evidence"] = measurement_proof
            if target.get("source_id") == proof.get("source_id") and target.get("anchor") == proof.get("anchor"):
                target["evidence_status"] = "unverified_or_missing"
        else:
            target["quantitative_evidence"] = proof
        if (
            previous_proof and previous.get("value") is not None
            and previous.get("quantity") and quantity
            and normalized_name(previous["quantity"]) != normalized_name(quantity)
        ):
            target["measurements"] = [
                *target.get("measurements", []), {**previous, **previous_proof}
            ]
        if value is not None:
            target["value"] = value
        target["unit"] = unit

    def row(self, item, proof, existing_only=False):
        raw_id = text_value(first(item, "node_id", "id"))
        label = text_value(first(item, "label"))
        category = first(item, "category_id", "category")
        if not raw_id and not label and category and item.get("group"):
            label = text_value(item["group"])
            item = {key: value for key, value in item.items() if key != "group"}
        if not raw_id and not label:
            self.warn("table_row_without_entity", "A data table row does not identify an entity.", proof)
            return
        node_id = self.resolve(self.nodes, "node_id", raw_id or label, "node")
        if node_id is None and existing_only:
            self.warn("updated_table_unknown_entity", f"Updated table refers to unknown entity {raw_id or label}.",
                      proof, node_id=raw_id or label)
            return
        if node_id is None:
            node_id = self.node(item, proof)
        if node_id is None:
            return
        node = self.nodes[node_id]
        row = {"node_id": node_id, **proof}
        if category:
            category_id = self.category(
                {"category_id": item.get("category_id"),
                 "label": first(item, "category_label", "category") or category,
                 "color": item.get("color"), "linestyle": item.get("linestyle")},
                proof, derived=True,
            )
            row["category"] = category_id
            node["category"] = category_id
            node["mapping_evidence"] = proof
        self.attach_value(row, item, proof)
        self.attach_value(node, item, proof)
        old = self.rows.get(node_id)
        if old and not existing_only:
            conflicts = [
                key for key in ("value", "unit", "category")
                if key in old and key in row and old[key] != row[key]
            ]
            if conflicts:
                self.warn("conflicting_table_row", f"Data for {node_id} disagrees on {', '.join(conflicts)}.",
                          proof, node_id=node_id)
                row["evidence_status"] = "unverified_or_missing"
                row["evidence"] = [
                    {key: old[key] for key in ("source_id", "anchor", "evidence_status", "reasoning") if key in old}
                ]
                for key in conflicts:
                    node.pop(key, None)
                    row.pop(key, None)
        self.rows[node_id] = row

    def edge(self, item, proof):
        raw_id = text_value(first(item, "edge_id", "id"))
        identified = self.edges.get(declared_identifier("edge", raw_id)) if raw_id else None
        source = text_value(first(item, "source")) or (identified or {}).get("source")
        target = text_value(first(item, "target")) or (identified or {}).get("target")
        if not source or not target:
            self.warn("edge_endpoint_missing", "Relationship lacks a source or target.", proof)
            return None
        raw_kind = text_value(first(item, "kind", "type")).lower() or (identified or {}).get("kind", "")
        kind = RELATIONS.get(raw_kind, "directed" if not raw_kind else "uncertain")
        if raw_kind and raw_kind not in RELATIONS:
            self.warn("unknown_relation", f"Unrecognized relationship type {raw_kind}.", proof)
            proof = {**proof, "evidence_status": "unverified_or_missing"}
        directed = item.get("directed")
        if isinstance(directed, str) and directed.lower().strip() in {"false", "true", "no", "yes"}:
            directed = directed.lower().strip() in {"true", "yes"}
        if kind in {"uncertain", "parallel"}:
            directed = False
        elif directed is False:
            self.warn("relation_direction_unspecified", f"{kind} has no agreed direction.", proof)
            kind = "uncertain"
            proof = {**proof, "evidence_status": "unverified_or_missing"}
        else:
            directed = True
        first_id = self.resolve(self.nodes, "node_id", source, "node")
        last_id = self.resolve(self.nodes, "node_id", target, "node")
        if first_id is None:
            first_id = self.node({"label": source}, proof, implicit=True)
        if last_id is None:
            last_id = self.node({"label": target}, proof, implicit=True)
        if not first_id or not last_id:
            return None
        existing = next((edge for edge in self.edges.values() if (
            edge["source"] == first_id and edge["target"] == last_id and edge["kind"] == kind
        )), None)
        if existing and not raw_id:
            if existing.get("anchor") != proof.get("anchor"):
                existing.setdefault("evidence", []).append(proof)
            self.attach_edge_mapping(existing, item, proof)
            return existing["edge_id"]
        edge_id = declared_identifier("edge", raw_id) if raw_id else identifier("edge", f"{first_id}-{kind}-{last_id}")
        current = self.edges.get(edge_id)
        if current and (current["source"], current["target"], current["kind"]) == (first_id, last_id, kind):
            if current.get("anchor") != proof.get("anchor"):
                current.setdefault("evidence", []).append(proof)
            self.attach_edge_mapping(current, item, proof)
            return edge_id
        if current and (current["source"], current["target"], current["kind"]) != (first_id, last_id, kind):
            self.warn("duplicate_relationship_id", f"Relationship ID {edge_id} names different records.", proof,
                      edge_id=edge_id)
            edge_id = identifier("edge", f"{edge_id}-{first_id}-{kind}-{last_id}")
        edge = {
            "edge_id": edge_id, "source": first_id, "target": last_id, "kind": kind,
            "directed": directed, **proof,
        }
        label = text_value(item.get("label"))
        if label:
            edge["label"] = label
        self.attach_edge_mapping(edge, item, proof)
        self.edges[edge_id] = edge
        return edge_id

    def attach_edge_mapping(self, edge, item, proof, replace=False):
        raw_category = first(item, "category_id", "category")
        if raw_category:
            category_id = self.category(
                {"category_id": item.get("category_id"),
                 "label": first(item, "category_label", "category") or raw_category,
                 "color": item.get("color"), "linestyle": item.get("linestyle")},
                proof, derived=True,
            )
            if edge.get("category") and edge["category"] != category_id and not replace:
                self.warn("conflicting_edge_category", f"Relationship {edge['edge_id']} has conflicting category assignments.",
                          proof, edge_id=edge["edge_id"])
                edge["evidence_status"] = "unverified_or_missing"
            else:
                edge["category"] = category_id
                edge["mapping_evidence"] = proof
        self.attach_value(edge, item, proof)

    def finish(self):
        for group in self.groups.values():
            if group.get("parent_id"):
                parent = self.resolve(self.groups, "group_id", group["parent_id"], "group")
                if parent:
                    group["parent_id"] = parent
                else:
                    self.warn("unknown_parent_group", f"Unknown parent group {group['parent_id']}.", group,
                              group_id=group["group_id"])
                    group.pop("parent_id")
        by_pair = {}
        for edge in self.edges.values():
            if edge["kind"] in {"activation", "inhibition"}:
                by_pair.setdefault((edge["source"], edge["target"]), []).append(edge)
        for (source, target), edges in by_pair.items():
            if {edge["kind"] for edge in edges} != {"activation", "inhibition"}:
                continue
            old = edges[0]
            conflict = {
                "edge_id": old["edge_id"], "source": source, "target": target, "kind": "uncertain",
                "directed": False, "source_id": old["source_id"], "anchor": old["anchor"],
                "evidence_status": "unverified_or_missing",
                "reasoning": "Read sources make opposite claims about activation and inhibition.",
                "evidence": [
                    {"kind": edge["kind"], **{
                        key: edge[key] for key in ("source_id", "anchor", "evidence_status", "reasoning") if key in edge
                    }}
                    for edge in edges
                ],
            }
            for edge in edges[1:]:
                del self.edges[edge["edge_id"]]
            self.edges[old["edge_id"]] = conflict
            self.warn("conflicting_relationship", f"Activation and inhibition both describe {source} → {target}.",
                      old, edge_id=old["edge_id"], source=source, target=target)
        for collection, data in (
            ("nodes", self.nodes), ("edges", self.edges), ("groups", self.groups),
            ("categories", self.categories), ("data_rows", self.rows),
        ):
            self.spec[collection] = list(data.values())
        normalize_categories(self.spec)
        return self.spec


def normalize_categories(spec):
    """Set visible legend entries by the current node and table assignments."""
    definitions = spec.get("categories", [])
    row_by_node = {row["node_id"]: row for row in spec.get("data_rows", [])}
    values_by_category = {}
    for item in [*spec.get("nodes", []), *spec.get("edges", [])]:
        category_id = item.get("category")
        if not category_id:
            continue
        values = values_by_category.setdefault(category_id, [])
        row = row_by_node.get(item.get("node_id"), {})
        selected = row if row.get("category") == category_id and "value" in row else item
        value = text_value(selected.get("value"))
        unit = text_value(selected.get("unit"))
        literal = " ".join(part for part in (value, unit) if part)
        if value and literal not in values:
            values.append(literal)
    spec["categories"] = [
        {**category, "values": values_by_category[category["category_id"]]}
        for category in definitions if category["category_id"] in values_by_category
    ]
    return spec


def declared_evidence(record, proof):
    if not proof:
        return unknown_evidence("The record could not be located in a readable source.")
    state = record.get("evidence_status")
    if state == "unverified_or_missing":
        return {**proof, "evidence_status": state,
                "reasoning": text_value(record.get("reasoning")) or "Source reports that the claim is unverified."}
    if state == "inference":
        return {**proof, "evidence_status": state,
                "reasoning": text_value(record.get("reasoning")) or "The source explicitly classifies this claim as inferred."}
    return proof


def measurement_matches(value, quote, unit=False):
    literal = normalized_name(value)
    if not literal:
        return False
    if unit:
        return bool(re.search(r"(?<![A-Za-zμ])" + re.escape(literal) + r"(?![A-Za-zμ/])", normalized_name(quote)))
    return bool(re.search(r"(?<![\d.+−-])" + re.escape(literal) + r"(?!\d|\.\d|[eE][+-]?\d)", normalized_name(quote)))


CURATED_COLLECTIONS = {
    **GRAPH_COLLECTIONS, "blocks": "node", "modules": "node", "arrows": "edge",
    "clusters": "group", "annotations": "node", "callouts": "node",
}
STATUS_ALIASES = {
    "verified": "observed_fact", "observed": "observed_fact", "fact": "observed_fact",
    "inferred": "inference", "derived": "inference",
    "missing": "unverified_or_missing", "unverified": "unverified_or_missing",
}


def curated_proof(item, edge=False):
    proof = {}
    if "source_id" in item:
        proof["source_id"] = item["source_id"]
    elif not edge and "source" in item:
        proof["source_id"] = item["source"]
    if "anchor" in item or "locator" in item:
        raw = item.get("anchor", item)
        anchor = raw
        if isinstance(raw, dict):
            anchor = dict(raw) if "anchor" in item else {"locator": raw["locator"]}
            anchor["quote"] = raw.get("quote", raw.get("excerpt"))
        proof["anchor"] = anchor
    if "reasoning" in item:
        proof["reasoning"] = item["reasoning"]
    for key in ("evidence_status", "status"):
        if key in item:
            state = text_value(item[key]).casefold()
            state = STATUS_ALIASES.get(state, state)
            if state not in EVIDENCE_STATES or state != proof.setdefault("evidence_status", state):
                raise ValueError("Invalid or conflicting curated evidence status")
    return proof


def curated_record(record, collection, kind, references):
    item = dict(record)
    if collection in ("annotations", "callouts"):
        item.setdefault("type", "annotation")
        item.setdefault("label", first(item, "text", "name"))
    # Edge source is the upstream node unless a separate endpoint is supplied.
    edge = kind == "edge"
    if edge and "source_id" not in item and "source" in item and first(item, "from", "from_id"):
        item["source_id"] = item.pop("source")
    proof = curated_proof(item, edge)
    item.pop("status", None)  # Reserved for categories in raw tables.
    ref = item.get("evidence_id")
    if ref is not None:
        if not isinstance(ref, str) or ref not in references:
            raise ValueError("Unknown curated evidence_id")
        nested = references[ref]
    else:
        nested = item.get("evidence", {})
    if not isinstance(nested, dict):
        raise ValueError("Expected a single curated evidence object")
    for key, value in curated_proof(nested).items():
        if value != proof.setdefault(key, value):
            raise ValueError(f"Conflicting curated {key}")
    return {**item, **proof}


def curated_records(curated, documents, builder):
    if curated is None:
        return
    if not isinstance(curated, dict):
        raise ValueError("Curated extraction must be a JSON object.")
    by_id = {document.source_id: document for document in documents}
    references = {}
    entries = curated.get("evidence", [])
    if not isinstance(entries, list):
        raise ValueError("Curated evidence must be a list")
    for entry in entries:
        ref = first(entry, "evidence_id", "id") if isinstance(entry, dict) else None
        if not isinstance(ref, str) or not ref or ref in references:
            raise ValueError("Missing or duplicate curated evidence identifier")
        references[ref] = entry
    for collection, kind in CURATED_COLLECTIONS.items():
        records = curated.get(collection, [])
        if not isinstance(records, list):
            raise ValueError(f"Curated {collection} must be a list.")
        for record in records:
            if not isinstance(record, dict):
                raise ValueError(f"Curated {collection} records must be objects.")
            record = curated_record(record, collection, kind, references)
            source_id = record.get("source_id")
            document = by_id.get(source_id) if isinstance(source_id, str) else None
            if isinstance(source_id, str) and source_id.startswith("sha256:"):
                matches = [doc for doc in documents if "sha256:" + doc.sha256 == source_id]
                document = matches[0] if len(matches) == 1 else None
            if source_id is None and record.get("source_path") and curated.get("mode") != "replace":
                requested = str(record["source_path"])
                matched = [
                    item for item in documents
                    if requested in {item.path.name, str(item.path)}
                ]
                document = matched[0] if len(matched) == 1 else None
            anchor = record.get("anchor")
            if not document or not anchor_matches(document, anchor):
                builder.warn("curated_anchor_unverified", "Curated record has no exact anchor in the inspected input.",
                             element_id=first(record, "node_id", "edge_id", "group_id", "category_id", "label"))
                continue
            if record.get("evidence_status", "observed_fact") not in EVIDENCE_STATES:
                raise ValueError("Invalid curated evidence status")
            if record.get("evidence_status") == "inference" and not text_value(record.get("reasoning")):
                raise ValueError("Curated inference requires reasoning")
            proof = declared_evidence(record, evidence(document, anchor))
            normalized = normalize_fields(record)
            for field in ("value", "unit"):
                raw = normalized.get(field)
                if raw is not None and (isinstance(raw, bool) or not isinstance(raw, (str, int, float))):
                    raise ValueError(f"Invalid curated {field}")
            literal = text_value(normalized.get("value"))
            if literal and not measurement_matches(literal, anchor["quote"]):
                builder.warn("curated_value_unverified", "Curated value is absent from its exact source anchor.", proof,
                             element_id=first(record, "node_id", "edge_id", "label"))
                normalized.pop("value", None)
                normalized.pop("unit", None)
                proof["evidence_status"] = "unverified_or_missing"
            explicit_unit = text_value(normalized.get("unit"))
            if explicit_unit and not measurement_matches(explicit_unit, anchor["quote"], unit=True):
                builder.warn("curated_unit_unverified", "Curated unit is absent from its exact source anchor.", proof,
                             element_id=first(record, "node_id", "edge_id", "label"))
                normalized.pop("unit", None)
                proof["evidence_status"] = "unverified_or_missing"
            yield kind, normalized, proof


def extract(case, documents, uncertainty, curated=None):
    title = text_value(first(case, "title", "diagram_title", "figure_title"))
    if not title:
        workorder = next((document for document in documents if document.role == "workorder"), None)
        if workorder:
            title = next((
                line.strip().lstrip("#").strip()
                for line in workorder.text.splitlines() if line.lstrip().startswith("# ")
            ), "")
    spec = {
        "case_id": text_value(case.get("case_id")),
        "title": title or "Scientific schematic",
        "nodes": [], "edges": [], "groups": [], "categories": [], "data_rows": [],
        "sources": source_records(documents), "uncertainty": list(uncertainty),
        "change_records": [],
    }
    builder = GraphBuilder(spec)
    streams = {}
    mode = curated.get("mode", "merge") if isinstance(curated, dict) else "merge"
    if mode not in {"merge", "replace"}:
        raise ValueError("Expected curated mode merge or replace")
    for document in documents if mode == "merge" else ():
        for kind, record, proof in document_records(document):
            streams.setdefault(kind, []).append((normalize_fields(record), declared_evidence(record, proof)))
    for kind, record, proof in curated_records(curated, documents, builder):
        streams.setdefault(kind, []).append((record, proof))
    for record, proof in streams.get("warning", []):
        builder.warn(record["code"], record["message"], proof)
    for record, proof in streams.get("group", []):
        builder.group(record, proof)
    for record, proof in streams.get("category", []):
        builder.category(record, proof)
    for kind in ("node", "step"):
        for record, proof in streams.get(kind, []):
            builder.node(record, proof, step=kind == "step")
    for record, proof in streams.get("row", []):
        builder.row(record, proof)
    for record, proof in streams.get("edge", []):
        builder.edge(record, proof)
    spec = builder.finish()
    if not spec["nodes"]:
        builder.warn("no_extracted_entities", "No entities were extracted from source. Review the actual materials.")
    if any(
        record.get("evidence_status") == "unverified_or_missing"
        for key in ("nodes", "edges", "data_rows")
        for record in spec.get(key, [])
    ) and not any(item.get("code") == "unverified_graph_evidence" for item in spec["uncertainty"]):
        builder.warn("unverified_graph_evidence", "Some graph records have unresolved or incomplete source evidence.")
    return spec


def apply_changed_mapping(builder, item, old, proof):
    """Apply an explicit style revision only when the table record changes."""
    raw_category = first(item, "category_id", "category")
    raw_color = first(item, "color")
    raw_linestyle = first(item, "linestyle")
    if not raw_category and (raw_color or raw_linestyle) and old.get("category"):
        raw_category = item["category_id"] = old["category"]
    category_id = builder.resolve(builder.categories, "category_id", raw_category, "category")
    category = builder.categories.get(category_id, {})
    color = normalize_color(raw_color)
    linestyle = normalize_linestyle(raw_linestyle)
    value, unit = scientific_value(item)
    quantity = text_value(first(item, "quantity"))
    mapping_changed = (
        bool(color and color != category.get("color"))
        or bool(linestyle and linestyle != category.get("linestyle"))
        or bool((raw_color and not color) or (raw_linestyle and not linestyle))
    )
    if (
        (not raw_category or category_id == old.get("category"))
        and ((value is None and unit is None) or (value, unit) == (old.get("value"), old.get("unit")))
        and (not quantity or quantity == old.get("quantity"))
        and not mapping_changed
    ):
        return False
    if mapping_changed and category:
        for field_name, new_value in (("color", color), ("linestyle", linestyle)):
            if new_value and category.get(field_name) != new_value:
                category[field_name] = new_value
                category[f"explicit_{field_name}"] = True
                category["mapping_evidence"] = proof
    return True


def table_edge(builder, item, proof):
    raw_id = first(item, "edge_id", "id")
    edge_id = declared_identifier("edge", raw_id) if raw_id else None
    source = first(item, "source")
    target = first(item, "target")
    source_id = builder.resolve(builder.nodes, "node_id", source, "node")
    target_id = builder.resolve(builder.nodes, "node_id", target, "node")
    raw_kind = text_value(first(item, "kind", "type")).lower()
    kind = RELATIONS.get(raw_kind)
    if edge_id is None and source_id and target_id:
        candidates = [
            edge for edge in builder.edges.values() if edge["source"] == source_id
            and edge["target"] == target_id and (not raw_kind or edge["kind"] == kind)
        ]
        if len(candidates) == 1:
            edge_id = candidates[0]["edge_id"]
    edge = builder.edges.get(edge_id)
    if edge is None:
        builder.warn("updated_table_unknown_edge", "Updated table does not identify one existing relationship.",
                     proof, edge_id=edge_id)
    elif (
        (source and source_id != edge["source"]) or (target and target_id != edge["target"])
        or (raw_kind and kind != edge["kind"])
    ):
        builder.warn("updated_table_edge_semantic_change", "Relationship endpoints and kind require an explicit edge edit.",
                     proof, edge_id=edge_id)
        return None
    return edge


def update_from_table(spec, document):
    """Apply an updated table as a patch to known entities or relationships."""
    if not isinstance(document, Document):
        document = read_document(document, "updated_table")
    output = copy.deepcopy(spec)
    if not any(source["source_id"] == document.source_id for source in output["sources"]):
        output["sources"].extend(source_records([document]))
    output["uncertainty"].extend(
        warning for warning in document.issues if warning not in output["uncertainty"]
    )
    builder = GraphBuilder(output)
    changed_nodes = set()
    seen_nodes = set()
    seen_edges = set()
    usable_rows = 0
    for kind, record, proof in document_records(document):
        if kind == "warning":
            builder.warn(record["code"], record["message"], proof)
            continue
        if kind not in {"row", "node", "edge"}:
            continue
        item = normalize_fields(record)
        if kind == "edge":
            edge = table_edge(builder, item, proof)
            if edge is None:
                continue
            edge_id = edge["edge_id"]
            if edge_id in seen_edges:
                builder.warn("duplicate_updated_table_row", f"Updated table repeats edge {edge_id}.",
                             proof, edge_id=edge_id)
                continue
            seen_edges.add(edge_id)
            usable_rows += 1
            if apply_changed_mapping(builder, item, edge, proof):
                builder.attach_edge_mapping(edge, item, proof, replace=True)
            continue
        raw_name = first(item, "node_id", "id", "label")
        if raw_name is None and first(item, "category_id", "category"):
            raw_name = item.get("group")
        node_id = builder.resolve(builder.nodes, "node_id", raw_name, "node")
        if node_id is None:
            builder.row(item, proof, existing_only=True)
            continue
        if node_id in seen_nodes:
            builder.warn("duplicate_updated_table_row", f"Updated table repeats entity {node_id}.",
                         proof, node_id=node_id)
            continue
        seen_nodes.add(node_id)
        usable_rows += 1
        old = builder.rows.get(node_id, builder.nodes[node_id])
        if not apply_changed_mapping(builder, item, old, proof):
            continue
        changed_nodes.add(node_id)
        builder.row(item, proof, existing_only=True)
        new_row = builder.rows.get(node_id, {})
        for field_name in ("value", "unit", "quantity", "category"):
            if field_name not in new_row and field_name in old:
                new_row[field_name] = old[field_name]
        if "quantitative_evidence" not in new_row and "quantitative_evidence" in old:
            new_row["quantitative_evidence"] = old["quantitative_evidence"]
    if not usable_rows:
        builder.warn("no_updated_table_rows", "Updated data table has no recognizable rows for existing graph elements.")
    if changed_nodes:
        output["uncertainty"] = [
            warning for warning in output["uncertainty"]
            if not (
                warning.get("node_id") in changed_nodes
                and warning.get("code") in {"missing_measurement_unit", "conflicting_table_row"}
                and warning.get("source_id") != document.source_id
                and (warning.get("code") != "missing_measurement_unit"
                     or bool(builder.rows[warning["node_id"]].get("unit")))
            )
        ]
    return builder.finish()
