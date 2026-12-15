"""Slide generation, scoped edits, auditable changes, and byte-for-byte rollback."""

from collections import defaultdict
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from shlex import join as shell_join
from tempfile import NamedTemporaryFile
import json
import re

from opc import (BODY, DESIGN_LINKS, FOLIO, NS, PPT_TYPE, RID, TITLE, Deck, Package,
                 add, bounds, digest, layout_placeholder, local, master_placeholder,
                 node, paragraphs, ph_items, ph_type, placeholder, q, rels_name, rels_origin,
                 shape_props, shape_tree, shapes, theme_info, xml)


SLIDE_TYPE = PPT_TYPE + "slide+xml"
PRESENTATION_TYPE = PPT_TYPE + "presentation.main+xml"
CONTENTS = {"compress", "expand", "rewrite", "translate", "replace_text",
            "update_chart", "update_table", "update_image", "add_visual", "notes"}
POSITION = {"insert", "move", "delete"}
SEMANTIC = {"audience", "claim", "evidence", "evidence_ids", "language",
            "role", "source_refs", "duration_seconds"}
TEXT_SELECTOR = {"id", "element_id", "shape_id", "name", "placeholder_type", "placeholder_idx"}
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
SCRIPT = Path(__file__).with_name("p03.py")
MISSING = "unverified_or_missing"


def _write_part(package, name, root):
    package.put(name, xml(root, package.parts.get(name)))


def _walk_shapes(root):
    def descend(items):
        for shape in items:
            yield shape
            if shape.tag == q("p:grpSp"):
                yield from descend(child for child in shape if shape_props(child) is not None)

    yield from descend(shapes(root))


def _visual_kind(shape):
    if shape.tag == q("p:pic"):
        return "image"
    if shape.tag != q("p:graphicFrame"):
        return None
    if shape.find(".//c:chart", NS) is not None:
        return "chart"
    if shape.find(".//a:tbl", NS) is not None:
        return "table"
    return None


def _shape_box(shape, layout):
    box, ph = bounds(shape), placeholder(shape)
    if box is not None or ph is None:
        return box
    inherited = layout_placeholder(ph, layout["xml"])
    if inherited is not None:
        box = bounds(inherited)
        ph = placeholder(inherited)
    if box is None:
        inherited = master_placeholder(ph, layout["master_xml"])
        box = bounds(inherited) if inherited is not None else None
    return box


def _describe_shape(package, part, shape, layout):
    nv = shape_props(shape)
    if nv is None:
        return {}
    shape_id = nv.get("id")
    record = {
        "element_id": shape_id, "shape_id": shape_id, "name": nv.get("name", ""),
        "kind": _visual_kind(shape) or local(shape.tag), "placeholder": placeholder(shape),
        "bbox_emu": _shape_box(shape, layout), "paragraphs": paragraphs(shape.find("p:txBody", NS)),
    }
    if nv.get("descr"):
        record["description"] = nv.get("descr")
    table = shape.find(".//a:tbl", NS)
    if table is not None:
        record["rows"] = [
            ["\n".join(paragraphs(cell.find("a:txBody", NS))) for cell in row.findall("a:tc", NS)]
            for row in table.findall("a:tr", NS)
        ]
    rels = package.rels(part)
    embeds = set()
    for field in shape.iter():
        for attribute in (RID, q("r:embed"), q("r:link")):
            rid = field.get(attribute)
            if rid in rels:
                embeds.add(rid)
    if embeds:
        record["relationships"] = [
            {"relationship_id": rid, "kind": rels[rid].kind, "part": rels[rid].part,
             "sha256": digest(package.parts[rels[rid].part]) if rels[rid].part in package.parts else None}
            for rid in sorted(embeds)
        ]
    return record


def _notes_paragraphs(package, notes_part):
    if not notes_part:
        return []
    root = package.root(notes_part)
    result = []
    for shape in _walk_shapes(root):
        ph = placeholder(shape)
        if ph and ph_type(ph) in BODY:
            result.extend(paragraphs(shape.find("p:txBody", NS)))
    return result


def _shape_role(shape):
    ph = placeholder(shape)
    kind = ph_type(ph) if ph is not None else ""
    nv = shape_props(shape)
    name = nv.get("name", "").casefold() if nv is not None else ""
    if kind in TITLE or name in {"title", "p03 title", "slide title"}:
        return "title"
    if kind in FOLIO or name.startswith(("p03 caption", "p03 source", "p03 footer")):
        return "decorative"
    if kind in BODY or name in {"body", "p03 body", "p03 bullets", "bullets", "content"}:
        return "body"
    return None


