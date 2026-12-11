"""Write editable PresentationML onto the target template's OPC design graph."""

from copy import deepcopy
from pathlib import PurePosixPath
import re
from uuid import NAMESPACE_URL, uuid5

from assets import MIME
from content import FORMATTING, MIGRATABLE, REL_ATTR
from layout import (FALSE, FIGURE_REF, candidate, choose_layout, contained, estimate, figure_refs, fit, font_ladder,
                    footer_specs, free_box, glyph_width, insets, master_style, overlap, placeholders, segment,
                    template_obstacles, title_fit, valid, visual_grids, visual_placeholders)
from opc import (NS, PPT_TYPE, PT, RID, Package, add, bounds, digest, local, node, ph_items,
                 ph_type, q, xml)


XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
TABLE = {"lIns": 45000, "tIns": 29000, "rIns": 45000, "bIns": 29000}
PROVENANCE = {"sldMasterIdLst", "notesMasterIdLst", "handoutMasterIdLst", "sldSz", "notesSz",
              "embeddedFontLst", "kinsoku", "defaultTextStyle"}


def transform(parent, box, prefix="a"):
    cross = add(parent, f"{prefix}:xfrm")
    add(cross, "a:off", x=box[0], y=box[1])
    add(cross, "a:ext", cx=box[2], cy=box[3])
    return cross


def tree_for(root, name=None):
    common = add(root, "p:cSld", **({"name": name} if name else {}))
    tree = add(common, "p:spTree")
    props = add(tree, "p:nvGrpSpPr")
    add(props, "p:cNvPr", id=1, name="")
    add(props, "p:cNvGrpSpPr")
    add(props, "p:nvPr")
    cross = transform(add(tree, "p:grpSpPr"), (0, 0, 0, 0))
    add(cross, "a:chOff", x=0, y=0)
    add(cross, "a:chExt", cx=0, cy=0)
    return tree


def scheme(parent, name):
    add(add(parent, "a:solidFill"), "a:schemeClr", val=name)


def number_field(part):
    return "{" + str(uuid5(NAMESPACE_URL, part + "#folio")).upper() + "}"


def run_style(run, style, role, size, lang, color, bold):
    attrs = {"lang": lang, "sz": round(size * 100)}
    run_text = style.get("run_text", "")
    if re.search(r"[\u2e80-\u9fff\uf900-\ufaff]", run_text) and not lang.startswith(("zh", "ja", "ko")):
        attrs["altLang"] = "zh-CN"
    elif lang.startswith(("zh", "ja", "ko")):
        attrs["altLang"] = "en-US"
    if "b" in style or bold is not None:
        attrs["b"] = style.get("b", "1" if bold else "0")
    if "i" in style:
        attrs["i"] = style["i"]
    props = add(run, "a:rPr", **attrs)
    if "fill" in style:
        props.append(deepcopy(style["fill"]))
    else:
        scheme(props, color)
    category = "mj" if role == "title" else "mn"
    for script, suffix in (("latin", "lt"), ("ea", "ea"), ("cs", "cs")):
        add(props, f"a:{script}", typeface=style.get(script, f"+{category}-{suffix}"))


def text_body(parent, tag, texts, size, role, style, pad, lang, *, color="tx1",
              bold=None, field=None, align=None):
    body = add(parent, tag)
    attrs = dict(zip(("lIns", "tIns", "rIns", "bIns"), pad))
    props = add(body, "a:bodyPr", wrap="square", anchor=style.get("anchor", "t"), **attrs)
    add(props, "a:noAutofit")
    add(body, "a:lstStyle")
    for line in texts or [""]:
        para = add(body, "a:p")
        pp = add(para, "a:pPr", algn=align or style.get("algn", "l"), marL=0, marR=0, indent=0)
        add(add(pp, "a:lnSpc"), "a:spcPct", val=115000)
        add(add(pp, "a:spcBef"), "a:spcPts", val=0)
        add(add(pp, "a:spcAft"), "a:spcPts", val=0)
        add(pp, "a:buNone")
        for index, run_text in enumerate(line.split("\n")):
            if index:
                run_style(add(para, "a:br"), style, role, size, lang, color, bold)
            run = add(para, "a:fld", id=field, type="slidenum") if field else add(para, "a:r")
            run_style(run, {**style, "run_text": run_text}, role, size, lang, color, bold)
            text = add(run, "a:t")
            if run_text != run_text.strip():
                text.set(XML_SPACE, "preserve")
            text.text = run_text
        add(para, "a:endParaRPr", lang=lang, sz=round(size * 100))
    return body


def nonvisual(shape, choice, shape_id, name, attrs, description="", txbox=False):
    suffix = {"sp": "Sp", "pic": "Pic", "graphicFrame": "GraphicFrame"}[choice]
    nv = add(shape, f"p:nv{suffix}Pr")
    args = {"id": shape_id, "name": name}
    if description:
        args["descr"] = description
    add(nv, "p:cNvPr", **args)
    sub = add(nv, f"p:cNv{suffix}Pr", **({"txBox": "1"} if txbox else {}))
    if choice == "pic":
        add(sub, "a:picLocks", noChangeAspect=1)
    props = add(nv, "p:nvPr")
    if attrs is not None:
        add(props, "p:ph", **attrs)


