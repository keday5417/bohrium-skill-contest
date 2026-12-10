"""Scoped model edits and byte-preserving updates to editable SVG sources."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import re
import xml.etree.ElementTree as ET
from xml.parsers import expat

from contracts import artifact_path


def digest(data):
    return hashlib.sha256(data).hexdigest()


def svg_spans(raw):
    """Find complete groups in original UTF-8 bytes, without serializing the XML."""
    if re.search(rb'<!\s*(DOCTYPE|ENTITY)\b', raw, re.I):
        raise ValueError('SVG declarations are unsupported in source-preserving edits')
    parser = expat.ParserCreate(namespace_separator=' ')
    stack, spans, layers = [], {}, {}

    def start(tag, attrs):
        local = tag.rsplit(' ', 1)[-1]
        position = parser.CurrentByteIndex
        layer = attrs.get('id', '') if local == 'g' and attrs.get('id', '').startswith('layer-') else None
        role, identifier = attrs.get('data-role'), attrs.get('data-element-id')
        key = (role, identifier) if local == 'g' and role and identifier else None
        parent = next((frame[1] for frame in reversed(stack) if frame[1]), None)
        stack.append((position, layer, key, parent))

    def end(_tag):
        start_at, layer, key, parent = stack.pop()
        end_at = parser.CurrentByteIndex
        if layer:
            if layer in layers:
                raise ValueError(f'Duplicate SVG layer {layer}')
            layers[layer] = end_at
        if key:
            if key in spans:
                raise ValueError(f'Duplicate SVG group {key[0]}/{key[1]}')
            close = re.match(rb'</(?:[^:<>\s]+:)?g\s*>', raw[end_at:])
            end_at = end_at + close.end() if close else end_at
            spans[key] = (start_at, end_at, parent)

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.Parse(raw, True)
    return spans, layers


def group_data(raw, span):
    return raw[span[0]:span[1]]


def preserve_svg(original, baseline, candidate, changes):
    before, original_layers = svg_spans(original)
    expected, _ = svg_spans(baseline)
    revised, _ = svg_spans(candidate)
    if not expected.keys() <= before.keys():
        missing = ', '.join('/'.join(key) for key in expected.keys() - before.keys())
        raise ValueError(f'Starter SVG does not map to the base model groups: {missing}')
    replacements, insertions = [], {}
    preserved, changed = [], []
    for key, span in before.items():
        old = group_data(original, span)
        intended = key in expected and (key not in revised
                                      or group_data(baseline, expected[key]) != group_data(candidate, revised[key]))
        if intended and key[0] in ('node', 'edge', 'stage', 'inset') and key not in changes:
            if key[0] != 'inset':
                raise ValueError(f'Patch would alter an unselected SVG {key[0]} {key[1]}')
        if intended:
            replacement = group_data(candidate, revised[key]) if key in revised else b''
            replacements.append((span[0], span[1], replacement))
            changed.append({'role': key[0], 'element_id': key[1], 'before_sha256': digest(old),
                            'after_sha256': digest(replacement) if replacement else None})
        else:
            preserved.append({'role': key[0], 'element_id': key[1], 'sha256': digest(old)})
    for key in revised.keys() - expected.keys():
        span = revised[key]
        layer = span[2]
        if key in before or layer not in original_layers:
            raise ValueError(f'Cannot insert SVG {key[0]} {key[1]} into its original layer')
        item = group_data(candidate, span)
        insertions.setdefault(original_layers[layer], []).append((span[0], item))
        changed.append({'role': key[0], 'element_id': key[1], 'before_sha256': None, 'after_sha256': digest(item)})
    for point, items in insertions.items():
        replacements.append((point, point, b''.join(b'  ' + item + b'\n' for _, item in sorted(items))))
    output = original
    for start, end, value in sorted(replacements, reverse=True):
        output = output[:start] + value + output[end:]
    return output, {'preserved_svg_groups': preserved,
                    'changed_svg_groups': sorted(changed, key=lambda entry: (entry['role'], entry['element_id']))}


def apply_patch(model, patch):
    result = deepcopy(model)
    operations = patch.get('operations', patch.get('edits', [])) if isinstance(patch, dict) else patch
    if not isinstance(operations, list) or not operations:
        raise ValueError('Patch requires a nonempty operations list')
    node_map = {node['id']: node for node in result['nodes']}
    edge_map = {edge['edge_id']: edge for edge in result['edges']}
    touched, changes = set(), []
    for request in operations:
        if not isinstance(request, dict):
            raise ValueError('Each patch operation must be an object')
        op = request.get('op', request.get('operation'))
        target = request.get('target', request.get('element_id', request.get('component_id', request.get('step_id'))))
        if op in ('set_label', 'set_parameter', 'set_parameters'):
            if target not in node_map:
                raise ValueError(f'Unknown patch node {target!r}')
            node = node_map[target]
            if op == 'set_label':
                value = request.get('label', request.get('value'))
                if not isinstance(value, str) or not value.strip():
                    raise ValueError('set_label requires nonempty text')
                previous = node['label']
                node['label'] = value
                label = re.match(r'^\s*S([0-9]+)\b\s*[.·:：-]?\s*(.*)$', value, flags=re.I)
                if label and model.get('diagram_kind') == 'process_flow':
                    node.update(step_number=int(label[1]), source_label=value, label=label[2] or previous)
            else:
                params = request.get('parameters') if op == 'set_parameters' else {request.get('name'): request.get('value')}
                if not isinstance(params, dict) or not params or any(not isinstance(name, str) or not name for name in params):
                    raise ValueError(f'{op} requires named parameters')
                current = node.get('parameters', {})
                if not isinstance(current, dict):
                    raise ValueError('Parameter edits require a named parameter mapping in the base model')
                previous = {name: current.get(name) for name in params}
                node['parameters'] = {**current, **params}
                value = params
            identifier = node.get('element_id') or target
            touched.add(('node', identifier))
            changes.append({'operation': op, 'element_id': identifier, 'before': previous, 'after': value})
        elif op == 'add_edge':
            edge = request.get('edge', request.get('value'))
            if edge is None:
                edge = {key: value for key, value in request.items() if key not in ('op', 'operation', 'evidence')}
            edge = deepcopy(edge)
            key = edge.get('edge_id') if isinstance(edge, dict) else None
            if not isinstance(key, str) or not key or key in edge_map:
                raise ValueError('add_edge requires a new, nonempty edge_id')
            edge.setdefault('channel', 'material')
            edge.setdefault('label', '')
            edge_map[key] = edge
            result['edges'].append(edge)
            identifier = edge.get('element_id') or key
            touched.add(('edge', identifier))
            changes.append({'operation': op, 'element_id': identifier, 'before': None, 'after': edge})
        elif op == 'remove_edge':
            key = target or request.get('edge_id')
            if key not in edge_map:
                raise ValueError(f'Unknown patch edge {key!r}')
            edge = edge_map.pop(key)
            result['edges'].remove(edge)
            identifier = edge.get('element_id') or key
            touched.add(('edge', identifier))
            changes.append({'operation': op, 'element_id': identifier, 'before': edge, 'after': None})
        else:
            raise ValueError(f'Unsupported edit operation {op!r}')
        if request.get('evidence'):
            changes[-1]['evidence'] = request['evidence']
    return result, touched, changes


def verify_edit(out, record, diagrams, active=True):
    errors = []
    listing = next((item for item in diagrams if item.get('diagram_id') == record.get('diagram_id')), None)
    if listing is None:
        return ['EDIT: revised diagram is missing']
    original = artifact_path(out, record['original_svg']).read_bytes()
    revised = artifact_path(out, record.get('revised_svg', listing['svg'])).read_bytes()
    if digest(original) != record['original_svg_sha256']:
        errors.append('EDIT: preserved original SVG fingerprint differs')
    if record.get('revised_svg_sha256') and digest(revised) != record['revised_svg_sha256']:
        errors.append('EDIT: revised SVG fingerprint differs')
    if active and revised != artifact_path(out, listing['svg']).read_bytes():
        errors.append('EDIT: active SVG differs from the last recorded revision')
    before, _ = svg_spans(original)
    after, _ = svg_spans(revised)
    accounted = set()
    for row in record['preserved_svg_groups']:
        key = row['role'], row['element_id']
        accounted.add(key)
        if (key not in before or key not in after or group_data(original, before[key]) != group_data(revised, after[key])
                or digest(group_data(revised, after[key])) != row['sha256']):
            errors.append(f'EDIT: preserved group {key[0]}/{key[1]} differs byte for byte')
    for row in record['changed_svg_groups']:
        key = row['role'], row['element_id']
        accounted.add(key)
        for raw, spans, label in ((original, before, 'before'), (revised, after, 'after')):
            actual = digest(group_data(raw, spans[key])) if key in spans else None
            if actual != row[label + '_sha256']:
                errors.append(f'EDIT: changed group {key[0]}/{key[1]} has incorrect {label} fingerprint')
    if accounted != set(before) | set(after):
        errors.append('EDIT: group inventory differs from the preservation record')
    for raw in (original, revised):
        elements = ET.fromstring(raw)
        nodes = {group.get('data-node-id'): group for group in elements.iter() if group.get('data-role') == 'node'}
        for node, box in record['original_coordinates'].items():
            item = nodes.get(node)
            actual = [float(item.get('data-' + key, 'nan')) for key in ('x', 'y', 'width', 'height')] if item is not None else []
            if len(actual) != 4 or not all(abs(a - b) <= .002 for a, b in zip(actual, box)):
                errors.append(f'EDIT: fixed node coordinates differ for {node}')
    return errors
