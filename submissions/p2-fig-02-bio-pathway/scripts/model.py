"""Read local sources, ground named pathway elements and bind data rows."""

from copy import deepcopy
import csv
from hashlib import sha256
import io
import json
import math
from pathlib import Path
import re
import tempfile
import subprocess
import shutil
import unicodedata
from xml.etree import ElementTree as ET


FACT = "observed_fact"
INFERENCE = "inference"
UNKNOWN = "unverified_or_missing"
STATES = {FACT, INFERENCE, UNKNOWN}
LABELS = {
    "extracellular": "Extracellular space",
    "plasma_membrane": "Plasma membrane",
    "cytoplasm": "Cytoplasm",
    "mitochondria": "Mitochondria",
    "endoplasmic_reticulum": "Endoplasmic reticulum",
    "nucleus": "Nucleus",
    "unspecified": "Compartment unresolved",
}
COMPARTMENT_ALIASES = {
    "extracellular_space": "extracellular", "outside": "extracellular", "胞外": "extracellular",
    "membrane": "plasma_membrane", "cell_membrane": "plasma_membrane", "质膜": "plasma_membrane",
    "细胞膜": "plasma_membrane", "cytosol": "cytoplasm", "intracellular": "cytoplasm", "胞质": "cytoplasm",
    "细胞质": "cytoplasm", "mitochondrion": "mitochondria", "线粒体": "mitochondria",
    "er": "endoplasmic_reticulum", "内质网": "endoplasmic_reticulum",
    "nuclear": "nucleus", "核内": "nucleus", "细胞核": "nucleus",
}
KINDS = {
    "gene": "gene", "基因": "gene", "protein": "protein", "蛋白": "protein", "蛋白质": "protein",
    "receptor": "protein", "受体": "protein", "complex": "complex", "protein_complex": "complex",
    "transmembrane_receptor": "protein", "跨膜受体": "protein",
    "复合物": "complex", "蛋白复合物": "complex", "metabolite": "metabolite", "代谢物": "metabolite",
    "small_molecule": "small_molecule", "小分子": "small_molecule", "cell_type": "cell_type",
    "细胞类型": "cell_type", "placeholder": "placeholder", "unresolved": "placeholder",
}
RELATIONS = {
    "activation": ("activation", None), "activate": ("activation", None), "activates": ("activation", None),
    "promotes": ("activation", None), "促进": ("activation", None), "激活": ("activation", None),
    "positive_regulation": ("activation", None), "upregulates": ("activation", None),
    "->": ("activation", None), "→": ("activation", None),
    "inhibition": ("inhibition", None), "inhibit": ("inhibition", None), "inhibits": ("inhibition", None),
    "blocks": ("inhibition", None), "--|": ("inhibition", None), "-|": ("inhibition", None),
    "⊣": ("inhibition", None), "抑制": ("inhibition", None), "阻断": ("inhibition", None),
    "negative_regulation": ("inhibition", None), "downregulates": ("inhibition", None),
    "modification": ("modification", None), "modifies": ("modification", None), "修饰": ("modification", None),
    "phosphorylation": ("modification", "+P"), "phosphorylates": ("modification", "+P"),
    "磷酸化": ("modification", "+P"), "+p": ("modification", "+P"),
    "ubiquitination": ("modification", "Ub"), "ubiquitinates": ("modification", "Ub"),
    "泛素化": ("modification", "Ub"), "ub": ("modification", "Ub"),
    "acetylation": ("modification", "Ac"), "acetylates": ("modification", "Ac"),
    "乙酰化": ("modification", "Ac"), "ac": ("modification", "Ac"),
    "binding": ("binding", None), "binds": ("binding", None), "binds_to": ("binding", None),
    "complex_formation": ("binding", None), "结合": ("binding", None), "招募": ("binding", None),
    "recruits": ("binding", None), "forms_a_complex_with": ("binding", None),
    "o--o": ("binding", None), "↔": ("binding", None),
    "transport": ("transport", None), "transports": ("transport", None), "translocation": ("transport", None),
    "translocates_to": ("transport", None), "translocates_into": ("transport", None),
    "translocates": ("transport", None), "转运": ("transport", None), "易位": ("transport", None),
    "is_translocated_to": ("transport", None),
    "转位": ("transport", None),
    "uncertain": ("uncertain", None), "unknown": ("uncertain", None),
    "associated_with": ("uncertain", None), "association": ("uncertain", None),
    "linked_to": ("uncertain", None), "相关": ("uncertain", None), "待核验": ("uncertain", None),
    "--?": ("uncertain", None), "···": ("uncertain", None), "?": ("uncertain", None),
}
MODIFICATIONS = {"+p": "+P", "p": "+P", "phosphorylation": "+P", "ub": "Ub",
                 "ubiquitination": "Ub", "ac": "Ac", "acetylation": "Ac"}
TEXT_EXTENSIONS = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".xml", ".jats",
                   ".svg", ".drawio", ".html", ".htm"}
BINARY_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".docx", ".xlsx"}
ASSET_EXTENSIONS = {".svg", ".drawio"}
DISCOVERABLE = TEXT_EXTENSIONS | BINARY_EXTENSIONS
MANIFEST_KEYS = ("materials", "input_files", "documents", "files", "artifacts", "source_files",
                 "sources", "datasets", "material", "inputs", "source_material", "attachments",
                 "pdf_path", "expression_csv", "input_artifacts")
FILE_KEYS = ("path", "file", "filename", "local_path", "file_path", "relative_path")
GRAPH_KEYS = ("diagram", "pathway", "mechanism", "spec", "input", "material", "main_result",
              "diagram_spec", "pathway_spec", "mechanism_spec", "workorder", "input_spec")
ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]*\Z")
TEXT_LIMIT = 24 * 1024 * 1024
BOOLEAN_TRUE = {"true", "yes", "1", "是"}
SPECIES = {
    "human": "Homo sapiens", "homo_sapiens": "Homo sapiens", "人": "Homo sapiens",
    "mouse": "Mus musculus", "mus_musculus": "Mus musculus", "小鼠": "Mus musculus",
    "rat": "Rattus norvegicus", "rattus_norvegicus": "Rattus norvegicus",
}


def issue(code, message, **context):
    return {"code": code, "message": message, "evidence_status": UNKNOWN, **context}


def text(value):
    return value.strip() if isinstance(value, str) else ""


def first(record, *keys):
    for key in keys:
        if key in record and record[key] is not None and record[key] != "":
            return record[key]
    return None


def normalized(value):
    return re.sub(r"[\s-]+", "_", unicodedata.normalize("NFKC", text(value)).casefold())


def normalized_relation(value):
    raw = unicodedata.normalize("NFKC", text(value)).casefold()
    return raw if raw in RELATIONS else normalized(raw)


def slug(value):
    return re.sub(r"[^a-z0-9]+", "-", text(value).casefold()).strip("-")[:45]


def identity(prefix, explicit, fallback):
    if isinstance(explicit, str) and ID_PATTERN.fullmatch(explicit):
        return explicit
    stem = slug(explicit or fallback)
    return f"{prefix}-{stem or sha256(str(fallback).encode()).hexdigest()[:12]}"


