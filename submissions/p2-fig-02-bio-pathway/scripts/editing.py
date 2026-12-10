"""Source-preserving edits on a pathway specification and its layered SVG."""

from copy import deepcopy
import hashlib
from pathlib import Path
import xml.etree.ElementTree as ET

from contract import by_id, fingerprint, read_json, svg_locations, svg_xml
from drawing import render_svg
from layout import plan
from model import apply_csv, check_locator


RELATIONS = {"activation", "inhibition", "binding", "modification", "transport", "uncertain"}
EVIDENCE_STATES = {"observed_fact", "inference", "unverified_or_missing"}
GEOMETRY = ("x", "y", "width", "height")
NODE_FIELDS = ("label", "log2FC", "p_val", "data_sources", "metric_sources", "data_provenance")
EDGE_FIELDS = ("kind", "source", "target", "direction", "modification", "confidence", "feedback", "label", "evidence_id",
               "evidence_status", "data_sources", "metric_sources", "data_provenance")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fragments(data):
    return {key: digest(data[start:end]) for key, (start, end) in svg_locations(data).items()}


def changed_attributes(old, new, live):
    if old.tag != new.tag:
        return deepcopy(new)
    updated = deepcopy(live)
    for key in old.attrib.keys() | new.attrib.keys():
        if old.get(key) != new.get(key):
            if key in new.attrib:
                updated.set(key, new.get(key))
            else:
                updated.attrib.pop(key, None)
    if old.text != new.text:
        updated.text = new.text

    def children(parent):
        seen, indexed = {}, {}
        for child in parent:
            label = child.get("id") or (child.tag, child.get("class"), child.get("data-endpoint"))
            occurrence = seen.get(label, 0)
            indexed[label, occurrence] = child
            seen[label] = occurrence + 1
        return indexed

    before, after, actual = map(children, (old, new, updated))
    for key, child in before.items():
        current = actual.get(key)
        if current is None:
            raise ValueError(f"SVG editable group lost child {key[0]}")
        if key in after:
            index = list(updated).index(current)
            updated.remove(current)
            updated.insert(index, changed_attributes(child, after[key], current))
        else:
            updated.remove(current)
    for key, child in after.items():
        if key not in before:
            if key in actual:
                raise ValueError(f"New SVG leaf collides with an existing item {key[0]}")
            updated.append(deepcopy(child))
    return updated


def patch_svg(source, original, updated):
    """Replace affected groups at their original byte offsets."""
    old, new = (render_svg(spec).encode("utf-8") for spec in (original, updated))
    spans = [svg_locations(data) for data in (old, new, source)]
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True))
    roots = [by_id(svg_xml(data)) for data in (old, new)]
    roots.append(by_id(ET.fromstring(source, parser=parser)))
    groups = ["layer-legend", "layer-background"]
    groups.extend(f"entity-{row['entity_id']}" for row in original["entities"])
    groups.extend(f"edge-{row['edge_id']}" for row in original["edges"])
    patches = []
    for group in groups:
        if group not in spans[0] and group not in spans[1]:
            continue
        if not all(group in item for item in spans):
            raise ValueError(f"Missing stable SVG group {group} in source or specification")
        before, after, live = (data[a:b] for data, (a, b) in zip(
            (old, new, source), (item[group] for item in spans)))
        if before != after:
            replacement = after
            if live != before:
                previous, revised, actual = (root[group][0] for root in roots)
                replacement = ET.tostring(changed_attributes(previous, revised, actual), encoding="utf-8")
            patches.append((*spans[2][group], replacement))
    output = source
    for start, end, replacement in sorted(patches, reverse=True):
        output = output[:start] + replacement + output[end:]
    svg_xml(output)
    return output


def change_evidence(spec, edge, operation, patch_source, index):
    state = operation.get("evidence_status", "observed_fact")
    if state not in EVIDENCE_STATES:
        raise ValueError(f"Invalid edge evidence status: {state}")
    if edge["kind"] == "uncertain":
        state = "unverified_or_missing"
    source_id, locator = operation.get("source_id"), operation.get("locator")
    quote = operation.get("quote")
    source = next((row for row in spec["sources"] if row["source_id"] == source_id), None)
    if source is None or not locator:
        state = "unverified_or_missing"
        source_id, locator = patch_source["source_id"], f"#/operations/{index}"
    else:
        okay, explanation = check_locator(source, locator, quote)
        if not okay:
            state = "unverified_or_missing"
            spec["uncertainty"].append({"code": "EDIT_LOCATOR", "element_id": edge["edge_id"],
                                        "message": explanation})
    if state == "inference" and not operation.get("reasoning"):
        raise ValueError("An inferred edit requires reasoning")
    evidence_id = f"ev-edit-{patch_source['sha256'][:12]}-{index}"
    referenced = next(row for row in spec["sources"] if row["source_id"] == source_id)
    evidence = {"evidence_id": evidence_id, "source_id": source_id, "locator": locator, "status": state,
                "source_version": referenced.get("version") or referenced["sha256"][:16],
                "location_check": "unverified" if state == "unverified_or_missing" else "matched"}
    for key in ("quote", "reasoning"):
        if operation.get(key):
            evidence[key] = operation[key]
    if not any(row["evidence_id"] == evidence_id for row in spec["evidence"]):
        spec["evidence"].append(evidence)
    edge.update(source_id=source_id, evidence_id=evidence_id, evidence_status=state)
    if state == "unverified_or_missing":
        edge["proposed_kind"] = edge["kind"]
        edge["kind"] = "uncertain"
        edge["feedback"] = False
        edge.pop("modification", None)
        spec["uncertainty"].append({
            "code": "EDIT_EDGE_UNVERIFIED", "element_id": edge["edge_id"],
            "message": "The requested relationship revision needs source confirmation.",
        })