def textbox(tree, ident, name, box, ph, texts, size, role, style, pad, lang, **opts):
    shape = add(tree, "p:sp")
    attrs = ph["attrs"] if ph else None
    nonvisual(shape, "sp", ident, name, attrs, txbox=attrs is None)
    props = add(shape, "p:spPr")
    if box is not None and (attrs is None or box != ph["box"]):
        transform(props, box)
    if attrs is None:
        add(add(props, "a:prstGeom", prst="rect"), "a:avLst")
        add(props, "a:noFill")
        add(add(props, "a:ln"), "a:noFill")
    if texts is not None:
        text_body(shape, "p:txBody", texts, size, role, style, pad, lang, **opts)
    return shape


def target_base(template):
    original = template.package
    package = Package()
    for name in template.template_graph():
        package.put(name, original.parts[name], original.types[name])
    package.connect("", "officeDocument", template.part)
    root = deepcopy(template.root)
    for child in list(root):
        if local(child.tag) not in PROVENANCE:
            root.remove(child)
    for attr in list(root.attrib):
        if attr.startswith("{"):
            del root.attrib[attr]
    source_rels = original.rels(template.part)
    links = {rid: rel for rid, rel in source_rels.items() if rel.part in package.parts
             and rel.kind in {"slideMaster", "notesMaster", "handoutMaster", "tableStyles", "font"}}
    package.write_rels(template.part, links)
    for index, child in enumerate(root):
        if local(child.tag) not in {"sldMasterIdLst", "notesMasterIdLst", "handoutMasterIdLst"}:
            root.insert(index, node("p:sldIdLst"))
            break
    else:
        add(root, "p:sldIdLst")
    if root.find("p:notesSz", NS) is None:
        ns = node("p:notesSz", cx=6858000, cy=9144000)
        size = root.find("p:sldSz", NS)
        root.insert(list(root).index(size) + 1 if size is not None else len(root), ns)
    return package, root


def notes_master(template, package, root):
    existing = package.links(template.part, "notesMaster")
    if existing:
        if len(existing) != 1:
            raise ValueError("Target has multiple notes masters")
        master_part = existing[0]
        master = package.root(master_part)
    else:
        master_part = "ppt/notesMasters/p02NotesMaster.xml"
        master = node("p:notesMaster")
        theme = template.package.root(next(iter(template.themes.values())))
        tree = tree_for(master, "Speaker notes · " + theme.get("name", "Target theme"))
        for index, (kind, box) in enumerate((("sldImg", (685800, 685800, 5486400, 3086100)),
                                              ("body", (685800, 4114800, 5486400, 4114800))), 2):
            ph = {"attrs": {"type": kind, **({"idx": "1"} if kind == "body" else {})}, "box": None}
            textbox(tree, index, kind, box, ph, [""] if kind == "body" else None, 12, "body", {}, insets({}), "en-US")
        colors = {"bg1": "lt1", "tx1": "dk1", "bg2": "lt2", "tx2": "dk2"}
        colors.update({key: key for key in ("accent1", "accent2", "accent3", "accent4", "accent5",
                                            "accent6", "hlink", "folHlink")})
        add(master, "p:clrMap", **colors)
        add(master, "p:hf", hdr=0, ftr=0, dt=0, sldNum=0)
        add(add(add(master, "p:notesStyle"), "a:lvl1pPr"), "a:defRPr", sz=1200)
        package.put(master_part, xml(master), PPT_TYPE + "notesMaster+xml")
        package.connect(master_part, "theme", next(iter(template.themes.values())))
    found = root.find("p:notesMasterIdLst", NS)
    if found is None:
        found = node("p:notesMasterIdLst")
        master_list = root.find("p:sldMasterIdLst", NS)
        root.insert(list(root).index(master_list) + 1, found)
        ids = package.rels(template.part)
        rid = next((key for key, rel in ids.items() if rel.part == master_part and rel.kind == "notesMaster"), None)
        if not rid:
            rid = package.connect(template.part, "notesMaster", master_part)
        add(found, "p:notesMasterId").set(RID, rid)
    attrs = {ph_type(ph): ph for ph, _ in ph_items(master)}
    return master_part, attrs


def attach_notes(package, page_part, index, master, attrs, texts, lang):
    part = f"ppt/notesSlides/p02Notes{index}.xml"
    root = node("p:notes")
    tree = tree_for(root)
    for number, (kind, content) in enumerate((("sldImg", None), ("body", texts)), 2):
        default = {"type": kind, **({"idx": "1"} if kind == "body" else {})}
        textbox(tree, number, kind, None, {"attrs": attrs.get(kind, default), "box": None},
                content, 12, "body", {}, insets({}), lang)
    package.put(part, xml(root), PPT_TYPE + "notesSlide+xml")
    package.connect(page_part, "notesSlide", part)
    package.connect(part, "slide", page_part)
    package.connect(part, "notesMaster", master)
    return part


def asset_rel(package, slide, blob):
    data, ext = blob["data"], blob["extension"]
    part = f"ppt/media/p02-{digest(data)}.{ext}"
    package.put(part, data, MIME[ext])
    return package.connect(slide, "image", part)


def picture(package, slide, tree, ident, name, asset, box, ph):
    blob = asset["blob"]
    final = contained(blob["size"], box)
    shape = add(tree, "p:pic")
    nonvisual(shape, "pic", ident, name, ph["attrs"] if ph else None, description=asset["label"])
    fill = add(shape, "p:blipFill")
    vector = asset_rel(package, slide, blob)
    base = asset_rel(package, slide, blob["fallback"]) if blob["fallback"] else vector
    blip = add(fill, "a:blip")
    blip.set(q("r:embed"), base)
    if blob["extension"] == "svg":
        ext = add(add(blip, "a:extLst"), "a:ext", uri="{96DAC541-7B7A-43D3-8B79-37D633B846F1}")
        add(ext, "asvg:svgBlip").set(q("r:embed"), vector)
    add(add(fill, "a:stretch"), "a:fillRect")
    props = add(shape, "p:spPr")
    transform(props, final)
    add(add(props, "a:prstGeom", prst="rect"), "a:avLst")
    return final, {"asset_type": blob["asset_type"], "format": blob["extension"], "source_size": list(blob["size"]),
                   "source_sha256": digest(blob["data"]), "fit": "contain", "container_emu": list(box)}


