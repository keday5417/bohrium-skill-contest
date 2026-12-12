"""Check the final presentation and evidence against the case, plan, and snapshot."""

from collections import Counter
import csv
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import json
import math
from pathlib import Path
import posixpath
import re
import struct
import unicodedata
import xml.etree.ElementTree as ET
from zipfile import BadZipFile, ZipFile

from contract import required_artifacts, validate_contract
from opc import Deck, Package
from editor import _walk_shapes


NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "c": "http://schemas.openxmlformats.org/drawingml/2006/chart",
    "s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
    "ct": "http://schemas.openxmlformats.org/package/2006/content-types",
}
REQUIRED = {"case_id", "status", "sources", "uncertainty", "change_records"}
FORBIDDEN_FIELD = "unit" + "_id"
PT = 12700
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
NUMBERS = re.compile(r"(?<![0-9.])[+\-−]?(?:[0-9]{1,3}(?:[,\u202f][0-9]{3})+|[0-9]+)"
                     r"(?:\.[0-9]+)?(?:[eE][+\-−]?[0-9]+)?%?|"
                     r"(?<![0-9.])[+\-−]?\.[0-9]+(?:[eE][+\-−]?[0-9]+)?%?")
DESIGN_LINKS = {"slideLayout", "slideMaster", "theme", "themeOverride", "notesMaster", "handoutMaster"}
NON_DEPENDENCIES = DESIGN_LINKS | {"slide", "hyperlink"}
READ_ERRORS = (OSError, ValueError, KeyError, AttributeError, RuntimeError, OverflowError,
               TypeError, IndexError, BadZipFile, ET.ParseError, struct.error, csv.Error)


def _q(name):
    prefix, local = name.split(":", 1)
    return f"{{{NS[prefix]}}}{local}"


def _digest(path):
    value = sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def _path(value, root, *, contained=True):
    if isinstance(value, dict):
        value = value.get("path")
    if not isinstance(value, (str, Path)) or not str(value):
        raise ValueError("missing artifact path")
    path = (root / value).resolve()
    if contained and path != root and root not in path.parents:
        raise ValueError(f"artifact path escapes output: {value}")
    if not path.is_file():
        raise ValueError(f"file does not exist: {value}")
    return path


def _json_issues(value, where, errors):
    if isinstance(value, str):
        if "\ufffd" in value or any(0xD800 <= ord(ch) <= 0xDFFF for ch in value):
            errors.append(f"{where}: replacement character or invalid Unicode surrogate")
    elif isinstance(value, dict):
        for name, item in value.items():
            if name == FORBIDDEN_FIELD:
                errors.append(f"{where}: prohibited field name")
            _json_issues(name, f"{where} key", errors)
            _json_issues(item, f"{where}.{name}", errors)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _json_issues(item, f"{where}[{index}]", errors)
    elif type(value) is float and not math.isfinite(value):
        errors.append(f"{where}: nonfinite JSON number")
    elif isinstance(value, Decimal) and not value.is_finite():
        errors.append(f"{where}: nonfinite JSON number")


def _json_file(value, root, errors, name):
    data = json.loads(_path(value, root).read_text(encoding="utf-8"))
    _json_issues(data, name, errors)
    return data


def _relationship_source(part):
    if part == "_rels/.rels":
        return ""
    directory, separator, name = part.rpartition("/_rels/")
    if not separator and part.startswith("_rels/"):
        directory, separator, name = "", "_rels/", part.removeprefix("_rels/")
    if not separator or not name.endswith(".rels"):
        raise ValueError(f"Misplaced relationship part: {part}")
    return posixpath.join(directory, name.removesuffix(".rels"))


def _xml_gate(root, name, errors):
    malformed = False
    forbidden = False
    for element in root.iter():
        items = [str(element.tag), *element.attrib.keys(), *element.attrib.values(),
                 element.text or "", element.tail or ""]
        if any("\ufffd" in item for item in items):
            malformed = True
        if any(key.rsplit("}", 1)[-1] == FORBIDDEN_FIELD for key in [str(element.tag), *element.attrib]):
            forbidden = True
        if malformed and forbidden:
            break
    if malformed:
        errors.append(f"{name}: XML contains U+FFFD")
    if forbidden:
        errors.append(f"{name}: prohibited field in XML")


def _package_checks(package, deck, path, errors):
    roots = {}
    with ZipFile(path) as archive:
        manifest = ET.fromstring(archive.read("[Content_Types].xml"))
        if manifest.tag != _q("ct:Types"):
            errors.append("Package has an invalid content-types root")
        keys = {"Default": set(), "Override": set()}
        for item in manifest:
            name = item.tag.rsplit("}", 1)[-1]
            key = item.get("Extension" if name == "Default" else "PartName", "").casefold()
            if name not in keys or not key or not item.get("ContentType") or key in keys[name]:
                errors.append("Package has an invalid or duplicate content type declaration")
            else:
                keys[name].add(key)
        _xml_gate(manifest, "[Content_Types].xml", errors)
    relationships = {}
    for part, value in package.parts.items():
        if part == "[Content_Types].xml":
            continue
        mime = package.types.get(part)
        if not mime:
            errors.append(f"{part}: no content type")
        xml_like = part.lower().endswith((".xml", ".rels", ".svg", ".vml")) or (
            isinstance(mime, str) and (mime.endswith("+xml") or mime.endswith("/xml")))
        if not xml_like:
            continue
        try:
            root = roots[part] = package.root(part)
            _xml_gate(root, part, errors)
            if part.endswith(".rels"):
                if root.tag != _q("rel:Relationships"):
                    errors.append(f"{part}: invalid relationships root")
                source = _relationship_source(part)
                if source and source not in package.parts:
                    errors.append(f"{part}: no source part {source}")
                links = relationships[source] = package.rels(source)
                for key, link in links.items():
                    if not link.external and link.part not in package.parts:
                        errors.append(f"{part}: dangling relationship {key} to {link.part}")
        except READ_ERRORS as exc:
            errors.append(f"{part}: invalid XML or relationships ({exc})")
    rel_prefix = "{" + NS["r"] + "}"
    for part, root in roots.items():
        declared = relationships.get(part, {})
        invalid = {value for element in root.iter() for attr, value in element.attrib.items()
                   if attr.startswith(rel_prefix) and value and value not in declared}
        for value in sorted(invalid):
            errors.append(f"{part}: missing relationship for {value}")
    if len(set(deck.ordered)) != len(deck.ordered):
        errors.append("Presentation lists a slide part multiple times")
    slide_ids = [item.get("presentation_id") for item in deck.records]
    if len(set(slide_ids)) != len(slide_ids):
        errors.append("Presentation has duplicate slide identifiers")
    for part in deck.ordered:
        slide = roots.get(part)
        if slide is None or slide.tag != _q("p:sld") or slide.find("p:cSld/p:spTree", NS) is None:
            errors.append(f"{part}: invalid slide shape tree")
        layouts = package.links(part, "slideLayout")
        if len(layouts) != 1 or next(iter(layouts), None) not in deck.layouts:
            errors.append(f"{part}: no uniquely registered slide layout")
        for notes in package.links(part, "notesSlide"):
            if package.links(notes, "slide") != [part] or len(package.links(notes, "notesMaster")) != 1:
                errors.append(f"{part}: invalid notes and slide relationship")
    return roots


