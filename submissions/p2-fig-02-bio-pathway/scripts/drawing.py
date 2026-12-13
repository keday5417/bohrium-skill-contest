"""Editable pathway drawing, vector PDF, and optional external preview checks."""

from collections import Counter
import math
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zlib
import unicodedata

from contract import svg_xml
from raster import render_svg as stdlib_svg_png

from layout import (COMPAINT, EDGE_RULES, FC_LIMIT, INK, MUTED, PAPER, P_THRESHOLD,
                    box, compartment_kind, confidence_width, edge_visual, fc_color,
                    n, node_visual, number, text_width, wrap_text)


SVG_NS = "http://www.w3.org/2000/svg"
INKSCAPE_NS = "http://www.inkscape.org/namespaces/inkscape"
ET.register_namespace("", SVG_NS)
ET.register_namespace("inkscape", INKSCAPE_NS)
LAYERS = ("background", "compartments", "edges", "entities", "legend")
INTERACTION_LABELS = {
    "activation": "Activation", "inhibition": "Inhibition", "modification": "Modification",
    "binding": "Binding / assembly", "transport": "Transport / translocation",
    "uncertain": "Association / direction unknown",
}


def _svg(parent, tag, **attrs):
    attrs = {key.removesuffix("_").replace("_", "-"): n(value) if isinstance(value, (float, int)) else str(value)
             for key, value in attrs.items() if value is not None}
    return ET.SubElement(parent, "{" + SVG_NS + "}" + tag, attrs)


def _text(parent, content, x, y, size=15, fill=INK, anchor="start", weight="normal", style="normal", **attrs):
    element = _svg(parent, "text", x=x, y=y, font_size=size, text_anchor=anchor, font_weight=weight,
                   font_style=style, font_family="Arial, Helvetica, sans-serif", fill=fill, **attrs)
    element.text = content
    return element


def _rect(parent, x, y, w, h, **attrs):
    return _svg(parent, "rect", x=x, y=y, width=w, height=h, **attrs)


def _line(parent, a, b, **attrs):
    return _svg(parent, "line", x1=a[0], y1=a[1], x2=b[0], y2=b[1], **attrs)


def _points(points):
    return " ".join(n(point[0]) + "," + n(point[1]) for point in points)


def _metadata(item):
    return {"data_source_id": item.get("source_id"), "data_evidence_id": item.get("evidence_id"),
            "data_evidence_status": item.get("evidence_status")}


def _draw_compartments(layer, compartments):
    for compartment in compartments:
        cid = compartment["compartment_id"]
        kind = compartment_kind(compartment)
        fill, stroke = COMPAINT.get(kind, COMPAINT["unspecified"])
        x, y, w, h = box(compartment)
        group = _svg(layer, "g", id="compartment-" + cid, data_compartment_id=cid,
                     data_kind=kind, **_metadata(compartment))
        _rect(group, x, y, w, h, fill=fill, stroke=stroke if kind != "plasma_membrane" else "none",
              stroke_width=1, class_="compartment-frame")
        for index, coordinate in enumerate(compartment.get("membrane_lines", []), 1):
            _line(group, (x, coordinate), (x + w, coordinate), stroke=stroke, stroke_width=2.7 if
                  kind == "plasma_membrane" else 1.45, data_membrane_line=index)
        label_rows = wrap_text(compartment["label"], 13, 138)
        if kind == "plasma_membrane":
            label_rows = wrap_text(compartment["label"], 11, 140)
            baseline = y + max(10, (h + 8 - (len(label_rows) - 1) * 11) / 2)
            step = 11
        else:
            baseline, step = y + 30, 16
        for row, label in enumerate(label_rows):
            _text(group, label, x + 15, baseline + row * step,
                  size=11 if kind == "plasma_membrane" else 13, fill=INK, weight="bold",
                  class_="compartment-label")


def _edge_tip(group, previous, tip, endpoint, color, width, side):
    if endpoint == "none":
        return
    x, y = tip
    span = math.dist(previous, tip)
    ux, uy = (x - previous[0]) / span, (y - previous[1]) / span
    size = 9.5 + width
    half = 4.4 + width / 2
    base = (x - size * ux, y - size * uy)
    a, b = ((base[0] - half * uy, base[1] + half * ux),
            (base[0] + half * uy, base[1] - half * ux))
    attrs = {"data_endpoint": endpoint, "data_side": side, "stroke": color,
             "stroke_width": min(2.5, width), "stroke_linejoin": "round"}
    if endpoint == "dot":
        center = (x - ux * 4.1, y - uy * 4.1)
        _svg(group, "circle", cx=center[0], cy=center[1], r=3.65, fill=color, **attrs)
    elif endpoint == "bar":
        x, y = x - 3.5*ux, y - 3.5*uy
        line_a, line_b = (x - half * uy, y + half * ux), (x + half * uy, y - half * ux)
        _line(group, line_a, line_b, **attrs)
    elif endpoint == "triangle":
        _svg(group, "polygon", points=_points((a, tip, b)), fill=color, **attrs)
    elif endpoint == "modification":
        _svg(group, "polygon", points=_points((a, tip, b)), fill=PAPER, **attrs)
    else:
        _svg(group, "polyline", points=_points((a, tip, b)), fill="none", **attrs)
        shift_a = (a[0] - ux * 6, a[1] - uy * 6)
        shift_b = (b[0] - ux * 6, b[1] - uy * 6)
        mid = (x - ux * 6, y - uy * 6)
        _svg(group, "polyline", points=_points((shift_a, mid, shift_b)), stroke=color,
             stroke_width=min(width, 2.1), fill="none", class_="transport-chevron")


def _edge(group, edge, route, badge_xy=None, label_xy=None):
    visual = edge_visual(edge)
    stroke, width = visual["stroke"], visual["stroke_width"]
    visible = route
    if visual["head"] == "bar":
        (a,b),(x,y) = route[-2:]
        scale = 3.5/math.hypot(x-a,y-b)
        visible = route[:-1]+[(x-(x-a)*scale,y-(y-b)*scale)]
    _svg(group, "polyline", points=_points(visible), fill="none", stroke=stroke, stroke_width=width,
         stroke_dasharray=visual["dash"] or "none", stroke_linejoin="round", stroke_linecap="round",
         class_="edge-line")
    _edge_tip(group, route[-2], route[-1], visual["head"], stroke, width, "target")
    _edge_tip(group, route[1], route[0], visual["tail"], stroke, width, "source")
    if badge_xy and visual["badge"]:
        text = visual["badge"]
        x, y = badge_xy
        w = max(19, text_width(text, 12) + 12)
        badge = _svg(group, "g", class_="edge-badge", data_badge=text)
        _rect(badge, x - w / 2, y - 9.5, w, 19, fill=PAPER, stroke=stroke, stroke_width=1, rx=5)
        _text(badge, text, x, y + 4, 12, stroke, "middle", "bold")
    if label_xy and edge.get("label"):
        x, y = label_xy
        content = edge["label"]
        width = max(28, text_width(content, 11) + 9)
        _rect(group, x - width/2, y - 9, width, 17.5, fill=PAPER, rx=3, class_="edge-label-background")
        _text(group, content, x, y + 3, 11, stroke, "middle", class_="edge-label")


