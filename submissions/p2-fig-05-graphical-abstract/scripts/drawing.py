"""Editable single-page figure and native draw.io cells from one measured scene."""

from decimal import Decimal
from itertools import combinations
import math
import unicodedata
import xml.etree.ElementTree as ET


PRESETS = {
    "elsevier_wide": (1328, 531),
    "widescreen_16_9": (1280, 720),
    "journal_square": (900, 900),
}
THEMES = ("okabe_ito", "okabe_ito_alt")
ROLES = ("problem", "method", "results", "takeaway")
ROLE_LABELS = ("Research problem", "Method route", "Core results", "Takeaway")
INK = "#142A3A"
MUTED = "#425767"
LINE = "#CCD7DD"
PAPER = "#F2F6F7"
WHITE = "#FFFFFF"
FONT = "Arial, Liberation Sans, DejaVu Sans, sans-serif"
OKABE_ITO = {"#000000", "#E69F00", "#56B4E9", "#009E73", "#F0E442",
             "#0072B2", "#D55E00", "#CC79A7"}
SERIES = {
    "okabe_ito": ("#0072B2", "#E69F00", "#009E73", "#CC79A7", "#D55E00", "#56B4E9"),
    "okabe_ito_alt": ("#000000", "#56B4E9", "#D55E00", "#F0E442", "#0072B2", "#CC79A7"),
}
ACCENTS = ("#0072B2", "#009E73", "#E69F00", "#CC79A7")
TINTS = ("#EAF4FA", "#E9F5F0", "#FAF3E3", "#F7EDF4")
PATTERNS = ("solid", "bands", "split", "dots", "inset", "paired")
# Arial/Helvetica advances for ASCII. Safety padding also covers normal bold variants.
_ASCII_WIDTHS = dict(zip(
    " !\"#$%&'()*+,-./0123456789:;<=>?@ABCDEFGHIJKLMNOPQRSTUVWXYZ[\\]^_`abcdefghijklmnopqrstuvwxyz{|}~",
    (278,278,355,556,556,889,667,191,333,333,389,584,278,333,278,278,
     556,556,556,556,556,556,556,556,556,556,278,278,584,584,584,556,1015,
     667,667,722,722,667,611,778,722,278,500,667,556,833,722,778,667,778,722,
     667,611,722,667,944,667,667,611,278,278,278,469,556,333,
     556,556,500,556,556,278,556,556,222,222,500,222,833,556,556,556,556,333,
     500,278,556,500,722,500,500,500,334,260,334,584),
))


def measure(text, size, bold=False):
    """Estimate SVG text advance in pixels with a conservative font-stack margin."""
    width = 0
    for char in text:
        if unicodedata.combining(char):
            continue
        width += _ASCII_WIDTHS.get(char, 1050 if unicodedata.east_asian_width(char) in "WF" else 830)
    return width * float(size) * (.00113 if bold else .001065)


def luminance(color):
    def linear(value):
        value /= 255
        return value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4

    red, green, blue = map(linear, bytes.fromhex(color[1:]))
    return .2126 * red + .7152 * green + .0722 * blue


def contrast(first, second):
    low, high = sorted((luminance(first), luminance(second)))
    return (high + .05) / (low + .05)


def check_palette(channels, background=WHITE):
    """Check color provenance and grayscale separation with redundant glyphs."""
    pairs = []
    for left, right in combinations(channels, 2):
        ratio = contrast(left["color"], right["color"])
        redundant = left["pattern"] != right["pattern"]
        pairs.append({"datum_ids": [left["datum_id"], right["datum_id"]],
                      "luminance_contrast": round(ratio, 3), "redundant_pattern": redundant,
                      "passed": ratio >= 1.5 or redundant})
    kept = all(channel["color"] in OKABE_ITO and contrast(channel["outline"], background) >= 3
               for channel in channels)
    text = min(contrast(INK, background), contrast(MUTED, background))
    return {"okabe_ito_colors": kept, "minimum_text_contrast": round(text, 3), "gray_pairs": pairs,
            "passed": kept and text >= 4.5 and all(pair["passed"] for pair in pairs)}


