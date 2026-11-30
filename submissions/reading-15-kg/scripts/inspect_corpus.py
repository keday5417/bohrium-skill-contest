#!/usr/bin/env python3
"""Index local paper material and retrieve small evidence windows."""

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET

from kg_contract import (case_id_valid, contains_replacement, fingerprint, json_text,
                         nonblank, project_result, read_json, runtime_lock, write)

SUPPORTED = {".json", ".md", ".txt", ".pdf", ".xml"}
BUNDLE = ("corpus-manifest.json", "primary-material.json", "secondary-material.json",
          "material.json", "secondary-publisher.xml")
LOCATORS = {"path", "file", "local_path", "file_path", "relative_path", "absolute_path",
            "mount_path", "filename", "file_name", "material_path", "input_path", "uri", "url", "pdf_path"}
INPUT_KEYS = {"materials", "material", "documents", "papers", "files", "artifacts", "sources",
              "attachments", "input", "inputs", "input_files", "input_artifacts", "resources"}
GROUPS = {"paragraphs", "body_paragraphs", "jats_paragraphs", "paragraph_index", "sections",
          "body", "abstract", "content", "text", "full_text", "material", "data", "fulltext",
          "documents", "papers", "articles", "sources", "materials"}
PAPER_KEYS = ("source_id", "paper_id", "article_id", "document_id", "paper_source_id", "source")
TEXT_KEYS = ("text", "paragraph_text", "content", "plain_text", "verbatim_text", "value", "paragraph")
META = {"doi": ("doi", "DOI", "article_doi"), "title": ("title", "article_title"),
        "authors": ("authors", "author_list"), "year": ("year", "publication_year"),
        "version": ("version", "publication_status", "publication_type", "article_type", "type"),
        "license": ("license", "licence", "license_url", "license_id"),
        "source_sha256": ("source_sha256", "sha256", "source_hash", "original_sha256")}


def first(mapping, keys):
    return next((mapping[key] for key in keys if key in mapping
                 and mapping[key] is not None and mapping[key] != ""), None)


def normalized_doi(value):
    if not nonblank(value):
        return None
    doi = re.sub(r"^(?:https?://(?:(?:dx\.)?doi\.org)/|doi:\s*)", "", value.strip(), flags=re.I)
    return doi.casefold() if re.fullmatch(r"10\.\d{4,9}/\S+", doi) else None


def metadata(record):
    if not isinstance(record, dict):
        return {}
    nested = next((record[key] for key in ("metadata", "article_meta", "paper", "bibliographic")
                   if isinstance(record.get(key), dict)), {})
    combined = {**nested, **record}
    values = {key: first(combined, aliases) for key, aliases in META.items()}
    values["doi"] = normalized_doi(values["doi"])
    if not nonblank(values["title"]):
        values["title"] = None
    return {key: val for key, val in values.items() if val is not None}


def identifier(record):
    value = first(record, (*PAPER_KEYS, "id"))
    if isinstance(value, dict):
        value = first(value, (*PAPER_KEYS, "id", "doi"))
    if value is None:
        for key in ("metadata", "article_meta", "paper", "bibliographic"):
            if isinstance(record.get(key), dict):
                value = first(record[key], (*PAPER_KEYS, "id"))
                if value is not None:
                    break
    return value if nonblank(value) else None


def role_of(record):
    value = first(record, ("role", "slot", "name", "source_id", "paper_id", "id"))
    if isinstance(value, str) and value.casefold() in ("primary", "secondary"):
        return value.casefold()
    return None


def manifest_entries(data):
    if isinstance(data, list):
        return [row for row in data if isinstance(row, dict)]
    if not isinstance(data, dict):
        return []
    for key in ("papers", "articles", "documents", "sources", "corpus", "materials", "entries"):
        if key in data:
            return manifest_entries(data[key])
    if metadata(data).get("doi") or first(data, PAPER_KEYS):
        return [data]
    return [{"id": key, **row} for key, row in data.items() if isinstance(row, dict)
            and (metadata(row).get("doi") or first(row, PAPER_KEYS) or role_of({"id": key}))]


