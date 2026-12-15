"""Template placeholder resolution and conservative, deterministic EMU layout."""

from math import ceil
import re
import unicodedata

from opc import (BODY, FOLIO, NS, PT, TITLE, bounds, master_placeholder, paragraphs,
                 ph_items, ph_type, shapes)


FALSE = {"0", "false", "off"}
FLOORS = {"title": 20, "body": 15, "footer": 9, "number": 9, "caption": 10, "table": 11}
DEFAULTS = {"title": 32, "body": 21, "footer": 10, "number": 10, "caption": 12, "table": 16}
PAD = (91440, 45720, 91440, 45720)
CLEAR_PAD = (48000, 32000, 48000, 32000)


def valid(box, size):
    if box is None:
        return False
    x, y, w, h = box
    return min(x, y) >= 0 and min(w, h) > 0 and x + w <= size[0] and y + h <= size[1]


def overlap(a, b, tolerance=0):
    if not a or not b:
        return False
    return (min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]) > tolerance
            and min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]) > tolerance)


def free_box(region, obstacles, minimum=(1, 1)):
    """Find the largest unblocked rectangle with edges at the canvas or obstacles."""
    x, y, w, h = region
    if w < minimum[0] or h < minimum[1]:
        return None
    blocks = [item for item in obstacles if overlap(item, region)]
    if not blocks:
        return region
    xs = sorted({x, x + w} | {max(x, min(x + w, edge)) for a, _, c, _ in blocks for edge in (a, a + c)})
    best, largest = None, 0
    for start, left in enumerate(xs):
        for right in xs[start + 1:]:
            width = right - left
            if width < minimum[0] or width * h <= largest:
                continue
            spans = sorted((max(y, b), min(y + h, b + d)) for a, b, c, d in blocks
                           if a < right and a + c > left)
            top = y
            for lower, upper in [*spans, (y + h, y + h)]:
                height = lower - top
                if height >= minimum[1] and width * height > largest:
                    best, largest = (left, top, width, height), width * height
                top = max(top, upper)
    return best


def run_properties(style, run):
    if run is None:
        return
    if run.get("sz", "").isdigit():
        style["size"] = int(run.get("sz")) / 100
    for key in ("b", "i"):
        if run.get(key) is not None:
            style[key] = run.get(key)
    for script in ("latin", "ea", "cs"):
        font = run.find(f"a:{script}", NS)
        if font is not None and font.get("typeface"):
            style[script] = font.get("typeface")
    fill = run.find("a:solidFill", NS)
    if fill is not None and len(fill):
        style["fill"] = fill


def p_properties(style, para):
    if para is not None:
        if para.get("algn") in {"l", "ctr", "r", "just", "dist"}:
            style["algn"] = para.get("algn")
        run_properties(style, para.find("a:defRPr", NS))


def merge_style(style, shape):
    if shape is None:
        return
    body = shape.find("p:txBody", NS)
    if body is None:
        return
    props = body.find("a:bodyPr", NS)
    if props is not None:
        for key in ("lIns", "tIns", "rIns", "bIns"):
            if key in props.attrib:
                style[key] = max(0, int(props.get(key)))
        if props.get("anchor") in {"t", "ctr", "b", "just", "dist"}:
            style["anchor"] = props.get("anchor")
        if props.get("vert") not in (None, "horz"):
            style["vertical"] = True
    p_properties(style, body.find("a:lstStyle/a:lvl1pPr", NS))
    p_properties(style, body.find("a:p/a:pPr", NS))
    for path in ("a:p/a:endParaRPr", "a:p/a:r/a:rPr", "a:p/a:fld/a:rPr"):
        run_properties(style, body.find(path, NS))


def master_style(layout, role):
    style = {}
    master_key = {"title": "titleStyle", "body": "bodyStyle"}.get(role, "otherStyle")
    p_properties(style, layout["master_xml"].find(f"p:txStyles/p:{master_key}/a:lvl1pPr", NS))
    return style


def placeholder_style(layout, attrs, shape):
    kind = ph_type(attrs)
    role = "title" if kind in TITLE else "body" if kind in BODY else "footer"
    style = master_style(layout, role)
    parent = master_placeholder(attrs, layout["master_xml"])
    merge_style(style, parent)
    merge_style(style, shape)
    return style