def json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def json_constant(value):
    raise ValueError(f"invalid JSON number {value}")


def finite_float(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"invalid JSON number {value}")
    return number


def decode_json(raw):
    result = json.loads(raw, object_pairs_hook=json_object, parse_constant=json_constant, parse_float=finite_float)
    pending = [result]
    while pending:
        item = pending.pop()
        if isinstance(item, str) and not valid_characters(item):
            raise ValueError("unsupported control, replacement or private-use character")
        if isinstance(item, list):
            pending.extend(item)
        elif isinstance(item, dict):
            pending.extend(item)
            pending.extend(item.values())
    return result


def read_json(path):
    return decode_json(Path(path).read_text(encoding="utf-8-sig"))


def valid_characters(value):
    return all(
        char in "\t\n\r" or ord(char) >= 32 and char != "\ufffd" and not (
            0xD800 <= ord(char) <= 0xDFFF or unicodedata.category(char) == "Co")
        for char in value
    )


def fingerprint(path):
    digest = sha256()
    size = 0
    with Path(path).open("rb") as stream:
        while block := stream.read(1 << 20):
            digest.update(block)
            size += len(block)
    return {"bytes": size, "sha256": digest.hexdigest()}


def manifest_entries(value, declared_id=None):
    if isinstance(value, str):
        if Path(value).suffix.casefold() in DISCOVERABLE and not re.match(r"\w+://", value):
            yield {"path": value, **({"source_id": declared_id} if declared_id else {})}
    elif isinstance(value, list):
        for part in value:
            yield from manifest_entries(part)
    elif isinstance(value, dict):
        path = first(value, *FILE_KEYS)
        if isinstance(path, str) and Path(path).suffix.casefold() in DISCOVERABLE:
            yield dict(value, path=path, source_id=value.get("source_id") or declared_id)
        elif not any(key in value for key in ("entities", "edges", "relationships")):
            for key, part in value.items():
                yield from manifest_entries(part, key if isinstance(part, dict) else None)


def _source(path, role, metadata=None):
    metadata = metadata or {}
    info = fingerprint(path)
    source_id = identity("source", metadata.get("source_id"),
                         f"{Path(path).stem}-{info['sha256'][:12]}")
    suffix = Path(path).suffix.casefold()
    source = {
        "source_id": source_id, "path": str(path), "name": Path(path).name,
        "role": text(metadata.get("role")) or role, "format": suffix.removeprefix("."),
        **info, "version": text(metadata.get("version")) or f"sha256:{info['sha256'][:12]}",
    }
    if suffix == ".svg":
        source["role"] = "starter_svg"
    for field in ("publication_type", "citation", "doi", "url", "species", "accession", "title"):
        if text(metadata.get(field)):
            source[field] = text(metadata[field])
    return source


def _document(source):
    path = Path(source["path"])
    suffix = path.suffix.casefold()
    entry = {"source": source, "read_mode": "fingerprint_only"}
    if suffix == ".pdf":
        try:
            with path.open("rb") as stream:
                entry["pdf_signature"] = bool(re.search(rb"%PDF-[0-9]+\.[0-9]+", stream.read(1024)))
        except OSError as exc:
            entry["problem"] = str(exc)
        tool = shutil.which("pdftotext")
        entry["extraction"] = "unavailable"
        if tool and entry.get("pdf_signature"):
            try:
                raw = subprocess.run([tool, "-layout", "-enc", "UTF-8", str(path), "-"],
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True,
                                     timeout=45).stdout.decode("utf-8")
                pages = raw.removesuffix("\f").split("\f")
                if len(raw) > TEXT_LIMIT or not valid_characters("".join(pages)):
                    raise ValueError("PDF text exceeds limit or contains invalid characters")
                entry.update(pages=pages, text="\n".join(line for page in pages for line in page.splitlines()),
                             read_mode="pdf_layout", extraction="passed" if raw.strip() else "empty")
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                entry.update(extraction="failed", extraction_error=str(exc))
        return entry
    if suffix not in TEXT_EXTENSIONS:
        return entry
    if source["bytes"] > TEXT_LIMIT:
        entry["problem"] = f"Text file exceeds the deterministic parser limit of {TEXT_LIMIT} bytes."
        return entry
    try:
        binary = path.read_bytes()
        if len(binary) != source["bytes"] or sha256(binary).hexdigest() != source["sha256"]:
            raise ValueError("source bytes changed since fingerprinting")
        raw = binary.decode("utf-8-sig")
        if not valid_characters(raw):
            raise ValueError("unsupported control, replacement or private-use character")
        if suffix == ".json":
            entry["json"] = decode_json(raw)
            entry["read_mode"] = "structured"
        else:
            entry["read_mode"] = "text"
        entry["text"] = raw
    except (OSError, UnicodeError, ValueError) as exc:
        entry["problem"] = str(exc)
    return entry


def _material_role(path):
    suffix = Path(path).suffix.casefold()
    if suffix == ".svg":
        return "starter_svg"
    if suffix in ASSET_EXTENSIONS:
        return "editable_source"
    if suffix in (".csv", ".tsv"):
        return "data"
    return "material"


def inspect_case(case_path, task_path=None, material_paths=(), csv_paths=(), model_path=None, excluded_paths=()):
    """Discover real inputs, with declared paths confined to the case directory."""
    case_path = Path(case_path).resolve()
    case_source = _source(case_path, "case")
    case_entry = _document(case_source)
    case = case_entry.get("json")
    if case_entry.get("problem"):
        raise ValueError(f"case.json: {case_entry['problem']}")
    if not isinstance(case, dict) or not text(case.get("case_id")):
        raise ValueError("case.json must contain a nonempty string case_id")
    work_root = case_path.parent
    documents = {case_path: case_entry}
    used_ids = {case_source["source_id"]: case_path}
    uncertainty = []

    def add(path, role, metadata=None):
        path = Path(path).resolve()
        if path in documents:
            return
        try:
            source = _source(path, role, metadata)
        except OSError as exc:
            uncertainty.append(issue("source_unavailable", str(exc), path=str(path)))
            return
        source_id = source["source_id"]
        if source_id in used_ids:
            requested_id = source_id
            source_id = f"{source_id}-{source['sha256'][:12]}"
            if source_id in used_ids:
                source_id += "-" + sha256(str(path).encode()).hexdigest()[:8]
            source["source_id"] = source_id
            if metadata and metadata.get("source_id"):
                uncertainty.append(issue("duplicate_source_id", "The declared source ID names multiple files.",
                                         source_id=requested_id, path=str(path), resolved_id=source_id))
        used_ids[source_id] = path
        documents[path] = _document(source)
        if "problem" in documents[path]:
            uncertainty.append(issue("source_read_unavailable", documents[path]["problem"],
                                     source_id=source_id, path=str(path)))

    task = Path(task_path) if task_path else work_root / "task.md"
    if task_path or task.is_file():
        add(task, "task")
    for group in MANIFEST_KEYS:
        for entry in manifest_entries(case.get(group)):
            candidate = (work_root / entry["path"]).resolve()
            if not candidate.is_relative_to(work_root):
                uncertainty.append(issue("source_outside_input", "The manifest path escapes the input directory.",
                                         path=entry["path"]))
                continue
            add(candidate, _material_role(candidate), entry)
    if model_path:
        candidate = Path(model_path).resolve()
        if candidate in documents:
            documents[candidate]["curated"] = True
        else:
            add(candidate, "curated_model")
            if candidate in documents:
                documents[candidate]["curated"] = True
    for path in material_paths:
        add(path, _material_role(path))
    selected_csv = {Path(path).resolve() for path in csv_paths}
    for path in sorted(selected_csv):
        add(path, "data")
    excluded = [Path(path).resolve() for path in excluded_paths]
    shared_roots = {Path("/tmp").resolve(), Path(tempfile.gettempdir()).resolve(), Path("/")}
    candidates = [] if work_root in shared_roots else work_root.rglob("*")
    for path in sorted(candidates):
        if (path.suffix.casefold() not in DISCOVERABLE or path.is_symlink() or not path.is_file()
                or any(part.startswith(".") for part in path.relative_to(work_root).parts)
                or any(path.is_relative_to(folder) for folder in excluded)):
            continue
        add(path, _material_role(path))

    docs = list(documents.values())
    return {
        "case_id": case["case_id"], "case": case, "output_contract": case.get("output_contract", {}),
        "sources": [d["source"] for d in docs], "documents": docs, "uncertainty": uncertainty,
        "editable_assets": [d["source"] for d in docs
                            if Path(d["source"]["path"]).suffix.casefold() in ASSET_EXTENSIONS],
        "selected_csv": [str(path) for path in sorted(selected_csv)],
    }