def _relationship_parts(package, source):
    """Find slide-specific dependencies without walking into the master or other slides."""
    stack, seen = [source], set()
    while stack:
        part = stack.pop()
        if part in seen:
            continue
        seen.add(part)
        folder, name = posixpath.split(part)
        rels = posixpath.join(folder, "_rels", name + ".rels")
        if rels in package.parts:
            seen.add(rels)
        for link in package.rels(part).values():
            if not link.external and link.kind not in NON_DEPENDENCIES and link.part in package.parts:
                stack.append(link.part)
    return seen


def _unchanged(original, current, protected, errors, context):
    for part in sorted(protected):
        if original.parts.get(part) != current.parts.get(part):
            errors.append(f"{context}: protected OPC part changed: {part}")
        if original.types.get(part) != current.types.get(part):
            errors.append(f"{context}: protected content type changed: {part}")


def _protection(package, deck, diff, expected, root, errors, checks):
    snapshot = _path(diff.get("snapshot_path"), root)
    if diff.get("snapshot_sha256") != _digest(snapshot):
        errors.append("Edit snapshot SHA-256 mismatch")
    original = Package.read(snapshot)
    baseline = Deck(original)
    design = baseline.design_parts()
    _unchanged(original, package, design, errors, "Master/layout/theme")
    checks["protected_design_parts"] = len(design)
    if diff.get("original_order") != baseline.ordered or diff.get("final_order") != deck.ordered:
        errors.append("Slide diff does not match the physical presentation order")
    rows = diff.get("slides", [])
    physical_rows = {row.get("part") for row in rows if row.get("status") != "inserted_and_deleted"}
    if (physical_rows != set(baseline.ordered) | set(deck.ordered)
            or len(rows) != len({row.get("part") for row in rows})):
        errors.append("Slide diff does not uniquely account for every original and final page")
    old_order = {part: index for index, part in enumerate(baseline.ordered, 1)}
    new_order = {part: index for index, part in enumerate(deck.ordered, 1)}
    old_records = {record["part"]: record for record in baseline.records}
    new_records = {record["part"]: record for record in deck.records}
    allowed = expected.get("allowed_changed_parts")
    edits = {change.get("part") for change in diff.get("change_records", [])
             if change.get("op") not in {"move", "insert"} and change.get("status") in {"applied", "partial"}}
    protected = set()
    checked = set()
    for row in rows:
        part, status = row.get("part"), row.get("status")
        before, after = old_order.get(part), new_order.get(part)
        if row.get("original_slide_number") != before or row.get("new_slide_number") != after:
            errors.append(f"{part}: slide diff positions differ from the physical decks")
        if status not in {"modified", "modified_and_moved", "moved", "unchanged", "inserted", "deleted",
                          "inserted_and_deleted"}:
            errors.append(f"{part}: unexpected diff state {status!r}")
        if status == "inserted" and (before is not None or after is None):
            errors.append(f"{part}: erroneous insertion record")
        if status == "deleted" and (before is None or after is not None):
            errors.append(f"{part}: erroneous deletion record")
        if status == "inserted_and_deleted" and (before is not None or after is not None):
            errors.append(f"{part}: transient slide appears in an original or final deck")
        if status not in {"inserted", "deleted", "inserted_and_deleted"} and (before is None or after is None):
            errors.append(f"{part}: original/final page unexpectedly absent")
        if before is not None and after is not None:
            original_id, final_id = old_records[part].get("presentation_id"), new_records[part].get("presentation_id")
            if original_id != final_id:
                errors.append(f"{part}: edit replaced a stable PowerPoint slide identifier")
        if before is not None and (status in {"unchanged", "moved"} or part not in edits and after is not None
                                   or allowed is not None and part not in allowed and after is not None):
            protected.update(_relationship_parts(original, part))
            checked.add(part)
        if allowed is not None and before is not None and status in {"modified", "modified_and_moved", "deleted"}:
            if part not in allowed:
                errors.append(f"{part}: modified/deleted page lies outside the approved edit scope")
    _unchanged(original, package, protected, errors, "Untouched slide")
    checks["protected_slides"] = sorted(checked)
    checks["protected_slide_dependencies"] = len(protected - checked)
    rollback = diff.get("rollback")
    if not isinstance(rollback, dict) or not rollback:
        errors.append("Slide diff omits its executable rollback information")
    elif rollback.get("snapshot_path") != diff.get("snapshot_path") or rollback.get("sha256") != diff.get("snapshot_sha256"):
        errors.append("Slide diff rollback points to a different snapshot")
    return original, {row.get("part"): row for row in rows}