def _describe_slide(deck, slide):
    package, part = deck.package, slide["part"]
    root = package.root(part)
    layout = deck.slide_layout(part)
    objects = list(_walk_shapes(root))
    descriptions = [_describe_shape(package, part, shape, layout) for shape in objects]
    shapes_with_text = [(shape, info) for shape, info in zip(objects, descriptions)
                        if any(info.get("paragraphs", []))]
    title = next((info for shape, info in shapes_with_text if _shape_role(shape) == "title"), None)
    body = [info for shape, info in shapes_with_text if _shape_role(shape) == "body"]
    if title is None:
        title = next((info for shape, info in shapes_with_text
                      if _shape_role(shape) is None), {})
    if not body:
        body = [info for shape, info in shapes_with_text
                if info is not title and _shape_role(shape) is None]
    notes = _notes_paragraphs(package, slide["notes_part"])
    return {
        **slide,
        "title": "\n".join(title.get("paragraphs", [])),
        "bullets": [line for info in body for line in info.get("paragraphs", []) if line],
        "notes": "\n".join(notes), "notes_paragraphs": notes,
        "elements": [info for info in descriptions if info],
        "layout_part": layout["layout_id"], "layout_name": layout["name"],
        "master": layout["master"], "theme": layout["theme"],
        "slide_sha256": digest(package.parts[part]),
    }


def _describe_layout(layout):
    attributes = {key: value for key, value in layout.items() if key not in {"xml", "master_xml"}}
    attributes["placeholders"] = [
        {"type": ph_type(ph), "idx": ph.get("idx", "0"), "bbox_emu": _shape_box(shape, layout)}
        for ph, shape in ph_items(layout["xml"])
    ]
    return attributes


def inspect_deck(path):
    """Expose actual slide order, stable selectors, inheritance, and content."""
    path = Path(path).resolve()
    deck = Deck(Package.read(path))
    return {
        "path": str(path), "size_emu": list(deck.size), "presentation_part": deck.part,
        "masters": deck.masters, "themes": {part: theme_info(deck.package.root(part))
                                           for part in dict.fromkeys(deck.themes.values())},
        "layouts": [_describe_layout(layout) for layout in deck.layouts.values()],
        "design_parts": {part: digest(deck.package.parts[part]) for part in sorted(deck.design_parts())},
        "slides": [_describe_slide(deck, item) for item in deck.records],
    }


def _template_package(template):
    original = Package.read(template)
    design = Deck(original)
    package = Package()
    for part in sorted(design.template_graph()):
        package.put(part, original.parts[part], original.types[part])
    package.connect("", "officeDocument", design.part)
    roots = {rid: link for rid, link in original.rels(design.part).items()
             if link.kind in DESIGN_LINKS and not link.external}
    package.write_rels(design.part, roots)
    retained = {"sldMasterIdLst", "notesMasterIdLst", "handoutMasterIdLst",
                "sldSz", "notesSz", "embeddedFontLst", "kinsoku", "defaultTextStyle"}
    root = design.root
    for child in list(root):
        if local(child.tag) not in retained:
            root.remove(child)
    package.put(design.part, xml(root, original.parts[design.part]), PRESENTATION_TYPE)
    return package


def _select_layout(deck, slide, default=None):
    requested = slide.get("layout_id") or slide.get("layout")
    if requested:
        if requested in deck.layouts:
            return requested
        name = str(requested).casefold()
        matches = [part for part, layout in deck.layouts.items() if name in
                   {layout[key].casefold() for key in ("name", "type", "match_name")}]
        if len(matches) == 1:
            return matches[0]
        reason = "Ambiguous" if matches else "Unknown"
        raise ValueError(f"{reason} requested template layout {requested!r}")
    if default in deck.layouts:
        return default

    def suitability(layout):
        slots = [ph_type(ph) for ph, _ in ph_items(layout["xml"])]
        title = bool(TITLE.intersection(slots))
        body = bool(BODY.intersection(slots))
        visual = bool(set(slots) & {"chart", "tbl", "pic", "obj"})
        preferred = layout["type"] in {"obj", "tx", "twoObj"}
        return title, body, bool(slide.get("visuals")) and visual, preferred

    return max(deck.layouts.values(), key=suitability)["layout_id"]


def _slide_list(root):
    slides = root.find("p:sldIdLst", NS)
    if slides is None:
        slides = node("p:sldIdLst")
        preceding = {"sldMasterIdLst", "notesMasterIdLst", "handoutMasterIdLst"}
        index = next((i for i, child in enumerate(root) if local(child.tag) not in preceding), len(root))
        root.insert(index, slides)
    return slides


def _register(package, presentation, part, position, number=None):
    root = package.root(presentation)
    slides = _slide_list(root)
    ids = [int(item.get("id")) for item in slides]
    number = max(ids, default=255) + 1 if number is None else number
    if number in ids or not 256 <= number < 2**31:
        raise ValueError(f"Invalid or exhausted slide ID {number}")
    rid = package.connect(presentation, "slide", part)
    item = node("p:sldId", id=number)
    item.set(RID, rid)
    slides.insert(position - 1, item)
    _write_part(package, presentation, root)