def locate(inspection, query):
    needle = _alias_key(query)
    if not needle:
        raise ValueError("Query cannot be blank")
    for doc in inspection["documents"]:
        line = 0
        for page, content in enumerate(doc.get("pages", [doc.get("text", "")]), 1):
            for local, snippet in enumerate(content.splitlines(), 1):
                line += 1
                if needle in _alias_key(snippet):
                    yield {"source_id": doc["source"]["source_id"], "page": page, "line": line,
                           "page_line": local, "locator": f"line:{line}", "quote": snippet.strip()}


def pointer(parent, key):
    return f"{parent}/{str(key).replace('~', '~0').replace('/', '~1')}"


def _pointer_value(value, locator):
    if locator.startswith("#"):
        locator = locator[1:]
    if locator == "":
        return value
    if not locator.startswith("/"):
        raise ValueError("JSON anchor must be a JSON pointer")
    for token in locator[1:].split("/"):
        token = token.replace("~1", "/").replace("~0", "~")
        if isinstance(value, list):
            if not re.fullmatch(r"0|[1-9][0-9]*", token):
                raise ValueError("invalid JSON array index")
            value = value[int(token)]
        else:
            value = value[token]
    return value


def _words(value):
    return " ".join(value.split())


def _haystack(value):
    if isinstance(value, dict):
        return " ".join(_haystack(part) for part in value.values())
    if isinstance(value, list):
        return " ".join(_haystack(part) for part in value)
    return str(value)


def _locator_result(document, locator, quote=None):
    source = document["source"]
    if not text(locator):
        return False, "Evidence locator is empty."
    if quote is not None and not isinstance(quote, str):
        return False, "A supplied evidence quote must be text."
    suffix = Path(source["path"]).suffix.casefold()
    try:
        page = re.fullmatch(r"(?i)page\s*:?\s*([1-9]\d*)", locator)
        if suffix == ".pdf" and not text(quote):
            return False, "PDF matching requires a quote."
        if suffix == ".pdf" and page:
            selected = document["pages"][int(page[1])-1]
        elif "json" in document and (locator == "#" or locator.startswith(("#/", "/"))):
            selected = _haystack(_pointer_value(document["json"], locator))
        elif suffix in ASSET_EXTENSIONS and locator.startswith("#"):
            root = ET.fromstring(document["text"])
            matches = [item for item in root.iter() if item.get("id") == locator[1:]]
            if len(matches) != 1:
                return False, "The editable source locator must identify exactly one element."
            selected = " ".join([*matches[0].attrib.values(), *matches[0].itertext()])
        else:
            match = re.fullmatch(r"(?i)(?:lines?\s*:?\s*|rows?\s*:?\s*|l)([1-9][0-9]*)(?:\s*-\s*(?:l)?([1-9][0-9]*))?",
                                 locator)
            if match is None or "text" not in document:
                return False, "The source or locator is unsupported for mechanical evidence checks."
            start = int(match[1])
            end = int(match[2] or start)
            lines = document["text"].splitlines()
            if not (1 <= start <= end <= len(lines)):
                return False, "Evidence locator is outside the actual source."
            selected = "\n".join(lines[start - 1:end])
    except (IndexError, KeyError, TypeError, ValueError, ET.ParseError):
        return False, "Evidence locator does not identify an element in the actual source."
    if quote and not text(quote):
        return False, "Empty evidence quote."
    if quote and quote not in selected and (
            _words(unicodedata.normalize("NFKC", quote)) not in
            _words(unicodedata.normalize("NFKC", selected))):
        return False, "The quoted text is absent from the selected source location."
    return True, ""


def check_locator(source, locator, quote=None):
    """Check a JSON pointer, literal text/CSV line, or editable-source ID."""
    if not source or not Path(source.get("path", "")).is_file():
        return False, "The declared evidence source is unavailable."
    try:
        actual = fingerprint(source["path"])
    except OSError as exc:
        return False, f"The declared evidence source cannot be fingerprinted: {exc}"
    if any(actual[key] != source.get(key) for key in actual):
        return False, "The evidence source bytes no longer match its recorded fingerprint."
    return _locator_result(_document(source), locator, quote)


def _compartment(value):
    name = normalized(value)
    return COMPARTMENT_ALIASES.get(name, name)


def _species(value):
    return SPECIES.get(normalized(value), text(value))


def _graph(document):
    candidate = document.get("json")
    if not isinstance(candidate, dict):
        return None
    todo = [("#", candidate)]
    while todo:
        location, value = todo.pop(0)
        if any(isinstance(value.get(key), list)
               for key in ("entities", "nodes", "edges", "relations", "interactions", "relationships")):
            return location, value
        todo.extend((pointer(location, key), value[key]) for key in GRAPH_KEYS
                    if isinstance(value.get(key), dict))
    return None


def _clauses(line):
    for sentence in re.split(r"(?<=[.!?。！？])\s+|[。；]", line):
        clause = sentence.strip().removeprefix("- ").removeprefix("* ")
        if clause:
            yield clause.rstrip(".。;；")