def _wrap(text, size, width, bold=False):
    lines = []
    current = ""
    for word in text.split():
        candidate = (current + " " + word).strip()
        if measure(candidate, size, bold) <= width:
            current = candidate
            continue
        if current:
            lines.append(current)
        if measure(word, size, bold) <= width:
            current = word
            continue
        # Break unspaced East Asian text at character boundaries.
        current = ""
        if not any(unicodedata.east_asian_width(char) in "WF" for char in word):
            return None
        for char in word:
            if current and measure(current + char, size, bold) > width:
                lines.append(current)
                current = ""
            current += char
    if current:
        lines.append(current)
    return lines


def _fit(text, size, minimum, width, limit, bold=False):
    for chosen in range(size, minimum - 1, -1):
        lines = _wrap(text, chosen, width, bold)
        if lines and len(lines) <= limit:
            return chosen, lines
    return minimum, None


def _number(value):
    if isinstance(value, (int, float)):
        return f"{value:.4f}".rstrip("0").rstrip(".") or "0"
    return str(value)


def _attr(attrs):
    return {key.replace("_", "-"): _number(value) for key, value in attrs.items()
            if value is not None}


def _xml(node):
    ET.indent(node, space="  ")
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(node, encoding="utf-8") + b"\n"


def _tag(role, evidence=(), element=None, status=None):
    return {"data_role": role, "data_element_id": element,
            "data_evidence_ids": " ".join(evidence or ()) or None, "data_status": status}


