"""Independent verification of written ZIP parts, source preservation and output contracts."""

from collections import Counter, defaultdict
import re
import zlib

from assets import resolve_input
from casework import PRIVATE_USE, check_text, evidence_location_error, fingerprint, read_json
from content import notes_content, picture_blob, read_starter, table_content, text_key, visual_counter
from contract import REPORT_NAME, errors_for, file_entries, public_result
from layout import (FALSE, FLOORS, contained, estimate, figure_refs, font_ladder, footer_specs, glyph_width, insets,
                    master_style, overlap, template_obstacles, usable, valid)
from opc import (NS, PART_TYPE, PT, Deck, Package, bounds, digest, layout_placeholder, local, paragraphs,
                 ph_type, placeholder, q, rels_name, shape_props, shapes)
from rendering import BACKENDS, REQUIRED_CHECKS, inspect_pdf, pdf_header, preview_size


CORE = {"case_id", "status", "sources", "uncertainty", "change_records", "pptx_path", "artifacts",
        "render_report", "slide_records", "layout_mapping_records", "layout_fallback_records", "evidence_map",
        "speaker_notes"}
CONTROLLED_STYLES = {"title", "body", "caption", "number", "footer"}
VISUAL = {"image", "table", "chart", "native"}
EVIDENCE_STATES = {"observed_fact", "inference", "unverified_or_missing"}


def verify_recorded_file(output, record):
    if not isinstance(record, dict):
        raise ValueError("Artifact record must contain a real path and fingerprint")
    path = resolve_input(output, record.get("path"))
    measured = fingerprint(path)
    if measured != {"bytes": record.get("bytes"), "sha256": record.get("sha256")}:
        raise ValueError(f"Artifact fingerprint mismatch: {record.get('path')}")
    return path


def semantic_style(element):
    if element is None:
        return None
    return element.tag, sorted(element.attrib.items()), [semantic_style(child) for child in element]


def paragraph_sizes(para, default):
    props = para.find("a:pPr/a:defRPr", NS)
    size = int(props.get("sz", round(default * 100))) / 100 if props is not None else default
    explicit = [int(run.get("sz", round(size * 100))) / 100 for run in
                [*para.findall("a:r/a:rPr", NS), *para.findall("a:fld/a:rPr", NS), *para.findall("a:endParaRPr", NS)]]
    return explicit or [size]


def inspect_text(body, box, style, role, bound, errors, where, *, floor=None, table_pad=None):
    content = paragraphs(body)
    if not content or not any(row.strip() for row in content):
        return []
    props = body.find("a:bodyPr", NS)
    pad = insets(style, bound) if table_pad is None else (0, 0, 0, 0)
    keys = ("lIns", "tIns", "rIns", "bIns")
    if props is not None:
        pad = tuple(int(props.get(key, value)) for key, value in zip(keys, pad))
        if props.get("vert") not in {None, "horz"} or int(props.get("numCol", 1)) != 1:
            errors.append(f"{where}: unsupported internal vertical or multicolumn text")
        if props.find("a:normAutofit", NS) is not None or props.find("a:spAutoFit", NS) is not None:
            errors.append(f"{where}: adaptive shrinking or auto-expansion bypasses the fitting policy")
    if table_pad is not None:
        pad = tuple(value + margin for value, margin in zip(pad, table_pad))
    margin_height = box[3] - pad[1] - pad[3]
    used_height, fonts = 0, []
    for text, para in zip(content, body.findall("a:p", NS)):
        sizes = paragraph_sizes(para, style.get("size", FLOOR_DEFAULTS.get(role, 16)))
        fonts.extend(sizes)
        size = max(sizes)
        if min(sizes) < (floor if floor is not None else FLOORS.get(role, 10)):
            errors.append(f"{where}: font below readability floor ({min(sizes):g} pt)")
        if size <= 0:
            continue
        pp = para.find("a:pPr", NS)
        extra = 0
        factor = 1.23
        text_width = box[2]
        if pp is not None:
            text_width -= int(pp.get("marL", 0)) + int(pp.get("marR", 0)) + max(0, int(pp.get("indent", 0)))
            line_spacing = pp.find("a:lnSpc/a:spcPct", NS)
            line_points = pp.find("a:lnSpc/a:spcPts", NS)
            if line_spacing is not None:
                factor = max(factor, int(line_spacing.get("val", "123000")) / 100000)
            if line_points is not None:
                factor = max(factor, int(line_points.get("val", "0")) / (100 * size))
            for label in ("spcBef", "spcAft"):
                spc = pp.find(f"a:{label}/a:spcPts", NS)
                pct = pp.find(f"a:{label}/a:spcPct", NS)
                if spc is not None:
                    extra += int(spc.get("val", "0")) * PT / 100
                if pct is not None:
                    extra += int(pct.get("val", "0")) * PT * size / 100000
        line_width = (text_width - pad[0] - pad[2]) * 0.92
        if props is not None and props.get("wrap") == "none" and any(
                sum(map(glyph_width, line)) * size * PT > line_width for line in text.split("\n")):
            errors.append(f"{where}: unwrapped line exceeds available width")
        used, _ = estimate([text], (0, 0, text_width, box[3]), [size], pad, factor=factor, extra=extra)
        used_height += used
    if used_height > margin_height + 100:
        errors.append(f"{where}: text overflow ({int(used_height) if used_height != float('inf') else 'infinite'}"
                      f" EMU required, {margin_height} EMU available)")
    return fonts


