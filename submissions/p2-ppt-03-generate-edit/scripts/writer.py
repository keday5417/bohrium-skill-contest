"""Create editable academic slides and assets without modifying existing design parts."""

from pathlib import Path
from copy import deepcopy
import hashlib
import math
import re
import struct
import unicodedata
import zlib

from native_chart import CHART_MIME, WORKBOOK_MIME, Unchartable, chart_xml, validate_data, workbook
from opc import NS, Package, add, bounds, node, q, xml


PPT_MIME = "application/vnd.openxmlformats-officedocument.presentationml."
THEME_MIME = "application/vnd.openxmlformats-officedocument.theme+xml"
PRESENTATION = "ppt/presentation.xml"
SLIDE_SIZE = (12192000, 6858000)
PT = 12700
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
TITLE = {"title", "ctrTitle"}
BODY = {"body", "obj", "subTitle"}
FOLIO = {"ftr", "sldNum", "dt", "hdr"}


def tree_of(root):
    tree = root.find("p:cSld/p:spTree", NS)
    if tree is None:
        raise ValueError("Presentation part has no shape tree")
    return tree


def _tree(root, name=""):
    tree = add(add(root, "p:cSld", **({"name": name} if name else {})), "p:spTree")
    nv = add(tree, "p:nvGrpSpPr")
    add(nv, "p:cNvPr", id=1, name="")
    add(nv, "p:cNvGrpSpPr")
    add(nv, "p:nvPr")
    xf = _transform(add(tree, "p:grpSpPr"), (0, 0, 0, 0))
    add(xf, "a:chOff", x=0, y=0)
    add(xf, "a:chExt", cx=0, cy=0)
    return tree


def _transform(parent, box, prefix="a"):
    xf = add(parent, f"{prefix}:xfrm")
    add(xf, "a:off", x=box[0], y=box[1])
    add(xf, "a:ext", cx=box[2], cy=box[3])
    return xf


def _scheme(parent, name):
    return add(add(parent, "a:solidFill"), "a:schemeClr", val=name)


def _number(tree):
    return max((int(shape.get("id", "1")) for shape in tree.iter(q("p:cNvPr"))), default=1) + 1


def _nonvisual(shape, ident, name, kind, *, placeholder=None, description=None, text=False):
    nv = add(shape, f"p:nv{kind}Pr")
    attrs = {"id": ident, "name": name}
    if description:
        attrs["descr"] = description
    add(nv, "p:cNvPr", attrs)
    props = add(nv, f"p:cNv{kind}Pr", **({"txBox": 1} if text and placeholder is None else {}))
    if kind == "Pic":
        add(props, "a:picLocks", noChangeAspect=1)
    nvpr = add(nv, "p:nvPr")
    if placeholder is not None:
        add(nvpr, "p:ph", placeholder)


def _run(para, text, font, language, role, color, bold, style):
    run = add(para, "a:r")
    attrs = {"lang": language, "sz": round(font * 100)}
    if bold or "b" in style:
        attrs["b"] = style.get("b", "1")
    if "i" in style:
        attrs["i"] = style["i"]
    props = add(run, "a:rPr", attrs)
    if "fill" in style:
        props.append(deepcopy(style["fill"]))
    else:
        _scheme(props, color)
    font_role = "mj" if role == "title" else "mn"
    for script, suffix in (("latin", "lt"), ("ea", "ea"), ("cs", "cs")):
        add(props, f"a:{script}", typeface=style.get(script, f"+{font_role}-{suffix}"))
    element = add(run, "a:t")
    if text != text.strip():
        element.set(XML_SPACE, "preserve")
    element.text = text


def _text_body(parent, tag, lines, font, language, role, *, bullet=False, color="tx1", bold=False, style=None):
    style = style or {}
    body = add(parent, tag)
    props = add(body, "a:bodyPr", lIns=0, rIns=0, tIns=0, bIns=0, wrap="square",
                anchor=style.get("anchor", "t"))
    add(props, "a:noAutofit")
    add(body, "a:lstStyle")
    for line in lines or [""]:
        para = add(body, "a:p")
        pp = add(para, "a:pPr", marL=235000 if bullet else 0, indent=-200000 if bullet else 0,
                 algn=style.get("align", "l"))
        add(add(pp, "a:lnSpc"), "a:spcPct", val=115000)
        add(add(pp, "a:spcBef"), "a:spcPts", val=0)
        add(add(pp, "a:spcAft"), "a:spcPts", val=450 if bullet else 0)
        if bullet:
            add(pp, "a:buChar", char="•")
        else:
            add(pp, "a:buNone")
        for index, segment in enumerate(line.split("\n")):
            if index:
                add(para, "a:br")
            _run(para, segment, font, language, role, color, bold, style)
        add(para, "a:endParaRPr", lang=language, sz=round(font * 100))
    return body


def _shape(tree, ident, name, box, *, lines=None, font=18, language="en-US", role="", bullet=False,
           color="tx1", fill=None, bold=False, placeholder=None, style=None):
    shape = add(tree, "p:sp")
    _nonvisual(shape, ident, name, "Sp", placeholder=placeholder, text=lines is not None)
    props = add(shape, "p:spPr")
    if box is not None:
        _transform(props, box)
    if placeholder is None:
        add(add(props, "a:prstGeom", prst="rect"), "a:avLst")
        if fill:
            _scheme(props, fill)
        else:
            add(props, "a:noFill")
        add(add(props, "a:ln"), "a:noFill")
    if lines is not None:
        _text_body(shape, "p:txBody", lines, font, language, role, bullet=bullet,
                   color=color, bold=bold, style=style)
    return shape


def _clr_map(root):
    attrs = {key: key for key in ("accent1", "accent2", "accent3", "accent4", "accent5", "accent6", "hlink", "folHlink")}
    add(root, "p:clrMap", attrs, bg1="lt1", tx1="dk1", bg2="lt2", tx2="dk2")


