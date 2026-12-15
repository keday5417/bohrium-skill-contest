"""Apply explicit revisions and patch only the affected XML elements."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import hashlib
import re
import xml.etree.ElementTree as ET
from xml.parsers import expat
from xml.sax.saxutils import quoteattr

from contract import parse_xml_bytes
import material


@dataclass
class Span:
    start: int
    open_end: int
    close_start: int = 0
    end: int = 0
    children: list = field(default_factory=list)


def spans(data):
    root = parse_xml_bytes(data)
    parser = expat.ParserCreate()
    stack, order = [], []
    opening = re.compile(rb"""<(?:"[^"]*"|'[^']*'|[^>"'])*>""")

    def start(_name, _attrs):
        index = parser.CurrentByteIndex
        match = opening.match(data, index)
        if match is None:
            raise ValueError("Cannot locate XML start tag")
        node = Span(index, match.end())
        if stack:
            stack[-1].children.append(node)
        stack.append(node)
        order.append(node)

    def end(_name):
        node = stack.pop()
        if data[node.open_end - 2:node.open_end] == b"/>":
            node.close_start = node.open_end
            node.end = node.open_end
        else:
            node.close_start = parser.CurrentByteIndex
            node.end = data.index(b">", node.close_start) + 1

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.Parse(data, True)
    nodes = list(root.iter())
    if len(nodes) != len(order):
        raise ValueError("Cannot align XML elements with original byte ranges")
    return root, dict(zip(nodes, order))


def child_keys(parent):
    counts = {}
    children = {}
    for child in parent:
        stable_id = child.get("id")
        if stable_id:
            key = ("id", stable_id)
        else:
            index = counts.get(child.tag, 0)
            counts[child.tag] = index + 1
            key = (child.tag, index)
        if key in children:
            raise ValueError(f"Duplicate XML child identity {key[1]!r}")
        children[key] = child
    return children


def equal_xml(a, b):
    return (a.tag == b.tag and a.attrib == b.attrib and (a.text or "") == (b.text or "")
            and len(a) == len(b) and all(equal_xml(first, second) for first, second in zip(a, b)))


def merge_element(before, after, actual):
    merged = deepcopy(actual)
    merged.tag = after.tag
    if before.text != after.text:
        merged.text = after.text
    for key in before.attrib.keys() | after.attrib.keys():
        if before.get(key) != after.get(key):
            if key in after.attrib:
                merged.set(key, after.get(key))
            else:
                merged.attrib.pop(key, None)
    originals, modified, live = (child_keys(parent) for parent in (before, after, merged))
    for key, old in originals.items():
        new, item = modified.get(key), live.get(key)
        if new is not None and equal_xml(old, new):
            continue
        if item is None:
            raise ValueError(f"Source XML is missing editable element {key[1]!r}")
        index = list(merged).index(item)
        merged.remove(item)
        if new is not None:
            merged.insert(index, merge_element(old, new, item))
    for key, item in modified.items():
        if key not in originals:
            if key in live:
                raise ValueError(f"New XML element conflicts with source identity {key[1]!r}")
            merged.append(deepcopy(item))
    return merged


def merged_attribute(name, before, after, current):
    if name != "style" or not all(isinstance(value, str) for value in (before, after, current)):
        return after
    # Preserve independent, manually added draw.io style settings.
    def settings(value):
        return dict(pair.split("=", 1) for pair in value.split(";") if "=" in pair)

    first, second, live = map(settings, (before, after, current))
    if not first or not second:
        return after
    for key in first.keys() | second.keys():
        if first.get(key) != second.get(key):
            if key in second:
                live[key] = second[key]
            else:
                live.pop(key, None)
    return ";".join(f"{key}={value}" for key, value in live.items()) + ";"


ATTRIBUTE = re.compile(rb"""\s+([A-Za-z_:][A-Za-z_0-9:.-]*)\s*=\s*(['"])(.*?)\2""", re.DOTALL)