FLOOR_DEFAULTS = {"title": 32, "body": 21, "footer": 10, "number": 10, "caption": 12, "table": 16}


def inspect_palette(body, style, role, errors, where):
    intended = style.get("fill")
    colors = {"table": {"bg1", "tx1"}, "caption": {"tx2"}, "footer": {"tx2"}, "number": {"tx2"}}.get(role, {"tx1"})
    for props in [*body.findall(".//a:rPr", NS), *body.findall(".//a:defRPr", NS)]:
        fill = props.find("a:solidFill", NS)
        if intended is not None:
            if semantic_style(fill) != semantic_style(intended):
                errors.append(f"{where}: text color differs from inherited placeholder color")
        elif fill is None or len(fill) != 1 or fill[0].tag != q("a:schemeClr") or fill[0].get("val") not in colors:
            errors.append(f"{where}: text color is detached from the target theme")
        category = "mj" if role == "title" else "mn"
        for script, suffix in (("latin", "lt"), ("ea", "ea"), ("cs", "cs")):
            font = props.find(f"a:{script}", NS)
            expected = style.get(script, f"+{category}-{suffix}")
            if font is None or font.get("typeface") != expected:
                errors.append(f"{where}: {script} font differs from target inheritance")


def inspect_native_palette(root, errors, where):
    color_tags = {q(f"a:{name}") for name in ("srgbClr", "scrgbClr", "sysClr", "prstClr", "hslClr")}
    font_tags = {q(f"a:{name}") for name in ("latin", "ea", "cs")}
    if any(element.tag in color_tags for element in root.iter()):
        errors.append(f"{where}: migrated native drawing color is detached from the target theme")
    if any(element.tag in font_tags and not re.fullmatch(r"\+(?:mn|mj)-(?:lt|ea|cs)", element.get("typeface", ""))
           for element in root.iter()):
        errors.append(f"{where}: migrated native drawing font is detached from the target theme")


def inspect_picture(pack, part, shape, box, record, errors, where):
    try:
        blob = picture_blob(pack, part, shape)
    except (ValueError, KeyError) as exc:
        errors.append(f"{where}: image payload is invalid: {exc}")
        return
    w, h = blob["size"]
    if not box or min(box[2:]) <= 0 or abs(box[2] * h / (box[3] * w) - 1) > 0.0008 + 2 / min(box[2:]):
        errors.append(f"{where}: image aspect ratio distorted")
    if record and record.get("container_emu") and box != contained(blob["size"], tuple(record["container_emu"])):
        errors.append(f"{where}: image does not match the centered aspect-fit placement")
    if record and (record.get("source_sha256") != digest(blob["data"]) or record.get("asset_type") != blob["asset_type"]):
        errors.append(f"{where}: image payload differs from the adaptation receipt")
    for path in ("p:blipFill/a:srcRect", "p:blipFill/a:stretch/a:fillRect"):
        element = shape.find(path, NS)
        if element is not None and any(int(value) for value in element.attrib.values()):
            errors.append(f"{where}: picture is cropped or stretched")
    if shape.find("p:blipFill/a:tile", NS) is not None:
        errors.append(f"{where}: repeated bitmap fill bypasses aspect-fit")


def inspect_table(table, box, errors, where):
    widths = [int(col.get("w", "0")) for col in table.findall("a:tblGrid/a:gridCol", NS)]
    rows = table.findall("a:tr", NS)
    heights = [int(row.get("h", "0")) for row in rows]
    if (not widths or not heights or min(widths + heights) < 1 or abs(sum(widths) - box[2]) > 4
            or abs(sum(heights) - box[3]) > 4):
        errors.append(f"{where}: editable table geometry does not match the native frame")
        return
    for i, row in enumerate(rows):
        cells = row.findall("a:tc", NS)
        if len(cells) != len(widths):
            errors.append(f"{where}: table row {i + 1} has an invalid cell count")
            continue
        for j, cell in enumerate(cells):
            body, props = cell.find("a:txBody", NS), cell.find("a:tcPr", NS)
            loc = f"{where} cell {i + 1},{j + 1}"
            if body is None or props is None:
                errors.append(f"{loc}: missing native cell content or properties")
                continue
            if cell.get("hMerge") in {"1", "true"} or cell.get("vMerge") in {"1", "true"}:
                continue
            fill = props.find("a:solidFill/a:schemeClr", NS)
            expected = "accent1" if i == 0 else "bg2" if i % 2 else "bg1"
            if fill is None or fill.get("val") != expected:
                errors.append(f"{loc}: table fill is detached from the target theme")
            span, row_span = int(cell.get("gridSpan", 1)), int(cell.get("rowSpan", 1))
            if span < 1 or row_span < 1 or j + span > len(widths) or i + row_span > len(heights):
                errors.append(f"{loc}: invalid cell merge extent")
                continue
            w, h = sum(widths[j:j + span]), sum(heights[i:i + row_span])
            pad = tuple(int(props.get(key, 0)) for key in ("marL", "marT", "marR", "marB"))
            inspect_text(body, (0, 0, w, h), {}, "table", False, errors, loc, table_pad=pad)
            inspect_palette(body, {}, "table", errors, loc)