def _update_slide_counter(package, count):
    part = package.link("", "extended-properties", required=False)
    if not part:
        return
    root = package.root(part)
    slides = next((item for item in root if local(item.tag) == "Slides"), None)
    if slides is not None and slides.text != str(count):
        slides.text = str(count)
        _write_part(package, part, root)


def _merge_semantics(record, metadata):
    for key in SEMANTIC:
        if key == "evidence":
            evidence = record.setdefault(key, [])
            for proof in metadata.get(key, []):
                if proof not in evidence:
                    evidence.append(proof)
        elif key in metadata:
            record[key] = metadata[key]


def _assemble_records(deck, metadata, asset_records):
    result = []
    for entry in deck.records:
        record = _describe_slide(deck, entry)
        _merge_semantics(record, metadata.get(entry["part"], {}))
        if entry["part"] in asset_records:
            record.update(asset_records[entry["part"]])
        result.append(record)
    return result


def _generation_receipts(receipts):
    return {"visuals": receipts["visuals"], "text_boxes": receipts["text_boxes"],
            "notes_expected": receipts["notes"]}


def build_deck(destination, slides, template=None):
    from writer import compose_slide, new_package

    if template is not None and Path(destination).resolve() == Path(template).resolve():
        raise ValueError("Generation destination must differ from the input template")
    if not slides:
        raise ValueError("Generation requires at least one planned slide")
    identifiers = [str(slide.get("slide_id", "")) for slide in slides]
    if not all(identifiers) or len(set(identifiers)) != len(identifiers):
        raise ValueError("Planned slides require unique non-empty slide_id values")
    package = _template_package(template) if template is not None else new_package()
    warnings, metadata, manifests = [], {}, {}
    deck = Deck(package)
    for number, slide in enumerate(slides, 1):
        part = package.next_name("ppt/slides", "p03Slide")
        layout = _select_layout(deck, slide)
        receipts = compose_slide(package, part, layout, slide, deck.size, warnings=warnings)
        metadata[part] = slide
        manifests[part] = _generation_receipts(receipts)
        _register(package, deck.part, part, number)
    _update_slide_counter(package, len(slides))
    package.write(destination)
    final = Deck(Package.read(destination))
    protection = {}
    if template:
        baseline = Deck(Package.read(template))
        design_parts = baseline.template_graph()
        _assert_protected(baseline.package, final.package, design_parts)
        protection = {"template_path": str(Path(template).resolve()), "design_parts_verified": len(design_parts)}
    return {"slides": _assemble_records(final, metadata, manifests), "uncertainty": warnings,
            "template_protection": protection}


def _resolve(records, edit):
    by_id = edit.get("slide_id")
    by_number = edit.get("slide_number")
    if by_number is not None and (isinstance(by_number, bool) or not isinstance(by_number, int)):
        raise ValueError("slide_number must be a one-based integer from the starting deck")
    matches = [record for record in records if (by_id is None or record["slide_id"] == str(by_id))
               and (by_number is None or record["slide_number"] == by_number)]
    if (by_id is None and by_number is None) or len(matches) != 1:
        raise ValueError(f"Specify one unambiguous slide_id or original slide_number: {by_id!r}/{by_number!r}")
    return matches[0]


def _select_shape(root, selector, role=None, visual=None):
    possible = list(_walk_shapes(root))
    if visual:
        possible = [item for item in possible if _visual_kind(item) == visual]
    else:
        possible = [item for item in possible if item.find("p:txBody", NS) is not None]
    if selector is not None:
        if isinstance(selector, dict):
            if not selector or set(selector) - TEXT_SELECTOR:
                raise ValueError(f"Unknown or empty shape selector: {selector!r}")
            checks = {}
            for key in ("id", "element_id", "shape_id"):
                if key in selector:
                    current = str(selector[key])
                    if "id" in checks and checks["id"] != current:
                        raise ValueError(f"Conflicting shape selector IDs: {selector!r}")
                    checks["id"] = current
            checks.update({key: str(selector[key]) for key in ("name", "placeholder_type", "placeholder_idx")
                           if key in selector})
            def matches(item):
                nv, ph = shape_props(item), placeholder(item)
                props = {} if nv is None else dict(nv.attrib)
                if ph is not None:
                    props.update({"placeholder_type": ph_type(ph), "placeholder_idx": ph.get("idx", "0")})
                return all(props.get(key) == value for key, value in checks.items())
        else:
            def matches(item):
                nv = shape_props(item)
                return nv is not None and str(selector) in {nv.get("id"), nv.get("name")}
        possible = [item for item in possible if matches(item)]
    elif role is not None:
        explicit = [item for item in possible if _shape_role(item) == role]
        if explicit:
            possible = explicit
        elif role == "title":
            possible = [item for item in possible if _shape_role(item) is None]
            if possible:
                # Geometry-based fallback uses the highest unlabelled text box.
                ordered = sorted((bounds(item), index, item) for index, item in enumerate(possible)
                                 if bounds(item) is not None)
                if ordered:
                    possible = [min(ordered, key=lambda triple: (triple[0][1], triple[0][0], triple[1]))[2]]
        else:
            possible = [item for item in possible if _shape_role(item) is None]
    if len(possible) != 1:
        raise ValueError(f"Expected one matching {visual or role or 'text'} shape, got {len(possible)}; "
                         "inspect the slide and supply an exact selector")
    return possible[0]


