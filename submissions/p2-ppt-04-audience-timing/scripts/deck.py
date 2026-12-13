"""Write and audit editable PresentationML slides and their real template links."""

from copy import deepcopy
import math
from pathlib import Path
import re
import struct
import unicodedata
from xml.dom import minidom
from xml.etree import ElementTree as ET
from zipfile import BadZipFile
from zlib import crc32

from planning import ROLE_NAMES, localized, QUESTIONS
from deck_chart import add_chart, check_chart
from deck_package import NS, PPT, PRESENTATION, TEAM_THEME, Package, add, digest, node, q

WIDTH, HEIGHT = 12192000, 6858000
PT = 12700
TITLE_TYPES = {"title", "ctrTitle"}
BODY_TYPES = {"obj", "body", "subTitle"}
FOLIO_TYPES = {"dt", "hdr", "ftr", "sldNum"}
DESIGN_LINKS = {"slideMaster", "notesMaster", "handoutMaster", "tableStyles", "font"}
SHAPES = {"sp", "pic", "graphicFrame", "grpSp", "cxnSp", "contentPart"}
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
BAD_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\uf8ff\ufffd-\uffff\U000f0000-\U0010ffff]")
WORDS = re.compile(r"[^\s\u2e80-\u9fff\uf900-\ufaff]+|[\u2e80-\u9fff\uf900-\ufaff]|\s+")


def _tree(root, name=None):
    common = add(root, "p:cSld", {"name": name} if name else {})
    tree = add(common, "p:spTree")
    nv = add(tree, "p:nvGrpSpPr")
    add(nv, "p:cNvPr", id=1, name="")
    add(nv, "p:cNvGrpSpPr")
    add(nv, "p:nvPr")
    group = _transform(add(tree, "p:grpSpPr"), (0, 0, 0, 0))
    add(group, "a:chOff", x=0, y=0)
    add(group, "a:chExt", cx=0, cy=0)
    return tree


def _transform(parent, box, prefix="a"):
    x, y, width, height = box
    frame = add(parent, f"{prefix}:xfrm")
    add(frame, "a:off", x=x, y=y)
    add(frame, "a:ext", cx=width, cy=height)
    return frame


def _scheme(parent, name):
    add(add(parent, "a:solidFill"), "a:schemeClr", val=name)


def _colors(root):
    names = "accent1 accent2 accent3 accent4 accent5 accent6 hlink folHlink".split()
    add(root, "p:clrMap", {name: name for name in names}, bg1="lt1", tx1="dk1", bg2="lt2", tx2="dk2")


def _color_override(root):
    add(add(root, "p:clrMapOvr"), "a:masterClrMapping")


def _nv(shape, ident, name, kind, ph=None, *, text=False, description=None):
    nv = add(shape, f"p:nv{kind}Pr")
    add(nv, "p:cNvPr", {"descr": description} if description else {}, id=ident, name=name)
    style = add(nv, f"p:cNv{kind}Pr", {"txBox": "1"} if text and ph is None else {})
    if kind == "Pic":
        add(style, "a:picLocks", noChangeAspect=1)
    extra = add(nv, "p:nvPr")
    if ph is not None:
        add(extra, "p:ph", ph)


def _lines(value):
    raw = value if isinstance(value, list) else str(value or "").splitlines()
    return [str(line) for line in raw]


def _textbox(parent, tag, lines, size, lang, *, role="", ph_style=None, bold=False, ink="tx1", bullet=False):
    style = ph_style or {}
    body = add(parent, tag)
    properties = add(body, "a:bodyPr", {"lIns": 0, "rIns": 0, "tIns": 0, "bIns": 0,
                                        "wrap": "square", "anchor": style.get("anchor", "t")})
    add(properties, "a:noAutofit")
    add(body, "a:lstStyle")
    for line in lines or [""]:
        para = add(body, "a:p")
        layout = add(para, "a:pPr", marL=235000 if bullet else 0, indent=-195000 if bullet else 0,
                     algn=style.get("align", "l"))
        add(add(layout, "a:lnSpc"), "a:spcPct", val=115000)
        add(add(layout, "a:spcAft"), "a:spcPts", val=350 if bullet else 0)
        add(layout, "a:buChar" if bullet else "a:buNone", {"char": "•"} if bullet else {})
        for index, segment in enumerate(line.split("\n")):
            if index:
                add(para, "a:br")
            run = add(para, "a:r")
            attrs = {"b": style.get("b", "1")} if bold or "b" in style else {}
            if "i" in style:
                attrs["i"] = style["i"]
            font = add(run, "a:rPr", attrs, lang=lang, sz=round(size * 100))
            if "fill" in style:
                font.append(deepcopy(style["fill"]))
            else:
                _scheme(font, ink)
            font_role = "mj" if role == "title" else "mn"
            for script, suffix in (("latin", "lt"), ("ea", "ea"), ("cs", "cs")):
                add(font, "a:" + script, typeface=style.get(script, f"+{font_role}-{suffix}"))
            add(run, "a:t", {XML_SPACE: "preserve"} if segment != segment.strip() else {}).text = segment
        add(para, "a:endParaRPr", lang=lang, sz=round(size * 100))
    return body


def _shape(tree, ident, name, box, *, text=None, size=20, lang="en-US", role="", ph=None,
           style=None, fill=None, ink="tx1", bullet=False, bold=False, description=None):
    shape = add(tree, "p:sp")
    _nv(shape, ident, name, "Sp", ph, text=text is not None, description=description)
    properties = add(shape, "p:spPr")
    if box is not None:
        _transform(properties, box)
    if ph is None:
        add(add(properties, "a:prstGeom", prst="rect"), "a:avLst")
        if fill:
            _scheme(properties, fill)
        else:
            add(properties, "a:noFill")
        add(add(properties, "a:ln"), "a:noFill")
    if text is not None:
        _textbox(shape, "p:txBody", text, size, lang, role=role, ph_style=style, bold=bold, ink=ink, bullet=bullet)
    return shape


def _theme(name, accent):
    root = node("a:theme", name=name)
    elements = add(root, "a:themeElements")
    colors = add(elements, "a:clrScheme", name=name)
    palette = {"dk1": "172C3A", "lt1": "FFFFFF", "dk2": "47606D", "lt2": "EDF5F4", "accent1": accent,
               "accent2": "34578B", "accent3": "A95832", "accent4": "715288", "accent5": "487046",
               "accent6": "8E6A28", "hlink": "215982", "folHlink": "715081"}
    for role, color in palette.items():
        add(add(colors, f"a:{role}"), "a:srgbClr", val=color)
    fonts = add(elements, "a:fontScheme", name=name)
    for family in ("majorFont", "minorFont"):
        group = add(fonts, "a:" + family)
        add(group, "a:latin", typeface="Arial")
        add(group, "a:ea", typeface="")
        add(group, "a:cs", typeface="")
        for script, font in (("Hans", "Noto Sans CJK SC"), ("Hant", "Noto Sans CJK TC"), ("Jpan", "Noto Sans CJK JP")):
            add(group, "a:font", script=script, typeface=font)
    formats = add(elements, "a:fmtScheme", name=name)
    fills = add(formats, "a:fillStyleLst")
    strokes = add(formats, "a:lnStyleLst")
    for width in (6350, 12700, 19050):
        _scheme(fills, "phClr")
        _scheme(add(strokes, "a:ln", w=width, cap="flat", cmpd="sng", algn="ctr"), "phClr")
    effects = add(formats, "a:effectStyleLst")
    backgrounds = add(formats, "a:bgFillStyleLst")
    for _ in range(3):
        add(add(effects, "a:effectStyle"), "a:effectLst")
        _scheme(backgrounds, "phClr")
    return root