def file_strings(value, active=False):
    if nonblank(value) and active:
        uri = urlsplit(value)
        if uri.scheme and (uri.scheme != "file" or uri.netloc not in ("", "localhost")):
            return
        path = unquote(uri.path) if uri.scheme else value
        if Path(path).suffix.lower() in SUPPORTED:
            yield path
    elif isinstance(value, list):
        for item in value:
            yield from file_strings(item, active)
    elif isinstance(value, dict):
        for key, item in value.items():
            if key in LOCATORS or key in INPUT_KEYS or key.endswith(("_file", "_path", "_files")):
                yield from file_strings(item, True)
            elif active and isinstance(item, (dict, list)) and key not in {"output_contract", "metadata"}:
                yield from file_strings(item, active)


def scan(root, recursive):
    candidates = root.rglob("*") if recursive else root.iterdir()
    return sorted(p for p in candidates if p.is_file() and not p.name.startswith(".")
                  and p.suffix.lower() in SUPPORTED)


def discover(explicit, case_path, task_path, case):
    control = {p.resolve() for p in (case_path, task_path) if p}
    roots = {p.parent.resolve() for p in (case_path, task_path) if p}
    roots.update(p.resolve() if p.is_dir() else p.parent.resolve() for p in explicit)
    files = set()
    missing = set()
    for path in explicit:
        if path.is_dir():
            files.update(scan(path, True))
        elif path.is_file():
            files.add(path)
        else:
            missing.add(str(path))
    if case_path:
        for reference in file_strings(case):
            ref = Path(reference)
            candidates = [ref] if ref.is_absolute() else [root / ref for root in sorted(roots)]
            found = next((p for p in candidates if p.is_file()), None)
            if found:
                files.add(found)
            else:
                missing.add(reference)
    # A standalone bundle member loads its named companions. An ordinary file stays standalone.
    if case_path or not explicit or any(p.name in BUNDLE for p in files):
        for root in sorted(roots):
            if root.is_dir():
                siblings = scan(root, True)
                named = [p for p in siblings if p.name in BUNDLE]
                files.update(named or (siblings if case_path and not files else []))
    excluded = {"case.json", "task.md", "result.json", "corpus_index.json", "knowledge_graph.json",
                "kg_report.md", "queries.json", "draft.json"}
    return sorted({p.resolve() for p in files if p.name not in excluded} - control), missing


def flat_text(parts):
    return " ".join("".join(parts).split())


def json_paragraphs(value, context=None, group="", key_id=None, map_ids=False, ignore_identity=False):
    """Yield paragraphs with paper identity inherited only from the nearest container."""
    context = context or {}
    if isinstance(value, str):
        if group in ("body", "text", "full_text", "fulltext", "abstract", "content",
                     "paragraphs", "body_paragraphs", "jats_paragraphs", "paragraph_index"):
            for pos, text in enumerate(re.split(r"\n\s*\n", value), 1):
                if nonblank(text):
                    yield context, key_id if pos == 1 else None, text.strip()
        return
    if isinstance(value, list):
        for row in value:
            yield from json_paragraphs(row, context, group)
        return
    if not isinstance(value, dict):
        return
    ctx = dict(context)
    if not ignore_identity:
        own = first(value, PAPER_KEYS)
        if own is None and group in {"documents", "papers", "articles", "sources", "materials"}:
            own = value.get("id")
        if isinstance(own, dict):
            own = first(own, (*PAPER_KEYS, "id", "doi"))
        if nonblank(own):
            ctx.pop("doi", None)
            ctx["identity"] = own
        own_doi = metadata(value).get("doi")
        if own_doi:
            ctx["doi"] = own_doi
    section = first(value, ("section", "section_title", "heading", "section_path"))
    if nonblank(section):
        ctx["section"] = section
    elif isinstance(section, list) and all(map(nonblank, section)):
        ctx["section"] = " / ".join(section)
    pid = first(value, ("paragraph_id", "jats_id", "jats_paragraph_id", "para_id", "pid", "id", "@id")) or key_id
    body = first(value, TEXT_KEYS)
    if isinstance(body, str) and (pid or group in {"paragraphs", "body_paragraphs", "jats_paragraphs",
                                                   "paragraph_index", "sections"}):
        if nonblank(body):
            yield ctx, str(pid) if pid is not None else None, body.strip()
        return
    for key, part in value.items():
        if key in GROUPS:
            yield from json_paragraphs(part, ctx, key, map_ids=key in {
                "paragraphs", "body_paragraphs", "jats_paragraphs", "paragraph_index"})
        elif map_ids:
            yield from json_paragraphs(part, ctx, group, key_id=key)
        elif group in {"documents", "papers", "articles", "sources", "materials"} and isinstance(part, (dict, list)):
            yield from json_paragraphs(part, {**ctx, "identity": key}, group)