class Scene:
    def __init__(self, width, height, title):
        self.svg = ET.Element("svg", {"xmlns": "http://www.w3.org/2000/svg",
                                      "width": str(width), "height": str(height),
                                      "viewBox": f"0 0 {width} {height}", "role": "img",
                                      "aria-labelledby": "figure-accessible-title"})
        ET.SubElement(self.svg, "title", {"id": "figure-accessible-title"}).text = title
        self.mxfile = ET.Element("mxfile", {"host": "app.diagrams.net", "compressed": "false"})
        page = ET.SubElement(self.mxfile, "diagram", {"id": "graphical-abstract", "name": "Graphical abstract"})
        graph = ET.SubElement(page, "mxGraphModel", {
            "grid": "0", "page": "1", "pageScale": "1", "pageWidth": str(width), "pageHeight": str(height),
            "background": PAPER, "arrows": "1", "connect": "1",
        })
        self.mx = ET.SubElement(graph, "root")
        ET.SubElement(self.mx, "mxCell", {"id": "0"})
        ET.SubElement(self.mx, "mxCell", {"id": "1", "parent": "0"})
        self.layer = ET.SubElement(self.svg, "g", {"id": "layer-canvas", "data-layer": "canvas"})
        self.parent, self.dx, self.dy = "1", 0, 0

    def activate(self, layer, parent="1", origin=(0, 0)):
        self.layer, self.parent = layer, parent
        self.dx, self.dy = origin

    def panel(self, panel, bounds):
        xid = "panel-" + panel["panel_id"]
        x, y, w, h = bounds
        attrs = _attr(dict(id=xid, data_panel_id=panel["panel_id"], data_role=panel["role"],
                           data_panel_x=x, data_panel_y=y, data_panel_width=w, data_panel_height=h))
        layer = ET.SubElement(self.svg, "g", attrs)
        self.activate(layer)
        self._vertex(xid, x, y, w, h, "group;", panel["title"], attrs)
        self.activate(layer, xid, (x, y))

    def _vertex(self, xid, x, y, w, h, style, value="", attrs=None):
        metadata = {key: val for key, val in (attrs or {}).items() if key.startswith("data-")}
        cell = ET.SubElement(self.mx, "mxCell", {
            "id": xid, "parent": self.parent, "value": value, "style": style, "vertex": "1", **metadata,
        })
        ET.SubElement(cell, "mxGeometry", {
            "x": _number(x - self.dx), "y": _number(y - self.dy), "width": _number(w),
            "height": _number(h), "as": "geometry",
        })
        return cell

    def rect(self, xid, x, y, w, h, fill, stroke="none", radius=0, **meta):
        attrs = _attr(dict(id=xid, x=x, y=y, width=w, height=h, fill=fill, stroke=stroke,
                           rx=radius or None, stroke_width=1 if stroke != "none" else None, **meta))
        ET.SubElement(self.layer, "rect", attrs)
        shape = "rounded=1;arcSize=8;absoluteArcSize=1;" if radius else "rounded=0;"
        self._vertex(xid, x, y, w, h, f"{shape}fillColor={fill};strokeColor={stroke};", attrs=attrs)

    def circle(self, xid, x, y, r, fill, stroke="none", **meta):
        attrs = _attr(dict(id=xid, cx=x, cy=y, r=r, fill=fill, stroke=stroke, **meta))
        ET.SubElement(self.layer, "circle", attrs)
        self._vertex(xid, x-r, y-r, 2*r, 2*r,
                     f"ellipse;fillColor={fill};strokeColor={stroke};", attrs=attrs)

    def text(self, xid, text, x, y, size, *, bold=False, color=INK, anchor="start", **meta):
        if not text:
            return
        attrs = _attr(dict(id=xid, x=x, y=y, font_size=size, font_family=FONT, fill=color,
                           font_weight="bold" if bold else "normal", text_anchor=anchor, **meta))
        ET.SubElement(self.layer, "text", attrs).text = text
        width = measure(text, size, bold) + 2
        offset = {"start": 0, "middle": width / 2, "end": width}[anchor]
        align = {"start": "left", "middle": "center", "end": "right"}[anchor]
        style = (f"text;html=0;whiteSpace=nowrap;overflow=visible;align={align};verticalAlign=middle;"
                 f"spacing=0;fontFamily=Arial;fontSize={size};fontColor={color};fontStyle={int(bold)};")
        self._vertex(xid, x - offset, y - size*.93, width, size*1.18, style, text, attrs)

    def lines(self, xid, lines, x, y, size, *, bold=False, color=INK, anchor="start", leading=None, **meta):
        for index, line in enumerate(lines):
            part = xid if index == 0 else f"{xid}-line-{index+1}"
            self.text(part, line, x, y + index * (leading or 1.25*size), size,
                      bold=bold, color=color, anchor=anchor, **meta)

    def edge(self, xid, source, target, points, *, arrow=True, color=MUTED, ports=None, **meta):
        coords = " ".join(f"{_number(x)},{_number(y)}" for x, y in points)
        attrs = _attr(dict(id=xid, points=coords, fill="none", stroke=color, stroke_width=2,
                           stroke_linecap="round", stroke_linejoin="round", data_source=source,
                           data_target=target, **meta))
        ET.SubElement(self.layer, "polyline", attrs)
        if arrow:
            x, y = points[-1]
            px, py = points[-2]
            length = math.hypot(x-px, y-py)
            vx, vy = (x-px)/length, (y-py)/length
            tips = ((x, y), (x-8*vx+4*vy, y-8*vy-4*vx), (x-8*vx-4*vy, y-8*vy+4*vx))
            coords = " ".join(f"{_number(a)},{_number(b)}" for a, b in tips)
            ET.SubElement(self.layer, "polygon", {"id": xid + "-tip", "points": coords, "fill": color})
        style = (f"edgeStyle=none;rounded=0;strokeWidth=2;strokeColor={color};"
                 f"endArrow={'block' if arrow else 'none'};endFill=1;")
        if ports:
            exit_x, exit_y, entry_x, entry_y = map(_number, ports)
            style += (f"exitX={exit_x};exitY={exit_y};entryX={entry_x};entryY={entry_y};"
                      "exitPerimeter=0;entryPerimeter=0;")
        metadata = {key: val for key, val in attrs.items() if key.startswith("data-")}
        cell = ET.SubElement(self.mx, "mxCell", {"id": xid, "parent": self.parent, "edge": "1",
                                                "source": source, "target": target, "style": style, **metadata})
        geometry = ET.SubElement(cell, "mxGeometry", {"relative": "1", "as": "geometry"})
        if len(points) > 2:
            via = ET.SubElement(geometry, "Array", {"as": "points"})
            for x, y in points[1:-1]:
                ET.SubElement(via, "mxPoint", {"x": _number(x-self.dx), "y": _number(y-self.dy)})


def _frame(scene, panel, bounds, index):
    x, y, w, h = bounds
    panel_id = panel["panel_id"]
    accent = ACCENTS[index]
    if panel.get("theme") == "okabe_ito_alt":
        accent = SERIES["okabe_ito_alt"][index]
    scene.panel(panel, bounds)
    scene.rect(panel_id + "-paper", x, y, w, h, WHITE, LINE, 14, data_role="panel-background")
    scene.rect(panel_id + "-accent", x+16, y+16, 25, 4, accent, data_role="panel-accent")
    role_label = ROLE_LABELS[index]
    eyebrow = f"{index+1:02d}"
    if panel["title"].strip().casefold() != role_label.casefold():
        eyebrow += "   " + role_label.upper()
    scene.text(panel_id + "-role", eyebrow,
               x+16, y+42, 13, color=MUTED, bold=True, data_role="panel-role")
    size, lines = _fit(panel["title"], 24, 18, w-34, 2, True)
    if not lines:
        raise ValueError(f'{panel_id}: shorten panel title to at most two readable lines')
    scene.lines(panel_id + "-title", lines, x+16, y+73, size, bold=True,
                **_tag("panel-title", panel.get("title_evidence_ids"), panel_id))
    divider = y+88 + (len(lines)-1) * 1.25*size
    scene.rect(panel_id + "-divider", x+16, divider, w-32, 1, LINE, data_role="separator")
    return divider+15, accent


