"""Read-only quality gates for the model, editable sources, and exported previews."""

from __future__ import annotations

from collections import Counter
import csv
import json
import svg_patch
from xml.parsers import expat
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
import struct
import xml.etree.ElementTree as ET

from contracts import (CORE, artifact_errors, artifact_path, as_schema, data_errors, fingerprint,
                       read_json, schema_errors)
from drawing import check_palette, render
from editing import validate_records
from exporter import Scene, FontResolver, inspect_exports, rendered_text_checks
from model import FACT, INFERENCE, MISSING, PANEL_IDS, ROLES, Sources, bound_text, check_id, numeric_tokens
from workflow import ALIASES, OUTPUTS, caption_bytes, point_map


INVALID = (expat.ExpatError, AttributeError, csv.Error, IndexError, InvalidOperation, KeyError, OSError, OverflowError,
           struct.error, TypeError, ValueError, ET.ParseError)


def read_object(path):
    value = read_json(path)
    if not isinstance(value, dict):
        raise ValueError(f'{Path(path).name} must be a JSON object')
    errors = data_errors(value)
    if errors:
        raise ValueError(errors[0])
    return value


def read_xml(raw, root):
    if re.search(rb'<!\s*(?:DOCTYPE|ENTITY)\b', raw, re.I):
        raise ValueError('XML document declarations cannot contain entity or document type definitions')
    node = ET.fromstring(raw.decode('utf-8'))
    if tag(node) != root:
        raise ValueError(f'Expected XML root {root}')
    return node


def tag(node):
    return node.tag.rsplit('}', 1)[-1]


def inventory(model):
    panels = model.get('panels', [])
    if not isinstance(panels, list) or any(not isinstance(panel, dict) for panel in panels):
        return []
    return [(panel.get('panel_id'), panel.get('role')) for panel in panels]


def check_model(model, sources, errors):
    if inventory(model) != list(zip(PANEL_IDS, ROLES)):
        errors.append('PANEL: model must contain p1/problem, p2/method, p3/results, and p4/takeaway in order')
        return
    evidence = {}
    for entry in model['evidence']:
        key = check_id(entry['evidence_id'], 'evidence_id')
        if key in evidence:
            errors.append(f'EVIDENCE: duplicate evidence {key}')
        evidence[key] = entry
        claimed = {name: value for name, value in entry.items() if name != 'evidence_id'}
        if claimed != sources.locate(entry):
            errors.append(f'EVIDENCE: locator details differ from source snapshot for {key}')
        if sources.entries[entry['source_id']]['role'] in ('spec', 'patch'):
            errors.append(f'EVIDENCE: {key} cites an editing or rendering specification as scientific material')

    def refs(ids, label, required):
        if not isinstance(ids, list) or any(not isinstance(item, str) for item in ids):
            errors.append(f'EVIDENCE: {label} has malformed evidence IDs')
            return False
        if (required and not ids) or any(item not in evidence for item in ids):
            errors.append(f'EVIDENCE: {label} lacks resolvable source evidence')
            return False
        return True

    def check_label(value, ids, label, state=None):
        if state not in (None, FACT, INFERENCE, MISSING):
            errors.append(f'EVIDENCE: {label} has unknown evidence classification')
        if refs(ids, label, state in (FACT, INFERENCE)):
            unsupported = numeric_tokens(value) - numeric_tokens(bound_text(model['evidence'], ids))
            if unsupported:
                errors.append(f'EVIDENCE: {label} includes unbound number(s) {", ".join(map(str, sorted(unsupported)))}')

    def check_item(item, key, field):
        label = check_id(item[key], key)
        check_label(item[field], item['evidence_ids'], label, item['status'])
        if item['status'] == INFERENCE and not item.get('reason', '').strip():
            errors.append(f'EVIDENCE: {label} inference needs a rationale')
        return label

    check_label(model['title'], model['title_evidence_ids'], 'figure title')
    ids = []
    for panel in model['panels']:
        pid = panel['panel_id']
        check_label(panel['title'], panel['title_evidence_ids'], f'{pid} title')
        if not (panel['items'] or panel.get('entities') or panel.get('chart')):
            errors.append(f'PANEL: {pid} has neither mapped content nor an honest placeholder')
        for entry in [*panel['items'], *panel['caption']]:
            ids.append(check_item(entry, 'item_id', 'text'))
        entities = {check_item(entry, 'entity_id', 'label') for entry in panel.get('entities', [])}
        ids.extend(entry['entity_id'] for entry in panel.get('entities', []))
        for edge in panel.get('edges', []):
            key = check_item(edge, 'edge_id', 'label')
            ids.append(key)
            if edge['source'] == edge['target'] or {edge['source'], edge['target']} - entities:
                errors.append(f'DRAWIO: {key} references missing or identical model endpoints')
        if (entities or panel.get('edges')) and pid != 'p2':
            errors.append(f'PANEL: method topology belongs in p2, found in {pid}')
        if panel.get('chart'):
            if pid != 'p3':
                errors.append(f'PANEL: quantitative encoding belongs in p3, found in {pid}')
            ids.extend(check_chart(panel['chart'], evidence, refs, check_label, errors))
    repeats = sorted(key for key, count in Counter(ids).items() if count > 1)
    if repeats:
        errors.append('EVIDENCE: duplicate model identifiers ' + ', '.join(repeats))