def _text_values(value, field):
    if isinstance(value, str):
        return value.split("\n")
    if isinstance(value, list) and all(isinstance(line, str) for line in value):
        return [line for item in value for line in item.split("\n")]
    raise ValueError(f"{field} must be a string or a list of strings")


def _set_text_node(element, text):
    element.text = text
    if text.strip() != text:
        element.set(XML_SPACE, "preserve")
    else:
        element.attrib.pop(XML_SPACE, None)


def _make_paragraph(old, text, language):
    paragraph = node("a:p")
    if old is not None:
        props = old.find("a:pPr", NS)
        if props is not None:
            paragraph.append(deepcopy(props))
    run = add(paragraph, "a:r")
    style = old.find("a:r/a:rPr", NS) if old is not None else None
    if style is not None:
        style = deepcopy(style)
        # Formatting remains, but its link text described the previous content.
        for child in list(style):
            if child.tag in {q("a:hlinkClick"), q("a:hlinkMouseOver")}:
                style.remove(child)
        run.append(style)
    if language:
        if style is None:
            style = add(run, "a:rPr")
        style.set("lang", language)
    _set_text_node(add(run, "a:t"), text)
    end = old.find("a:endParaRPr", NS) if old is not None else None
    if end is not None:
        paragraph.append(deepcopy(end))
    return paragraph


def _replace_paragraphs(shape, lines, language):
    body = shape.find("p:txBody", NS)
    old = body.findall("a:p", NS)
    original = paragraphs(body)
    replacements = []
    for i, text in enumerate(lines or [""]):
        template = old[min(i, len(old) - 1)] if old else None
        if i < len(original) and text == original[i] and not language:
            replacements.append(old[i])
        else:
            replacements.append(_make_paragraph(template, text, language))
    if original == lines and not language:
        return False
    for paragraph in old:
        body.remove(paragraph)
    body.extend(replacements)
    return True


def _replace_literal(shape, old, new, language):
    if not isinstance(old, str) or not old or not isinstance(new, str) or "\n" in old + new:
        raise ValueError("old_text must be non-empty and old_text/new_text must be single-line strings")
    body = shape.find("p:txBody", NS)
    matches = []
    for para in body.findall("a:p", NS):
        nodes = []
        for child in para:
            if child.tag == q("a:br"):
                nodes.append(None)
            elif child.tag in {q("a:r"), q("a:fld")}:
                nodes.append(child.find("a:t", NS))
        combined = "".join("\n" if item is None else item.text or "" for item in nodes)
        matches.extend((nodes, result.start(), result.end()) for result in re.finditer(re.escape(old), combined))
    if len(matches) != 1:
        raise ValueError(f"Expected exactly one literal occurrence of {old!r}, got {len(matches)}")
    if old == new and not language:
        return False
    nodes, start, end = matches[0]
    cursor = 0
    fields = set(body.findall("a:p/a:fld/a:t", NS))
    for target in nodes:
        text = "\n" if target is None else target.text or ""
        limit = cursor + len(text)
        if target is not None and cursor < end and start < limit:
            if target in fields:
                raise ValueError("Literal edit overlaps a dynamic field. Select static text instead.")
            left = text[:max(0, start - cursor)]
            right = text[max(0, end - cursor):]
            _set_text_node(target, left + (new if cursor <= start < limit else "") + right)
        cursor = limit
    if language:
        for run in body.findall("a:p/a:r", NS):
            props = run.find("a:rPr", NS)
            if props is None:
                props = node("a:rPr")
                run.insert(0, props)
            props.set("lang", language)
    return True