def relationship_check(pack, presentation, errors):
    root_rels = pack.rels("")
    if len(root_rels) != 1 or next(iter(root_rels.values())).kind != "officeDocument":
        errors.append("Unexpected package root relationship")
    closure = pack.closure([presentation])
    extras = set(pack.parts) - closure - {rels_name("")}
    if extras:
        errors.append("Unreachable OPC parts (possible old-template residues): " + ", ".join(sorted(extras)[:8]))
    for part in sorted(closure):
        if not pack.types.get(part):
            errors.append(f"Missing content type for {part}")
        if part.endswith(".xml"):
            root = pack.root(part)
            if part.startswith("ppt/p02Content/"):
                inspect_native_palette(root, errors, part)
            for element in root.iter():
                if "\ufffd" in (element.text or "") or any("\ufffd" in value for value in element.attrib.values()):
                    errors.append(f"{part}: U+FFFD replacement character")
                    break
            # For authored parts, even an otherwise valid ZIP may have dangling embedded IDs.
            if re.search(r"/p02|/p02Content/", part):
                relations = pack.rels(part)
                for element in root.iter():
                    for attribute, rid in element.attrib.items():
                        if attribute.startswith("{" + NS["r"] + "}") and rid not in relations:
                            errors.append(f"{part}: unresolved embedded relationship {rid}")
    return len(closure)


def design_check(actual, target, starter, errors):
    source, pack = target.package, actual.package
    expected = target.template_graph()
    for part in sorted(expected):
        if pack.parts.get(part) != source.parts[part] or pack.types.get(part) != source.types[part]:
            errors.append(f"Target design graph changed or has old-template residue: {part}")
    if actual.size != target.size or actual.masters != target.masters or list(actual.layouts) != list(target.layouts):
        errors.append("Presentation-wide target slide size, master list, or layout registry differs")
    allowed = {name for name in expected if source.types[name] in PART_TYPE.values()}
    notes_master = pack.link(actual.part, "notesMaster")
    if not source.links(target.part, "notesMaster"):
        if pack.link(notes_master, "theme") not in set(target.themes.values()):
            errors.append("Generated notes master does not use a target theme")
        allowed.add(notes_master)
    foreign = actual.design_parts() - allowed
    if foreign:
        errors.append(f"Old-template residue or unexpected design part: {', '.join(sorted(foreign))}")
    if starter:
        new_hashes = {digest(source.parts[name]) for name in allowed & set(source.parts)}
        old_hashes = {digest(starter.package.parts[name]) for name in starter.design_parts()} - new_hashes
        residues = [part for part in pack.parts if pack.types.get(part) in PART_TYPE.values()
                    and digest(pack.parts[part]) in old_hashes]
        if residues:
            errors.append(f"Old-template residue from starting deck: {', '.join(sorted(residues))}")
    return notes_master