def _glyph(group, node, entities):
    x, y, w, h = box(node)
    visual = node_visual(node)
    shape = visual["shape"]
    cls = {"class_": "node-shape", "fill": visual["fill"], "stroke": visual["stroke"],
           "stroke_width": visual["stroke_width"]}
    if shape == "small_molecule":
        polygon = [(x + 12, y), (x+w-12, y), (x+w, y+h/2), (x+w-12, y+h), (x+12, y+h), (x, y+h/2)]
        _svg(group, "polygon", points=_points(polygon), **cls)
    elif shape == "cell_type":
        _svg(group, "ellipse", cx=x+w/2, cy=y+h/2, rx=w/2, ry=h/2, **cls)
    else:
        radius = {"gene": 4, "protein": 13, "complex": 10, "receptor": 13, "placeholder": 6}[shape]
        _rect(group, x, y, w, h, rx=radius, stroke_dasharray="3 4" if shape == "placeholder" else None,
              **cls)
    if shape == "complex":
        _rect(group, x+4, y+4, w-8, h-8, rx=7, fill="none", stroke=visual["stroke"],
              stroke_width=.8, class_="complex-inner-outline")
    if shape == "receptor":
        cy = y+h/2
        _line(group, (x+1, cy-9), (x+11, cy-9), stroke=visual["stroke"], stroke_width=2)
        _line(group, (x+w-11, cy-9), (x+w-1, cy-9), stroke=visual["stroke"], stroke_width=2)
        _line(group, (x+1, cy+9), (x+11, cy+9), stroke=visual["stroke"], stroke_width=2)
        _line(group, (x+w-11, cy+9), (x+w-1, cy+9), stroke=visual["stroke"], stroke_width=2)
    members = [entities[item]["label"] for item in node.get("members", []) if item in entities]
    labels = wrap_text(node["label"], 16, w - 30)
    member_rows = wrap_text("  ·  ".join(members), 11, w - 27)
    text_height = 18 * len(labels) + (15 * len(member_rows) + 5 if member_rows else 0)
    start = y + (h - text_height) / 2 + 15
    for row, content in enumerate(labels):
        _text(group, content, x+w/2, start + row*18, 16, INK, "middle", "bold",
              visual["font_style"], class_="entity-label")
    for row, content in enumerate(member_rows):
        _text(group, content, x+w/2, start + len(labels)*18 + row*15, 11, MUTED, "middle",
              class_="complex-members")
    if visual["significant"]:
        _text(group, "*", x+w-13, y+17, 17, "#40306e", "middle", "bold", class_="significance-star")


def _legend_info(spec):
    kinds = {edge["kind"]: edge for edge in spec["edges"]}
    return ([kinds[kind] for kind in EDGE_RULES if kind in kinds],
            any(number(node, "log2FC") is not None for node in spec["entities"]),
            any(number(node, "p_val") is not None for node in spec["entities"]),
            any(number(edge, "confidence") is not None for edge in spec["edges"]),
            any(node["kind"] == "gene" for node in spec["entities"]))


def _legend(layer, spec):
    w, y = spec["canvas"]["width"], spec["canvas"]["legend_y"]
    _line(layer, (32, y-16), (w-32, y-16), stroke="#a9bdc1", stroke_width=1)
    interactions, fc, pval, confidence, gene = _legend_info(spec)
    if interactions:
        _text(layer, "Interactions", 34, y + 8, 13, INK, weight="bold")
    for index, item in enumerate(interactions):
        kind = item["kind"]
        group = _svg(layer, "g", id="legend-edge-" + kind, data_legend_kind=kind)
        x, row_y = 36 + (index % 3) * ((w - 68) / 3), y + 35 + 33 * (index // 3)
        sample = {**item, "confidence": None}
        _edge(group, sample, [[x, row_y], [x+51, row_y]], [x+25, row_y-2])
        label = INTERACTION_LABELS[kind]
        if kind == "modification":
            codes = {edge.get("modification") for edge in spec["edges"] if edge["kind"] == kind}
            names = {"+P": "Phosphorylation", "Ub": "Ubiquitination", "Ac": "Acetylation"}
            terms = [(code, meaning) for code, meaning in names.items() if code in codes]
            if terms:
                label = terms[0][1] if len(terms) == 1 else label + " (" + "/".join(code for code, _ in terms) + ")"
        _text(group, label, x+61, row_y+4, 12, INK)
    y += 107 if interactions else 4
    if fc or pval or confidence:
        _text(layer, "Data encodings", 34, y + 3, 13, INK, weight="bold")
    row = y + 34
    if fc:
        _text(layer, "log2FC", 35, row + 4, 12, INK)
        count = 42
        for i in range(count + 1):
            value = (2 * i / count - 1) * FC_LIMIT
            _rect(layer, 96 + 5 * i, row-9, 5.15, 15, fill=fc_color(value),
                  data_legend_log2fc=n(value))
        _rect(layer, 96, row-9, 215, 15, fill="none", stroke="#b3a6a3", stroke_width=.7)
        for value, x in ((-FC_LIMIT, 98), (0, 203.5), (FC_LIMIT, 308)):
            _text(layer, ("≤ " if value < 0 else "≥ " if value > 0 else "") + n(value),
                  x, row + 22, 10, MUTED, "middle")
        _text(layer, "Missing values use the entity's base color.", 96, row + 38, 10, MUTED)
    if pval:
        x = 355 if fc else 35
        _rect(layer, x, row - 10, 20, 16, rx=3, fill=PAPER, stroke="#40306e", stroke_width=2.7)
        _text(layer, "*", x+10, row+4, 16, "#40306e", "middle", "bold")
        _text(layer, "p < " + n(P_THRESHOLD), x + 29, row + 4, 12, INK)
    if confidence:
        x = 505 if fc else 190 if pval else 35
        _text(layer, "Confidence", x, row + 4, 12, INK)
        for i, value in enumerate((0, .5, 1)):
            xx = x + 77 + i * 52
            _line(layer, (xx, row-1), (xx+36, row-1), stroke=MUTED, stroke_width=confidence_width(value),
                  data_legend_confidence=n(value))
            _text(layer, n(value), xx+18, row+20, 10, MUTED, "middle")
        _text(layer, "Missing values use the default width.", x+77, row+38, 10, MUTED)
    if gene:
        foot_y = y + (92 if fc or pval or confidence else 22)
        _text(layer, "Gene symbols are italic.", 35, foot_y, 11, MUTED, style="italic")


def render_svg(spec):
    """Return a named, layered SVG with editable text and source-tagged glyphs."""
    w, h = spec["canvas"]["width"], spec["canvas"]["height"]
    root = ET.Element("{" + SVG_NS + "}svg", {"width": n(w), "height": n(h),
                      "viewBox": f"0 0 {n(w)} {n(h)}", "role": "img", "version": "1.1"})
    _svg(root, "title").text = spec.get("title") or "Biological mechanism"
    _svg(root, "desc").text = "Source-anchored pathway with compartment, entity, interaction and legend layers."
    layers = {}
    for name in LAYERS:
        element = _svg(root, "g", id="layer-" + name)
        element.set("{" + INKSCAPE_NS + "}groupmode", "layer")
        element.set("{" + INKSCAPE_NS + "}label", name.capitalize())
        layers[name] = element
    _rect(layers["background"], 0, 0, w, h, fill=PAPER, id="background")
    for index, line in enumerate(spec["canvas"]["title_rows"]):
        _text(layers["background"], line, 32, 62 + index*34, 29, INK, weight="bold", class_="figure-title")
    _draw_compartments(layers["compartments"], spec["compartments"])
    for edge in spec["edges"]:
        group = _svg(layers["edges"], "g", id="edge-" + edge["edge_id"], data_edge_id=edge["edge_id"],
                     data_source=edge["source"], data_target=edge["target"], data_kind=edge["kind"],
                     data_direction=edge.get("direction"), **_metadata(edge))
        _edge(group, edge, edge["route"], edge.get("badge_position"), edge.get("label_position"))
    entities = {item["entity_id"]: item for item in spec["entities"]}
    for node in spec["entities"]:
        group = _svg(layers["entities"], "g", id="entity-" + node["entity_id"], data_entity_id=node["entity_id"],
                     data_compartment_id=node["compartment_id"], data_kind=node["kind"],
                     data_official_symbol=node.get("official_symbol"), data_species=node.get("species"),
                     data_transmembrane="true" if node.get("transmembrane") else None,
                     data_log2fc=node.get("log2FC"), data_p_val=node.get("p_val"), **_metadata(node))
        _glyph(group, node, entities)
    _legend(layers["legend"], spec)
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="unicode", xml_declaration=True) + "\n"


