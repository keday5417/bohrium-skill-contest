"""Small Open Packaging Conventions layer for read-only and targeted PPTX operations."""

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


P = "http://schemas.openxmlformats.org/presentationml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
REL = "http://schemas.openxmlformats.org/package/2006/relationships"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
C = "http://schemas.openxmlformats.org/drawingml/2006/chart"
S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
NS = {"p": P, "a": A, "r": R, "pr": REL, "ct": CT, "c": C, "s": S, "mc": MC,
      "p14": "http://schemas.microsoft.com/office/powerpoint/2010/main",
      "a14": "http://schemas.microsoft.com/office/drawing/2010/main",
      "asvg": "http://schemas.microsoft.com/office/drawing/2016/SVG/main"}
for prefix, uri in NS.items():
    ET.register_namespace(prefix, uri)
NS["rel"] = REL

PPT_TYPE = "application/vnd.openxmlformats-officedocument.presentationml."
TYPES = "[Content_Types].xml"
RELS_TYPE = "application/vnd.openxmlformats-package.relationships+xml"
THEME_TYPE = "application/vnd.openxmlformats-officedocument.theme+xml"
RID = f"{{{R}}}id"
EMU, PT = 914400, 12700
TITLE = {"title", "ctrTitle"}
BODY = {"obj", "body", "subTitle"}
FOLIO = {"ftr", "dt", "sldNum", "hdr"}
DESIGN_TYPES = {PPT_TYPE + kind + "+xml" for kind in
                ("slideMaster", "slideLayout", "notesMaster", "handoutMaster", "tableStyles")}
DESIGN_TYPES |= {THEME_TYPE, "application/vnd.openxmlformats-officedocument.themeOverride+xml"}
DESIGN_LINKS = {"slideMaster", "notesMaster", "handoutMaster", "tableStyles", "font"}
SHAPE_TAGS = {"sp", "pic", "graphicFrame", "grpSp", "cxnSp", "contentPart"}
URI_SAFE = "/!$&'()+,-.;=@_~"


def q(tag):
    prefix, name = tag.split(":", 1)
    return f"{{{NS[prefix]}}}{name}"


def local(tag):
    return tag.rsplit("}", 1)[-1]


def node(tag, attrs=None, **kw):
    return ET.Element(q(tag), {key: str(value) for key, value in {**(attrs or {}), **kw}.items()})


def add(parent, tag, attrs=None, **kw):
    child = node(tag, attrs, **kw)
    parent.append(child)
    return child


def _reject_dtd(data):
    if re.search(br"<!\s*(?:DOCTYPE|ENTITY)\b", data.replace(b"\0", b""), re.I):
        raise ValueError("DTD and entity declarations in Office XML are unsupported")


def parse(data):
    _reject_dtd(data)
    return ET.fromstring(data)


def _declarations(data, first_only=False):
    declarations = {}
    for event, item in ET.iterparse(BytesIO(data), events=("start-ns", "start")):
        if event == "start":
            if first_only:
                break
        else:
            prefix, uri = item
            if prefix:
                declarations.setdefault(prefix, uri)
    return declarations


def xml(root, original=None):
    """Retain namespace aliases referenced only in MC Ignorable/Requires attributes."""
    result = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    if original is None:
        return result
    aliases = _declarations(original)
    used = _declarations(result, first_only=True)
    aliases = {prefix: uri for prefix, uri in aliases.items() if prefix not in used}
    if not aliases:
        return result
    # ET emits declarations only for qualified XML names, but OOXML also stores
    # prefixes in attribute values. Carry aliases over without mutating the tree.
    from xml.sax.saxutils import quoteattr
    attributes = "".join(f" xmlns:{name}={quoteattr(uri)}" for name, uri in aliases.items()).encode("utf-8")
    position = result.find(b"\n") + 1
    opening_name = re.match(br"<[^\s>/]+", result[position:])
    index = position + opening_name.end()
    return result[:index] + attributes + result[index:]


def digest(data):
    return sha256(data).hexdigest()