def check_chart(chart, evidence, refs, check_label, errors):
    kind, rows = chart['kind'], chart['rows']
    if kind not in ('bar', 'trend') or not (2 if kind == 'trend' else 1) <= len(rows) <= 6:
        errors.append('LEGEND: chart kind or drawable row count is outside the supported range')
    chart_ids = chart['evidence_ids']
    refs(chart_ids, 'chart', True)
    for channel in ('metric', 'condition', 'unit'):
        check_label(chart[channel], chart_ids, f'chart {channel}')
    columns = chart['columns']
    ids, labels, row_evidence = [], [], set()
    metadata = {channel: set() for channel in ('unit', 'condition', 'metric')}
    for row in rows:
        key = check_id(row['datum_id'], 'datum_id')
        ids.append(key)
        labels.append(row['label'])
        if not refs(row['evidence_ids'], key, True):
            continue
        matches = [evidence[eid] for eid in row['evidence_ids']
                   if evidence[eid]['source_id'] == chart['source_id'] and 'cells' in evidence[eid]]
        if len(matches) != 1 or set(row['evidence_ids']) - set(chart_ids):
            errors.append(f'EVIDENCE: {key} has no unique included raw table row')
            continue
        row_evidence.add(matches[0]['evidence_id'])
        cells = matches[0]['cells']
        for channel in ('label', 'value', 'unit', 'condition', 'metric'):
            column = columns.get(channel)
            displayed = row[channel] if channel in ('label', 'value') else chart[channel]
            source = cells.get(column)
            if channel in ('label', 'value') or source:
                if not isinstance(source, str) or ' '.join(source.split()) != displayed:
                    errors.append(f'EVIDENCE: {key} {channel} differs from raw table cell {column}')
            if channel in metadata and column in cells:
                metadata[channel].add(source)
    supporting_text = bound_text(evidence.values(), set(chart_ids) - row_evidence)
    for channel, observed in metadata.items():
        displayed = chart[channel]
        if displayed and not any(observed) and displayed not in supporting_text and not (
                channel == 'metric' and displayed == columns['value']):
            errors.append(f'EVIDENCE: chart {channel} has no supporting table column or source quote')
    if not chart['unit'] or len(labels) != len(set(labels)):
        errors.append('LEGEND: chart requires a measurement unit and distinct direct labels')
    return ids


def check_sources(result, out, case_path):
    entries = result['sources']
    if not isinstance(entries, list):
        raise ValueError('sources must be an array')
    if any(not isinstance(entry.get('version'), str) or not entry['version'] for entry in entries):
        raise ValueError('Each source snapshot needs a version')
    sources = Sources.from_output(out, entries)
    case_source = sources.entries.get('case', {})
    if case_source.get('role') != 'case' or sources.entries.get('task', {}).get('role') != 'task':
        raise ValueError('Original case and task snapshots are mandatory')
    if case_path is not None:
        actual = fingerprint(case_path)
        if any(case_source.get(key) != value for key, value in actual.items()):
            raise ValueError('Current input case differs from the recorded case snapshot')
    case = read_object(artifact_path(out, case_source['snapshot']))
    if not isinstance(case.get('case_id'), str) or not case['case_id'].strip():
        raise ValueError('Original case does not identify a case_id')
    return sources, case