def _clr_override(root):
    add(add(root, "p:clrMapOvr"), "a:masterClrMapping")


def _default_theme():
    theme = node("a:theme", name="P03 Academic")
    elements = add(theme, "a:themeElements")
    clr = add(elements, "a:clrScheme", name="Ink and teal")
    palette = {
        "dk1": "142D3D", "lt1": "FFFFFF", "dk2": "425968", "lt2": "EAF3F5",
        "accent1": "12636D", "accent2": "3B5795", "accent3": "A34F1E", "accent4": "6A527D",
        "accent5": "4D6D45", "accent6": "805A28", "hlink": "174F86", "folHlink": "634971",
    }
    for name, color in palette.items():
        add(add(clr, f"a:{name}"), "a:srgbClr", val=color)
    fonts = add(elements, "a:fontScheme", name="Academic")
    for weight in ("majorFont", "minorFont"):
        family = add(fonts, f"a:{weight}")
        add(family, "a:latin", typeface="Arial")
        add(family, "a:ea", typeface="")
        add(family, "a:cs", typeface="")
        for script, typeface in (("Hans", "Noto Sans CJK SC"), ("Hant", "Noto Sans CJK TC"), ("Jpan", "Noto Sans CJK JP")):
            add(family, "a:font", script=script, typeface=typeface)
    formats = add(elements, "a:fmtScheme", name="Academic")
    fills = add(formats, "a:fillStyleLst")
    lines = add(formats, "a:lnStyleLst")
    for thickness in (6350, 12700, 19050):
        _scheme(fills, "phClr")
        line = add(lines, "a:ln", w=thickness, cap="flat", cmpd="sng", algn="ctr")
        _scheme(line, "phClr")
        add(line, "a:prstDash", val="solid")
    effects = add(formats, "a:effectStyleLst")
    backgrounds = add(formats, "a:bgFillStyleLst")
    for _ in range(3):
        add(add(effects, "a:effectStyle"), "a:effectLst")
        _scheme(backgrounds, "phClr")
    return theme