def _phrases(scene, panel, left, top, width, bottom, accent, tint):
    overflow, visible = [], []
    panel_id = panel["panel_id"]
    for index, item in enumerate(panel.get("items", [])):
        featured = index == 0 and panel_id in {"p1", "p4"}
        size, lines = _fit(item["text"], 22 if featured else 18, 17 if featured else 14,
                           width - 28, 4 if featured else 3, featured)
        line_height = 1.3*size
        height = (len(lines) * line_height if lines else 0) + (28 if featured else 14)
        if not lines or top + height > bottom:
            overflow.append(item["item_id"])
            continue
        xid = f'{panel_id}-item:{item["item_id"]}:label'
        visible.append(item["item_id"])
        if featured:
            scene.rect(xid + "-background", left, top, width, height, tint, radius=8)
            scene.rect(xid + "-signal", left, top+7, 3, height-14, accent)
        else:
            scene.circle(xid + "-bullet", left+5, top+12, 2.5, accent)
        scene.lines(xid, lines, left+14, top+(10 if featured else 2)+size, size,
                    bold=featured, leading=line_height,
                    **_tag("core-phrase", item.get("evidence_ids"), item["item_id"], item.get("status")))
        top += height + (14 if featured else 7)
    if not visible and panel.get("items"):
        scene.text(panel_id + "-caption-pointer", "See caption for evidence", left, top+16, 15,
                   color=MUTED, **_tag("caption-pointer", status="unverified_or_missing"))
    return visible, overflow


def _method(scene, panel, x, y, w, bottom, accent):
    entities, edges = panel.get("entities", []), panel.get("edges", [])
    if not entities:
        return _phrases(scene, panel, x, y, w, bottom, accent, TINTS[1])
    if len(entities) > 6 or len(edges) > 8:
        raise ValueError("p2: select up to six entities and eight relations for the figure")
    positions = {entity["entity_id"]: index for index, entity in enumerate(entities)}
    partners = {(edge["source"], edge["target"]) for edge in edges}
    sequential = len(partners) == len(edges) and all(
        positions[target] == positions[source] + 1 for source, target in partners
    )
    n = len(entities)
    reserve = 64 if panel.get("items") and n <= 4 else 0
    available = bottom-y-reserve
    step = min(81 if n <= 3 else 69, available/n)
    label_gap = 16 if sequential and any(edge.get("label") for edge in edges) else 9
    box_h = min(52, step-label_gap)
    if box_h < 29:
        raise ValueError("p2: not enough vertical space for method entities")
    box_w = w - (0 if sequential else min(110, 33+6*len(edges)))
    boxes = {}
    for index, item in enumerate(entities):
        key = item["entity_id"]
        xid = f"p2-entity:{key}:node"
        top = y+index*step
        for size in range(17, 13, -1):
            lines = _wrap(item["label"], size, box_w-25, True)
            if lines and len(lines) <= 2 and len(lines)*1.1*size <= box_h:
                break
        else:
            raise ValueError(f"p2: shorten the label for entity {key}")
        scene.rect(xid, x, top, box_w, box_h, TINTS[1], "#9BBDB0", 7,
                   **_tag("entity-node", item.get("evidence_ids"), key, item.get("status")))
        baseline = top + box_h/2 + size*.33 - (len(lines)-1)*.56*size
        scene.lines(xid + "-label", lines, x+12, baseline, size, bold=True, leading=size*1.12,
                    **_tag("entity-label", item.get("evidence_ids"), key, item.get("status")))
        boxes[key] = (xid, x, top, box_w, box_h)
    for index, edge in enumerate(edges):
        source, ax, ay, aw, ah = boxes[edge["source"]]
        target, bx, by, bw, bh = boxes[edge["target"]]
        xid = f'p2-relation:{edge["edge_id"]}:edge'
        label = edge.get("label", "")
        down = sequential and positions[edge["target"]] == positions[edge["source"]] + 1
        if down:
            stem = ax+aw*.28
            points = ((stem, ay+ah), (stem, by))
            ports = (.28, 1, .28, 0)
            label_x, label_y, label_width = stem+13, (ay+ah+by)/2+4, w-aw*.28-16
        else:
            rail = x+w-6-index*5
            separation = (index % 3 - 1)*5
            source_y, target_y = ay+ah/2+separation, by+bh/2-separation
            if source == target and abs(source_y - target_y) < 10:
                source_y, target_y = ay+ah*.29, by+bh*.71
            points = ((ax+aw, source_y), (rail, source_y), (rail, target_y), (bx+bw, target_y))
            ports = (1, (source_y-ay)/ah, 1, (target_y-by)/bh)
            label_x, label_y, label_width = x+box_w+5, (source_y+target_y)/2-4, rail-x-box_w-8
        key = edge["edge_id"]
        scene.edge(xid, source, target, points, color=MUTED, ports=ports,
                   **_tag("relation-edge", edge.get("evidence_ids"), key, edge.get("status")))
        if label:
            size, lines = _fit(label, 13, 12, label_width, 1 if down else 2)
            if not lines:
                raise ValueError(f"p2: shorten or move the relation label for {key} to caption")
            if down and step-box_h < size + 2:
                raise ValueError(f"p2: move the relation label for {key} to caption to retain spacing")
            scene.lines(xid + "-label", lines, label_x, label_y, size, color=MUTED,
                        **_tag("relation-label", edge.get("evidence_ids"), key, edge.get("status")))
    after = y+(n-1)*step+box_h+11
    return _phrases(scene, panel, x, after, w, bottom, accent, TINTS[1])