def check_contract(out, result, case, errors, outputs=OUTPUTS):
    declared = as_schema(case.get('output_contract', {})) if case else {}
    expected_outputs = list(outputs)
    if declared.get('additionalProperties') is False:
        expected_outputs = [name for name in expected_outputs if name in declared['properties']]
    expected_schema = {
        'type': 'object', 'required': [*CORE, *expected_outputs],
        'properties': {
            'case_id': {'type': 'string', 'minLength': 1},
            'status': {'enum': ['success', 'partial']},
            'sources': {'type': 'array', 'minItems': 2},
            'uncertainty': {'type': 'array'},
            'change_records': {'type': 'array'},
        },
    }
    errors.extend(f'CONTRACT: {message}' for message in schema_errors(result, expected_schema))
    artifacts = result.get('artifacts', {})
    if not isinstance(artifacts, dict):
        errors.append('CONTRACT: artifacts must be an object of artifact references')
        artifacts = {}
    for field, value in [*result.items(), *artifacts.items()]:
        canonical = ALIASES.get(field, field)
        expected = OUTPUTS.get(canonical)
        if not expected:
            continue
        target = artifact_path(out, expected)
        try:
            if canonical in ('render_report', 'panel_point_map') and isinstance(value, dict):
                matches = value == read_object(target)
            elif canonical == 'panel_point_map' and isinstance(value, list):
                matches = value == read_object(target)['panels']
            else:
                actual = artifact_path(out, value)
                matches = actual.is_file() and target.is_file() and (
                    actual.resolve() == target.resolve() or fingerprint(actual) == fingerprint(target))
            if not matches:
                errors.append(f'CONTRACT: {field} must identify the canonical content in {expected}')
        except INVALID as exc:
            errors.append(f'CONTRACT: invalid reference for {field}: {exc}')
    if case and result.get('case_id') != case.get('case_id'):
        errors.append('CONTRACT: case_id differs from the original case')
    if case and 'output_contract' in case:
        contract = case['output_contract']
        errors.extend(f'CONTRACT: {message}' for message in schema_errors(result, declared))
        errors.extend(f'CONTRACT: {message}' for message in artifact_errors(out, contract, result))


def check_drawio(root, errors):
    diagrams = [item for item in root if tag(item) == 'diagram']
    if len(diagrams) != 1:
        errors.append('DRAWIO: graph must have exactly one editable diagram')
    cells = [item for item in root.iter() if tag(item) == 'mxCell']
    if not cells:
        errors.append('DRAWIO: no uncompressed editable mxCell inventory')
    index = {}
    for cell in cells:
        cid = cell.get('id')
        if cid is None or cid in index:
            errors.append(f'DRAWIO: missing or duplicate editable cell ID {cid!r}')
        index[cid] = cell
    for cid, cell in index.items():
        if 'parent' in cell.attrib and cell.get('parent') not in index:
            errors.append(f'DRAWIO: {cid} has a dangling parent cell')
        if cell.get('edge') == '1':
            source, target = cell.get('source'), cell.get('target')
            if (source == target or not all(key in index and index[key].get('vertex') == '1'
                                            for key in (source, target))):
                errors.append(f'DRAWIO: {cid} has dangling or missing source/target vertices')


def check_color_roles(actual, expected, errors):
    role = ' '.join(str(actual.get(key, '')) for key in ('id', 'data-role', 'data-layer', 'data-channel'))
    legend_or_mark = re.search(r'legend|swatch|datum|data.?mark|marker|channel|bar|hatch', role, re.I)
    color_attrs = {'fill', 'stroke', 'stroke-dasharray', 'stroke-opacity', 'stroke-width'}
    if legend_or_mark and any(actual.get(key) != expected.get(key) for key in color_attrs):
        errors.append(f'LEGEND: color or redundant shape encoding differs for {role.strip()}')


def xml_tree(node):
    content = re.sub(r'[ \t\n\r]+', ' ', node.text or '').strip(' ')
    return node.tag, tuple(sorted(node.attrib.items())), content, tuple(map(xml_tree, node))


def svg_panels(root):
    return [node for node in root if tag(node) == 'g' and node.get('data-panel-id')]