def _text_edit(root, operation):
    language = operation.get("language") if operation["op"] == "translate" else None
    selectors = operation.get("selectors", {})
    if not isinstance(selectors, dict):
        raise ValueError("selectors must map title/body to exact shape selectors")
    target = operation.get("selector")
    pending = []
    role_fields = [field for field in ("title", "bullets") if field in operation]
    for key, role in (("title", "title"), ("bullets", "body")):
        if key in operation:
            selector = selectors.get(role, operation.get(role + "_selector"))
            if selector is None and len(role_fields) == 1:
                selector = target
            shape = _select_shape(root, selector, role)
            pending.append((shape, _text_values(operation[key], key)))
    if "keep_indices" in operation:
        if "bullets" in operation:
            raise ValueError("Provide either bullets or keep_indices for the body")
        selection = _select_shape(root, target or selectors.get("body") or operation.get("body_selector"), "body")
        body = selection.find("p:txBody", NS)
        current = body.findall("a:p", NS)
        indices = operation["keep_indices"]
        if (not isinstance(indices, list) or not indices
                or any(type(index) is not int or not 1 <= index <= len(current) for index in indices)
                or len(indices) != len(set(indices))):
            raise ValueError("keep_indices must provide distinct one-based paragraph indices")
    values = next((key for key in ("texts", "text", "new_paragraphs") if key in operation), None)
    if values is not None:
        shape = _select_shape(root, target)
        pending.append((shape, _text_values(operation[values], values)))
    changed = []
    if "keep_indices" in operation and indices != list(range(1, len(current) + 1)):
        for paragraph in current:
            body.remove(paragraph)
        body.extend(current[index - 1] for index in indices)
        changed.append(shape_props(selection).get("id"))
    for shape, lines in pending:
        if _replace_paragraphs(shape, lines, language):
            changed.append(shape_props(shape).get("id"))
    if "old_text" in operation or "new_text" in operation:
        shape = _select_shape(root, target)
        if _replace_literal(shape, operation.get("old_text"), operation.get("new_text"), language):
            changed.append(shape_props(shape).get("id"))
    elif not pending and "keep_indices" not in operation:
        raise ValueError("Text edits need target text, title/bullets, keep_indices, or old_text/new_text")
    return sorted(set(changed))


def _duplicate_shared_notes(package, deck, part):
    note = package.link(part, "notesSlide", required=False)
    if note is None or sum(record["notes_part"] == note for record in deck.records) <= 1:
        return
    clone = package.next_name("ppt/notesSlides", "p03Notes")
    package.put(clone, package.parts[note], package.types[note])
    for rid, link in package.rels(note).items():
        if link.external:
            # External relationships have no package target; copying their URI is sufficient.
            records = package.rels(clone)
            records[rid] = link
            package.write_rels(clone, records)
        else:
            target = part if link.kind == "slide" else link.part
            package.connect(clone, link.kind, target, rid, uri=link.uri)
    package.connect(part, "notesSlide", clone, replace=True)


def _set_order(package, presentation, item, position):
    root = package.root(presentation)
    slides = _slide_list(root)
    index = next(i for i, slide in enumerate(slides) if slide.get(RID) == item["relationship_id"])
    if index == position - 1:
        return False
    element = slides[index]
    slides.remove(element)
    slides.insert(position - 1, element)
    _write_part(package, presentation, root)
    return True


def _delete_slide(package, presentation, item, design_parts):
    part, rid = item["part"], item["relationship_id"]
    root = package.root(presentation)
    slides = _slide_list(root)
    element = next(slide for slide in slides if slide.get(RID) == rid)
    slides.remove(element)
    number = str(item["presentation_id"])
    for parent in root.iter():
        for child in list(parent):
            if ((child.tag == q("p:sld") and child.get(RID) == rid)
                    or (child.tag == q("p14:sldId") and child.get("id") == number)):
                parent.remove(child)
    _write_part(package, presentation, root)
    package.detach(presentation, rid)
    candidate = _slide_parts(package, part)
    linked = package.closure([""])
    # Keep targets of existing orphan relationships as well as the registered graph.
    # This preserves any undisplayed slide still referenced by other XML.
    extra_roots = set()
    for name in package.parts:
        if not name.endswith(".rels") or name in candidate:
            continue
        origin = rels_origin(name)
        for link in package.rels(origin).values():
            if link.part in candidate:
                extra_roots.add(link.part)
    linked |= package.closure(extra_roots)
    for name in candidate - linked - design_parts:
        package.remove(name)
    return part not in package.parts


def _slide_parts(package, part):
    pending, result = [part], set()
    while pending:
        name = pending.pop()
        if name in result or name not in package.parts:
            continue
        result.add(name)
        sidecar = rels_name(name)
        if sidecar in package.parts:
            result.add(sidecar)
            pending.extend(link.part for link in package.rels(name).values()
                           if not link.external and link.kind not in {"slide", "slideLayout"})
    return result


def _assert_protected(before, after, parts):
    mismatches = sorted(part for part in parts if before.parts.get(part) != after.parts.get(part))
    if mismatches:
        raise ValueError("Protected OPC parts changed: " + ", ".join(mismatches))


def _position(operation, limit, default=None):
    value = operation.get("position", operation.get("to_slide_number", default))
    if type(value) is not int or not 1 <= value <= limit:
        raise ValueError(f"{operation['op']} position must be between 1 and {limit}")
    return value


def _source_for(op, starter, before):
    if op.get("source"):
        return op["source"]
    if before:
        return {"path": str(starter), "part": before["part"], "slide_number": before["slide_number"]}
    return {"path": str(starter), "locator": "insertion request"}