def _fresh(name="Academic Presentation", accent="147A78"):
    if not isinstance(accent, str) or not re.fullmatch(r"[0-9A-Fa-f]{6}", accent):
        raise ValueError("Template accent must be a six-digit RGB string")
    package = Package()
    master_part, theme_part = "ppt/slideMasters/slideMaster1.xml", "ppt/theme/theme1.xml"
    package.put(theme_part, _theme(name, accent.upper()), TEAM_THEME)
    master = node("p:sldMaster")
    tree = _tree(master, f"{name} • Master")
    _shape(tree, 2, "Master accent mark", (720000, 415000, 925000, 52000), fill="accent1")
    _shape(tree, 3, "Master footer rule", (720000, 6220000, 10750000, 15500), fill="accent1")
    _shape(tree, 4, "Master title", (720000, 800000, 10750000, 1220000), text=[""], size=33, role="title",
           ph={"type": "title"})
    _shape(tree, 5, "Master content", (720000, 2310000, 10750000, 3500000), text=[""], size=23,
           ph={"type": "body", "idx": "1"})
    _colors(master)
    layout_list = add(master, "p:sldLayoutIdLst")
    for index, (label, layout_type) in enumerate((("Content", "obj"), ("Q&A Backup", "tx")), 1):
        part = f"ppt/slideLayouts/slideLayout{index}.xml"
        layout = node("p:sldLayout", type=layout_type, preserve=1, matchingName=label)
        shapes = _tree(layout, f"{name} • {label}")
        _shape(shapes, 2, "Layout title", None, text=[""], size=33, role="title", ph={"type": "title"})
        _shape(shapes, 3, "Layout content", None, text=[""], size=23, ph={"type": "obj", "idx": "1"})
        if index == 2:
            _shape(shapes, 4, "Backup accent", (1830000, 415000, 450000, 52000), fill="accent2")
        _color_override(layout)
        package.put(part, layout, PPT + "slideLayout+xml")
        package.connect(part, "slideMaster", master_part)
        rid = package.connect(master_part, "slideLayout", part)
        add(layout_list, "p:sldLayoutId", {q("r:id"): rid}, id=2147483648 + index)
    add(master, "p:hf", dt=0, ftr=0, sldNum=0)
    styles = add(master, "p:txStyles")
    for role, size in (("titleStyle", 3300), ("bodyStyle", 2300), ("otherStyle", 1800)):
        add(add(add(styles, f"p:{role}"), "a:lvl1pPr"), "a:defRPr", sz=size)
    package.put(master_part, master, PPT + "slideMaster+xml")
    package.connect(master_part, "theme", theme_part)
    presentation = node("p:presentation")
    rid = package.connect(PRESENTATION, "slideMaster", master_part)
    add(add(presentation, "p:sldMasterIdLst"), "p:sldMasterId", {q("r:id"): rid}, id=2147483648)
    add(presentation, "p:sldIdLst")
    add(presentation, "p:sldSz", cx=WIDTH, cy=HEIGHT)
    add(presentation, "p:notesSz", cx=6858000, cy=9144000)
    add(presentation, "p:defaultTextStyle")
    package.put(PRESENTATION, presentation, PPT + "presentation.main+xml")
    package.connect("", "officeDocument", PRESENTATION)
    return package


def _shapes(root):
    tree = root.find("p:cSld/p:spTree", NS)
    if tree is None:
        raise ValueError("Missing presentation shape tree")
    return [shape for shape in tree if shape.tag.rsplit("}", 1)[-1] in SHAPES]


def _ph(shape):
    field = shape.find("./*/p:nvPr/p:ph", NS)
    return field.attrib if field is not None else None


def _kind(attrs):
    return attrs.get("type", "obj")


def _bounds(shape):
    for path in ("p:spPr/a:xfrm", "p:xfrm", "p:grpSpPr/a:xfrm"):
        frame = shape.find(path, NS)
        if frame is not None:
            start, end = frame.find("a:off", NS), frame.find("a:ext", NS)
            if start is not None and end is not None:
                return tuple(int(value) for value in (start.attrib["x"], start.attrib["y"], end.attrib["cx"], end.attrib["cy"]))
    return None


def _style(shape):
    if shape is None:
        return {}
    output = {}
    for path in ("p:txBody/a:lstStyle/a:lvl1pPr/a:defRPr", "p:txBody/a:p/a:pPr/a:defRPr",
                 "p:txBody/a:p/a:endParaRPr", "p:txBody/a:p/a:r/a:rPr"):
        _run_style(shape.find(path, NS), output)
    for path in ("p:txBody/a:lstStyle/a:lvl1pPr", "p:txBody/a:p/a:pPr"):
        properties = shape.find(path, NS)
        if properties is not None and properties.get("algn"):
            output["align"] = properties.get("algn")
    body = shape.find("p:txBody/a:bodyPr", NS)
    if body is not None and body.get("anchor"):
        output["anchor"] = body.get("anchor")
    return output


def _run_style(properties, output):
    if properties is None:
        return
    output.update({key: properties.get(key) for key in ("sz", "b", "i") if key in properties.attrib})
    for script in ("latin", "ea", "cs"):
        font = properties.find(f"a:{script}", NS)
        if font is not None and font.get("typeface"):
            output[script] = font.get("typeface")
    fill = properties.find("a:solidFill", NS)
    if fill is not None:
        output["fill"] = fill


def _design(package):
    presentation = package.link("", "officeDocument")
    root = package.root(presentation)
    if root.tag != q("p:presentation"):
        raise ValueError("Expected Transitional PresentationML PPTX")
    dimension = root.find("p:sldSz", NS)
    size = (9144000, HEIGHT) if dimension is None else (int(dimension.attrib["cx"]), int(dimension.attrib["cy"]))
    if min(size) <= 0 or max(size) > 60 * 914400:
        raise ValueError("Invalid or unsupported slide dimensions")
    masters, layouts, themes = [], [], {}
    for _, _, master in package.listed(presentation, root, "p:sldMasterIdLst/p:sldMasterId", "slideMaster"):
        master_xml = package.root(master)
        if master_xml.tag != q("p:sldMaster"):
            raise ValueError(f"Invalid presentation master {master}")
        theme = package.link(master, "theme")
        theme_xml = package.root(theme)
        if theme_xml.tag != q("a:theme"):
            raise ValueError(f"Invalid theme {theme}")
        reg = package.listed(master, master_xml, "p:sldLayoutIdLst/p:sldLayoutId", "slideLayout")
        masters.append({"part": master, "layouts": [part for _, _, part in reg], "theme": theme})
        palette = {}
        for role in theme_xml.findall("a:themeElements/a:clrScheme/*", NS):
            if len(role):
                palette[role.tag.rsplit("}", 1)[-1]] = role[0].get("lastClr") or role[0].get("val")
        fonts = {}
        for role in ("majorFont", "minorFont"):
            fonts[role] = {
                item.get("script") or item.tag.rsplit("}", 1)[-1]: item.get("typeface")
                for item in theme_xml.findall(f"a:themeElements/a:fontScheme/a:{role}/*", NS) if item.get("typeface")
            }
        themes[theme] = {"part": theme, "name": theme_xml.get("name", ""), "colors": palette, "fonts": fonts}
        for _, _, layout in reg:
            if package.link(layout, "slideMaster") != master:
                raise ValueError(f"Layout reverse link disagrees for {layout}")
            layout_xml = package.root(layout)
            if layout_xml.tag != q("p:sldLayout"):
                raise ValueError(f"Invalid presentation layout {layout}")
            common = layout_xml.find("p:cSld", NS)
            layouts.append({"part": layout, "master": master, "theme": theme, "type": layout_xml.get("type", "cust"),
                            "name": common.get("name", "") if common is not None else "",
                            "matching_name": layout_xml.get("matchingName", "")})
    if not masters or not layouts:
        raise ValueError("Template requires a registered slide master and layout")
    if len({item["part"] for item in layouts}) != len(layouts):
        raise ValueError("A layout is registered multiple times")
    slides = [
        {"part": part, "relationship_id": rid, "presentation_id": int(item.attrib["id"]),
         "layout": package.link(part, "slideLayout"), "notes_part": package.link(part, "notesSlide", optional=True)}
        for item, rid, part in package.listed(presentation, root, "p:sldIdLst/p:sldId", "slide")
    ]
    return {"presentation": presentation, "slide_size": {"cx": size[0], "cy": size[1]}, "masters": masters,
            "layouts": layouts, "themes": list(themes.values()), "slides": slides}