def verify_slides(actual, reference, rows, mapping, result, warnings, errors):
    pack = actual.package
    collected = {}
    all_map = {row.get("slide_id"): row for row in mapping}
    anchors = {}
    all_labels, references, numbered_images = set(), [], {}
    advertised_notes = {row.get("slide_id"): row for row in result.get("speaker_notes", [])}
    advertised_evidence = {row.get("slide_id"): row.get("evidence_ids") for row in result.get("page_evidence_map", [])}
    known = {key for entry in result.get("evidence_map", []) for field in ("label", "locator") if isinstance(entry.get(field), str)
             for key in figure_refs(entry[field])}
    unavailable = {key for err in result.get("uncertainty", []) if err.get("kind") == "figure_unavailable"
                   for key in figure_refs(err.get("label") or "")}
    declared_unresolved = {err.get("slide_id") for err in result.get("uncertainty", [])
                           if err.get("kind") == "figure_reference_unresolved"}
    evidence_ids = {item.get("evidence_id"): item.get("status") for item in result.get("evidence_map", [])}
    slide_ids = {row.get("slide_id") for row in rows}
    if (len(rows) != len(actual.ordered) or len(slide_ids) != len(rows) or set(all_map) != slide_ids
            or len(all_map) != len(mapping) or result.get("slide_count") != len(actual.ordered)):
        errors.append("Slide count, ordered parts and layout mapping receipt disagree")
    if set(advertised_notes) != slide_ids or len(advertised_notes) != len(result.get("speaker_notes", [])):
        errors.append("Speaker notes receipt does not cover every slide exactly once")
    if set(advertised_evidence) != slide_ids or len(advertised_evidence) != len(result.get("page_evidence_map", [])):
        errors.append("Page evidence receipt does not cover every slide exactly once")
    for idx, part in enumerate(actual.ordered, 1):
        record = rows[idx - 1] if idx <= len(rows) else {}
        sid = record.get("slide_id", f"slide-{idx}")
        layout = actual.slide_layout(part)
        if (record.get("slide_part") != part or record.get("layout_id") != layout["layout_id"]
                or record.get("layout_name") != layout["name"]
                or record.get("master") != layout["master"] or record.get("theme") != layout["theme"]
                or not record.get("template_inheritance")):
            errors.append(f"{sid}: slide receipt disagrees with actual layout, master or theme")
        map_record = all_map.get(sid, {})
        if any(map_record.get(k) != record.get(k) for k in ("layout_id", "layout_name", "master", "theme", "source_index",
                                                          "source_slide", "slide_part", "template_inheritance")):
            errors.append(f"{sid}: layout mapping differs from the native slide chain")
        if any(ref not in evidence_ids for ref in record.get("evidence_ids", [])):
            errors.append(f"{sid}: evidence mapping has dangling IDs")
        if result.get("status") == "success" and not any(evidence_ids.get(ref) in {"observed_fact", "inference"}
                                                           for ref in record.get("evidence_ids", [])):
            errors.append(f"{sid}: successful slide has no located evidence")
        if advertised_evidence.get(sid) != record.get("evidence_ids"):
            errors.append(f"{sid}: evidence IDs differ from the page evidence receipt")
        target = reference.layouts.get(layout["layout_id"])
        if not target:
            errors.append(f"{sid}: slide does not resolve to a sanctioned target layout")
            continue
        slide = pack.root(part)
        if (slide.find("p:cSld/p:bg", NS) is not None or slide.find("p:clrMapOvr", NS) is not None
                or slide.get("showMasterSp") in {"0", "false"}):
            errors.append(f"{sid}: old-template residue or direct slide background / color mapping override")
        notes, note_part = notes_content(actual, part)
        if (not note_part or note_part != record.get("notes_part")
                or pack.link(note_part, "slide") != part
                or pack.link(note_part, "notesMaster") != pack.link(actual.part, "notesMaster")):
            errors.append(f"{sid}: notesSlide or backlink/master is missing or wrong")
        note_receipt = advertised_notes.get(sid, {})
        if note_receipt.get("notes") != notes or note_receipt.get("notes_part") != note_part:
            errors.append(f"{sid}: actual speaker notes and receipt differ")
        expected_art = {elem["shape_id"]: elem for elem in record.get("elements", [])}
        if len(expected_art) != len(record.get("elements", [])):
            errors.append(f"{sid}: duplicate shape IDs in geometry receipt")
        used_ids, used_phs, occupied = set(), set(), []
        all_native_ids = [item.get("id") for item in slide.findall(".//p:cNvPr", NS)]
        if len(all_native_ids) != len(set(all_native_ids)):
            errors.append(f"{sid}: duplicate native shape IDs")
        base_obstacles = template_obstacles(target, actual.size)
        folio_number = int(actual.root.get("firstSlideNum", "1")) + idx - 1
        title_number, numbers = 0, 0
        footer_specs_by_type, flags = footer_specs(target)
        title_folios_disabled = record.get("role") == "cover" and actual.root.get("showSpecialPlsOnTitleSld") in FALSE
        expected_footers = {
            kind: spec for kind, spec in footer_specs_by_type.items()
            if kind != "sldNum" and any(line.strip() for line in spec["text"]) and not title_folios_disabled
        }
        actual_footers = Counter()
        parts_text, unadorned_body, linked_captions = [], [], set()
        for shape in shapes(slide):
            props = shape_props(shape)
            if props is None:
                errors.append(f"{sid}: unrecognized or extra slide shape")
                continue
            ident = int(props.get("id", "0"))
            shape_name = props.get("name", "")
            match = re.fullmatch(rf"P02\|{re.escape(sid)}\|([a-z]+)\|{ident}", shape_name)
            role = match[1] if match else "unknown"
            where = f"{sid} {role} shape {ident}"
            rec = expected_art.get(ident)
            if rec is None or rec.get("role") != role:
                errors.append(f"{where}: unexpected shape, possible old-template residue")
            used_ids.add(ident)
            ph = placeholder(shape)
            template_shape = layout_placeholder(ph, target["xml"]) if ph is not None else None
            if ph is not None:
                marker = (ph.get("idx", "0"), ph_type(ph))
                if template_shape is None or placeholder(template_shape) != ph or marker in used_phs:
                    errors.append(f"{where}: placeholder is duplicate or unmatched in the target layout")
                used_phs.add(marker)
            spec = usable(target, ph, template_shape) if template_shape is not None else None
            box = bounds(shape) or (spec["box"] if spec else None)
            if not valid(box, actual.size):
                errors.append(f"{where}: shape is outside slide bounds or has no inherited anchor")
                continue
            if rec and (list(box) != rec.get("bbox_emu") or ph != rec.get("placeholder")
                        or bool(rec.get("inherits_geometry")) != bool(spec and bounds(shape) is None)):
                errors.append(f"{where}: native EMU placement or placeholder differs from receipt")
            if spec and role in {"title", "number", "footer"} and bounds(shape) is not None:
                errors.append(f"{where}: title or folio bypasses target placeholder geometry")
            for prior_role, prior_box in occupied:
                if overlap(prior_box, box, 2500):
                    errors.append(f"{where}: overlap with {prior_role}")
            if any(overlap(region, box, 2500) for region in base_obstacles):
                errors.append(f"{where}: overlap with target template content")
            occupied.append((role, box))
            body = shape.find("p:txBody", NS)
            if body is not None:
                text = paragraphs(body)
                parts_text.extend(text)
                if role == "body":
                    unadorned_body.extend(text)
                if role == "caption" and rec and "visual_shape_id" in rec:
                    visual_id = rec["visual_shape_id"]
                    visual = expected_art.get(visual_id, {})
                    label = visual.get("label") or ""
                    expected_refs = set(figure_refs(label))
                    if (visual_id in linked_captions or visual.get("role") not in VISUAL or rec.get("label") != label
                            or expected_refs - set(figure_refs(" ".join(text)))):
                        errors.append(f"{where}: caption and native figure/table label do not match")
                    linked_captions.add(visual_id)
                if role in CONTROLLED_STYLES:
                    if rec and rec.get("text_sha256") != digest("\x1e".join(text).encode("utf-8")):
                        errors.append(f"{where}: actual text differs from the adaptation receipt")
                    if spec:
                        style = spec["style"]
                    elif role in {"title", "body"}:
                        style = master_style(target, role)
                    else:
                        style = {}
                        if role in {"footer", "number"}:
                            for item in footer_specs_by_type.values():
                                if item["box"] == box:
                                    style = item["style"]
                                    break
                    floor = 24 if role == "title" and record.get("role") == "cover" else FLOORS[role]
                    sizes = inspect_text(body, box, style, role, spec is not None, errors, where, floor=floor)
                    inspect_palette(body, style, role, errors, where)
                    if sizes and (any(size != rec.get("font_pt") for size in sizes) if rec else True):
                        errors.append(f"{where}: actual font level differs from declared readable tier")
                    if sizes and role in {"title", "body"} and any(
                        size not in font_ladder(role, style, record.get("role") == "cover") for size in sizes
                    ):
                        errors.append(f"{where}: type size is outside the template's role ladder")
                if role in {"title", "number", "footer"}:
                    if role == "title":
                        title_number += 1
                    if role == "number":
                        numbers += 1
                        fields = body.findall(".//a:fld", NS)
                        if len(fields) != 1 or fields[0].get("type") != "slidenum" or text != [str(folio_number)]:
                            errors.append(f"{where}: invalid slide-number field or value")
                        number_spec = footer_specs_by_type.get("sldNum")
                        if number_spec and valid(number_spec["box"], actual.size) and not any(
                            overlap(region, number_spec["box"]) for region in
                            [*base_obstacles, *(bbox for used, bbox in occupied[:-1] if used == "footer")]
                        ) and box != number_spec["box"]:
                            errors.append(f"{where}: slide-number geometry differs from the target anchor")
                    if role == "footer":
                        kind = ph_type(ph) if ph is not None else next(
                            (key for key, item in expected_footers.items() if item["box"] == box and item["text"] == text), None
                        )
                        if kind not in expected_footers or expected_footers[kind]["text"] != text or expected_footers[kind]["box"] != box:
                            errors.append(f"{where}: footer text or anchor differs from the target")
                        else:
                            actual_footers[kind] += 1
                    anchor = (target["layout_id"], record.get("role") == "cover", role, ph_type(ph) if ph else text[0] if role == "footer" and text else "")
                    if anchor in anchors and anchors[anchor] != box:
                        errors.append(f"{where}: title/footer/number anchor drift within the same layout")
                    anchors.setdefault(anchor, box)
            if role in VISUAL:
                label = props.get("descr", "")
                if rec and label != rec.get("label"):
                    errors.append(f"{where}: figure/table label mismatch")
                all_labels.update(figure_refs(label))
                if rec and rec.get("source_sha256"):
                    for ref in figure_refs(label):
                        if ref in numbered_images and numbered_images[ref] != rec["source_sha256"]:
                            warnings.append(f"{sid}: different image payloads share figure label {label}")
                        numbered_images.setdefault(ref, rec["source_sha256"])
                if role in {"chart", "native"} and rec:
                    dimensions = rec.get("original_size")
                    container = rec.get("container_emu")
                    if not dimensions or not container or box != contained(tuple(dimensions), tuple(container)):
                        errors.append(f"{where}: native visual differs from its aspect-fit placement")
            if shape.tag == q("p:pic"):
                inspect_picture(pack, part, shape, box, rec, errors, where)
            table = shape.find("a:graphic/a:graphicData/a:tbl", NS)
            if table is not None:
                inspect_table(table, box, errors, where)
                if rec and rec.get("fit") == "contain" and box != contained(
                    tuple(rec.get("original_size", [])), tuple(rec.get("container_emu", []))
                ):
                    errors.append(f"{where}: native table differs from its aspect-fit placement")
                parts_text.extend(text for row in table_content(table)[0] for text in row)
            if role == "native":
                inspect_native_palette(shape, errors, where)
                parts_text.extend(item.text for item in shape.findall(".//a:t", NS) if item.text)
                for embedded in shape.findall(".//p:pic", NS):
                    inspect_picture(pack, part, embedded, bounds(embedded), None, errors, f"{where} group picture")
        for value in [*parts_text, *notes]:
            if PRIVATE_USE.search(value):
                warnings.append(f"{sid}: private-use or unresolved CID glyph requires review")
        expected_number = flags.get("sldNum") not in FALSE and not title_folios_disabled
        issues = {item.get("kind") for item in result.get("uncertainty", []) if item.get("slide_id") == sid}
        unavailable_folios = {item.get("placeholder_type") for item in result.get("layout_fallback_records", [])
                              if item.get("slide_id") == sid and item.get("reason") in
                              {"no_valid_footer_anchor", "footer_capacity"}}
        if title_number != 1 and "title_capacity" not in issues:
            errors.append(f"{sid}: missing or duplicate title")
        if numbers != int(expected_number) and not (numbers == 0 and "sldNum" in unavailable_folios and "footer_unavailable" in issues):
            errors.append(f"{sid}: missing or duplicate slide-number field")
        for kind in expected_footers:
            if actual_footers[kind] != 1 and not (
                actual_footers[kind] == 0 and kind in unavailable_folios and "footer_unavailable" in issues
            ):
                errors.append(f"{sid}: missing or duplicate target {kind} footer")
        if used_ids != set(expected_art):
            errors.append(f"{sid}: geometry receipt does not cover every slide shape")
        collected[sid] = (idx, notes, parts_text, unadorned_body)
        references.append((sid, parts_text))
    for sid, paragraphs_ in references:
        for ref in {item for text in paragraphs_ for item in figure_refs(text)} - all_labels - known - unavailable:
            if sid not in declared_unresolved:
                errors.append(f"{sid}: figure/table reference lacks a matching label or source locator: {ref}")
    return collected, len(anchors)


