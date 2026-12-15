"""Check the biological model and the geometry and semantics of saved artifacts."""

import math
from pathlib import Path
import re
import xml.etree.ElementTree as ET

from contract import (CORE, ID, artifact_errors, as_schema, by_id, fingerprint, local_path,
                      read_json, schema_errors, svg_xml)
from external import replay
from drawing import export_pdf, png_dimensions, render_drawio, render_svg
from layout import compartment_kind, number, text_width, wrap_text


EVIDENCE_STATES = {"observed_fact", "inference", "unverified_or_missing"}
ENTITY_KINDS = {"gene", "protein", "complex", "metabolite", "small_molecule", "cell_type", "placeholder"}
RELATIONS = {"activation", "inhibition", "modification", "binding", "transport", "uncertain"}
GEOMETRY = ("x", "y", "width", "height")
SVG_GROUPS = ("layer-background", "layer-compartments", "layer-edges", "layer-entities", "layer-legend")


def index(items, key, issues):
    result = {}
    for item in items:
        identity = item.get(key)
        if not isinstance(identity, str) or not ID.fullmatch(identity) or identity in result:
            issues.append(f"SPEC_ID: invalid or duplicate {key} {identity!r}")
        else:
            result[identity] = item
    return result


def bounds(item):
    x, y, w, h = (number(item, key) for key in GEOMETRY)
    if None in (x, y, w, h) or w <= 0 or h <= 0:
        return None
    return x, y, x + w, y + h


def contains(frame, box, margin=0):
    return (frame[0] - margin <= box[0] <= box[2] <= frame[2] + margin and
            frame[1] - margin <= box[1] <= box[3] <= frame[3] + margin)


def overlap(box, other):
    return max(box[0], other[0]) < min(box[2], other[2]) and max(box[1], other[1]) < min(box[3], other[3])


def touches(point, box):
    if not contains(box, (*point, *point), .02):
        return False
    x, y = point
    return any(abs(value - perimeter) < .02 for value, perimeter in
               ((x, box[0]), (x, box[2]), (y, box[1]), (y, box[3])))


def crosses(route, band, boundary):
    left, _, right, _ = band
    for (x, y), (u, v) in zip(route, route[1:]):
        if y != v and min(y, v) <= boundary <= max(y, v):
            crossing = x + (u - x) * (boundary - y) / (v - y)
            if left < crossing < right:
                return True
    return False


def data_issues(item, identity, fields, evidence):
    issues = []
    sources = item.get("data_sources", {})
    for field in fields:
        if item.get(field) is None:
            continue
        anchor = sources.get(field, {})
        proof = evidence.get(anchor.get("evidence_id"), {})
        if (proof.get("field") != field or proof.get("value") != item[field] or
                not all(anchor.get(key) and anchor[key] == proof.get(key)
                        for key in ("source_id", "locator", "source_version"))):
            issues.append(f"DATA_PROVENANCE: {identity}.{field} lacks matching source evidence")
    return issues


def source_file_issues(sources):
    versions = {}
    for source in sources:
        path = source.get("path")
        if isinstance(path, str):
            versions.setdefault(path, []).append(source)
    issues = []
    for path, records in versions.items():
        if Path(path).is_file():
            actual = fingerprint(path)
            if not any(actual == {key: record.get(key) for key in actual} for record in records):
                issues.append(f"SOURCE_FINGERPRINT: no saved version matches current original {path}")
    return issues