def usable(layout, attrs, shape):
    ancestor = master_placeholder(attrs, layout["master_xml"])
    bbox = bounds(shape) or (bounds(ancestor) if ancestor is not None else None)
    return {"attrs": attrs, "kind": ph_type(attrs), "box": bbox,
            "style": placeholder_style(layout, attrs, shape)}


def placeholders(layout):
    return [usable(layout, attrs, shape) for attrs, shape in ph_items(layout["xml"])]


def footer_specs(layout):
    """Yield enabled footer/number/date candidates, including master-only defaults."""
    master, root = layout["master_xml"], layout["xml"]
    master_hf, layout_hf = master.find("p:hf", NS), root.find("p:hf", NS)
    flags = master_hf.attrib.copy() if master_hf is not None else {}
    if layout_hf is not None:
        flags.update(layout_hf.attrib)
    elements = {ph_type(attrs): (attrs, shape) for attrs, shape in ph_items(master) if ph_type(attrs) in FOLIO}
    footer = {}
    for attrs, shape in ph_items(root):
        kind = ph_type(attrs)
        if kind not in FOLIO or flags.get(kind) in FALSE:
            continue
        text = paragraphs(shape.find("p:txBody", NS))
        ancestor = elements.get(kind, (None, None))[1]
        if not any(text) and ancestor is not None:
            text = paragraphs(ancestor.find("p:txBody", NS))
        footer[kind] = {**usable(layout, attrs, shape), "text": text}
    for kind, (attrs, shape) in elements.items():
        if kind not in footer and flags.get(kind) not in FALSE:
            footer[kind] = {"attrs": None, "kind": kind, "box": bounds(shape),
                            "style": placeholder_style(layout, attrs, shape),
                            "text": paragraphs(shape.find("p:txBody", NS))}
    return footer, flags


def choose_layout(deck, slide):
    items = list(deck.layouts.values())
    requested = slide.get("layout")
    if requested:
        for keys in (("layout_id",), ("name", "match_name"), ("type",)):
            matches = [entry for entry in items if any(requested.casefold() == entry[key].casefold() for key in keys)]
            if matches:
                return matches[0], "requested" if len(matches) == 1 else "ambiguous_layout"
    role = slide["role"]
    assets = slide["visuals"]
    cover = role == "cover"
    if role == "cover":
        preference = ("title", "secHead", "obj", "tx", "blank")
    elif role == "section":
        preference = ("secHead", "titleOnly", "obj", "tx", "blank")
    elif assets:
        preference = ("picTx", "objTx", "twoObj", "twoTxTwoObj", "twoObjTx", "tbl", "chart", "obj", "tx")
    else:
        preference = ("obj", "tx", "titleOnly", "twoObj", "secHead", "blank")

    def score(entry):
        phs = placeholders(entry)
        obstacles = template_obstacles(entry, deck.size)
        title = candidate(phs, "cover" if cover else "title", deck.size, obstacles)
        title_ready = bool(title and title_fit(slide["title"], title["box"],
                                              font_ladder("title", title["style"], cover), insets(title["style"])))
        blocks = [*obstacles, title["box"]] if title else obstacles
        prose = slide["paragraphs"]
        body = candidate(phs, "subtitle" if cover else "body", deck.size, blocks) if prose else None
        body_ready = bool(not prose or body and fit(prose, body["box"], font_ladder("body", body["style"]), insets(body["style"])))
        if body:
            blocks.append(body["box"])
        dedicated = len(visual_placeholders(phs, assets, deck.size, blocks))
        same_name = bool(entry["name"] and entry["name"] == slide.get("old_layout_name"))
        same_type = entry["type"] == slide.get("old_layout_type")
        rank = len(preference) - preference.index(entry["type"]) if entry["type"] in preference else 0
        return (title_ready, title is not None, cover and entry["type"] == "title",
                body_ready, dedicated, bool(body) or not prose, same_name, rank, same_type)

    choice = max(items, key=score)
    if requested:
        reason = "missing_layout"
    elif choice["type"] not in preference and not score(choice)[1]:
        reason = "substitute_layout"
    else:
        reason = "role_and_capacity"
    return choice, reason