def _default_design(size, layout_id):
    width, height = size
    margin = width * 6 // 100
    anchor = {
        "title": (margin, height * 11 // 100, width - 2 * margin, height * 15 // 100),
        "body": (margin, height * 32 // 100, width - 2 * margin, height * 52 // 100),
    }
    master = node("p:sldMaster")
    tree = _tree(master, "Academic Master")
    _shape(tree, 2, "Academic accent", (margin, height * 6 // 100, width // 12, height // 180), fill="accent1")
    _shape(tree, 3, "Academic separator", (margin, height * 90 // 100, width - 2 * margin, height // 560), fill="accent1")
    _shape(tree, 4, "Title Placeholder", anchor["title"], lines=[""], font=32, role="title", placeholder={"type": "title"})
    _shape(tree, 5, "Body Placeholder", anchor["body"], lines=[""], font=21,
           placeholder={"type": "body", "idx": "1"})
    _clr_map(master)
    add(add(master, "p:sldLayoutIdLst"), "p:sldLayoutId", {q("r:id"): layout_id}, id=2147483649)
    add(master, "p:hf", dt=0, ftr=0, sldNum=0)
    styles = add(master, "p:txStyles")
    for role, size_pt in (("titleStyle", 32), ("bodyStyle", 21), ("otherStyle", 18)):
        add(add(add(styles, f"p:{role}"), "a:lvl1pPr"), "a:defRPr", sz=100 * size_pt)
    layout = node("p:sldLayout", type="obj", preserve=1)
    tree = _tree(layout, "Academic Content")
    _shape(tree, 2, "Title Placeholder", None, lines=[""], font=32, role="title", placeholder={"type": "title"})
    _shape(tree, 3, "Body Placeholder", None, lines=[""], font=21,
           placeholder={"type": "body", "idx": "1"})
    _clr_override(layout)
    return master, layout


def new_package():
    """Create a deck seed with a real master, theme, layout, and notes master."""
    package = Package()
    master_part = "ppt/slideMasters/slideMaster1.xml"
    layout_part = "ppt/slideLayouts/slideLayout1.xml"
    theme_part = "ppt/theme/theme1.xml"
    master, layout = _default_design(SLIDE_SIZE, "rId1")
    package.put(master_part, xml(master), PPT_MIME + "slideMaster+xml")
    package.put(layout_part, xml(layout), PPT_MIME + "slideLayout+xml")
    package.put(theme_part, xml(_default_theme()), THEME_MIME)
    package.connect(master_part, "slideLayout", layout_part, "rId1")
    package.connect(master_part, "theme", theme_part)
    package.connect(layout_part, "slideMaster", master_part)
    root = node("p:presentation")
    rid = package.connect(PRESENTATION, "slideMaster", master_part)
    add(add(root, "p:sldMasterIdLst"), "p:sldMasterId", {q("r:id"): rid}, id=2147483648)
    add(root, "p:sldIdLst")
    add(root, "p:sldSz", cx=SLIDE_SIZE[0], cy=SLIDE_SIZE[1])
    add(root, "p:notesSz", cx=6858000, cy=9144000)
    add(root, "p:defaultTextStyle")
    package.put(PRESENTATION, xml(root), PPT_MIME + "presentation.main+xml")
    package.connect("", "officeDocument", PRESENTATION)
    _ensure_notes_master(package, PRESENTATION)
    return package


def _note_master():
    root = node("p:notesMaster")
    tree = _tree(root, "Academic Notes")
    _shape(tree, 2, "Slide Preview", (685800, 685800, 5486400, 3086100), placeholder={"type": "sldImg"})
    _shape(tree, 3, "Speaker Notes", (685800, 4114800, 5486400, 4114800), lines=[""], font=12,
           placeholder={"type": "body", "idx": "1"})
    _clr_map(root)
    add(root, "p:hf", hdr=0, ftr=0, dt=0, sldNum=0)
    add(add(add(root, "p:notesStyle"), "a:lvl1pPr"), "a:defRPr", sz=1200)
    return root


def _ensure_notes_master(package, presentation):
    root = package.root(presentation)
    current = root.find("p:notesMasterIdLst", NS)
    known = package.links(presentation, "notesMaster")
    if len(known) > 1:
        raise ValueError("Multiple distinct notes masters cannot be selected implicitly")
    if current is not None and len(current) and known:
        return known[0]
    if known:
        master_part = known[0]
        rid = next(key for key, record in package.rels(presentation).items() if record.part == master_part)
    else:
        master_part = package.next_name("ppt/notesMasters", "notesMaster")
        package.put(master_part, xml(_note_master()), PPT_MIME + "notesMaster+xml")
        slides_master = package.links(presentation, "slideMaster")
        theme = next((name for master in slides_master for name in package.links(master, "theme")), None)
        if theme is None:
            theme = package.next_name("ppt/theme", "theme")
            package.put(theme, xml(_default_theme()), THEME_MIME)
        package.connect(master_part, "theme", theme)
        rid = package.connect(presentation, "notesMaster", master_part)
    if current is None:
        current = node("p:notesMasterIdLst")
        masters = root.find("p:sldMasterIdLst", NS)
        root.insert(list(root).index(masters) + 1 if masters is not None else 0, current)
    add(current, "p:notesMasterId", {q("r:id"): rid})
    if root.find("p:notesSz", NS) is None:
        slide_size = root.find("p:sldSz", NS)
        root.insert(list(root).index(slide_size) + 1 if slide_size is not None else len(root),
                    node("p:notesSz", cx=6858000, cy=9144000))
    package.put(presentation, xml(root, original=package.parts[presentation]), package.types[presentation])
    return master_part


def _insert(tree, shape):
    extension = tree.find("p:extLst", NS)
    tree.insert(list(tree).index(extension) if extension is not None else len(tree), shape)


def _run_style(run):
    result = {}
    if run is not None:
        for key in ("b", "i", "sz"):
            if key in run.attrib:
                result[key] = run.get(key)
        for script in ("latin", "ea", "cs"):
            child = run.find(f"a:{script}", NS)
            if child is not None and child.get("typeface"):
                result[script] = child.get("typeface")
        fill = run.find("a:solidFill", NS)
        if fill is not None:
            result["fill"] = fill
    return result


def _paragraph_style(shape):
    result = {}
    for path in ("p:txBody/a:lstStyle/a:lvl1pPr/a:defRPr", "p:txBody/a:p/a:pPr/a:defRPr",
                 "p:txBody/a:p/a:endParaRPr", "p:txBody/a:p/a:r/a:rPr"):
        result.update(_run_style(shape.find(path, NS)))
    for path in ("p:txBody/a:lstStyle/a:lvl1pPr", "p:txBody/a:p/a:pPr"):
        para = shape.find(path, NS)
        if para is not None and para.get("algn") in {"l", "ctr", "r", "just", "dist"}:
            result["align"] = para.get("algn")
    return result


def attach_notes(package, part, notes, language="en-US"):
    """Update the body placeholder on existing notes or add a linked notes page."""
    if isinstance(notes, list):
        lines = notes
    else:
        lines = str(notes).splitlines()
    known = package.link(part, "notesSlide", required=False)
    if known:
        root = package.root(known)
        tree = tree_of(root)
        body_shape = next((shape for shape in tree if _placeholder_type(shape) == "body"), None)
        if body_shape is not None:
            style = _paragraph_style(body_shape)
            current = _font_size(style, 12)
            body = body_shape.find("p:txBody", NS)
            extension = body_shape.find("p:extLst", NS)
            if body is not None:
                body_shape.remove(body)
            updated = _text_body(body_shape, "p:txBody", lines, current, language, "notes", style=style)
            if extension is not None:
                body_shape.remove(updated)
                body_shape.insert(list(body_shape).index(extension), updated)
        else:
            temp = node("p:spTree")
            _insert(tree, _shape(temp, _number(tree), "Speaker Notes", None, lines=lines, font=12, language=language,
                                 placeholder={"type": "body", "idx": "1"}))
        package.put(known, xml(root, original=package.parts[known]), package.types[known])
        return known
    presentation = package.link("", "officeDocument")
    master = _ensure_notes_master(package, presentation)
    master_tree = tree_of(package.root(master))
    placeholders = {_placeholder_type(shape): shape.find("./*/p:nvPr/p:ph", NS).attrib
                    for shape in master_tree if _placeholder_type(shape) in {"sldImg", "body"}}
    root = node("p:notes")
    tree = _tree(root)
    _shape(tree, 2, "Slide Image", None, placeholder=placeholders.get("sldImg", {"type": "sldImg"}))
    _shape(tree, 3, "Speaker Notes", None, lines=lines, font=12, language=language,
           placeholder=placeholders.get("body", {"type": "body", "idx": "1"}))
    _clr_override(root)
    notes_part = package.next_name("ppt/notesSlides", "notesSlide")
    package.put(notes_part, xml(root), PPT_MIME + "notesSlide+xml")
    package.connect(part, "notesSlide", notes_part)
    package.connect(notes_part, "slide", part)
    package.connect(notes_part, "notesMaster", master)
    return notes_part


def _placeholder_type(shape):
    ph = shape.find("./*/p:nvPr/p:ph", NS)
    return ph.get("type", "obj") if ph is not None else None


def _font_size(style, default):
    try:
        value = int(style.get("sz", "")) / 100
    except (ValueError, TypeError):
        return default
    return min(96, max(8, value))


def _width(text, font):
    width = 0
    for char in text:
        if unicodedata.combining(char) or char in {"\u200d", "\u200b"}:
            continue
        if unicodedata.east_asian_width(char) in {"W", "F"} or ord(char) >= 0x1F000:
            width += 1.05
        elif char in "iIl1 !|'.,:;":
            width += 0.31
        elif char in "MW@%&":
            width += 0.94
        else:
            width += 0.68 if char.isupper() else 0.59
    return width * font * PT


def _wrap(text, font, width):
    if width <= 0:
        return math.inf
    tokens = re.findall(r"[^\s\u2e80-\u9fff\uf900-\ufaff]+|[\u2e80-\u9fff\uf900-\ufaff]|\s+", text)
    count, current = 1, 0
    for token in tokens:
        unit = _width(token, font)
        if token.isspace():
            current += unit if current else 0
        elif unit > width:
            if current:
                count += 1
            breaks = math.ceil(unit / width) - 1
            count += breaks
            current = unit - breaks * width
        elif current + unit > width:
            count += 1
            current = unit
        else:
            current += unit
    return count


def text_fits(lines, box, font, *, bullet=False):
    """Conservative capacity estimate in EMU; real renderer measurements remain separate."""
    allowance = (box[2] - (235000 if bullet else 0)) * 0.96
    count = sum(_wrap(segment, font, allowance) for line in lines for segment in line.split("\n"))
    needed = count * font * PT * 1.25 + (len(lines) * 4.5 * PT if bullet else 0)
    return needed <= box[3]


def _fit(lines, box, largest, minimum, *, bullet=False):
    for size in range(round(largest * 2), round(minimum * 2) - 1, -1):
        size = size / 2
        if text_fits(lines, box, size, bullet=bullet):
            return size
    return None


def _valid(box, size):
    return (box is not None and len(box) == 4 and all(isinstance(value, int) for value in box)
            and min(box[:2]) >= 0 and min(box[2:]) > 0
            and box[0] + box[2] <= size[0] and box[1] + box[3] <= size[1])


def _overlap(first, second):
    return (first[0] < second[0] + second[2] and second[0] < first[0] + first[2]
            and first[1] < second[1] + second[3] and second[1] < first[1] + first[3])


def _free(region, obstacles, minimum):
    x, y, w, h = region
    if w < minimum[0] or h < minimum[1]:
        return None
    nearby = [box for box in obstacles if _overlap(box, region)]
    if not nearby:
        return region
    edges = sorted({x, x + w, *(max(x, min(x + w, edge)) for box in nearby
                                for edge in (box[0], box[0] + box[2]))})
    winner, area = None, 0
    for index, left in enumerate(edges):
        for right in edges[index + 1:]:
            if right - left < minimum[0]:
                continue
            occupied = sorted((box[1], box[1] + box[3]) for box in nearby
                              if box[0] < right and box[0] + box[2] > left)
            top = y
            for first, last in [*occupied, (y + h, y + h)]:
                if first - top >= minimum[1] and (first - top) * (right - left) > area:
                    winner = (left, top, right - left, first - top)
                    area = winner[2] * winner[3]
                top = max(top, last)
    return winner


def _effective_layout(package, layout_part, size):
    layout = package.root(layout_part)
    master_part = package.link(layout_part, "slideMaster")
    master = package.root(master_part)
    master_shapes = list(tree_of(master))
    layout_shapes = list(tree_of(layout))
    slots = {}
    for shape in layout_shapes:
        kind = _placeholder_type(shape)
        if kind not in TITLE | BODY | FOLIO:
            continue
        category = "title" if kind in TITLE else "body" if kind in BODY else kind
        equivalents = TITLE if category == "title" else BODY if category == "body" else {kind}
        master_shape = next((item for item in master_shapes if _placeholder_type(item) == kind), None)
        if master_shape is None:
            master_shape = next((item for item in master_shapes if _placeholder_type(item) in equivalents), None)
        style = {}
        style_kind = {"title": "titleStyle", "body": "bodyStyle"}.get(category, "otherStyle")
        default = master.find(f"p:txStyles/p:{style_kind}/a:lvl1pPr", NS)
        if default is not None:
            style.update(_run_style(default.find("a:defRPr", NS)))
            if default.get("algn"):
                style["align"] = default.get("algn")
        if master_shape is not None:
            style.update(_paragraph_style(master_shape))
        style.update(_paragraph_style(shape))
        box = bounds(shape) or (bounds(master_shape) if master_shape is not None else None)
        if _valid(box, size) and category not in slots:
            attrs = dict(shape.find("./*/p:nvPr/p:ph", NS).attrib)
            slots[category] = (box, attrs, style)
    obstacles = []
    for shape in [*layout_shapes, *(master_shapes if layout.get("showMasterSp") not in {"0", "false"} else [])]:
        box = bounds(shape)
        kind = _placeholder_type(shape)
        if not _valid(box, size) or (kind is not None and kind not in FOLIO):
            continue
        if box[2] * box[3] > (size[0] * size[1]) * 0.58:
            continue
        title = slots.get("title")
        if (title and kind is None and shape.tag == q("p:sp") and not any(node.text for node in shape.iter(q("a:t")))
                and all(box[axis] <= title[0][axis] and
                        box[axis] + box[axis + 2] >= title[0][axis] + title[0][axis + 2] for axis in (0, 1))):
            # A filled header behind the title placeholder is part of its authored style.
            continue
        obstacles.append(box)
    return slots, obstacles


def _language(value):
    value = str(value or "en-US")
    aliases = {"chinese": "zh-CN", "中文": "zh-CN", "英文": "en-US", "english": "en-US"}
    normalized = aliases.get(value.casefold(), value)
    return normalized if re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*", normalized) else "en-US"


def image_dimensions(data):
    """Read PNG/JPEG source geometry with the standard library."""
    signature = b"\x89PNG\r\n\x1a\n"
    if data.startswith(signature):
        at, first, ended, pixels, dim = len(signature), True, False, False, ()
        while at + 12 <= len(data):
            length, kind = struct.unpack_from(">I4s", data, at)
            end = at + 12 + length
            if end > len(data) or zlib.crc32(data[at + 4:end - 4]) != int.from_bytes(data[end - 4:end], "big"):
                raise ValueError("PNG has invalid chunk length or checksum")
            if first:
                if kind != b"IHDR" or length != 13:
                    raise ValueError("PNG has no valid dimensions")
                dim = struct.unpack_from(">II", data, at + 8)
                first = False
            if kind == b"IDAT":
                pixels = True
            if kind == b"IEND":
                ended = length == 0
                break
            at = end
        if not ended or not pixels:
            raise ValueError("PNG has no complete image data")
        kind = "png"
    elif data.startswith(b"\xff\xd8") and data.rstrip().endswith(b"\xff\xd9"):
        at, dim = 2, ()
        sof = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
        while at < len(data) and data[at] == 0xFF:
            while at < len(data) and data[at] == 0xFF:
                at += 1
            if at + 2 >= len(data):
                break
            mark = data[at]
            at += 1
            if mark in {0, 0xD9, 0xDA}:
                break
            if mark == 1 or 0xD0 <= mark <= 0xD7:
                continue
            segment_length = int.from_bytes(data[at:at + 2], "big")
            if segment_length < 2 or at + segment_length > len(data):
                break
            if mark in sof and segment_length >= 8:
                height, width = struct.unpack_from(">HH", data, at + 3)
                dim = (width, height)
                break
            at += segment_length
        kind = "jpeg"
    else:
        raise ValueError("Image must contain actual PNG or JPEG data")
    if not dim or min(dim) < 1 or max(dim) > 100000:
        raise ValueError("Image dimensions are unavailable or unsupported")
    return kind, dim


def contain(image_size, box):
    x, y, width, height = box
    source_width, source_height = image_size
    factor = min(width / source_width, height / source_height)
    cx, cy = round(source_width * factor), round(source_height * factor)
    if min(cx, cy) < 1:
        raise ValueError("Image aspect ratio is too extreme for the requested box")
    return x + (width - cx) // 2, y + (height - cy) // 2, cx, cy


def _picture(tree, package, slide, ident, name, description, asset, box):
    path = Path(asset.get("path") or "")
    if not path.is_file() or path.stat().st_size > 48 * 1024 ** 2:
        raise ValueError("Image is missing or exceeds 48 MiB")
    data = path.read_bytes()
    extension, size = image_dimensions(data)
    digest = hashlib.sha256(data).hexdigest()
    fitted = contain(size, box)
    media = f"ppt/media/p03-{digest}.{extension}"
    package.put(media, data, "image/" + extension)
    rid = package.connect(slide, "image", media)
    shape = add(tree, "p:pic")
    _nonvisual(shape, ident, name, "Pic", description=description)
    fill = add(shape, "p:blipFill")
    add(fill, "a:blip", {q("r:embed"): rid})
    add(add(fill, "a:stretch"), "a:fillRect")
    props = add(shape, "p:spPr")
    _transform(props, fitted)
    add(add(props, "a:prstGeom", prst="rect"), "a:avLst")
    return shape, fitted, {"image_size": list(size), "source_size": list(size), "source_sha256": digest,
                           "asset_part": media, "fit": "contain", "container_emu": list(box)}


def _graphic(tree, ident, name, description, box, uri):
    frame = add(tree, "p:graphicFrame")
    _nonvisual(frame, ident, name, "GraphicFrame", description=description)
    _transform(frame, box, "p")
    return frame, add(add(frame, "a:graphic"), "a:graphicData", uri=uri)


def _table_geometry(rows, box):
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], list) or not rows[0]:
        raise ValueError("Native table needs a rectangular array of exact cell strings")
    cols = len(rows[0])
    if any(not isinstance(row, list) or len(row) != cols or
           any(not isinstance(cell, str) for cell in row) for row in rows):
        raise ValueError("Native table needs a rectangular array of exact cell strings")
    if cols > 16 or len(rows) > 60:
        raise ValueError("Native table exceeds the per-slide dimensions limit")
    weights = [max(4, min(24, max(_width(row[col], 1) / PT for row in rows))) for col in range(cols)]
    widths = [int(box[2] * weight / sum(weights)) for weight in weights]
    widths[-1] += box[2] - sum(widths)
    horizontal, vertical = 45000, 33000
    for font in range(16, 10, -1):
        if min(widths) - 2 * horizontal < 2 * font * PT:
            continue
        heights = []
        for row in rows:
            needed = max(sum(_wrap(line, font, (width - 2 * horizontal) * 0.96)
                             for line in cell.split("\n")) for width, cell in zip(widths, row))
            heights.append(round(needed * font * PT * 1.25) + 2 * vertical)
        if sum(heights) <= box[3]:
            return widths, heights, font, horizontal, vertical
    raise ValueError("Native table exceeds available readable area")


def _table(tree, ident, name, description, asset, box, language):
    rows = asset.get("rows")
    widths, heights, font, horizontal, vertical = _table_geometry(rows, box)
    fitted = (box[0], box[1] + (box[3] - sum(heights)) // 2, box[2], sum(heights))
    frame, data = _graphic(tree, ident, name, description, fitted, NS["a"] + "/table")
    table = add(data, "a:tbl")
    add(table, "a:tblPr", firstRow=1, bandRow=1)
    grid = add(table, "a:tblGrid")
    for width in widths:
        add(grid, "a:gridCol", w=width)
    for index, (row, height) in enumerate(zip(rows, heights)):
        record = add(table, "a:tr", h=height)
        for entry in row:
            cell = add(record, "a:tc")
            _text_body(cell, "a:txBody", [entry], font, language, "cell", color="bg1" if not index else "tx1",
                       bold=not index)
            props = add(cell, "a:tcPr", marL=horizontal, marR=horizontal, marT=vertical, marB=vertical)
            _scheme(props, "accent1" if not index else "bg2" if index % 2 else "bg1")
    return frame, fitted, {"rows": rows}


def _chart(tree, package, slide, ident, name, description, asset, box, language):
    categories, series = asset.get("categories"), asset.get("series")
    validate_data(categories, series)
    kind = str(asset.get("chart_type", "column")).casefold()
    if kind not in {"bar", "column", "line"}:
        raise ValueError("Native chart type must be bar, column, or line")
    workbook_part = package.next_name("ppt/embeddings", "p03Data", "xlsx")
    chart_part = package.next_name("ppt/charts", "p03Chart")
    package.put(workbook_part, workbook(categories, series), WORKBOOK_MIME)
    relation = package.connect(chart_part, "package", workbook_part)
    data = chart_xml(categories, series, kind, str(asset.get("unit") or ""), language, relation)
    package.put(chart_part, xml(data), CHART_MIME)
    rid = package.connect(slide, "chart", chart_part)
    frame, contents = _graphic(tree, ident, name, description, box, NS["c"])
    add(contents, "c:chart", {q("r:id"): rid})
    return frame, box, {"asset_part": chart_part, "workbook_part": workbook_part,
                        "categories": categories, "series": series, "chart_type": kind}


def _caption(asset):
    chinese = _language(asset.get("language")).startswith("zh")
    label = str(asset.get("label") or asset.get("number") or "")
    caption = str(asset.get("caption") or "")
    if label and not caption.lstrip().startswith(label):
        caption = (label + "  " + caption).strip()
    unit = str(asset.get("unit") or "")
    if unit:
        caption = (caption + (f"  （单位：{unit}）" if chinese else f"  (Unit {unit})")).strip()
    return caption


def _missing(asset, part, reason, warnings=None):
    record = {"element_id": asset.get("element_id"), "kind": asset.get("kind"), "part": part,
              "status": "unverified_or_missing", "reason": reason, "source": asset.get("source"),
              "caption": _caption(asset), "label": asset.get("label"), "unit": asset.get("unit")}
    if warnings is not None:
        warnings.append({"code": "visual_unavailable", **record})
    return record


def _draw_visual(package, part, asset, tree, box, language, ident):
    kind = asset["kind"]
    element_id = asset["element_id"]
    name = f"P03 visual {element_id}"
    caption = _caption(asset)
    if kind == "image":
        shape, drawn, details = _picture(tree, package, part, ident, name, caption, asset, box)
    elif kind == "table":
        shape, drawn, details = _table(tree, ident, name, caption, asset, box, language)
    elif kind == "chart":
        try:
            shape, drawn, details = _chart(tree, package, part, ident, name, caption, asset, box, language)
        except Unchartable as error:
            rows = [["Category", *(series["name"] for series in asset["series"])]]
            rows.extend([cat, *(series["values"][i] for series in asset["series"])]
                        for i, cat in enumerate(asset["categories"]))
            shape, drawn, details = _table(tree, ident, name, caption, {"rows": rows}, box, language)
            details.update(requested_kind="chart", treatment="exact_values_native_table", reason=str(error))
            kind = "table"
    else:
        raise ValueError("Visual type must be chart, table, or image")
    return shape, {"element_id": element_id, "kind": kind, "part": part, "status": "observed_fact",
                   "shape_id": ident, "bbox_emu": list(drawn), "caption": caption, "language": language,
                   "source": asset.get("source"), "label": asset.get("label"), "unit": asset.get("unit"), **details}


def _find_caption(tree, shape, asset):
    if asset.get("caption_shape_id") is not None:
        selector = str(asset["caption_shape_id"])
        return next((candidate for candidate in tree if _shape_id(candidate) == selector), None)
    names = {f"P03 caption {asset['element_id']}"}
    shape_name = _shape_name(shape) if shape is not None else ""
    if shape_name.startswith("P03 visual "):
        names.add(shape_name.replace("P03 visual ", "P03 caption ", 1))
    return next((candidate for candidate in tree if _shape_name(candidate) in names), None)


def _shape_id(shape):
    props = shape.find("./*/p:cNvPr", NS)
    return props.get("id") if props is not None else None


def _shape_name(shape):
    props = shape.find("./*/p:cNvPr", NS)
    return props.get("name", "") if props is not None else ""


def _caption_geometry(box, caption):
    x, y, w, h = box
    limit = min(1250000, h // 2)
    for height in range(230000, limit + 20000, 20000):
        caption_box = (x, y + h - height, w, height)
        font = _fit([caption], caption_box, 11.5, 9.5)
        if font is not None and h - height > 650000:
            return (x, y, w, h - height - 35000), caption_box, font
    raise ValueError("Complete caption does not fit beside the visual")


def _external_caption(box, caption, obstacles, size):
    for height in (240000, 400000, 570000):
        for y in (box[1] + box[3] + 40000, box[1] - height - 40000):
            trial = (box[0], y, box[2], height)
            if _valid(trial, size) and not any(_overlap(trial, other) for other in obstacles):
                font = _fit([caption], trial, 11.5, 9.5)
                if font is not None:
                    return trial, font
    return None, None


def _parent(tree, shape):
    return next((parent for parent in tree.iter() if any(item is shape for item in parent)), None)


def _drawing_relationships(root):
    prefix = "{" + NS["r"] + "}"
    return {value for item in root.iter() for key, value in item.attrib.items() if key.startswith(prefix)}


def _detach_old_visual_links(package, part, slide, previous):
    retained = _drawing_relationships(slide)
    for rid in _drawing_relationships(previous) - retained:
        relationship = package.rels(part).get(rid)
        if relationship is not None and relationship.kind in {"image", "chart", "chartEx"}:
            package.detach(part, rid)


def update_visual(package, part, root, shape, asset, size, *, language="en-US", warnings=None):
    """Add or replace one visual without altering its former shared data parts."""
    tree = tree_of(root)
    language = _language(asset.get("language") or language)
    asset = {**asset, "language": language,
             "element_id": str(asset.get("element_id") or f"asset-{_number(tree)}")}
    caption = _caption(asset)
    existing_caption = _find_caption(tree, shape, asset)
    prior_caption_box = bounds(existing_caption) if existing_caption is not None else None
    obstacles = [b for candidate in tree if candidate is not shape and candidate is not existing_caption
                 and _valid(b := bounds(candidate), size)]
    try:
        if asset.get("bbox_emu") is not None:
            box = tuple(asset["bbox_emu"])
        elif shape is not None:
            box = bounds(shape)
        else:
            width, height = size
            layout = package.link(part, "slideLayout", required=False)
            if layout:
                _, layers = _effective_layout(package, layout, size)
                obstacles.extend(layers)
            box = _free((width // 16, height // 5, width * 7 // 8, height * 2 // 3),
                        obstacles, (width // 5, height // 5))
        if not _valid(box, size):
            raise ValueError("Visual has no valid placement on this page")
        parent = _parent(tree, shape) if shape is not None else tree
        if parent is not tree:
            raise ValueError("Grouped visual replacement requires an ungrouped top-level shape")
        if shape is None and any(_overlap(box, other) for other in obstacles):
            raise ValueError("Visual placement intersects an existing shape")
        caption_box = None
        caption_font = None
        if caption:
            if _valid(prior_caption_box, size) and not _overlap(box, prior_caption_box):
                caption_font = _fit([caption], prior_caption_box, 11.5, 9.5)
                if caption_font is not None:
                    caption_box = prior_caption_box
            if caption_box is None and shape is not None:
                caption_box, caption_font = _external_caption(box, caption, obstacles, size)
            if caption_box is None:
                box, caption_box, caption_font = _caption_geometry(box, caption)
        holder = node("p:spTree")
        ident = int(_shape_id(shape)) if shape is not None else _number(tree)
        replacement, receipt = _draw_visual(package, part, asset, holder, box, language, ident)
        if shape is not None:
            position = list(tree).index(shape)
            tree.remove(shape)
            tree.insert(position, replacement)
        else:
            _insert(tree, replacement)
        if caption_box is not None:
            slot = node("p:spTree")
            caption_id = int(_shape_id(existing_caption)) if existing_caption is not None else _number(tree)
            style = _paragraph_style(existing_caption) if existing_caption is not None else {}
            label = _shape(slot, caption_id, f"P03 caption {asset['element_id']}", caption_box,
                           lines=[caption], font=caption_font, language=language, color="tx2", style=style)
            if existing_caption is not None:
                index = list(tree).index(existing_caption)
                tree.remove(existing_caption)
                tree.insert(index, label)
            else:
                _insert(tree, label)
            receipt.update(caption_shape_id=caption_id, caption_bbox_emu=list(caption_box))
        if shape is not None:
            _detach_old_visual_links(package, part, root, shape)
        if receipt.get("requested_kind") == "chart" and warnings is not None:
            warnings.append({"code": "chart_precision_fallback", "status": "unverified_or_missing",
                             "part": part, "element_id": asset["element_id"],
                             "reason": f"{receipt['reason']} The exact cells remain in an editable table."})
        return receipt
    except (ValueError, OSError, KeyError, TypeError) as error:
        record = _missing(asset, part, str(error), warnings)
        if shape is not None:
            record["retained_existing"] = True
        return record


def _source_line(evidence, language):
    output = []
    for entry in evidence:
        if isinstance(entry, dict):
            location = entry.get("locator") or entry.get("location")
            if isinstance(location, dict):
                location = ", ".join(str(value) for value in location.values())
            source = entry.get("label") or entry.get("source_id") or entry.get("source")
            visible = " · ".join(str(value) for value in (source, location) if isinstance(value, str) and value)
        else:
            visible = str(entry)
        if visible and visible not in output:
            output.append(visible)
    return ("材料定位  " if language.startswith("zh") else "Sources  ") + "  /  ".join(output) if output else ""


def _visual_layout(body, count, has_bullets):
    x, y, width, height = body
    gap = width * 3 // 100
    if count == 1 and has_bullets:
        left = width * 40 // 100
        return (x, y, left, height), [(x + left + gap, y, width - left - gap, height)]
    if has_bullets:
        top = height * 38 // 100
        body = (x, y, width, top)
        gap_y = height * 5 // 100
        y += top + gap_y
        height -= top + gap_y
    tile = (width - (count - 1) * gap) // count
    return body, [(x + index * (tile + gap), y, tile, height) for index in range(count)]


def _visual_candidate(asset):
    kind = asset.get("kind")
    if kind == "image":
        return bool(asset.get("path") and Path(asset["path"]).is_file())
    if kind == "chart":
        return bool(asset.get("categories") and asset.get("series"))
    return kind == "table" and bool(asset.get("rows"))


def _place_text(tree, warnings, receipt, role, lines, box, slot, language, *, target_size, min_size, bullet=False):
    if not lines:
        return []
    style = slot[2] if slot else {}
    preferred = _font_size(style, target_size)
    min_size = min(preferred, min_size)
    shown = list(lines) if box is not None else []
    font = _fit(shown, box, preferred, min_size, bullet=bullet) if shown else None
    while shown and font is None:
        shown.pop()
        if shown:
            font = _fit(shown, box, preferred, min_size, bullet=bullet)
    if shown:
        ident = _number(tree)
        _shape(tree, ident, f"P03 {role}", box, lines=shown, font=font, language=language, role=role,
               bullet=bullet, bold=role == "title", style=style, placeholder=slot[1] if slot else None,
               color="tx2" if role == "source" else "tx1")
        receipt["text_boxes"].append({"shape_id": ident, "role": role, "bbox_emu": list(box),
                                      "font_pt": font, "lines": shown})
        if role in {"title", "body"}:
            receipt[f"{role}_shape_id"] = ident
    rest = lines[len(shown):]
    if rest and warnings is not None:
        warnings.append({"code": "text_moved_to_notes", "slide_id": receipt["slide_id"], "part": receipt["part"],
                         "role": role, "status": "unverified_or_missing",
                         "reason": "Content exceeded the slide's readable text area and was retained in notes."})
    return rest


def compose_slide(package, part, layout_part, slide, size, *, warnings=None):
    """Compose a slide on its chosen real layout and retain full material in speaker notes."""
    language = _language(slide.get("language"))
    slide_id = str(slide["slide_id"])
    root = node("p:sld")
    tree = _tree(root, f"P03:{slide_id}")
    _clr_override(root)
    receipt = {"slide_id": slide_id, "part": part, "layout_part": layout_part, "text_boxes": [], "visuals": []}
    slots, obstacles = _effective_layout(package, layout_part, size)
    width, height = size
    margin = width * 6 // 100
    full_width = width - 2 * margin
    title_slot = slots.get("title")
    title_box = title_slot[0] if title_slot else None
    if not title_box or any(_overlap(title_box, item) for item in obstacles):
        title_box = _free((margin, height * 10 // 100, full_width, height * 20 // 100),
                          obstacles, (width // 2, height // 12))
    if title_box is None:
        raise ValueError(f"No title area on slide {slide_id}")
    excess = _place_text(tree, None, receipt, "title", [slide["title"]], title_box, title_slot, language,
                         target_size=32, min_size=19)
    if excess:
        expanded = _free((margin, height * 10 // 100, full_width, height * 34 // 100),
                         obstacles, (width // 2, height // 7))
        if expanded is None or _fit(excess, expanded, 32, 19) is None:
            raise ValueError(f"Title fails the readable capacity check on slide {slide_id}")
        title_box = expanded
        _place_text(tree, warnings, receipt, "title", excess, expanded, title_slot, language,
                    target_size=32, min_size=19)
    obstacles.append(title_box)
    body_slot = slots.get("body")
    body = body_slot[0] if body_slot else None
    if not body or any(_overlap(body, item) for item in obstacles):
        top = max(height * 30 // 100, title_box[1] + title_box[3] + height // 30)
        body = _free((margin, top, full_width, height * 88 // 100 - top),
                     obstacles, (width // 3, height // 6))
    package.connect(part, "slideLayout", layout_part)
    bullets = slide.get("bullets") or []
    visually_pending = []
    omitted = []
    asset_records = {}
    for index, asset in enumerate(slide.get("visuals") or [], 1):
        assigned = {**asset, "element_id": str(asset.get("element_id") or f"{slide_id}-visual-{index}"),
                    "language": language}
        if _visual_candidate(assigned):
            visually_pending.append(assigned)
        else:
            omitted.append((assigned, "No supplied source image or data was available for this visual."))
    max_visuals = 2 if bullets else 3
    omitted.extend((asset, "The slide has no remaining readable visual slot.") for asset in visually_pending[max_visuals:])
    visuals = visually_pending[:max_visuals]
    bullet_box, positions = _visual_layout(body, len(visuals), bool(bullets)) if body and visuals else (body, [])
    remaining = _place_text(tree, warnings, receipt, "body", bullets, bullet_box, body_slot, language,
                            target_size=20 if visuals else 23, min_size=15.5, bullet=True)
    notes = slide.get("notes") or ""
    lines = list(notes) if isinstance(notes, list) else str(notes).splitlines()
    if remaining:
        lines.extend(["", "补充说明" if language.startswith("zh") else "Supporting detail", *remaining])
    for index, asset in enumerate(visuals):
        if index >= len(positions):
            omitted.append((asset, "The chosen layout has no free visual region."))
            continue
        box = asset.get("bbox_emu") or positions[index]
        box = tuple(box)
        if not _valid(box, size) or any(_overlap(box, item["bbox_emu"]) for item in receipt["text_boxes"]):
            omitted.append((asset, "The requested visual placement intersects text or leaves the slide."))
            continue
        record = update_visual(package, part, root, None, {**asset, "bbox_emu": box},
                               size, language=language, warnings=warnings)
        asset_records[asset["element_id"]] = record
    for asset, reason in omitted:
        asset_records[asset["element_id"]] = _missing(asset, part, reason, warnings)
    for record in asset_records.values():
        if record["status"] == "unverified_or_missing" and record["caption"]:
            qualifier = "未核实的图表来源" if language.startswith("zh") else "Visual unavailable"
            lines.append(f"{qualifier} · {record['caption']}")
    receipt["visuals"] = list(asset_records.values())
    evidence = _source_line(slide.get("evidence") or [], language)
    if evidence:
        source_box = (margin, height * 92 // 100, full_width, height * 5 // 100)
        if any(_overlap(source_box, item) for item in obstacles):
            source_box = None
        foot = _place_text(tree, None, receipt, "source", [evidence], source_box, None, language,
                           target_size=9.5, min_size=9)
        if foot:
            lines.extend(foot)
    package.put(part, xml(root), PPT_MIME + "slide+xml")
    receipt["notes_part"] = attach_notes(package, part, lines, language)
    receipt["notes"] = lines
    return receipt