def verify_model(spec):
    issues = []
    collections = ("entities", "edges", "compartments", "evidence", "sources", "uncertainty", "change_records")
    for name in collections:
        items = spec.get(name)
        if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
            issues.append(f"SPEC_COLLECTION: {name} must be a list of objects")
    if issues:
        return issues
    if not spec["entities"]:
        issues.append("SPEC_ENTITIES: no source-grounded drawable entities")
    source_map = index(spec["sources"], "source_id", issues)
    evidence = index(spec["evidence"], "evidence_id", issues)
    compartments = index(spec["compartments"], "compartment_id", issues)
    entities = index(spec["entities"], "entity_id", issues)
    edges = index(spec["edges"], "edge_id", issues)
    for identity, source in source_map.items():
        if not isinstance(source.get("bytes"), int) or not re.fullmatch(r"[0-9a-f]{64}", source.get("sha256") or ""):
            issues.append(f"SOURCE: missing fingerprint for {identity}")
    for identity, record in evidence.items():
        state = record.get("status")
        if state not in EVIDENCE_STATES or (state != "unverified_or_missing" and
                                            (record.get("source_id") not in source_map or not record.get("locator"))):
            issues.append(f"EVIDENCE: invalid state or broken source locator for {identity}")
        if state == "inference" and not record.get("reasoning"):
            issues.append(f"EVIDENCE: inference has no rationale for {identity}")
    canvas = spec.get("canvas", {})
    width, height = number(canvas, "width"), number(canvas, "height")
    if not width or not height or width < 0 or height < 0:
        return issues + ["CANVAS: missing positive dimensions"]
    frame = (0, 0, width, height)
    band_boxes, entity_boxes = {}, {}
    membranes = []
    for identity, band in compartments.items():
        box = bounds(band)
        if box is None or not contains(frame, box):
            issues.append(f"COMPARTMENT: invalid geometry {identity}")
            continue
        band_boxes[identity] = box
        if compartment_kind(band) in {"plasma_membrane", "nucleus"}:
            lines = band.get("membrane_lines", [])
            if (not isinstance(lines, list) or len(lines) != 2 or
                any(not isinstance(value, (int, float)) for value in lines) or
                not box[1] <= lines[0] < lines[1] <= box[3]):
                issues.append(f"MEMBRANE_LINES: invalid boundary {identity}")
            else:
                membranes.append((identity, compartment_kind(band), box, lines))

    for identity, entity in entities.items():
        label, kind = entity.get("label"), entity.get("kind")
        place = entity.get("compartment_id")
        box, band = bounds(entity), band_boxes.get(place)
        if not isinstance(label, str) or not label.strip() or kind not in ENTITY_KINDS:
            issues.append(f"ENTITY_KIND: invalid kind or label for {identity}")
        if entity.get("evidence_id") not in evidence or (
                kind != "placeholder" and entity.get("source_id") not in source_map):
            issues.append(f"ENTITY_EVIDENCE: missing source or evidence for {identity}")
        elif entity.get("source_id") != evidence[entity["evidence_id"]].get("source_id"):
            issues.append(f"ENTITY_EVIDENCE: source and anchor disagree for {identity}")
        if kind in {"gene", "protein"} and not entity.get("official_symbol") and not any(
                issue.get("entity_id", issue.get("element_id")) == identity for issue in spec["uncertainty"]):
            issues.append(f"ENTITY_SYMBOL: {identity} needs a recorded name or symbol status")
        if box is None or band is None or not contains(frame, box):
            issues.append(f"ENTITY_POSITION: invalid compartment or geometry for {identity}")
            continue
        entity_boxes[identity] = box
        band_kind = compartment_kind(compartments[place])
        if entity.get("transmembrane"):
            lines = compartments[place].get("membrane_lines", [])
            if (band_kind != "plasma_membrane" or len(lines) != 2 or
                    not (box[1] < lines[0] < lines[1] < box[3]) or
                    not (band[0] <= box[0] < box[2] <= band[2])):
                issues.append(f"RECEPTOR_BOUNDARY: {identity} must span both plasma membrane lines")
        elif not contains(band, box, .02):
            issues.append(f"ENTITY_POSITION: {identity} leaves compartment {place}")
        for field, normalized in (("log2FC", False), ("p_val", True)):
            if field in entity and entity[field] is not None:
                value = number(entity, field)
                if value is None or (normalized and not 0 <= value <= 1):
                    issues.append(f"DATA_ENCODING: invalid {field} for {identity}")
        issues.extend(data_issues(entity, identity, ("log2FC", "p_val"), evidence))
        members = entity.get("members", [])
        if kind == "complex" and any(member not in entities or member == identity for member in members):
            issues.append(f"COMPLEX: unknown or recursive member of {identity}")
        if isinstance(label, str):
            text_lines = wrap_text(label, 16, box[2] - box[0] - 24)
            member_labels = "  ·  ".join(entities[member]["label"] for member in members
                                         if member in entities)
            member_lines = wrap_text(member_labels, 11, box[2] - box[0] - 24)
            if (len(text_lines) * 18 + len(member_lines) * 15 + 10 > box[3] - box[1] or
                    any(text_width(line, 16) > box[2] - box[0] - 20 for line in text_lines)):
                issues.append(f"ENTITY_LABEL_FIT: label for {identity} exceeds fixed geometry")

    visible = list(entity_boxes.items())
    for index_, (identity, box) in enumerate(visible):
        for peer_id, peer in visible[index_ + 1:]:
            if overlap(box, peer):
                issues.append(f"ENTITY_OVERLAP: {identity} overlaps {peer_id}")

    for identity, edge in edges.items():
        source, target, kind = edge.get("source"), edge.get("target"), edge.get("kind")
        evidence_id, state = edge.get("evidence_id"), edge.get("evidence_status")
        if kind not in RELATIONS:
            issues.append(f"EDGE_KIND: invalid relationship {identity}")
        if state not in EVIDENCE_STATES or evidence_id not in evidence or evidence[evidence_id].get("status") != state:
            issues.append(f"EDGE_EVIDENCE: inconsistent evidence for {identity}")
        elif edge.get("source_id") != evidence[evidence_id].get("source_id"):
            issues.append(f"EDGE_EVIDENCE: source and anchor disagree for {identity}")
        if (kind == "uncertain") != (state == "unverified_or_missing"):
            issues.append(f"EDGE_UNCERTAINTY: {identity} must use the uncertain style for unresolved evidence")
        expected_direction = {"uncertain": "unknown", "binding": "undirected"}.get(kind, "directed")
        if edge.get("direction") != expected_direction:
            issues.append(f"EDGE_DIRECTION: direction and relationship disagree for {identity}")
        if kind == "modification" and edge.get("modification") not in {"+P", "Ub", "Ac"}:
            issues.append(f"MODIFICATION_BADGE: missing supported badge for {identity}")
        if edge.get("confidence") is not None and (
                number(edge, "confidence") is None or not 0 <= edge["confidence"] <= 1):
            issues.append(f"DATA_ENCODING: confidence outside [0,1] for {identity}")
        issues.extend(data_issues(edge, identity, ("confidence",), evidence))
        if source not in entity_boxes or target not in entity_boxes:
            issues.append(f"EDGE_TERMINALS: {identity} has an invalid endpoint")
            continue
        route = edge.get("route")
        if (not isinstance(route, list) or len(route) < 2 or
            any(not isinstance(point, list) or len(point) != 2 or
                any(not isinstance(coordinate, (int, float)) or isinstance(coordinate, bool) or
                    not math.isfinite(coordinate) for coordinate in point) or
                not contains(frame, (*point, *point)) for point in route)):
            issues.append(f"EDGE_ROUTE: invalid geometry for {identity}")
            continue
        if not touches(route[0], entity_boxes[source]) or not touches(route[-1], entity_boxes[target]):
            issues.append(f"EDGE_TERMINALS: {identity} route is detached or reversed")
        for (x, y), (u, v) in zip(route, route[1:]):
            if (x == u) == (y == v):
                issues.append(f"EDGE_ROUTE: {identity} has a zero-length or diagonal segment")
                continue
            for peer, (left, top, right, bottom) in visible:
                if peer in (source, target):
                    continue
                vertical = x == u and left < x < right and min(y, v) < bottom and max(y, v) > top
                horizontal = y == v and top < y < bottom and min(x, u) < right and max(x, u) > left
                if vertical or horizontal:
                    issues.append(f"EDGE_OBSTRUCTION: {identity} intersects {peer}")
        groups = {entities[item]["compartment_id"] for item in (source, target)}
        exterior = [group for group in groups if compartment_kind(compartments[group]) == "extracellular"]
        if exterior and groups - set(exterior) and kind not in {"uncertain", "transport"}:
            if not any(entities[item].get("transmembrane") for item in (source, target)):
                issues.append(f"PLASMA_TOPOLOGY: {identity} skips a membrane receptor or transport step")
            if kind == "activation" and entities[source].get("transmembrane"):
                issues.append(f"PLASMA_TOPOLOGY: {identity} reverses extracellular ligand to receptor signaling")
        if kind == "transport":
            required = [entry for entry in membranes if
                        (entry[1] == "nucleus" and entry[0] in groups and len(groups) > 1) or
                        (entry[1] == "plasma_membrane" and exterior and groups - set(exterior))]
            # A transporter can itself occupy and bridge the plasma membrane.
            required = [entry for entry in required if not (entry[1] == "plasma_membrane" and
                        any(entities[item].get("transmembrane") for item in (source, target)))]
            if len(groups) < 2 or (required and any(not all(crosses(route, box, y) for y in lines)
                                                    for _, _, box, lines in required)):
                issues.append(f"TRANSPORT_BOUNDARY: {identity} misses a required compartment boundary")
    return issues