def _cell(parent, cell_id, layer, style, rectangle=None, value="", evidence=None):
    element = ET.SubElement(parent, "mxCell", id=cell_id, parent=layer, value=value, style=style, vertex="1")
    if evidence:
        for key, entry in _metadata(evidence).items():
            if entry:
                element.set(key.replace("_", "-"), str(entry))
    if rectangle is not None:
        attrs = {key: n(value) for key, value in zip(("x", "y", "width", "height"), rectangle)}
        ET.SubElement(element, "mxGeometry", attrs, **{"as": "geometry"})
    return element


def _mx_primitive(root, layer, cell_id, item):
    kind = _tag(item)
    if kind == "text":
        font = int(item.get("font-weight") == "bold") + 2 * int(item.get("font-style") == "italic")
        size = float(item.get("font-size", 15))
        x, y = _attrs(item, "x", "y")
        width = text_width(item.text or "", size) + 12
        center = item.get("text-anchor") == "middle"
        style = (f"text;html=0;verticalAlign=middle;align={'center' if center else 'left'};"
                 f"fontColor={item.get('fill', INK)};fontSize={n(size)};fontStyle={font};spacing=0;")
        _cell(root, cell_id, layer, style, (x-width/2 if center else x, y-size, width, size+4), item.text or "")
    elif kind == "rect":
        style = f"rounded={int('rx' in item.attrib)};fillColor={item.get('fill', 'none')};"
        style += f"strokeColor={item.get('stroke', 'none')};strokeWidth={item.get('stroke-width', '1')};"
        _cell(root, cell_id, layer, style, _attrs(item, "x", "y", "width", "height"))
    elif kind == "line" and (item.get("x1") == item.get("x2") or item.get("y1") == item.get("y2")):
        x1, y1, x2, y2 = _attrs(item, "x1", "y1", "x2", "y2")
        width = float(item.get("stroke-width", 1))
        style = f"fillColor={item.get('stroke', MUTED)};strokeColor=none;"
        _cell(root, cell_id, layer, style,
              (min(x1, x2), min(y1, y2)-width/2, abs(x2-x1) or width, abs(y2-y1) or width))


def _semantic_edge(root, layer, edge, entities):
    rule = edge_visual(edge)
    encoding = {"triangle": ("classic", 1), "bar": ("dash", 0),
                "modification": ("block", 0), "dot": ("oval", 1),
                "transport": ("open", 0), "none": ("none", 0)}
    head, filled = encoding[rule["head"]]
    tail, start_fill = encoding[rule["tail"]]
    route = edge["route"]
    style = (f"html=0;rounded=0;strokeColor={rule['stroke']};strokeWidth={n(rule['stroke_width'])};"
             f"startArrow={tail};startFill={start_fill};endArrow={head};endFill={filled};"
             "labelBackgroundColor=#ffffff;align=center;verticalAlign=middle;")
    for endpoint, prefix, point in (("source", "exit", route[0]), ("target", "entry", route[-1])):
        x, y, width, height = box(entities[edge[endpoint]])
        style += f"{prefix}X={n((point[0]-x)/width)};{prefix}Y={n((point[1]-y)/height)};{prefix}Perimeter=0;"
    if rule["dash"]:
        style += "dashed=1;dashPattern=6 5;"
    value = "  ".join(value for value in (rule["badge"], edge.get("label", "")) if value)
    attrs = {"id": "edge-" + edge["edge_id"], "parent": layer,
             "source": "entity-" + edge["source"], "target": "entity-" + edge["target"],
             "edge": "1", "style": style, "value": value, "data-kind": edge["kind"],
             "data-edge-id": edge["edge_id"]}
    for key, entry in _metadata(edge).items():
        if entry:
            attrs[key.replace("_", "-")] = str(entry)
    cell = ET.SubElement(root, "mxCell", attrs)
    geometry = ET.SubElement(cell, "mxGeometry", relative="1", **{"as": "geometry"})
    if len(route) > 2:
        array = ET.SubElement(geometry, "Array", {"as": "points"})
        for x, y in route[1:-1]:
            ET.SubElement(array, "mxPoint", x=n(x), y=n(y))


