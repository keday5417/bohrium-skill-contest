"""Check the model, the delivered XML and exports, and the case contract."""

from __future__ import annotations

import math
from pathlib import Path
import re
import xml.etree.ElementTree as ET

from contracts import CORE, artifact_errors, artifact_path, as_schema, data_errors, fingerprint, read_json, schema_errors
from drawing import CHANNELS, edge_points, port_xy, render_drawio, text_width
from exporter import pdf_dimensions, png_dimensions
from intake import STEP_ID, STEP_PREFIX


KINDS = ('apparatus', 'process_flow', 'technical_route')
EVIDENCE_STATES = ('observed_fact', 'inference', 'unverified_or_missing')
NUMBER = re.compile(r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?')


def tags(root, name):
    return [item for item in root.iter() if item.tag.rsplit('}', 1)[-1] == name]


def indexed(items, key, errors, kind):
    found = {}
    for item in items:
        name = item.get(key) if isinstance(item, dict) else None
        if not isinstance(name, str) or not name.strip():
            errors.append(f'IDENTIFIER: {kind} lacks {key}')
        elif name in found:
            errors.append(f'IDENTIFIER: duplicate {kind} {name}')
        else:
            found[name] = item
    return found


def model_errors(spec):
    errors = []
    kind = spec.get('diagram_kind')
    if kind not in KINDS:
        errors.append(f'MODEL: unsupported diagram kind {kind}')
    nodes = indexed(spec.get('nodes', []), 'id', errors, 'node')
    stages = indexed(spec.get('stages', []), 'stage_id', errors, 'stage')
    ports = {name: indexed(node.get('ports', []), 'port_id', errors, f'port on {name}') for name, node in nodes.items()}
    for name, node in nodes.items():
        if not isinstance(node.get('label'), str) or not node['label'].strip():
            errors.append(f'MODEL: node {name} lacks a label')
        if node.get('stage_id') and node['stage_id'] not in stages:
            errors.append(f'MODEL: node {name} refers to unknown stage {node["stage_id"]}')
        if kind == 'technical_route' and stages and not node.get('stage_id'):
            errors.append(f'MODEL: route node {name} lacks a stage')
        for label, port in ports[name].items():
            if port.get('direction') not in ('in', 'out', 'both'):
                errors.append(f'DIRECTION: unknown direction for {name}.{label}')
            if port.get('side', 'left') not in ('left', 'right', 'top', 'bottom'):
                errors.append(f'PORT: invalid side on {name}.{label}')
            offset = port.get('offset', .5)
            if not isinstance(offset, (int, float)) or not 0 <= offset <= 1:
                errors.append(f'PORT: invalid offset on {name}.{label}')
    placed = []
    for name, node in nodes.items():
        if not all(k in node for k in ('x', 'y', 'width', 'height')):
            continue
        x, y, w, h = (node[k] for k in ('x', 'y', 'width', 'height'))
        if min(x, y) < 0 or min(w, h) <= 0 or x+w > spec.get('width', math.inf) or y+h > spec.get('height', math.inf):
            errors.append(f'BOUNDS: invalid node rectangle {name}')
        for other, a, b, c, d in placed:
            if x < a+c and a < x+w and y < b+d and b < y+h:
                errors.append(f'OVERLAP: nodes {other} and {name}')
        placed.append((name, x, y, w, h))
    steps = spec.get('step_order', [])
    if kind == 'process_flow':
        nonsteps = {'terminal', 'waste', 'outlet', 'junction', 'merge', 'split', 'start', 'end', 'input', 'output'}
        numbered = {name for name, node in nodes.items() if node.get('kind') not in nonsteps or name in steps}
        if len(steps) != len(set(steps)) or set(steps) != numbered:
            errors.append('STEP_ORDER: each process step must occur in the body sequence exactly once')
        body = spec.get('body_order', spec.get('text_step_order'))
        if body is not None and body != steps:
            errors.append('STEP_ORDER: figure sequence differs from the supplied body sequence')
        previous, suffix = 0, ""
        for name in steps:
            node = nodes.get(name, {})
            fields = [node[k] for k in ('step_number', 'number', 'sequence_number') if node.get(k) is not None]
            for value in (node.get('label'), node.get('source_label')):
                label = STEP_PREFIX.match(value or '')
                if label:
                    fields.append(label[1] or label[2])
            fields.extend(v for v in (name, node.get('step_id', '')) if STEP_ID.fullmatch(v))
            tokens = [STEP_ID.fullmatch(str(v).strip()) for v in fields]
            numbers = {(int(m[1]), (m[2] or '').lower()) for m in tokens if m}
            major, branch = next(iter(numbers), (previous + 1, ''))
            continuation = (major == previous and suffix and branch and
                            (suffix.isalpha() and branch.isalpha() and branch > suffix or
                             suffix.startswith('.') and branch.startswith('.') and int(branch[1:]) > int(suffix[1:])))
            if not all(tokens) or len(numbers) > 1 or (major != previous + 1 and not continuation):
                errors.append(f'STEP_ORDER: inconsistent or out-of-order step {name} with {fields}')
            previous, suffix = major, branch
    order = {name: index for index, name in enumerate(steps)}
    stage_order = {name: index for index, name in enumerate(stages)}
    for name, edge in indexed(spec.get('edges', []), 'edge_id', errors, 'edge').items():
        if edge.get('channel') not in CHANNELS:
            errors.append(f'CHANNEL: unknown flow type on {name}')
        ends = []
        for side, needed in (('source', 'out'), ('target', 'in')):
            node = edge.get(side)
            port = edge.get(side + '_port')
            ends.append(node)
            if node not in nodes:
                errors.append(f'ENDPOINT: {name} has unresolved {side} {node!r}')
            elif port is not None and port not in ports[node]:
                errors.append(f'ENDPOINT: {name} has unresolved {side} port {node}.{port}')
            elif port is not None and ports[node][port].get('direction') not in (needed, 'both'):
                errors.append(f'DIRECTION: {name} {side} conflicts with {node}.{port} direction')
            expected = edge.get('expected_' + side)
            if expected is not None and expected != node:
                errors.append(f'DIRECTION: {name} {side} differs from recorded direction')
        source, target = ends
        if source in nodes and target in nodes and source == target and not edge.get('recycle'):
            errors.append(f'DIRECTION: self-connection {name} requires an explicit recycle loop')
        if edge.get('recycle') or edge.get('feedback'):
            continue
        if (kind == 'process_flow' and edge.get('channel') == 'material'
                and source in order and target in order and order[source] >= order[target]):
            errors.append(f'DIRECTION: {name} points against process order without a recycle designation')
        if kind == 'technical_route' and source in nodes and target in nodes:
            source_phase = stage_order.get(nodes[source].get('stage_id'), 0)
            target_phase = stage_order.get(nodes[target].get('stage_id'), 0)
            if source_phase > target_phase:
                errors.append(f'DIRECTION: {name} points against stage order without a feedback designation')
    for name, inset in indexed(spec.get('insets', []), 'element_id', errors, 'inset').items():
        if inset.get('target') not in nodes:
            errors.append(f'ENDPOINT: inset {name} has no target node')
    labels = spec.get('legend')
    if isinstance(labels, dict):
        for name, entry in labels.items():
            if name not in CHANNELS or not isinstance(entry, dict):
                errors.append(f'LEGEND: unrecognized flow entry {name}')
                continue
            style = CHANNELS[name]
            for key, aliases in (('color', ('color', 'stroke')), ('dash', ('dash', 'dasharray', 'stroke-dasharray'))):
                for alias in aliases:
                    if alias in entry and str(entry[alias]) != style[key]:
                        errors.append(f'LEGEND: {name} {key} violates the common flow style')
    errors.extend(data_errors(spec))
    return errors


def coordinates(value):
    return [float(part) for part in NUMBER.findall(value or '')]


def close(first, second, tolerance=.04):
    return len(first) == len(second) and all(math.isfinite(a) and abs(a - b) <= tolerance for a, b in zip(first, second))


def group_by_role(root, role, key='data-element-id'):
    found = {}
    for item in tags(root, 'g'):
        if item.get('data-role') == role:
            identifier = item.get(key) or item.get('data-element-id')
            found.setdefault(identifier, []).append(item)
    return found


def one_group(groups, identifier, errors, role):
    items = groups.get(identifier, [])
    if len(items) != 1:
        errors.append(f'SVG_{role}: expected exactly one group for {identifier}, found {len(items)}')
    return items[0] if items else None


def stroke_matches(item, style):
    dash = item.get('stroke-dasharray', '').strip()
    return (item.get('stroke', '').lower() == style['color'].lower()
            and (dash in ('', 'none') if not style['dash'] else close(coordinates(dash), coordinates(style['dash']))))


def svg_errors(root, spec):
    errors = []
    viewport = coordinates(root.get('viewBox'))
    if root.tag.rsplit('}', 1)[-1] != 'svg' or not close(viewport, [0, 0, spec['width'], spec['height']]):
        errors.append('SVG_BOUNDS: viewBox does not match saved canvas')
    layer_ids = {item.get('id') for item in tags(root, 'g')}
    if not {'layer-background', 'layer-stages', 'layer-edges', 'layer-nodes', 'layer-insets', 'layer-legend'} <= layer_ids:
        errors.append('SVG_LAYERS: expected editable layers are missing')
    edge_groups = group_by_role(root, 'edge', 'data-edge-id')
    node_groups = group_by_role(root, 'node', 'data-node-id')
    step_labels = {name: f'S{i}' for i, name in enumerate(spec.get('step_order', []), 1)}
    for node in spec.get('nodes', []):
        identifier = node['id']
        group = one_group(node_groups, identifier, errors, 'NODE')
        if group is None:
            continue
        outline = next((item for item in tags(group, 'rect') if item.get('class') == 'node-outline'), None)
        axes = ('x', 'y', 'width', 'height')
        if outline is None or not close([float(outline.get(key, 'nan')) for key in axes], [node[key] for key in axes]):
            errors.append(f'SVG_NODE: outline geometry differs from the model on {identifier}')
        left, top, width, height = (node[key] for key in axes)
        for item in tags(group, 'text'):
            if item.get('class') not in ('node-label', 'node-detail', 'step-badge'):
                continue
            x, y, size = (float(item.get(key, 'nan')) for key in ('x', 'y', 'font-size'))
            text = ''.join(item.itertext())
            if not (left <= x and x + text_width(text, size) <= left + width + .1
                    and top <= y - size * .8 and y + size * .22 <= top + height + .1):
                errors.append(f'SVG_BOUNDS: label or parameter exceeds the fixed node box on {identifier}')
                break
        dots = {item.get('data-port-id'): item for item in tags(group, 'circle') if item.get('class') == 'node-port'}
        for port in node.get('ports', []):
            port_id = port['port_id']
            dot = dots.get(port_id)
            if (dot is None or dot.get('data-direction') != port['direction']
                    or not close([float(dot.get(axis, 'nan')) for axis in ('cx', 'cy')], port_xy(node, port))):
                errors.append(f'SVG_PORT: location or direction differs on {identifier}.{port_id}')
        if identifier in step_labels and spec.get('diagram_kind') == 'process_flow':
            expected = 'S' + str(node.get('step_number', step_labels[identifier])).lstrip('Ss')
            badges = [item.text for item in tags(group, 'text') if item.get('class') == 'step-badge']
            if badges != [expected]:
                errors.append(f'STEP_ORDER: rendered badge for {identifier} must be {expected}')
    for edge in spec.get('edges', []):
        name = edge['edge_id']
        channel = edge.get('channel')
        if channel not in CHANNELS:
            continue
        group = one_group(edge_groups, name, errors, 'EDGE')
        if group is None:
            continue
        if any((group.get('data-' + key.replace('_', '-')) or '') != (edge.get(key) or '')
               for key in ('source', 'target', 'source_port', 'target_port')):
            errors.append(f'DIRECTION: SVG endpoints differ from the model on {name}')
        if group.get('data-channel') != channel:
            errors.append(f'CHANNEL: SVG flow differs from the model on {name}')
        line = next((item for item in tags(group, 'polyline') if item.get('class') == 'edge-line'), None)
        head = next((item for item in tags(group, 'polygon') if item.get('class') == 'edge-head'), None)
        expected = edge_points(spec, edge)
        if line is None or head is None or len(expected) < 2:
            errors.append(f'ENDPOINT: SVG lacks a joined route and arrowhead on {name}')
            continue
        points = coordinates(line.get('points'))
        tip = coordinates(head.get('points'))
        if not close(points, [number for pair in expected for number in pair]) or len(tip) != 6 or not close(tip[:2], points[-2:]):
            errors.append(f'DIRECTION: SVG route or arrow tip is reversed, disconnected, or off its ports on {name}')
        elif points[-2:] == points[-4:] or sum((points[-2+i] - points[-4+i]) * (tip[i] - (tip[2+i] + tip[4+i]) / 2)
                                               for i in (0, 1)) <= 0:
            errors.append(f'DIRECTION: SVG arrowhead points away from its target on {name}')
        style = CHANNELS[channel]
        if not stroke_matches(line, style) or head.get('fill', '').lower() != style['color'].lower():
            errors.append(f'CHANNEL: SVG stroke or arrowhead disagrees with {channel} on {name}')
    legend_layer = next((item for item in tags(root, 'g') if item.get('id') == 'layer-legend'), None)
    for channel in CHANNELS:
        candidates = [item for item in legend_layer.iter() if item.get('data-channel') == channel] if legend_layer is not None else []
        lines = [line for item in candidates for line in item.iter() if line.tag.rsplit('}', 1)[-1] in ('line', 'polyline')]
        label = ' '.join(''.join(text.itertext()) for item in candidates for text in tags(item, 'text'))
        heads = [head for item in candidates for head in tags(item, 'polygon') if head.get('class') == 'edge-head']
        if (len(candidates) != 1 or len(lines) != 1 or not stroke_matches(lines[0], CHANNELS[channel])
                or len(heads) != 1 or heads[0].get('fill', '').lower() != CHANNELS[channel]['color'].lower()
                or CHANNELS[channel]['label'] not in label):
            errors.append(f'LEGEND: missing or inconsistent SVG sample for {channel}')
    known = {edge['edge_id'] for edge in spec.get('edges', [])}
    if set(edge_groups) - known:
        errors.append('SVG_EDGE: untracked edge groups in SVG')
    if len(viewport) == 4:
        for tag in ('rect', 'circle', 'ellipse', 'line', 'polyline', 'polygon', 'text'):
            for item in tags(root, tag):
                if any(not math.isfinite(value) for value in coordinates(' '.join(item.attrib.values()))):
                    errors.append('SVG_BOUNDS: non-finite geometry')
                    break
                if tag == 'text' and item.get('x') and item.get('y'):
                    x, y = float(item.get('x')), float(item.get('y'))
                    if x < -1 or x > viewport[2] + 1 or y < 0 or y > viewport[3] + 1:
                        errors.append(f'SVG_BOUNDS: text anchor outside canvas at {x:g},{y:g}')
    errors.extend(data_errors(''.join(root.itertext()), 'SVG text'))
    return errors


def cell_style(cell):
    return dict(part.split('=', 1) for part in (cell.get('style') or '').split(';') if '=' in part)


def drawio_errors(root, spec):
    errors = []
    if root.tag not in ('mxfile', 'mxGraphModel'):
        return ['DRAWIO: invalid document root']
    expected_root = ET.fromstring(render_drawio(spec))
    expected = {cell.get('id'): cell for cell in tags(expected_root, 'mxCell') if cell.get('edge') == '1'}
    cells = {}
    for cell in tags(root, 'mxCell'):
        cell_id = cell.get('id')
        if cell_id in cells or cell_id is None:
            errors.append(f'DRAWIO: duplicate or missing cell identifier {cell_id!r}')
        cells[cell_id] = cell
    actual = {name: cell for name, cell in cells.items() if cell.get('edge') == '1'}
    if actual.keys() != expected.keys():
        errors.append('DRAWIO: editable connector inventory differs from the model')
    for name, cell in actual.items():
        for side in ('source', 'target'):
            endpoint = cell.get(side)
            if not endpoint or endpoint not in cells or cells[endpoint].get('vertex') != '1':
                errors.append(f'DRAWIO_ENDPOINT: {name} is missing a valid {side} cell')
            elif name in expected and endpoint != expected[name].get(side):
                errors.append(f'DRAWIO_DIRECTION: {name} has incorrect {side} {endpoint}')
        if name in expected:
            style, reference = cell_style(cell), cell_style(expected[name])
            for key in ('strokeColor', 'dashed', 'dashPattern', 'startArrow', 'endArrow', 'exitX', 'exitY', 'entryX', 'entryY'):
                if style.get(key) != reference.get(key):
                    errors.append(f'DRAWIO_CHANNEL: {name} differs from its {key} convention')
            for key in ('data-edge-id', 'data-channel'):
                if cell.get(key) != expected[name].get(key):
                    errors.append(f'DRAWIO_CHANNEL: {name} differs in {key}')
    errors.extend(data_errors([cell.get('value', '') for cell in cells.values()], 'draw.io text'))
    return errors


def xml(path):
    raw = Path(path).read_bytes()
    if b'<!ENTITY' in raw.upper():
        raise ValueError(f'Unsupported XML declaration in {path}')
    return ET.fromstring(raw)


def verify(out, case=None):
    out = Path(out).resolve()
    errors = []
    try:
        spec, result = read_json(out / 'spec.json'), read_json(out / 'result.json')
        if not isinstance(spec, dict) or not isinstance(result, dict):
            return ['RESULT: saved specification and result must be JSON objects']
    except (OSError, ValueError) as exc:
        return [f'RESULT: {exc}']
    errors.extend(data_errors(result))
    errors.extend(data_errors(spec))
    for key in ('change_records', 'sources'):
        if result.get(key) != spec.get(key, []):
            errors.append(f'RESULT: saved {key} differs')
    if spec.get('uncertainty') and result.get('status') == 'success':
        errors.append('RESULT: unresolved specification cannot be successful')
    errors.extend(f'CONTRACT: $.{field} required field missing' for field in CORE if field not in result)
    if not isinstance(result.get('case_id'), (str, int)) or result.get('case_id') in ('', None) or result.get('case_id') != spec.get('case_id'):
        errors.append('CONTRACT: result case_id differs from the saved input case ID')
    if result.get('status') not in ('success', 'partial', 'failed'):
        errors.append('RESULT: unrecognized status')
    if result.get('status') == 'success' and result.get('uncertainty'):
        errors.append('RESULT: success disallows unresolved uncertainty')
    if result.get('status') in ('partial', 'failed') and not result.get('uncertainty'):
        errors.append('RESULT: partial or failed output requires an uncertainty record')
    for name in ('sources', 'uncertainty', 'change_records'):
        if not isinstance(result.get(name), list):
            errors.append(f'RESULT: {name} must be an array')
    contract = spec.get('output_contract', {})
    if 'output_contract' not in result or result['output_contract'] != contract:
        errors.append('CONTRACT: result does not preserve the exact input output_contract')
    if case is not None and (case.get('case_id', spec.get('case_id')) != spec.get('case_id')
                             or case.get('output_contract', {}) != contract):
        errors.append('CONTRACT: supplied case differs from the saved specification')
    try:
        schema = as_schema(contract)
        checked = result
        if schema.get('additionalProperties') is False:
            fields = set(schema['properties']) | set(schema['required'])
            checked = {key: value for key, value in result.items() if key not in BUILTIN_FIELDS or key in fields}
        errors.extend(f'CONTRACT: {note}' for note in schema_errors(checked, schema))
        errors.extend(f'CONTRACT: {note}' for note in artifact_errors(out, contract, result))
    except (TypeError, ValueError, KeyError, AttributeError, re.error) as exc:
        errors.append(f'CONTRACT: {exc}')
    sources = result.get('sources', [])
    for source in sources if isinstance(sources, list) else []:
        if isinstance(source, dict) and source.get('path') and source.get('sha256'):
            path = Path(source['path'])
            if path.is_file() and fingerprint(path)['sha256'] != source['sha256']:
                errors.append(f'SOURCE: input fingerprint differs for {path.name}')
    manifest = result.get('artifact_manifest')
    if not isinstance(manifest, dict):
        manifest = {}
        errors.append('MANIFEST: artifact_manifest is required')
    if 'spec.json' not in manifest:
        errors.append('MANIFEST: missing spec.json')
    for name, expected in manifest.items():
        try:
            if fingerprint(artifact_path(out, name)) != {key: expected[key] for key in ('bytes', 'sha256')}:
                errors.append(f'MANIFEST: artifact fingerprint changed for {name}')
        except (OSError, ValueError, KeyError, TypeError) as exc:
            errors.append(f'MANIFEST: {name}: {exc}')
    diagrams = spec.get('diagrams') if isinstance(spec.get('diagrams'), list) else [spec]
    listings = result.get('diagrams', [])
    if not isinstance(listings, list) or len(listings) != len(diagrams):
        return errors + ['RESULT: diagram list does not match the saved specification']
    for model, files in zip(diagrams, listings):
        try:
            external = model.get('diagram_kind') == 'external_svg'
            structural = [] if external else model_errors(model)
            from intake import Model
            for node in model.get('nodes', []):
                missing = []
                required = model.get('required_parameters', {})
                Model.missing_parameters(node, node.get('required_parameters'), missing, '', {})
                if isinstance(required, dict):
                    Model.missing_parameters(node, required.get(node['id']), missing, '', {})
                for gap in missing:
                    if not any(note.get('code') == 'parameter_missing' and note.get('message') == gap['message']
                               for note in result.get('uncertainty', [])):
                        errors.append('PARAMETER: ' + gap['message'])
            errors.extend(structural)
            if structural:
                continue
            if files.get('diagram_kind') != model.get('diagram_kind') or files.get('diagram_id') != model.get('diagram_id'):
                errors.append('RESULT: diagram listing identity differs from the model')
            needed = ['svg', 'pdf', 'png', 'render_report']
            if not external:
                needed.append('drawio')
            working = {key: artifact_path(out, files[key]) for key in needed}
            for path in working.values():
                name = str(path.relative_to(out))
                if name not in manifest:
                    errors.append(f'MANIFEST: {name} is absent from the recorded outputs')
            if external:
                from editing import verify_external
                from exporter import Scene
                record = result['change_records'][-1]
                errors.extend(verify_external(out, record, manifest))
                scene = Scene(working['svg'])
                size = [scene.width, scene.height]
            else:
                errors.extend(svg_errors(xml(working['svg']), model))
                errors.extend(drawio_errors(xml(working['drawio']), model))
                size = [model['width'], model['height']]
            report = read_json(working['render_report'])
            if report.get('status') == 'passed' and (report.get('uncertainty') or any(
                    report.get('checks', {}).get(key, {}).get('status') != 'passed'
                    for key in ('png', 'pdf_structure', 'source_text_bounds'))):
                errors.append('RENDER: missing or failed internal checks')
            dimensions = pdf_dimensions(working['pdf'])
            if not close(dimensions, [extent * .75 for extent in size]):
                errors.append('PDF: page size differs from the canvas')
            if not close(png_dimensions(working['png']), report.get('dimensions_px') or []):
                errors.append('PNG: pixel dimensions differ from the render report')
            if report.get('status') not in ('passed', 'partial') or report.get('status') == 'partial' and result.get('status') == 'success':
                errors.append('RENDER: result status does not reflect preview uncertainty')
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, ET.ParseError) as exc:
            errors.append(f'ARTIFACT: {exc}')
    if not diagrams or not any(model.get('diagram_kind') == 'external_svg' or model.get('nodes') or model.get('stages') for model in diagrams):
        if result.get('status') == 'success':
            errors.append('RESULT: an empty model cannot be successful')
    active_revisions = set()
    records = result.get('change_records', [])
    for record in reversed(records) if isinstance(records, list) else []:
        if isinstance(record, dict) and record.get('operation') == 'source_preserving_edit':
            try:
                from editing import verify_edit
                identifier = record['diagram_id']
                errors.extend(verify_edit(out, record, listings, identifier not in active_revisions))
                active_revisions.add(identifier)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                errors.append(f'EDIT: {exc}')
    return errors


BUILTIN_FIELDS = set(CORE) | {'diagram_kind', 'diagram_id', 'diagrams', 'diagram', 'title', 'skill_version',
                            'svg_path', 'drawio_path', 'pdf_path', 'png_path', 'preview_png', 'spec_path',
                            'render_report', 'render_report_path', 'artifact_manifest', 'output_contract', 'evidence',
                            'evidence_map', 'components', 'steps', 'stages', 'connections', 'editable_sources',
                            'exports', 'nodes', 'edges', 'insets', 'step_order', 'source_file', 'dimension',
                            'example', 'artifacts', 'source_svg', 'source_drawio', 'vector_pdf', 'svg', 'drawio', 'pdf', 'png'}