def compare_tree(actual, expected):
    if actual.tag != expected.tag or any(actual.get(key) != value for key, value in expected.attrib.items()):
        return False
    if set(actual.attrib) - set(expected.attrib) - {
        key for key in actual.attrib if key.startswith(("data-", "aria-"))
    }:
        return False
    if (actual.text or "").strip() != (expected.text or "").strip() or len(actual) != len(expected):
        return False
    return all(compare_tree(a, b) for a, b in zip(actual, expected))


def svg_errors(actual, expected):
    issues = []
    actual_ids, expected_ids = by_id(actual), by_id(expected)
    if actual.tag != expected.tag or any(actual.get(key) != value for key, value in expected.attrib.items()):
        issues.append("SVG_CANVAS: SVG root, viewBox or dimensions differ from spec")
    if any(actual.get(key) is not None for key in ("style", "display", "visibility", "opacity", "transform")):
        issues.append("SVG_CANVAS: root visibility or transform overrides generated geometry")
    if tuple(item.get("id") for item in actual if item.get("id") in SVG_GROUPS) != SVG_GROUPS:
        issues.append("SVG_LAYER: managed layer stacking order differs")
    for element_id, items in actual_ids.items():
        if len(items) != 1:
            issues.append(f"SVG_ID: duplicate {element_id}")
    for layer_name in SVG_GROUPS:
        original, reference = actual_ids.get(layer_name, []), expected_ids.get(layer_name, [])
        if len(original) != 1 or len(reference) != 1 or original[0] not in list(actual):
            issues.append(f"SVG_LAYER: missing top-level {layer_name}")
            continue
        left, right = original[0], reference[0]
        if any(left.get(key) != value for key, value in right.attrib.items()) or any(
                key in left.attrib and key not in right.attrib
                for key in ("display", "visibility", "opacity", "style", "transform", "clip-path", "mask")):
            issues.append(f"SVG_LAYER: modified attributes for {layer_name}")
        if layer_name in {"layer-compartments", "layer-legend", "layer-background"}:
            if not compare_tree(left, right):
                kind = {"layer-compartments": "COMPARTMENT", "layer-legend": "LEGEND",
                        "layer-background": "BACKGROUND"}[layer_name]
                issues.append(f"SVG_{kind}: geometry or data mapping differs from specification")
            continue
        kind = "ENTITY" if layer_name.endswith("entities") else "EDGE"
        for element in right:
            key = element.get("id")
            candidates = actual_ids.get(key, [])
            if len(candidates) != 1 or candidates[0] not in list(left) or not compare_tree(candidates[0], element):
                issues.append(f"SVG_{kind}: {key} has wrong style, data, text, terminal or geometry")
    for item in actual.iter():
        tag = item.tag.rsplit("}", 1)[-1]
        if tag in {"script", "foreignObject", "style", "animate", "animateTransform"} or any(
                key.rsplit("}", 1)[-1].startswith("on") or
                (key.rsplit("}", 1)[-1] == "href" and not value.startswith("#"))
                for key, value in item.attrib.items()):
            issues.append(f"SVG_CONTENT: unsupported active or external {tag}")
    return issues