def opening_attributes(raw, old, new, live):
    """Change managed unqualified attributes without serializing a source subtree."""
    changes = sorted(key for key in old.attrib.keys() | new.attrib.keys() if old.get(key) != new.get(key))
    matches = {match.group(1).decode("ascii"): match for match in ATTRIBUTE.finditer(raw)}
    replacements = []
    for key in changes:
        if key.startswith("{"):
            raise ValueError(f"Cannot patch managed namespaced attribute {key!r}")
        match = matches.get(key)
        updated = merged_attribute(key, old.get(key), new.get(key), live.get(key))
        if match is not None:
            if updated is None:
                replacements.append((match.start(), match.end(), b""))
            else:
                replacements.append((match.start(2), match.end(), quoteattr(updated).encode("utf-8")))
        elif updated is not None:
            position = len(raw) - (2 if raw.endswith(b"/>") else 1)
            replacements.append((position, position, (" " + key + "=" + quoteattr(updated)).encode("utf-8")))
    for start, end, value in sorted(replacements, key=lambda part: (part[0], part[1]), reverse=True):
        raw = raw[:start] + value + raw[end:]
    return raw


def patch_xml(data, before, after):
    """Apply model changes to matching source subtrees, retaining other bytes."""
    actual, locations = spans(data)
    replacements = []

    def fragment(element):
        tail = element.tail
        element.tail = None
        serialized = ET.tostring(element, encoding="utf-8")
        element.tail = tail
        return serialized

    def visit(old, new, live):
        if equal_xml(old, new):
            return
        location = locations[live]
        old_children, new_children, live_children = (child_keys(parent) for parent in (old, new, live))
        added = new_children.keys() - old_children.keys()
        if old.tag != new.tag or old.text != new.text or (added and location.end == location.open_end):
            merged = merge_element(old, new, live)
            replacements.append((location.start, location.end, fragment(merged)))
            return
        if old.attrib != new.attrib:
            original = data[location.start:location.open_end]
            changed = opening_attributes(original, old, new, live)
            replacements.append((location.start, location.open_end, changed))
        for key, old_child in old_children.items():
            new_child, live_child = new_children.get(key), live_children.get(key)
            if new_child is not None and equal_xml(old_child, new_child):
                continue
            if live_child is None:
                raise ValueError(f"Source XML is missing editable element {key[1]!r}")
            child_location = locations[live_child]
            if new_child is None:
                replacements.append((child_location.start, child_location.end, b""))
            else:
                visit(old_child, new_child, live_child)
        new_order = list(new_children)
        insertions = {}
        for index, key in enumerate(new_order):
            if key not in added:
                continue
            if key in live_children:
                raise ValueError(f"New XML element conflicts with source identity {key[1]!r}")
            next_identity = next((candidate for candidate in new_order[index + 1:]
                                  if candidate in live_children), None)
            position = locations[live_children[next_identity]].start if next_identity else location.close_start
            insertions[position] = insertions.get(position, b"") + fragment(new_children[key])
        replacements.extend((position, position, payload) for position, payload in insertions.items())

    if before.tag != actual.tag:
        raise ValueError("Source XML type differs from its editable baseline")
    visit(before, after, actual)
    for start, end, payload in sorted(replacements, key=lambda part: (part[0], part[1]), reverse=True):
        data = data[:start] + payload + data[end:]
    parse_xml_bytes(data)
    return data


def id_hashes(data):
    root, locations = spans(data)
    hashes = {}
    for item in root.iter():
        identity = item.get("id")
        if identity:
            if identity in hashes:
                raise ValueError(f"Duplicate XML identity {identity!r}")
            location = locations[item]
            hashes[identity] = hashlib.sha256(data[location.start:location.end]).hexdigest()
    return hashes


def edit_integrity(before, after):
    first, second = id_hashes(before), id_hashes(after)
    return {
        "baseline_sha256": hashlib.sha256(before).hexdigest(),
        "edited_sha256": hashlib.sha256(after).hexdigest(),
        "preserved_ids": sorted(key for key in first.keys() & second.keys() if first[key] == second[key]),
        "changed_ids": sorted(key for key in first.keys() & second.keys() if first[key] != second[key]),
        "removed_ids": sorted(first.keys() - second.keys()),
        "added_ids": sorted(second.keys() - first.keys()),
    }