def migration_check(actual, starter, rows, collected, result, errors):
    old = read_starter(starter)
    generated = read_starter(actual)
    groups = defaultdict(list)
    for row in rows:
        key = row.get("source_index")
        groups[key].append(row["slide_id"])
    if list(groups) != list(range(1, len(old) + 1)):
        errors.append("Full-deck migration failed to cover all source slides in order")
    for original in old:
        index = original["source_index"]
        selected = [collected[sid] for sid in groups.get(index, []) if sid in collected]
        if not selected:
            continue
        if any(row.get("source_slide") != original["source_part"] for row in rows if row.get("source_index") == index):
            errors.append(f"Source slide {index}: source path in layout receipt differs from the starting deck")
        if selected[0][1][:len(original["notes"])] != original["notes"]:
            errors.append(f"Source slide {index}: speaker notes content or order changed")
        full_text = "\n".join(text for _, notes, content, _ in selected for text in [*content, *notes])
        body = "".join(text for _, _, _, content in selected for text in content)
        remaining = [original["title"]] if not original["title_generated"] else []
        remaining.extend(original["paragraphs"])
        missing = [text for text in remaining if text_key(text) not in text_key(full_text) and text_key(text) not in text_key(body)]
        if missing:
            errors.append(f"Source slide {index}: {len(missing)} source text paragraphs were lost or altered")
        got = visual_counter([item for new, _, _, _ in selected for item in generated[new - 1]["visuals"]])
        want = visual_counter(original["visuals"])
        if want - got:
            stated = any(err.get("kind") == "visual_unplaced" and err.get("slide_id") in groups[index]
                         for err in result.get("uncertainty", []))
            if result.get("status") != "partial" or not stated:
                errors.append(f"Source slide {index}: image, table or chart payload changed or is missing")
        previous = Counter(tuple(item.text or "" for item in asset["shape"].findall(".//a:t", NS))
                           for asset in original["visuals"] if asset["kind"] == "native")
        current = Counter(tuple(item.text or "" for item in asset["shape"].findall(".//a:t", NS))
                          for new, _, _, _ in selected for asset in generated[new - 1]["visuals"] if asset["kind"] == "native")
        if previous - current and not any(err.get("kind") == "visual_unplaced" and err.get("slide_id") in groups[index]
                                          for err in result.get("uncertainty", [])):
            errors.append(f"Source slide {index}: editable drawing content changed or is missing")
    return len(old)