def check_svg_channels(root, chart, errors):
    panel = next((node for node in svg_panels(root) if node.get('data-panel-id') == 'p3'), None)
    if panel is None:
        return
    roles = ('data-mark', 'legend-swatch', 'value-label')
    expected = {row['datum_id']: row for row in chart.get('rows', [])} if chart else {}
    bindings = {key: {} for key in expected}
    for node in panel.iter():
        role = node.get('data-role')
        if role not in roles:
            continue
        key = node.get('data-datum-id')
        if key not in bindings or role in bindings[key]:
            errors.append(f'LEGEND: unexpected or duplicate {role} for {key}')
            continue
        bindings[key][role] = node
        row = expected[key]
        if (node.get('data-value') != row['value'] or node.get('data-unit') != chart['unit']
                or node.get('data-evidence-ids', '').split() != row['evidence_ids']
                or role == 'value-label' and (node.text or '').strip() != row['value']):
            errors.append(f'EVIDENCE: {role} for {key} disagrees with the exact source value or unit')
    channels = []
    for key, group in bindings.items():
        if set(group) != set(roles):
            errors.append(f'LEGEND: {key} needs one editable mark, swatch, and value label')
            continue
        mark, swatch = group['data-mark'], group['legend-swatch']
        color, outline, pattern = (mark.get(key, '') for key in ('fill', 'stroke', 'data-pattern'))
        if (not color or not outline or not pattern
                or color != mark.get('data-color') or color != swatch.get('data-color')
                or color != swatch.get('fill') or outline != swatch.get('stroke')
                or pattern != swatch.get('data-pattern')):
            errors.append(f'LEGEND: visual channel fill, outline, or grayscale cue differs for {key}')
        if re.fullmatch(r'#[0-9a-fA-F]{6}', color) and re.fullmatch(r'#[0-9a-fA-F]{6}', outline):
            channels.append({'datum_id': key, 'color': color, 'outline': outline, 'pattern': pattern})
        else:
            errors.append(f'LEGEND: {key} has no valid color and outline')
    if not check_palette(channels)['passed']:
        errors.append('LEGEND: chart palette or redundant grayscale cues failed')
    if chart and set(bindings) and all(set(group) == set(roles) for group in bindings.values()):
        check_chart_geometry(panel, chart, bindings, errors)


def check_chart_geometry(panel, chart, bindings, errors):
    """Calibrate plotted positions independently against the source decimal values."""
    nodes = {node.get('id'): node for node in panel.iter() if node.get('id')}
    rows = chart['rows']
    values = [Decimal(row['value']) for row in rows]
    low, high = min(Decimal(0), *values), max(Decimal(0), *values)
    span = high - low or Decimal(1)
    tolerance = .001  # Export coordinates carry four digits after the decimal.
    tracks = [node for node in panel.iter() if node.get('data-role') == 'chart-track']
    if chart['kind'] == 'bar' and len(tracks) != len(rows):
        errors.append('GEOMETRY: expected one bar scale track per source record')
        return

    def split(node):
        return float(node.attrib['x']), float(node.attrib['y']), float(node.attrib['width']), float(node.attrib['height'])

    for index, (row, value) in enumerate(zip(rows, values)):
        key = row['datum_id']
        mark = bindings[key]['data-mark']
        x, y, width, height = split(mark)
        if chart['kind'] == 'bar':
            start, _, length, _ = split(tracks[index])
            zero = start + length*float(-low/span)
            endpoint = start + length*float((value-low)/span)
            measured = (x, x + width)
            expected = tuple(sorted((zero, endpoint)))
            if mark.get('data-zero-indicator') == 'true' or mark.get('data-subpixel-indicator') == 'true':
                measured, expected = (x + width/2,), (zero,)
            if any(abs(actual - wanted) > tolerance for actual, wanted in zip(measured, expected)):
                errors.append(f'GEOMETRY: {key} bar does not agree with the source value on the linear scale')
        elif chart['kind'] == 'trend':
            _, baseline, _, _ = split(nodes['p3-trend-x'])
            _, _, _, extent = split(nodes['p3-trend-y'])
            expected_y = baseline - extent*float((value-low)/span)
            if abs(y + height/2 - expected_y) > tolerance:
                errors.append(f'GEOMETRY: {key} trend marker does not agree with the source value on the linear scale')


def check_svg_structure(actual, expected, errors):
    if xml_tree(actual) == xml_tree(expected):
        return
    errors.append('SVG: editable group structure, marks, or labels differ from the verified source model')
    expected_labels = Counter(' '.join((node.text or '').split()) for node in expected.iter() if tag(node) == 'text')
    actual_labels = Counter(' '.join((node.text or '').split()) for node in actual.iter() if tag(node) == 'text')
    for label in actual_labels - expected_labels:
        if numeric_tokens(label):
            errors.append(f'EVIDENCE: visible numeric label is absent from the authorized figure model: {label}')
    expected_ids = {node.get('id'): node for node in expected.iter() if node.get('id')}
    if any(count > 1 for count in Counter(node.get('id') for node in actual.iter() if node.get('id')).values()):
        errors.append('SVG: duplicate figure element ID')
    for node in actual.iter():
        counterpart = expected_ids.get(node.get('id'))
        if counterpart is not None:
            check_color_roles(node, counterpart, errors)