def _design_graph(package, presentation):
    roots = [relation.part for relation in package.relationships(presentation).values()
             if relation.kind in DESIGN_LINKS and relation.part]
    preserved = package.closure(roots)
    if any(package.types[name] in {PPT + "slide+xml", PPT + "notesSlide+xml"} for name in preserved):
        raise ValueError("Template master or layout links to donor slide content")
    return preserved


def inspect_template(path):
    """Inspect actual slide dimensions and ordered relationship chain."""
    package = Package.read(path)
    result = _design(package)
    result["design_sha256"] = {
        name: digest(package.parts[name]) for name in sorted(_design_graph(package, result["presentation"]))
    }
    for item in result["layouts"]:
        size = tuple(result["slide_size"].values())
        slots, _ = _layout_context(package, item, size)
        item["placeholders"] = {role: {"bbox_emu": list(box), "attributes": attrs}
                                for role, (box, attrs, _) in slots.items()}
    return result


def create_template(path, *, name="P04 demonstrator", accent="147A78"):
    """Create an original template fixture with real content and backup layouts."""
    _fresh(name, accent).write(path)
    return inspect_template(path)


def _blank_from(template, info):
    presentation = info["presentation"]
    output = Package()
    output.defaults.update(template.defaults)
    graph = _design_graph(template, presentation)
    for name in graph:
        output.put(name, template.parts[name], template.types[name])
    root_rels = {rid: rel for rid, rel in template.relationships("").items()
                 if rel.kind in {"officeDocument", "core-properties"} and rel.part}
    for relation in root_rels.values():
        if relation.kind == "core-properties":
            for name in template.closure([relation.part]):
                output.put(name, template.parts[name], template.types[name])
    output.write_rels("", root_rels)
    outgoing = {rid: rel for rid, rel in template.relationships(presentation).items()
                if rel.kind in DESIGN_LINKS and rel.part}
    output.write_rels(presentation, outgoing)
    document = minidom.parseString(template.parts[presentation])
    preserve = {"sldMasterIdLst", "notesMasterIdLst", "handoutMasterIdLst", "sldSz", "notesSz",
                "embeddedFontLst", "kinsoku", "defaultTextStyle"}
    for child in list(document.documentElement.childNodes):
        if child.nodeType == child.ELEMENT_NODE and (child.namespaceURI != NS["p"] or child.localName not in preserve):
            document.documentElement.removeChild(child)
    output.put(presentation, document.toxml(encoding="utf-8"), PPT + "presentation.main+xml")
    return output, document


def _insert_presentation_list(document, name, before):
    root = document.documentElement
    found = [child for child in root.childNodes if child.namespaceURI == NS["p"] and child.localName == name]
    if found:
        return found[0]
    element = _append_dom(document, None, name)
    following = next((child for child in root.childNodes if child.namespaceURI == NS["p"] and child.localName in before), None)
    root.insertBefore(element, following)
    return element


def _append_dom(document, parent, name, rid=None, id_value=None):
    prefix = document.documentElement.prefix
    element = document.createElementNS(NS["p"], f"{prefix}:{name}" if prefix else name)
    if rid is not None:
        element.setAttribute("xmlns:r", NS["r"])
        element.setAttributeNS(NS["r"], "r:id", rid)
    if id_value is not None:
        element.setAttribute("id", str(id_value))
    if parent is not None:
        parent.appendChild(element)
    return element


def _valid(box, size):
    return bool(box and min(box[:2]) >= 0 and min(box[2:]) > 0
                and box[0] + box[2] <= size[0] and box[1] + box[3] <= size[1])


def _intersects(first, second):
    return all(first[i] < second[i] + second[i + 2] and second[i] < first[i] + first[i + 2] for i in (0, 1))


def _free(region, obstacles, minimum):
    x, y, w, h = region
    if w < minimum[0] or h < minimum[1]:
        return None
    relevant = [box for box in obstacles if _intersects(region, box)]
    edges = sorted({x, x + w, *(max(x, min(x + w, edge)) for box in relevant
                                for edge in (box[0], box[0] + box[2]))})
    best, area = None, 0
    for index, left in enumerate(edges):
        for right in edges[index + 1:]:
            if right - left < minimum[0]:
                continue
            occupied = sorted((max(y, box[1]), min(y + h, box[1] + box[3])) for box in relevant
                              if box[0] < right and box[0] + box[2] > left)
            top = y
            for first, last in [*occupied, (y + h, y + h)]:
                height = first - top
                if height >= minimum[1] and height * (right - left) > area:
                    best, area = (left, top, right - left, height), height * (right - left)
                top = max(top, last)
    return best


def _layout_context(package, layout, size):
    design = package.root(layout["part"])
    master = package.root(layout["master"])
    children, ancestors = _shapes(design), _shapes(master)
    master_ph = [(attrs, shape) for shape in ancestors if (attrs := _ph(shape)) is not None]
    slots, obstacles = {}, []
    for shape in children:
        attrs = _ph(shape)
        if attrs is None:
            continue
        kind = _kind(attrs)
        if kind in TITLE_TYPES:
            role, equivalent, style_role = "title", TITLE_TYPES, "titleStyle"
        elif kind in BODY_TYPES:
            role, equivalent, style_role = "body", BODY_TYPES, "bodyStyle"
        else:
            continue
        matches = [item for item in master_ph if _kind(item[0]) in equivalent]
        matches.sort(key=lambda item: (_kind(item[0]) != kind, item[0].get("idx", "0") != attrs.get("idx", "0")))
        ancestor = matches[0][1] if matches else None
        box = _bounds(shape) or (_bounds(ancestor) if ancestor is not None else None)
        if not _valid(box, size) or role in slots:
            continue
        style = {}
        default = master.find(f"p:txStyles/p:{style_role}/a:lvl1pPr", NS)
        if default is not None:
            if default.get("algn"):
                style["align"] = default.get("algn")
            _run_style(default.find("a:defRPr", NS), style)
        style.update(_style(ancestor))
        style.update(_style(shape))
        slots[role] = (box, attrs, style)
    if design.get("showMasterSp") not in {"0", "false"}:
        children += ancestors
    for shape in children:
        attrs, box = _ph(shape), _bounds(shape)
        if not _valid(box, size) or (attrs is not None and _kind(attrs) not in FOLIO_TYPES):
            continue
        if box[2] * box[3] > size[0] * size[1] * 0.60:
            continue
        if attrs is None and shape.tag == q("p:sp") and not any(item.text for item in shape.iter(q("a:t"))):
            # Filled geometry can be an intentional design background behind placeholders.
            continue
        obstacles.append(box)
    return slots, obstacles[:32]