def label_priority(ph, role):
    order = {"title": ("title", "ctrTitle"), "cover": ("ctrTitle", "title"),
             "body": ("body", "obj", "subTitle"), "subtitle": ("subTitle", "body", "obj"),
             "image": ("pic", "obj"), "table": ("tbl", "obj"), "chart": ("chart", "obj")}
    options = order.get(role, ())
    return options.index(ph["kind"]) if ph["kind"] in options else 99


def candidate(phs, role, size, occupied):
    options = [item for item in phs if label_priority(item, role) < 99 and valid(item["box"], size)
               and not item["style"].get("vertical")
               and not any(overlap(item["box"], block) for block in occupied)]
    return min(options, key=lambda item: label_priority(item, role), default=None)


def visual_placeholders(phs, assets, size, occupied):
    """Match specific picture/table/chart slots before using generic object slots."""
    matches, blocks = {}, list(occupied)
    for generic in (False, True):
        for index, asset in enumerate(assets):
            if index in matches:
                continue
            specific = {"image": "pic", "table": "tbl", "chart": "chart"}.get(asset["kind"])
            if specific is None:
                continue
            kind = "obj" if generic else specific
            available = [item for item in phs if item["kind"] == kind]
            slot = candidate(available, asset["kind"], size, blocks)
            if slot:
                matches[index] = slot
                blocks.append(slot["box"])
    return matches