def geometry_for_table(rows, merges, box, source_widths=()):
    if not rows or not rows[0] or any(len(row) != len(rows[0]) for row in rows):
        raise ValueError("Native table needs a rectangular cell matrix")
    if len(rows) > 180 or len(rows[0]) > 28:
        raise ValueError("Native table has too many cells for one readable page")
    pad = tuple(TABLE.values())
    weights = source_widths or [max(5, min(36, max(sum(map(glyph_width, row[col])) for row in rows)))
                               for col in range(len(rows[0]))]
    widths = [int(box[2] * weight / sum(weights)) for weight in weights]
    widths[-1] += box[2] - sum(widths)
    for font in font_ladder("table", {}):
        heights = [round(font * PT * 1.23) + pad[1] + pad[3] + 1000 for _ in rows]
        for row_index, row in enumerate(rows):
            for col, text in enumerate(row):
                spec = merges[row_index][col]
                col_span = int(spec.get("gridSpan", 1))
                row_span = int(spec.get("rowSpan", 1))
                if (col_span < 1 or row_span < 1 or col + col_span > len(widths) or row_index + row_span > len(rows)):
                    raise ValueError("Invalid native table merge span")
                if not text.strip() or spec.get("hMerge") in {"1", "true"} or spec.get("vMerge") in {"1", "true"}:
                    continue
                w = sum(widths[col:col + col_span])
                used, _ = estimate(text.split("\n"), (0, 0, w, box[3]), [font] * len(text.split("\n")), pad)
                if used == float("inf"):
                    heights[row_index] = box[3] + 1
                    break
                needed = int(used) + pad[1] + pad[3] + 1000
                extra = max(0, needed - sum(heights[row_index:row_index + row_span]))
                heights[row_index + row_span - 1] += extra
        if sum(heights) <= box[3]:
            return widths, heights, font
    raise ValueError("Table contents exceed the readable cell size floor")