def _channel(scene, xid, x, y, width, height, channel, *, legend=False, **meta):
    color, outline, pattern = (channel[key] for key in ("color", "outline", "pattern"))
    tag = {"data_color": color, "data_pattern": pattern, **meta}
    scene.rect(xid, x, y, width, height, color, outline, 0, **tag)
    # The repeated shapes are separate vector marks and native draw.io vertices.
    shade = WHITE if contrast(WHITE, color) >= 2.1 else INK
    if width < 3 or height < 4:
        return
    if pattern in {"bands", "dots", "paired"}:
        count = max(1, math.floor(width/(7 if legend else 11)))
        for index in range(count):
            center = x + (index + .5)*width/count
            if pattern == "dots":
                scene.circle(f"{xid}-cue-{index}", center, y+height/2, min(height*.2, 2), shade)
            else:
                scene.rect(f"{xid}-cue-{index}", center-.7, y+1, 1.4,
                           height-2 if pattern == "bands" else max(1, height*.32), shade)
                if pattern == "paired":
                    scene.rect(f"{xid}-pair-{index}", center-.7, y+height*.61, 1.4,
                               max(1, height*.24), shade)
    elif pattern in {"split", "inset"}:
        stripe = 1.5 if pattern == "split" else max(1.5, (height-2)*.53)
        scene.rect(xid + "-cue", x+1, y+(height-stripe)/2, max(1, width-2), stripe, shade)


def _chart_header(scene, chart, x, y, w):
    metric = f'{chart["metric"]} ({chart["unit"]})'
    size, lines = _fit(metric, 17, 14, w, 2, True)
    if not lines:
        raise ValueError("p3: shorten the chart metric or unit label")
    info = chart.get("evidence_ids", [])
    scene.lines("p3-chart-metric", lines, x, y+size, size, bold=True,
                **_tag("chart-metric", info, "p3-chart"))
    y += len(lines)*size*1.25+10
    if chart.get("condition"):
        size, lines = _fit(chart["condition"], 14, 12, w, 2)
        if not lines:
            raise ValueError("p3: shorten the chart condition or move secondary detail to caption")
        scene.lines("p3-chart-condition", lines, x, y+size, size, color=MUTED,
                    **_tag("chart-condition", info, "p3-chart"))
        y += len(lines)*size*1.25+7
    return y


def _scale_label(value):
    if not value:
        return "0"
    if not -3 <= value.adjusted() <= 4:
        return str(value.normalize())
    fixed = format(value, "f")
    return fixed.rstrip("0").rstrip(".") if "." in fixed else fixed