def _paragraphs(body):
    if body is None:
        return []
    return ["".join("\n" if run.tag == _q("a:br") else run.findtext("a:t", "", NS) for run in para)
            for para in body.findall("a:p", NS)]


def _norm(value):
    return " ".join(str(value).split())


def _text_check(expected, actual, where, errors, *, exact=False):
    if isinstance(expected, str):
        expected = expected.splitlines()
    wanted = [_norm(item) for item in expected if _norm(item)]
    got = [_norm(item) for item in actual if _norm(item)]
    if exact and wanted != got:
        errors.append(f"{where}: text differs from the approved plan")
    elif not exact:
        missing = Counter(wanted) - Counter(got)
        for value, count in missing.items():
            errors.append(f"{where}: missing {count} occurrence(s) of expected text {value[:120]!r}")
    expected_numbers = Counter(token for text in wanted for token in NUMBERS.findall(text))
    actual_numbers = Counter(token for text in got for token in NUMBERS.findall(text))
    if expected_numbers - actual_numbers or exact and actual_numbers - expected_numbers:
        errors.append(f"{where}: numeric lexemes changed (expected {dict(expected_numbers)}, got {dict(actual_numbers)})")
    return sum(expected_numbers.values())


def _shape_tree(root):
    if root is None:
        return []
    tree = root.find("p:cSld/p:spTree", NS)
    return [] if tree is None else list(tree)


def _shape_identity(shape):
    properties = shape.find("./*/p:cNvPr", NS)
    return (properties.get("id"), properties.get("name", "")) if properties is not None else (None, "")


def _slide_text(root):
    return [line for shape in _shape_tree(root) for line in _paragraphs(shape.find("p:txBody", NS))]


def _notes_text(root):
    text = []
    for shape in _shape_tree(root):
        placeholder = shape.find("./*/p:nvPr/p:ph", NS)
        if placeholder is None or placeholder.get("type") == "body":
            text.extend(_paragraphs(shape.find("p:txBody", NS)))
    return text


def _bounds(shape):
    for query in ("p:spPr/a:xfrm", "p:xfrm", "p:grpSpPr/a:xfrm"):
        cross = shape.find(query, NS)
        if cross is None:
            continue
        offset, extent = cross.find("a:off", NS), cross.find("a:ext", NS)
        if offset is not None and extent is not None:
            return [int(offset.get("x", 0)), int(offset.get("y", 0)),
                    int(extent.get("cx", 0)), int(extent.get("cy", 0))]
    return None


def _match_placeholder(placeholder, root, *, master=False):
    kind, index = placeholder.get("type", "obj"), placeholder.get("idx", "0")
    matches = []
    for shape in _shape_tree(root):
        other = shape.find("./*/p:nvPr/p:ph", NS)
        if other is not None:
            other_kind, other_index = other.get("type", "obj"), other.get("idx", "0")
            if master and (kind == other_kind or {kind, other_kind} <= {"title", "ctrTitle"}
                           or {kind, other_kind} <= {"body", "obj", "subTitle", "pic", "chart", "tbl"}):
                matches.append((kind == other_kind, shape))
            elif not master and index == other_index:
                matches.append((kind == other_kind, shape))
    if matches:
        return max(matches, key=lambda item: item[0])[1]
    return None


def _inheritance(shape, layout, master):
    placeholder = shape.find("./*/p:nvPr/p:ph", NS)
    layer = None if placeholder is None else _match_placeholder(placeholder, layout)
    if layer is not None:
        placeholder = layer.find("./*/p:nvPr/p:ph", NS)
    ancestor = None if placeholder is None else _match_placeholder(placeholder, master, master=True)
    ancestors = [node for node in (shape, layer, ancestor) if node is not None]
    box = next((value for node in ancestors if (value := _bounds(node)) is not None), None)
    kind = placeholder.get("type", "obj") if placeholder is not None else "other"
    return box, ancestors, kind


def _default_size(ancestors, master, kind):
    for part in ancestors:
        size = _uniform_size(part.find("p:txBody/a:lstStyle/a:lvl1pPr/a:defRPr", NS))
        if size:
            return size
        if part is not ancestors[0]:
            for query in ("a:pPr/a:defRPr", "a:r/a:rPr", "a:endParaRPr"):
                size = _uniform_size(part.find(f"p:txBody/a:p/{query}", NS))
                if size:
                    return size
    role = "title" if kind in {"title", "ctrTitle"} else "body" if kind in {"body", "obj", "subTitle"} else "other"
    element = master.find(f"p:txStyles/p:{role}Style/a:lvl1pPr/a:defRPr", NS) if master is not None else None
    return _uniform_size(element) or {"title": 32, "body": 20, "other": 18}[role]


def _uniform_size(node):
    return int(node.attrib["sz"]) / 100 if node is not None and "sz" in node.attrib else 0


def _width(text, font):
    em = 0.0
    for char in text:
        if unicodedata.combining(char):
            continue
        if unicodedata.east_asian_width(char) in {"W", "F"} or ord(char) >= 0x1F000:
            em += 1.0
        elif char.isspace() or char in "iIl1!|'.,:;":
            em += 0.26
        elif char in "MW@%&":
            em += 0.82
        else:
            em += 0.62 if char.isupper() else 0.52
    return em * font * PT


def _lines(text, font, width, wraps):
    if not wraps:
        return 1 if _width(text, font) <= width else math.inf
    if width <= 0:
        return math.inf
    extent, lines = 0, 1
    for token in re.findall(r"[\u2e80-\u9fff\uf900-\ufaff]|[^\s\u2e80-\u9fff\uf900-\ufaff]+|\s+", text):
        span = _width(token, font)
        if token.isspace():
            if extent:
                extent += span
            continue
        if extent and extent + span > width:
            lines += 1
            extent = 0
        whole = max(0, math.ceil(span / width) - 1)
        extent += span - whole * width
        lines += whole
    return lines