def xml_paper(path):
    root = ET.parse(path).getroot()
    for tag in root.iter():
        tag.tag = tag.tag.rsplit("}", 1)[-1]
    article = root if root.tag == "article" else root.find(".//article")
    if article is None:
        raise ValueError("no JATS article element")
    meta = article.find("./front/article-meta")
    data = {}
    if meta is not None:
        doi = meta.find("article-id[@pub-id-type='doi']")
        title = meta.find("./title-group/article-title")
        if doi is not None:
            data["doi"] = flat_text(doi.itertext())
        if title is not None:
            data["title"] = flat_text(title.itertext())
        authors = [flat_text(" ".join(name.itertext()).splitlines())
                   for name in meta.findall(".//contrib[@contrib-type='author']/name")]
        if authors:
            data["authors"] = authors

    def section(element, heading=None):
        title = element.find("title") if element.tag == "sec" else None
        if title is not None:
            heading = flat_text(title.itertext())
        if element.tag == "p":
            pid = element.get("id") or element.get("{http://www.w3.org/XML/1998/namespace}id")
            yield {"section": heading}, pid, flat_text(element.itertext())
            return
        for child in element:
            if child.tag not in {"sub-article", "response", "ref-list"}:
                yield from section(child, heading)

    bodies = article.findall("./body") + article.findall("./front/article-meta/abstract")
    return data, [paragraph for body in bodies for paragraph in section(body)]


def pdf_pages(path):
    tool = shutil.which("pdftotext")
    if not tool:
        raise OSError("pdftotext is unavailable")
    run = subprocess.run([tool, "-layout", "-enc", "UTF-8", str(path), "-"],
                         capture_output=True, timeout=60)
    if run.returncode:
        raise OSError(run.stderr.decode("utf-8", errors="replace").strip().replace("\ufffd", "?")
                      or "pdftotext failed")
    pages = run.stdout.decode("utf-8").split("\f")
    return [(page, text.strip()) for page, text in enumerate(pages, 1) if text.strip()]


