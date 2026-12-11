"""Minimal Open Packaging Conventions and PresentationML relationship inspection."""

from dataclasses import dataclass
import hashlib
import posixpath
import re
from pathlib import Path
import tempfile
from urllib.parse import quote, unquote, urlsplit
from xml.etree import ElementTree as ET
import zipfile


NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "pr": "http://schemas.openxmlformats.org/package/2006/relationships",
    "ct": "http://schemas.openxmlformats.org/package/2006/content-types",
    "c": "http://schemas.openxmlformats.org/drawingml/2006/chart",
    "asvg": "http://schemas.microsoft.com/office/drawing/2016/SVG/main",
    "mc": "http://schemas.openxmlformats.org/markup-compatibility/2006",
}
for prefix, uri in NS.items():
    ET.register_namespace(prefix, uri)

PPT_TYPE = "application/vnd.openxmlformats-officedocument.presentationml."
TYPES = "[Content_Types].xml"
RID = "{" + NS["r"] + "}id"
EMU, PT = 914400, 12700
TITLE = {"title", "ctrTitle"}
BODY = {"body", "obj", "subTitle"}
FOLIO = {"ftr", "sldNum", "dt", "hdr"}
DESIGN = {"slideMaster", "slideLayout", "theme", "themeOverride", "notesMaster", "handoutMaster"}
PART_TYPE = {
    "slideMaster": PPT_TYPE + "slideMaster+xml",
    "slideLayout": PPT_TYPE + "slideLayout+xml",
    "notesMaster": PPT_TYPE + "notesMaster+xml",
    "handoutMaster": PPT_TYPE + "handoutMaster+xml",
    "theme": "application/vnd.openxmlformats-officedocument.theme+xml",
    "themeOverride": "application/vnd.openxmlformats-officedocument.themeOverride+xml",
}


def q(name):
    prefix, tag = name.split(":")
    return f"{{{NS[prefix]}}}{tag}"


def local(tag):
    return tag.rsplit("}", 1)[-1]


def node(tag, **attrs):
    return ET.Element(q(tag), {key: str(value) for key, value in attrs.items()})


def add(parent, tag, **attrs):
    child = node(tag, **attrs)
    parent.append(child)
    return child


def xml(root):
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def parse(data):
    if re.search(br"<!\s*(?:DOCTYPE|ENTITY)\b", data.replace(b"\x00", b""), re.I):
        raise ValueError("DTD and entity declarations in XML are unsupported")
    return ET.fromstring(data)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def rels_name(part):
    if not part:
        return "_rels/.rels"
    directory, filename = posixpath.split(part)
    return posixpath.join(directory, "_rels", filename + ".rels")


def target_part(origin, target):
    uri = urlsplit(target)
    path = unquote(uri.path)
    if uri.scheme or uri.netloc or uri.query or not path or "\\" in path or "\x00" in path:
        raise ValueError(f"Invalid internal target {target!r} from {origin}")
    if path.startswith("/"):
        result = posixpath.normpath(path.lstrip("/"))
    else:
        result = posixpath.normpath(posixpath.join(posixpath.dirname(origin), path))
    if result in {".", ".."} or result.startswith("../"):
        raise ValueError(f"Internal target leaves the package: {target!r}")
    return result


@dataclass(frozen=True)
class Rel:
    kind: str
    target: str
    part: str
    external: bool
    uri: str