_RELATION_TEXT = sorted(
    {item.replace("_", " ") for item in RELATIONS
     if item not in {"activate", "inhibit", "unknown", "uncertain", "activation", "inhibition",
                     "binding", "modification", "phosphorylation", "transport", "acetylation",
                     "ubiquitination", "association", "complex_formation", "translocation",
                     "修饰", "待核验", "transports", "transport"}}, key=lambda item: (-len(item), item)
)
_RELATION_RE = re.compile(
    r"^(.{1,95}?)\s*(" + "|".join(
        (r"(?<!\w)" + re.escape(item) + r"(?!\w)") if item.isascii() and item[0].isalnum()
        and item not in {"o--o"} else re.escape(item) for item in _RELATION_TEXT
    ) + r")\s*(.{1,95})$", re.IGNORECASE
)


def _text_records(document):
    """Recognize controlled typed declarations and short, explicit statements."""
    source = document["source"]
    entities, edges = [], []
    for line_number, raw in enumerate(document.get("text", "").splitlines(), 1):
        if not raw.strip() or len(raw) > 230:
            continue
        where = f"line:{line_number}"
        line = raw.strip().removeprefix("- ")
        parts = [part.strip() for part in line.strip("|").split("|")]
        if parts[0].casefold() == "entity" and len(parts) >= 5:
            values = dict(zip(("entity_id", "kind", "label", "compartment_id", "species",
                               "official_symbol", "aliases", "transmembrane", "members"), parts[1:]))
            for key in ("aliases", "members"):
                if text(values.get(key)):
                    values[key] = [item.strip() for item in re.split("[;,]", values[key]) if item.strip()]
            entities.append((values, document, where))
            continue
        # Keep symbolic inhibition syntax inside the relation field available
        # through JSON or simple prose because "|" is also the record separator.
        if parts[0].casefold() == "edge" and len(parts) >= 5:
            values = dict(zip(("edge_id", "source", "kind", "target", "modification", "direction",
                               "feedback", "confidence"), parts[1:]))
            edges.append((values, document, where))
            continue
        declaration = re.fullmatch(
            r"(.{1,55}?)\s+(gene|protein|protein complex|metabolite|small molecule|cell type)"
            r"\s*\(([^)]+)\)\.?$", line, re.IGNORECASE)
        if declaration:
            label, kind, extra = declaration.groups()
            terms = [item.strip() for item in extra.split(",")]
            compartments = [item for item in terms if _compartment(item) in LABELS]
            species = [item for item in terms if item not in compartments]
            entities.append(({"label": label, "kind": kind, "species": species[0] if species else None,
                              "compartment_id": compartments[0] if compartments else None}, document, where))
            continue
        for clause in _clauses(line):
            match = _RELATION_RE.fullmatch(clause)
            if match:
                start, relation, end = (item.strip(" `*") for item in match.groups())
                uncertainty = re.search(r"\b(?:may|might|possibly|putatively)\b|可能|推测", start, re.I)
                if uncertainty:
                    start = start[:uncertainty.start()].strip()
                if not start or not end or re.search(r"\b(?:and|or|not|without)\b|[;。]", start + " " + end):
                    continue
                edges.append(({"source": start, "target": end, "kind": relation,
                               **({"direction": "unknown"} if uncertainty else {})}, document, where))
    return entities, edges


def _graph_records(graph, location, document, keys):
    for key in keys:
        records = graph.get(key)
        if isinstance(records, list):
            return [(record, document, pointer(pointer(location, key), index))
                    for index, record in enumerate(records) if isinstance(record, dict)]
    return []


def _best_graphs(documents):
    choices = [(document, graph) for document in documents if (graph := _graph(document))]
    curated = [(document, graph) for document, graph in choices if document.get("curated")]
    if curated:
        return curated
    case = [(document, graph) for document, graph in choices if document["source"]["role"] == "case"]
    return case or choices


def _boolean(value):
    return value is True or text(value).casefold() in BOOLEAN_TRUE


def _alias_key(value):
    return _words(unicodedata.normalize("NFKC", text(value))).casefold()


def _list_of_names(values):
    if isinstance(values, str):
        values = re.split("[;,]", values)
    if isinstance(values, list):
        return list(dict.fromkeys(text(value) for value in values if text(value)))
    return []


def _number(value, field):
    if type(value) not in (int, float, str):
        raise ValueError(f"{field} needs a finite number")
    try:
        number = float(value)
    except (ValueError, OverflowError) as exc:
        raise ValueError(f"{field} needs a finite number") from exc
    if not math.isfinite(number):
        raise ValueError(f"{field} needs a finite number")
    if field in ("p_val", "confidence") and not 0 <= number <= 1:
        raise ValueError(f"{field} must be in [0, 1]")
    return number