def check_exports(out, report, errors):
    svg = artifact_path(out, OUTPUTS['editable_svg'])
    pdf = artifact_path(out, OUTPUTS['pdf'])
    png = artifact_path(out, OUTPUTS['png'])
    for filename in (svg, pdf, png):
        actual = fingerprint(filename)['sha256']
        if report['artifacts_sha256'].get(filename.suffix[1:]) != actual:
            errors.append(f'EXPORT: {filename.name} fingerprint differs from its render report')
    if report.get('png_supersampling') != 2:
        errors.append('EXPORT: expected 2x PNG supersampling')
    layout = rendered_text_checks(Scene(svg), FontResolver())
    if layout != report['checks'].get('text_bounds'):
        errors.append('EXPORT: glyph bounds differ from the recorded inspection')
    checked = inspect_exports(svg, pdf, png, report['dpi'])
    for key, value in checked.items():
        if report['checks'].get(key + '_structure') != value:
            errors.append(f'EXPORT: {key.upper()} binary facts differ from the render report')
    if report['status'] not in ('passed', 'partial'):
        errors.append('EXPORT: render report failed its checks')


def check_text(svg_path, errors):
    layout = rendered_text_checks(Scene(svg_path), FontResolver())
    for label in layout['outside_page_labels']:
        errors.append(f'OVERFLOW: label crosses page boundary: {label}')
    for row in layout['outside_panel_labels']:
        errors.append(f"OVERFLOW: label crosses {row['panel_id']} boundary: {row['label']}")
    if layout['replacement_or_private_use']:
        errors.append('OVERFLOW: unexpected invalid Unicode in rendered text')


def check_caption(path, errors):
    content = path.read_text(encoding='utf-8')
    errors.extend(f'CAPTION: {message}' for message in data_errors(content))
    if not content.strip():
        errors.append('CAPTION: caption must have content')
    if sum(bool(re.match(r'^\s*```', line)) for line in content.splitlines()) % 2:
        errors.append('CAPTION: unpaired Markdown code fence')


def check_status(result, model, mapping, report, errors):
    uncertainty = result.get('uncertainty')
    if not isinstance(uncertainty, list):
        return
    if any(entry not in uncertainty for entry in model['uncertainty']):
        errors.append('CONTRACT: result omits model evidence limitations')
    details = {entry.get('detail') for entry in uncertainty if isinstance(entry, dict)}
    if any(note not in details for note in report['uncertainty']):
        errors.append('CONTRACT: result omits an export uncertainty')
    science_partial = bool(model['uncertainty']) or any(
        not any(item.get('status') != MISSING for item in panel['figure'])
        or any(item.get('status') == MISSING for item in panel['caption'])
        for panel in mapping['panels']
    )
    if result.get('status') == 'success' and (science_partial or report['status'] != 'passed'):
        errors.append('CONTRACT: success status exceeds the verified evidence or export quality')


def check_standalone(out, result, case_path, errors):
    store = Sources.from_output(out, result['sources'])
    patch = json.loads(store.text('patch'))
    entry = store.entries['starter']
    case = {'case_id': patch.get('case_id', Path(entry['file']).stem)}
    if 'case' in store.entries:
        case = json.loads(store.text('case'))
    if case_path and fingerprint(case_path)['sha256'] != store.entries['case']['sha256']:
        raise ValueError('Case snapshot differs')
    check_contract(out, result, case, errors, svg_patch.FILES)
    original = store.raw['starter']
    revised = svg_patch.apply(original, patch['svg_edits'])
    record = svg_patch.revision(original, revised, patch['svg_edits'])
    if result['change_records'] != [record]:
        raise ValueError('SVG edit inventory differs from replay')
    for key in ('preserved_ids', 'changed_ids'):
        if result.get(key, record[key]) != record[key]:
            raise ValueError(f'Incorrect {key}')
    svg = out / OUTPUTS['editable_svg']
    if svg.read_bytes() != revised:
        raise ValueError('SVG differs from byte-exact replay')
    for snapshot in record['snapshots'].values():
        if fingerprint(artifact_path(out, snapshot['path']))['sha256'] != snapshot['sha256']:
            raise ValueError('SVG revision hash mismatch')
    report = read_object(out / OUTPUTS['render_report'])
    check_exports(out, report, errors)
    check_text(svg, errors)
    expected = svg_patch.receipt(case, store, record, report, patch)
    if any(result[k] != expected[k] for k in ('status', 'uncertainty')):
        raise ValueError('Standalone status or uncertainty differs from export')