def _scale(chart):
    values = [Decimal(row["value"]) for row in chart["rows"]]
    lower, upper = min(Decimal(0), *values), max(Decimal(0), *values)
    if lower == upper:
        upper = Decimal(1)
    return values, lower, upper


def _channels(chart, theme):
    return [{"datum_id": row["datum_id"], "label": row["label"], "value": row["value"],
             "color": SERIES[theme][index], "outline": INK, "pattern": PATTERNS[index],
             "evidence_ids": row.get("evidence_ids", []), "unit": chart["unit"]}
            for index, row in enumerate(chart["rows"])]


def _bar_chart(scene, chart, channels, x, top, w, bottom):
    values, lower, upper = _scale(chart)
    width = w-10
    step = min(53, (bottom-top-29)/len(channels))
    axis_y = top+len(channels)*step+7
    if step < 27:
        raise ValueError("p3: shorten display labels or use fewer comparison rows")
    zero = x+5+width*float(-lower/(upper-lower))
    for index, (channel, value) in enumerate(zip(channels, values)):
        row = chart["rows"][index]
        bounds_y = top+index*step
        key = f'p3-datum:{row["datum_id"]}:channel'
        lexical = str(row["value"])
        value_size = next((size for size in range(17, 12, -1)
                           if measure(lexical, size, True) <= .50*w), 0)
        if not value_size:
            raise ValueError(f'p3: exact numeric label too wide for {row["datum_id"]}')
        value_width = measure(lexical, value_size, True) + 5
        size, lines = _fit(row["label"], 15, 12, w-23-value_width, 2 if step >= 44 else 1)
        if not lines:
            raise ValueError(f'p3: shorten display label for {row["datum_id"]}')
        metadata = dict(data_datum_id=row["datum_id"], data_unit=chart["unit"],
                        data_value=lexical, data_evidence_ids=" ".join(row.get("evidence_ids", [])),
                        data_element_id=row["datum_id"])
        _channel(scene, key + "-swatch", x+1, bounds_y+3, 12, 10, channel, legend=True,
                 data_role="legend-swatch", **metadata)
        scene.lines(key + "-key", lines, x+20, bounds_y+12, size, color=INK, leading=1.1*size,
                    data_role="legend-label", **metadata)
        scene.text(key + "-value", lexical, x+w-1, bounds_y+12, value_size, bold=True,
                   anchor="end", data_role="value-label", **metadata)
        bar_end = x+5+width*float((value-lower)/(upper-lower))
        bar_y = bounds_y + (29 if len(lines) == 2 else 17)
        scene.rect(key + "-track", x+5, bar_y, width, 7, "#E8EEF1", data_role="chart-track")
        # A zero-length bar is disclosed via its independent numeric label and zero tick.
        if abs(bar_end-zero) >= .0001:
            _channel(scene, key + "-mark", min(bar_end, zero), bar_y, abs(bar_end-zero), 7, channel,
                     data_role="data-mark", **metadata)
        else:
            scene.rect(key + "-mark", zero-.55, bar_y-1, 1.1, 9, channel["color"], INK,
                       data_role="data-mark", data_color=channel["color"],
                       data_pattern=channel["pattern"], data_zero_indicator="true" if not value else None,
                       data_subpixel_indicator="true" if value else None, **metadata)
        scene.rect(key + "-zero", zero-.4, bar_y-1, .8, 9, INK, data_role="zero-line")
    chart_meta = _tag("axis-tick", chart.get("evidence_ids"), "p3-chart")
    scene.rect("p3-scale", x+5, axis_y, width, 1, MUTED, data_role="axis")
    # Keep only the endpoint labels when a non-zero endpoint lies close to zero.
    ticks = [(x+5, lower, "start"), (x+5+width, upper, "end")] if any(values) else [(x+5, lower, "start")]
    middle = _scale_label(Decimal(0))
    if (zero-(x+5) > measure(_scale_label(lower), 12) + measure(middle, 12) and
            x+5+width-zero > measure(_scale_label(upper), 12) + measure(middle, 12)):
        ticks.insert(1, (zero, Decimal(0), "middle"))
    for index, (pos, number, anchor) in enumerate(ticks):
        scene.rect(f"p3-axis-notch-{index}", pos-.4, axis_y, .8, 4, MUTED)
        scene.text(f"p3-axis-tick-{index}", _scale_label(number), pos, axis_y+16, 12, color=MUTED,
                   anchor=anchor, data_derived="linear-scale", **chart_meta)
    return {"zero_x": round(zero, 4), "domain": [str(lower), str(upper)], "plot_width": width,
            "axis_unit": chart["unit"], "zero_indicator": "1.1 px marker for exact zero or subpixel length",
            "chart_bottom": round(axis_y+20, 4)}


