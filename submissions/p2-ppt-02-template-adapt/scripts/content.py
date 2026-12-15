"""Extract editable content from a starting deck, independently of its slide design."""

from collections import Counter
from pathlib import PurePosixPath
import re
from xml.etree import ElementTree as ET

from assets import from_blob
from layout import FIGURE_REF, figure_refs, footer_specs
from opc import (FOLIO, NS, RID, TITLE, bounds, digest, local, paragraphs, ph_type, placeholder, q, shape_props, shapes,
                 transform, xml)


MIGRATABLE = {"chart", "image", "diagramData", "diagramLayout", "diagramQuickStyle",
              "diagramColors", "diagramDrawing", "package"}
FORMATTING = {"chartStyle", "chartColorStyle", "theme", "themeOverride"}
REL_ATTR = "{" + NS["r"] + "}"


def text_key(text):
    return "".join(text.split())


def metadata(shape):
    props = shape_props(shape)
    if props is None:
        return "", ""
    return props.get("name", ""), props.get("descr", "") or props.get("title", "")


def label_in(text):
    match = FIGURE_REF.search(text)
    return match[0] if match else ""


def table_content(table):
    rows, merges = [], []
    for tr in table.findall("a:tr", NS):
        rows.append(["\n".join(paragraphs(cell.find("a:txBody", NS))) for cell in tr.findall("a:tc", NS)])
        merges.append([{key: cell.attrib[key] for key in ("gridSpan", "rowSpan", "hMerge", "vMerge") if key in cell.attrib}
                       for cell in tr.findall("a:tc", NS)])
    return rows, merges


def picture_blob(package, part, shape):
    blip = shape.find("p:blipFill/a:blip", NS)
    if blip is None:
        raise ValueError("Picture has no embedded DrawingML blip")
    rels = package.rels(part)
    svg = blip.find(".//asvg:svgBlip", NS)
    base = rels.get(blip.get(q("r:embed")))
    vector = rels.get(svg.get(q("r:embed"))) if svg is not None else None

    def load(rel):
        if not rel or rel.kind != "image" or rel.external or rel.part not in package.parts:
            raise ValueError("Picture target is external, absent or invalid")
        return from_blob(package.parts[rel.part], PurePosixPath(rel.part).suffix[1:])

    if vector and vector != base:
        raster, main = load(base), load(vector)
        return from_blob(main["data"], main["extension"], raster)
    return load(base)


def chart_values(package, part):
    chart = package.root(part)
    values = [element.text or "" for element in chart.iter() if element.tag in {q("c:v"), q("c:f"), q("a:t")}]
    workbooks = sorted(digest(package.parts[value]) for value in package.links(part, "package")
                       if value in package.parts)
    return values, workbooks


def notes_content(deck, slide):
    path = deck.package.link(slide, "notesSlide", required=False)
    if not path:
        return [], None
    notes = deck.package.root(path)
    items = []
    for shape in shapes(notes):
        ph = placeholder(shape)
        if ph is not None and ph_type(ph) != "body":
            continue
        items.extend(paragraphs(shape.find("p:txBody", NS)))
    return items, path


def drawing_signature(shape):
    properties = shape.find("p:spPr", NS)
    if properties is None or shape.tag not in {q("p:sp"), q("p:cxnSp")} or not bounds(shape):
        return None
    style = shape.find("p:style", NS)
    return shape.tag, xml(properties), xml(style) if style is not None else b""


def design_decorations(deck, layout):
    templates = [(layout["layout_id"], layout["xml"]), (layout["master"], layout["master_xml"])]
    text, pictures, drawings = set(), set(), set()
    for part, root in templates:
        for shape in shapes(root):
            ph = placeholder(shape)
            if ph is not None and ph_type(ph) not in FOLIO:
                continue
            lines = paragraphs(shape.find("p:txBody", NS))
            if any(line.strip() for line in lines):
                text.add(tuple(text_key(line) for line in lines if line.strip()))
            elif ph is None and (signature := drawing_signature(shape)):
                drawings.add(signature)
            if shape.tag == q("p:pic"):
                try:
                    pictures.add(digest(picture_blob(deck.package, part, shape)["data"]))
                except (ValueError, KeyError, ET.ParseError):
                    continue
    return text, pictures, drawings