def _summary(record):
    if record is None:
        return None
    return {
        "title": record["title"], "bullets": record["bullets"], "notes": record["notes"],
        "slide_sha256": record["slide_sha256"], "layout": record["layout"],
        "visuals": [shape for shape in record["elements"] if shape["kind"] in {"image", "table", "chart"}],
    }


def _copy_atomic(data, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, prefix=".p03-", delete=False) as handle:
        temp = Path(handle.name)
    try:
        temp.write_bytes(data)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def _snapshot(starter, directory):
    file = starter.read_bytes()
    fingerprint = sha256(file).hexdigest()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"previous-{fingerprint}.pptx"
    if not path.exists() or sha256(path.read_bytes()).hexdigest() != fingerprint:
        _copy_atomic(file, path)
    return path, fingerprint


def _rollback_info(snapshot, fingerprint, destination):
    diff_file = destination.parent / "slide_diff.json"
    return {
        "snapshot_path": str(snapshot), "sha256": fingerprint, "destination": str(destination),
        "command": shell_join(["env", "PYTHONDONTWRITEBYTECODE=1", "python3", "-S",
                               str(SCRIPT.resolve()), "rollback", "--diff-file", str(diff_file)]),
    }


def rollback(diff_path, destination=None):
    data = json.loads(Path(diff_path).read_text(encoding="utf-8"))
    options = data["rollback"]
    source = Path(options["snapshot_path"]).resolve()
    file = source.read_bytes()
    if digest(file) != options["sha256"]:
        raise ValueError(f"Snapshot SHA-256 does not match the diff receipt: {source}")
    Package.read(source)
    if destination is None:
        deck = Path(options["destination"])
        destination = deck.with_name(f"{deck.stem}-restored-{options['sha256'][:12]}{deck.suffix}")
    destination = Path(destination).resolve()
    if destination != source:
        _copy_atomic(file, destination)
    return {"restored_path": str(destination), "sha256": options["sha256"], "snapshot_path": str(source)}


def _visual_manifest(deck, item, operation, warnings):
    from writer import update_visual

    package = deck.package
    part = item["part"]
    root = package.root(part)
    op = operation["op"]
    asset = operation.get("visual", operation.get("asset"))
    if not isinstance(asset, dict):
        raise ValueError(f"{op} needs a visual object")
    kind = asset.get("kind")
    desired = op.removeprefix("update_")
    if op != "add_visual" and kind != desired:
        raise ValueError(f"{op} expects visual.kind={desired!r}")
    target = None if op == "add_visual" else _select_shape(root, operation.get("selector"), visual=kind)
    if target is not None and target not in list(shape_tree(root)):
        raise ValueError("Visual editing requires a top-level shape; inspect its group before editing")
    before = xml(root)
    receipt = update_visual(package, part, root, target, asset, deck.size,
                            language=operation.get("language", "en-US"), warnings=warnings)
    if xml(root) != before:
        _write_part(package, part, root)
    return receipt


def _shapes_changed(old_root, new_root):
    def by_id(root):
        return {shape_props(shape).get("id"): xml(shape)
                for shape in _walk_shapes(root) if shape_props(shape) is not None}
    before, after = by_id(old_root), by_id(new_root)
    return sorted(key for key in before.keys() | after.keys()
                  if key is not None and before.get(key) != after.get(key))