class Package:
    def __init__(self):
        self.parts = {}
        self.types = {}
        self.rel_cache = {}

    @classmethod
    def read(cls, path):
        pack = cls()
        with zipfile.ZipFile(path) as archive:
            entries = [entry for entry in archive.infolist() if not entry.is_dir()]
            names = [entry.filename for entry in entries]
            if (len(entries) > 18000 or sum(entry.file_size for entry in entries) > 256 * 1024**2
                    or any(entry.file_size > 96 * 1024**2 for entry in entries)):
                raise ValueError("PPTX exceeds expanded package limits")
            if len({name.casefold() for name in names}) != len(names) or any(
                name.startswith("/") or "\\" in name or "\x00" in name or ".." in name.split("/")
                or name != posixpath.normpath(name) for name in names
            ):
                raise ValueError("Duplicate or unsafe package part names")
            pack.parts = {entry.filename: archive.read(entry) for entry in entries}
        if TYPES not in pack.parts:
            raise ValueError("Missing OPC content type manifest")
        types = parse(pack.parts.pop(TYPES))
        defaults = {entry.get("Extension", "").casefold(): entry.get("ContentType")
                    for entry in types if entry.tag == q("ct:Default")}
        overrides = {unquote(entry.get("PartName", "")).lstrip("/"): entry.get("ContentType")
                     for entry in types if entry.tag == q("ct:Override")}
        pack.types = {name: overrides.get(name, defaults.get(posixpath.splitext(name)[1][1:].casefold()))
                      for name in pack.parts}
        return pack

    def root(self, part):
        return parse(self.parts[part])

    def put(self, part, data, content_type):
        if not content_type:
            raise ValueError(f"Missing content type for {part}")
        self.parts[part] = data
        self.types[part] = content_type

    def rels(self, origin):
        if origin not in self.rel_cache:
            result = {}
            name = rels_name(origin)
            if name in self.parts:
                for item in self.root(name):
                    rid, uri, target = (item.attrib[key] for key in ("Id", "Type", "Target"))
                    if item.tag != q("pr:Relationship") or rid in result:
                        raise ValueError(f"Invalid or duplicate relationship {rid} in {name}")
                    external = item.get("TargetMode") == "External"
                    result[rid] = Rel(uri.rsplit("/", 1)[-1], target,
                                      "" if external else target_part(origin, target), external, uri)
            self.rel_cache[origin] = result
        return self.rel_cache[origin]

    def links(self, origin, kind):
        return [rel.part for rel in self.rels(origin).values() if rel.kind == kind and not rel.external]

    def link(self, origin, kind, required=True):
        links = self.links(origin, kind)
        if not links and not required:
            return None
        if len(links) != 1 or links[0] not in self.parts:
            raise ValueError(f"Expected one valid {kind} relationship from {origin or 'package root'}")
        return links[0]

    def listed(self, part, root, path, kind):
        result = []
        for child in root.findall(path, NS):
            rid = child.get(RID)
            rel = self.rels(part).get(rid)
            if not rel or rel.kind != kind or rel.external or rel.part not in self.parts:
                raise ValueError(f"Invalid {kind} entry {rid} in {part}")
            result.append((rid, rel.part))
        if len({name for _, name in result}) != len(result):
            raise ValueError(f"Duplicate {kind} entries in {part}")
        return result

    def write_rels(self, origin, records):
        name = rels_name(origin)
        if not records:
            self.parts.pop(name, None)
            self.types.pop(name, None)
        else:
            root = node("pr:Relationships")
            for rid, rel in records.items():
                attrs = {"TargetMode": "External"} if rel.external else {}
                add(root, "pr:Relationship", Id=rid, Type=rel.uri, Target=rel.target, **attrs)
            self.put(name, xml(root), "application/vnd.openxmlformats-package.relationships+xml")
        self.rel_cache.pop(origin, None)

    def connect(self, origin, kind, part, rid=None, *, uri=None):
        records = self.rels(origin).copy()
        if rid is None:
            index = 1
            while f"rId{index}" in records:
                index += 1
            rid = f"rId{index}"
        if rid in records:
            raise ValueError(f"Relationship {rid} already exists in {origin}")
        path = posixpath.relpath(part, posixpath.dirname(origin) or ".")
        records[rid] = Rel(kind, quote(path, safe="/!$&'()+,-.;=@_~"), part, False,
                           uri or f"{NS['r']}/{kind}")
        self.write_rels(origin, records)
        return rid

    def closure(self, roots):
        pending = list(roots)
        seen = set()
        while pending:
            part = pending.pop()
            if part in seen:
                continue
            if part not in self.parts:
                raise ValueError(f"Missing linked part {part}")
            seen.add(part)
            sidecar = rels_name(part)
            if sidecar in self.parts:
                seen.add(sidecar)
                pending.extend(rel.part for rel in self.rels(part).values() if not rel.external)
        return seen

    def write(self, destination):
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        types = node("ct:Types")
        add(types, "ct:Default", Extension="rels",
            ContentType="application/vnd.openxmlformats-package.relationships+xml")
        for part in sorted(self.parts):
            if not part.endswith(".rels"):
                add(types, "ct:Override", PartName="/" + quote(part, safe="/!$&'()+,-.;=@_~"),
                    ContentType=self.types[part])
        with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".p02-", delete=False) as handle:
            temp = Path(handle.name)
        try:
            with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as archive:
                for part, data in sorted({**self.parts, TYPES: xml(types)}.items()):
                    entry = zipfile.ZipInfo(part)
                    entry.compress_type = zipfile.ZIP_DEFLATED
                    archive.writestr(entry, data)
            temp.replace(destination)
        finally:
            temp.unlink(missing_ok=True)


def shapes(root):
    tree = root.find("p:cSld/p:spTree", NS)
    if tree is None:
        raise ValueError(f"Missing shape tree in {local(root.tag)}")
    return [child for child in tree if local(child.tag) not in {"nvGrpSpPr", "grpSpPr", "extLst"}]


def shape_props(shape):
    return shape.find("./*/p:cNvPr", NS)


def placeholder(shape):
    ph = shape.find("./*/p:nvPr/p:ph", NS)
    return None if ph is None else ph.attrib.copy()


def ph_type(ph):
    return ph.get("type", "obj")


def ph_idx(ph):
    return int(ph.get("idx", "0"))


def transform(shape):
    for path in ("p:spPr/a:xfrm", "p:xfrm", "p:grpSpPr/a:xfrm"):
        found = shape.find(path, NS)
        if found is not None:
            return found
    return None


def bounds(shape):
    xf = transform(shape)
    if xf is not None:
        off, ext = xf.find("a:off", NS), xf.find("a:ext", NS)
        if off is not None and ext is not None:
            return tuple(int(value) for value in (off.get("x", "0"), off.get("y", "0"),
                                                  ext.get("cx", "0"), ext.get("cy", "0")))
    return None