def verify(out, case_path=None):
    """Read every artifact again and return actionable gate failures."""
    out = Path(out).resolve()
    errors = []

    def gate(prefix, command, *args):
        try:
            return command(*args)
        except INVALID as exc:
            errors.append(f'{prefix}: {exc}')
            return None

    result = gate('CONTRACT', read_object, out / 'result.json')
    if result is None:
        return errors
    records = result.get('change_records')
    if isinstance(records, list) and any(isinstance(item, dict) and item.get('operation') == 'patch-svg'
                                         for item in records):
        gate('EDIT', check_standalone, out, result, case_path, errors)
        return errors
    source_data = gate('SOURCE', check_sources, result, out, case_path)
    sources, case = source_data or (None, None)
    gate('CONTRACT', check_contract, out, result, case, errors)
    model = gate('PANEL', read_object, out / OUTPUTS['model'])
    mapping = gate('PANEL', read_object, out / OUTPUTS['panel_point_map'])
    report = gate('EXPORT', read_object, out / OUTPUTS['render_report'])
    svg_path = out / OUTPUTS['editable_svg']
    drawio_path = out / OUTPUTS['editable_drawio']
    caption_path = out / OUTPUTS['caption']
    svg_raw = gate('SVG', svg_path.read_bytes)
    drawio_raw = gate('DRAWIO', drawio_path.read_bytes)
    actual_svg = gate('SVG', read_xml, svg_raw, 'svg') if svg_raw is not None else None
    actual_drawio = gate('DRAWIO', read_xml, drawio_raw, 'mxfile') if drawio_raw is not None else None
    gate('CAPTION', check_caption, caption_path, errors)

    if actual_svg is not None:
        actual_panels = [(panel.get('data-panel-id'), panel.get('data-role')) for panel in svg_panels(actual_svg)]
        if actual_panels != list(zip(PANEL_IDS, ROLES)):
            errors.append('PANEL: SVG requires four editable scientific panels in reading order')
        gate('OVERFLOW', check_text, svg_path, errors)
        if isinstance(result.get('change_records'), list):
            revisions = gate('EDIT', validate_records, out, result['change_records'], svg_raw)
            if revisions:
                errors.extend(revisions)
    if actual_drawio is not None:
        gate('DRAWIO', check_drawio, actual_drawio, errors)
    if report is not None:
        gate('EXPORT', check_exports, out, report, errors)

    if model is None:
        return errors
    if model.get('case_id') != result.get('case_id'):
        errors.append('CONTRACT: model and result disagree on case_id')
    if inventory(model) != list(zip(PANEL_IDS, ROLES)):
        errors.append('PANEL: model requires four scientific panels in reading order')
        return errors
    if sources is not None:
        gate('EVIDENCE', check_model, model, sources, errors)
    if actual_svg is not None:
        gate('LEGEND', check_svg_channels, actual_svg, model['panels'][2].get('chart'), errors)

    scene = gate('PANEL', render, model)
    if scene is None:
        return errors
    expected_svg = gate('SVG', read_xml, scene['svg'], 'svg')
    expected_drawio = gate('DRAWIO', read_xml, scene['drawio'], 'mxfile')
    if actual_svg is not None and expected_svg is not None:
        gate('SVG', check_svg_structure, actual_svg, expected_svg, errors)
    if actual_drawio is not None and expected_drawio is not None and xml_tree(actual_drawio) != xml_tree(expected_drawio):
        errors.append('DRAWIO: cells, labels, direction, or rendering styles differ from the verified model')
    expected_map = gate('PANEL', point_map, model, scene)
    if expected_map is not None:
        if mapping != expected_map:
            errors.append('PANEL: panel-point map differs from the model, source evidence, or graphic placement')
        canonical_caption = gate('CAPTION', caption_bytes, model, expected_map)
        if canonical_caption is not None and gate('CAPTION', caption_path.read_bytes) != canonical_caption:
            errors.append('CAPTION: displayed source mapping differs from the panel and caption decisions')
        if report is not None:
            gate('CONTRACT', check_status, result, model, expected_map, report, errors)
    return list(dict.fromkeys(errors))