def edit_operations(spec, request, documents):
    """Change a copy of the model. All operations must succeed before publication."""
    updated = deepcopy(spec)
    changes = []
    nodes = {node["node_id"]: node for node in updated["nodes"]}
    groups = {group["group_id"]: group for group in updated["groups"]}
    edges = {edge["edge_id"]: edge for edge in updated["edges"]}
    operations = request.data
    key = "edits"
    if isinstance(operations, dict):
        key = "edits" if "edits" in operations else "operations"
        operations = operations.get(key)
    else:
        key = ""
    if not isinstance(operations, list) or not operations or not all(isinstance(op, dict) for op in operations):
        raise ValueError("Edit request must contain a nonempty edits array")
    for index, operation in enumerate(operations):
        verb = operation.get("op")
        kind = str(verb).split("_")[-1]
        collections = {"node": nodes, "group": groups, "edge": edges,
                       "category": {c["category_id"]: c for c in updated["categories"]}}
        if kind not in collections:
            raise ValueError(f"Unknown operation {verb}")
        index_map = collections[kind]
        identity = operation.get(kind + "_id")
        if not isinstance(identity, str) or not identity:
            raise ValueError(f"Edit {index + 1}: missing element ID")
        request_evidence = material.evidence(request, material.json_anchor(
            request, f"/{key}/{index}" if key else f"/{index}"
        ))
        item = index_map.get(identity)
        before = deepcopy(item)
        if verb in {"add_node", "add_edge"}:
            if item is not None or not material.KNOWN_ID.fullmatch(identity):
                raise ValueError(f"Duplicate or invalid new ID {identity}")
            item = {kind + "_id": identity}
            index_map[identity] = item
            updated[kind + "s"].append(item)
        elif item is None:
            raise ValueError(f"Unknown {kind} {identity}")

        proof = None
        if "source_id" in operation or "anchor" in operation:
            source = documents.get(operation.get("source_id"))
            anchor = operation.get("anchor")
            state = operation.get("evidence_status", "observed_fact")
            if not source or not material.anchor_matches(source, anchor) or state not in material.EVIDENCE_STATES:
                raise ValueError(f"Invalid source evidence for {identity}")
            if state == "inference" and not material.text_value(operation.get("reasoning")):
                raise ValueError("Inferences require reasoning")
            proof = material.evidence(source, anchor, state, operation.get("reasoning"))
        scientific = (verb in {"reverse_edge", "add_edge", "add_node"} or
                      verb in {"update_node", "update_edge"} and
                      bool(operation.keys() & {"kind", "directed", "value", "unit", "category", "group_id"}))
        if scientific and not proof:
            proof = material.unknown_evidence("Requested scientific revision needs confirmation.")
            updated["uncertainty"].append(material.issue("EDIT_EVIDENCE_MISSING", proof["reasoning"],
                                                         element_id=identity))
        if verb in {"remove_node", "remove_edge"}:
            if kind == "node":
                if any(identity in (e["source"], e["target"]) for e in edges.values()):
                    raise ValueError("Remove incident edges before removing their node")
                updated["data_rows"] = [r for r in updated["data_rows"] if r["node_id"] != identity]
            updated[kind + "s"].remove(index_map.pop(identity))
            item = None
        elif verb in {"rename_node", "rename_group", "update_node", "add_node", "recolor_group",
                      "update_category", "update_edge", "add_edge", "reverse_edge"}:
            if "label" in operation or verb in {"rename_node", "rename_group", "add_node"}:
                label = operation.get("label")
                if not isinstance(label, str) or (kind != "edge" and not label.strip()):
                    raise ValueError("Expected a display label")
                if "label" in item and item["label"] != label.strip():
                    item.setdefault("source_label", item["label"])
                item["label"] = label.strip()
            if verb == "recolor_group" or verb == "update_category" and "color" in operation:
                color = material.normalize_color(operation.get("color"))
                if not color:
                    raise ValueError("Invalid RGB color")
                item["color"] = color
            if verb == "update_category" and "linestyle" in operation:
                if operation["linestyle"] not in material.LINESTYLES:
                    raise ValueError("Invalid line style")
                item["linestyle"] = operation["linestyle"]
            if verb in {"add_edge", "update_edge", "update_node", "add_node"} and "category" in operation:
                item["category"] = operation["category"]
                item["mapping_evidence"] = proof
            if verb in {"add_node", "update_node"}:
                if not before:
                    item.update(name=item["label"], type=operation.get("type", "entity"))
                if "group_id" in operation:
                    item["group_id"] = operation["group_id"] or None
                row = next((r for r in updated["data_rows"] if r["node_id"] == identity), None)
                if row and "category" in operation:
                    row.update(category=item["category"], mapping_evidence=proof)
                if operation.keys() & {"value", "unit"}:
                    measurement = {k: operation.get(k, item.get(k)) for k in ("value", "unit", "quantity")}
                    for k in ("value", "unit"):
                        if proof["anchor"] and measurement[k] is not None and not material.measurement_matches(
                                measurement[k], proof["anchor"]["quote"], k == "unit"):
                            raise ValueError(f"Edited {k} not in anchor")
                    for dest in [item] + ([row] if row else []):
                        material.GraphBuilder(updated).attach_value(dest, measurement, proof)
            if verb == "reverse_edge":
                item["source"], item["target"] = item["target"], item["source"]
            if verb in {"add_edge", "update_edge"}:
                if not before:
                    item.update(source=operation["source"], target=operation["target"])
                relation = operation.get("kind", item.get("kind", "directed"))
                directed = operation.get("directed", relation not in {"uncertain", "parallel"})
                if type(directed) is not bool or directed and relation in {"parallel", "uncertain"}:
                    raise ValueError("Inconsistent relationship direction")
                if not directed and relation != "parallel":
                    relation = "uncertain"
                item.update(kind=relation, directed=directed)
            if scientific:
                if before:
                    item["previous_evidence"] = {k: before.get(k) for k in ("source_id", "anchor", "evidence_status")}
                item.pop("reasoning", None)
                item.update(proof)
        else:
            raise ValueError(f"Unsupported edit operation {verb!r}")
        if before != item:
            changes.append({"operation": verb, "element_id": identity, "before": before,
                            "after": deepcopy(item), "request_evidence": request_evidence})
    updated["change_records"].extend(changes)
    return material.GraphBuilder(updated).finish(), changes