def _choose_layout(layouts, slide, preferences):
    role = slide.get("role")
    requested = (slide.get("layout_name") or slide.get("layout") or preferences.get(role)
                 or (preferences.get("main") if role != "backup" else None))
    if requested:
        exact = next((item for item in layouts if requested in {item["name"], item["part"], item["matching_name"]}), None)
        if exact:
            return exact, None
    backup = role == "backup"
    if backup:
        for item in layouts:
            if re.search(r"backup|q.?\s*\&\s*a|appendix|备用|问答|附录", item["name"] + " " + item["matching_name"], re.I):
                return item, requested
    preferred = ("obj", "tx", "twoObj", "cust", "blank", "title")
    def priority(item):
        return preferred.index(item["type"]) if item["type"] in preferred else len(preferred)
    return min(layouts, key=priority), requested


def _width(text, size):
    ems = 0.0
    for char in text:
        if unicodedata.combining(char) or char in {"\u200b", "\u200d"}:
            continue
        if unicodedata.east_asian_width(char) in {"W", "F"} or ord(char) >= 0x1F000:
            ems += 1.05
        elif char in "iIl! |'.,:;":
            ems += .32
        elif char in "MW@%&":
            ems += .90
        else:
            ems += .76 if char.isupper() else .64
    return ems * size * PT


def _wrap_count(text, size, available):
    if available <= 0:
        return math.inf
    count, run = 1, 0.0
    for token in WORDS.findall(text):
        width = _width(token, size)
        if token.isspace():
            run += width if run else 0
        elif width > available:
            if run:
                count += 1
            breaks = math.ceil(width / available) - 1
            count += breaks
            run = width - breaks * available
        elif run + width > available:
            count += 1
            run = width
        else:
            run += width
    return count


def _text_fits(lines, box, size, bullet=False):
    if box is None:
        return False
    width = (box[2] - (235000 if bullet else 0)) * .95
    count = sum(_wrap_count(one, size, width) for line in lines for one in line.split("\n"))
    return (count * size * PT * 1.23 + (len(lines) * 3.5 * PT if bullet else 0)) <= box[3]


def _fit(lines, box, upper, lower, bullet=False):
    return next((step / 2 for step in range(round(upper * 2), round(lower * 2) - 1, -1)
                 if _text_fits(lines, box, step / 2, bullet)), None)


def _font(style, default):
    value = style.get("sz", "")
    return min(54, max(9, int(value) / 100)) if value.isdigit() else default


def _note_master(package, document, info):
    part = info["presentation"]
    original = package.link(part, "notesMaster", optional=True)
    if original:
        rid = next(rid for rid, item in package.relationships(part).items() if item.part == original)
        master = original
    else:
        master = package.new_path("ppt/notesMasters", "p04NotesMaster")
        root = node("p:notesMaster")
        tree = _tree(root, "Academic Speaker Notes")
        _shape(tree, 2, "Slide image", (685800, 685800, 5486400, 3086100), ph={"type": "sldImg"})
        _shape(tree, 3, "Speaker notes", (685800, 4114800, 5486400, 4114800), text=[""], size=12,
               ph={"type": "body", "idx": "1"})
        _colors(root)
        add(root, "p:hf", dt=0, hdr=0, ftr=0, sldNum=0)
        add(add(add(root, "p:notesStyle"), "a:lvl1pPr"), "a:defRPr", sz=1200)
        package.put(master, root, PPT + "notesMaster+xml")
        package.connect(master, "theme", info["themes"][0]["part"])
        rid = package.connect(part, "notesMaster", master)
    notes_list = _insert_presentation_list(document, "notesMasterIdLst",
                                           {"handoutMasterIdLst", "sldIdLst", "sldSz", "notesSz", "defaultTextStyle"})
    if not any(child.nodeType == child.ELEMENT_NODE for child in notes_list.childNodes):
        _append_dom(document, notes_list, "notesMasterId", rid)
    return master


def _add_notes(package, part, notes_master, lines, language, blocked):
    root = node("p:notes")
    tree = _tree(root)
    attrs = {_kind(ph): ph for shape in _shapes(package.root(notes_master)) if (ph := _ph(shape)) is not None}
    _shape(tree, 2, "Slide image", None, ph=attrs.get("sldImg", {"type": "sldImg"}))
    _shape(tree, 3, "Speaker notes", None, text=lines, size=12, lang=language,
           ph=attrs.get("body", {"type": "body", "idx": "1"}))
    _color_override(root)
    counter = 1
    notes = "ppt/notesSlides/p04Notes1.xml"
    while notes in package.parts or notes in blocked:
        counter += 1
        notes = f"ppt/notesSlides/p04Notes{counter}.xml"
    package.put(notes, root, PPT + "notesSlide+xml")
    package.connect(part, "notesSlide", notes)
    package.connect(notes, "slide", part)
    package.connect(notes, "notesMaster", notes_master)
    return notes


def _graphic(tree, ident, name, box, uri, description):
    frame = add(tree, "p:graphicFrame")
    _nv(frame, ident, name, "GraphicFrame", description=description)
    _transform(frame, box, "p")
    return add(add(frame, "a:graphic"), "a:graphicData", uri=uri)


def _table_rows(visual):
    rows = visual.get("rows")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 24 or not isinstance(rows[0], list) or not 1 <= len(rows[0]) <= 8:
        raise ValueError("Table needs 1–24 rows and 1–8 columns")
    if any(not isinstance(row, list) or len(row) != len(rows[0])
           or any(type(value) not in {str, int, float} or (type(value) is float and not math.isfinite(value))
                  for value in row) for row in rows):
        raise ValueError("Table must be rectangular with text or numeric values")
    return [[str(value) for value in row] for row in rows]


def _table(tree, ident, visual_name, box, visual, language, description):
    rows = _table_rows(visual)
    weights = [max(4, min(28, max(_width(cell, 1) / PT for cell in col))) for col in zip(*rows)]
    widths = [int(box[2] * weight / sum(weights)) for weight in weights]
    widths[-1] += box[2] - sum(widths)
    horizontal, vertical = 45000, 30000
    for size in range(17, 10, -1):
        spaces = [(width - 2 * horizontal) * .95 for width in widths]
        if min(spaces) < size * PT * 2:
            continue
        heights = [
            math.ceil(max(sum(_wrap_count(line, size, space) for line in cell.split("\n"))
                          for cell, space in zip(row, spaces)) * size * PT * 1.23) + 2 * vertical + 1000
            for row in rows
        ]
        if sum(heights) <= box[3]:
            break
    else:
        raise ValueError("Native table exceeds available area at readable font size")
    fitted = box[0], box[1], box[2], sum(heights)
    data = _graphic(tree, ident, visual_name, fitted, NS["a"] + "/table", description)
    table = add(data, "a:tbl")
    add(table, "a:tblPr", firstRow=1, bandRow=1)
    grid = add(table, "a:tblGrid")
    for width in widths:
        add(grid, "a:gridCol", w=width)
    for index, (row, height) in enumerate(zip(rows, heights)):
        record = add(table, "a:tr", h=height)
        for value in row:
            cell = add(record, "a:tc")
            _textbox(cell, "a:txBody", [value], size, language, ink="bg1" if index == 0 else "tx1", bold=index == 0)
            prop = add(cell, "a:tcPr", marL=horizontal, marR=horizontal, marT=vertical, marB=vertical)
            _scheme(prop, "accent1" if index == 0 else ("bg2" if index % 2 else "bg1"))
    return fitted, {"rows": len(rows), "columns": len(widths)}