def render_drawio(spec):
    """Return the uncompressed draw.io graph with native connected edge cells."""
    w, h = spec["canvas"]["width"], spec["canvas"]["height"]
    doc = ET.Element("mxfile", host="app.diagrams.net")
    diagram = ET.SubElement(doc, "diagram", id="f02-pathway", name="Pathway")
    graph = ET.SubElement(diagram, "mxGraphModel", dx=n(w), dy=n(h), grid="0", page="1",
                          pageWidth=n(w), pageHeight=n(h), pageScale="1")
    root = ET.SubElement(graph, "root")
    ET.SubElement(root, "mxCell", id="0")
    layers = {name: "layer-" + name for name in LAYERS}
    for name, key in layers.items():
        ET.SubElement(root, "mxCell", id=key, parent="0", value=name.capitalize())
    # Translate the generated compartment and title shapes as editable native primitives.
    svg = ET.fromstring(render_svg(spec))
    by_id = {item.get("id"): item for item in svg.iter() if item.get("id")}
    for name in ("background", "compartments"):
        for index, item in enumerate(by_id["layer-" + name].iter()):
            compartment_id = item.get("data-compartment-id")
            if name == "compartments" and compartment_id:
                for child_index, child in enumerate(item):
                    cell_id = "compartment-" + compartment_id
                    if child_index:
                        cell_id += "-" + str(child_index)
                    _mx_primitive(root, layers[name], cell_id, child)
            elif name == "background":
                _mx_primitive(root, layers[name], f"{name}-{index}", item)
    entities = {item["entity_id"]: item for item in spec["entities"]}
    for edge in spec["edges"]:
        _semantic_edge(root, layers["edges"], edge, entities)
    for node in spec["entities"]:
        visual = node_visual(node)
        shapes = {"protein": "rounded=1;arcSize=25;", "complex": "shape=doubleRectangle;rounded=1;",
                  "small_molecule": "shape=hexagon;size=0.12;perimeter=hexagonPerimeter2;",
                  "cell_type": "ellipse;perimeter=ellipsePerimeter;", "receptor": "rounded=1;arcSize=18;",
                  "placeholder": "rounded=1;dashed=1;", "gene": "rounded=0;"}
        style = (shapes[visual["shape"]] + f"html=0;whiteSpace=wrap;fillColor={visual['fill']};"
                 f"strokeColor={visual['stroke']};strokeWidth={n(visual['stroke_width'])};"
                 f"fontColor={INK};fontSize=15;fontStyle={3 if visual['font_style']=='italic' else 1};"
                 "align=center;verticalAlign=middle;")
        labels = [node["label"] + ("  *" if visual["significant"] else "")]
        members = [entities[item]["label"] for item in node.get("members", []) if item in entities]
        if members:
            labels.append(" · ".join(members))
        cell = _cell(root, "entity-" + node["entity_id"], layers["entities"], style, box(node),
                     "\n".join(labels), node)
        cell.set("data-kind", node["kind"])
        cell.set("data-compartment-id", node["compartment_id"])
    rendered_legend = by_id["layer-legend"]
    for index, item in enumerate(rendered_legend):
        if item.get("data-legend-kind"):
            line = next(child for child in item if child.get("class") == "edge-line")
            x, y = _coords(line.get("points"))[0]
            left = _cell(root, f"legend-port-{index}-a", layers["legend"], "opacity=0;", (x, y, 0.1, 0.1))
            right = _cell(root, f"legend-port-{index}-b", layers["legend"], "opacity=0;", (x+51, y, .1, .1))
            kind = item.get("data-legend-kind")
            actual = next(edge for edge in spec["edges"] if edge["kind"] == kind)
            rule = edge_visual(actual)
            head = {"triangle":"classic", "bar":"dash", "modification":"block", "dot":"oval",
                    "transport":"open", "none":"none"}[rule["head"]]
            tail = "oval" if kind == "binding" else "none"
            style = (f"strokeColor={rule['stroke']};strokeWidth=1.8;endArrow={head};startArrow={tail};"
                     f"endFill={int(kind in ('activation', 'binding'))};startFill={int(kind == 'binding')};"
                     "labelBackgroundColor=#ffffff;exitX=0;exitY=0;entryX=0;entryY=0;")
            if rule["dash"]:
                style += "dashed=1;dashPattern=6 5;"
            cell = ET.SubElement(root, "mxCell", id=f"legend-line-{index}", parent=layers["legend"], edge="1",
                                 source=left.get("id"), target=right.get("id"), style=style,
                                 value=rule["badge"], **{"data-legend-kind":kind})
            ET.SubElement(cell, "mxGeometry", relative="1", **{"as":"geometry"})
            _mx_primitive(root, layers["legend"], f"legend-label-{index}", item[-1])
        else:
            _mx_primitive(root, layers["legend"], f"legend-{index}", item)
    ET.indent(doc, space="  ")
    return ET.tostring(doc, encoding="unicode", xml_declaration=True) + "\n"


def _tag(item):
    return item.tag.split("}")[-1]


def _attrs(item, *names):
    return tuple(float(str(item.get(name, 0)).removesuffix("px")) for name in names)


def _coords(points):
    return [tuple(map(float, point.split(","))) for point in points.split()]


class _PDF:
    def __init__(self):
        self.objects = []

    def add(self, value):
        self.objects.append(value.encode("ascii") if isinstance(value, str) else value)
        return len(self.objects)

    def stream(self, raw):
        payload = zlib.compress(raw, 7)
        return self.add(f"<< /Length {len(payload)} /Filter /FlateDecode >>\nstream\n".encode("ascii")
                        + payload + b"\nendstream")

    def finish(self, root):
        output = bytearray(b"%PDF-1.7\n%\xe5\xf1\xf4\xe9\n")
        offsets = [0]
        for index, fragment in enumerate(self.objects, 1):
            offsets.append(len(output))
            output += f"{index} 0 obj\n".encode("ascii") + fragment + b"\nendobj\n"
        xref = len(output)
        table = [f"xref\n0 {len(offsets)}\n", "0000000000 65535 f \n"]
        table.extend(f"{position:010d} 00000 n \n" for position in offsets[1:])
        table.append(f"trailer\n<< /Size {len(offsets)} /Root {root} 0 R >>\nstartxref\n{xref}\n%%EOF\n")
        output.extend("".join(table).encode("ascii"))
        return bytes(output)