def compatibility_shapes(shape):
    if shape.tag != q("mc:AlternateContent"):
        return [shape]
    for branch in shape:
        children = [child for child in branch if child.tag.startswith("{" + NS["p"] + "}")]
        if any(local(child.tag) in {"sp", "grpSp", "pic", "graphicFrame", "cxnSp"} for child in children):
            return children
    return []


def read_starter(deck):
    """Read the full ordered slide list. Per-slide evidence and notes survive a new theme."""
    slides = []
    for index, part in enumerate(deck.ordered, 1):
        package = deck.package
        root = package.root(part)
        layout = deck.slide_layout(part)
        decor_text, decor_pics, decor_drawings = design_decorations(deck, layout)
        notes, notes_part = notes_content(deck, part)
        headings, body, visuals, problems, ignored = [], [], [], [], []
        inherited_footers, _ = footer_specs(layout)
        legacy_boxes = []
        if root.find("p:cSld/p:bg", NS) is not None:
            ignored.append({"reason": "slide_background_replaced"})
        for shape in [child for item in shapes(root) for child in compatibility_shapes(item)]:
            kind = local(shape.tag)
            attrs = placeholder(shape)
            name, description = metadata(shape)
            box = bounds(shape)
            if attrs is not None and ph_type(attrs) in FOLIO:
                kind = ph_type(attrs)
                old_text = [line for line in paragraphs(shape.find("p:txBody", NS)) if line.strip()]
                inherited = [line for line in inherited_footers.get(kind, {}).get("text", []) if line.strip()]
                legacy_text = tuple(text_key(line) for line in old_text)
                if old_text and kind in {"hdr", "ftr"} and old_text != inherited and legacy_text not in decor_text:
                    notes.extend(old_text)
                    ignored.append({"reason": "source_footer_content_to_notes", "shape": name})
                else:
                    ignored.append({"reason": "source_footer_replaced", "shape": name})
                continue
            if box:
                legacy_boxes.append({"shape": name, "role": kind, "bbox_emu": list(box)})
            lines = paragraphs(shape.find("p:txBody", NS))
            if kind == "sp" and any(line.strip() for line in lines):
                if attrs is None and tuple(text_key(line) for line in lines if line.strip()) in decor_text:
                    ignored.append({"reason": "copied_template_text_removed", "shape": name})
                    continue
                target = headings if attrs is not None and ph_type(attrs) in TITLE else body
                target.extend(line for line in lines if line.strip())
                continue
            try:
                label = label_in(description) or label_in(name)
                asset = {"label": label, "original_name": name, "old_box": box}
                if kind == "pic":
                    blob = picture_blob(package, part, shape)
                    if digest(blob["data"]) in decor_pics:
                        ignored.append({"reason": "copied_template_picture_removed", "shape": name})
                        continue
                    xf = transform(shape)
                    cropped = shape.find("p:blipFill/a:srcRect", NS)
                    if (cropped is not None and any(int(item) for item in cropped.attrib.values())
                            or xf is not None and (xf.get("rot", "0") != "0" or xf.get("flipH", "0") in {"1", "true"}
                                                  or xf.get("flipV", "0") in {"1", "true"})):
                        ignored.append({"reason": "picture_crop_or_orientation_reset", "shape": name})
                    visuals.append({**asset, "kind": "image", "blob": blob})
                elif kind == "graphicFrame":
                    graphic = shape.find("a:graphic/a:graphicData", NS)
                    table = graphic.find("a:tbl", NS) if graphic is not None else None
                    chart = graphic.find("c:chart", NS) if graphic is not None else None
                    if table is not None:
                        rows, merges = table_content(table)
                        columns = tuple(int(item.get("w", "0")) for item in table.findall("a:tblGrid/a:gridCol", NS))
                        heights = tuple(int(item.get("h", "0")) for item in table.findall("a:tr", NS))
                        widths = columns if rows and len(columns) == len(rows[0]) and all(value > 0 for value in columns) else ()
                        visuals.append({**asset, "kind": "table", "rows": rows, "merges": merges,
                                        "column_widths": widths, "row_heights": heights})
                    elif chart is not None:
                        rel = package.rels(part).get(chart.get(RID))
                        if not rel or rel.external or rel.kind != "chart" or rel.part not in package.parts:
                            raise ValueError("Native chart part unavailable")
                        visuals.append({**asset, "kind": "chart", "source": package, "origin": part,
                                        "shape": shape, "values": chart_values(package, rel.part)})
                    elif graphic is not None and box and gfx_supported(graphic, package, part):
                        visuals.append({**asset, "kind": "native", "source": package, "origin": part, "shape": shape})
                    else:
                        raise ValueError("Unsupported native frame (for example linked OLE or media)")
                elif kind in {"grpSp", "cxnSp", "sp"} and attrs is None and box and min(box[2:]) > 0:
                    # Flat full-slide designs belong to the starting theme. Keep editable content geometry.
                    if drawing_signature(shape) in decor_drawings:
                        ignored.append({"reason": "copied_template_drawing_removed", "shape": name})
                    elif kind == "sp" and box[2] * box[3] >= deck.size[0] * deck.size[1] * 0.55:
                        ignored.append({"reason": "source_background_shape_removed", "shape": name})
                    elif gfx_supported(shape, package, part):
                        visuals.append({**asset, "kind": "native", "source": package, "origin": part, "shape": shape})
                    else:
                        raise ValueError("Unsupported relationship on native object")
                elif kind not in {"sp", "cxnSp"}:
                    raise ValueError(f"Unsupported editable shape {kind}")
            except (ValueError, KeyError, ET.ParseError) as exc:
                problems.append({"kind": "starter_object_unavailable", "message": f"{name or kind}: {exc}"})
                retained = [text.text for text in shape.findall(".//a:t", NS) if text.text]
                body.extend(retained)
        for visual_kind, expected in (("image", "figure"), ("chart", "figure"), ("table", "table")):
            matches = [asset for asset in visuals if asset["kind"] == visual_kind]
            captions = [label_in(line.lstrip()) for line in [*headings, *body] if FIGURE_REF.match(line.lstrip())]
            labels = list(dict.fromkeys(label for label in captions if any(kind == expected for kind, _ in figure_refs(label))))
            if len(labels) == len(matches):
                for item, label in zip(matches, labels):
                    item["label"] = item["label"] or label
        if headings:
            title, *extra = headings
            body = [*extra, *body]
            title_generated = False
        elif body:
            title = body.pop(0)
            title_generated = False
        else:
            title = f"Slide {index}"
            title_generated = True
        slides.append({"slide_id": f"s{index:03d}", "role": "cover" if index == 1 else "content",
                       "title": title, "title_generated": title_generated, "claim": None,
                       "paragraphs": body, "visuals": visuals, "notes": notes,
                       "source_index": index, "source_part": part, "source_notes_part": notes_part,
                       "old_layout_id": layout["layout_id"], "old_layout_name": layout["name"],
                       "old_layout_type": layout["type"], "old_master": layout["master"], "old_theme": layout["theme"],
                       "old_boxes": legacy_boxes, "issues": problems, "ignored": ignored})
    return slides


def gfx_supported(shape, package, origin):
    rels = package.rels(origin)
    for element in shape.iter():
        for key, value in element.attrib.items():
            if key.startswith(REL_ATTR):
                rel = rels.get(value)
                if rel is None or (rel.kind not in MIGRATABLE and rel.kind != "hyperlink"):
                    return False
                if rel.external and rel.kind != "hyperlink":
                    return False
    return True


def visual_signature(item):
    if item["kind"] == "image":
        return digest(item["blob"]["data"])
    if item["kind"] == "table":
        return tuple(tuple(row) for row in item["rows"])
    if item["kind"] == "chart":
        return tuple(map(tuple, item["values"]))
    return None


def visual_counter(items):
    return Counter((item["kind"], visual_signature(item)) for item in items if item["kind"] != "native")