def table_placement(asset, box):
    rows = asset["rows"]
    merges = asset.get("merges") or [[{} for _ in row] for row in rows]
    original = asset.get("old_box")
    source_widths = asset.get("column_widths", ())
    if original and min(original[2:]) > 0:
        target = contained(original[2:], box)
        try:
            widths, heights, size = geometry_for_table(rows, merges, target, source_widths)
            original_heights = asset.get("row_heights", heights)
            if len(original_heights) != len(heights) or min(original_heights) < 1:
                original_heights = heights
            spare = target[3] - sum(heights)
            original_total = sum(original_heights)
            heights = [minimum + spare * value // original_total
                       for minimum, value in zip(heights, original_heights)]
            heights[-1] += target[3] - sum(heights)
            return target, widths, heights, size, "contain"
        except ValueError:
            pass  # Keep source cells editable when the full original aspect cannot fit at 11 pt.
    widths, heights, size = geometry_for_table(rows, merges, box)
    return (box[0], box[1] + (box[3] - sum(heights)) // 2, box[2], sum(heights)), widths, heights, size, "reflow"


def table_frame(tree, ident, name, asset, box, ph, lang, header_ink):
    rows = asset["rows"]
    merges = asset.get("merges") or [[{} for _ in row] for row in rows]
    final, widths, heights, size, policy = table_placement(asset, box)
    frame = add(tree, "p:graphicFrame")
    nonvisual(frame, "graphicFrame", ident, name, ph["attrs"] if ph else None, description=asset["label"])
    transform(frame, final, "p")
    data = add(add(frame, "a:graphic"), "a:graphicData", uri=NS["a"] + "/table")
    table = add(data, "a:tbl")
    add(table, "a:tblPr", firstRow=1, bandRow=1)
    grid = add(table, "a:tblGrid")
    for width in widths:
        add(grid, "a:gridCol", w=width)
    for index, (row, height) in enumerate(zip(rows, heights)):
        tr = add(table, "a:tr", h=height)
        for col, text in enumerate(row):
            cell = add(tr, "a:tc", **merges[index][col])
            text_body(cell, "a:txBody", text.split("\n"), size, "table", {}, (0, 0, 0, 0), lang,
                      color=header_ink if index == 0 else "tx1", bold=index == 0)
            props = add(cell, "a:tcPr", marL=TABLE["lIns"], marT=TABLE["tIns"], marR=TABLE["rIns"], marB=TABLE["bIns"])
            scheme(props, "accent1" if index == 0 else ("bg2" if index % 2 else "bg1"))
    data = {"asset_type": "native_table", "rows": len(rows), "cols": len(rows[0]), "font_pt": size,
            "fit": policy, "container_emu": list(box)}
    if asset.get("old_box"):
        data["original_size"] = list(asset["old_box"][2:])
    return final, data


def visual_caption(asset):
    label, caption = asset["label"], asset.get("caption", "")
    if not label:
        return caption, False
    if not caption:
        return label, False
    found = FIGURE_REF.match(caption.lstrip())
    references = list(figure_refs(label))
    if found and references:
        actual, expected = list(figure_refs(found[0]))[0], references[0]
        if actual == expected:
            return caption, False
        if actual[0] == expected[0] and (re.sub(r"(?<=\d)[a-z]$", "", actual[1]) == expected[1]
                                        or re.sub(r"(?<=\d)[a-z]$", "", expected[1]) == actual[1]):
            return f"{label} · {caption}", False
        return label, True
    if caption == label or caption.startswith((label + " ", label + ".", label + ":", label + "·")):
        return caption, False
    return f"{label} · {caption}", False


def visual_frame(asset, cell):
    """Reserve a shared caption band and retain the label when details run long."""
    x, y, width, height = cell
    caption, conflict = visual_caption(asset)
    if not caption:
        return cell, None, "", None, conflict
    cap_height = min(740000, max(250000, height // 6))
    cap = (x, y + height - cap_height, width, cap_height)
    chart = (x, y, width, height - cap_height)
    ladder, pad = font_ladder("caption", {}), insets({}, False)
    size = fit([caption], cap, ladder, pad)
    if size is None and asset["label"]:
        caption = asset["label"]
        size = fit([caption], cap, ladder, pad)
    return chart, cap, caption, size, conflict


def visual_quality(asset, cell):
    region, _, caption, size, _ = visual_frame(asset, cell)
    if min(region[2:]) < 260000 or caption and size is None:
        return 0
    try:
        kind = asset["kind"]
        if kind == "table":
            actual, _, _, font, policy = table_placement(asset, region)
            return min(actual[2] / 2100000, font / 11) * (1 if policy == "contain" else .98)
        if kind == "image":
            actual = contained(asset["blob"]["size"], region)
        else:
            original = asset.get("old_box") or bounds(asset["shape"])
            actual = contained(original[2:], region) if original and min(original[2:]) > 0 else region
        wider, shorter = max(actual[2:]), min(actual[2:])
        return min(wider / 2000000, shorter / 1000000)
    except (ValueError, KeyError, SyntaxError):
        return 0


def retheme(root):
    """Leave custom geometry and data intact while replacing inline RGB and font families."""
    paint = {"srgbClr", "scrgbClr", "sysClr", "prstClr", "hslClr"}
    elements = list(root.iter())
    colors = {}
    for index, series in enumerate(root.findall(".//c:ser/c:spPr", NS)):
        colors.update({id(item): f"accent{1 + index % 6}" for item in series.iter()})
    for parent in elements:
        name = local(parent.tag)
        for key in list(parent.attrib):
            if key.startswith("{" + NS["mc"] + "}"):
                del parent.attrib[key]
        for index, child in enumerate(parent):
            if child.tag.startswith("{" + NS["a"] + "}") and local(child.tag) in paint:
                replacement = node("a:schemeClr", val=colors.get(id(parent), "accent1" if name == "solidFill" else "tx1"))
                replacement.extend(child)
                parent[index] = replacement
        override = parent.find("c:clrMapOvr", NS)
        if override is not None:
            parent.remove(override)
        if name in {"rPr", "defRPr", "endParaRPr"}:
            fill = parent.find("a:solidFill/a:schemeClr", NS)
            if fill is not None:
                fill.set("val", "tx1")
        elif name in {"latin", "ea", "cs"} and parent.tag.startswith("{" + NS["a"] + "}"):
            parent.set("typeface", "+mn-" + ("lt" if name == "latin" else name))


class NativeImporter:
    def __init__(self, package, record, mapping):
        self.package = package
        self.record = record
        self.mapping = mapping

    def part(self, source, part, staged, mapping):
        key = (id(source), part)
        if key in mapping:
            return mapping[key]
        original = source.parts[part]
        suffix = PurePosixPath(part).suffix
        name = f"ppt/p02Content/{digest(part.encode() + original)[:32]}{suffix}"
        if name in self.package.parts or name in staged.parts:
            raise ValueError(f"Imported part path is already in use: {name}")
        mapping[key] = name
        rels = source.rels(part)
        blocked = set()
        for rid, rel in rels.items():
            if rel.kind in MIGRATABLE and not rel.external and rel.part in source.parts:
                target = self.part(source, rel.part, staged, mapping)
                staged.connect(name, rel.kind, target, rid, uri=rel.uri)
            else:
                blocked.add(rid)
                if rel.kind not in FORMATTING:
                    self.record("embedded_link_unavailable", f"External or unsupported {rel.kind} relationship in {part}")
        if suffix.lower() == ".xml":
            root = source.root(part)
            for parent in list(root.iter()):
                for element in list(parent):
                    if any(key.startswith(REL_ATTR) and value in blocked for key, value in element.attrib.items()):
                        parent.remove(element)
            retheme(root)
            original = xml(root)
        staged.put(name, original, source.types[part])
        return name

    def write(self, page_part, tree, ident, name, asset, box, ph, next_identifier):
        original = asset["shape"]
        old_box = bounds(original)
        if not old_box or not all(value > 0 for value in old_box[2:]):
            old_box = (0, 0, box[2], box[3])
        emplacement = contained(old_box[2:], box)
        cloned = deepcopy(original)
        root_nv = cloned.find("./*/p:cNvPr", NS)
        if root_nv is None:
            raise ValueError("Native object has no nonvisual properties")
        ids = {}
        for item in cloned.findall(".//p:cNvPr", NS):
            replacement = str(ident if item is root_nv else next_identifier())
            ids[item.get("id")] = replacement
            item.set("id", replacement)
        root_nv.set("name", name)
        if asset["label"]:
            root_nv.set("descr", asset["label"])
        else:
            root_nv.attrib.pop("descr", None)
        for endpoint in cloned.findall(".//p:cNvCxnSpPr", NS):
            for item in list(endpoint):
                if item.tag in {q("a:stCxn"), q("a:endCxn")}:
                    old_id = item.get("id")
                    if old_id in ids:
                        item.set("id", ids[old_id])
                    else:
                        endpoint.remove(item)
        for holder in cloned.findall(".//p:nvPr", NS):
            for binding in holder.findall("p:ph", NS):
                holder.remove(binding)
        if ph:
            add(cloned.find("./*/p:nvPr", NS), "p:ph", **ph["attrs"])
        path = "p:xfrm" if cloned.tag == q("p:graphicFrame") else "p:grpSpPr/a:xfrm" if cloned.tag == q("p:grpSp") else "p:spPr/a:xfrm"
        xf = cloned.find(path, NS)
        if xf is None:
            if path == "p:xfrm":
                xf = transform(cloned, emplacement, "p")
                cloned.remove(xf)
                cloned.insert(1, xf)
            else:
                parent = cloned.find(path.rsplit("/", 1)[0], NS)
                if parent is None:
                    raise ValueError("Native object has no shape properties")
                xf = transform(parent, emplacement)
                parent.remove(xf)
                parent.insert(0, xf)
        else:
            for item, keys, values in ((xf.find("a:off", NS), ("x", "y"), emplacement[:2]),
                                       (xf.find("a:ext", NS), ("cx", "cy"), emplacement[2:])):
                if item is None:
                    raise ValueError("Native object has an incomplete transform")
                item.attrib.update(dict(zip(keys, map(str, values))))
        source = asset["source"]
        rels = source.rels(asset["origin"])
        mapped = {}
        staged, mapping = Package(), self.mapping.copy()
        staged.write_rels(page_part, self.package.rels(page_part))
        for parent in list(cloned.iter()):
            for child in list(parent):
                pointers = [(key, rid) for key, rid in child.attrib.items() if key.startswith(REL_ATTR)]
                if any(rid not in rels or rels[rid].kind not in MIGRATABLE or rels[rid].external for _, rid in pointers):
                    parent.remove(child)
                    self.record("object_link_omitted", f"Unavailable linked attribute on {asset.get('original_name', name)}")
                    continue
                for key, rid in pointers:
                    if rid not in mapped:
                        rel = rels[rid]
                        part = self.part(source, rel.part, staged, mapping)
                        mapped[rid] = staged.connect(page_part, rel.kind, part, uri=rel.uri)
                    child.set(key, mapped[rid])
        retheme(cloned)
        self.package.parts.update(staged.parts)
        self.package.types.update(staged.types)
        self.package.rel_cache.pop(page_part, None)
        self.mapping.update(mapping)
        tree.append(cloned)
        return emplacement, {"asset_type": "native_chart" if asset["kind"] == "chart" else "native_drawing",
                             "original_size": list(old_box[2:]), "container_emu": list(box), "fit": "contain"}


class Page:
    def __init__(self, package, template, slide, selection, index, continuation, lang, native_parts):
        self.package, self.template, self.slide = package, template, slide
        self.layout, self.index, self.lang = selection, index, lang
        self.id = f"{slide['slide_id']}-c{continuation:02d}" if continuation > 1 else slide["slide_id"]
        self.part = f"ppt/slides/p02Slide{index}.xml"
        self.root = node("p:sld")
        self.tree = tree_for(self.root, self.id)
        self.phs = placeholders(selection)
        self.occupied = template_obstacles(selection, template.size)
        self.elements, self.fallbacks, self.issues, self.extras = [], [], [], []
        self.importer = NativeImporter(package, self.issue, native_parts)
        self.shape_id = 1

    def issue(self, kind, message, **details):
        self.issues.append({"slide_id": self.id, "kind": kind, "message": message, **details})

    def fallback(self, role, reason, **details):
        self.fallbacks.append({"slide_id": self.id, "layout_id": self.layout["layout_id"],
                               "element_role": role, "reason": reason, **details})

    def next_identifier(self):
        self.shape_id += 1
        return self.shape_id

    def next_shape(self, role):
        ident = self.next_identifier()
        return ident, f"P02|{self.id}|{role}|{ident}"

    def receipt(self, ident, role, box, ph, **details):
        self.occupied.append(box)
        self.elements.append({"element_id": f"{self.id}-{ident}", "shape_id": ident, "role": role,
                              "bbox_emu": list(box), "placeholder": ph["attrs"] if ph else None,
                              "inherits_geometry": bool(ph and ph["attrs"] is not None and box == ph["box"]
                                                        and role in {"title", "body", "footer", "number"}),
                              **details})

    def text(self, role, box, ph, texts, font, style=None, **opts):
        ident, name = self.next_shape(role)
        if style is None:
            style = ph["style"] if ph else {}
        pad = insets(style, bool(ph and ph["attrs"] is not None))
        textbox(self.tree, ident, name, box, ph, texts, font, role, style, pad, self.lang, **opts)
        self.receipt(ident, role, box, ph, font_pt=font,
                     text_sha256=digest("\x1e".join(texts).encode("utf-8")))

    def folios(self, number, cover):
        width, height = self.template.size
        candidates, flags = footer_specs(self.layout)
        if cover and self.template.root.get("showSpecialPlsOnTitleSld") in FALSE:
            return
        if "sldNum" not in candidates and flags.get("sldNum") not in FALSE:
            box = (width * 89 // 100, height * 93 // 100, width * 6 // 100, height * 5 // 100)
            candidates["sldNum"] = {"attrs": None, "box": box, "style": {}, "text": []}
        for kind, spec in candidates.items():
            box = spec["box"]
            role = "number" if kind == "sldNum" else "footer"
            texts = [str(number)] if role == "number" else spec["text"]
            if not any(text.strip() for text in texts):
                continue
            if not valid(box, self.template.size) or any(overlap(box, other) for other in self.occupied):
                if role == "number":
                    region = (width * 82 // 100, height * 92 // 100, width * 13 // 100, height * 7 // 100)
                    box = free_box(region, self.occupied, (width // 32, height // 35))
                    spec = {"attrs": None, "box": box, "style": {}, "text": []}
                else:
                    box = None
            if not box:
                self.fallback(role, "no_valid_footer_anchor", placeholder_type=kind)
                self.issue("footer_unavailable", f"Target {kind} cannot be placed within the slide")
                self.extras.extend(texts)
                continue
            style = spec["style"]
            size = fit(texts, box, font_ladder(role, style), insets(style, spec["attrs"] is not None))
            if size is None:
                self.fallback(role, "footer_capacity", placeholder_type=kind)
                self.issue("footer_unavailable", f"Target {kind} exceeds its safe text area")
                self.extras.extend(texts)
                continue
            if spec["attrs"] is None:
                self.fallback(role, "master_only_or_default_folio", placeholder_type=kind, bbox_emu=list(box))
            self.text(role, box, spec, texts, size, color="tx2",
                      field=number_field(self.part) if role == "number" else None,
                      align="r" if role == "number" and spec["attrs"] is None else None)

    def title(self, title, cover):
        width, height = self.template.size
        ph = candidate(self.phs, "cover" if cover else "title", self.template.size, self.occupied)
        box = ph["box"] if ph else None
        style = ph["style"] if ph else master_style(self.layout, "title")
        options = font_ladder("title", style, cover)
        if box is None:
            self.fallback("title", "no_usable_title_placeholder")
            self.issue("placeholder_fallback", "Title placed in the target design's free title area")
            y = height // (5 if cover else 14)
            region = (width // 16, y, width * 7 // 8, height * (26 if cover else 22) // 100)
            box = free_box(region, self.occupied, (width // 3, height // 11))
        pad = insets(style, bool(ph))
        fitted = title_fit(title, box, options, pad)
        title_extra = []
        if fitted:
            display, font = fitted
            self.text("title", box, ph, [display], font, style, bold=True)
            if display != title:
                self.fallback("title", "wrapped_at_readable_tier", lines=display.count("\n") + 1, font_pt=font)
        elif box:
            pieces = segment(title, box, options[-1], pad)
            if pieces and fit(pieces[:1], box, options[-1:], pad):
                self.text("title", box, ph, pieces[:1], options[-1], style, bold=True)
            title_extra = [title]
        else:
            title_extra = [title]
        if title_extra:
            self.fallback("title", "full_title_in_body_and_notes")
            self.issue("title_capacity", "Full title exceeded the title box's readability limit")
            self.extras.extend(title_extra)
        return box, title_extra

    def content_boxes(self, title_box, prose, assets, cover):
        width, height = self.template.size
        free_start = (title_box[1] + title_box[3] if title_box else height // 5) + height // 70
        region = (width // 16, free_start, width * 7 // 8, height * 91 // 100 - free_start)
        minimum = (width // 6, height // 11)
        ph = candidate(self.phs, "subtitle" if cover else "body", self.template.size, self.occupied)
        body_box = ph["box"] if ph else free_box(region, self.occupied, minimum)
        if not assets:
            return body_box, ph, []

        shown = assets[:6]
        style = ph["style"] if ph else master_style(self.layout, "body")
        ladder, pad = font_ladder("body", style), insets(style, bool(ph))
        choices = []

        def assess(text_box, grid_region, use_slots):
            blocks = self.occupied + ([text_box] if text_box else [])
            matches = visual_placeholders(self.phs, shown, self.template.size, blocks) if use_slots else {}
            blocks.extend(item["box"] for item in matches.values())
            free = free_box(grid_region, blocks, (540000, 450000)) if grid_region else None
            pending = [index for index in range(len(shown)) if index not in matches]
            arrangements = list(visual_grids(free, len(pending))) or [[]]
            font = fit(prose, text_box, ladder, pad) if prose else ladder[0]
            for grid in arrangements:
                slots = {index: (item["box"], item) for index, item in matches.items()}
                slots.update({index: (box, None) for index, box in zip(pending, grid)})
                quality = {index: visual_quality(shown[index], box) for index, (box, _) in slots.items()}
                readable = [value for value in quality.values() if value]
                score = (bool(font), len(readable), sum(value >= .72 for value in readable),
                         sum(quality[index] >= .60 for index in matches), min(readable, default=0), sum(readable), font or 0)
                choices.append((score, text_box, slots))

        for use_slots in (True, False):
            assess(body_box if prose else None, region, use_slots)
        if prose and body_box:
            free = free_box(region, self.occupied, minimum)
            for area in dict.fromkeys((body_box, free)):
                if not area:
                    continue
                x, y, w, h = area
                gap = max(70000, min(w, h) // 22)
                for ratio in (30, 42):
                    left, top = w * ratio // 100, h * ratio // 100
                    assess((x, y, left, h), (x + left + gap, y, w - left - gap, h), False)
                    assess((x, y, w, top), (x, y + top + gap, w, h - top - gap), False)
        _, body_box, slots = max(choices, key=lambda choice: choice[0])
        return body_box, ph, [slots.get(index) for index in range(len(shown))]

    def body(self, texts, box, ph, allow_secondary):
        if not texts:
            return []
        if not box:
            self.fallback("body", "no_free_body_area")
            return texts
        if not ph:
            self.fallback("body", "no_usable_body_placeholder", bbox_emu=list(box))
            self.issue("placeholder_fallback", "Body placed in the target design's free content area")
        elif box != ph["box"]:
            self.fallback("body", "placeholder_subdivided_for_visuals", bbox_emu=list(box))
        style = ph["style"] if ph else master_style(self.layout, "body")
        options = font_ladder("body", style)
        pad = insets(style, bool(ph))
        font = fit(texts, box, options, pad)
        if font is not None:
            self.text("body", box, ph, texts, font, style)
            return []
        x, y, width, height = box
        if len(texts) > 1:
            other = candidate(self.phs, "body", self.template.size, [*self.occupied, box]) if allow_secondary else None
            columns = []
            if other:
                columns.append((box, other["box"], other, "target_secondary_placeholder"))
            if width >= 6100000:
                gap = width // 24
                left_width = (width - gap) // 2
                columns.append(((x, y, left_width, height), (x + left_width + gap, y, width - left_width - gap, height),
                                None, "two_columns"))
            if self.body_columns(texts, ph, style, options, pad, columns):
                return []
        floor = options[-1]
        remaining = list(texts)
        shown = []
        for index, text in enumerate(texts):
            if not fit([text], box, [floor], pad) and not shown:
                parts = segment(text, box, floor, pad)
                if len(parts) >= 2 and fit(parts[:1], box, [floor], pad):
                    shown, remaining = parts[:1], [*parts[1:], *texts[index + 1:]]
                break
            if fit([*shown, text], box, [floor], pad) is None:
                break
            shown.append(text)
            remaining = remaining[1:]
        if shown:
            self.text("body", box, ph, shown, fit(shown, box, options, pad), style)
        return remaining

    def body_columns(self, texts, ph, style, options, pad, columns):
        middle = len(texts) // 2
        for left, right, other, reason in columns:
            other_style = other["style"] if other else master_style(self.layout, "body")
            other_options = font_ladder("body", other_style)
            other_pad = insets(other_style, bool(other))
            for split in sorted(range(1, len(texts)), key=lambda index: abs(index - middle)):
                a = fit(texts[:split], left, options, pad)
                b = fit(texts[split:], right, other_options, other_pad)
                if a and b:
                    shared = [point for point in options if point <= min(a, b) and point in other_options]
                    if shared and min(a, b) - shared[0] <= 2:
                        a = b = shared[0]
                    self.text("body", left, ph, texts[:split], a, style)
                    self.text("body", right, other, texts[split:], b, other_style)
                    self.fallback("body", reason, columns=2)
                    return True
        return False

    def visuals(self, assets, slots, header_ink):
        unplaced = []
        for asset, slot in zip(assets, slots):
            if not slot:
                unplaced.append(asset)
                continue
            kind = asset["kind"]
            cell, binding = slot
            frame, cap, caption, cap_font, conflict = visual_frame(asset, cell)
            ident, name = self.next_shape(kind)
            try:
                if min(frame[2:]) < 260000:
                    raise ValueError("Visual area is too small")
                if kind == "image":
                    result, data = picture(self.package, self.part, self.tree, ident, name, asset, frame, binding)
                    if data["format"] == "svg" and asset["blob"]["fallback"] is None:
                        self.issue("vector_fallback_missing", f"{asset['label'] or name}: SVG has no compatibility raster")
                elif kind == "table":
                    result, data = table_frame(self.tree, ident, name, asset, frame, binding, self.lang, header_ink)
                    if asset.get("old_box") and data["fit"] == "reflow":
                        self.fallback(kind, "table_reflow_at_readability_floor", label=asset["label"],
                                      original_size=data["original_size"], bbox_emu=list(result))
                else:
                    result, data = self.importer.write(self.part, self.tree, ident, name, asset, frame, binding,
                                                       self.next_identifier)
            except (ValueError, KeyError, SyntaxError) as exc:
                unplaced.append(asset)
                self.fallback(kind, "visual_requires_larger_area", label=asset["label"], detail=str(exc))
                continue
            if binding is None:
                self.fallback(kind, "visual_placed_in_free_area", label=asset["label"], bbox_emu=list(result))
            self.receipt(ident, kind, result, binding, label=asset["label"], **data)
            full_caption = visual_caption(asset)[0]
            if conflict:
                self.extras.append(asset["caption"])
                self.issue("figure_caption_conflict", "Declared visual label differs from its source caption",
                           label=asset["label"], caption=asset["caption"])
            elif cap and (not cap_font or caption != full_caption):
                self.extras.append(full_caption)
                self.fallback("caption", "full_caption_in_notes", label=asset["label"])
                if not cap_font:
                    self.issue("caption_capacity", "Visual label had no readable caption area", label=asset["label"])
            if cap_font:
                self.text("caption", cap, None, [caption], cap_font, color="tx2")
                self.elements[-1].update({"visual_shape_id": ident, "label": asset["label"]})
        return [*unplaced, *assets[len(slots):]]

    def finish(self, root_part, pres, notes_data, positions, record):
        master, attrs, notes = notes_data
        index = self.index
        self.package.put(self.part, xml(self.root), PPT_TYPE + "slide+xml")
        self.package.connect(self.part, "slideLayout", self.layout["layout_id"])
        note = attach_notes(self.package, self.part, index, master, attrs, [*notes, *self.extras], self.lang)
        rid = self.package.connect(root_part, "slide", self.part)
        add(pres, "p:sldId", id=index + 255).set(RID, rid)
        part = self.layout
        return {"slide_id": self.id, "source_slide": self.slide.get("source_part"),
                "source_index": self.slide.get("source_index"), "source_slide_id": self.slide["slide_id"],
                "slide_number": index, "slide_part": self.part, "notes_part": note, "role": self.slide["role"],
                "title": self.slide["title"], "claim": self.slide.get("claim"), "evidence_ids": self.slide["evidence_ids"],
                "layout_id": part["layout_id"], "layout_name": part["name"], "master": part["master"],
                "theme": part["theme"], "elements": self.elements,
                "layout_selection": record, "template_inheritance": True, "changes": positions}


def contrast_ink(theme, mapping):
    def luminance(role):
        value = theme["palette"].get(mapping.get(role, role))
        if not value or not re.fullmatch(r"[0-9a-fA-F]{6}", value):
            return None
        srgb = [int(value[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        linear = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in srgb]
        return sum(weight * val for weight, val in zip((0.2126, 0.7152, 0.0722), linear))
    fill = luminance("accent1")
    options = []
    if fill is not None:
        for label in ("bg1", "tx1"):
            ink = luminance(label)
            if ink is not None:
                options.append(((max(ink, fill) + 0.05) / (min(ink, fill) + 0.05), label))
    return max(options)[1] if options else "bg1"


def deferred(page, texts, visuals):
    if texts:
        original = page.slide["paragraphs"] if page.slide.get("source_index") else texts
        page.extras.extend(original)
        page.fallback("body", "remaining_text_retained_in_notes", paragraphs=len(texts))
        page.issue("body_capacity", "Text beyond the locked slide capacity was retained in speaker notes")
    for item in visuals:
        label = item["label"] or item.get("original_name") or item["kind"]
        page.extras.extend(line for line in (label, item.get("caption", "")) if line)
        if item["kind"] == "table":
            page.extras.extend(" | ".join(row) for row in item["rows"])
        elif item["kind"] == "chart":
            page.extras.extend(item["values"][0])
        elif item["kind"] == "native":
            page.extras.extend(elem.text for elem in item["shape"].findall(".//a:t", NS) if elem.text)
        page.fallback(item["kind"], "visual_unplaced", label=label)
        page.issue("visual_unplaced", f"{label} cannot be placed at a readable size; refer to the original asset")


def build(template, slides, destination, *, lang, allow_split, slide_limit):
    from opc import theme_info

    package, pres = target_base(template)
    note_master, note_attrs = notes_master(template, package, pres)
    pres_list = pres.find("p:sldIdLst", NS)
    template_themes = {part: theme_info(template.package.root(part)) for part in set(template.themes.values())}
    issues, records, fallbacks = [], [], []
    native_parts = {}
    folio_start = int(pres.get("firstSlideNum", 1))
    for logical_index, slide in enumerate(slides, 1):
        layout, reason = choose_layout(template, slide)
        remaining, visuals = list(slide["paragraphs"]), list(slide["visuals"])
        for continuation in range(1, 41):
            index = len(records) + 1
            page = Page(package, template, slide, layout, index, continuation, lang, native_parts)
            if continuation == 1:
                for problem in slide.get("issues", []):
                    page.issue(**problem)
                if reason in {"missing_layout", "ambiguous_layout", "substitute_layout"}:
                    page.fallback("layout", reason, requested=slide.get("layout"), chosen=layout["name"])
                    page.issue("layout_fallback", f"Requested or preferred layout unavailable or ambiguous; used {layout['name'] or layout['type']}")
            cover = slide["role"] == "cover"
            page.folios(folio_start + index - 1, cover)
            title_box, long_title = page.title(slide["title"], cover)
            if continuation == 1 and long_title:
                remaining = [*long_title, *remaining]
            body_box, body_ph, plot_slots = page.content_boxes(title_box, remaining, visuals, cover)
            before_text, visual_count = remaining, len(visuals)
            remaining = page.body(remaining, body_box, body_ph, not visuals)
            ink = contrast_ink(template_themes[layout["theme"]], layout["color_mapping"])
            visuals = page.visuals(visuals, plot_slots, ink)
            exhausted = not remaining and not visuals
            can_split = (allow_split and continuation < 40 and (before_text != remaining or visual_count != len(visuals))
                         and (slide_limit is None or index + len(slides) - logical_index < slide_limit))
            if not exhausted and can_split:
                page.fallback("page", "continuation_at_readability_floor", remaining_paragraphs=len(remaining),
                              remaining_visuals=len(visuals))
            elif not exhausted:
                deferred(page, remaining, visuals)
            notes = list(slide["notes"])
            if continuation > 1:
                notes = [f"Continuation {continuation} / 续页 {continuation}"]
            if slide.get("evidence_notes"):
                notes.extend(["", *slide["evidence_notes"]])
            positions = {"starting_layout_id": slide.get("old_layout_id"),
                         "starting_master": slide.get("old_master"), "starting_theme": slide.get("old_theme"),
                         "starting_boxes_emu": slide.get("old_boxes", []) if continuation == 1 else [],
                         "replaced_design_elements": slide.get("ignored", []) if continuation == 1 else [],
                         "continuation": continuation}
            records.append(page.finish(template.part, pres_list, (note_master, note_attrs, notes), positions, reason))
            issues.extend(page.issues)
            fallbacks.extend(page.fallbacks)
            if exhausted or not can_split:
                break
    package.put(template.part, xml(pres), PPT_TYPE + "presentation.main+xml")
    # Re-open the actual written file in the independent verification stage.
    package.write(destination)
    return records, fallbacks, issues