def _one_change(package, baseline, deck, operation, editor_state):
    from writer import attach_notes, compose_slide

    op = operation["op"]
    before = after = None
    details = {}
    asset_receipt = None
    if op == "insert":
        data = operation.get("slide")
        if not isinstance(data, dict) or not isinstance(data.get("slide_id"), str) or not data["slide_id"]:
            raise ValueError("insert needs a slide object with a new slide_id")
        if data["slide_id"] in editor_state["used_ids"]:
            raise ValueError(f"Cannot reuse a slide ID in an edit run: {data['slide_id']!r}")
        editor_state["used_ids"].add(data["slide_id"])
        position = _position(operation, len(deck.records) + 1, len(deck.records) + 1)
        nearby = next((item for item in deck.records if item["slide_number"] == max(1, position - 1)), {})
        layout = _select_layout(deck, data, nearby.get("layout"))
        part = f"ppt/slides/p03Slide{editor_state['new_part']}.xml"
        while part in editor_state["used_parts"]:
            editor_state["new_part"] += 1
            part = f"ppt/slides/p03Slide{editor_state['new_part']}.xml"
        editor_state["used_parts"].add(part)
        receipts = compose_slide(package, part, layout, data, deck.size, warnings=editor_state["warnings"])
        editor_state["manifests"][part] = _generation_receipts(receipts)
        _register(package, deck.part, part, position, editor_state["new_number"])
        editor_state["new_number"] += 1
        editor_state["metadata"][part] = data.copy()
        details["position"] = position
    else:
        if operation.get("slide_number") is not None:
            base = _resolve(baseline.records, operation)
            item = next((item for item in deck.records if item["part"] == base["part"]), None)
            if item is None:
                raise ValueError(f"Slide {base['slide_id']} has already been removed")
        else:
            item = _resolve(deck.records, operation)
        part = item["part"]
        before = _describe_slide(deck, item)
        if op == "delete":
            deleted = _delete_slide(package, deck.part, item, editor_state["design"])
            details["package_part_removed"] = deleted
            if not deleted:
                editor_state["warnings"].append({"status": MISSING, "code": "deleted_slide_still_linked",
                    "slide_id": item["slide_id"], "source": part,
                    "reason": "Slide is absent from playback order but an existing package link still points to it."})
        elif op == "move":
            position = _position(operation, len(deck.records))
            if _set_order(package, deck.part, item, position):
                editor_state["moved"].add(part)
            details["position"] = position
        else:
            original_xml = package.parts[part]
            original_root = package.root(part)
            if op in {"update_chart", "update_table", "update_image", "add_visual"}:
                asset_receipt = _visual_manifest(deck, item, operation, editor_state["warnings"])
                details["visual"] = asset_receipt
                if asset_receipt is not None:
                    visual_records = editor_state["manifests"].setdefault(part, {}).setdefault("visuals", [])
                    previous = next((index for index, value in enumerate(visual_records)
                                     if value.get("element_id") == asset_receipt.get("element_id")), None)
                    if previous is None:
                        visual_records.append(asset_receipt)
                    else:
                        visual_records[previous] = asset_receipt
            elif op != "notes":
                root = package.root(part)
                changed = _text_edit(root, operation)
                if changed:
                    _write_part(package, part, root)
                    receipt = editor_state["manifests"].setdefault(part, {})
                    boxes = {str(box["shape_id"]): box for box in receipt.get("text_boxes", [])}
                    for shape in _walk_shapes(root):
                        props = shape_props(shape)
                        if props is None or props.get("id") not in changed:
                            continue
                        ident = props.attrib["id"]
                        boxes[ident] = {**boxes.get(ident, {}), "shape_id": ident, "role": _shape_role(shape),
                                        "bbox_emu": _shape_box(shape, deck.slide_layout(part)),
                                        "lines": paragraphs(shape.find("p:txBody", NS))}
                    receipt["text_boxes"] = list(boxes.values())
            if "notes" in operation:
                notes = "\n".join(_text_values(operation["notes"], "notes"))
                if notes != before["notes"]:
                    _duplicate_shared_notes(package, deck, part)
                    attach_notes(package, part, notes, operation.get("language", "en-US"))
                    editor_state["manifests"].setdefault(part, {})["notes_expected"] = notes.splitlines()
            elif op == "notes":
                raise ValueError("notes operation requires notes text")
            details["changed_element_ids"] = (_shapes_changed(original_root, package.root(part))
                                               if original_xml != package.parts[part] else [])
            _merge_semantics(editor_state["metadata"].setdefault(part, {}), operation)
    current = Deck(package)
    latest = next((record for record in current.records if record["part"] == part), None)
    if latest is not None:
        after = _describe_slide(current, latest)
    if op == "insert":
        details["changed_element_ids"] = [item["element_id"] for item in after["elements"]]
    if op == "delete":
        details["changed_element_ids"] = [item["element_id"] for item in before["elements"]]
    original_receipt, updated_receipt = _summary(before), _summary(after)
    if asset_receipt and asset_receipt.get("status") == MISSING:
        state = MISSING if original_receipt == updated_receipt else "partial"
    elif original_receipt == updated_receipt and op not in {"insert", "delete"} and not (
            op == "move" and before["slide_number"] != after["slide_number"]):
        state = "unchanged"
    else:
        state = "applied"
    return {
        "edit_id": operation["edit_id"], "op": op, "status": state, "part": part,
        "slide_id": (after or before)["slide_id"],
        "original_slide_number": before["slide_number"] if before else None,
        "new_slide_number": after["slide_number"] if after else None,
        "reason": operation.get("reason") or op,
        "source": _source_for(operation, editor_state["starter"], before),
        "before": original_receipt, "after": updated_receipt, **details,
    }