GREEK_SYMBOLS = dict(zip("ΑΒΧΔΕΦΓΗΙϑΚΛΜΝΟΠΘΡΣΤΥςΩΞΨΖαβχδεφγηιϕκλμνοπθρστυϖωξψζ",
                         b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"))
GREEK_SYMBOLS.update({"≤": 0xa3, "≥": 0xb3, "≠": 0xb9, "∞": 0xa5, "→": 0xae, "←": 0xac})
# Widths of ASCII characters in the standard Helvetica family, in PDF font units.
REGULAR_WIDTHS = (
    278,278,355,556,556,889,667,191,333,333,389,584,278,333,278,278,
    556,556,556,556,556,556,556,556,556,556,278,278,584,584,584,556,
    1015,667,667,722,722,667,611,778,722,278,500,667,556,833,722,778,
    667,778,722,667,611,722,667,944,667,667,611,278,278,278,469,556,
    333,556,556,500,556,556,278,556,556,222,222,500,222,833,556,556,
    556,556,333,500,278,556,500,722,500,500,500,334,260,334,584,
)
BOLD_WIDTHS = (
    278,333,474,556,556,889,722,238,333,333,389,584,278,333,278,278,
    556,556,556,556,556,556,556,556,556,556,333,333,584,584,584,611,
    975,722,722,722,722,667,611,778,722,278,556,722,611,833,722,778,
    667,778,722,667,611,722,667,944,667,667,611,333,278,333,584,556,
    333,556,611,556,611,556,333,611,611,278,278,556,278,889,611,611,
    611,611,389,556,333,611,556,778,556,556,500,389,280,389,584,
)
BASE_FONT = {"F1": "Helvetica", "F2": "Helvetica-Bold", "F5": "Symbol", "F6": "STSong-Light"}


def _font_run(char, bold):
    if char in GREEK_SYMBOLS:
        return "F5", GREEK_SYMBOLS[char], 620, False
    codepoint = ord(char)
    if 0x3400 <= codepoint <= 0x9fff or 0x3000 <= codepoint <= 0x303f or 0xff01 <= codepoint <= 0xff60:
        return "F6", codepoint, 1000, False
    missing = False
    try:
        code = char.encode("cp1252")[0]
    except UnicodeEncodeError:
        code, missing = ord("?"), True
    font = f"F{1 + int(bold)}"
    widths = BOLD_WIDTHS if bold else REGULAR_WIDTHS
    return font, code, widths[code - 32] if 32 <= code <= 126 else 600, missing


def _cmap(mapping, width):
    rows = ["/CIDInit /ProcSet findresource begin", "12 dict begin", "begincmap",
            "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
            "/CMapName /F02-Unicode def", "/CMapType 2 def",
            f"1 begincodespacerange <{'0'*width}> <{'F'*width}> endcodespacerange"]
    items = sorted(mapping.items())
    for index in range(0, len(items), 100):
        batch = items[index:index+100]
        rows.append(f"{len(batch)} beginbfchar")
        rows.extend(f"<{code:0{width}X}> <{char.encode('utf-16-be').hex().upper()}>" for code, char in batch)
        rows.append("endbfchar")
    rows.extend(("endcmap", "CMapName currentdict /CMap defineresource pop", "end", "end"))
    return "\n".join(rows).encode("ascii")


def _pdf_font(pdf, key, chars):
    name = BASE_FONT[key]
    cmap = pdf.stream(_cmap(chars, 4 if key == "F6" else 2))
    if key == "F6":
        cid = pdf.add("<< /Type /Font /Subtype /CIDFontType0 /BaseFont /STSong-Light "
                      "/CIDSystemInfo << /Registry (Adobe) /Ordering (GB1) /Supplement 4 >> /DW 1000 >>")
        return pdf.add(f"<< /Type /Font /Subtype /Type0 /BaseFont /STSong-Light /Encoding /UniGB-UTF16-H "
                       f"/DescendantFonts [{cid} 0 R] /ToUnicode {cmap} 0 R >>")
    encoding = "" if key == "F5" else "/Encoding /WinAnsiEncoding"
    return pdf.add(f"<< /Type /Font /Subtype /Type1 /BaseFont /{name} {encoding} /ToUnicode {cmap} 0 R >>")


def _svg_length(raw, relative):
    match = re.fullmatch(r"\s*("+_TOKEN_FLOAT+r")\s*(px|pt|in|pc|mm|cm|%)?\s*", raw)
    if not match:
        raise ValueError("Unsupported SVG length: "+raw)
    return float(match[1])*{"pt":4/3, "in":96, "pc":16, "mm":96/25.4, "cm":96/2.54,
                             "%":relative/100}.get(match[2], 1)


def _prepare_tree(root):
    """Resolve common styles in a private render tree. Keep the source bytes intact."""
    limits = set()
    rules = []
    for element in root.iter():
        if _tag(element) == "style":
            css = re.sub(r"/\*.*?\*/","",element.text or "",flags=re.S)
            for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}",css):
                for selector in selectors.split(","):
                    selector = selector.strip()
                    if not re.fullmatch(r"[.#]?[\w-]+",selector):
                        limits.add("complex CSS selectors")
                    else:
                        priority = 2 if selector.startswith("#") else int(selector.startswith("."))
                        rules.append((priority,selector,body))
    rules.sort(key=lambda rule:rule[0])
    _,_,w,h = _numeric_list(root.get("viewBox"))
    if w<=0 or h<=0:
        raise ValueError("Invalid SVG viewport")
    for element in root.iter():
        kind = _tag(element)
        if kind in ("title","metadata","desc","style","defs","marker","svg","g"):
            pass
        elif kind not in ("rect","ellipse","circle","line","polygon","polyline","path","text"):
            limits.add(kind)
        if any(k in element.attrib for k in ("opacity","fill-opacity","stroke-opacity","clip-path","mask","filter")):
            limits.add("opacity, clipping or effects")
        selectors = {kind,"#"+element.get("id",""),*("."+c for c in element.get("class","").split())}
        parts = [body for _,selector,body in rules if selector in selectors]
        if parts:
            element.set("style",";".join(parts+[element.get("style","")]))
        if kind in ("rect","ellipse","circle","line","text"):
            for key in ("width","height","x","y","x1","x2","y1","y2","cx","cy","rx","ry","r"):
                if key in element.attrib:
                    try:
                        element.set(key,n(_svg_length(element.get(key),h if "y" in key or key=="height" else w)))
                    except ValueError:
                        limits.add("relative or compound lengths")
                        element.set(key,"0")
        if kind in ("svg","g","marker","text","rect","ellipse","circle","line","polygon","polyline","path"):
            for key,value in re.findall(r"([\w-]+)\s*:\s*([^;]+)",element.get("style","")):
                if key in _STYLE_KEYS:
                    element.set(key,value.strip())
                elif key not in ("font-family","letter-spacing"):
                    limits.add("CSS "+key)
            element.attrib.pop("style",None)
            for key in ("fill","stroke"):
                color = element.get(key,"")
                if color.startswith("url("):
                    limits.add("paint servers")
                    element.set(key,"#888888")
                elif color=="transparent":
                    element.set(key,"none")
            for key in ("font-size","stroke-width"):
                if key in element.attrib:
                    try:
                        element.set(key,n(_svg_length(element.get(key),16)))
                    except ValueError:
                        limits.add("relative styles")
                        element.attrib.pop(key)
    if limits:
        root.set("data-render-limit",", ".join(sorted(limits)))
    return root


def _arc(start, values, relative):
    """Convert SVG endpoint arcs to cubic segments no larger than a quarter turn."""
    rx, ry, rotation, large, sweep, x, y = values
    a, b = start
    x, y = x + relative*a, y + relative*b
    rx, ry = abs(rx), abs(ry)
    if not rx or not ry or start == (x,y):
        return (x,y), [_pdf_point((x,y),"l")]
    angle = math.radians(rotation)
    c, s = math.cos(angle), math.sin(angle)
    u, v = (c*(a-x)+s*(b-y))/2, (c*(b-y)-s*(a-x))/2
    scale = max(1,math.hypot(u/rx,v/ry))
    rx, ry = rx*scale, ry*scale
    t = math.sqrt(max(0,1/((u/rx)**2+(v/ry)**2)-1)) * (-1 if large==sweep else 1)
    cx, cy = t*rx*v/ry, -t*ry*u/rx
    theta = math.atan2((v-cy)/ry,(u-cx)/rx)
    delta = math.atan2((-v-cy)/ry,(-u-cx)/rx)-theta
    if sweep and delta<0:
        delta += math.tau
    elif not sweep and delta>0:
        delta -= math.tau
    count = max(1,math.ceil(abs(delta)*2/math.pi))
    step = delta/count
    k = 4/3*math.tan(step/4)

    def point(angle, offset=0):
        dx = cx+rx*(math.cos(angle)-offset*math.sin(angle))
        dy = cy+ry*(math.sin(angle)+offset*math.cos(angle))
        return (a+x)/2+c*dx-s*dy, (b+y)/2+s*dx+c*dy

    commands = []
    for _ in range(count):
        commands.append(_pdf_point(point(theta,k)+point(theta+step,-k)+point(theta+step),"c"))
        theta += step
    return (x,y), commands


def _xml_svg(data):
    raw = data.encode("utf-8") if isinstance(data, str) else data
    root = svg_xml(raw)
    if "viewBox" not in root.attrib:
        def length(key, default):
            raw = root.get(key, str(default))
            return _svg_length(raw,default)
        root.set("viewBox", f"0 0 {length('width',300)} {length('height',150)}")
    for element in root.iter():
        if _tag(element) in ("script", "foreignObject") or any(
                k.lower().startswith("on") or (k.endswith("href") and not v.startswith("#"))
                for k, v in element.attrib.items()):
            raise ValueError("Active or external SVG content")
    if _tag(root) != "svg":
        raise ValueError("PDF export requires an SVG document")
    return _prepare_tree(root)


def _display_text(item):
    return " ".join("".join(item.itertext()).split())


def pdf_font_report(svg):
    fonts = set()
    missing = set()
    root = _xml_svg(svg)
    for element in root.iter():
        if _tag(element) != "text":
            continue
        for char in _display_text(element):
            key, _, _, lost = _font_run(char, element.get("font-weight") == "bold")
            fonts.add(key)
            if lost:
                missing.add(char)
    uncertainty = []
    limits = root.get("data-render-limit")
    if limits:
        uncertainty.append("SVG export needs visual review for omitted or approximated features: "+limits)
    if missing:
        uncertainty.append("PDF substituted a visible question mark for unsupported display glyphs: "
                           + ", ".join(f"U+{ord(char):04X}" for char in sorted(missing)))
    if any(unicodedata.combining(c) or unicodedata.bidirectional(c) in ("AL", "R")
           or 0x900 <= ord(c) < 0xe00 for e in root.iter() if _tag(e) == "text" for c in _display_text(e)):
        uncertainty.append("Complex text shaping or direction requires visual review.")
    return {"fonts": [{"family": BASE_FONT[key], "embedded": False} for key in sorted(fonts)],
            "gene_italics": "vector text shear",
            "glyphs_with_visual_substitutions": sorted(missing), "uncertainty": uncertainty}


def _pdf_point(coords, operator):
    return " ".join(n(value) for value in coords) + " " + operator


def _pdf_color(value, operator):
    names = {"white": PAPER, "black": "#000000", "grey": "#808080", "gray": "#808080"}
    names.update(red="#ff0000", green="#008000", blue="#0000ff", orange="#ffa500",
                 purple="#800080", navy="#000080", teal="#008080", yellow="#ffff00")
    value = names.get(value.lower(), value)
    if value.startswith("rgb("):
        value = "#" + "".join(f"{int(v):02x}" for v in _numeric_list(value))
    if re.fullmatch(r"#[0-9a-fA-F]{3}", value):
        value = "#" + "".join(char * 2 for char in value[1:])
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise ValueError(f"Unsupported SVG color in vector export: {value}")
    return _pdf_point([int(value[index:index+2], 16) / 255 for index in (1, 3, 5)], operator)


def _rounded(x, y, w, h, rx, ry):
    if not rx or not ry:
        return [_pdf_point((x, y, w, h), "re")]
    rx, ry = min(rx, w/2), min(ry, h/2)
    a, b = rx * 0.44771525, ry * 0.44771525
    right, bottom = x+w, y+h
    return [_pdf_point((x+rx, y), "m"), _pdf_point((right-rx, y), "l"),
            _pdf_point((right-a, y, right, y+b, right, y+ry), "c"),
            _pdf_point((right, bottom-ry), "l"),
            _pdf_point((right, bottom-b, right-a, bottom, right-rx, bottom), "c"),
            _pdf_point((x+rx, bottom), "l"), _pdf_point((x+a, bottom, x, bottom-b, x, bottom-ry), "c"),
            _pdf_point((x, y+ry), "l"), _pdf_point((x, y+b, x+a, y, x+rx, y), "c"), "h"]


_TOKEN_FLOAT = r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[Ee][-+]?\d+)?"
_STYLE_KEYS = ("fill", "stroke", "stroke-width", "stroke-dasharray", "stroke-linecap",
               "stroke-linejoin", "font-size", "font-weight", "font-style", "text-anchor", "display",
               "visibility", "color", "marker", "marker-start", "marker-mid", "marker-end")