def _image_geometry(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        index, dimensions, pixels = 8, None, False
        while index + 12 <= len(data):
            length, kind = struct.unpack_from(">I4s", data, index)
            end = index + 12 + length
            if end > len(data) or crc32(data[index + 4:end - 4]) != int.from_bytes(data[end - 4:end], "big"):
                raise ValueError("PNG chunk has an invalid checksum or size")
            if index == 8 and kind == b"IHDR" and length == 13:
                dimensions = struct.unpack_from(">II", data, index + 8)
            if kind == b"IDAT" and length:
                pixels = True
            if kind == b"IEND" and dimensions and pixels and length == 0 and end == len(data):
                return "png", dimensions
            index = end
        raise ValueError("PNG has no complete image data")
    if data.startswith(b"\xff\xd8") and data.rstrip().endswith(b"\xff\xd9"):
        index = 2
        while index + 4 < len(data) and data[index] == 0xff:
            while index < len(data) and data[index] == 0xff:
                index += 1
            if index + 2 >= len(data):
                break
            marker = data[index]
            index += 1
            if marker in {0, 0xd9, 0xda}:
                break
            if marker == 1 or 0xd0 <= marker <= 0xd7:
                continue
            length = int.from_bytes(data[index:index + 2], "big")
            if length < 2 or index + length > len(data):
                break
            if marker in {0xc0, 0xc1, 0xc2, 0xc3, 0xc5, 0xc6, 0xc7, 0xc9, 0xca, 0xcb, 0xcd, 0xce, 0xcf} and length >= 8:
                height, width = struct.unpack_from(">HH", data, index + 3)
                return "jpeg", (width, height)
            index += length
    raise ValueError("Image must contain supported PNG or JPEG data")


def _image_file(visual, plan):
    path = Path(visual.get("path") or "")
    base = Path(plan["input_dir"]).resolve() if plan.get("input_dir") else None
    if not path.is_absolute() and base is not None:
        path = base / path
    path = path.resolve()
    if base is not None and base not in path.parents:
        raise ValueError("Image path leaves case input directory")
    if not path.is_file() or path.stat().st_size > 48 * 1024**2:
        raise ValueError("Image missing or exceeds read limits")
    return path


def _picture(package, slide_part, tree, ident, visual_name, box, visual, plan, description):
    data = _image_file(visual, plan).read_bytes()
    extension, (width, height) = _image_geometry(data)
    if not 1 <= min(width, height) <= max(width, height) <= 100000:
        raise ValueError("Unsupported source image dimensions")
    ratio = min(box[2] / width, box[3] / height, 914400/100)
    cx, cy = round(width * ratio), round(height * ratio)
    if min(cx, cy) < 1:
        raise ValueError("Image aspect ratio leaves no visible area")
    fitted = box[0] + (box[2] - cx) // 2, box[1] + (box[3] - cy) // 2, cx, cy
    media = "ppt/media/p04-" + digest(data) + "." + extension
    if media in package.parts and package.parts[media] != data:
        media = package.new_path("ppt/media", "p04-asset", extension)
    package.put(media, data, "image/" + extension)
    rid = package.connect(slide_part, "image", media)
    pic = add(tree, "p:pic")
    _nv(pic, ident, visual_name, "Pic", description=description)
    fill = add(pic, "p:blipFill")
    add(fill, "a:blip", {q("r:embed"): rid})
    add(add(fill, "a:stretch"), "a:fillRect")
    properties = add(pic, "p:spPr")
    _transform(properties, fitted)
    add(add(properties, "a:prstGeom", prst="rect"), "a:avLst")
    return fitted, {"asset_part": media, "image_px": [width, height], "image_ppi": round(914400 / ratio)}


def _visual_sections(main, count, with_body):
    if main is None or count == 0:
        return main, []
    x, y, width, height = main
    body = main
    if with_body and count == 1 and width >= 6200000:
        gap = width * 3 // 100
        text_width = width * 40 // 100
        body = x, y, text_width, height
        x += text_width + gap
        width -= text_width + gap
    elif with_body:
        text_height = height * 37 // 100
        gap = height * 5 // 100
        body = x, y, width, text_height
        y += text_height + gap
        height -= text_height + gap
    gap = width // 34
    each = (width - (count - 1) * gap) // count
    return body, [(x + index * (each + gap), y, each, height) for index in range(count)]


def _compose(package, part, layout, slide, size, language, plan, uncertainty):
    width, height = size
    slide_id = str(slide["slide_id"])
    chinese = language.startswith("zh")
    root = node("p:sld")
    tree = _tree(root, "P04:" + slide_id)
    _color_override(root)
    result = []
    notes = _lines(slide.get("notes"))
    slots, obstacles = _layout_context(package, layout, size)

    def placement(role, fallback, minimum):
        slot = slots.get(role)
        if slot and not any(_intersects(slot[0], region) for region in obstacles):
            return slot
        return _free(fallback, obstacles, minimum), None, {}

    def record(kind, ident=None, box=None, element_id=None, **details):
        row = {"element_id": element_id or f"{slide_id}-{ident}", "kind": kind,
               "status": details.pop("status", "observed_fact"), **details}
        if ident is not None:
            row.update(shape_id=ident, bbox_emu=list(box))
        result.append(row)

    def put_text(role, box, lines, font, *, style=None, ph=None, bullet=False, bold=False, ink="tx1"):
        ident = len(tree)
        _shape(tree, ident, f"P04 {role}", box, text=lines, size=font, lang=language, role=role,
               style=style, ph=ph, bullet=bullet, bold=bold, ink=ink)
        record(role, ident, box, font_pt=font, placeholder=dict(ph) if ph is not None else None)

    def issue(kind, message):
        uncertainty.append({"kind": kind, "slide_id": slide_id, "message": message})

    inset = width * 6 // 100
    full = width - 2 * inset
    ordinal = next(i for i,item in enumerate(plan["slides"],1) if item is slide)
    backup = slide.get("is_backup") or slide.get("role")=="backup"
    role = "[Backup]  " + " / ".join(slide.get("qa_ids",[])) if backup else localized(
        language, ROLE_NAMES.get(slide.get("role"),("汇报","Research")))
    for kind, label, region in (
            ("role", role, (width//5,height*37//1000,width*32//100,height*53//1000)),
            ("duration", f"{slide.get('seconds',0)}s", (width*63//100,height*37//1000,width*31//100,height*53//1000))):
        box = _free(region, obstacles, (width//14,height//30))
        if box:
            if kind=="duration":
                span = min(width//11,box[2])
                box = (box[0]+box[2]-span,box[1],span,box[3])
            size_pt = _fit([label],box,14,8)
            if size_pt:
                badge = kind=="duration"
                _shape(tree,len(tree),"P04 "+kind,box,text=[label],size=size_pt,lang=language,
                       ink="bg1" if badge else "accent1",fill="accent1" if badge else None,
                       style={"align":"ctr" if badge else "l","anchor":"ctr"},bold=True)
                record(kind,len(tree)-1,box,font_pt=size_pt)
                obstacles.append(box)
    title = str(slide.get("title") or slide["single_claim"])
    title_box, title_ph, title_style = placement("title", (inset, height * 10 // 100, full, height * 20 // 100),
                                                 (width // 3, height // 10))
    title_size = _font(title_style, 33)
    font = _fit([title], title_box, title_size, min(18, title_size))
    if font is None:
        fallback = _free((inset, height * 9 // 100, full, height * 32 // 100),
                         obstacles, (width // 3, height // 10))
        font = _fit([title], fallback, title_size, min(17, title_size))
        if font is not None:
            title_box = fallback
    if font is None:
        raise ValueError(f"{slide_id}: single claim cannot fit a readable title region")
    put_text("title", title_box, [title], font, style=title_style, ph=title_ph, bold=True)
    obstacles.append(title_box)

    floor = min(height * 90 // 100, title_box[1] + title_box[3] + height // 25)
    main, body_ph, body_style = placement("body", (inset, floor, full, height * 88 // 100 - floor),
                                          (width // 4, height // 8))
    if main and main[1]+main[3] > height*89//100:
        main = (*main[:3],height*89//100-main[1])
    lines = _lines(slide.get("body"))
    if title != slide["single_claim"]:
        lines.insert(0, str(slide["single_claim"]))
    visuals = slide.get("visuals") or []
    selected = visuals[:2 if lines else 3]
    body_box, cells = _visual_sections(main, len(selected), bool(lines))
    if main and not visuals and slide.get("qa_ids") and not backup:
        x,y,w,h = main
        topic = {"problem":"data","insight":"assumptions","method":"mechanism","evidence":"baselines",
                 "limitations":"limitations","conclusion":"limitations"}[slide["role"]]
        strength = {"direct_experiment":("直接实验","Direct experiment"),
                    "supporting_analysis":("材料分析","Supporting analysis"),
                    "bounded_inference":("有条件的推论","Bounded inference"),
                    "unverified_or_missing":("仍待核查","Unverified")}[slide["evidence_strength"]]
        left = (x,y,w*48//100,h)
        right = (x+w*52//100,y,w*48//100,h)
        if not lines or _fit(lines,left,21,14,True):
            body_box = left
            body_style = dict(body_style,anchor="ctr")
            prompt = localized(language,QUESTIONS[topic])
            for area,kind,content in [(right,"discussion",[localized(language,("讨论问题","Discussion")),prompt]),
                                      (left,"grade",[localized(language,("证据强度","Evidence")),localized(language,strength)])]:
                if kind=="grade" and lines:
                    continue
                pad = w//40
                area = (area[0],area[1]+h//12,area[2],h*2//3)
                inner = (area[0]+pad,area[1]+pad,area[2]-2*pad,area[3]-2*pad)
                font = _fit(content,inner,20,11)
                if font:
                    _shape(tree,len(tree),"Panel "+kind,area,fill="bg2")
                    put_text(kind,inner,content,font,style={"anchor":"ctr"},ink="tx1")
                    heading = tree[-1].find("p:txBody/a:p/a:r/a:rPr",NS)
                    heading.set("sz",str(round(font*73)))
                    heading.set("b","1")
                    heading.find("a:solidFill/a:schemeClr",NS).set("val","accent1")
    if lines:
        shown = list(lines)
        target = _font(body_style, 23)
        if visuals:
            target = min(target, 22)
        while shown and (font := _fit(shown, body_box, target, min(14, target), bullet=True)) is None:
            shown.pop()
        if shown:
            put_text("body", body_box, shown, font, style=body_style, ph=body_ph, bullet=True)
        if len(shown) < len(lines):
            issue("body_moved_to_notes", "Supporting text exceeded readable layout space")
            notes.extend(["补充讲解" if chinese else "Supporting detail", *lines[len(shown):]])

    for ordinal, entry in enumerate(visuals, 1):
        visual = entry if isinstance(entry, dict) else {}
        kind = visual.get("kind")
        element_id = str(visual.get("element_id") or f"{slide_id}-visual-{ordinal}")
        visual_title = str(visual.get("title") or visual.get("label") or "")
        unit = str(visual.get("unit") or "")
        caption = str(visual.get("caption") or "")
        heading = " · ".join(dict.fromkeys(filter(None, (visual_title, unit, caption))))
        details = {"evidence_id": visual.get("evidence_id"), "label": heading}
        area = cells[ordinal - 1] if ordinal <= len(cells) and ordinal <= len(selected) else None
        visual_name = "P04 visual " + element_id
        try:
            if not area or not _valid(area, size):
                raise ValueError("The layout has no remaining readable visual slot")
            label_box, label_size = None, None
            if heading:
                heading_height = min(510000, max(225000, area[3] // 7))
                proposed = (area[0], area[1], area[2], heading_height)
                label_size = _fit([heading], proposed, 12, 9)
                if label_size is not None:
                    label_box = proposed
                    gap = 40000
                    area = area[0], area[1] + heading_height + gap, area[2], area[3] - heading_height - gap
                else:
                    notes.append(heading)
                    issue("visual_caption_moved_to_notes", f"{element_id}: caption exceeded the reserved area")
            ident = len(tree)
            if kind == "chart":
                if area[2] < 1900000 or area[3] < 1000000:
                    raise ValueError("Native chart exceeds available area at readable dimensions")
                rid, extra = add_chart(package, part, visual, language)
                data = _graphic(tree, ident, visual_name, area, NS["c"], heading)
                add(data, "c:chart", {q("r:id"): rid})
            elif kind == "table":
                area, extra = _table(tree, ident, visual_name, area, visual, language, heading)
            elif kind == "image":
                area, extra = _picture(package, part, tree, ident, visual_name, area, visual, plan, heading)
                if extra["image_ppi"] < 95:
                    issue("image_resolution", f"{element_id}: {extra['image_ppi']} pixels per inch at slide size")
            elif kind == "equation":
                formula = str(visual.get("text") or "").strip()
                font = _fit([formula], area, 24, 15) if formula else None
                if font is None:
                    raise ValueError("Editable equation text is missing or exceeds readable area")
                _shape(tree, ident, visual_name, area, text=[formula], size=font, lang=language,
                       style={"align": "ctr", "anchor": "ctr"}, description=heading)
                extra = {"representation": "editable_unicode_text"}
            else:
                raise ValueError("Unsupported or missing visual kind")
            record(kind, ident, area, element_id, **details, **extra)
            if label_box:
                put_text("visual_caption", label_box, [heading], label_size, bold=True, ink="tx2")
        except (ValueError, OSError, TypeError, KeyError) as error:
            qualifier = "图表不可用" if chinese else "Visual unavailable"
            notes.append(f"{qualifier} · {element_id} · {heading}")
            issue("visual_unavailable", f"{element_id}: {error}")
            record(kind or "visual", element_id=element_id, status="unverified_or_missing", reason=str(error), **details)

    source = str(slide.get("source_label") or "").strip()
    folio = (inset,height*92//100,width//8,height*6//100)
    page_number = f"{ordinal:02} / {len(plan['slides']):02}"
    if not any(_intersects(folio,box) for box in obstacles) and _fit([page_number],folio,11,11):
        put_text("page",folio,[page_number],11,ink="accent1",bold=True)
    if source:
        source_box = _free((inset+width//7, height * 92 // 100, full-width//7, height * 6 // 100),
                           obstacles, (width // 9, height // 32))
        source_font = _fit([source], source_box, 10, 8)
        if source_font:
            put_text("source", source_box, [source], source_font, style={"align": "r"}, ink="tx2")
        else:
            notes.append(source)

    return root, result, notes


def build_deck(plan, destination, template=None):
    """Write an editable deck and return concrete slide, element and inheritance receipts."""
    destination = Path(destination)
    template = Path(template) if template else None
    if template is not None and template.resolve() == destination.resolve():
        raise ValueError("Presentation destination must differ from the source template")
    pages = plan.get("slides")
    if not isinstance(pages, list) or not pages:
        raise ValueError("Slide plan must contain at least one slide")
    original = Package.read(template) if template else _fresh()
    info = _design(original)
    package, document = _blank_from(original, info)
    presentation = info["presentation"]
    size = info["slide_size"]["cx"], info["slide_size"]["cy"]
    notes_master = _note_master(package, document, info)
    slide_list = _insert_presentation_list(document, "sldIdLst", {"sldSz", "notesSz", "embeddedFontLst", "defaultTextStyle"})
    language = str(plan.get("language") or "en-US")
    language = {"中文": "zh-CN", "英语": "en-US"}.get(language, language)
    if not re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*", language):
        language = "en-US"
    results, uncertainty = [], []
    part_index = 0
    preferences = plan.get("preferred_layouts") or {}
    for index, slide in enumerate(pages, 1):
        layout, missing = _choose_layout(info["layouts"], slide, preferences)
        if missing:
            uncertainty.append({"kind": "layout_unavailable", "slide_id": slide["slide_id"],
                                "message": f"Requested layout {missing} was not found"})
        part_index += 1
        part = f"ppt/slides/p04Slide{part_index}.xml"
        while part in original.parts:
            part_index += 1
            part = f"ppt/slides/p04Slide{part_index}.xml"
        page, elements, notes = _compose(package, part, layout, slide, size, language, plan, uncertainty)
        package.put(part, page, PPT + "slide+xml")
        package.connect(part, "slideLayout", layout["part"])
        notes_part = _add_notes(package, part, notes_master, notes, language, original.parts)
        rid = package.connect(presentation, "slide", part)
        _append_dom(document, slide_list, "sldId", rid, index + 255)
        result = {"slide_id": slide["slide_id"], "part": part, "layout": layout["part"], "master": layout["master"],
                  "theme": layout["theme"], "notes_part": notes_part, "elements": elements}
        results.append(result)
    package.put(presentation, document.toxml(encoding="utf-8"), PPT + "presentation.main+xml")
    package.write(destination)
    graph = _design_graph(original, presentation)
    template_receipt = {"input_path": str(template) if template else None, "slide_size": info["slide_size"],
                        "masters": info["masters"], "layouts": info["layouts"], "themes": info["themes"],
                        "design_sha256": {name: digest(original.parts[name]) for name in sorted(graph)},
                        "discarded_donor_slide_count": len(info["slides"])}
    return {"mode": "template" if template else "generated", "template": template_receipt, "slide_count": len(results),
            "slides": results, "font_families": sorted({name for theme in info["themes"] for group in theme["fonts"].values()
                                                       for name in group.values()}), "uncertainty": uncertainty}


def _paragraphs(body):
    if body is None:
        return []
    result = []
    for para in body.findall("a:p", NS):
        pieces = []
        for element in para:
            if element.tag == q("a:br"):
                pieces.append("\n")
            elif element.tag in {q("a:r"), q("a:fld")}:
                pieces.append(element.findtext("a:t", "", NS))
        result.append("".join(pieces))
    return result


def _body_capacity(body, box):
    props = body.find("a:bodyPr", NS)
    insets = [int(props.get(name, "0")) if props is not None else 0 for name in ("lIns", "tIns", "rIns", "bIns")]
    width = box[2] - insets[0] - insets[2]
    height = box[3] - insets[1] - insets[3]
    if min(width, height) <= 0:
        return False
    used = 0.0
    for para, line in zip(body.findall("a:p", NS), _paragraphs(body)):
        sizes = [int(item.get("sz", "2000")) / 100 for item in para.iter(q("a:rPr"))] or [20]
        size = max(sizes)
        prop = para.find("a:pPr", NS)
        margin = int(prop.get("marL", "0")) if prop is not None else 0
        gap = para.find("a:pPr/a:spcAft/a:spcPts", NS)
        after = int(gap.get("val", "0")) / 100 * PT if gap is not None else 0
        allowance = (width - margin) * .95
        segments = line.split("\n")
        if props is not None and props.get("wrap") == "none" and any(_width(segment, size) > allowance for segment in segments):
            return False
        wrap = sum(_wrap_count(segment, size, allowance) for segment in segments)
        spacing = para.find("a:pPr/a:lnSpc/a:spcPct", NS)
        multiplier = max(1.23, int(spacing.get("val", "115000")) / 100000) if spacing is not None else 1.23
        used += wrap * size * PT * multiplier + after
    return used <= height


def _audit_table(table, box, visual, prefix, issues):
    grid = [int(item.get("w", "0")) for item in table.findall("a:tblGrid/a:gridCol", NS)]
    rows = table.findall("a:tr", NS)
    actual = []
    if not grid or sum(grid) > box[2] + 5 or sum(int(row.get("h", "0")) for row in rows) > box[3] + 5:
        issues.append(f"{prefix}: native table geometry overflow")
        return
    for row in rows:
        values = []
        cells = row.findall("a:tc", NS)
        if len(cells) != len(grid):
            issues.append(f"{prefix}: invalid native table grid")
            return
        for width, cell in zip(grid, cells):
            body, props = cell.find("a:txBody", NS), cell.find("a:tcPr", NS)
            values.append("\n".join(_paragraphs(body)))
            insets = [int(props.get(name, "0")) if props is not None else 0 for name in ("marL", "marR", "marT", "marB")]
            if body is None or not _body_capacity(body, (0, 0, width - sum(insets[:2]), int(row.get("h", "0")) - sum(insets[2:]))):
                issues.append(f"{prefix}: native table text overflow")
        actual.append(values)
    if visual is not None and _table_rows(visual) != actual:
        issues.append(f"{prefix}: native table cells disagree with the evidence plan")


def _verify_graph(package, info, template, issues):
    reachable = package.closure([""])
    if reachable != set(package.parts):
        issues.append("PPTX contains orphaned parts: " + ", ".join(sorted(set(package.parts) - reachable)[:8]))
    if any(not package.types.get(name) for name in package.parts):
        issues.append("PPTX contains a part without a content type")
    if not template:
        return
    before = Package.read(template)
    initial = _design(before)
    if initial["slide_size"] != info["slide_size"]:
        issues.append("Template slide dimensions changed")
    for name in sorted(_design_graph(before, initial["presentation"])):
        if before.parts[name] != package.parts.get(name):
            issues.append(f"Template design bytes changed or missing: {name}")
    expected = {item["part"]: (item["master"], item["theme"]) for item in initial["layouts"]}
    for item in info["layouts"]:
        if expected.get(item["part"]) != (item["master"], item["theme"]):
            issues.append(f"Deck layout has a foreign master/theme chain: {item['part']}")
    for donor in initial["slides"]:
        part = donor["part"]
        if part in package.parts:
            issues.append(f"Template donor slide survives in generated deck: {part}")
        notes = donor["notes_part"]
        if notes and before.parts[notes] == package.parts.get(notes):
            issues.append(f"Template donor notes survive in generated deck: {notes}")


def _audit_notes(package, part, expected, notes_master, issues):
    notes_part = package.link(part, "notesSlide")
    if package.link(notes_part, "slide") != part or package.link(notes_part, "notesMaster") != notes_master:
        issues.append(f"{part}: speaker notes relationship is inconsistent")
    root = package.root(notes_part)
    if root.tag != q("p:notes"):
        issues.append(f"{part}: speaker notes have the wrong part type")
    bodies = [shape.find("p:txBody", NS) for shape in _shapes(root) if (attrs := _ph(shape)) and _kind(attrs) == "body"]
    lines = _paragraphs(bodies[0]) if len(bodies) == 1 else []
    if not lines or not any(line.strip() for line in lines):
        issues.append(f"{part}: missing editable speaker notes")
    for line in _lines(expected.get("notes")):
        if line not in lines:
            issues.append(f"{part}: speaker notes disagree with the timed plan")
            break
    return lines


def _audit_page(package, item, expected, size, notes_master, plan, issues):
    part = item["part"]
    root = package.root(part)
    if root.tag != q("p:sld"):
        issues.append(f"{part}: invalid presentation slide")
    marker = root.find("p:cSld", NS)
    if marker is None or marker.get("name") != "P04:" + str(expected["slide_id"]):
        issues.append(f"{part}: stable slide ID or slide order is wrong")
    identifiers, shown, drawn, written = set(), [], set(), {}
    original_visuals = {str(item.get("element_id") or f"{expected['slide_id']}-visual-{index}"): item
                        for index, item in enumerate(expected.get("visuals") or [], 1) if isinstance(item, dict)}
    rels = package.relationships(part)
    notes = _audit_notes(package, part, expected, notes_master, issues)
    for shape in _shapes(root):
        handles = shape.find("./*/p:cNvPr", NS)
        name = handles.get("name", "") if handles is not None else ""
        ident = handles.get("id") if handles is not None else None
        prefix = f"{expected['slide_id']} / {name}"
        if ident is None or ident in identifiers:
            issues.append(f"{prefix}: missing or duplicated shape ID")
        identifiers.add(ident)
        box = _bounds(shape)
        if not _valid(box, size):
            issues.append(f"{prefix}: shape position overflow outside slide bounds")
            continue
        body = shape.find("p:txBody", NS)
        if body is not None:
            lines = _paragraphs(body)
            shown.extend(lines)
            if name in {"P04 title", "P04 body", "P04 source"}:
                if name in written:
                    issues.append(f"{prefix}: text role occurs more than once")
                written[name] = lines
            if not _body_capacity(body, box):
                issues.append(f"{prefix}: text overflow inside editable box")
        record = None
        if name.startswith("P04 visual "):
            element_id = name[len("P04 visual "):]
            record = original_visuals.get(element_id)
            if record is None or element_id in drawn:
                issues.append(f"{prefix}: missing or duplicate evidence-plan visual")
            drawn.add(element_id)
        table = shape.find(".//a:tbl", NS)
        if table is not None:
            _audit_table(table, box, record, prefix, issues)
        chart = shape.find(".//c:chart", NS)
        if chart is not None:
            relation = rels.get(chart.get(q("r:id")))
            if relation is None or relation.kind != "chart" or not relation.part:
                issues.append(f"{prefix}: invalid native chart relationship")
            elif problem := check_chart(package, relation.part, record):
                issues.append(f"{prefix}: {problem}")
        embedded = shape.find("p:blipFill/a:blip", NS)
        if embedded is not None:
            relation = rels.get(embedded.get(q("r:embed")))
            if relation is None or relation.kind != "image" or not relation.part:
                issues.append(f"{prefix}: invalid image relationship")
            elif record is not None and _image_file(record, plan).read_bytes() != package.parts[relation.part]:
                issues.append(f"{prefix}: rendered image bytes differ from the source")
        if record:
            kind = record.get("kind")
            native = {"chart": chart, "table": table, "image": embedded, "equation": body}
            if native.get(kind) is None:
                issues.append(f"{prefix}: visual is missing the expected native {kind} object")
            if kind == "equation" and _paragraphs(body) != [str(record.get("text", "")).strip()]:
                issues.append(f"{prefix}: editable equation differs from the source text")
    for element_id in original_visuals.keys() - drawn:
        if not any(line.startswith(("Visual unavailable · ", "图表不可用 · ")) and
                   element_id in line.split(" · ") for line in notes):
            issues.append(f"{expected['slide_id']}: planned visual {element_id} missing without an explanation")
    if str(expected["single_claim"]) not in shown:
        issues.append(f"{expected['slide_id']}: the unique planned claim is missing from the slide")
    expected_title = str(expected.get("title") or expected["single_claim"])
    if written.get("P04 title") != [expected_title]:
        issues.append(f"{expected['slide_id']}: editable title disagrees with the speaking plan")
    expected_body = _lines(expected.get("body"))
    if expected_title != expected["single_claim"]:
        expected_body.insert(0, str(expected["single_claim"]))
    shown_body = written.get("P04 body", [])
    if shown_body != expected_body[:len(shown_body)] or any(line not in notes for line in expected_body[len(shown_body):]):
        issues.append(f"{expected['slide_id']}: editable supporting text or notes disagree with the speaking plan")
    source = str(expected.get("source_label") or "").strip()
    if source and written.get("P04 source") != [source] and source not in notes:
        issues.append(f"{expected['slide_id']}: expected evidence locator is absent from the editable deck")
    if any(BAD_TEXT.search(line) for line in [*shown, *notes]):
        issues.append(f"{expected['slide_id']}: presentation contains invalid/garbled Unicode")


def audit_deck(path, plan, template=None):
    """Check links, preserved template bytes, native data, notes and actual textbox capacity."""
    issues = []
    try:
        package = Package.read(path)
        info = _design(package)
        _verify_graph(package, info, template, issues)
        actual, expected = info["slides"], plan["slides"]
        if len(actual) != len(expected):
            issues.append("PPTX slide count disagrees with the speaking plan")
        if len({item["presentation_id"] for item in actual}) != len(actual):
            issues.append("PPTX contains duplicate slide IDs")
        notes_master = package.link(info["presentation"], "notesMaster")
        size = info["slide_size"]["cx"], info["slide_size"]["cy"]
        for item, slide in zip(actual, expected):
            if item["layout"] not in {layout["part"] for layout in info["layouts"]}:
                issues.append(f"{slide['slide_id']}: slide layout is absent from its master registration")
            _audit_page(package, item, slide, size, notes_master, plan, issues)
    except (OSError, ValueError, ET.ParseError, KeyError, TypeError, BadZipFile) as error:
        issues.append(f"Unreadable or invalid PPTX: {error}")
    return issues