class Corpus:
    def __init__(self, index):
        self.index = index
        self.sources = {}
        self.aliases = defaultdict(set)
        self.roles = {}
        self.text_files = {}

    def warn(self, message):
        self.index["warnings"].append(message)

    def lookup(self, value):
        if not nonblank(value):
            return None
        matches = self.aliases[normalized_doi(value) or value.strip().casefold()]
        return next(iter(matches)) if len(matches) == 1 else None

    def associate(self, source, *values):
        for value in values:
            if nonblank(value):
                self.aliases[normalized_doi(value) or value.strip().casefold()].add(source["source_id"])

    def register(self, candidate, identity, record, confirmed=False, role=None):
        sid = self.lookup(identity.get("doi"))
        if sid is None and role:
            known = self.roles.get(role)
            own = identity.get("doi")
            if known and own and self.sources[known].get("doi") not in (None, own):
                self.warn(f"{role} identity differs from manifest at {record}. DOI kept separate.")
            else:
                sid = known
        if sid is None:
            found = self.lookup(candidate)
            if found and (not identity.get("doi") or self.sources[found].get("doi") in (None, identity["doi"])):
                sid = found
        if sid is None:
            sid = candidate or identity.get("doi") or Path(record).stem
            used = sid
            number = 2
            while used in self.sources:
                used = f"{sid}-{number}"
                number += 1
            sid = used
            self.sources[sid] = {"source_id": sid, "identity_confirmed": False,
                                 "metadata_origins": {}, "files": [], "paragraphs": {},
                                 "has_pdf_pages": False}
        source = self.sources[sid]
        source["identity_confirmed"] |= confirmed or bool(identity.get("doi"))
        if role:
            self.roles.setdefault(role, sid)
        for key, value in identity.items():
            if key not in source:
                source[key] = value
                source["metadata_origins"][key] = record
            elif source[key] != value:
                self.warn(f"{sid} metadata {key} differs in {record} and {source['metadata_origins'][key]}.")
        self.associate(source, sid, candidate, identity.get("doi"), identity.get("title"), role)
        return source

    def link(self, source, file):
        path = file["path"]
        name = Path(path).name
        if name not in {"corpus-manifest.json", "material.json"}:
            self.associate(source, path, name)
        if path not in source["files"]:
            source["files"].append(path)
        if source["source_id"] not in file["source_ids"]:
            file["source_ids"].append(source["source_id"])

    def add(self, source, file, pid, text, anchor, section=None, page=None):
        paragraphs = source["paragraphs"]
        if not pid:
            stem = Path(file["path"]).stem
            digest = hashlib.sha256(f"{file['path']}\n{text}".encode("utf-8")).hexdigest()[:12]
            pid = f"{anchor}:{stem}:{digest}"
        location = {"path": file["path"], "anchor_type": anchor}
        if page is not None:
            location["page"] = page
        current = paragraphs.get(pid)
        if current is None:
            paragraphs[pid] = {"paragraph_id": pid, "text": text, "section": section,
                               "locations": [location]}
        elif " ".join(current["text"].split()) == " ".join(text.split()):
            if location not in current["locations"]:
                current["locations"].append(location)
        else:
            variants = current.setdefault("variants", [])
            variant = {"text": text, "section": section, **location}
            if variant not in variants:
                variants.append(variant)
                self.warn(f"{source['source_id']}/{pid} text differs across records. See indexed variants.")
        self.link(source, file)
        source["has_pdf_pages"] |= page is not None

    def load_manifest(self, data, file):
        for i, entry in enumerate(manifest_entries(data)):
            chosen = identifier(entry)
            paths = list(file_strings(entry))
            names = {Path(path).name for path in paths}
            role = role_of(entry)
            if "primary-material.json" in names:
                role = "primary"
            elif names & {"secondary-material.json", "secondary-publisher.xml"}:
                role = "secondary"
            source = self.register(chosen, metadata(entry), file["path"], confirmed=True, role=role)
            self.link(source, file)
            self.associate(source, *(name for path in paths for name in (path, Path(path).name)))
            # Manifest order is only a fallback for unlabelled bundle entries.
            if role is None and i < 2:
                slot = ("primary", "secondary")[i]
                self.roles.setdefault(slot, source["source_id"])

    def load_json(self, data, file, role=None, aggregate=False):
        path = file["path"]
        source = None
        root = data if isinstance(data, dict) else {}
        own = identifier(root)
        root_meta = metadata(root)
        if aggregate:
            # Root metadata in the revised bundle belongs to the first paper.
            if root_meta or own:
                source = self.register(own, root_meta, path, role="primary")
                self.link(source, file)
        elif role or own or self.lookup(Path(path).name) or root_meta:
            source = self.register(own or self.lookup(Path(path).name), root_meta, path,
                                   confirmed=bool(role), role=role)
            self.link(source, file)
        rows = list(json_paragraphs(data, ignore_identity=aggregate))
        if not source and not aggregate and rows and not any(context.get("identity") or context.get("doi")
                                                               for context, _, _ in rows):
            source = self.register(None, root_meta, path)
        for ctx, pid, text in rows:
            token, doi = ctx.get("identity"), ctx.get("doi")
            sid = self.lookup(doi)
            if sid is None:
                candidate = self.lookup(token)
                if candidate and (not doi or self.sources[candidate].get("doi") in (None, doi)):
                    sid = candidate
            if aggregate and sid is None and not doi and pid:
                # A unique match can resolve an unlabelled row or an unfamiliar local alias.
                matching = [paper["source_id"] for paper in self.sources.values()
                            if pid in paper["paragraphs"] and
                            flat_text([text]) == flat_text([paper["paragraphs"][pid]["text"]])]
                sid = matching[0] if len(matching) == 1 else None
            if sid:
                owner = self.sources[sid]
                self.associate(owner, token)
            elif aggregate and self.index["bundle"] and not doi:
                self.warn(f"Unassigned paragraph {pid or '(no ID)'} excluded from {path}.")
                continue
            elif nonblank(token) or doi:
                owner = self.register(token, {"doi": doi} if doi else {}, path)
            elif source is not None and (not aggregate or not self.index["bundle"]):
                owner = source
            elif len(self.sources) == 1 and aggregate and not self.index["bundle"]:
                owner = next(iter(self.sources.values()))
            elif not self.sources and aggregate and not self.index["bundle"]:
                owner = self.register(None, root_meta, path)
            else:
                self.warn(f"Unassigned paragraph {pid or '(no ID)'} excluded from {path}.")
                continue
            anchor = ("jats" if self.index["bundle"] or role else "text") if pid else "text"
            self.add(owner, file, pid, text, anchor, ctx.get("section"))

    def load_other(self, path, file):
        name = path.name
        suffix = path.suffix.lower()
        if suffix == ".xml":
            data, paragraphs = xml_paper(path)
            role = "secondary" if name == "secondary-publisher.xml" else None
            sid = self.lookup(name)
            source = self.register(sid, metadata(data), file["path"], confirmed=bool(role), role=role)
            self.link(source, file)
            for ctx, pid, body in paragraphs:
                if body:
                    self.add(source, file, pid, body, "jats" if pid else "text", ctx.get("section"))
            return
        if suffix == ".pdf":
            pages = pdf_pages(path)
            if not pages:
                self.warn(f"No extractable PDF text in {path}. Pixel content was unexamined.")
                return
            text = "\n\n".join(body for _, body in pages)
        else:
            text = path.read_text(encoding="utf-8-sig")
            pages = []
            if not nonblank(text):
                self.warn(f"No usable text in {path}.")
                return
        whitespace_key = hashlib.sha256(flat_text([text]).encode("utf-8")).hexdigest()
        sid = self.lookup(name) or self.text_files.get(whitespace_key)
        source = self.register(sid, {}, file["path"])
        self.text_files[whitespace_key] = source["source_id"]
        self.link(source, file)
        for page, body in pages:
            self.add(source, file, f"pdf-page-{page}", body, "pdf_page", page=page)
        if not pages:
            heading = None
            for pos, block in enumerate(re.split(r"\n\s*\n", text), 1):
                lines = block.strip().splitlines()
                while lines and re.match(r"^#{1,6}\s+", lines[0]):
                    heading = lines.pop(0).lstrip("#").strip()
                body = "\n".join(lines).strip()
                if body:
                    digest = hashlib.sha256(file["path"].encode("utf-8")).hexdigest()[:8]
                    self.add(source, file, f"text:{path.stem}:{digest}:{pos}", body, "text", heading)