def render_check(result, output, errors):
    report = result.get("render_report")
    if not isinstance(report, dict) or report.get("status") not in {"not_run", "unavailable", "failed", "partial", "verified"}:
        errors.append("Malformed or missing render_report")
        return {}
    status, pdf, previews = report["status"], report.get("pdf"), report.get("previews", [])
    backend = report.get("backend")
    if (not isinstance(previews, list) or any(not isinstance(item, dict) for item in previews)
            or pdf is not None and not isinstance(pdf, dict)):
        errors.append("Malformed PDF or preview records")
        return report
    if status in {"failed", "unavailable", "not_run"} and (pdf or previews):
        errors.append("Unavailable renderer reports unexpected PDF/PNG artifacts")
    if status == "verified":
        count = result.get("slide_count")
        checks, tools = report.get("checks", []), report.get("tools", {})
        origins = report.get("check_origins")
        if (not pdf or len(previews) != count or report.get("pdf_pages") != count
                or not isinstance(checks, list) or not all(check in checks for check in REQUIRED_CHECKS)
                or not isinstance(origins, dict) or not all(origins.get(check) for check in REQUIRED_CHECKS)
                or not isinstance(tools, dict) or not isinstance(backend, str) or backend not in BACKENDS
                or backend.startswith("libreoffice+") and not (tools.get("soffice") or tools.get("libreoffice"))
                or backend.endswith("+poppler") and not tools.get("pdftoppm")
                or not re.fullmatch(r"[0-9a-f]{64}", str(report.get("pptx_sha256")))):
            errors.append("Verified render has missing or inconsistent exports or checks")
    if result.get("status") == "success" and status != "verified":
        errors.append("Success requires a verified actual render")
    artifacts = result.get("artifacts", {})
    if not isinstance(artifacts, dict) or pdf != artifacts.get("pdf") or previews != artifacts.get("previews", []):
        errors.append("Native export report does not match the artifact inventory")
    if result.get("pdf_path") != (pdf.get("path") if pdf else None):
        errors.append("PDF path differs from the native export report")
    paths = [item.get("path") for item in previews]
    if result.get("preview_paths", []) != paths or any(not isinstance(path, str) for path in paths) or len(set(paths)) != len(paths):
        errors.append("Preview path list does not match the unique native PNG exports")
    template_report = result.get("template_report", {})
    template_size = template_report.get("slide_size_emu") if isinstance(template_report, dict) else None
    if not isinstance(template_size, list) or len(template_size) != 2 or any(type(dim) is not int or dim < 1 for dim in template_size):
        template_size = None
    if pdf is not None:
        try:
            path = verify_recorded_file(output, pdf)
            if not pdf_header(path):
                errors.append(f"Invalid render artifact: missing PDF header ({path.name})")
            elif isinstance(backend, str) and backend.startswith("stdlib_pptx_pdf+"):
                dimensions = inspect_pdf(path)
                if len(dimensions) != report.get("pdf_pages") or template_size and any(
                    abs(w * PT - template_size[0]) > PT or abs(h * PT - template_size[1]) > PT for w, h in dimensions
                ):
                    errors.append("Standard-library PDF page count or dimensions differ from the report or template")
        except (ValueError, OSError, zlib.error) as exc:
            errors.append(f"Invalid render artifact: {exc}")
    for record in previews:
        try:
            path = verify_recorded_file(output, record)
            width, height = preview_size(path)
            if template_size and (min(width, height) < 160 or abs(width * template_size[1] / (height * template_size[0]) - 1) > 0.02):
                errors.append(f"Invalid render artifact: wrong PNG dimensions ({path.name})")
        except (ValueError, OSError) as exc:
            errors.append(f"Invalid render artifact: {exc}")
    return report