def paragraphs(body):
    if body is None:
        return []
    result = []
    for para in body.findall("a:p", NS):
        text = []
        for run in para:
            if run.tag == q("a:br"):
                text.append("\n")
            elif run.tag in {q("a:r"), q("a:fld")}:
                text.append(run.findtext("a:t", "", NS))
        result.append("".join(text))
    return result


def ph_items(root):
    return [(ph, shape) for shape in shapes(root) if (ph := placeholder(shape)) is not None]


def master_placeholder(ph, master):
    kind = ph_type(ph)
    # The layout-to-master match is by placeholder type. Object-like placeholders use body style.
    candidates = [kind]
    if kind in TITLE:
        candidates.extend(sorted(TITLE - {kind}))
    elif kind in BODY | {"pic", "tbl", "chart", "dgm", "media", "clipArt"}:
        candidates.extend(["body", "obj"])
    items = ph_items(master)
    for desired in candidates:
        matches = [(attrs, shape) for attrs, shape in items if ph_type(attrs) == desired]
        if matches:
            return next((shape for attrs, shape in matches if ph_idx(attrs) == ph_idx(ph)), matches[0][1])
    return None


def layout_placeholder(ph, layout):
    items = [(attrs, shape) for attrs, shape in ph_items(layout) if ph_idx(attrs) == ph_idx(ph)]
    if not items:
        return None
    return next((shape for attrs, shape in items if ph_type(attrs) == ph_type(ph)), items[0][1])


def color_mapping(master, layout=None):
    base = master.find("p:clrMap", NS)
    result = {} if base is None else base.attrib.copy()
    if layout is not None:
        override = layout.find("p:clrMapOvr/a:overrideClrMapping", NS)
        if override is not None:
            result.update(override.attrib)
    return result


def theme_info(root):
    palette, fonts = {}, {}
    for entry in root.findall("a:themeElements/a:clrScheme/*", NS):
        if len(entry):
            palette[local(entry.tag)] = entry[0].get("lastClr") or entry[0].get("val")
    for kind in ("majorFont", "minorFont"):
        fonts[kind] = {}
        for font in root.findall(f"a:themeElements/a:fontScheme/a:{kind}/*", NS):
            if font.get("typeface"):
                fonts[kind][font.get("script") or local(font.tag)] = font.get("typeface")
    return {"name": root.get("name", ""), "palette": palette, "fonts": fonts}


class Deck:
    def __init__(self, package):
        self.package = package
        self.part = package.link("", "officeDocument")
        self.root = package.root(self.part)
        if self.root.tag != q("p:presentation"):
            raise ValueError("Expected a transitional PresentationML presentation")
        size = self.root.find("p:sldSz", NS)
        self.size = (9144000, 6858000) if size is None else (int(size.attrib["cx"]), int(size.attrib["cy"]))
        if min(self.size) < EMU or max(self.size) > 56 * EMU:
            raise ValueError("Unsupported presentation dimensions")
        self.ordered = [part for _, part in package.listed(self.part, self.root, "p:sldIdLst/p:sldId", "slide")]
        self.masters = [part for _, part in package.listed(
            self.part, self.root, "p:sldMasterIdLst/p:sldMasterId", "slideMaster"
        )]
        self.layouts = {}
        self.themes = {}
        if not self.masters:
            raise ValueError("Presentation has no registered slide master")
        for part in self.masters:
            self.themes[part] = package.link(part, "theme")
            master = package.root(part)
            for _, layout_part in package.listed(part, master, "p:sldLayoutIdLst/p:sldLayoutId", "slideLayout"):
                if layout_part in self.layouts or package.link(layout_part, "slideMaster") != part:
                    raise ValueError(f"Inconsistent master/layout chain: {layout_part}")
                layout = package.root(layout_part)
                common = layout.find("p:cSld", NS)
                self.layouts[layout_part] = {
                    "layout_id": layout_part, "name": common.get("name", "") if common is not None else "",
                    "match_name": layout.get("matchingName", ""), "type": layout.get("type", "cust"),
                    "master": part, "theme": self.themes[part], "xml": layout, "master_xml": master,
                    "color_mapping": color_mapping(master, layout),
                }
        if not self.layouts:
            raise ValueError("Presentation has no registered slide layout")

    def slide_layout(self, slide):
        part = self.package.link(slide, "slideLayout")
        if part not in self.layouts:
            raise ValueError(f"{slide} uses an unregistered layout {part}")
        return self.layouts[part]

    def design_parts(self):
        return {name for name, kind in self.package.types.items() if kind in PART_TYPE.values()}

    def template_graph(self):
        allow = {"slideMaster", "notesMaster", "handoutMaster", "tableStyles", "font"}
        roots = [rel.part for rel in self.package.rels(self.part).values()
                 if not rel.external and rel.kind in allow and (rel.kind != "slideMaster" or rel.part in self.masters)]
        graph = self.package.closure(roots)
        if set(self.ordered) & graph or any(self.package.types[name] == PPT_TYPE + "slide+xml" for name in graph):
            raise ValueError("A template design part links to sample slide content")
        return graph