def _trend_chart(scene, chart, channels, x, top, w, bottom):
    values, lower, upper = _scale(chart)
    row_count = len(channels)
    key_top = bottom - row_count*24
    labels = (_scale_label(lower), _scale_label(upper))
    left = x + max(map(lambda label: measure(label, 12), labels)) + 11
    right = x+w-7
    high_y, low_y = top+12, key_top-17
    if low_y-high_y < 42 or right-left < 60:
        raise ValueError("p3: use fewer trend points for the available plot height")
    scene.rect("p3-trend-y", left-.5, high_y, 1, low_y-high_y, MUTED, data_role="axis")
    scene.rect("p3-trend-x", left, low_y, right-left, 1, MUTED, data_role="axis")
    for index, (label, at) in enumerate(zip(labels, [low_y, high_y])):
        scene.text(f"p3-trend-y-{index}", label, left-5, at+4, 12, anchor="end", color=MUTED,
                   data_derived="linear-scale", **_tag("axis-tick", chart.get("evidence_ids"), "p3-chart"))
    point_map = []
    for index, (channel, value) in enumerate(zip(channels, values)):
        dot_x = left+8+index*(right-left-14)/(row_count-1)
        dot_y = low_y - (low_y-high_y)*float((value-lower)/(upper-lower))
        key = f'p3-datum:{channel["datum_id"]}:channel'
        point_map.append((dot_x, dot_y, key, channel))
    for index, (older, newer) in enumerate(zip(point_map, point_map[1:])):
        scene.edge(f"p3-trend-edge-{index+1}", older[2]+"-mark", newer[2]+"-mark",
                   (older[:2], newer[:2]), arrow=False, ports=(.5, .5, .5, .5), color=MUTED,
                   **_tag("trend-edge", list(dict.fromkeys(older[3]["evidence_ids"]+newer[3]["evidence_ids"]))))
    for index, (dot_x, dot_y, key, channel) in enumerate(point_map):
        lexical, name = str(channel["value"]), channel["label"]
        meta = dict(data_datum_id=channel["datum_id"], data_unit=chart["unit"], data_value=lexical,
                    data_evidence_ids=" ".join(channel["evidence_ids"]), data_element_id=channel["datum_id"])
        _channel(scene, key+"-mark", dot_x-4, dot_y-4, 8, 8, channel, data_role="data-mark", **meta)
        y = key_top+index*24
        _channel(scene, key+"-swatch", x+1, y+4, 12, 10, channel, legend=True, data_role="legend-swatch", **meta)
        value_size, value_lines = _fit(lexical, 16, 13, w*.52, 1, True)
        if not value_lines:
            raise ValueError(f'p3: exact numeric label too wide for {channel["datum_id"]}')
        label_width = w-23-measure(lexical, value_size, True)
        size, lines = _fit(name, 14, 12, label_width, 1)
        if not lines:
            raise ValueError(f'p3: shorten trend display label for {channel["datum_id"]}')
        scene.text(key+"-key", name, x+20, y+14, size, data_role="legend-label", **meta)
        scene.text(key+"-value", lexical, x+w-1, y+14, value_size, bold=True, anchor="end",
                   data_role="value-label", **meta)
    return {"domain": [str(lower), str(upper)], "axis_unit": chart["unit"],
            "x_encoding": "Ordered categorical observations, equally spaced by row order"}


def _result_panel(scene, panel, x, y, w, bottom, accent):
    chart = panel.get("chart")
    if not chart:
        visible, overflow = _phrases(scene, panel, x, y, w, bottom, accent, TINTS[2])
        return visible, overflow, [], {}
    if not 1 <= len(chart["rows"]) <= 6:
        raise ValueError("p3: select one to six source observations for the comparison")
    channels = _channels(chart, panel.get("theme", "okabe_ito"))
    y = _chart_header(scene, chart, x, y, w)
    kind = chart["kind"]
    if kind == "trend" and len(channels) < 2:
        raise ValueError("p3: a trend requires at least two ordered source observations")
    if kind not in {"trend", "bar"}:
        raise ValueError("p3: unsupported mini chart kind")
    draw = _trend_chart if kind == "trend" else _bar_chart
    # Quantitative encodings and their labels take precedence in the result panel.
    body = draw(scene, chart, channels, x, y, w, bottom)
    available_y = body.get("chart_bottom", bottom) + 12
    if available_y + 29 <= bottom:
        visible, overflow = _phrases(scene, panel, x, available_y, w, bottom, accent, TINTS[2])
    else:
        visible, overflow = [], [item["item_id"] for item in panel.get("items", [])]
    return visible, overflow, channels, body