def drawio_errors(actual, expected):
    issues = []
    actual_ids, expected_ids = by_id(actual), by_id(expected)
    for key, originals in expected_ids.items():
        copies = actual_ids.get(key, [])
        if len(copies) != 1 or len(originals) != 1:
            issues.append(f"DRAWIO_ID: missing or duplicated cell {key}")
        elif not compare_tree(copies[0], originals[0]):
            issues.append(f"DRAWIO_{'EDGE' if key.startswith('edge-') else 'CELL'}: changed managed cell {key}")
    edge_ids = {cell.get("id") for cell in expected.iter("mxCell") if cell.get("edge") == "1"}
    vertices = {cell.get("id") for cell in actual.iter("mxCell") if cell.get("vertex") == "1"}
    seen_edges = set()
    for cell in actual.iter("mxCell"):
        if cell.get("edge") == "1":
            key = cell.get("id")
            seen_edges.add(key)
            if (key not in edge_ids or not all(end in cell.attrib and cell.get(end) in vertices
                                               for end in ("source", "target"))):
                issues.append(f"DRAWIO_EDGE: invalid or unattached edge {key}")
    if seen_edges != edge_ids:
        issues.append("DRAWIO_EDGE: connection inventory differs from the pathway")
    return issues


def verify(out, case=None):
    issues = []
    external = not (out / "spec.json").exists() and (out / "external.json").is_file()
    spec_name = "external.json" if external else "spec.json"
    svg_name, pdf_name = ("figure.svg","figure.pdf") if external else ("pathway.svg","pathway.pdf")
    result, spec = read_json(out / "result.json"), read_json(out / spec_name)
    if not isinstance(result, dict) or not isinstance(spec, dict):
        return ["CONTRACT: result and spec must be objects"]
    if CORE - result.keys():
        issues.append(f"CONTRACT: missing required fields {', '.join(sorted(CORE - result.keys()))}")
    status = result.get("status")
    if status not in {"success", "partial", "failed"}:
        issues.append("CONTRACT: invalid result status")
    if (status == "success") == bool(result.get("uncertainty")):
        issues.append("CONTRACT: status and recorded uncertainty disagree")
    if not isinstance(result.get("case_id"), str) or result["case_id"] != spec.get("case_id"):
        issues.append("CONTRACT: case_id differs from the source specification")
    for key in ("sources", "change_records"):
        if not isinstance(result.get(key), list) or result[key] != spec.get(key):
            issues.append(f"CONTRACT: {key} missing or differs from the source specification")
    if not isinstance(result.get("uncertainty"), list) or any(
            item not in result.get("uncertainty", []) for item in spec.get("uncertainty", [])):
        issues.append("CONTRACT: uncertainty missing or drops model uncertainty")
    contract = spec.get("output_contract", {})
    if case is not None:
        if result.get("case_id") != case.get("case_id") or contract != case.get("output_contract", {}):
            issues.append("CONTRACT: supplied case ID or output_contract differs from the saved specification")
        contract = case.get("output_contract", {})
    schema = as_schema(contract)
    strict = schema.get("additionalProperties") is False
    issues.extend("CONTRACT: " + message for message in schema_errors(result, schema))
    issues.extend("CONTRACT: " + message for message in artifact_errors(contract, result, out))
    for key, spec_key in (("entities", "entities"), ("edges", "edges"), ("compartments", "compartments"),
                          ("evidence_map", "evidence"), ("data_mapping", "data_mapping")):
        if key not in result and strict and key not in schema["properties"]:
            continue
        reference = spec.get(spec_key)
        if key == "evidence_map" and isinstance(result.get(key), dict):
            reference = {item["evidence_id"]: item for item in reference}
        if result.get(key) != reference:
            issues.append(f"RESULT_INVENTORY: {key} differs from editable specification")
    if external:
        replay(out, spec)
    else:
        issues.extend(verify_model(spec))
    issues.extend(source_file_issues(spec.get("sources", [])))

    manifest = result.get("artifact_manifest")
    if manifest is None and strict and "artifact_manifest" not in schema["properties"]:
        manifest = read_json(out / "artifact_manifest.json")
    if not isinstance(manifest, dict):
        issues.append("ARTIFACT_MANIFEST: missing manifest")
        manifest = {}
    required = ["original.svg","request.json"] if external else ["pathway.drawio"]
    for name in (spec_name, svg_name, pdf_name, "render_report.json", *required):
        if name not in manifest:
            issues.append(f"ARTIFACT_MANIFEST: missing {name}")
    for name, entry in manifest.items():
        try:
            if fingerprint(local_path(out, name)) != entry:
                issues.append(f"ARTIFACT_HASH: changed {name}")
        except (OSError, ValueError) as error:
            issues.append(f"ARTIFACT_FILE: {error}")
    if status == "failed":
        issues.append("RESULT_FAILED: run did not complete")
    if not external:
        try:
            actual = svg_xml((out / "pathway.svg").read_bytes())
            issues.extend(svg_errors(actual, svg_xml(render_svg(spec).encode())))
        except (OSError, ValueError, KeyError, TypeError, ET.ParseError) as error:
            issues.append(f"SVG_READ: {error}")
        try:
            actual = svg_xml((out / "pathway.drawio").read_bytes())
            issues.extend(drawio_errors(actual, svg_xml(render_drawio(spec).encode())))
        except (OSError, ValueError, KeyError, TypeError, ET.ParseError) as error:
            issues.append(f"DRAWIO_READ: {error}")
    try:
        pdf = (out / pdf_name).read_bytes()
        if not (pdf.startswith(b"%PDF-") and b"/MediaBox" in pdf and b"/Subtype /Image" not in pdf
                and b"startxref" in pdf and pdf.rstrip().endswith(b"%%EOF")):
            issues.append("PDF_VECTOR: invalid or raster-only PDF")
        elif pdf != export_pdf(spec, (out / svg_name).read_bytes()):
            issues.append("PDF_VECTOR: PDF differs from the current editable SVG")
        report = read_json(out / "render_report.json")
        if (not strict or "render_report" in schema["properties"]) and result.get("render_report") != report:
            issues.append("RENDER_REPORT: result and saved report disagree")
        canvas = spec["canvas"]
        size = [canvas["width"],canvas["height"]]
        media = re.search(rb"/MediaBox\s*\[0 0 ([.\d]+) ([.\d]+)\]", pdf)
        if not media or any(abs(float(a)-b*.75) > .001 for a,b in zip(media.groups(),size)):
            issues.append("PDF_SIZE: MediaBox differs from canvas")
        for name in (pdf_name, "preview.png"):
            if report.get("export_hashes",{}).get(name) != manifest.get(name):
                issues.append(f"EXPORT_HASH: {name} differs from saved export fingerprint")
        if any(not any(item.get("message") == msg for item in result["uncertainty"])
               for msg in report["uncertainty"]):
            issues.append("RENDER_REPORT: missing export uncertainty")
        if "preview.png" in manifest:
            dimensions = png_dimensions(out / "preview.png")
            expected = [math.ceil(value * report["target_dpi"]/96) for value in size]
            if any(abs(a-b)>1 for a,b in zip(dimensions, expected)):
                issues.append("PNG_SIZE: pixel dimensions differ from canvas and DPI")
            if list(dimensions) != report.get("preview", {}).get("dimensions_px"):
                issues.append("PNG_PREVIEW: decoded dimensions differ from the render report")
        elif (status == "success" or report["preview"].get("renderer") or (out/"preview.png").exists()
              or report["preview"]["checks"]["png"]["status"] != "skipped"):
            issues.append("PNG_PREVIEW: missing or blank real preview")
    except (OSError, ValueError, ET.ParseError) as error:
        issues.append(f"EXPORT_READ: {error}")
    if "edit_diff.json" in manifest:
        diff = read_json(out / "edit_diff.json")
        positions = {row["entity_id"]: {key: row[key] for key in GEOMETRY} for row in spec["entities"]}
        if (diff.get("edited_sha256") != manifest.get("pathway.svg", {}).get("sha256") or
                diff.get("preserved_entity_geometry") != positions or
                "layer-compartments" not in diff.get("preserved_ids", [])):
            issues.append("EDIT_INTEGRITY: preserved source proof inconsistent with current SVG or spec")
        if not all(row in result.get("change_records", []) for row in diff.get("changes", [])):
            issues.append("EDIT_INTEGRITY: edit changes missing from result")
    return issues