def rels_name(origin):
    if not origin:
        return "_rels/.rels"
    directory, filename = posixpath.split(origin)
    return posixpath.join(directory, "_rels", filename + ".rels")


def rels_origin(part):
    if part == "_rels/.rels":
        return ""
    directory, filename = posixpath.split(part)
    if posixpath.basename(directory) == "_rels" and filename.endswith(".rels"):
        return posixpath.join(posixpath.dirname(directory), filename[:-5])
    raise ValueError(f"Relationship part has invalid name: {part}")


def _safe_name(part):
    return (bool(part) and not part.startswith("/") and "\\" not in part and "\0" not in part
            and ".." not in part.split("/") and part not in {".", ".."}
            and part == posixpath.normpath(part))


def target_part(origin, target):
    uri = urlsplit(target)
    path = unquote(uri.path)
    if uri.scheme or uri.netloc or uri.query or "\\" in path or "\0" in path:
        raise ValueError(f"Invalid internal relationship {target!r} from {origin or '/'}")
    if not path and uri.fragment and origin:
        return origin
    combined = path.lstrip("/") if path.startswith("/") else posixpath.join(posixpath.dirname(origin), path)
    part = posixpath.normpath(combined)
    if not _safe_name(part):
        raise ValueError(f"Invalid or escaping relationship {target!r} from {origin or '/'}")
    return part


@dataclass(frozen=True)
class Relationship:
    kind: str
    target: str
    part: str | None
    external: bool
    uri: str