def _diff_rows(original, updated, records, moved):
    previous = {item["part"]: item for item in original}
    current = {item["part"]: item for item in updated}
    changed = defaultdict(list)
    for record in records:
        changed[record["part"]].append(record)
    rows = []
    for part in dict.fromkeys([*previous, *current, *changed]):
        before, after = previous.get(part), current.get(part)
        operations = changed[part]
        prev, new = _summary(before), _summary(after)
        if before is None and after is None:
            status = "inserted_and_deleted"
        elif after is None:
            status = "deleted"
        elif before is None:
            status = "inserted"
        elif prev != new:
            status = "modified_and_moved" if part in moved else "modified"
        else:
            status = "moved" if part in moved and before["slide_number"] != after["slide_number"] else "unchanged"
        old_number = before["slide_number"] if before else None
        new_number = after["slide_number"] if after else None
        def elements(page):
            return {shape["shape_id"]: shape for shape in (page or {}).get("elements", [])}
        old_shapes, new_shapes = elements(before), elements(after)
        changes = []
        for ident in sorted(old_shapes.keys() | new_shapes.keys()):
            left, right = old_shapes.get(ident, {}), new_shapes.get(ident, {})
            fields = {key: {"before": left.get(key), "after": right.get(key)}
                      for key in ("name", "paragraphs", "rows", "relationships", "bbox_emu")
                      if left.get(key) != right.get(key)}
            if fields:
                changes.append({"shape_id": ident, "kind": (right or left)["kind"], "fields": fields})
        rows.append({
            "element_changes": changes,
            "notes_changed": (before or {}).get("notes") != (after or {}).get("notes"),
            "slide_id": (after or before or operations[0])["slide_id"], "part": part, "status": status,
            "original_slide_number": old_number, "new_slide_number": new_number,
            "position_changed": old_number != new_number,
            "before": prev, "after": new,
            "edit_ids": [change["edit_id"] for change in operations],
            "reason": [change["reason"] for change in operations],
            "source": [change["source"] for change in operations],
            "changed_element_ids": sorted({identifier for change in operations
                                           for identifier in change.get("changed_element_ids", [])}),
        })
    return rows


def edit_deck(starter, destination, edits, snapshot_dir=None, *, slide_metadata=None):
    """Apply ordered, explicit operations with original slide numbers and stable IDs."""
    starter, destination = Path(starter).resolve(), Path(destination).resolve()
    snapshots = Path(snapshot_dir).resolve() if snapshot_dir else destination.parent / "snapshots"
    snapshot, fingerprint = _snapshot(starter, snapshots)
    if destination == snapshot:
        raise ValueError("Edit destination must differ from the rollback snapshot")
    baseline = Deck(Package.read(snapshot))
    package = Package.read(snapshot)
    design_parts = baseline.design_parts()
    original = _assemble_records(baseline, {}, {})
    metadata = {}
    for item in slide_metadata or []:
        base = _resolve(baseline.records, item)
        _merge_semantics(metadata.setdefault(base["part"], {}), item)
    editor_state = {
        "starter": starter, "metadata": metadata, "manifests": {}, "design": design_parts,
        "warnings": [], "moved": set(),
        "used_ids": {item["slide_id"] for item in baseline.records},
        "used_parts": set(package.parts), "new_part": 1,
        "new_number": max((item["presentation_id"] for item in baseline.records), default=255) + 1,
    }
    records, edit_ids = [], set()
    deck = Deck(package)
    for index, edit in enumerate(edits, 1):
        operation = {**edit, "edit_id": edit.get("edit_id") or f"edit-{index:02d}"}
        if operation["edit_id"] in edit_ids:
            raise ValueError(f"Duplicate edit_id: {operation['edit_id']!r}")
        if operation.get("op") not in CONTENTS | POSITION:
            raise ValueError(f"Unsupported edit operation: {operation.get('op')!r}")
        records.append(_one_change(package, baseline, deck, operation, editor_state))
        edit_ids.add(operation["edit_id"])
        deck = Deck(package)
    if not deck.records:
        raise ValueError("At least one slide must remain after editing")
    if len(baseline.records) != len(deck.records):
        _update_slide_counter(package, len(deck.records))
    # Number-only moves and position changes caused by neighbors cannot alter XML.
    protected = {item["part"] for item in baseline.records}
    protected -= {record["part"] for record in records if record["op"] in CONTENTS | {"delete"}
                  and record["status"] in {"applied", "partial"}}
    package_protected = set(design_parts)
    for part in protected:
        package_protected |= _slide_parts(baseline.package, part)
    _assert_protected(baseline.package, package, package_protected)
    package.write(destination)
    final = Deck(Package.read(destination))
    _assert_protected(baseline.package, final.package, package_protected)
    updated = _assemble_records(final, metadata, editor_state["manifests"])
    restore = _rollback_info(snapshot, fingerprint, destination)
    for record in records:
        record["rollback"] = restore
    diff = {
        "snapshot_path": str(snapshot), "snapshot_sha256": fingerprint, "rollback": restore,
        "starter_path": str(starter), "presentation_path": str(destination),
        "original_order": baseline.ordered, "final_order": final.ordered,
        "protected_design_parts": sorted(design_parts), "protected_slide_parts": sorted(protected),
        "protected_part_sha256": {part: digest(baseline.package.parts[part]) for part in sorted(package_protected)},
        "slides": _diff_rows(original, updated, records, editor_state["moved"]), "change_records": records,
    }
    return {"slides": updated, "uncertainty": editor_state["warnings"], "slide_diff": diff,
            "change_records": records}