class _Assembly:
    def __init__(self, inspection):
        self.case = inspection["case"]
        self.documents = {item["source"]["source_id"]: item for item in inspection["documents"]}
        self.spec = {
            "case_id": inspection["case_id"], "title": text(self.case.get("title")) or "Biological pathway",
            "output_contract": deepcopy(inspection["output_contract"]),
            "sources": deepcopy(inspection["sources"]), "uncertainty": deepcopy(inspection["uncertainty"]),
            "entities": [], "edges": [], "compartments": [], "evidence": [], "data_mapping": [],
            "change_records": [],
        }
        self.evidence_declarations = {}
        self.entities = {}
        self.compartments = {}
        self.edge_ids = set()
        self.missing = {}

    def report(self, code, message, **context):
        self.spec["uncertainty"].append(issue(code, message, **context))

    def proof(self, record, document, location, evidence_id, force_unknown=False):
        fallback = document["source"]["source_id"]
        declared = record.get("evidence")
        if not isinstance(declared, dict):
            ref = text(record.get("evidence_id")) or text(declared)
            declared = self.evidence_declarations.get(ref, {})
            if ref and not declared:
                self.report("evidence_reference_unresolved", "The named evidence record is missing.",
                            evidence_id=evidence_id, declared_evidence_id=ref)
                force_unknown = True
        nested_anchor = declared.get("anchor")
        if not isinstance(nested_anchor, dict):
            nested_anchor = {}
        source_id = text(first(declared, "source_id", "source_ref")) or text(record.get("source_id")) or fallback
        locator = (text(first(declared, "locator", "location")) or
                   text(first(nested_anchor, "locator", "location")) or text(record.get("locator")))
        quote = text(declared.get("quote")) or text(nested_anchor.get("quote")) or text(record.get("quote"))
        paraphrase = text(declared.get("paraphrase"))
        if not locator and type(first(declared, "page", "page_number")) is int:
            locator = f"page:{first(declared, 'page', 'page_number')}"
        if not locator and type(first(declared, "line", "line_number")) is int:
            locator = f"line:{first(declared, 'line', 'line_number')}"
        status = text(first(declared, "status", "evidence_status")) or text(record.get("evidence_status")) or FACT
        explanation = text(first(declared, "reasoning", "rationale"))
        if status not in STATES or status == INFERENCE and not explanation:
            self.report("evidence_status_invalid", "An evidence status is invalid or an inference has no reasoning.",
                        evidence_id=evidence_id, declared_status=status)
            status = UNKNOWN
        if source_id not in self.documents:
            self.report("evidence_source_unresolved", "The claimed evidence source was not among actual inputs.",
                        evidence_id=evidence_id, declared_source_id=source_id)
            source_id = fallback
            locator, quote, status = location, "", UNKNOWN
        elif not locator and source_id == fallback:
            locator = location
        source_document = self.documents[source_id]
        valid, diagnostic = _locator_result(source_document, locator, quote)
        source = source_document["source"]
        reviewed_pdf = (not valid and (not source_document.get("pages") or
                        (locator.startswith("page:") and locator[5:].isdigit() and
                         1 <= int(locator[5:]) <= len(source_document["pages"]) and
                         (not quote or not source_document["pages"][int(locator[5:])-1].strip())))
                        and document.get("curated") is True and declared.get("reviewed_original") is True
                        and source_document.get("pdf_signature") is True and status in {FACT, INFERENCE}
                        and bool(re.fullmatch(r"(?i)page\s*:?\s*[1-9][0-9]*", locator))
                        and bool(quote or paraphrase))
        if reviewed_pdf:
            self.report("pdf_locator_reviewed_by_caller",
                        "The caller reviewed the original PDF and supplied a page anchor. "
                        "Page contents and the supporting text were not checked mechanically.",
                        evidence_id=evidence_id, source_id=source_id, locator=locator)
        elif not valid:
            self.report("evidence_locator_unverified", diagnostic, evidence_id=evidence_id,
                        source_id=source_id, locator=locator)
            status = UNKNOWN
        if document.get("curated") and evidence_id.startswith("evidence-edge-") and not (quote or reviewed_pdf):
            self.report("quote_missing", "A curated edge requires an original quote.", evidence_id=evidence_id)
            status = UNKNOWN
        if force_unknown:
            status = UNKNOWN
        if document.get("curated") and source_id == fallback:
            self.report("curated_source_unverified", "Curated records require a locator in the underlying original input.",
                        evidence_id=evidence_id, source_id=source_id, locator=locator)
            status = UNKNOWN
        if status == UNKNOWN and valid and not force_unknown:
            self.report("evidence_unverified", "The input marks this element's evidence as unresolved.",
                        evidence_id=evidence_id, source_id=source_id, locator=locator)
        result = {
            "evidence_id": evidence_id, "source_id": source_id, "locator": locator, "status": status,
            "source_version": source["version"],
            "location_check": "reviewed_by_caller" if reviewed_pdf else "matched" if valid else "unverified",
        }
        if reviewed_pdf:
            result["reviewed_original"] = True
        if quote:
            result["quote"] = quote
        if paraphrase:
            result["paraphrase"] = paraphrase
        if explanation:
            result["reasoning"] = explanation
        self.spec["evidence"].append(result)
        return {"source_id": source_id, "evidence_id": evidence_id, "evidence_status": status}

    def compartment(self, raw, document, location):
        label = text(first(raw, "label", "name"))
        explicit = first(raw, "compartment_id", "id")
        kind = _compartment(first(raw, "kind", "type") or explicit or label) or "unspecified"
        compartment_id = identity("compartment", explicit or kind, kind)
        if compartment_id in self.compartments:
            raise ValueError(f"Duplicate compartment ID {compartment_id!r}")
        item = {
            "compartment_id": compartment_id, "kind": kind,
            "label": label or LABELS.get(kind) or kind.replace("_", " ").capitalize(),
            **self.proof(raw, document, location, f"evidence-compartment-{compartment_id}"),
        }
        self.compartments[compartment_id] = item
        self.spec["compartments"].append(item)
        return compartment_id

    def compartment_for(self, value, document, location):
        raw = text(value)
        if raw in self.compartments:
            return raw
        compartment = _compartment(raw) or "unspecified"
        if compartment in self.compartments:
            return compartment
        choices = [key for key, item in self.compartments.items() if item["kind"] == compartment]
        if len(choices) == 1:
            return choices[0]
        kind = compartment
        if len(choices) > 1:
            self.report("compartment_name_ambiguous", "Use the exact compartment ID when multiple regions share a kind.",
                        compartment_kind=compartment, candidates=choices, locator=location)
            if "unspecified" in self.compartments:
                return "unspecified"
            return self.compartment({"compartment_id": "unspecified", "kind": "unspecified"}, document, location)
        return self.compartment({"compartment_id": compartment, "kind": kind}, document, location)

    def entity(self, record, document, location, species_default=None):
        label = text(first(record, "label", "name", "display_name", "symbol", "official_symbol", "entity_id"))
        raw_kind = normalized(first(record, "kind", "type", "entity_type"))
        kind = KINDS.get(raw_kind, "placeholder")
        if kind == "gene" and label:
            label = label.strip("*_")
        entity_id = identity("entity", first(record, "entity_id", "id"),
                             f"{kind}-{label or location}")
        if entity_id in self.entities:
            raise ValueError(f"Duplicate entity ID {entity_id!r}; use distinct IDs for states, species and entity types")
        if not label:
            label = "Identity unresolved"
        if kind == "placeholder":
            self.report("entity_kind_unresolved", "The source does not establish a biological entity kind.",
                        entity_id=entity_id, label=label, locator=location)
        section = first(record, "compartment_id", "compartment", "location", "localization")
        compartment_id = self.compartment_for(section, document, location)
        if not text(section) and kind != "placeholder":
            self.report("entity_compartment_unresolved", "The material did not specify the entity's compartment.",
                        entity_id=entity_id, locator=location)
        symbol = text(first(record, "official_symbol", "canonical_symbol", "symbol")).strip("*_")
        species = _species(first(record, "species", "organism") or species_default or
                           first(self.case, "species", "organism"))
        aliases = _list_of_names(first(record, "aliases", "synonyms", "alternative_names"))
        if kind == "gene" and symbol and label != symbol:
            if label not in aliases:
                aliases.append(label)
            label = symbol
        if kind in {"gene", "protein"} and not symbol:
            self.report("entity_symbol_unverified", "The source did not identify an official symbol for this entity.",
                        entity_id=entity_id, label=label, locator=location)
        if kind in ("gene", "protein", "complex", "cell_type") and not species:
            self.report("entity_species_unverified", "The source did not identify the species for this entity.",
                        entity_id=entity_id, label=label, locator=location)
        entity = {
            "entity_id": entity_id, "kind": kind, "label": label, "compartment_id": compartment_id,
            "official_symbol": symbol or None, "species": species or None,
            "aliases": aliases,
            "transmembrane": (_boolean(first(record, "transmembrane", "is_transmembrane")) or
                              raw_kind in {"transmembrane_receptor", "跨膜受体"}),
            "members": _list_of_names(first(record, "members", "member_ids", "components")),
            **self.proof(record, document, location, f"evidence-entity-{entity_id}", kind == "placeholder"),
        }
        for key in ("role", "official_id", "accession", "naming_authority", "state"):
            if text(record.get(key)):
                entity[key] = text(record[key])
        if raw_kind in {"receptor", "受体", "transmembrane_receptor", "跨膜受体"} and "role" not in entity:
            entity["role"] = "receptor"
        self.metrics(entity, record, ("log2FC", "p_val"), document, location)
        self.entities[entity_id] = entity
        self.spec["entities"].append(entity)
        return entity_id

    def metrics(self, item, record, fields, document, location):
        data = record.get("data")
        if not isinstance(data, dict):
            data = {}
        for metric in fields:
            names = {"log2FC": ("log2FC", "log2fc", "log2_fold_change"), "p_val": ("p_val", "p_value", "pval"),
                     "confidence": ("confidence", "confidence_score")}[metric]
            name = next((key for key in names if first(record, key) is not None), None)
            nested = name is None
            if nested:
                name = next((key for key in names if first(data, key) is not None), None)
            if name is None:
                continue
            value = (data if nested else record)[name]
            item_id = item.get("entity_id") or item["edge_id"]
            try:
                number = _number(value, metric)
            except ValueError as exc:
                self.report("metric_invalid", str(exc), item_id=item_id, field=metric)
                continue
            if item["kind"] == "placeholder" or document.get("curated"):
                self.report("metric_provenance_unverified",
                            "Supply a source table to bind a number to a resolved identity and data source.",
                            item_id=item_id, field=metric)
                continue
            locator = pointer(pointer(location, "data") if nested else location, name) if location.startswith("#") else location
            evidence_id = f"evidence-metric-{item_id}-{metric}"
            source = document["source"]
            proof = {"evidence_id": evidence_id, "source_id": source["source_id"], "locator": locator,
                     "source_version": source["version"], "status": FACT, "location_check": "matched",
                     "field": metric, "value": number}
            self.spec["evidence"].append(proof)
            _apply_metric(item, metric, number, proof)

    def resolve(self, reference):
        filters = {}
        exact_id = not isinstance(reference, dict)
        if isinstance(reference, dict):
            for field in ("kind", "compartment_id", "species"):
                if text(reference.get(field)):
                    filters[field] = text(reference[field])
            query = text(first(reference, "entity_id", "symbol", "name", "label", "official_symbol"))
            exact_id = bool(text(reference.get("entity_id")))
        else:
            query = text(reference)
            match = re.fullmatch(r"(?i)(gene|protein|complex|metabolite|small molecule|cell type)\s*:\s*(.+)",
                                 query)
            if not match:
                match = re.fullmatch(r"(?i)(.+?)\s*\((gene|protein|complex|metabolite|small molecule|cell type)\)",
                                     query)
                if match:
                    query, filters["kind"] = match.groups()
            else:
                filters["kind"], query = match.groups()
        if query in self.entities and not filters and exact_id:
            return query, []
        if not query:
            return None, []
        key = _alias_key(query)
        matches = []
        for entity_id, entity in self.entities.items():
            if entity["kind"] == "placeholder":
                continue
            names = [entity_id, entity["official_symbol"], entity["label"], *entity["aliases"]]
            if key not in {_alias_key(name) for name in names if name}:
                continue
            if any((KINDS.get(normalized(value), normalized(value)) if field == "kind"
                    else _alias_key(_species(value)) if field == "species" else _alias_key(value))
                   != _alias_key(entity[field])
                   for field, value in filters.items()):
                continue
            matches.append(entity_id)
        return (matches[0], []) if len(matches) == 1 else (None, matches)

    def endpoint(self, reference, side, edge_id, document, location):
        entity_id, candidates = self.resolve(reference)
        if entity_id:
            return entity_id, True
        name = text(reference) or (text(first(reference, "entity_id", "symbol", "name", "label", "official_symbol"))
                                   if isinstance(reference, dict) else "")
        context = {"edge_id": edge_id, "endpoint": side, "reference": name, "locator": location}
        if candidates:
            self.report("ambiguous_endpoint", "Multiple typed entities share the endpoint name.",
                        candidates=candidates, **context)
        else:
            self.report("missing_endpoint", "The material did not identify a unique biological endpoint.", **context)
        label = f"{name} (ambiguous)" if candidates else f"{name} (?)" if name else "Unspecified endpoint"
        key = (name, tuple(candidates)) if name else (edge_id, side)
        if key not in self.missing:
            placeholder_id = identity("placeholder", None, f"{edge_id}-{side}-{label}")
            while placeholder_id in self.entities:
                placeholder_id += "-ref"
            self.missing[key] = self.entity({"entity_id": placeholder_id, "label": label, "kind": "placeholder"},
                                            document, location)
        return self.missing[key], False

    def resolve_members(self):
        for entity in self.spec["entities"]:
            members = []
            for raw in entity["members"]:
                selected, candidates = self.resolve(raw)
                if selected and selected != entity["entity_id"]:
                    members.append(selected)
                else:
                    self.report("complex_member_unresolved", "A complex member did not resolve to a distinct entity.",
                                entity_id=entity["entity_id"], reference=raw, candidates=candidates)
            entity["members"] = list(dict.fromkeys(members))

    def edge(self, record, document, location):
        source = first(record, "source", "source_entity_id", "from", "upstream", "regulator")
        target = first(record, "target", "target_entity_id", "to", "downstream", "regulated")
        pair = first(record, "participants", "endpoints")
        pair_only = source is None and target is None and isinstance(pair, list) and len(pair) == 2
        if pair_only:
            source, target = pair
        relation = normalized_relation(first(record, "kind", "type", "relationship", "relation", "interaction"))
        kind, inherited = RELATIONS.get(relation, ("uncertain", None))
        label = text(first(record, "label", "description"))
        edge_id = identity("edge", first(record, "edge_id", "id"),
                           f"{source}-{kind}-{target}-{location}")
        if edge_id in self.edge_ids:
            raise ValueError(f"Duplicate edge ID {edge_id!r}")
        self.edge_ids.add(edge_id)
        direction_value = first(record, "direction", "directed")
        direction = "directed" if direction_value is True else normalized(direction_value)
        if direction in ("reverse", "target_to_source"):
            source, target = target, source
            direction = "directed"
        directed_values = {"directed", "forward", "source_to_target", "true"}
        unknown_direction = kind not in {"binding", "uncertain"} and (
            direction_value is False
            or bool(direction) and direction not in directed_values
            or pair_only and direction not in directed_values
        )
        start, known_source = self.endpoint(source, "source", edge_id, document, location)
        end, known_target = self.endpoint(target, "target", edge_id, document, location)
        raw_modification = text(first(record, "modification", "badge", "modification_type"))
        modification = MODIFICATIONS.get(raw_modification.casefold()) if raw_modification else inherited
        reasons = []
        association = (relation == "uncertain" and record.get("documented_association") is True
                       and direction == "unknown")
        if kind == "uncertain" and not association:
            reasons.append(("relationship_unresolved", "The material does not establish a supported relationship."))
        if unknown_direction:
            reasons.append(("direction_unresolved", "The material does not establish an upstream-to-downstream direction."))
        if kind == "modification" and not modification:
            reasons.append(("modification_unresolved", "A specific modification badge was not established by the material."))
        if inherited and modification and inherited != modification:
            reasons.append(("modification_conflict", "The stated modification type and badge disagree."))
        if not known_source or not known_target:
            reasons.append(("endpoint_unresolved", "An endpoint is unresolved, so the connection has no directed claim."))
        declared_kind = kind
        for code, message in reasons:
            self.report(code, message, edge_id=edge_id, locator=location)
        proof = self.proof(record, document, location, f"evidence-edge-{edge_id}", bool(reasons))
        if association and not (self.spec["evidence"][-1].get("quote") and proof["evidence_status"] == FACT):
            self.report("association_unverified", "A documented association needs quoted evidence.", edge_id=edge_id)
            self.spec["evidence"][-1]["status"] = proof["evidence_status"] = UNKNOWN
        if proof["evidence_status"] == UNKNOWN:
            kind = "uncertain"
        item = {
            "edge_id": edge_id, "source": start, "target": end, "kind": kind,
            "direction": "unknown" if kind == "uncertain" else "undirected" if kind == "binding" else "directed",
            "feedback": _boolean(record.get("feedback")) if kind != "uncertain" else False,
            **proof,
        }
        if association and proof["evidence_status"] == FACT:
            item["documented_association"] = True
        if label:
            item["label"] = label
        if kind == "modification":
            item["modification"] = modification
        if kind == "uncertain" and declared_kind != kind:
            item["declared_kind"] = declared_kind
        self.metrics(item, record, ("confidence",), document, location)
        self.spec["edges"].append(item)


