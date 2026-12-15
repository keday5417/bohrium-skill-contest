"""Byte-preserving edits to a deliberately small, static SVG subset."""

import hashlib
import re
from xml.sax.saxutils import escape, quoteattr

from contract import fingerprint, read_json, svg_locations, svg_xml
from drawing import viewport, _tag, _STYLE_KEYS
from model import _source, inspect_case

TAGS = set("svg g title desc metadata defs rect circle ellipse line polygon polyline path text tspan".split())
ATTRS = set(_STYLE_KEYS) | set("x y x1 y1 x2 y2 cx cy rx ry r width height transform d points font-family".split())
OPEN = re.compile(rb"""<(?:"[^"]*"|'[^']*'|[^>"'])*>""")
PAIR = re.compile(rb"""\s+([^\s=]+)\s*=\s*("[^"]*"|'[^']*')""")


def static(data):
    decoded = data.decode("utf-8-sig")
    if re.search(r"<\?(?!xml\s)|<\?xml\s[^?]*encoding\s*=\s*['\"](?!utf-8['\"])", decoded, re.I):
        raise ValueError("Only static UTF-8 SVG is accepted")
    root = svg_xml(data)
    if _tag(root) != "svg":
        raise ValueError("Expected SVG root")
    for item in root.iter():
        if item.tag not in TAGS and item.tag != "{http://www.w3.org/2000/svg}" + _tag(item):
            raise ValueError("Unexpected namespace")
        if _tag(item) not in TAGS or (item is not root and _tag(item) == "svg"):
            raise ValueError(f"Unsupported or active element {item.tag}")
        for name, value in item.items():
            key = name.split("}")[-1].lower()
            if (key.startswith("on") or key in {"href","src","base","filter","mask","clip-path","cursor"}
                    or re.search(r"\\|/\*|@|url\s*\(|javascript\s*:|data\s*:|://", value, re.I)):
                raise ValueError(f"Active or external SVG attribute {name}")
            if key == "style":
                for entry in value.split(";"):
                    if entry.strip() and entry.partition(":")[0].strip() not in ATTRS:
                        raise ValueError("Unsupported inline style")
            if key in {"opacity","visibility","fill-opacity","stroke-opacity","marker-start","marker-end"}:
                raise ValueError(f"Unsupported visual override {name}")
    if sum(1 for _ in root.iter()) > 100000:
        raise ValueError("Too many SVG elements")
    svg_locations(data)
    return root


def apply(data, patch):
    operations = patch.get("operations")
    if not isinstance(operations, list) or not operations:
        raise ValueError("Expected nonempty operations list")
    records = []
    root = static(data)
    for op in operations:
        identity, action = op["id"], op["op"]
        item = next((node for node in root.iter() if node.get("id") == identity), None)
        if item is None or item is root or not identity:
            raise ValueError(f"Missing or protected SVG target {identity}")
        start, end = svg_locations(data)[identity]
        original = data[start:end]
        opening = OPEN.match(original).group()
        if action == "remove_element":
            replacement = b""
        elif action == "replace_text":
            if len(item) or _tag(item) not in {"text","tspan","title","desc"} or opening.endswith(b"/>"):
                raise ValueError("replace_text needs a leaf with a closing tag")
            value = op.get("text", op.get("value"))
            if not isinstance(value, str):
                raise ValueError("Expected replacement text")
            replacement = opening + escape(value).encode() + original[original.rindex(b"</"):]
        elif action in {"set_attr","recolor"}:
            color = action == "recolor"
            key = op.get("attr", op.get("name","fill" if color else None))
            if key not in ({"fill","stroke"} if color else ATTRS):
                raise ValueError("Unsupported attribute")
            if any(e.partition(":")[0].strip() == key for e in item.get("style","").split(";")):
                raise ValueError("Inline style overrides requested attribute")
            value = op.get("color", op.get("value")) if color else op.get("value")
            if type(value) not in (str, int, float):
                raise ValueError("Missing or invalid attribute value")
            quoted = quoteattr(str(value)).encode()
            match = next((m for m in PAIR.finditer(opening) if m[1] == key.encode()), None)
            if match:
                replacement = original[:match.start(2)] + quoted + original[match.end(2):]
            else:
                pos = len(opening) - (2 if opening.endswith(b"/>") else 1)
                replacement = original[:pos] + b" " + key.encode() + b"=" + quoted + original[pos:]
        else:
            raise ValueError(f"Unsupported operation {action}")
        data = data[:start] + replacement + data[end:]
        root = static(data)
        records.append(dict(element_id=identity, operation=action, request=op,
                            reason=op.get("reason", patch.get("reason","")),
                            before_sha256=hashlib.sha256(original).hexdigest(),
                            after_sha256=hashlib.sha256(replacement).hexdigest()))
    _, _, w, h = viewport(root)
    return data, records, {"width": w, "height": h}


def prepare(args):
    if any(path and path.resolve().parent == args.out.resolve() for path in (args.svg,args.patch,args.case)):
        raise ValueError("Keep source files separate from the destination")
    if any((args.out / name).exists() for name in ("spec.json","pathway.drawio")):
        raise ValueError("Use a separate destination for an external SVG")
    source, request = args.svg.resolve(), args.patch.resolve()
    original = source.read_bytes()
    svg, changes, canvas = apply(original, read_json(request))
    inspection = inspect_case(args.case, excluded_paths=[args.out]) if args.case else {}
    sources = list(inspection.get("sources", []))
    for path, role in ((source,"editable_source"), (request,"edit_request")):
        if not any(row["path"] == str(path) for row in sources):
            sources.append(_source(path, role))
    spec = dict(case_id=inspection.get("case_id",source.stem), sources=sources,
                output_contract=inspection.get("output_contract",{}), uncertainty=inspection.get("uncertainty", []),
                entities=[], edges=[], compartments=[], data_mapping=[], evidence=[], canvas=canvas,
                original_path=str(source), patch_path=str(request), change_records=changes)
    return spec, original, svg


def replay(out, spec):
    if any(spec.get(k) for k in ("entities","edges","compartments")) or (out/"pathway.drawio").exists():
        raise ValueError("External SVG cannot replace model validation")
    for key, name in (("original_path","original.svg"), ("patch_path","request.json")):
        saved = fingerprint(out/name)
        if not any(row["path"] == spec[key] and all(row[k] == v for k,v in saved.items()) for row in spec["sources"]):
            raise ValueError(f"Snapshot mismatch for {name}")
    svg, records, canvas = apply((out/"original.svg").read_bytes(), read_json(out/"request.json"))
    if svg != (out/"figure.svg").read_bytes() or records != spec["change_records"] or canvas != spec["canvas"]:
        raise ValueError("External source, patch and output disagree")