def _spacing(props, key, font, default):
    if props is None:
        return default
    points = props.find(f"a:{key}/a:spcPts", NS)
    percent = props.find(f"a:{key}/a:spcPct", NS)
    if points is not None:
        return int(points.get("val", 0)) * PT / 100
    if percent is not None:
        return font * PT * int(percent.get("val", 100000)) / 100000
    return default


def _capacity(body, box, inherited, default_size, where, errors, warnings, *, table_cell=False):
    lines = _paragraphs(body)
    if not any(line.strip() for line in lines):
        return False
    if box is None:
        warnings.append(f"{where}: inherited text box has no authoritative EMU bounds")
        return False
    props = {}
    for ancestor in reversed(inherited[1:]):
        node = ancestor.find("p:txBody/a:bodyPr", NS)
        if node is not None:
            props.update(node.attrib)
    body_props = body.find("a:bodyPr", NS)
    if body_props is not None:
        props.update(body_props.attrib)
    if props.get("vert") not in {None, "horz"} or int(props.get("numCol", 1)) != 1:
        warnings.append(f"{where}: vertical or multi-column text needs rendered review")
        return False
    default_pad = (0, 0, 0, 0) if table_cell else (91440, 45720, 91440, 45720)
    left, top, right, bottom = (int(props.get(key, value)) for key, value in
                               zip(("lIns", "tIns", "rIns", "bIns"), default_pad))
    available = box[3] - top - bottom
    required = 0.0
    for text, para in zip(lines, body.findall("a:p", NS)):
        style = para.find("a:pPr", NS)
        paragraph_size = _uniform_size(para.find("a:pPr/a:defRPr", NS)) or default_size
        runs = [*_uniform_sizes(para.findall("a:r/a:rPr", NS)),
                *_uniform_sizes(para.findall("a:fld/a:rPr", NS))]
        font = max(runs) if runs else (_uniform_size(para.find("a:endParaRPr", NS)) or paragraph_size)
        horizontal = box[2] - left - right
        if style is not None:
            horizontal -= sum(int(style.get(key, 0)) for key in ("marL", "marR"))
            horizontal -= max(0, int(style.get("indent", 0)))
        count = sum(_lines(line, font, horizontal, props.get("wrap") != "none") for line in text.split("\n"))
        line_height = max(font * PT * 1.08, _spacing(style, "lnSpc", font, font * PT * 1.17))
        required += count * line_height + _spacing(style, "spcBef", font, 0) + _spacing(style, "spcAft", font, 0)
    if required > available + 1000:
        amount = "unbounded" if not math.isfinite(required) else f"{round(required)}"
        errors.append(f"{where}: text overflow ({amount} EMU needed, {available} EMU available)")
    return True


def _uniform_sizes(nodes):
    return [size for item in nodes if (size := _uniform_size(item))]


def _overlap(first, second):
    return min(min(first[axis] + first[axis + 2], second[axis] + second[axis + 2])
               - max(first[axis], second[axis]) for axis in (0, 1)) > 1000


def _layout_checks(package, deck, roots, baseline, rows, errors, warnings):
    measured = 0
    for record in deck.records:
        part = record["part"]
        row = rows.get(part, {})
        if row.get("status") in {"unchanged", "moved"}:
            continue
        page = roots.get(part)
        design = deck.layouts[record["layout"]]
        layout, master = design["xml"], design["master_xml"]
        old = baseline.root(part) if baseline is not None and part in baseline.parts else None
        previous = {_shape_identity(shape)[0]: shape for shape in _walk_shapes(old)
                    if _shape_identity(shape)[0]} if old is not None else {}
        # Child coordinates are local to their group. Check capacity here, bounds on the transformed preview.
        for child in page.findall(".//p:grpSp/p:sp", NS):
            ident = _shape_identity(child)[0]
            prior = previous.get(ident)
            body = child.find("p:txBody", NS)
            if body is not None and (prior is None or ET.tostring(prior) != ET.tostring(child)):
                box, inherited, kind = _inheritance(child, layout, master)
                if _capacity(body, box, inherited, _default_size(inherited, master, kind),
                             f"{part} grouped shape {ident}", errors, warnings):
                    measured += 1
        geometries = []
        all_ids = [shape.get("id") for shape in page.iter(_q("p:cNvPr"))] if page is not None else []
        if len(set(all_ids)) != len(all_ids) or None in all_ids:
            errors.append(f"{part}: duplicate or missing drawing object identifiers")
        for shape in _shape_tree(page):
            shape_id, name = _shape_identity(shape)
            if shape_id is None:
                continue
            box, inherited, kind = _inheritance(shape, layout, master)
            old_shape = previous.get(shape_id)
            changed = old_shape is None or ET.tostring(old_shape) != ET.tostring(shape)
            old_box = _inheritance(old_shape, layout, master)[0] if old_shape is not None else None
            body = shape.find("p:txBody", NS)
            visual = shape.tag in {_q("p:pic"), _q("p:graphicFrame"), _q("p:grpSp")}
            if changed and box is not None:
                x, y, width, height = box
                inside = (x >= 0 and y >= 0 and width > 0 and height > 0
                          and x + width <= deck.size[0] and y + height <= deck.size[1])
                if not inside and (old_box != box or name.startswith("P03 ")):
                    errors.append(f"{part} shape {shape_id}: drawing crosses slide EMU bounds")
            if changed and body is not None:
                if _capacity(body, box, inherited, _default_size(inherited, master, kind),
                             f"{part} shape {shape_id}", errors, warnings):
                    measured += 1
            if changed and visual and box is not None:
                table = shape.find(".//a:tbl", NS)
                if table is not None:
                    measured += _table_capacity(table, box, f"{part} table {shape_id}", errors, warnings)
            if box and (visual or any(text.strip() for text in _paragraphs(body))):
                # A background picture or group may intentionally sit behind all other objects.
                backdrop = visual and box[2] > 0.95 * deck.size[0] and box[3] > 0.95 * deck.size[1]
                if not backdrop:
                    geometries.append((shape_id, box, changed, old_box))
        for index, (shape_id, box, changed, old_box) in enumerate(geometries):
            for other_id, other, other_changed, other_old in geometries[index + 1:]:
                if (changed or other_changed) and _overlap(box, other):
                    if old_box is not None and other_old is not None and [box, other] == [old_box, other_old]:
                        continue
                    errors.append(f"{part}: overlapping drawing boxes {shape_id} and {other_id}")
    return measured


