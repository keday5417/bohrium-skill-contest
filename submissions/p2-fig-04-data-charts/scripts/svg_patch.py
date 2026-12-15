"""Replayable local edits to the supported static SVG subset, without reserialization."""

import re
from xml.parsers import expat
from xml.sax.saxutils import escape

from inputs import check_text, sha


TAGS = {"svg", "g", "text", "title", "desc", "metadata", "defs", "rect", "circle",
        "ellipse", "line", "polyline", "polygon", "path"}
STYLE = {"fill", "stroke", "stroke-width", "font-size", "opacity", "fill-opacity", "stroke-opacity"}
OPEN = re.compile(rb"""<(?:[^"'<>]|"[^"]*"|'[^']*')+>""")
ATTR = re.compile(rb"""([^\s=<>]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")
UNSAFE = re.compile(r"https?://|javascript:|data:|url\s*\(|@import|\\|/\*", re.I)


def inspect_svg(raw):
    text = raw.decode("utf-8-sig")
    check_text(text, "SVG")
    if re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b|<\?(?!xml\s)", text, re.I):
        raise ValueError("Unsafe SVG declaration")
    parser = expat.ParserCreate(encoding="UTF-8", namespace_separator=" ")
    nodes, stack = {}, []
    count = 0

    def declaration(version, encoding, standalone):
        if encoding and encoding.lower() not in ("utf-8", "utf8"):
            raise ValueError("SVG must declare UTF-8")

    def start(name, attrs):
        nonlocal count
        ns, _, tag = name.rpartition(" ")
        if ns not in ("", "http://www.w3.org/2000/svg") or tag not in TAGS or (tag == "svg") != (not stack):
            raise ValueError(f"Unsupported static SVG element {name}")
        for key, value in attrs.items():
            local = key.rsplit(" ", 1)[-1].lower()
            if (local.startswith("on") or local in ("href", "src", "base") or UNSAFE.search(value)):
                raise ValueError(f"Unsafe SVG attribute {key}")
        if stack:
            stack[-1]["leaf"] = False
        pos = parser.CurrentByteIndex
        opening = OPEN.match(raw, pos)
        if not opening:
            raise ValueError("Cannot locate SVG opening tag")
        node = {"start": pos, "content": opening.end(), "leaf": True, "tag": tag, "attrs": attrs}
        stack.append(node)
        count += 1
        if "id" in attrs:
            key = attrs["id"]
            if not key.strip() or key in nodes:
                raise ValueError(f"Empty or duplicate SVG id {key!r}")
            nodes[key] = node

    def end(name):
        stack.pop()["end"] = parser.CurrentByteIndex

    parser.XmlDeclHandler = declaration
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.Parse(raw, True)
    return nodes, count


def change_attribute(opening, node, key, value):
    if key not in STYLE | {"visibility"} or not isinstance(value, (str, float, int)):
        raise ValueError(f"Unsupported SVG style attribute {key}")
    value = str(value)
    if not value.strip() or re.search(r"""[;'"<>&]""", value) or UNSAFE.search(value):
        raise ValueError("Invalid style value")
    encoded = value.encode()
    attributes = {m[1].decode(): m for m in ATTR.finditer(opening)}
    match = attributes.get(key)
    inline = node["attrs"].get("style", "")
    if re.search(r"(?:^|;)\s*" + key + r"\s*:", inline, re.I):
        match = attributes["style"]
        style = match[2] if match[2] is not None else match[3]
        if b"&" in style:
            raise ValueError("Ambiguous encoded inline style")
        encoded = re.sub(rb"((?:^|;)\s*" + key.encode() + rb"\s*:\s*)[^;]*",
                         lambda m: m[1] + encoded, style, flags=re.I)
    if match:
        a, b = match.span(2 if match[2] is not None else 3)
        return opening[:a] + encoded + opening[b:]
    at = -2 if opening.endswith(b"/>") else -1
    return opening[:at] + b" " + key.encode() + b'="' + encoded + b'"' + opening[at:]


def apply_patch(original, patch):
    operations = patch.get("operations") if isinstance(patch, dict) else patch
    if not isinstance(operations, list) or not operations:
        raise ValueError("Expected a nonempty SVG operations array")
    raw, touched = original, []
    nodes, count = inspect_svg(raw)
    for op in operations:
        target, action = op["id"], op["op"]
        if target not in nodes:
            raise ValueError(f"Unknown SVG id {target!r}")
        node = nodes[target]
        start, content, end = node["start"], node["content"], node["end"]
        opening = raw[start:content]
        if action == "replace_text":
            if not node["leaf"] or node["tag"] not in ("text", "title", "desc"):
                raise ValueError("replace_text requires a text leaf")
            if not isinstance(op["text"], str):
                raise ValueError("Expected a replacement string")
            if opening.endswith(b"/>"):
                name = opening[1:].split(None, 1)[0]
                opening = opening[:-2] + b">"
                raw = raw[:end] + b"</" + name + b">" + raw[end:]
            raw = raw[:start] + opening + escape(op["text"]).encode() + raw[end:]
        else:
            if action == "set_attr":
                key, value = op.get("attr", op.get("name")), op["value"]
                if key not in STYLE:
                    raise ValueError(f"Unsupported SVG attribute {key}")
            elif action in ("hide_id", "show_id"):
                key, value = "visibility", "hidden" if action == "hide_id" else "visible"
            else:
                raise ValueError(f"Unknown SVG operation {action!r}")
            raw = raw[:start] + change_attribute(opening, node, key, value) + raw[content:]
        nodes, _ = inspect_svg(raw)
        if target not in touched:
            touched.append(target)
    return raw, {"operation": "patch_svg", "operations": operations, "touched_ids": touched,
                 "preserved_count": count - len(touched), "before_sha256": sha(original),
                 "after_sha256": sha(raw)}