def _numeric_list(value):
    return [float(token) for token in re.findall(_TOKEN_FLOAT, value)]


def _path_data(data):
    tokens = re.findall(_TOKEN_FLOAT + r"|[A-Za-z]", data)
    expected = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "Q": 4, "S":4, "T":2, "A":7}
    control = previous = None
    index, command, here, start = 0, None, (0, 0), (0, 0)
    output = []
    while index < len(tokens):
        if tokens[index].isalpha():
            command = tokens[index]
            index += 1
        kind = command.upper() if command else None
        if kind == "Z":
            output.append("h")
            here, command, previous = start, None, None
            continue
        count = expected.get(kind)
        if not count or index + count > len(tokens):
            raise ValueError(f"Unsupported SVG path operator {command!r} in vector export")
        delta = list(map(float, tokens[index:index+count]))
        index += count
        relative = command.islower()
        if kind == "A":
            here, segments = _arc(here,delta,relative)
            output.extend(segments)
            previous = None
            continue
        if kind == "H":
            coords = (delta[0] + relative * here[0], here[1])
        elif kind == "V":
            coords = (here[0], delta[0] + relative * here[1])
        else:
            coords = tuple(value + relative * here[i % 2] for i, value in enumerate(delta))
        if kind in ("S","T"):
            kind = "C" if kind=="S" else "Q"
            reflected = tuple(2*a-b for a,b in zip(here,control)) if kind==previous else here
            coords = reflected+coords
        previous, control = kind, coords[-4:-2]
        if kind == "Q":
            cx, cy, x, y = coords
            a, b = here
            coords = ((a+2*cx)/3, (b+2*cy)/3, (x+2*cx)/3, (y+2*cy)/3, x, y)
        here = coords[-2:]
        output.append(_pdf_point(coords, "m" if kind == "M" else "c" if kind in ("C", "Q") else "l"))
        if kind == "M":
            start = here
            command = "l" if relative else "L"
    return output


def _pdf_geometry(item, kind):
    if kind == "rect":
        x, y, w, h, rx, ry = _attrs(item, "x", "y", "width", "height", "rx", "ry")
        return _rounded(x, y, w, h, rx or ry, ry or rx)
    if kind == "line":
        a, b, c, d = _attrs(item, "x1", "y1", "x2", "y2")
        return [_pdf_point((a, b), "m"), _pdf_point((c, d), "l")]
    if kind in ("circle", "ellipse"):
        cx, cy = _attrs(item, "cx", "cy")
        rx, ry = (_attrs(item, "r") * 2) if kind == "circle" else _attrs(item, "rx", "ry")
        return _rounded(cx-rx, cy-ry, 2*rx, 2*ry, rx, ry)
    if kind in ("polyline", "polygon"):
        values = _numeric_list(item.get("points", ""))
        if len(values) < 4 or len(values) % 2:
            raise ValueError("Invalid SVG points in vector export")
        result = [_pdf_point(values[:2], "m")]
        result.extend(_pdf_point(values[index:index+2], "l") for index in range(2, len(values), 2))
        if kind == "polygon":
            result.append("h")
        return result
    if kind == "path":
        return _path_data(item.get("d", ""))
    raise ValueError(f"Unsupported SVG shape in vector export: {kind}")


def _pdf_text(item, style, mappings):
    content = _display_text(item)
    if not content or style["fill"] == "none":
        return []
    x, y = _attrs(item, "x", "y")
    size = float(style.get("font-size", "15"))
    italic = style.get("font-style") in ("italic", "oblique")
    bold = style.get("font-weight") in ("bold", "600", "700", "800", "900")
    runs = []
    for char in content:
        key, code, width, missing = _font_run(char, bold)
        mappings.setdefault(key, {})[code] = "?" if missing else char
        if not runs or runs[-1][0] != key:
            runs.append((key, [], 0))
        _, codes, previous_width = runs[-1]
        codes.append(f"{code:0{4 if key == 'F6' else 2}X}")
        runs[-1] = (key, codes, previous_width + width)
    width = sum(run[2] for run in runs) * size / 1000
    factor = {"middle": .5, "end": 1}.get(style.get("text-anchor"), 0)
    x -= width * factor
    result = ["q", _pdf_color(style["fill"], "rg"),
              "/Span << /ActualText <FEFF" + content.encode("utf-16-be").hex().upper() + "> >> BDC",
              "BT"]
    for font, codes, run_width in runs:
        tilt = .21 if italic else 0
        result.extend((f"/{font} {n(size)} Tf", _pdf_point((1, 0, tilt, -1, x, y), "Tm"),
                       f"<{''.join(codes)}> Tj"))
        x += run_width * size / 1000
    return result + ["ET", "EMC", "Q"]