def prepare(args, work, out):
    index = {"case_id": None, "output_contract": {}, "inputs": {}, "files": [], "sources": [],
             "warnings": [], "errors": [], "missing": [], "task_path": None, "has_pdf_pages": False}
    corpus = Corpus(index)
    case = {}
    for kind, path in (("case", args.case_json), ("task", args.task_md)):
        if path is None:
            continue
        if not path.is_file():
            index["missing"].append(str(path))
            continue
        index["inputs"][kind] = {"path": str(path.resolve()), **fingerprint(path)}
        try:
            if kind == "case":
                case = read_json(path)
                if not isinstance(case, dict):
                    raise ValueError("case.json must contain an object")
                index["case_id"] = case.get("case_id")
                index["output_contract"] = case.get("output_contract", {})
            else:
                if contains_replacement(path.read_text(encoding="utf-8-sig")):
                    raise ValueError("U+FFFD in task.md")
                index["task_path"] = str(path.resolve())
        except (UnicodeError, ValueError) as exc:
            index["errors"].append(f"{path}: {exc}")
            if kind == "case":
                case = {}
    explicit = [Path(name) for name in args.input or []]
    if args.case_json is None:
        seed = explicit[0] if explicit else Path.cwd()
        index["case_id"] = seed.resolve().stem
    elif not case_id_valid(index["case_id"]):
        index["errors"].append("Missing or invalid case_id in case.json")
    if contains_replacement(case):
        index["errors"].append("U+FFFD in case.json")
    files, missing = discover(explicit, args.case_json, args.task_md, case)
    index["missing"] += sorted(missing)
    index["bundle"] = any(p.name in BUNDLE and p.name != "material.json" for p in files)

    def priority(path):
        ordered = (*BUNDLE[:3], "secondary-publisher.xml", "material.json")
        return ordered.index(path.name) if path.name in ordered else len(ordered)

    for path in sorted(files, key=lambda p: (priority(p), p)):
        try:
            file = {"path": str(path), **fingerprint(path), "source_ids": [], "status": "read"}
            index["files"].append(file)
        except OSError as exc:
            corpus.warn(f"Cannot fingerprint {path}: {exc}")
            continue
        try:
            if path.suffix.lower() == ".json":
                data = read_json(path)
                if contains_replacement(data):
                    raise ValueError("U+FFFD in JSON")
                if path.name == "corpus-manifest.json":
                    corpus.load_manifest(data, file)
                else:
                    role = {"primary-material.json": "primary", "secondary-material.json": "secondary"}.get(path.name)
                    corpus.load_json(data, file, role, path.name == "material.json" and index["bundle"])
            else:
                corpus.load_other(path, file)
        except (UnicodeError, json.JSONDecodeError, ValueError) as exc:
            index["errors"].append(f"{path}: {exc}")
            file["status"] = "invalid"
        except (OSError, ET.ParseError, subprocess.TimeoutExpired) as exc:
            corpus.warn(f"Could not parse {path}: {exc}")
            file["status"] = "unavailable"
    index["sources"] = list(corpus.sources.values())
    index["has_pdf_pages"] = any(s["has_pdf_pages"] for s in index["sources"])
    if contains_replacement(index):
        index["errors"].append("U+FFFD detected in extracted corpus or input metadata")
    usable = sum(len(source["paragraphs"]) for source in index["sources"])
    index["status"] = "partial" if usable else "refused"
    index["stage"] = "corpus_indexed" if usable else "input_unavailable"
    if index["missing"]:
        corpus.warn("Missing local input files: " + ", ".join(index["missing"]))
    if not usable:
        corpus.warn("No readable scientific paragraphs are available. Provide the actual source material.")
    for source in index["sources"]:
        if not source["paragraphs"]:
            corpus.warn(f"{source['source_id']} has identity metadata and no readable paragraphs.")
    index["warnings"] = list(dict.fromkeys(index["warnings"]))
    payload = json_text(index)
    identity = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    index["index_sha256"] = identity
    write(work / "corpus_index.json", json_text(index))
    checkpoint = out / "result.json"
    if checkpoint.exists() and not index["errors"]:
        try:
            previous = read_json(checkpoint)
            if previous.get("stage") == "graph_built" and previous.get("index_sha256") == identity:
                return index
        except (AttributeError, OSError, ValueError):
            pass
    base = {"case_id": index["case_id"], "status": index["status"], "stage": index["stage"],
            "index_sha256": identity, "sources": sources_summary(index), "queries": [],
            "merge_decisions": [], "non_merge_decisions": [], "change_records": [],
            "uncertainty": index["warnings"] + index["errors"],
            "warnings": index["warnings"], "errors": index["errors"]}
    available = {**base, "conflicts": [], "nodes": [], "edges": [], "inputs": index["inputs"],
                 "output_contract": index["output_contract"]}
    write(checkpoint, json_text(project_result(base, available, index["output_contract"]), compact=True))
    return index