def verify(ctx, result, output, *, compare_fingerprint=True):
    errors, warnings = [], []
    stats = {"slides": 0, "target_layout_slides": 0, "native_parts": 0, "source_slides": 0, "alignment_groups": 0}
    if not isinstance(result, dict):
        return {"status": "failed", "errors": ["result.json must contain an object"], "warnings": [], **stats}
    errors.extend(errors_for(result, ctx.contract))
    engine_report = output / REPORT_NAME
    if public_result(result, ctx.contract) is not result and engine_report.is_file():
        try:
            report = read_json(engine_report)
            if public_result(report, ctx.contract) != result:
                errors.append("Closed-contract result differs from its adaptation report")
            else:
                result = report
        except (ValueError, OSError, AttributeError, TypeError) as exc:
            errors.append(f"Invalid adaptation report: {exc}")
    try:
        check_text(result, "result.json or adaptation report")
    except ValueError as exc:
        errors.append(str(exc))
    for path, required in file_entries(ctx.contract):
        if required:
            try:
                actual = resolve_input(output, path)
                if actual.stat().st_size == 0:
                    errors.append(f"Required artifact is empty: {path}")
                if path.casefold().endswith(".pdf") and path != result.get("pdf_path"):
                    errors.append(f"Required PDF is not part of the current render: {path}")
                if path.casefold().endswith(".pptx") and path != result.get("pptx_path"):
                    errors.append(f"Required Office file is not the current edited presentation: {path}")
            except (OSError, ValueError) as exc:
                errors.append(f"Missing required artifact {path}: {exc}")
    for key in sorted(CORE - result.keys()):
        errors.append(f"Missing runtime result field {key}")
    if result.get("case_id") != ctx.case_id:
        errors.append("case_id differs from the actual case manifest")
    if result.get("status") not in {"success", "partial", "failed"}:
        errors.append("Invalid status")
    if result.get("status") == "success" and result.get("uncertainty"):
        errors.append("Success is incompatible with recorded unresolved uncertainty")
    for key in ("sources", "uncertainty", "change_records", "slide_records", "layout_mapping_records",
                "layout_fallback_records", "evidence_map", "page_evidence_map", "speaker_notes"):
        if not isinstance(result.get(key), list) or any(not isinstance(item, dict) for item in result.get(key, [])):
            errors.append(f"Expected an array for {key}")
    if not isinstance(result.get("sources"), list) or any(
            not isinstance(item, dict) or not isinstance(item.get("source_id"), str) or not item["source_id"]
            for item in result["sources"]):
        errors.append("Malformed source fingerprint records")
    else:
        sources = {item.get("source_id"): item for item in result["sources"]}
        if len(sources) != len(result["sources"]):
            errors.append("Duplicate source_id in result")
        for source in ctx.sources:
            if source["role"] == "reviewed_plan" and source["source_id"] not in sources:
                continue
            record = sources.get(source["source_id"])
            if record is None:
                errors.append(f"Missing source fingerprint for {source['path']}")
            if record and any(
                record.get(field) != source[field] for field in ("path", "bytes", "sha256")
            ):
                errors.append(f"Actual source differs from recorded fingerprint: {source['path']}")
        verified_evidence = set()
        evidence_rows = result.get("evidence_map")
        for item in evidence_rows if isinstance(evidence_rows, list) else []:
            if not isinstance(item, dict):
                continue
            ident = item.get("evidence_id")
            if not isinstance(ident, str) or not ident or ident in verified_evidence:
                errors.append(f"Missing or duplicate evidence ID: {ident}")
            else:
                verified_evidence.add(ident)
            if item.get("status") not in EVIDENCE_STATES:
                errors.append(f"Evidence {ident} has an invalid state")
            if item.get("status") == "unverified_or_missing" and result.get("status") == "success":
                errors.append(f"Evidence {ident} is unresolved in a successful result")
            if item.get("status") in ("observed_fact", "inference"):
                source, locator = item.get("source_id"), item.get("locator")
                if not isinstance(source, str) or source not in sources or not isinstance(locator, str) or not locator.strip():
                    errors.append(f"Evidence {ident} lacks a known source and locator")
                else:
                    mismatch = evidence_location_error(ctx.texts().get(source), locator, item.get("excerpt"))
                    if mismatch:
                        errors.append(f"Evidence {ident}: {mismatch}")
    pptx_path = result.get("pptx_path")
    render_report = render_check(result, output, errors)
    if not pptx_path or not ctx.template:
        errors.append("Editable PPTX or target template is unavailable")
    else:
        try:
            path = resolve_input(output, pptx_path)
            measured = fingerprint(path)
            advertised = result.get("artifacts", {}).get("pptx")
            if compare_fingerprint and (not advertised or advertised.get("path") != pptx_path
                                        or any(advertised.get(key) != value for key, value in measured.items())):
                errors.append("Editable PPTX fingerprint differs from result.json")
            if render_report and render_report.get("pptx_sha256") not in {None, measured["sha256"]}:
                errors.append("Export report identifies a different PPTX version")
            actual = Deck(Package.read(path))
            target = Deck(Package.read(ctx.template))
            starter = Deck(Package.read(ctx.starting)) if ctx.starting else None
            stats["native_parts"] = relationship_check(actual.package, actual.part, errors)
            design_check(actual, target, starter, errors)
            rows, mapping = result.get("slide_records") or [], result.get("layout_mapping_records") or []
            stats["slides"] = len(actual.ordered)
            stats["target_layout_slides"] = sum(
                1 for part in actual.ordered
                if actual.slide_layout(part)["layout_id"] in target.layouts
                and actual.package.parts[actual.slide_layout(part)["layout_id"]] ==
                target.package.parts[actual.slide_layout(part)["layout_id"]]
            )
            collected, anchors = verify_slides(actual, target, rows, mapping, result, warnings, errors)
            stats["alignment_groups"] = anchors
            if starter:
                stats["source_slides"] = migration_check(actual, starter, rows, collected, result, errors)
            exact = ctx.constraints.get("slide_count")
            if exact and exact != len(actual.ordered):
                errors.append(f"Case requires {exact} slides, actual PPTX has {len(actual.ordered)}")
            for kind, expected in (("max_slides", lambda n: len(actual.ordered) <= n),
                                   ("min_slides", lambda n: len(actual.ordered) >= n)):
                if kind in ctx.constraints and not expected(ctx.constraints[kind]):
                    errors.append(f"Slide count violates {kind}={ctx.constraints[kind]}")
        except (ValueError, OSError, KeyError, AttributeError, TypeError, IndexError, SyntaxError) as exc:
            errors.append(f"PPTX verification failed: {exc}")
    return {"status": "failed" if errors else "passed", "errors": list(dict.fromkeys(errors)),
            "warnings": list(dict.fromkeys(warnings)), **stats}