def _transform_commands(attribute):
    result = []
    remainder = attribute.strip()
    while remainder:
        matched = re.match(r"(translate|scale|matrix|rotate)\s*\(([^()]*)\)\s*", remainder)
        if not matched:
            raise ValueError(f"Unsupported SVG transform in vector export: {attribute}")
        kind, value = matched.groups()
        coords = _numeric_list(value)
        if kind == "translate" and len(coords) in (1, 2):
            result.extend((1, 0, 0, 1, coords[0], coords[1] if len(coords) == 2 else 0))
        elif kind == "scale" and len(coords) in (1, 2):
            result.extend((coords[0], 0, 0, coords[-1], 0, 0))
        elif kind == "rotate" and len(coords) in (1, 3):
            a = math.radians(coords[0])
            c, d = math.cos(a), math.sin(a)
            u, v = coords[1:] or (0, 0)
            result.extend((c, d, -d, c, u-u*c+v*d, v-u*d-v*c))
        elif kind == "matrix" and len(coords) == 6:
            result.extend(coords)
        else:
            raise ValueError(f"Incomplete SVG transform in vector export: {attribute}")
        remainder = remainder[matched.end():].lstrip(", ")
    return [_pdf_point(result[i:i+6], "cm") for i in range(0, len(result), 6)]


def _markers(geometry, style, markers, mappings):
    vertices = []
    for command in geometry:
        *parts, op = command.split()
        if op in ("m", "l", "c"):
            points = list(zip(*[iter(map(float, parts))]*2))
            if vertices and op != "m":
                vertices[-1][2] = next((p for p in points if p != vertices[-1][0]), points[-1])
            vertices.append([points[-1], points[-2] if op == "c" else vertices[-1][0] if vertices else None, None])
        elif op == "h" and vertices:
            vertices[-1][2] = vertices[0][0]
            vertices.append([vertices[0][0], vertices[-1][0], None])
    for i, ((x, y), before, after) in enumerate(vertices):
        side = "start" if i == 0 else "end" if i == len(vertices)-1 else "mid"
        ref = style.get("marker-"+side, style.get("marker", "none"))
        if ref == "none":
            continue
        match = re.fullmatch(r"""url\(\s*['"]?#([^'") ]+)['"]?\s*\)""", ref)
        marker = markers.get(match[1]) if match else None
        if marker is None:
            raise ValueError("Unknown marker "+ref)
        orient = marker.get("orient", "0")
        if orient.startswith("auto"):
            angles = []
            if before and i:
                angles.append(math.atan2(y-before[1], x-before[0]))
            if after:
                angles.append(math.atan2(after[1]-y, after[0]-x))
            angle = math.atan2(sum(map(math.sin, angles)), sum(map(math.cos, angles)))
            if not i and orient == "auto-start-reverse":
                angle += math.pi
        else:
            angle = math.radians(float(orient.removesuffix("deg")))
        scale = 1 if marker.get("markerUnits") == "userSpaceOnUse" else float(style.get("stroke-width", 1))
        view = _numeric_list(marker.get("viewBox", ""))
        if view:
            scale *= min(float(marker.get("markerWidth", 3))/view[2], float(marker.get("markerHeight", 3))/view[3])
        u, v = _attrs(marker, "refX", "refY")
        c, d = scale*math.cos(angle), scale*math.sin(angle)
        yield "q"
        yield _pdf_point((c,d,-d,c,x-u*c+v*d,y-u*d-v*c), "cm")
        group = ET.Element("g", marker.attrib)
        group.extend(marker)
        yield from _export_element(group, {"fill":"black", "stroke":"none"}, mappings, {})
        yield "Q"


def _export_element(item, inherited, mappings, markers=None):
    if markers is None:
        markers = {e.get("id"):e for e in item.iter() if _tag(e) == "marker"}
    kind = _tag(item)
    if kind not in ("svg","g","text","line","path","circle","ellipse","rect","polygon","polyline"):
        return []
    style = {**inherited, **{key: item.get(key) for key in _STYLE_KEYS if key in item.attrib}}
    for directive in item.get("style", "").split(";"):
        key, _, value = directive.partition(":")
        if key.strip() in _STYLE_KEYS:
            style[key.strip()] = value.strip()
    for key in ("stroke-width", "font-size"):
        if key in style:
            style[key] = style[key].removesuffix("px")
    for key in ("fill","stroke"):
        if style[key] == "currentColor":
            style[key] = style.get("color","black")
    if style.get("display") == "none" or style.get("visibility")=="hidden":
        return []
    transform = _transform_commands(item.get("transform", ""))
    result = ["q", *transform] if transform else []
    if kind in ("g", "svg"):
        for child in item:
            result.extend(_export_element(child, style, mappings, markers))
    elif kind == "text":
        result.extend(_pdf_text(item, style, mappings))
    else:
        fill, stroke = style["fill"] != "none", style["stroke"] != "none"
        if fill or stroke:
            result.append("q")
            if fill:
                result.append(_pdf_color(style["fill"], "rg"))
            if stroke:
                cap = {"round": 1, "square": 2}.get(style.get("stroke-linecap"), 0)
                join = {"round": 1, "bevel": 2}.get(style.get("stroke-linejoin"), 0)
                dash = " ".join(n(item) for item in _numeric_list(style.get("stroke-dasharray", "")))
                result.extend((_pdf_color(style["stroke"], "RG"), f"{n(float(style.get('stroke-width',1)))} w",
                               f"[{dash}] 0 d", f"{cap} J", f"{join} j"))
            geometry = _pdf_geometry(item, kind)
            result.extend(geometry)
            result.extend(("B" if fill and stroke else "f" if fill else "S", "Q"))
            if markers and kind in ("path","line","polyline","polygon"):
                result.extend(_markers(geometry, style, markers, mappings))
    if transform:
        result.append("Q")
    return result


def export_pdf(spec, svg=None):
    """Export the actual SVG primitives, including preserved source fragments, as vector marks."""
    root = _xml_svg(render_svg(spec) if svg is None else svg)
    viewport = _numeric_list(root.get("viewBox", ""))
    if len(viewport) != 4 or min(viewport[2:]) <= 0:
        raise ValueError("A positive SVG viewBox is required for vector export")
    x, y, w, h = viewport
    if max(w, h) > 19200:
        raise ValueError("SVG exceeds the supported PDF page bounds")
    pdf = _PDF()
    mappings = {}
    transform = _pdf_point((.75, 0, 0, -.75, -.75*x, .75*(y+h)), "cm")
    commands = ["q", transform, *_export_element(root, {"fill": "#000000", "stroke": "none"}, mappings), "Q"]
    resources = " ".join(f"/{name} {_pdf_font(pdf, name, values)} 0 R" for name, values in sorted(mappings.items()))
    stream = pdf.stream("\n".join(commands).encode("ascii"))
    pages = len(pdf.objects) + 1
    page = pages + 1
    pdf.add(f"<< /Type /Pages /Kids [{page} 0 R] /Count 1 >>")
    pdf.add(f"<< /Type /Page /Parent {pages} 0 R /MediaBox [0 0 {n(w*.75)} {n(h*.75)}] "
            f"/Resources << /Font << {resources} >> >> /Contents {stream} 0 R >>")
    return pdf.finish(pdf.add(f"<< /Type /Catalog /Pages {pages} 0 R >>"))