class Package:
    def __init__(self):
        self.parts = {}
        self.types = {}
        self._original_manifest = None
        self._defaults = {}
        self._overrides = {}
        self._rel_cache = {}

    @classmethod
    def read(cls, path):
        package = cls()
        with ZipFile(path) as archive:
            entries = [entry for entry in archive.infolist() if not entry.is_dir()]
            names = [entry.filename for entry in entries]
            if (len(entries) > 18000 or sum(entry.file_size for entry in entries) > 256 * 1024**2
                    or any(entry.file_size > 96 * 1024**2 for entry in entries)):
                raise ValueError("Expanded PPTX exceeds practical limits")
            if len({name.casefold() for name in names}) != len(names) or any(not _safe_name(name) for name in names):
                raise ValueError("ZIP contains duplicate or unsafe part names")
            package.parts = {entry.filename: archive.read(entry) for entry in entries}
        package._original_manifest = package.parts.pop(TYPES, None)
        if package._original_manifest is None:
            raise ValueError("Missing OPC content type manifest")
        root = parse(package._original_manifest)
        if root.tag != q("ct:Types"):
            raise ValueError("Invalid OPC content type manifest")
        for item in root:
            if item.tag == q("ct:Default"):
                key = item.get("Extension", "").casefold()
                entries = package._defaults
            elif item.tag == q("ct:Override"):
                raw = item.get("PartName", "")
                key = unquote(raw[1:]) if raw.startswith("/") else ""
                entries = package._overrides
            else:
                raise ValueError("Unsupported entry in OPC content type manifest")
            value = item.get("ContentType")
            if not key or not value or key in entries:
                raise ValueError(f"Invalid or duplicate content type entry: {key!r}")
            entries[key] = value
        package.types = {part: package.original_type(part) for part in package.parts}
        return package

    def original_type(self, part):
        extension = posixpath.splitext(part)[1][1:].casefold()
        if part == "_rels/.rels":
            extension = "rels"
        return self._overrides.get(part, self._defaults.get(extension))

    def root(self, part):
        return parse(self.parts[part])

    def put(self, part, data, content_type=None):
        if not _safe_name(part) or part == TYPES:
            raise ValueError(f"Invalid package part name {part!r}")
        content_type = content_type or self.types.get(part)
        if not content_type:
            raise ValueError(f"No content type for {part}")
        self.parts[part] = xml(data) if isinstance(data, ET.Element) else data
        self.types[part] = content_type
        if part.endswith(".rels"):
            self._rel_cache.pop(rels_origin(part), None)

    def remove(self, part):
        self.parts.pop(part, None)
        self.types.pop(part, None)
        if part.endswith(".rels"):
            self._rel_cache.pop(rels_origin(part), None)

    def rels(self, origin):
        if origin not in self._rel_cache:
            name = rels_name(origin)
            result = {}
            if name in self.parts:
                root = self.root(name)
                if root.tag != q("pr:Relationships"):
                    raise ValueError(f"Invalid relationship root in {name}")
                for item in root:
                    rid, uri, target = (item.get(key, "") for key in ("Id", "Type", "Target"))
                    mode = item.get("TargetMode", "Internal")
                    if (item.tag != q("pr:Relationship") or not rid or not uri or not target
                            or rid in result or mode not in {"Internal", "External"}):
                        raise ValueError(f"Invalid or duplicate relationship {rid!r} in {name}")
                    external = mode == "External"
                    part = None if external else target_part(origin, target)
                    result[rid] = Relationship(uri.rsplit("/", 1)[-1], target, part, external, uri)
            self._rel_cache[origin] = result
        return self._rel_cache[origin].copy()

    def links(self, origin, kind):
        return [rel.part for rel in self.rels(origin).values() if rel.kind == kind and not rel.external]

    def link(self, origin, kind, required=True):
        links = self.links(origin, kind)
        if not links and not required:
            return None
        if len(links) != 1 or links[0] not in self.parts:
            raise ValueError(f"Expected one valid {kind} relationship from {origin or '/'}")
        return links[0]

    def listed(self, part, root, path, kind):
        relationships = self.rels(part)
        items = []
        for element in root.findall(path, NS):
            rid = element.get(RID)
            link = relationships.get(rid)
            if link is None or link.kind != kind or link.external or link.part not in self.parts:
                raise ValueError(f"Invalid {kind} registration {rid!r} in {part}")
            items.append((element, rid, link.part))
        if len({name for _, _, name in items}) != len(items):
            raise ValueError(f"Duplicate registered {kind} parts in {part}")
        return items

    def write_rels(self, origin, records):
        name = rels_name(origin)
        if not records:
            self.remove(name)
            return
        root = node("pr:Relationships")
        for rid, rel in records.items():
            attributes = {"TargetMode": "External"} if rel.external else {}
            add(root, "pr:Relationship", Id=rid, Type=rel.uri, Target=rel.target, **attributes)
        self.put(name, xml(root), RELS_TYPE)

    def connect(self, origin, kind, part, rid=None, *, uri=None, replace=False):
        if not _safe_name(part):
            raise ValueError(f"Invalid package relationship destination {part!r}")
        records = self.rels(origin)
        if rid is None:
            if replace:
                candidates = [key for key, link in records.items() if link.kind == kind and not link.external]
                if len(candidates) != 1:
                    raise ValueError(f"Expected exactly one {kind} relationship for replacement")
                rid = candidates[0]
            else:
                index = 1
                while f"rId{index}" in records:
                    index += 1
                rid = f"rId{index}"
        if rid in records and not replace:
            raise ValueError(f"Relationship {rid} already exists in {origin or '/'}")
        target = posixpath.relpath(part, posixpath.dirname(origin) or ".")
        records[rid] = Relationship(kind, quote(target, safe=URI_SAFE), part, False, uri or f"{R}/{kind}")
        self.write_rels(origin, records)
        return rid

    def detach(self, origin, rid):
        records = self.rels(origin)
        if rid in records:
            del records[rid]
            self.write_rels(origin, records)

    def next_name(self, directory, stem, suffix="xml"):
        index = 1
        while f"{directory}/{stem}{index}.{suffix}" in self.parts:
            index += 1
        return f"{directory}/{stem}{index}.{suffix}"

    def closure(self, roots):
        pending = list(roots)
        seen = set()
        while pending:
            part = pending.pop()
            if part in seen:
                continue
            if part and part not in self.parts:
                raise ValueError(f"Missing linked part {part}")
            if part:
                seen.add(part)
            sidecar = rels_name(part)
            if sidecar in self.parts:
                seen.add(sidecar)
                pending.extend(rel.part for rel in self.rels(part).values() if not rel.external)
        return seen

    def manifest(self):
        overrides = {part: kind for part, kind in self._overrides.items()
                     if part in self.parts}
        defaults = dict(self._defaults)
        defaults.setdefault("rels", RELS_TYPE)
        for part, kind in self.types.items():
            if not kind:
                raise ValueError(f"No content type for {part}")
            extension = posixpath.splitext(part)[1][1:].casefold()
            if part == "_rels/.rels":
                extension = "rels"
            if part in overrides or defaults.get(extension) != kind:
                overrides[part] = kind
        if self._original_manifest is not None and overrides == self._overrides and defaults == self._defaults:
            return self._original_manifest
        root = node("ct:Types")
        for ext, kind in sorted(defaults.items()):
            add(root, "ct:Default", Extension=ext, ContentType=kind)
        for part, kind in sorted(overrides.items()):
            add(root, "ct:Override", PartName="/" + quote(part, safe=URI_SAFE), ContentType=kind)
        return xml(root)

    def write(self, destination):
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=destination.parent, prefix=".p03-", delete=False) as handle:
            temporary = Path(handle.name)
        try:
            with ZipFile(temporary, "w", ZIP_DEFLATED) as archive:
                for part, data in sorted({**self.parts, TYPES: self.manifest()}.items()):
                    entry = ZipInfo(part)
                    entry.compress_type = ZIP_DEFLATED
                    archive.writestr(entry, data)
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)