def _bounds(width, height, preset):
    left, gap = 26, 24
    first_y = 108 if preset == "elsevier_wide" else 119
    cols = 2 if preset == "journal_square" else 4
    w = (width-2*left-(cols-1)*gap)/cols
    row_gap = 24
    n_rows = 4 // cols
    h = (height-first_y-25-(n_rows-1)*row_gap)/n_rows
    return [(left+(index % cols)*(w+gap), first_y+(index // cols)*(h+row_gap), w, h)
            for index in range(4)]


def render(model):
    """Render scientific content into editable native primitives and report visual channels."""
    width, height = PRESETS[model["preset"]]
    scene = Scene(width, height, model["title"])
    scene.rect("figure-paper", 0, 0, width, height, PAPER, data_role="page-background")
    header = scene.layer
    badge = model.get("badge", "")
    header_width = width-55
    if badge:
        badge_width = measure(badge, 13, True)+26
        if badge_width > min(width*.3, 245):
            raise ValueError("Shorten the figure badge")
        badge_x = width-26-badge_width
        scene.rect("badge-paper", badge_x, 19, badge_width, 28, TINTS[0], LINE, 12)
        scene.text("figure-badge", badge, badge_x+badge_width/2, 37, 13, bold=True, color=MUTED,
                   anchor="middle", data_role="figure-badge")
        header_width -= badge_width+16
    font, title = _fit(model["title"], 36, 24, header_width, 2, True)
    if not title:
        raise ValueError("Shorten the figure title to at most two readable lines")
    if len(title) == 2 and font > 31:
        font = 31
    scene.lines("figure-title", title, 27, 49 if len(title) == 2 else 63, font, bold=True,
                leading=1.05*font, **_tag("figure-title", model.get("title_evidence_ids"), "figure-title"))

    bounds = _bounds(width, height, model["preset"])
    panels = model["panels"]
    if [(p["panel_id"], p["role"]) for p in panels] != list(zip(("p1", "p2", "p3", "p4"), ROLES)):
        raise ValueError("Expected problem, method, results, and takeaway panels in reading order")
    summaries = []
    for index, (panel, box) in enumerate(zip(panels, bounds)):
        theme = panel.get("theme", "okabe_ito")
        if theme not in THEMES:
            raise ValueError(f'{panel["panel_id"]}: unknown theme {theme!r}')
        x, y, w, h = box
        content_y, accent = _frame(scene, panel, box, index)
        left, inner, bottom = x+16, w-32, y+h-15
        channels, body = [], {}
        if index == 1:
            visible, overflow = _method(scene, panel, left, content_y, inner, bottom, accent)
        elif index == 2:
            visible, overflow, channels, body = _result_panel(scene, panel, left, content_y, inner, bottom, accent)
        else:
            visible, overflow = _phrases(scene, panel, left, content_y, inner, bottom, accent, TINTS[index])
        themed = check_palette(channels)
        summaries.append({"panel_id": panel["panel_id"], "role": panel["role"], "bounds": list(box),
                          "theme": theme, "channels": channels,
                          "placed_item_ids": visible, "caption_item_ids": overflow,
                          "palette_check": themed, **body})

    # Reading connectors sit in the gutter. Native draw.io edges connect panel groups.
    scene.activate(header)
    for index, first in enumerate(bounds[:-1]):
        second = bounds[index+1]
        if first[1] != second[1]:
            continue
        x, y, w, h = first
        scene.edge(f"reading-link-{index+1}", f"panel-p{index+1}", f"panel-p{index+2}",
                   ((x+w+4, y+47), (second[0]-4, y+47)), arrow=True, color=MUTED,
                   ports=(1, 47/h, 0, 47/h), data_role="reading-order")
    return {"svg": _xml(scene.svg), "drawio": _xml(scene.mxfile), "panels": summaries}