_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def png_dimensions(path):
    """Validate PNG chunk structure and checksums and return its dimensions."""
    with Path(path).open("rb") as stream:
        if stream.read(8) != _PNG_SIGNATURE:
            raise ValueError("Invalid PNG signature")
        size, has_pixels = None, False
        while True:
            header = stream.read(8)
            if len(header) != 8:
                raise ValueError("Truncated PNG chunk")
            length, kind = struct.unpack(">I4s", header)
            if size is None:
                if kind != b"IHDR" or length != 13:
                    raise ValueError("Invalid PNG header")
                values = stream.read(13)
                if len(values) != 13:
                    raise ValueError("Truncated PNG header")
                size = struct.unpack_from(">II", values)
                if not min(size):
                    raise ValueError("Empty PNG")
                checksum = zlib.crc32(values, zlib.crc32(kind))
            else:
                checksum = zlib.crc32(kind)
                remaining = length
                while remaining:
                    block = stream.read(min(remaining, 65536))
                    if not block:
                        raise ValueError("Truncated PNG chunk payload")
                    remaining -= len(block)
                    checksum = zlib.crc32(block, checksum)
            if stream.read(4) != struct.pack(">I", checksum):
                raise ValueError("PNG chunk checksum mismatch")
            has_pixels |= kind == b"IDAT" and length > 0
            if kind == b"IEND":
                if not has_pixels or length or stream.read(1):
                    raise ValueError("Invalid PNG end or missing pixels")
                return list(size)


def _call(command, args):
    try:
        completed = subprocess.run([command, *map(str, args)], capture_output=True,
                                   timeout=30, check=False, env={**os.environ, "LC_ALL": "C"})
        return completed.returncode, completed.stdout, completed.stderr.decode("utf-8", "replace").strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, b"", str(exc)


def _preview_text(tool, svg_root, pdf_path, width, height):
    rc, body, error = _call(tool, ["-enc", "UTF-8", "-bbox-layout", pdf_path, "-"])
    bad_char = "\ufffd" in body.decode("utf-8", "replace")
    matches, outside, words, expected = False, [], [], None
    bound = .35
    try:
        page = ET.fromstring(body)
        words = [item for item in page.iter() if _tag(item) == "word"]
        content = Counter(char for item in words for char in (item.text or "") if not char.isspace())
        expected = Counter(char for item in svg_root.iter() if _tag(item) == "text"
                           for char in _display_text(item) if not char.isspace())
        matches = content == expected
        bad_char |= any(0xe000 <= ord(char) <= 0xf8ff for char in content)
        for item in words:
            x0, y0, x1, y1 = (float(item.get(key)) for key in ("xMin", "yMin", "xMax", "yMax"))
            if x0 < -bound or y0 < -bound or x1 > width+bound or y1 > height+bound:
                outside.append({"text": item.text or "", "bounds_pt": [x0, y0, x1, y1]})
    except (ET.ParseError, TypeError, ValueError):
        matches = False
    passed = rc == 0 and (bool(words) or not expected) and matches and not outside and not bad_char
    return {"status": "passed" if passed else "failed", "words": len(words),
            "matches_source_characters": matches, "outside_page_bounds": outside,
            "replacement_or_private_use_glyph": bad_char}, error


def preview_png(pdf_path, svg_path, png_path, dpi=120):
    """Check real exports and rasterize the PDF or SVG with an available renderer."""
    pdf_path, svg_path, png_path = map(Path, (pdf_path, svg_path, png_path))
    tools = {name: shutil.which(name) for name in ("pdftoppm", "pdfinfo", "pdftotext", "rsvg-convert")}
    checks, uncertainty = {}, []
    report = {"status": "passed", "renderer": None, "dimensions_px": None, "dpi": dpi,
              "tool_availability": {name: {"status": "available" if path else "unavailable"} for name, path in tools.items()},
              "checks": checks, "uncertainty": uncertainty}
    svg = svg_path.read_bytes()
    font_details = pdf_font_report(svg)
    report["font_report"] = font_details
    uncertainty.extend(font_details["uncertainty"])
    svg_root = _xml_svg(svg)
    view = _numeric_list(svg_root.attrib["viewBox"])
    report["page_dimensions_pt"] = [view[2]*.75, view[3]*.75]
    expected_pixels = [math.ceil(extent * dpi / 96) for extent in view[2:]]
    if tools["pdfinfo"]:
        rc, body, error = _call(tools["pdfinfo"], [pdf_path])
        matched = re.search(rb"Page size:\s+([0-9.]+) x ([0-9.]+) pts", body)
        dimensions = [float(part) for part in matched.groups()] if matched else None
        pages = re.search(rb"(?m)^Pages:\s+1\s*$", body)
        passed = bool(rc == 0 and pages and dimensions and all(
            abs(a-b) < .2 for a, b in zip(dimensions, report["page_dimensions_pt"])))
        checks["pdfinfo"] = {"status": "passed" if passed else "failed", "page_dimensions_pt": dimensions}
        if not passed:
            uncertainty.append(f"pdfinfo could not confirm one page and its requested dimensions. {error}".rstrip())
    else:
        checks["pdfinfo"] = {"status": "unavailable"}
    if tools["pdftotext"]:
        checks["pdftotext"], error = _preview_text(tools["pdftotext"], svg_root, pdf_path,
                                                 *report["page_dimensions_pt"])
        if checks["pdftotext"]["status"] == "failed":
            uncertainty.append(f"pdftotext found an export glyph, text extraction or page bounds discrepancy. {error}".rstrip())
    else:
        checks["pdftotext"] = {"status": "unavailable"}
    if max(expected_pixels) > 10000 or math.prod(expected_pixels) > 48_000_000:
        checks["png"] = {"status": "skipped", "reason": "Requested raster exceeds the preview pixel budget."}
        uncertainty.append("PNG preview omitted because its requested dimensions exceed the preview pixel budget.")
        report["status"] = "partial"
        return report
    with tempfile.TemporaryDirectory(prefix="f02-render-", dir=png_path.parent) as directory:
        base = Path(directory) / "preview"
        png = base.with_suffix(".png")
        attempts = {"pdftoppm": ["-png", "-singlefile", "-r", dpi, pdf_path, base],
                    "rsvg-convert": ["--zoom", dpi / 96, "-o", png, svg_path]}
        for renderer, args in attempts.items():
            if not tools[renderer]:
                continue
            if png.exists():
                png.unlink()
            rc, _, error = _call(tools[renderer], args)
            if rc == 0:
                try:
                    dimensions = png_dimensions(png)
                    if any(abs(a-b) > 1 for a, b in zip(dimensions, expected_pixels)):
                        raise ValueError(f"PNG dimensions {dimensions} did not match {expected_pixels}")
                    png.replace(png_path)
                    report["renderer"], report["dimensions_px"] = renderer, dimensions
                    break
                except (OSError, ValueError) as exc:
                    error = str(exc)
            checks[renderer] = {"status":"failed", "message":error}
        if not report["renderer"]:
            missing = stdlib_svg_png(svg_path, png, dpi)
            dimensions = png_dimensions(png)
            if dimensions != expected_pixels:
                raise ValueError("Internal PNG dimensions mismatch")
            png.replace(png_path)
            report.update(renderer="stdlib_svg_png", dimensions_px=dimensions)
            if missing:
                uncertainty.append("PNG substituted missing glyphs: " + " ".join(missing))
    if report["renderer"]:
        checks["png"] = {"status": "passed", "dimensions_px": report["dimensions_px"],
                         "renderer": report["renderer"]}
    else:
        if png_path.exists():
            png_path.unlink()
        checks["png"] = {"status": "unavailable"}
        uncertainty.append("No optional preview renderer produced a real PNG. The vector PDF and editable sources remain.")
    if uncertainty:
        report["status"] = "partial"
    return report
