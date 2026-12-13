"""Source-preserving edits on a pathway specification and its layered SVG."""

from copy import deepcopy
import hashlib
import re
from xml.sax.saxutils import escape, quoteattr, unescape
from pathlib import Path
import xml.etree.ElementTree as ET

from contract import by_id, fingerprint, read_json, svg_locations, svg_xml
from drawing import render_svg
from layout import plan
from model import apply_csv, check_locator, check_names, check_conflicts, _data_mapping


RELATIONS = {"activation", "inhibition", "binding", "modification", "transport", "uncertain"}
EVIDENCE_STATES = {"observed_fact", "inference", "unverified_or_missing"}
GEOMETRY = ("x", "y", "width", "height")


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
    groups.extend("compartment-"+b["compartment_id"] for b in original["compartments"])
    patches = []
    for layer, collection, key, prefix in (("layer-edges","edges","edge_id","edge-"),
                                            ("layer-entities","entities","entity_id","entity-")):
        added = []
        for row in updated[collection]:
            name = prefix+row[key]
            if name not in spans[0]:
                if name in spans[2]:
                    raise ValueError("SVG ID collision "+name)
                a,b = spans[1][name]
                added.append(new[a:b])
        if added:
            a,b = spans[2][layer]
            body = b"\n".join(added)
            if source[b-2:b] == b"/>":
                patches.append((b-2,b,b">"+body+b"</g>"))
            else:
                end = source.rindex(b"</",a,b)
                patches.append((end,end,body))
    for group in groups:
        if group not in spans[0] and group not in spans[1]:
            continue
        if group in spans[0] and group not in spans[1]:
            patches.append((*spans[2][group], b""))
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