def patch_svg(data, request):
    """Locate each edit in the current UTF-8 byte stream. Never reserialize siblings."""
    from xml.sax.saxutils import escape
    ops = request.get("svg_edits", request.get("edits", request.get("operations"))) if isinstance(request, dict) else request
    if not isinstance(ops, list) or not ops:
        raise ValueError("Expected nonempty SVG edits")
    for op in ops:
        root, locations = spans(data)
        if root.tag.rsplit("}", 1)[-1] != "svg":
            raise ValueError("Expected SVG root")
        identity = op.get("id") or op.get("element_id") or op.get("target_id") or op.get("target")
        targets = [node for node in locations if identity and node.get("id") == identity]
        if len(targets) != 1:
            raise ValueError(f"Expected one SVG target for {identity!r}")
        node = targets[0]
        loc = locations[node]
        verb = op["op"]
        start, end = loc.start, loc.end
        if verb == "remove_element" and node is not root:
            value = b""
        elif verb == "replace_text":
            text = op.get("text", op.get("new_text", op.get("value", op.get("new"))))
            if not isinstance(text, str):
                raise ValueError("Expected replacement text")
            if len(node):
                leaves = [child for child in node.iter() if not len(child) and (child.text or "").strip()]
                if len(leaves) != 1 or (node.text or "").strip():
                    raise ValueError("Target an individual text span")
                loc = locations[leaves[0]]
            start, end = loc.open_end, loc.close_start
            value = escape(text).encode()
            if loc.end == loc.open_end:
                start -= 2
                name = data[loc.start+1:start].split()[0]
                value = b">" + value + b"</" + name + b">"
        elif verb in {"set_attr", "recolor"}:
            new = deepcopy(node)
            attr = op.get("attr", op.get("attribute", op.get("name")))
            if verb == "recolor":
                attr = attr or ("stroke" if node.get("fill") == "none" or node.tag.endswith("line") else "fill")
                attrs = {attr: op.get("color", op.get("value", op.get("to")))}
                attrs = {k: op[k] for k in ("fill", "stroke") if k in op} or attrs
            else:
                attrs = op.get("attrs", {attr: op.get("value")})
            for name, raw in attrs.items():
                if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][\w.-]*", name) or raw is None:
                    raise ValueError("Invalid SVG attribute")
                if name.lower().startswith("on") or name in {"href", "xmlns"}:
                    raise ValueError("Active SVG attributes unsupported")
                style = new.get("style", "")
                pattern = re.compile(r"((?:^|;)\s*" + re.escape(name) + r"\s*:\s*)[^;]*")
                if pattern.search(style):
                    new.set("style", pattern.sub(lambda m: m[1] + str(raw), style))
                else:
                    new.set(name, str(raw))
            end = loc.open_end
            value = opening_attributes(data[start:end], node, new, node)
        else:
            raise ValueError(f"Unsupported SVG operation {verb}")
        data = data[:start] + value + data[end:]
    parse_xml_bytes(data)
    return data, ops