def visual_grids(box, count):
    """Generate balanced, centered rows with shared caption baselines."""
    if not box:
        return
    x, y, width, height = box
    gap = max(55000, min(width, height) // 25)
    for columns in range(1, min(3, count) + 1):
        rows = ceil(count / columns)
        if rows > 3:
            continue
        cell_w = (width - gap * (columns - 1)) // columns
        cell_h = (height - gap * (rows - 1)) // rows
        if min(cell_w, cell_h) <= 0:
            continue
        cells = []
        for row in range(rows):
            length = min(columns, count - row * columns)
            left = x + (width - length * cell_w - (length - 1) * gap) // 2
            for col in range(length):
                cells.append((left + col * (cell_w + gap), y + row * (cell_h + gap), cell_w, cell_h))
        yield cells


def font_ladder(role, style, cover=False):
    floor = 24 if role == "title" and cover else FLOORS[role]
    default = 40 if role == "title" and cover else DEFAULTS[role]
    nominal = min(90, max(floor, int(style.get("size", default))))
    return list(dict.fromkeys([nominal, *range(nominal - 2, floor, -2), floor]))


def insets(style, bound=True):
    fallback = PAD if bound else CLEAR_PAD
    return tuple(style.get(key, value) for key, value in zip(("lIns", "tIns", "rIns", "bIns"), fallback))


def glyph_width(character):
    if unicodedata.category(character) in {"Mn", "Me", "Cf"}:
        return 0
    if unicodedata.east_asian_width(character) in {"W", "F"} or ord(character) >= 0x1F000:
        return 1.05
    if character == "\t":
        return 1.35
    if character.isspace() or character in "iIl1!|.,:;'":
        return 0.35
    if character in "mMwW@%&":
        return 0.96
    return 0.68 if character.isupper() else 0.61


TOKENS = re.compile(r"[^\s\u2e80-\u9fff\uf900-\ufaff]+|[\u2e80-\u9fff\uf900-\ufaff]|[^\S\n]+")
ARABIC_LABEL = r"[A-Z]?\d+(?:[.\-]\d+)*(?:[A-Z]|\s*[（(][A-Z][）)])?"
FIGURE_REF = re.compile(
    rf"(?<![\w])(?P<en>fig(?:ure)?s?\.?|tables?)\s*(?P<n1>{ARABIC_LABEL}|[IVX]+)(?![A-Za-z0-9])"
    rf"|(?P<cn>[图圖表])\s*(?P<n2>{ARABIC_LABEL}|[一二三四五六七八九十]+)", re.I
)


def figure_refs(text):
    for item in FIGURE_REF.finditer(text or ""):
        kind = (item["en"] or item["cn"]).casefold()
        number = re.sub(r"[\s()（）]", "", item["n1"] or item["n2"]).casefold()
        yield ("table" if kind.startswith("table") or kind == "表" else "figure",
               number)


def wrapped(text, width, size, *, split_long=True):
    """Return the breaks used by the static estimate, retaining every source character."""
    if width <= 0:
        return []
    capacity = width / (size * PT) * 0.92
    if capacity < 1:
        return []
    lines = []
    for chunk in text.split("\n"):
        current, used = "", 0
        atoms = []
        for atom in TOKENS.findall(chunk):
            if atoms and (atom in "，。！？；：、）》】」』”’％" or atoms[-1][-1:] in "（《【「『“‘"):
                atoms[-1] += atom
            else:
                atoms.append(atom)
        for atom in atoms:
            measure = sum(map(glyph_width, atom))
            if measure + used > capacity and not atom.isspace() and current.strip():
                lines.append(current)
                current, used = "", 0
            if measure <= capacity or atom.isspace():
                current += atom
                used += measure
                continue
            if not split_long:
                return []
            for char in atom:
                measure = glyph_width(char)
                if used + measure > capacity and current:
                    lines.append(current)
                    current, used = "", 0
                current += char
                used += measure
        lines.append(current)
    return lines


def estimate(texts, box, sizes, pad, *, factor=1.23, extra=0):
    left, top, right, bottom = pad
    width, height = box[2] - left - right, box[3] - top - bottom
    if width <= 0 or height <= 0:
        return float("inf"), height
    used = 0
    for text, size in zip(texts, sizes):
        lines = wrapped(text, width, size)
        if not lines:
            return float("inf"), height
        used += len(lines) * size * PT * max(1.23, factor) + extra
    return used, height


def fit(texts, box, ladder, pad):
    if not box or not ladder:
        return None
    minimum_lines = sum(text.count("\n") + 1 for text in texts)
    if minimum_lines * min(ladder) * PT * 1.23 > box[3] - pad[1] - pad[3]:
        return None
    for size in ladder:
        used, available = estimate(texts, box, [size] * len(texts), pad)
        if used <= available:
            return size
    return None


def title_fit(text, box, ladder, pad):
    if not box:
        return None
    available = box[2] - pad[0] - pad[2]
    for size in ladder:
        lines = wrapped(text, available, size, split_long=False)
        if lines and len(lines) <= 3:
            broken = "\n".join(line.strip() for line in lines)
            if fit([broken], box, [size], pad) is not None:
                return broken, size
    return None


def segment(text, box, size, pad):
    """Break a single overlong point at estimated line boundaries."""
    if not box:
        return []
    width = box[2] - pad[0] - pad[2]
    start = box[3] - pad[1] - pad[3]
    step = int(start / (size * PT * 1.23))
    if step <= 0:
        return []
    lines = []
    source_lines = text.split("\n")
    for index, line in enumerate(source_lines):
        pieces = wrapped(line, width, size)
        if not pieces:
            return []
        if index < len(source_lines) - 1:
            pieces[-1] += "\n"
        lines.extend(pieces)
    return ["".join(lines[index:index + step]).removesuffix("\n")
            for index in range(0, len(lines), step)]


def contained(image_size, box):
    width, height = image_size
    x, y, w, h = box
    scale = min(w / width, h / height)
    cx, cy = max(1, round(width * scale)), max(1, round(height * scale))
    return x + (w - cx) // 2, y + (h - cy) // 2, cx, cy


def template_obstacles(layout, size):
    roots = [layout["xml"]]
    if layout["xml"].get("showMasterSp") not in FALSE:
        roots.append(layout["master_xml"])
    regions = []
    anchors = [item["box"] for item in placeholders(layout) if valid(item["box"], size)]
    for root in roots:
        for shape in shapes(root):
            bbox = bounds(shape)
            if shape.find("./*/p:nvPr/p:ph", NS) is not None or not valid(bbox, size):
                continue
            if bbox[2] * bbox[3] >= size[0] * size[1] * 0.60:
                continue
            props = shape.find("p:spPr", NS)
            geometry = props.find("a:prstGeom", NS) if props is not None else None
            # A plain master rectangle behind an inherited text area is a design backdrop.
            if (geometry is not None and geometry.get("prst") == "rect" and bbox[3] >= size[1] // 20
                    and not any(paragraphs(shape.find("p:txBody", NS)))
                    and any(bbox[0] <= a and bbox[1] <= b and bbox[0] + bbox[2] >= a + c
                            and bbox[1] + bbox[3] >= b + d for a, b, c, d in anchors)):
                continue
            regions.append(bbox)
    return regions