def _apply_metric(item, name, value, evidence):
    item[name] = value
    item.setdefault("data_sources", {})[name] = {
        key: evidence[key] for key in ("evidence_id", "source_id", "locator", "source_version")
    }


def _data_mapping(model):
    model["data_mapping"] = [
        {identity_key: item[identity_key], "field": field, "value": item[field], **proof}
        for list_key, identity_key in (("entities", "entity_id"), ("edges", "edge_id"))
        for item in model[list_key]
        for field, proof in item.get("data_sources", {}).items()
    ]


def _csv_cells(document):
    source = document["source"]
    raw = document.get("text")
    if raw is None:
        raise ValueError(document.get("problem") or "CSV could not be read as UTF-8")
    delimiter = "\t" if source["format"] == "tsv" else ","
    reader = csv.reader(io.StringIO(raw, newline=""), delimiter=delimiter, strict=True)
    header = next(reader, [])
    columns = [normalized(col) for col in header]
    if len(set(columns)) != len(columns):
        raise ValueError("duplicate CSV column")
    metric_aliases = {"log2fc": "log2FC", "log2_fold_change": "log2FC", "log2foldchange": "log2FC",
                      "p_val": "p_val", "pval": "p_val", "p_value": "p_val", "pvalue": "p_val", "confidence": "confidence",
                      "confidence_score": "confidence"}
    identity_columns = {"entity_id", "edge_id", "official_symbol", "gene", "gene_symbol", "symbol", "label", "name"}
    if not set(columns).intersection(identity_columns) or not set(columns).intersection(metric_aliases):
        return None
    location = reader.line_num
    entries = []
    for cells in reader:
        start, location = location + 1, reader.line_num
        if not any(cell.strip() for cell in cells):
            continue
        locator = f"line:{start}-{location}" if start != location else f"line:{start}"
        if len(cells) != len(columns):
            entries.append((locator, None, "CSV row width differs from its header"))
            continue
        row = {col: cell.strip() for col, cell in zip(columns, cells) if cell.strip()}
        samples = [(metric_aliases[col], cell.strip()) for col, cell in zip(columns, cells)
                   if col in metric_aliases]
        entries.append((locator, row, samples))
    return entries