def _table_capacity(table, box, where, errors, warnings):
    widths = [int(item.get("w", 0)) for item in table.findall("a:tblGrid/a:gridCol", NS)]
    rows = table.findall("a:tr", NS)
    heights = [int(item.get("h", 0)) for item in rows]
    if (not widths or not heights or min(widths + heights) <= 0
            or abs(sum(widths) - box[2]) > 1000 or abs(sum(heights) - box[3]) > 1000):
        errors.append(f"{where}: table grid and frame dimensions disagree")
        return 0
    checked = 0
    for row_index, row in enumerate(rows):
        for column, cell in enumerate(row.findall("a:tc", NS)):
            if column >= len(widths):
                errors.append(f"{where} row {row_index + 1}: extra table cell")
                break
            if cell.get("hMerge") in {"1", "true"} or cell.get("vMerge") in {"1", "true"}:
                continue
            props = cell.find("a:tcPr", NS)
            padding = (props.attrib if props is not None else {})
            end_col = column + int(cell.get("gridSpan", 1))
            end_row = row_index + int(cell.get("rowSpan", 1))
            width = sum(widths[column:end_col]) - sum(int(padding.get(key, 0)) for key in ("marL", "marR"))
            height = sum(heights[row_index:end_row]) - sum(int(padding.get(key, 0)) for key in ("marT", "marB"))
            if _capacity(cell.find("a:txBody", NS), (0, 0, width, height), [], 14,
                         f"{where} cell {row_index + 1}/{column + 1}", errors, warnings, table_cell=True):
                checked += 1
    return checked


def _rel_part(package, origin, rel_id, kind):
    rel = package.rels(origin).get(rel_id)
    if rel is None or rel.external or rel.kind != kind or rel.part not in package.parts:
        raise ValueError(f"{origin}: expected an internal {kind} relationship")
    return rel.part


def _cache_values(container):
    if container is None:
        return []
    points = sorted(container.findall(".//c:pt", NS), key=lambda item: int(item.get("idx", 0)))
    return [item.findtext("c:v", "", NS) for item in points]


def _workbook_rows(data, errors, where):
    with ZipFile(BytesIO(data)) as workbook:
        files = [item for item in workbook.infolist() if not item.is_dir()]
        if len(files) > 100 or sum(item.file_size for item in files) > 32 * 1024**2:
            raise ValueError(f"{where}: embedded workbook exceeds read limits")
        entries = {}
        for name in workbook.namelist():
            parsed = ET.fromstring(workbook.read(name))
            _xml_gate(parsed, f"{where} {name}", errors)
            entries[name] = parsed
    book = entries["xl/workbook.xml"]
    sheets = book.findall("s:sheets/s:sheet", NS)
    if [sheet.get("name") for sheet in sheets] != ["Data", "Exact source values"]:
        errors.append(f"{where}: workbook does not retain a separate exact source sheet")
    return [
        [[cell.findtext("s:v", None, NS) if cell.get("t") != "inlineStr"
          else cell.findtext("s:is/s:t", "", NS) for cell in row.findall("s:c", NS)]
         for row in entries[f"xl/worksheets/sheet{index}.xml"].findall("s:sheetData/s:row", NS)]
        for index in (1, 2)
    ]


def _chart_check(package, part, shape, expected, errors, where):
    reference = shape.find(".//c:chart", NS)
    if reference is None:
        errors.append(f"{where}: expected a native DrawingML chart")
        return 0
    chart_part = _rel_part(package, part, reference.get(_q("r:id")), "chart")
    chart = package.root(chart_part)
    categories, series = expected.get("categories"), expected.get("series")
    count = 0
    if not isinstance(categories, list) or not isinstance(series, list) or not series:
        errors.append(f"{where}: chart has no audited tabular data")
        return count
    plotted = chart.findall(".//c:ser", NS)
    if len(plotted) != len(series):
        errors.append(f"{where}: chart series count differs from source")
    for index, (observed, source) in enumerate(zip(plotted, series), 1):
        if _cache_values(observed.find("c:cat", NS)) != categories:
            errors.append(f"{where}: chart category cache {index} differs from source")
        if _cache_values(observed.find("c:tx", NS)) != [source["name"]]:
            errors.append(f"{where}: chart series name {index} differs from source")
        if _cache_values(observed.find("c:val", NS)) != source["values"]:
            errors.append(f"{where}: chart numeric cache {index} differs from source precision")
        count += len(source["values"])
    external = chart.find("c:externalData", NS)
    if external is None:
        errors.append(f"{where}: native chart lacks an editable embedded workbook")
        return count
    workbook = _rel_part(package, chart_part, external.get(_q("r:id")), "package")
    exact = [["Category", *(item["name"] for item in series)]]
    exact.extend([name, *(item["values"][index] for item in series)] for index, name in enumerate(categories))
    for index, rows in enumerate(_workbook_rows(package.parts[workbook], errors, where), 1):
        if rows != exact:
            errors.append(f"{where}: workbook sheet {index} differs from exact chart values")
    return count