def shape_tree(root):
    tree = root.find("p:cSld/p:spTree", NS)
    if tree is None:
        raise ValueError(f"Missing shape tree in {local(root.tag)}")
    return tree


def shapes(root):
    return [shape for shape in shape_tree(root) if local(shape.tag) in SHAPE_TAGS]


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
        xfrm = shape.find(path, NS)
        if xfrm is not None:
            return xfrm
    return None


def bounds(shape):
    xfrm = transform(shape)
    if xfrm is None:
        return None
    off, extent = xfrm.find("a:off", NS), xfrm.find("a:ext", NS)
    if off is None or extent is None:
        return None
    return tuple(int(value) for value in (off.attrib["x"], off.attrib["y"], extent.attrib["cx"], extent.attrib["cy"]))


def paragraphs(body):
    if body is None:
        return []
    lines = []
    for paragraph in body.findall("a:p", NS):
        text = []
        for child in paragraph:
            if child.tag == q("a:br"):
                text.append("\n")
            elif child.tag in {q("a:r"), q("a:fld")}:
                text.append(child.findtext("a:t", "", NS))
        lines.append("".join(text))
    return lines


def ph_items(root):
    return [(attrs, shape) for shape in shapes(root) if (attrs := placeholder(shape)) is not None]


def master_placeholder(ph, master):
    kind = ph_type(ph)
    kinds = [kind]
    if kind in TITLE:
        kinds.extend(sorted(TITLE - {kind}))
    if kind in BODY | {"pic", "tbl", "chart", "dgm", "media"}:
        kinds.extend(("body", "obj"))
    options = ph_items(master)
    for candidate in kinds:
        result = next((shape for attrs, shape in options if ph_type(attrs) == candidate), None)
        if result is not None:
            return result
    return None


def layout_placeholder(ph, layout):
    options = [(attrs, shape) for attrs, shape in ph_items(layout) if ph_idx(attrs) == ph_idx(ph)]
    if options:
        return next((shape for attrs, shape in options if ph_type(attrs) == ph_type(ph)), options[0][1])
    return None


def color_mapping(master, layout=None):
    base = master.find("p:clrMap", NS)
    mapping = {} if base is None else base.attrib.copy()
    if layout is not None:
        override = layout.find("p:clrMapOvr/a:overrideClrMapping", NS)
        if override is not None:
            mapping.update(override.attrib)
    return mapping