def _apply_csv_documents(model, documents, explicit_paths=(), replacement=False):
    entities = {item["entity_id"]: item for item in model["entities"]}
    edges = {item["edge_id"]: item for item in model["edges"]}
    by_symbol = {}
    for key, item in entities.items():
        if item["kind"] == "placeholder":
            continue
        for name in [item["label"], item["official_symbol"], *item["aliases"]]:
            if name:
                by_symbol.setdefault(_alias_key(name), set()).add(key)
    sources = {item["source_id"]: item for item in model["sources"]}
    evidence_ids = {item["evidence_id"] for item in model["evidence"]}
    proposals = {}

    def report(code, message, source, **context):
        model["uncertainty"].append(issue(code, message, source_id=source["source_id"], **context))

    for document in documents:
        source = document["source"]
        if source["source_id"] in sources and sources[source["source_id"]]["path"] != source["path"]:
            source = dict(source, source_id=f"{source['source_id']}-{sha256(source['path'].encode()).hexdigest()[:8]}")
            document = dict(document, source=source)
        if source["source_id"] not in sources:
            sources[source["source_id"]] = source
            model["sources"].append(source)
        try:
            entries = _csv_cells(document)
        except (ValueError, csv.Error) as exc:
            report("data_csv_invalid", str(exc), source)
            continue
        if entries is None:
            if source["path"] in explicit_paths:
                report("data_csv_columns_unrecognized",
                       "The selected table did not identify a supported entity/edge metric and join key.", source)
            continue
        for locator, row, cells in entries:
            if row is None:
                report("data_csv_row_invalid", cells, source, locator=locator)
                continue
            fields_present = {field for field, value in cells if value}
            entity_reference = first(row, "entity_id", "official_symbol", "gene_symbol", "gene", "symbol", "label", "name")
            for field, raw_value in cells:
                if not raw_value:
                    candidate = row.get("edge_id") if field == "confidence" else entity_reference
                    if candidate and field not in fields_present:
                        report("data_metric_missing", "The table leaves a declared metric blank.",
                               source, locator=locator, field=field, reference=candidate)
                    continue
                if field == "confidence":
                    candidate = row.get("edge_id", "")
                    item = edges.get(candidate)
                else:
                    candidate = row.get("entity_id", "")
                    item = entities.get(candidate)
                    if not candidate:
                        candidate = first(row, "official_symbol", "gene_symbol", "gene", "symbol", "label", "name")
                        kind = row.get("kind") or ("gene" if row.get("gene_symbol") or row.get("gene") else None)
                        candidates = [
                            key for key in sorted(by_symbol.get(_alias_key(candidate), set()))
                            if (not row.get("species") or
                                _alias_key(entities[key]["species"]) == _alias_key(_species(row["species"])))
                            and (not kind or KINDS.get(normalized(kind)) == entities[key]["kind"])
                        ]
                        if len(candidates) == 1:
                            item = entities[candidates[0]]
                if item is None or item["kind"] == "placeholder":
                    report("data_join_unresolved", "The table row does not identify a unique pathway entity or edge.",
                           source, locator=locator, field=field, reference=candidate)
                    continue
                try:
                    value = _number(raw_value, field)
                except ValueError as exc:
                    report("data_metric_invalid", str(exc), source, locator=locator, field=field)
                    continue
                item_id = item.get("entity_id") or item["edge_id"]
                proposals.setdefault((field, item_id), []).append((value, source, locator))

    for (field, item_id), choices in proposals.items():
        value, source, locator = choices[0]
        item = edges[item_id] if field == "confidence" else entities[item_id]
        values = {choice[0] for choice in choices}
        if not replacement and field in item:
            values.add(item[field])
        if len(values) > 1:
            report("data_metric_conflict", "Conflicting values for the same ID and metric were left unresolved.",
                   source, locator=locator, item_id=item_id, field=field,
                   locations=[{"source_id": candidate_source["source_id"], "locator": candidate_location}
                              for _, candidate_source, candidate_location in choices])
            if not replacement:
                item.pop(field, None)
                item.get("data_sources", {}).pop(field, None)
            continue
        evidence_id = identity("evidence-data", None, f"{source['source_id']}-{item_id}-{field}-{locator}")
        # Use a digest of the complete identity to avoid collisions among long stable IDs.
        evidence_id += "-" + sha256(f"{source['source_id']}|{item_id}|{field}|{locator}".encode()).hexdigest()[:12]
        evidence = {
            "evidence_id": evidence_id, "source_id": source["source_id"], "locator": locator,
            "status": FACT, "source_version": source["version"], "location_check": "matched",
            "field": field, "value": value,
        }
        if evidence_id not in evidence_ids:
            evidence_ids.add(evidence_id)
            model["evidence"].append(evidence)
        _apply_metric(item, field, value, evidence)
    _data_mapping(model)
    return model