def sources_summary(index):
    files = {file["path"]: file for file in index["files"]}
    return [{**{key: value for key, value in source.items()
                if key not in {"paragraphs", "files"}},
             "paragraph_count": len(source["paragraphs"]),
             "files": [files[path] for path in source["files"] if path in files]}
            for source in index["sources"]]


def summary(index):
    return {"case_id": index.get("case_id"), "status": index["status"], "stage": index["stage"],
            "has_pdf_pages": index["has_pdf_pages"],
            "sources": [{"source_id": source["source_id"], "title": source.get("title"),
                         "doi": source.get("doi"), "paragraph_count": len(source["paragraphs"]),
                         "sections": list(dict.fromkeys(p["section"] for p in source["paragraphs"].values()
                                                        if p["section"]))}
                        for source in index["sources"]],
            "missing": index["missing"], "warnings": index["warnings"], "errors": index["errors"]}


def retrieve(args, index):
    if args.list_sources:
        return sources_summary(index)
    if args.get:
        sid, pid = args.get
        for source in index["sources"]:
            if source["source_id"] == sid and pid in source["paragraphs"]:
                return {"source_id": sid, **source["paragraphs"][pid]}
        return {"status": "not_found", "source_id": sid, "paragraph_id": pid}
    if args.search is not None:
        needle = args.search.casefold()
        hits = []
        for source in index["sources"]:
            if args.source_id and args.source_id != source["source_id"]:
                continue
            for pid, row in source["paragraphs"].items():
                for text in [row["text"]] + [variant["text"] for variant in row.get("variants", [])]:
                    offset = text.casefold().find(needle)
                    if offset < 0:
                        continue
                    excerpt = text[max(0, offset - 100):offset + len(needle) + 150]
                    hits.append({"source_id": source["source_id"], "paragraph_id": pid,
                                 "section": row["section"], "excerpt": excerpt})
                    if len(hits) >= args.limit:
                        return hits
                    break
        return hits
    return summary(index)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case-json", type=Path)
    parser.add_argument("--task-md", type=Path)
    parser.add_argument("--input", nargs="+", metavar="PATH")
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--index", type=Path, help="Read an existing corpus index")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--list-sources", action="store_true")
    actions.add_argument("--summary", action="store_true")
    actions.add_argument("--search", metavar="KEYWORD")
    actions.add_argument("--get", nargs=2, metavar=("SOURCE_ID", "PARAGRAPH_ID"))
    parser.add_argument("--source-id", help="Restrict --search to one source")
    parser.add_argument("--limit", type=int, default=12)
    args = parser.parse_args()
    if args.limit < 1 or args.search == "":
        parser.error("Use a positive --limit and a nonempty keyword")
    if args.index and (args.case_json or args.task_md or args.input):
        parser.error("--index reads an existing index and cannot be combined with input flags")
    discovery = any((args.case_json, args.task_md, args.input)) or not (
        args.index or args.list_sources or args.summary or args.search or args.get)
    if not any((args.case_json, args.task_md, args.input)) and discovery:
        args.case_json, args.task_md = Path("/input/case.json"), Path("/input/task.md")
    harbor = args.case_json is not None or args.task_md is not None
    if harbor:
        root = (args.case_json or args.task_md).parent
        args.case_json = args.case_json or root / "case.json"
        args.task_md = args.task_md or root / "task.md"
    work = (args.work_dir or Path("/app/work" if harbor or not args.input else "work")).resolve()
    out = (args.out_dir or Path("/app/output" if harbor or not args.input else "output")).resolve()
    try:
        if discovery:
            work.mkdir(parents=True, exist_ok=True)
            out.mkdir(parents=True, exist_ok=True)
            with runtime_lock(work):
                index = prepare(args, work, out)
        else:
            index = read_json(args.index or work / "corpus_index.json")
        print(json_text(retrieve(args, index)), end="")
        return int(bool(index.get("errors") or contains_replacement(index)))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(json_text({"status": "error", "errors": [str(exc)]}), end="")
        return 1


if __name__ == "__main__":
    sys.exit(main())