def edit_spec(base, patch_path, csv_paths):
    spec = deepcopy(base)
    for csv_path in csv_paths:
        spec = apply_csv(spec, csv_path)
    operations, patch_source, reason = [], None, None
    if patch_path:
        request = read_json(patch_path)
        if not isinstance(request, dict) or not isinstance(request.get("operations"), list):
            raise ValueError("Edit patch must contain an operations list")
        operations, reason = request["operations"], request.get("reason")
        patch_source = fingerprint(patch_path)
        patch_source.update(source_id=f"edit-{patch_source['sha256'][:16]}",
                            path=str(Path(patch_path).resolve()), role="edit_request")
        if not any(row["source_id"] == patch_source["source_id"] for row in spec["sources"]):
            spec["sources"].append(patch_source)
    nodes = {row["entity_id"]: row for row in spec["entities"]}
    edges = {row["edge_id"]: row for row in spec["edges"]}
    seen = set()
    for index, operation in enumerate(operations):
        if not isinstance(operation, dict):
            raise ValueError(f"Invalid operation at index {index}")
        entity_id, edge_id = operation.get("entity_id"), operation.get("edge_id")
        if bool(entity_id) == bool(edge_id) or (entity_id, edge_id) in seen:
            raise ValueError("Each patch operation needs one unique entity_id or edge_id")
        seen.add((entity_id, edge_id))
        if entity_id:
            if set(operation) - {"op", "entity_id", "label", "reason"}:
                raise ValueError(f"Unsupported entity edit field for {entity_id}")
            label = operation.get("label")
            if entity_id not in nodes or not isinstance(label, str) or not label.strip():
                raise ValueError(f"Invalid entity or label for {entity_id}")
            node = nodes[entity_id]
            if label.strip() != node["label"]:
                node.setdefault("source_label", node["label"])
                node["label"] = label.strip()
            continue
        if edge_id not in edges:
            raise ValueError(f"Unknown edge {edge_id}")
        allowed = {"op", "edge_id", "reverse", "kind", "source", "target", "feedback", "modification",
                   "label", "source_id", "locator", "evidence_status", "quote", "reasoning", "reason"}
        if set(operation) - allowed:
            raise ValueError(f"Unsupported edge edit field for {edge_id}")
        edge = edges[edge_id]
        previous = deepcopy(edge)
        if operation.get("reverse"):
            edge["source"], edge["target"] = edge["target"], edge["source"]
        for key in ("source", "target", "kind", "feedback", "modification", "label"):
            if key in operation:
                edge[key] = operation[key]
        if edge["source"] not in nodes or edge["target"] not in nodes or edge["kind"] not in RELATIONS:
            raise ValueError(f"Invalid edge endpoints or relationship for {edge_id}")
        if edge["kind"] != "modification":
            edge.pop("modification", None)
        elif edge.get("modification") not in {"+P", "Ub", "Ac"}:
            raise ValueError(f"Modification {edge_id} needs a +P, Ub, or Ac badge")
        if any(previous.get(key) != edge.get(key) for key in ("source", "target", "kind", "modification")):
            change_evidence(spec, edge, operation, patch_source, index)
        if edge["kind"] == "uncertain" and edge["evidence_status"] != "unverified_or_missing":
            raise ValueError(f"Uncertain edge {edge_id} requires unverified evidence")
        edge["direction"] = {"binding": "undirected", "uncertain": "unknown"}.get(edge["kind"], "directed")

    spec = plan(spec, previous=base)
    records = []
    for collection, key, fields in (("entities", "entity_id", NODE_FIELDS), ("edges", "edge_id", EDGE_FIELDS)):
        old = {item[key]: item for item in base[collection]}
        for row in spec[collection]:
            changes = {field: {"before": old[row[key]].get(field), "after": row.get(field)}
                       for field in fields if old[row[key]].get(field) != row.get(field)}
            if not changes:
                continue
            record = {"element_id": row[key], key: row[key], "operation": "local_edit",
                      "changes": changes, "before": old[row[key]], "after": row}
            manual = next((item for item in operations if item.get(key) == row[key]), None)
            if manual is not None:
                record["request"] = {"source_id": patch_source["source_id"],
                                     "locator": f"#/operations/{operations.index(manual)}"}
                if manual.get("reason") or reason:
                    record["reason"] = manual.get("reason") or reason
            records.append(record)
    spec.setdefault("change_records", []).extend(records)
    return spec, records


def edit_diff(base, revised, source, output, changes):
    old_ids, new_ids = fragments(source), fragments(output)
    positions = {row["entity_id"]: {key: row[key] for key in GEOMETRY} for row in base["entities"]}
    if revised["compartments"] != base["compartments"]:
        raise ValueError("A local edit moved a protected compartment")
    for row in revised["entities"]:
        if positions[row["entity_id"]] != {key: row[key] for key in GEOMETRY}:
            raise ValueError(f"Local edit changed protected coordinates for {row['entity_id']}")
    preserved = sorted(key for key in old_ids.keys() & new_ids.keys() if old_ids[key] == new_ids[key])
    if "layer-compartments" not in preserved:
        raise ValueError("Local edit changed the protected compartment layer")
    return {
        "baseline_sha256": digest(source), "edited_sha256": digest(output),
        "preserved_ids": preserved,
        "changed_ids": sorted(key for key in old_ids.keys() & new_ids.keys() if old_ids[key] != new_ids[key]),
        "added_ids": sorted(new_ids.keys() - old_ids.keys()), "removed_ids": sorted(old_ids.keys() - new_ids.keys()),
        "preserved_entity_geometry": positions, "protected_compartment_layer": "layer-compartments",
        "changes": changes,
    }
