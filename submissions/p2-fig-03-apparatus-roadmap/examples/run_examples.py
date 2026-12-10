#!/usr/bin/env python3
"""Run source-labelled illustrative cases and semantic tampering checks under /tmp."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / 'scripts/f03.py'
TITLE = 'Illustrative Example'
BASE = Path('/tmp/f03_example_test')


def put(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(content, indent=2, ensure_ascii=False) + '\n' if not isinstance(content, str) else content,
                    encoding='utf-8')
    return path


def get(path):
    return json.loads(path.read_text(encoding='utf-8'))


def invoke(arguments, expect=0, clue=None, no_tools=False):
    environment = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'}
    if no_tools:
        environment['PATH'] = str(BASE / 'empty-path')
    command = [sys.executable, '-S', str(CLI), *map(str, arguments)]
    done = subprocess.run(command, text=True, capture_output=True, env=environment, check=False)
    transcript = done.stdout + done.stderr
    if done.returncode != expect or clue and clue not in transcript:
        raise AssertionError(f'{arguments}: wanted {expect} and {clue!r}, got {done.returncode}\n{transcript}')
    return transcript.strip()


def case(root, identifier, contract=None):
    return put(root / 'case.json', {'case_id': identifier, 'output_contract': contract or {
        'required_fields': ['case_id', 'status', 'sources', 'uncertainty', 'change_records', 'evidence_map'],
        'properties': {'evidence_map': {'type': 'array', 'minItems': 1}},
    }})


def port(identifier, direction, side, offset=.5):
    return {'port_id': identifier, 'direction': direction, 'side': side, 'offset': offset}


def edge(name, source, target, channel='material', label='', **options):
    return {'edge_id': name, 'source': source, 'target': target, 'channel': channel, 'label': label, **options}


def assert_files(out, listing):
    for key in ('svg', 'drawio', 'pdf', 'png', 'render_report'):
        assert (out / listing[key]).stat().st_size > 50, key
    model = ET.parse(out / listing['drawio']).getroot()
    cells = {cell.get('id'): cell for cell in model.iter('mxCell')}
    edges = [cell for cell in cells.values() if cell.get('edge') == '1']
    assert all(item.get('source') in cells and item.get('target') in cells for item in edges)
    return len(edges)


def scene_one(root):
    source = root / 'input'
    contract = {
        'schema': {'type': 'object', 'required': ['case_id', 'status', 'sources', 'uncertainty', 'change_records',
                                                 'evidence_map', 'primary_figure'],
                   'properties': {'evidence_map': {'type': 'array', 'minItems': 10}, 'primary_figure': {'type': 'string'}}},
        'artifacts': [{'field': 'primary_figure', 'path': 'editable/apparatus.drawio'}],
    }
    case_path = case(source, 'illustrative-multichannel', contract)
    task = put(source / 'task.md', '# Illustrative Example\n\nDraw the supplied apparatus and numbered recycle process.\n')
    apparatus = {
        'diagram_kind': 'apparatus', 'diagram_id': 'resin-rig', 'title': f'{TITLE} · Water recirculation rig',
        'equipment': [
            {'component_id': 'C1', 'label': 'Feed reservoir', 'kind': 'collection', 'ports': [port('outlet', 'out', 'right')]},
            {'component_id': 'V1', 'label': 'Valve', 'kind': 'valve',
             'ports': [port('inlet', 'in', 'left'), port('outlet', 'out', 'right'), port('command', 'in', 'top')]},
            {'component_id': 'P1', 'label': 'Circulation pump', 'kind': 'pump',
             'ports': [port('inlet', 'in', 'left'), port('outlet', 'out', 'right')]},
            {'component_id': 'R1', 'label': 'Water chamber', 'kind': 'reactor', 'parameters': {'Volume': {'value': 2, 'unit': 'L'}},
             'ports': [port('inlet', 'in', 'left'), port('outlet', 'out', 'right'), port('heat', 'in', 'bottom'),
                       port('probe', 'out', 'top')]},
            {'component_id': 'V2', 'label': 'Valve', 'kind': 'valve',
             'ports': [port('inlet', 'in', 'left'), port('outlet', 'out', 'right')]},
            {'component_id': 'W1', 'label': 'Waste collection', 'kind': 'collection', 'ports': [port('inlet', 'in', 'left')]},
            {'component_id': 'H1', 'label': 'Heater', 'kind': 'heater', 'parameters': {'Power': {'value': 80, 'unit': 'W'}},
             'ports': [port('thermal_out', 'out', 'top')]},
            {'component_id': 'T1', 'label': 'Temperature sensor', 'kind': 'sensor',
             'ports': [port('probe', 'in', 'bottom'), port('signal', 'out', 'left')]},
        ],
        'connections': [edge('E1', 'C1.outlet', 'V1.inlet'), edge('E2', 'V1.outlet', 'P1.inlet'),
                        edge('E3', 'P1.outlet', 'R1.inlet'), edge('E4', 'R1.outlet', 'V2.inlet'),
                        edge('E5', 'V2.outlet', 'W1.inlet'), edge('EH', 'H1.thermal_out', 'R1.heat', 'energy', 'Heat'),
                        edge('ET', 'R1.probe', 'T1.probe', 'control_signal', 'Readout'),
                        edge('EC', 'T1.signal', 'V1.command', 'control_signal', 'Valve command')],
        'zoom_insets': [{'element_id': 'closeup', 'target': 'R1', 'label': 'Chamber interfaces',
                         'note': 'Probe at the top and thermal coupling below'}],
    }
    process = {
        'diagram_kind': 'process_flow', 'diagram_id': 'recycle-process', 'title': f'{TITLE} · Water treatment steps',
        'steps': [{'step_id': 'S1', 'label': 'S1. Charge feed'}, {'step_id': 'S2', 'label': 'S2. Screen'},
                  {'step_id': 'S3', 'label': 'S3. Monitor clarity'}, {'step_id': 'S4', 'label': 'S4. Polish filtrate'},
                  {'step_id': 'S5', 'label': 'S5. Combine outputs'}, {'step_id': 'S6', 'label': 'S6. Collect filtrate'}],
        'terminals': [{'id': 'waste', 'label': 'Waste outlet', 'kind': 'terminal'}],
        'step_order': ['S1', 'S2', 'S3', 'S4', 'S5', 'S6'], 'body_order': ['S1', 'S2', 'S3', 'S4', 'S5', 'S6'],
        'transitions': [edge('P12', 'S1', 'S2'), edge('P23', 'S2', 'S3'), edge('P24', 'S2', 'S4'),
                        edge('P35', 'S3', 'S5'), edge('P45', 'S4', 'S5'), edge('P56', 'S5', 'S6'),
                        edge('P2W', 'S2', 'waste', label='Rejects'), edge('P52', 'S5', 'S2', label='Recycle', recycle=True)],
    }
    put(source / 'technical-material.bundle', {'figures': [apparatus, process]})
    out = root / 'out'
    invoke(['run', '--case', case_path, '--task', task, '--out', out])
    invoke(['verify', '--case', case_path, '--out', out])
    result = get(out / 'result.json')
    assert [item['diagram_kind'] for item in result['diagrams']] == ['apparatus', 'process_flow']
    assert result['primary_figure'] == 'editable/apparatus.drawio'
    assert 'Valve V1' in (out / 'diagram.svg').read_text() and 'Valve V2' in (out / 'diagram.svg').read_text()
    assert result['output_contract'] == contract
    return result, out, case_path, [assert_files(out, item) for item in result['diagrams']]


def scene_two(root):
    inputs = root / 'input'
    path = case(inputs, 'illustrative-route')
    task = put(inputs / 'task.md', '# Illustrative Example\n\nPrepare, test in parallel, then deliver.\n')
    spec = {
        'illustrative_example': True, 'type': 'technical_route', 'diagram_id': 'validation-route',
        'title': f'{TITLE} · Bench validation route', 'orientation': 'vertical',
        'phases': [
            {'id': 'prepare', 'name': 'Plan and calibrate', 'inputs': 'Bench protocol',
             'methods': 'Calibration', 'deliverables': 'Reference readings', 'activities': [{'id': 'read', 'label': 'Collect reference readings'}]},
            {'id': 'parallel', 'name': 'Independent checks', 'inputs': 'Reference readings',
             'methods': 'Two checks in parallel', 'deliverables': 'Repeatability notes',
             'activities': [{'id': 'replicate', 'label': 'Replicate measurements', 'parameters': {'Replicates': 3}},
                            {'id': 'control', 'label': 'Measure reference blank'}]},
            {'id': 'handoff', 'name': 'Review and deliver', 'inputs': 'Both check summaries',
             'methods': 'Peer review', 'deliverables': 'Reviewed record', 'milestone': {'id': 'approval', 'label': 'Quality sign-off'}},
        ],
        'dependencies': [edge('D1', 'read', 'replicate', 'control_signal'), edge('D2', 'read', 'control', 'control_signal'),
                         edge('D3', 'replicate', 'approval', 'control_signal'), edge('D4', 'control', 'approval', 'control_signal')],
    }
    elements = [('prepare', '/phases/0'), ('parallel', '/phases/1'), ('handoff', '/phases/2'),
                ('read', '/phases/0/activities/0'), ('replicate', '/phases/1/activities/0'),
                ('control', '/phases/1/activities/1'), ('approval', '/phases/2/milestone')]
    elements.extend((f'D{number + 1}', f'/dependencies/{number}') for number in range(4))
    spec['evidence'] = [{'evidence_id': 'e-' + name, 'element_id': name, 'source_id': 'spec', 'locator': location,
                         'status': 'observed_fact'} for name, location in elements]
    spec_path = put(root / 'work/spec.json', spec)
    before, after = root / 'before', root / 'after'
    invoke(['render', '--spec', spec_path, '--case', path, '--task', task, '--out', before])
    invoke(['verify', '--out', before, '--case', path])
    initial_svg = (before / 'diagram.svg').read_text(encoding='utf-8')
    lines = initial_svg.splitlines(keepends=True)
    control_line = next(index for index, line in enumerate(lines) if 'data-node-id="control"' in line)
    lines[control_line] = lines[control_line].replace('</g>', '<!-- retained source spacing --></g>', 1)
    authored_svg = ''.join(lines)
    assert authored_svg != initial_svg
    starter = put(root / 'work/source.svg', authored_svg)
    patch = put(root / 'work/patch.json', {'operations': [
        {'op': 'set_parameter', 'target': 'replicate', 'name': 'Replicates', 'value': 4},
        {'op': 'set_label', 'target': 'replicate', 'label': 'Repeat measurements'},
        {'op': 'add_edge', 'edge': edge('feedback', 'approval', 'read', 'control_signal', 'Review request', recycle=True)},
    ]})
    invoke(['edit', '--base', before, '--source-svg', starter, '--patch', patch, '--case', path, '--out', after])
    invoke(['verify', '--out', after, '--case', path])
    final = get(after / 'result.json')
    audit = final['change_records'][-1]
    assert starter.read_text(encoding='utf-8') == authored_svg
    assert '<!-- retained source spacing -->' in (after / 'diagram.svg').read_text(encoding='utf-8')
    assert set(entry['element_id'] for entry in audit['changed_svg_groups']) == {'replicate', 'feedback'}
    assert len(audit['preserved_svg_groups']) >= 9
    new_nodes = get(after / 'spec.json')['nodes']
    assert {node['id']: [node[key] for key in ('x', 'y', 'width', 'height')] for node in new_nodes} == audit['original_coordinates']
    assert_files(after, final['diagrams'][0])
    return final, after, path, len(audit['preserved_svg_groups'])


def scene_three(root):
    source = root / 'input'
    path = case(source, 'illustrative-missing')
    task = put(source / 'task.md', '# Illustrative Example\n\nDiagram the known heater and water chamber.\n')
    put(source / 'unexpected.profile', {'apparatus': {
        'title': f'{TITLE} · Incomplete connection record',
        'components': [{'id': 'H1', 'name': 'Heater', 'kind': 'heater', 'required_parameters': ['Power'],
                        'ports': [port('heat', 'out', 'right')]},
                       {'id': 'R1', 'name': 'Water chamber', 'kind': 'reactor', 'ports': [port('inlet', 'in', 'left')]}],
        'links': [edge('unresolved', 'H1.heat', 'R1.unspecified', 'energy')],
    }})
    out = root / 'out'
    invoke(['run', '--case', path, '--task', task, '--out', out], no_tools=True)
    invoke(['verify', '--case', path, '--out', out], no_tools=True)
    result = get(out / 'result.json')
    assert result['status'] == 'partial' and not get(out / 'spec.json')['edges']
    assert any('Power' in row['message'] and row['status'] == 'unverified_or_missing' for row in result['uncertainty'])
    assert any(row['code'] == 'connection_ports_unresolved' for row in result['uncertainty'])
    assert result['render_report']['renderer'] == 'stdlib-svg'
    assert_files(out, result['diagrams'][0])
    return result, out


def remanifest(out, name):
    result = get(out / 'result.json')
    data = (out / name).read_bytes()
    result['artifact_manifest'][name] = {'sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data)}
    put(out / 'result.json', result)


def scene_four(root, base, path):
    checks = {}
    for name, file, clue in (
        ('dangling-pipe', 'spec.json', 'ENDPOINT:'), ('reverse-direction', 'spec.json', 'DIRECTION:'),
        ('body-order', 'spec.json', 'STEP_ORDER:'), ('step-number', 'spec.json', 'STEP_ORDER:'),
        ('svg-arrow-reversed', 'diagram.svg', 'DIRECTION:'), ('legend-mismatch', 'diagram.svg', 'LEGEND:'),
        ('flow-color-mismatch', 'diagram.svg', 'CHANNEL:'), ('drawio-source', 'diagram.drawio', 'DRAWIO_ENDPOINT:'),
        ('drawio-target', 'diagram.drawio', 'DRAWIO_ENDPOINT:'), ('required-field', 'result.json', 'required field missing'),
        ('minimum-items', 'result.json', 'minItems=10'),
    ):
        out = root / name
        shutil.copytree(base, out)
        target = out / file
        if file == 'spec.json':
            value = get(target)
            if name == 'dangling-pipe':
                value['diagrams'][0]['edges'][0]['target'] = 'unresolved-hose'
            elif name == 'reverse-direction':
                end = value['diagrams'][0]['edges'][0]
                end['source'], end['target'] = end['target'], end['source']
                end['source_port'], end['target_port'] = end['target_port'], end['source_port']
            elif name == 'body-order':
                value['diagrams'][1]['body_order'][0:2] = value['diagrams'][1]['body_order'][0:2][::-1]
            else:
                value['diagrams'][1]['nodes'][0]['source_label'] = 'S8. Charge feed'
            put(target, value)
        elif file.endswith('.svg'):
            original = target.read_text(encoding='utf-8')
            lines = original.splitlines(keepends=True)
            token = 'data-role="legend"' if name == 'legend-mismatch' else 'data-role="edge"'
            index = next(i for i, line in enumerate(lines) if token in line and 'data-channel="energy"' in line)
            line = lines[index]
            if name == 'svg-arrow-reversed':
                points = line.split('points="', 1)[1].split('"', 1)[0]
                reversed_points = ' '.join(reversed(points.split()))
                lines[index] = line.replace('points="' + points + '"', 'points="' + reversed_points + '"', 1)
            else:
                color = line.split('stroke="', 1)[1].split('"', 1)[0]
                lines[index] = line.replace('stroke="' + color + '"', 'stroke="#222222"', 1)
            put(target, ''.join(lines))
        elif file.endswith('.drawio'):
            document = ET.parse(target)
            connector = next(cell for cell in document.iter('mxCell') if cell.get('edge') == '1')
            connector.attrib.pop('source' if name == 'drawio-source' else 'target')
            document.write(target, encoding='utf-8', xml_declaration=True)
        else:
            value = get(target)
            if name == 'required-field':
                del value['primary_figure']
            else:
                value['evidence_map'] = []
            put(target, value)
        if file != 'result.json':
            remanifest(out, file)
        detail = invoke(['verify', '--case', path, '--out', out], expect=1, clue=clue)
        checks[name] = next(line for line in detail.splitlines() if clue in line)
    return checks


def main():
    BASE.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix='illustrative-', dir=BASE))
    run1, first, first_case, mx_counts = scene_one(root / '01')
    run2, second, _, preserved = scene_two(root / '02')
    run3, third = scene_three(root / '03')
    negatives = scene_four(root / '04', first, first_case)
    summary = {'title': TITLE, 'root': str(root), 'scene_1': {'status': run1['status'], 'out': str(first),
               'edge_cells': mx_counts, 'diagrams': run1['diagrams']},
               'scene_2': {'status': run2['status'], 'out': str(second), 'preserved_svg_groups': preserved},
               'scene_3': {'status': run3['status'], 'out': str(third), 'renderer': run3['render_report']['renderer'],
                           'uncertainty': run3['uncertainty']}, 'scene_4': {'verify_exit': 1, 'checks': negatives}}
    put(root / 'summary.json', summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f'Illustrative Example PASS — {root}')


if __name__ == '__main__':
    main()
