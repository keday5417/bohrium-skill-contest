"""Minimal Open Packaging Conventions for the P04 PresentationML pipeline."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import posixpath
import re
from tempfile import NamedTemporaryFile
from urllib.parse import quote, unquote, urlsplit
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

O = "http://schemas.openxmlformats.org/"
NS = {
    "p": O + "presentationml/2006/main",
    "a": O + "drawingml/2006/main",
    "c": O + "drawingml/2006/chart",
    "r": O + "officeDocument/2006/relationships",
    "rel": O + "package/2006/relationships",
    "ct": O + "package/2006/content-types",
    "s": O + "spreadsheetml/2006/main",
    "mc": O + "markup-compatibility/2006",
    "a14": "http://schemas.microsoft.com/office/drawing/2010/main",
    "m": O + "officeDocument/2006/math",
}
for prefix, uri in NS.items():
    ET.register_namespace(prefix, uri)

PPT = "application/vnd.openxmlformats-officedocument.presentationml."
TEAM_THEME = "application/vnd.openxmlformats-officedocument.theme+xml"
REL_TYPE = "application/vnd.openxmlformats-package.relationships+xml"
MANIFEST = "[Content_Types].xml"
PRESENTATION = "ppt/presentation.xml"
URI_SAFE = "/!$&'()+,-.;=@_~"


def q(name):
    prefix, local = name.split(":")
    return "{" + NS[prefix] + "}" + local


def node(tag, attrs=None, **kwargs):
    return ET.Element(q(tag), {key: str(value) for key, value in {**(attrs or {}), **kwargs}.items()})


def add(parent, tag, attrs=None, **kwargs):
    child = node(tag, attrs, **kwargs)
    parent.append(child)
    return child


def parse(data):
    if re.search(br"<!\s*(?:DOCTYPE|ENTITY)\b", data.replace(b"\0", b""), re.I):
        raise ValueError("Unsupported DTD/entity in package XML")
    return ET.fromstring(data)


def xml(element):
    return ET.tostring(element, encoding="utf-8", xml_declaration=True)


def rel_path(part):
    if not part:
        return "_rels/.rels"
    directory, filename = posixpath.split(part)
    return posixpath.join(directory, "_rels", filename + ".rels")


def valid_name(name):
    return (bool(name) and not name.startswith("/") and "\\" not in name and "\0" not in name
            and name == posixpath.normpath(name) and not any(value in {"", ".", ".."} for value in name.split("/")))


def resolve_target(origin, value):
    uri = urlsplit(value)
    path = unquote(uri.path)
    if uri.scheme or uri.netloc or uri.query or "\\" in path or "\0" in path:
        raise ValueError(f"Invalid internal relationship from {origin}: {value!r}")
    if not path and uri.fragment and origin:
        return origin
    result = posixpath.normpath(path[1:] if path.startswith("/") else posixpath.join(posixpath.dirname(origin), path))
    if not valid_name(result):
        raise ValueError(f"Invalid internal relationship from {origin}: {value!r}")
    return result


@dataclass(frozen=True)
class Relation:
    kind: str
    uri: str
    target: str
    part: str | None = None


class Package:
    def __init__(self):
        self.parts = {}
        self.types = {}
        self.defaults = {"rels": REL_TYPE}

    @classmethod
    def read(cls, source):
        package = cls()
        with ZipFile(source) as archive:
            members = [entry for entry in archive.infolist() if not entry.is_dir()]
            names = [entry.filename for entry in members]
            if (len(names) > 18000 or sum(entry.file_size for entry in members) > 240 * 1024**2
                    or any(entry.file_size > 96 * 1024**2 for entry in members)):
                raise ValueError("Expanded Office package exceeds read limits")
            if len({name.casefold() for name in names}) != len(names) or any(not valid_name(name) for name in names):
                raise ValueError("Office archive has unsafe or duplicate paths")
            package.parts = {entry.filename: archive.read(entry) for entry in members}
        root = parse(package.parts.pop(MANIFEST))
        if root.tag != q("ct:Types"):
            raise ValueError("Missing Office content type manifest")
        overrides = {}
        package.defaults.clear()
        for item in root:
            if item.tag == q("ct:Override"):
                key, index = unquote(item.get("PartName", "")).lstrip("/"), overrides
            elif item.tag == q("ct:Default"):
                key, index = item.get("Extension", "").casefold(), package.defaults
            else:
                raise ValueError("Unexpected Office content type declaration")
            value = item.get("ContentType")
            if not key or not value or key in index:
                raise ValueError("Invalid or duplicate Office content type declaration")
            index[key] = value
        for part in package.parts:
            package.types[part] = overrides.get(part, package.defaults.get(cls.extension(part)))
        return package

    @staticmethod
    def extension(part):
        return "rels" if part == rel_path("") else posixpath.splitext(part)[1][1:].casefold()

    def root(self, part):
        return parse(self.parts[part])

    def put(self, part, data, content_type):
        self.parts[part] = xml(data) if isinstance(data, ET.Element) else data
        self.types[part] = content_type

    def relationships(self, part):
        if rel_path(part) not in self.parts:
            return {}
        root = self.root(rel_path(part))
        if root.tag != q("rel:Relationships"):
            raise ValueError(f"Invalid relationship root for {part or '/'}")
        links = {}
        for child in root:
            rid, uri, target = (child.get(attr) for attr in ("Id", "Type", "Target"))
            mode = child.get("TargetMode", "Internal")
            if (child.tag != q("rel:Relationship") or not all((rid, uri, target)) or rid in links
                    or mode not in {"Internal", "External"}):
                raise ValueError(f"Invalid or duplicate relationship on {part or '/'}")
            links[rid] = Relation(uri.rsplit("/", 1)[-1], uri, target,
                                  None if mode == "External" else resolve_target(part, target))
        return links

    def link(self, part, kind, *, optional=False):
        matches = [item.part for item in self.relationships(part).values() if item.kind == kind and item.part]
        if len(matches) == 1 and matches[0] in self.parts:
            return matches[0]
        if optional and not matches:
            return None
        raise ValueError(f"Expected one valid {kind} relationship from {part or '/'}")

    def listed(self, part, root, path, kind):
        links = self.relationships(part)
        records = []
        for element in root.findall(path, NS):
            rid = element.get(q("r:id"))
            item = links.get(rid)
            if item is None or item.kind != kind or item.part not in self.parts:
                raise ValueError(f"Invalid registered {kind} relationship {rid!r} on {part}")
            records.append((element, rid, item.part))
        if len({target for _, _, target in records}) != len(records):
            raise ValueError(f"Duplicate registered {kind} on {part}")
        return records

    def write_rels(self, part, records):
        root = node("rel:Relationships")
        for rid, relation in records.items():
            add(root, "rel:Relationship", {"TargetMode": "External"} if relation.part is None else {},
                Id=rid, Type=relation.uri, Target=relation.target)
        self.put(rel_path(part), root, REL_TYPE)

    def connect(self, origin, kind, target):
        records = self.relationships(origin)
        ordinal = 1
        while f"rId{ordinal}" in records:
            ordinal += 1
        rid = f"rId{ordinal}"
        relative = posixpath.relpath(target, posixpath.dirname(origin) or ".")
        records[rid] = Relation(kind, NS["r"] + "/" + kind, quote(relative, safe=URI_SAFE), target)
        self.write_rels(origin, records)
        return rid

    def closure(self, roots):
        seen = set()
        pending = list(roots)
        while pending:
            part = pending.pop()
            if part in seen:
                continue
            if part:
                if part not in self.parts:
                    raise ValueError(f"Missing relationship target {part}")
                seen.add(part)
            sidecar = rel_path(part)
            if sidecar in self.parts:
                seen.add(sidecar)
                pending.extend(link.part for link in self.relationships(part).values() if link.part)
        return seen

    def new_path(self, directory, stem, suffix="xml"):
        ordinal = 1
        while f"{directory}/{stem}{ordinal}.{suffix}" in self.parts:
            ordinal += 1
        return f"{directory}/{stem}{ordinal}.{suffix}"

    def manifest(self):
        root = node("ct:Types")
        for extension, content_type in sorted(self.defaults.items()):
            add(root, "ct:Default", Extension=extension, ContentType=content_type)
        for name in sorted(self.parts):
            content_type = self.types[name]
            if not content_type:
                raise ValueError(f"Missing content type for {name}")
            if content_type != self.defaults.get(self.extension(name)):
                add(root, "ct:Override", PartName="/" + quote(name, safe=URI_SAFE), ContentType=content_type)
        return xml(root)

    def _write(self, target):
        if self.closure([""]) != set(self.parts):
            raise ValueError("Unreachable OPC part")
        with ZipFile(target, "w", ZIP_DEFLATED) as archive:
            for name, data in sorted({**self.parts, MANIFEST: self.manifest()}.items()):
                entry = ZipInfo(name)
                entry.compress_type = ZIP_DEFLATED
                archive.writestr(entry, data)

    def as_bytes(self):
        target = BytesIO()
        self._write(target)
        return target.getvalue()

    def write(self, destination):
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=destination.parent, prefix=".p04-", delete=False) as handle:
            temporary = Path(handle.name)
        try:
            self._write(temporary)
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)


def digest(data):
    return sha256(data).hexdigest()