def theme_info(root):
    palette, fonts = {}, {}
    for item in root.findall("a:themeElements/a:clrScheme/*", NS):
        if len(item):
            palette[local(item.tag)] = item[0].get("lastClr") or item[0].get("val")
    for role in ("majorFont", "minorFont"):
        fonts[role] = {font.get("script") or local(font.tag): font.attrib["typeface"]
                       for font in root.findall(f"a:themeElements/a:fontScheme/a:{role}/*", NS)
                       if font.get("typeface")}
    return {"name": root.get("name", ""), "palette": palette, "fonts": fonts}


class Deck:
    def __init__(self, package):
        self.package = package
        self.part = package.link("", "officeDocument")
        self.root = package.root(self.part)
        if self.root.tag != q("p:presentation"):
            raise ValueError("Expected a Transitional PresentationML document")
        dims = self.root.find("p:sldSz", NS)
        self.size = (9144000, 6858000) if dims is None else (int(dims.attrib["cx"]), int(dims.attrib["cy"]))
        if min(self.size) <= 0:
            raise ValueError("Presentation dimensions must be positive")
        self.masters = []
        self.themes = {}
        self.layouts = {}
        for _, _, part in package.listed(self.part, self.root, "p:sldMasterIdLst/p:sldMasterId", "slideMaster"):
            self.masters.append(part)
            master = package.root(part)
            if master.tag != q("p:sldMaster"):
                raise ValueError(f"Invalid slide master root in {part}")
            theme = package.link(part, "theme")
            self.themes[part] = theme
            registered = package.listed(part, master, "p:sldLayoutIdLst/p:sldLayoutId", "slideLayout")
            for _, _, name in registered:
                if name in self.layouts or package.link(name, "slideMaster") != part:
                    raise ValueError(f"Inconsistent master/layout registration: {name}")
                layout = package.root(name)
                common = layout.find("p:cSld", NS)
                self.layouts[name] = {
                    "layout_id": name, "name": common.get("name", "") if common is not None else "",
                    "type": layout.get("type", "cust"), "match_name": layout.get("matchingName", ""),
                    "master": part, "theme": theme, "xml": layout, "master_xml": master,
                    "color_mapping": color_mapping(master, layout),
                }
        if not self.masters or not self.layouts:
            raise ValueError("Presentation requires registered slide masters and layouts")
        self.records, self.ordered = [], []
        ids, presentation_ids = set(), set()
        listed = package.listed(self.part, self.root, "p:sldIdLst/p:sldId", "slide")
        for index, (element, rid, part) in enumerate(listed, 1):
            presentation_id = int(element.attrib["id"])
            if presentation_id in presentation_ids:
                raise ValueError(f"Duplicate slide numeric ID: {presentation_id}")
            presentation_ids.add(presentation_id)
            page = package.root(part)
            if page.tag != q("p:sld"):
                raise ValueError(f"Invalid slide root in {part}")
            common = page.find("p:cSld", NS)
            name = common.get("name", "") if common is not None else ""
            slide_id = name[4:] if name.startswith("P03:") else ""
            if not slide_id or slide_id in ids:
                slide_id = f"slide-{presentation_id}"
            if slide_id in ids:
                raise ValueError(f"Duplicate stable slide ID: {slide_id}")
            ids.add(slide_id)
            self.ordered.append(part)
            self.records.append({
                "slide_id": slide_id, "slide_number": index, "part": part, "slide_part": part,
                "presentation_id": presentation_id, "relationship_id": rid,
                "layout": self.slide_layout(part)["layout_id"],
                "notes_part": package.link(part, "notesSlide", required=False),
            })

    def slide_layout(self, slide):
        name = self.package.link(slide, "slideLayout")
        if name not in self.layouts:
            raise ValueError(f"Slide uses an unregistered layout: {name}")
        return self.layouts[name]

    def template_graph(self):
        roots = [rel.part for rel in self.package.rels(self.part).values()
                 if rel.kind in DESIGN_LINKS and not rel.external]
        graph = self.package.closure(roots)
        if set(self.ordered) & graph:
            raise ValueError("Template design unexpectedly links to sample slide content")
        return graph

    def design_parts(self):
        roots = {part for part, kind in self.package.types.items() if kind in DESIGN_TYPES}
        return self.package.closure(roots) | self.template_graph()