def change_evidence(spec, item, operation, patch_source, index):
    entity = "entity_id" in item
    identity = item.get("entity_id") or item["edge_id"]
    state = operation.get("evidence_status", "observed_fact")
    if state not in EVIDENCE_STATES:
        raise ValueError(f"Invalid edge evidence status: {state}")
    if item["kind"] == "uncertain":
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
            spec["uncertainty"].append({"code": "EDIT_LOCATOR", "element_id": identity,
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
    item.update(source_id=source_id, evidence_id=evidence_id, evidence_status=state)
    if state == "unverified_or_missing":
        if entity:
            spec["uncertainty"].append({"code":"EDIT_ENTITY_UNVERIFIED", "entity_id":identity,
                                        "message":"Check revised entity source"})
            return
        item["proposed_kind"] = item["kind"]
        item["kind"] = "uncertain"
        item["feedback"] = False
        item.pop("modification", None)
        spec["uncertainty"].append({
            "code": "EDIT_EDGE_UNVERIFIED", "element_id": identity,
            "message": "The requested relationship revision needs source confirmation.",
        })


def edit_spec(base, patch_path, csv_paths):
    spec = deepcopy(base)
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
    bands = {row["compartment_id"]:row for row in spec["compartments"]}
    for index, operation in enumerate(operations):
        op = operation.get("op", "rename_entity" if "entity_id" in operation else "update_edge")
        if op in ("add_entity","add_edge"):
            operation = {**operation, **operation.get(op[4:], {})}
            operation.pop(op[4:], None)
        if "evidence" in operation:
            operation = dict(operation)
            evidence = dict(operation.pop("evidence"))
            if "status" in evidence:
                evidence["evidence_status"] = evidence.pop("status")
            operation.update(evidence)
        entity_id, edge_id = operation.get("entity_id"), operation.get("edge_id")
        if op == "rename_compartment":
            label = operation["label"].strip()
            if not label:
                raise ValueError("Empty compartment label")
            bands[operation["compartment_id"]]["label"] = label
            continue
        if op in ("remove_edge","remove_entity"):
            (edges if op=="remove_edge" else nodes).pop(edge_id if op=="remove_edge" else entity_id)
            continue
        if op in ("rename_entity","update_entity","add_entity"):
            fields = {"label","aliases","role","state","species","official_symbol","members",
                      "naming_authority","official_id","accession","attributes"}
            if op == "add_entity":
                if not entity_id or entity_id in nodes or operation["compartment_id"] not in bands:
                    raise ValueError("Invalid new entity ID or compartment")
                fields.update(("kind","compartment_id","transmembrane"))
                nodes[entity_id] = dict(entity_id=entity_id, members=[], aliases=[], official_symbol=None,
                                        species=None, transmembrane=False)
            if set(operation)-fields-{"op","entity_id","reason","source_id","locator","quote","evidence_status","reasoning"}:
                raise ValueError("Unsupported entity field")
            node = nodes[entity_id]
            if "label" in operation and node.get("label"):
                node.setdefault("source_label",node["label"])
            node.update({k:operation[k] for k in fields if k in operation})
            if not node.get("label","").strip() or not isinstance(node["aliases"],list):
                raise ValueError("Invalid label or aliases")
            if op == "rename_entity" and not operation.get("label"):
                raise ValueError("rename_entity needs a label")
            if op == "add_entity" or "locator" in operation or (
                    op == "update_entity" and {"species","official_symbol","members"}.intersection(operation)):
                change_evidence(spec,node,operation,patch_source,index)
            if (node["kind"] in ("gene","protein","complex","cell_type") and not node.get("species")) or (
                    node["kind"] in ("gene","protein") and not node.get("official_symbol")):
                spec["uncertainty"].append({"code":"EDIT_NAME","entity_id":entity_id,"message":"Check symbol/species"})
            continue
        if op == "add_edge":
            if not edge_id or edge_id in edges:
                raise ValueError("Invalid new edge ID")
            edges[edge_id] = {"edge_id":edge_id,"feedback":False}
        elif op != "update_edge":
            raise ValueError("Unknown operation "+op)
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
        if "locator" in operation or any(previous.get(key) != edge.get(key) for key in ("source", "target", "kind", "modification")):
            edge.pop("documented_association", None)
            change_evidence(spec, edge, operation, patch_source, index)
        if edge["kind"] == "uncertain" and not edge.get("documented_association") and edge["evidence_status"] != "unverified_or_missing":
            raise ValueError(f"Uncertain edge {edge_id} requires unverified evidence")
        edge["direction"] = {"binding": "undirected", "uncertain": "unknown"}.get(edge["kind"], "directed")

    spec.update(entities=list(nodes.values()), edges=list(edges.values()))
    if any(edge[k] not in nodes for edge in edges.values() for k in ("source","target")):
        raise ValueError("Remove associated edges before removing their entity")
    check_names(spec)
    check_conflicts(spec)
    _data_mapping(spec)
    if csv_paths:
        spec = apply_csv(spec, csv_paths)
    spec = plan(spec, previous=base)
    records = []
    for collection,key in (("entities","entity_id"),("edges","edge_id"),("compartments","compartment_id")):
        old = {item[key]: item for item in base[collection]}
        new = {item[key]: item for item in spec[collection]}
        for identity in sorted(old.keys() | new.keys()):
            before, after = old.get(identity,{}), new.get(identity,{})
            changes = {k:{"before":before.get(k),"after":after.get(k)}
                       for k in sorted(before.keys() | after.keys()) if before.get(k)!=after.get(k)}
            if not changes:
                continue
            row = after or before
            record = {"element_id":identity,key:identity,"operation":"local_edit",
                      "changes":changes,"before":before,"after":after}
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
    retained = {r["entity_id"] for r in revised["entities"]}
    positions = {k:v for k,v in positions.items() if k in retained}
    titles = revised["compartments"] != base["compartments"]
    if [dict(b,label="") for b in revised["compartments"]] != [dict(b,label="") for b in base["compartments"]]:
        raise ValueError("A local edit moved a protected compartment")
    for row in revised["entities"]:
        if row["entity_id"] in positions and positions[row["entity_id"]] != {key: row[key] for key in GEOMETRY}:
            raise ValueError(f"Local edit changed protected coordinates for {row['entity_id']}")
    preserved = sorted(key for key in old_ids.keys() & new_ids.keys() if old_ids[key] == new_ids[key])
    if not titles and "layer-compartments" not in preserved:
        raise ValueError("Local edit changed the protected compartment layer")
    return {
        "baseline_sha256": digest(source), "edited_sha256": digest(output),
        "preserved_ids": preserved,
        "changed_ids": sorted(key for key in old_ids.keys() & new_ids.keys() if old_ids[key] != new_ids[key]),
        "added_ids": sorted(new_ids.keys() - old_ids.keys()), "removed_ids": sorted(old_ids.keys() - new_ids.keys()),
        "preserved_entity_geometry": positions, "protected_compartment_layer": "layer-compartments", "titles_updated":titles,
        "changes": changes,
    }


OPEN_TAG = re.compile(rb"""<(?:"[^"]*"|'[^']*'|[^>"'])*>""")
ATTRIBUTE = re.compile(rb"""([^\s=<>/]+)\s*=\s*("[^"]*"|'[^']*')""")


def external_patch(source, request):
    """Splice only selected byte ranges. Re-index after each operation."""
    operations = request.get("svg_edits", request.get("operations"))
    if not isinstance(operations, list) or not operations:
        raise ValueError("A nonempty svg_edits list is required")
    output = source
    for operation in operations:
        key, op = operation["id"], operation["op"]
        a, b = svg_locations(output)[key]
        tag = OPEN_TAG.match(output, a)
        if op == "remove_element":
            output = output[:a]+output[b:]
            continue
        if op == "replace_text":
            value = escape(operation.get("text", operation.get("value"))).encode()
            if tag.group().endswith(b"/>"):
                name = re.match(rb"<([^\s/>]+)", tag.group())[1]
                output = output[:tag.end()-2]+b">"+value+b"</"+name+b">"+output[b:]
            else:
                end = output.rindex(b"</",a,b)
                if b"<" in output[tag.end():end]:
                    raise ValueError("Select a leaf text/tspan ID to preserve child markup")
                output = output[:tag.end()]+value+output[end:]
            continue
        if op == "set_attr":
            attrs = {operation.get("attr",operation.get("name")):operation["value"]}
        elif op == "recolor":
            attrs = {name:operation[name] for name in ("stroke","fill") if name in operation}
            if not attrs:
                attrs = {operation.get("attr","fill"):operation.get("color",operation.get("value"))}
        else:
            raise ValueError("Unknown SVG edit "+op)
        opening = tag.group()
        for name,value in attrs.items():
            if not re.fullmatch(r"[A-Za-z_][\w.:-]*",name) or name=="id" or value is None:
                raise ValueError("Invalid attribute name or value")
            encoded = quoteattr(str(value)).encode()
            inline = next((m for m in ATTRIBUTE.finditer(opening) if m[1]==b"style"), None)
            if inline and name != "style":
                body = unescape(inline[2][1:-1].decode(), {"&quot;":'"', "&apos;":"'"})
                pattern = r"(^|;)\s*"+re.escape(name)+r"\s*:[^;]*"
                body,count = re.subn(pattern,lambda m:m[1]+name+":"+str(value),body)
                if count:
                    opening = opening[:inline.start(2)]+quoteattr(body).encode()+opening[inline.end(2):]
                    continue
            match = next((m for m in ATTRIBUTE.finditer(opening) if m[1]==name.encode()), None)
            if match:
                opening = opening[:match.start(2)]+encoded+opening[match.end(2):]
            else:
                pos = -2 if opening.endswith(b"/>") else -1
                opening = opening[:pos]+b" "+name.encode()+b"="+encoded+opening[pos:]
        output = output[:a]+opening+output[tag.end():]
    before, after = fragments(source), fragments(output)
    return output, {"baseline_sha256":digest(source),"edited_sha256":digest(output),
                    "preserved_ids":sorted(k for k in before if before[k]==after.get(k)),
                    "changed_ids":sorted(k for k in before if before[k]!=after.get(k)),
                    "removed_ids":sorted(before.keys()-after.keys()),"changes":operations}
