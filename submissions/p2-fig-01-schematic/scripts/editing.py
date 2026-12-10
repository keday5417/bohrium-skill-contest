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
        identity = operation.get({"rename_node": "node_id", "recolor_group": "group_id"}.get(verb, "edge_id"))
        if not isinstance(identity, str) or not identity:
            raise ValueError(f"Edit {index + 1}: missing element ID")
        request_evidence = material.evidence(request, material.json_anchor(
            request, f"/{key}/{index}" if key else f"/{index}"
        ))
        if verb == "rename_node":
            label = operation.get("label")
            if identity not in nodes or not isinstance(label, str) or not label.strip():
                raise ValueError(f"Invalid node or label for {identity!r}")
            item = nodes[identity]
            before = deepcopy(item)
            if item["label"] != label.strip():
                item.setdefault("source_label", item["label"])
                item["label"] = label.strip()
        elif verb == "recolor_group":
            color = operation.get("color")
            if identity not in groups or not isinstance(color, str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
                raise ValueError(f"Invalid group or RGB color for {identity!r}")
            item = groups[identity]
            before = deepcopy(item)
            item["color"] = color.lower()
        elif verb == "remove_edge":
            if identity not in edges:
                raise ValueError(f"Unknown edge {identity!r}")
            before = edges.pop(identity)
            updated["edges"].remove(before)
            item = None
        elif verb in {"reverse_edge", "add_edge"}:
            if verb == "reverse_edge":
                if identity not in edges:
                    raise ValueError(f"Unknown edge {identity!r}")
                item = edges[identity]
                before = deepcopy(item)
                item["source"], item["target"] = item["target"], item["source"]
            else:
                if identity in edges or not re.fullmatch(r"[A-Za-z0-9_.-]+", identity):
                    raise ValueError(f"Duplicate or invalid new edge ID {identity!r}")
                before = None
                item = {"edge_id": identity, "source": operation.get("source"), "target": operation.get("target"),
                        "kind": operation.get("kind", "directed")}
                item["directed"] = item["kind"] not in {"parallel", "uncertain"}
                if isinstance(operation.get("label"), str):
                    item["label"] = operation["label"]
                if isinstance(operation.get("category"), str):
                    item["category"] = operation["category"]
                if item["source"] not in nodes or item["target"] not in nodes:
                    raise ValueError(f"Edge {identity!r} has an unknown endpoint")
                edges[identity] = item
                updated["edges"].append(item)
            anchor, source_id = operation.get("anchor"), operation.get("source_id")
            item.pop("reasoning", None)
            if anchor is not None or source_id is not None:
                source = documents.get(source_id)
                if source is None or not material.anchor_matches(source, anchor):
                    raise ValueError(f"Edit evidence could not be resolved for {identity!r}")
                state = operation.get("evidence_status", "inference")
                if state not in {"observed_fact", "inference", "unverified_or_missing"}:
                    raise ValueError(f"Invalid edit evidence status for {identity!r}")
                reasoning = operation.get("reasoning")
                if state == "inference" and (not isinstance(reasoning, str) or not reasoning.strip()):
                    raise ValueError(f"Edit inference {identity!r} requires reasoning")
                item.update(material.evidence(source, anchor, state, reasoning))
            else:
                item.update(material.unknown_evidence("Requested edge revision has no supplied scientific evidence."))
                updated["uncertainty"].append({
                    "code": "EDIT_EVIDENCE_MISSING", "element_id": identity,
                    "message": "The edited edge direction represents the request and needs scientific confirmation.",
                })
            if before:
                item["previous_evidence"] = {k: before.get(k) for k in ("source_id", "anchor", "evidence_status")}
        else:
            raise ValueError(f"Unsupported edit operation {verb!r}")
        if before != item:
            changes.append({
                "operation": verb, "element_id": identity, "before": deepcopy(before),
                "after": deepcopy(item), "request_evidence": request_evidence,
            })
    updated["change_records"].extend(changes)
    return updated, changes