def _image_size(data):
    if data.startswith(PNG_SIGNATURE) and data[12:16] == b"IHDR":
        return struct.unpack(">II", data[16:24])
    if not data.startswith(b"\xff\xd8"):
        raise ValueError("not a supported PNG or JPEG")
    index = 2
    start_of_frame = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
    while index < len(data) and data[index] == 0xFF:
        while index < len(data) and data[index] == 0xFF:
            index += 1
        if index >= len(data):
            break
        tag = data[index]
        index += 1
        if tag in {0xD9, 0xDA}:
            break
        if tag == 0x01 or 0xD0 <= tag <= 0xD8:
            continue
        length = int.from_bytes(data[index:index + 2], "big")
        if length < 2 or index + length > len(data):
            break
        if tag in start_of_frame and length >= 7:
            height, width = struct.unpack(">HH", data[index + 3:index + 7])
            return width, height
        index += length
    raise ValueError("JPEG frame size is unavailable")


def _image_check(package, part, shape, expected, case_root, errors, where):
    blip = shape.find("p:blipFill/a:blip", NS)
    if blip is None:
        errors.append(f"{where}: expected an original embedded picture")
        return
    asset = _rel_part(package, part, blip.get(_q("r:embed")), "image")
    data = package.parts[asset]
    digest = sha256(data).hexdigest()
    dimensions = _image_size(data)
    if expected.get("source_sha256") != digest:
        errors.append(f"{where}: embedded image bytes do not match source SHA-256")
    if expected.get("path"):
        source = _path(expected["path"], case_root, contained=False)
        if _digest(source) != digest:
            errors.append(f"{where}: embedded picture differs from the original input file")
    size = expected.get("image_size", expected.get("source_size", []))
    if tuple(size) != dimensions or not all(dimensions):
        errors.append(f"{where}: recorded image dimensions are inaccurate")
        return
    crop = shape.find("p:blipFill/a:srcRect", NS)
    if crop is not None and any(int(value) != 0 for value in crop.attrib.values()):
        errors.append(f"{where}: picture cropped from the original")
    bounds = _bounds(shape)
    container = expected.get("container_emu")
    if bounds is None or not isinstance(container, (list, tuple)) or len(container) != 4:
        errors.append(f"{where}: missing image or container EMU geometry")
        return
    width, height = dimensions
    x, y, w, h = container
    scale = min(w / width, h / height)
    expected_w, expected_h = round(width * scale), round(height * scale)
    fitted = (x + (w - expected_w) // 2, y + (h - expected_h) // 2, expected_w, expected_h)
    if any(abs(actual - computed) > 1 for actual, computed in zip(bounds, fitted)):
        errors.append(f"{where}: image is not fitted proportionally inside its specified box")


def _source_table_check(planned, case_root, where, errors):
    path = _path(planned["data_path"], case_root, contained=False)
    if planned.get("data_sha256") != _digest(path):
        errors.append(f"{where}: data attachment SHA-256 differs from plan")
    separator = "\t" if path.suffix.lower() == ".tsv" else ","
    with path.open(encoding="utf-8-sig") as handle:
        rows = list(csv.reader(handle, delimiter=separator))
    if not rows or not rows[0] or any(len(row) != len(rows[0]) for row in rows):
        errors.append(f"{where}: linked source data is no longer a rectangular table")
        return
    if (planned.get("requested_kind") or planned.get("kind")) == "table":
        if rows != planned.get("rows"):
            errors.append(f"{where}: approved table cell strings differ from linked data attachment")
        return
    categories = [row[0] for row in rows[1:]]
    if categories != planned.get("categories"):
        errors.append(f"{where}: approved chart categories differ from linked data attachment")
    for item in planned.get("series", []):
        labels = rows[0][1:]
        col = labels.index(item["name"]) + 1 if item["name"] in labels else None
        if col is None or [row[col] for row in rows[1:]] != item["values"]:
            errors.append(f"{where}: approved chart series {item['name']!r} differs from linked data attachment")


def _visual_checks(package, slide, planned, shapes, case_root, errors):
    part = slide["part"]
    element = planned.get("element_id")
    kind, status = planned.get("kind"), planned.get("status")
    shape = shapes.get(str(planned.get("shape_id")))
    if shape is None and element:
        shape = next((item for item in shapes.values() if _shape_identity(item)[1] == f"P03 visual {element}"), None)
    where = f"{part} {kind} {element or planned.get('shape_id')}"
    if status == "unverified_or_missing":
        if shape is not None and not planned.get("retained_existing"):
            errors.append(f"{where}: unavailable visual unexpectedly has a drawing object")
        return 0, 0
    if shape is None:
        errors.append(f"{where}: expected visual not found")
        return 0, 0
    if kind in {"chart", "table"} and planned.get("data_path"):
        _source_table_check(planned, case_root, where, errors)
    if planned.get("caption") or planned.get("display_caption"):
        caption_shape = shapes.get(str(planned.get("caption_shape_id")))
        lines = _paragraphs(caption_shape.find("p:txBody", NS)) if caption_shape is not None else []
        actual = _norm(" ".join(lines))
        required = [_norm(planned[key]) for key in ("label", "caption", "unit") if planned.get(key)]
        if ((planned.get("display_caption") and _norm(planned["display_caption"]) != actual)
                or not all(segment in actual for segment in required)):
            errors.append(f"{where}: incomplete or altered figure/table caption")
    if kind == "chart":
        return _chart_check(package, part, shape, planned, errors, where), 0
    if kind == "table":
        table = shape.find(".//a:tbl", NS)
        if table is None:
            errors.append(f"{where}: expected native DrawingML table")
            return 0, 0
        rows = [["\n".join(_paragraphs(cell.find("a:txBody", NS))) for cell in row.findall("a:tc", NS)]
                for row in table.findall("a:tr", NS)]
        expected = planned.get("rows")
        if planned.get("requested_kind") == "chart" and planned.get("series") and planned.get("categories"):
            categories, series = planned["categories"], planned["series"]
            expected = [["Category", *(item["name"] for item in series)]]
            expected.extend([name, *(item["values"][index] for item in series)]
                            for index, name in enumerate(categories))
        if rows != expected:
            errors.append(f"{where}: native table cells differ from exact source strings")
        return sum(len(NUMBERS.findall(cell)) for row in (expected or []) for cell in row), 0
    if kind == "image":
        _image_check(package, part, shape, planned, case_root, errors, where)
        return 0, 1
    errors.append(f"{where}: unknown visual kind")
    return 0, 0


def _audit_content(package, roots, deck, audit, case_root, errors, checks):
    expected = audit.get("expected", {})
    planned = {item["part"]: item for item in expected.get("slides", [])}
    manifests = {item["part"]: item for item in audit.get("slides", [])}
    target = {item["part"]: item for item in deck.records}
    if set(planned) - set(target) or set(manifests) - set(target):
        errors.append("Content audit references a slide outside the presentation")
    numbers, images = 0, 0
    for part in deck.ordered:
        record = target[part]
        slide, metadata = planned.get(part, {}), manifests.get(part, {})
        page = roots.get(part)
        where = slide.get("slide_id", record["slide_id"])
        shapes = {str(_shape_identity(shape)[0]): shape for shape in _walk_shapes(page) if _shape_identity(shape)[0]}
        if "text" in slide:
            numbers += _text_check(slide["text"], _slide_text(page), where, errors)
        if "notes" in slide:
            notes = roots.get(record["notes_part"])
            numbers += _text_check(slide["notes"], _notes_text(notes), f"{where} speaker notes", errors,
                                   exact=slide.get("notes_exact") is True)
        for box in slide.get("text_boxes", []):
            shape_id = str(box["shape_id"])
            shape = shapes.get(shape_id)
            if shape is None:
                errors.append(f"{where}: planned text box {shape_id} not found")
            else:
                lines = _paragraphs(shape.find("p:txBody", NS))
                numbers += _text_check(box.get("texts", box.get("lines", [])), lines, f"{where} box {shape_id}",
                                       errors, exact=True)
        present = {item.get("element_id") or str(item.get("shape_id")): item for item in metadata.get("visuals", [])}
        for item in slide.get("visuals", []):
            key = item.get("element_id") or str(item.get("shape_id"))
            receipt = present.get(key, {})
            present[key] = {**receipt, **item, "display_caption": receipt.get("caption")}
            if receipt.get("requested_kind") == "chart":
                present[key]["kind"] = receipt["kind"]
        for visual in present.values():
            count, photo = _visual_checks(package, record, visual, shapes, case_root, errors)
            numbers += count
            images += photo
    checks["numeric_lexemes_checked"] = numbers
    checks["proportional_images_checked"] = images


def _render_check(report, root, deck_path, slide_count, errors):
    status = report.get("status")
    if status not in {"complete", "partial", "failed", "skipped", "not_requested", "pending"}:
        errors.append("Render report has an unknown status")
    if report.get("pdf"):
        with _path(report["pdf"], root).open("rb") as pdf:
            if pdf.read(5) != b"%PDF-":
                errors.append("Recorded PDF preview has an invalid signature")
    for name in report.get("pngs", []):
        with _path(name, root).open("rb") as png:
            if png.read(8) != PNG_SIGNATURE:
                errors.append(f"Recorded PNG preview has an invalid signature: {name}")
    if report.get("text"):
        text = _path(report["text"], root).read_text(encoding="utf-8")
        _json_issues(text, "Extracted PDF text", errors)
    if status == "complete":
        from render import BACKENDS, REQUIRED_CHECKS, preview_size
        if report.get("backend") not in BACKENDS or not REQUIRED_CHECKS.issubset(report.get("checks", [])):
            errors.append("Incomplete preview backend or checks")
        if report.get("pptx_sha256") != _digest(deck_path):
            errors.append("Render report belongs to a different presentation")
        if report.get("pngs") != [f"slide-{index:03}.png" for index in range(1, slide_count + 1)]:
            errors.append("PNG preview order is incomplete")
        for name in [report.get("pdf"), report.get("text"), *report.get("pngs", [])]:
            path = _path(name, root)
            if report.get("sha256", {}).get(name) != _digest(path):
                errors.append(f"Preview fingerprint mismatch: {name}")
            if path.suffix == ".png":
                preview_size(path)
        if slide_count != report.get("page_count") or slide_count != len(report.get("pngs", [])):
            errors.append("Render report and presentation page counts disagree")
        if not all(report.get(key) for key in ("engine", "pdf", "text", "pngs")):
            errors.append("Complete render report lacks required engine or PDF/PNG/text artifacts")


def _source_check(sources, root, errors):
    count = 0
    source_ids = set()
    for source in sources:
        if not isinstance(source, dict):
            errors.append("Source entry must be an object")
            continue
        ident = source.get("source_id")
        if ident and ident in source_ids:
            errors.append(f"Duplicate source identifier {ident}")
        source_ids.add(ident)
        if "sha256" not in source or not source["sha256"] or not source.get("path"):
            continue
        path = _path(source["path"], root, contained=False)
        if _digest(path) != source["sha256"] or path.stat().st_size != source.get("bytes", path.stat().st_size):
            errors.append(f"Source fingerprint mismatch: {ident or path}")
        count += 1
    return count


def _slide_count_checks(case, result, actual, errors):
    sources = (case, case.get("constraints"), result.get("constraints"))
    scopes = [item for item in sources if isinstance(item, dict)]
    exact_keys = ("slide_count", "target_slide_count", "required_slide_count", "num_slides")
    lower_keys = ("min_slides", "min_slide_count", "minimum_slides")
    upper_keys = ("max_slides", "max_slide_count", "maximum_slides")
    declared = dict.fromkeys((key, scope[key]) for scope in scopes for key in exact_keys + lower_keys + upper_keys
                            if type(scope.get(key)) is int and scope[key] >= 0)
    for key, value in declared:
        if ((key in exact_keys and actual != value) or (key in lower_keys and actual < value)
                or (key in upper_keys and actual > value)):
            errors.append(f"Presentation has {actual} slides and violates {key}={value}")
    if type(result.get("slide_count")) is int and result["slide_count"] != actual:
        errors.append("Result slide_count differs from the physical presentation")


def verify(case, result, root, *, case_root=None):
    """Return the static gate outcome from disk, including deterministic error details."""
    root = Path(root).resolve()
    source_root = Path(case_root or root).resolve()
    errors, warnings, checks = [], [], {}
    if not isinstance(case, dict) or not isinstance(result, dict):
        return {"passed": False, "errors": ["Case and result must both be JSON objects"], "warnings": [], "checks": {}}
    _json_issues(result, "result", errors)
    for field in sorted(REQUIRED - result.keys()):
        errors.append(f"Result missing required field {field}")
    if not result.get("case_id") or result.get("case_id") != case.get("case_id", case.get("id", result.get("case_id"))):
        errors.append("Result does not preserve case_id")
    for field in ("sources", "uncertainty", "change_records"):
        if not isinstance(result.get(field), list):
            errors.append(f"Result {field} must be an array")
    status = result.get("status")
    if status not in {"success", "partial", "failed"}:
        errors.append("Result has an invalid status")
    if status == "success" and result.get("uncertainty"):
        errors.append("Successful result contains unresolved uncertainty")
    if status in {"partial", "failed"} and not result.get("uncertainty"):
        errors.append("Incomplete result has no recorded uncertainty")
    contract = case.get("output_contract")
    errors.extend(validate_contract(result, contract))
    try:
        for artifact in required_artifacts(contract, result):
            _path(artifact, root)
        if isinstance(result.get("sources"), list):
            checks["source_fingerprints_checked"] = _source_check(result["sources"], source_root, errors)
    except READ_ERRORS as exc:
        errors.append(f"Required artifact or source verification failed ({exc})")
    deck_name = result.get("presentation_path", "presentation.pptx")
    if status == "partial" and deck_name is None:
        checks["deck_present"] = False
        return {"passed": not errors, "errors": errors, "warnings": warnings, "checks": checks}
    try:
        deck_path = _path(deck_name, root)
        package = Package.read(deck_path)
        deck = Deck(package)
        roots = _package_checks(package, deck, deck_path, errors)
        checks["slide_count"] = len(deck.ordered)
        if not deck.ordered:
            errors.append("Presentation contains no slides")
        _slide_count_checks(case, result, len(deck.ordered), errors)
        audit = _json_file(result.get("audit_path", "audit.json"), root, errors, "content audit")
        fingerprint = audit.get("presentation", {})
        if fingerprint.get("sha256") and (fingerprint["sha256"] != _digest(deck_path)
                                         or fingerprint.get("bytes", deck_path.stat().st_size) != deck_path.stat().st_size):
            errors.append("Presentation fingerprint differs from its approved audit")
        for key in ("slide_plan", "speaker_notes", "evidence_map"):
            saved = _json_file(key + ".json", root, errors, key)
            if isinstance(result.get(key), list) and result[key] != saved:
                errors.append(f"Result and saved {key} differ")
            if [row.get("slide_id") for row in saved] != [page["slide_id"] for page in deck.records]:
                errors.append(f"{key} differs from physical page order")
            if status == "success" and key == "evidence_map" and any(not row.get("evidence") for row in saved):
                errors.append("Successful result lacks a slide source")
        expected = audit.get("expected", {})
        baseline, rows = None, {}
        if result.get("mode") == "edit" or expected.get("starter_path") and "mode" not in result:
            diff = _json_file(result.get("slide_diff_path", "slide_diff.json"), root, errors, "slide diff")
            if isinstance(result.get("slide_diff"), dict) and result["slide_diff"] != diff:
                errors.append("Result and saved slide diff differ")
            baseline, rows = _protection(package, deck, diff, expected, root, errors, checks)
            full_log = {json.dumps(entry, sort_keys=True, default=str) for entry in result.get("change_records", [])}
            for entry in diff.get("change_records", []):
                if json.dumps(entry, sort_keys=True, default=str) not in full_log:
                    errors.append("Result change_records omits a structured slide diff edit")
            if expected.get("starter_path"):
                source = _path(expected["starter_path"], source_root, contained=False)
                if diff.get("snapshot_sha256") != _digest(source):
                    errors.append("Edit snapshot does not match the original starter")
        elif expected.get("template_path"):
            template = Package.read(_path(expected["template_path"], source_root, contained=False))
            design = Deck(template).design_parts()
            _unchanged(template, package, design, errors, "Original template")
            checks["protected_design_parts"] = len(design)
        checks["text_boxes_checked"] = _layout_checks(package, deck, roots, baseline, rows, errors, warnings)
        _audit_content(package, roots, deck, audit, source_root, errors, checks)
        report = result.get("render_report")
        if isinstance(report, str):
            report = _json_file(report, root, errors, "render report")
        if report is None and (root / "render_report.json").is_file():
            report = _json_file("render_report.json", root, errors, "render report")
        if isinstance(report, dict):
            if report != _json_file("render_report.json", root, errors, "render report"):
                errors.append("Result and saved render report differ")
            _render_check(report, root, deck_path, len(deck.ordered), errors)
            if status == "success" and report.get("status") != "complete":
                errors.append("Successful result requires a complete real render")
        else:
            errors.append("Result has no real-render report")
    except READ_ERRORS as exc:
        errors.append(f"Presentation verification failed ({exc})")
    return {"passed": not errors, "errors": errors, "warnings": warnings, "checks": checks}