def apply_csv(model, paths):
    """Resolve all replacement tables together so contradictory rows stay unresolved."""
    documents = []
    for path in paths if isinstance(paths,(list,tuple)) else [paths]:
        path = Path(path).resolve()
        if path.suffix.casefold() not in (".csv", ".tsv"):
            raise ValueError("replacement data must be a UTF-8 .csv or .tsv file")
        source = _source(path, "data")
        previous = next((item for item in model["sources"]
                         if item["path"] == source["path"] and item["sha256"] == source["sha256"]), None)
        documents.append(_document(previous or source))
    selected = [doc["source"]["path"] for doc in documents]
    return _apply_csv_documents(deepcopy(model),documents,selected,replacement=True)


def _feedback_paths(edges):
    downstream = {}
    for edge in edges:
        if edge["kind"] in {"activation", "modification", "transport"} and not edge["feedback"]:
            downstream.setdefault(edge["source"], []).append(edge["target"])
    for edge in edges:
        if edge["kind"] != "inhibition" or edge["feedback"]:
            continue
        paths = [[edge["target"]]]
        visited = {edge["target"]}
        for path in paths:
            tail = path[-1]
            if tail == edge["source"]:
                edge["feedback"] = True
                edge["feedback_inference"] = {
                    "status": INFERENCE, "forward_path": path,
                    "reasoning": "This inhibition returns from the end of a directed signaling path to its start.",
                }
                break
            for target in downstream.get(tail, []):
                if target not in visited:
                    visited.add(target)
                    paths.append([*path, target])


def extract_model(inspection):
    """Normalize local pathway records and extract supported text and table syntax."""
    assembly = _Assembly(inspection)
    curated = [doc for doc in inspection["documents"] if doc.get("curated")]
    replace = inspection.get("model_only") or any(
        isinstance(d.get("json"), dict) and d["json"].get("mode") == "replace" for d in curated)
    graphs = _best_graphs(curated if replace else inspection["documents"])
    if (replace or inspection.get("requested_model")) and not any(d.get("curated") for d, _ in graphs):
        raise ValueError("A readable --model graph is required")
    edges = []
    if graphs:
        for document, (location, graph) in graphs:
            title = text(graph.get("title"))
            if title:
                assembly.spec["title"] = title
            for field in ("species", "subtitle", "caption"):
                if text(graph.get(field)):
                    assembly.spec[field] = text(graph[field])
            for evidence, _, _ in _graph_records(graph, location, document, ("evidence", "evidence_map")):
                evidence_id = text(evidence.get("evidence_id"))
                if evidence_id:
                    if evidence_id in assembly.evidence_declarations:
                        raise ValueError(f"Duplicate declared evidence ID {evidence_id!r}")
                    assembly.evidence_declarations[evidence_id] = evidence
        for document, (location, graph) in graphs:
            for record, source, anchor in _graph_records(graph, location, document, ("compartments",)):
                assembly.compartment(record, source, anchor)
            for record, source, anchor in _graph_records(graph, location, document, ("entities", "nodes")):
                assembly.entity(record, source, anchor, first(graph, "species", "organism"))
            edges.extend(_graph_records(graph, location, document, ("edges", "relations", "interactions", "relationships")))
    else:
        for document in inspection["documents"]:
            source = document["source"]
            if source["format"] not in {"txt", "md", "markdown"} or source["role"] == "task":
                continue
            records, relations = _text_records(document)
            for record, proof_source, anchor in records:
                assembly.entity(record, proof_source, anchor)
            edges.extend(relations)
    assembly.resolve_members()
    for record, document, anchor in edges:
        assembly.edge(record, document, anchor)
    if not replace:
        _feedback_paths(assembly.spec["edges"])
    check_names(assembly.spec)
    check_conflicts(assembly.spec)
    if not any(item["kind"] != "placeholder" for item in assembly.spec["entities"]):
        assembly.report("entity_model_unavailable",
                        "No typed entities were extracted. Inspect the actual source and supply grounded structured records.")
    if not assembly.spec["edges"]:
        assembly.report("relationship_model_unavailable",
                        "No relationships were extracted. Check the source and diagram scope.")
    if assembly.spec["title"] == "Biological pathway" and text(assembly.case.get("diagram_title")):
        assembly.spec["title"] = text(assembly.case["diagram_title"])
    selected = inspection.get("selected_csv", [])
    csv_documents = [
        document for document in inspection["documents"]
        if document["source"]["format"] in {"csv", "tsv"}
        and (not selected or document["source"]["path"] in selected)
    ]
    return _apply_csv_documents(assembly.spec, csv_documents, selected)

def check_names(spec):
    for item in spec["entities"]:
        if item["kind"] != "gene":
            continue
        symbol = item.get("official_symbol") or ""
        species = _species(item.get("species"))
        if symbol and ((species == "Homo sapiens" and symbol != symbol.upper()) or
                       (species == "Mus musculus" and symbol != symbol.capitalize())):
            warning = issue("gene_symbol_case", "Review species-specific symbol capitalization.",
                            entity_id=item["entity_id"], symbol=symbol)
            if warning not in spec["uncertainty"]:
                spec["uncertainty"].append(warning)


def check_conflicts(spec):
    pairs = {}
    for edge in spec["edges"]:
        if edge["kind"] in ("activation", "inhibition"):
            pairs.setdefault((edge["source"], edge["target"]), []).append(edge)
    proofs = {p["evidence_id"]: p for p in spec["evidence"]}
    for group in pairs.values():
        if len({e["kind"] for e in group}) > 1:
            for edge in group:
                proofs[edge["evidence_id"]]["status"] = UNKNOWN
                edge.update(declared_kind=edge["kind"], kind="uncertain", direction="unknown",
                            feedback=False, evidence_status=UNKNOWN)
                spec["uncertainty"].append(issue("relationship_conflict", "Opposing signs need context.",
                                                 edge_id=edge["edge_id"]))
