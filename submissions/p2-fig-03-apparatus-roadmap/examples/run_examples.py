#!/usr/bin/env python3
"""Run source-labelled illustrative cases and semantic tampering checks under /tmp."""

from __future__ import annotations

import hashlib
import json
import os
import re
import zlib
import zipfile
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parent.parent
CLI = ROOT / 'scripts/f03.py'
TITLE = 'Illustrative Example'
sys.path.insert(0, str(CLI.parent))
from editing import group_data, svg_spans
from exporter import pdf_dimensions, png_dimensions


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
        environment['PATH'] = ''
    command = [sys.executable, *(['-S'] if sys.flags.no_site else []), str(CLI), *map(str, arguments)]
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
        if key == 'drawio' and key not in listing:
            continue
        assert (out / listing[key]).stat().st_size > 50, key
    assert min(pdf_dimensions(out / listing['pdf'])) > 0
    assert min(png_dimensions(out / listing['png'])) > 0
    if 'drawio' not in listing:
        return 0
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
            {'component_id': 'H1', 'label': 'Heater', 'kind': 'heater', 'required_parameters': ['Power'], 'parameters': {'Power': {'value': 80, 'unit': 'W'}},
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
        ('required-parameter', 'spec.json', 'PARAMETER:'),
        ('dangling-port', 'spec.json', 'ENDPOINT:'),
        ('overlap', 'spec.json', 'OVERLAP:'),
        ('reserved-key', 'result.json', 'reserved identifier'),
        ('png-hash', 'preview.png', 'MANIFEST:'),
        ('pdf-hash', 'diagram.pdf', 'MANIFEST:'),
    ):
        out = root / name
        shutil.copytree(base, out)
        target = out / file
        if file == 'spec.json':
            value = get(target)
            diagram = value['diagrams'][0]
            if name == 'required-parameter':
                next(n for n in diagram['nodes'] if n['id'] == 'H1')['parameters'].pop('Power')
            elif name == 'dangling-port':
                diagram['edges'][0]['source_port'] = 'ghost'
            elif name == 'overlap':
                for axis in ('x', 'y'):
                    diagram['nodes'][1][axis] = diagram['nodes'][0][axis]
            elif name == 'dangling-pipe':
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
        elif name.endswith('-hash'):
            target.write_bytes(target.read_bytes() + b'bad')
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
            if name == 'reserved-key':
                value['_'.join(('unit', 'id'))] = 'blocked'
            elif name == 'required-field':
                del value['primary_figure']
            else:
                value['evidence_map'] = []
            put(target, value)
        if file != 'result.json' and not name.endswith('-hash'):
            remanifest(out, file)
        detail = invoke(['verify', '--case', path, '--out', out], expect=1, clue=clue)
        checks[name] = next(line for line in detail.splitlines() if clue in line)
    return checks


STARTER = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">
<svg xmlns="http://www.w3.org/2000/svg" width="340px" height="120px">
  <defs><marker id="arrow" markerWidth="8" markerHeight="8" refX="10" refY="5"
      viewBox="0 0 10 10" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="#e52d14"/></marker></defs>
  <!-- 原稿 · Illustrative Example -->
  <rect id="frame" x="4" y="4" width="332" height="112" stroke="black" fill="white"/>
  <text id="caption" x="40" y="40">Old</text>
  <line id="pipe" x1="30" y1="75" x2="300" y2="75" stroke="black" stroke-width="3" marker-end="url(#arrow)"/>
  <g id='keep'  data-note="a > b"><circle cx="24" cy="75" r="4"/></g>
  <g id="obsolete"><title>Draft</title></g>
</svg>"""


def success(out, empty=False):
    invoke(['verify', '--out', out], no_tools=empty)
    result = get(out / 'result.json')
    assert result['status'] == 'success' and not result['uncertainty'], result['uncertainty']
    for entry in result['diagrams']:
        assert_files(out, entry)
        report = get(out / entry['render_report'])
        assert report['status'] == 'passed'
        if empty:
            assert report['renderer'] == 'stdlib-svg'
            for tool in ('pdfinfo', 'pdftotext'):
                assert not report['tool_availability'][tool]
                assert report['checks'][tool]['status'] == 'unavailable'
    return result


def external(root, patch):
    path = case(root / 'input', 'external')
    put(path.parent / 'task.md', TITLE)
    src = put(path.parent / 'starter.svg', STARTER)
    inventory = json.loads(invoke(['inspect', '--case', path]))
    assert any(item['role'] == 'starter_svg' for item in inventory['sources'])
    for cmd in ('patch-svg', 'edit'):
        out = root / cmd
        args = ['--base', root / 'absent'] if cmd == 'edit' else []
        invoke([cmd, *args, '--source-svg', src, '--case', path, '--patch', patch, '--out', out], no_tools=True)
        result = success(out, True)
        record = result['change_records'][-1]
        assert set(record['changed_ids']) == {'frame', 'caption', 'pipe', 'obsolete'}
        assert record['preserved_ids'] == ['arrow', 'keep']
        assert (out / record['original_svg']).read_bytes() == src.read_bytes() == STARTER.encode()
        expected = STARTER.replace('>Old<', '>Water flow<').replace('fill="white"/>', 'fill="white" rx="5"/>')
        expected = expected.replace('stroke="black" stroke-width', 'stroke="#18476f" stroke-width')
        expected = expected.replace('<g id="obsolete"><title>Draft</title></g>', '')
        assert (out / 'diagram.svg').read_bytes() == expected.encode()
        assert result['render_report']['checks']['pdf_structure']['marker_instances'] == 1
        pdf = (out / 'diagram.pdf').read_bytes()
        assert b'0.89804 0.17647 0.07843 rg' in zlib.decompress(pdf.split(b'stream\n', 1)[1])
        png = (out / 'preview.png').read_bytes()
        pixels = zlib.decompress(png.split(b'IDAT', 1)[1])
        stride = 3*425+1
        assert pixels[94*stride+1+360*3:94*stride+4+360*3] == bytes.fromhex('e52d14')
    return record['preserved_ids']


def reviewed_pdf(root, base):
    path = case(root / 'input', 'pdf-read')
    put(path.parent / 'task.md', TITLE + ' - Locate Heater')
    shutil.copyfile(base / 'diagram.pdf', path.parent / 'paper.pdf')
    put(path.parent / 'starter.svg', STARTER)
    shutil.copyfile(base / 'preview.png', path.parent / 'photo.png')
    located = {}
    for empty in (False, True):
        inventory = json.loads(invoke(['inspect', '--case', path], no_tools=empty))
        sources = {row['name']: row for row in inventory['sources']}
        pdf = sources['paper.pdf']
        hits = json.loads(invoke(['locate', '--case', path, '--query', 'Heater'], no_tools=empty))['matches']
        located['empty' if empty else 'normal'] = hits
        assert hits and all(hit['line_start'] == hit['line_end'] >= 1 for hit in hits)
        if pdf['readable']:
            hit = next(hit for hit in hits if hit['source_id'] == pdf['source_id'])
            assert pdf['readable'] and hit['page'] == 1 and 'Heater' in hit['snippet']
            anchor = f"page 1 line {hit['line_start']}"
        else:
            raise AssertionError("Expected searchable PDF in both modes")
        spec = {'diagram_kind':'apparatus', 'title':TITLE, 'components':[{'id':'H', 'label':'Heater'}],
                'evidence':[{'element_id':'H','source_id':pdf['source_id'],'locator':anchor,'status':'observed_fact'}],
                'reviewed_sources':[sources[k]['source_id'] for k in ('starter.svg','photo.png')]}
        file = put(root / f'work/spec-{empty}.json', spec)
        out = root / f'out-{empty}'
        invoke(['render', '--case', path, '--spec', file, '--out', out], no_tools=empty)
        success(out, empty)
    spec['evidence'][0]['status'] = 'unverified_or_missing'
    spec['reviewed_sources'].pop()
    out = root / 'unresolved'
    invoke(['render', '--case', path, '--spec', put(root / 'work/gap.json', spec), '--out', out], no_tools=True)
    incomplete = get(out / 'result.json')
    assert incomplete['status'] == 'partial'
    assert {'material_requires_review','unresolved_evidence'} <= {x['code'] for x in incomplete['uncertainty']}
    declared = get(path)
    declared['materials'] = ['missing.pdf']
    put(path, declared)
    spec['evidence'][0]['status'] = 'observed_fact'
    spec['reviewed_sources'].append(sources['photo.png']['source_id'])
    spec['uncertainty'] = [{'code':'conflicting_definition','message':'Conflicting descriptions'}]
    spec['components'][0]['required_parameters'] = ['Power']
    out = root / 'missing'
    invoke(['render', '--case', path, '--spec', put(root / 'work/missing.json', spec), '--out', out], no_tools=True)
    incomplete = get(out / 'result.json')
    assert incomplete['status'] == 'partial'
    assert {x['code'] for x in incomplete['uncertainty']} == {
        'source_unavailable', 'conflicting_definition', 'parameter_missing'}
    return located


def failed_tools(root):
    from unittest.mock import patch
    from exporter import export_artifacts
    src = put(root / 'starter.svg', STARTER)
    with patch('exporter.shutil.which', return_value='/absent'), patch(
            'exporter._call', return_value=(1, b'', 'Illustrative Example simulated failure')):
        report = export_artifacts(src, root / 'diagram.pdf', root / 'preview.png')
    assert report['status'] == 'passed' and not report['uncertainty']
    assert report['renderer'] == 'stdlib-svg'
    assert all(report['checks'][key]['status'] == 'failed' for key in ('pdfinfo','pdftotext'))
    assert len(report['checks']['png']['attempt_failures']) == 2
    put(root / 'render_report.json', report)
    return report['renderer']


LEGACY_SPEC = {'illustrative_example': True,
 'case_id': 'illustrative-water',
 'reviewed_sources': [],
 'diagrams': [{'diagram_id': 'bench',
               'diagram_kind': 'apparatus',
               'title': 'Illustrative Example - Water bench',
               'components': [{'id': 'A',
                               'label': 'Pump',
                               'kind': 'pump',
                               'ports': [{'port_id': 'out', 'direction': 'out', 'side': 'right'},
                                         {'port_id': 'cmd', 'direction': 'in', 'side': 'top'}]},
                              {'id': 'B',
                               'label': 'Tank',
                               'kind': 'collector',
                               'parameters': {'Volume': {'value': 2, 'unit': 'L'}},
                               'required_parameters': ['Volume'],
                               'ports': [{'port_id': 'in', 'direction': 'in', 'side': 'left'},
                                         {'port_id': 'heat', 'direction': 'in', 'side': 'bottom'},
                                         {'port_id': 'sig', 'direction': 'out', 'side': 'top'}]},
                              {'id': 'H',
                               'label': 'Heater',
                               'kind': 'heater',
                               'ports': [{'port_id': 'power', 'direction': 'out', 'side': 'top'}]}],
               'edges': [{'edge_id': 'M', 'source': 'A.out', 'target': 'B.in', 'channel': 'material'},
                         {'edge_id': 'E', 'source': 'H.power', 'target': 'B.heat', 'channel': 'energy'},
                         {'edge_id': 'C', 'source': 'B.sig', 'target': 'A.cmd', 'channel': 'control_signal'}],
               'zoom_insets': [{'element_id': 'Z', 'target': 'B', 'label': 'Tank ports', 'note': 'Heat inlet below'}]},
              {'diagram_id': 'cycle',
               'diagram_kind': 'process_flow',
               'title': 'Illustrative Example - Cycle',
               'steps': [{'step_id': 'S1', 'label': 'Fill'}, {'step_id': 'S2', 'label': 'Check level'}],
               'step_order': ['S1', 'S2'],
               'body_order': ['S1', 'S2'],
               'edges': [{'edge_id': 'F', 'source': 'S1', 'target': 'S2', 'channel': 'material'},
                         {'edge_id': 'R',
                          'source': 'S2',
                          'target': 'S1',
                          'channel': 'material',
                          'label': 'Below mark',
                          'recycle': True}]},
              {'diagram_id': 'review',
               'diagram_kind': 'technical_route',
               'title': 'Illustrative Example - Validation',
               'stages': [{'stage_id': 'P1',
                           'label': 'Measure',
                           'input': 'Bench',
                           'method': 'Read gauge',
                           'output': 'Log',
                           'activities': [{'id': 'N', 'label': 'Record level'}]},
                          {'stage_id': 'P2',
                           'label': 'Review',
                           'input': 'Log',
                           'method': 'Cross-check',
                           'output': 'Report',
                           'milestone': {'id': 'K', 'label': 'Report approved'}}],
               'edges': [{'edge_id': 'D', 'source': 'N', 'target': 'K', 'channel': 'control_signal'}]}],
 'evidence': [{'element_id': 'A',
               'source_id': 'spec',
               'locator': '/diagrams/0/components/0',
               'status': 'observed_fact'},
              {'element_id': 'B', 'source_id': 'spec', 'locator': '/diagrams/0/components/1'},
              {'element_id': 'H', 'source_id': 'spec', 'locator': '/diagrams/0/components/2'},
              {'element_id': 'M', 'source_id': 'spec', 'locator': '/diagrams/0/edges/0'},
              {'element_id': 'E', 'source_id': 'spec', 'locator': '/diagrams/0/edges/1'},
              {'element_id': 'C', 'source_id': 'spec', 'locator': '/diagrams/0/edges/2'},
              {'element_id': 'Z', 'source_id': 'spec', 'locator': '/diagrams/0/zoom_insets/0'},
              {'element_id': 'S1', 'source_id': 'spec', 'locator': '/diagrams/1/steps/0'},
              {'element_id': 'S2', 'source_id': 'spec', 'locator': '/diagrams/1/steps/1'},
              {'element_id': 'F', 'source_id': 'spec', 'locator': '/diagrams/1/edges/0'},
              {'element_id': 'R', 'source_id': 'spec', 'locator': '/diagrams/1/edges/1'},
              {'element_id': 'P1', 'source_id': 'spec', 'locator': '/diagrams/2/stages/0'},
              {'element_id': 'P2', 'source_id': 'spec', 'locator': '/diagrams/2/stages/1'},
              {'element_id': 'N', 'source_id': 'spec', 'locator': '/diagrams/2/stages/0/activities/0'},
              {'element_id': 'K', 'source_id': 'spec', 'locator': '/diagrams/2/stages/1/milestone'},
              {'element_id': 'D', 'source_id': 'spec', 'locator': '/diagrams/2/edges/0'}]}

LEGACY_PATCH = {'diagram_id': 'bench',
 'operations': [{'op': 'set_label', 'target': 'A', 'label': 'Feed pump'},
                {'op': 'set_parameter', 'target': 'B', 'name': 'Volume', 'value': {'value': 3, 'unit': 'L'}},
                {'op': 'update_inset', 'target': 'Z', 'note': 'Revised volume'}],
 'svg_edits': [{'op': 'replace_text', 'target': 'caption', 'text': 'Water flow'},
               {'op': 'set_attr', 'target': 'frame', 'attr': 'rx', 'value': 5},
               {'op': 'recolor', 'target': 'pipe', 'stroke': '#18476f'},
               {'op': 'remove_element', 'target': 'obsolete'}]}


def templates(root, negatives):
    # Keep the original three-figure editing fixture independent of the compact guide.
    a, b = LEGACY_SPEC, LEGACY_PATCH
    file, patch = put(root / 'work/spec.json', a), put(root / 'work/patch.json', b)
    for empty in (False, True):
        base = root / f'template-{empty}'
        invoke(['render', '--spec', file, '--out', base], no_tools=empty)
        result = success(base, empty)
        assert [d['diagram_kind'] for d in result['diagrams']] == ['apparatus','process_flow','technical_route']
    edits = [
        ('bench', b['operations']),
        ('bench', [{'op':'set_parameters','target':'H','parameters':{'Power':'20 W'}},
                   {'op':'add_node','node':{'id':'X','label':'Spare','ports':[port('tap','both','left')]}},
                   {'op':'add_edge','edge':edge('extra','X.tap','A.cmd','control_signal')}]),
        ('bench', [{'op':'reverse_edge','target':'extra'},
                   {'op':'update_edge','target':'extra','changes':{'channel':'material','label':'Feed',
                     'source_port':'out','target_port':'tap','recycle':False}}]),
        ('bench', [{'op':'remove_edge','target':'extra'}, {'op':'remove_node','target':'X'}]),
        ('review', [{'op':'update_stage','target':'P2','changes':{'label':'Audit','input':'Log',
                                                                 'method':'Check','output':'Report'}}])]
    tested = set()
    for i, (diagram, ops) in enumerate(edits):
        out = root / f'revised-{i}'
        if i:
            patch = put(root / f'work/edit-{i}.json', {'diagram_id':diagram,'operations':ops})
        invoke(['edit','--base',base,'--out',out,'--patch',patch], no_tools=True)
        result = success(out, True)
        record = result['change_records'][-1]
        tested.update(op['operation'] for op in record['operations'])
        model = next(d for d in get(out / 'spec.json')['diagrams'] if d['diagram_id'] == diagram)
        for node in model['nodes']:
            if node['id'] in record['original_coordinates']:
                assert [node[k] for k in ('x','y','width','height')] == record['original_coordinates'][node['id']]
        if i == 1:
            assert any(n['id'] == 'X' for n in model['nodes'])
        if i == 3:
            assert all(n['id'] != 'X' for n in model['nodes'])
        if i == 4:
            assert model['stages'][1]['label'] == 'Audit'
        if i == 2:
            revised = model['edges'][-1]
            assert (revised['source'], revised['target'], revised['channel'], revised['source_port']) == ('A','X','material','out')
        old, new = [(out / record[k]).read_bytes() for k in ('original_svg','revised_svg')]
        before, after = svg_spans(old)[0], svg_spans(new)[0]
        for row in record['preserved_svg_groups']:
            key = row['role'], row['element_id']
            assert group_data(old, before[key]) == group_data(new, after[key])
        assert record['preserved_svg_groups']
        untouched = ('node','N') if diagram == 'review' else ('edge','M')
        assert group_data(old, before[untouched]) == group_data(new, after[untouched])
        if i == 0:
            bad = root / 'moved'
            shutil.copytree(out, bad)
            moved = re.sub(rb'data-x="[^"]+"', b'data-x="0"', new, count=1)
            for name in ('diagram.svg', record['revised_svg']):
                (bad / name).write_bytes(moved)
                remanifest(bad, name)
            negatives['protected-move'] = invoke(['verify','--out',bad], 1, 'fixed node coordinates differ')
        base = out
    assert len(tested) == 11
    return sorted(tested), external(root / 'external', root / 'work/patch.json')


def guide_examples(root):
    blocks = re.findall(r'```json\n(.*?)\n```', (ROOT / 'SKILL.md').read_text(encoding='utf-8'), re.S)
    apparatus, process, route, patch = map(json.loads, blocks)
    changes = put(root / 'work/patch.json', patch)
    for model in (apparatus, process, route):
        name = model['diagram_kind']
        path = put(root / f'work/{name}.json', model)
        for empty in (False, True):
            out = root / f'{name}-{empty}'
            invoke(['render', '--spec', path, '--out', out], no_tools=empty)
            assert success(out, empty)['diagram_kind'] == name
            if name == 'apparatus':
                revised = root / f'revised-{empty}'
                invoke(['edit', '--base', out, '--patch', changes, '--out', revised], no_tools=empty)
                success(revised, empty)
                assert '532 nm' in (revised / 'diagram.svg').read_text()
    external(root / 'external', changes)
    return process


def document_examples(root):
    from exporter import PDF
    from intake import read_document
    from unittest.mock import patch
    path = case(root / 'input', 'illustrative-readers')
    put(path.parent / 'task.md', TITLE)
    book = path.parent / 'inventory.xlsx'
    with zipfile.ZipFile(book, 'w', zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('xl/workbook.xml', '<workbook xmlns:r="urn:r"><sheets><sheet r:id="a"/></sheets></workbook>')
        archive.writestr('xl/_rels/workbook.xml.rels',
                         '<Relationships><Relationship Id="a" Target="worksheets/sheet3.xml"/></Relationships>')
        archive.writestr('xl/sharedStrings.xml', '<sst><si><t>label</t></si><si><r><t>Micro</t></r><r><t>scope</t></r></si></sst>')
        archive.writestr('xl/worksheets/sheet3.xml',
            '<worksheet xmlns="urn:sheet"><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c>'
            '<c r="C1" t="inlineStr"><is><t>Power</t></is></c></row><row r="4">'
            '<c r="A4" t="s"><v>1</v></c><c r="C4"><v>25</v></c></row></sheetData></worksheet>')
    assert read_document(book.read_bytes(), book)['data'] == [{'label': 'Microscope', 'Power': '25'}]
    pdf = PDF()
    pdf.stream(b'BT (Illustrative Example) Tj ET')
    pdf.stream(b'BT (Optical\\040bench) Tj [(Read) -12 <6F7574>] TJ ET')
    pdf.add('<< /Type /Pages /Count 2 /Kids [5 0 R 4 0 R] >>')
    for number in [2, 1]:
        pdf.add(f'<< /Type /Page /Parent 3 0 R /MediaBox [0 0 300 300] /Contents {number} 0 R >>')
    file = path.parent / 'notes.pdf'
    file.write_bytes(pdf.serialize(pdf.add('<< /Type /Catalog /Pages 3 0 R >>')))
    with patch('intake.shutil.which', return_value='/absent'):
        assert read_document(file.read_bytes(), file)['pages'] == [TITLE, 'Optical bench\nReadout']
        assert read_document(b'%PDF-1.4\n1 0 obj << /Type /Page >> endobj', file).get('problem')
    inventory = json.loads(invoke(['inspect', '--case', path], no_tools=True))
    assert not inventory['uncertainty']
    ids = {s['name']: s['source_id'] for s in inventory['sources'] if s['readable']}
    for query, name, page, line in [('Microscope', book.name, 1, 4), ('Optical bench', file.name, 2, 1),
                                    ('Readout', file.name, 2, 2)]:
        matches = json.loads(invoke(['locate', '--query', query, '--case', path], no_tools=True))['matches']
        assert [(m['source_id'], m['page'], m['line_start']) for m in matches] == [(ids[name], page, line)]
    return path


def scientific_examples(root, process):
    from intake import build_spec, canonical_symbol
    from gate import model_errors
    case_path = document_examples(root)
    kinds = 'laser microfluidic microscope detector computer plate incubator centrifuge chamber spectrometer sequencer'.split()
    aliases = '光源 流室 显微镜 相机 工作站 孔板 培养箱 离心机 反应腔 质谱仪 测序仪'.split()
    assert [canonical_symbol('', label, '') for label in aliases] == kinds
    nodes = [dict(id=k, label=k.title(), kind=k) for k in kinds]
    links = [edge('beam','laser','microscope','optical'), edge('feed','plate','microfluidic','reagent'),
             edge('image','microscope','detector','emission'), edge('data','detector','computer','readout'),
             edge('sample','microfluidic','chamber','custom_flow')]
    apparatus = dict(diagram_kind='apparatus', title=TITLE, nodes=nodes, edges=links)
    stages = [dict(id='P1', label='Record', activities=[dict(id='A', label='Index')],
                   milestone=dict(id='K', label='Indexed')),
              dict(id='P2', label='Check', activities=[dict(id='B', label='Review'), dict(id='C', label='Sign')]),
              dict(id='P3', label='Report', method='Publish')]
    route = dict(diagram_kind='technical_route', title=TITLE, stages=stages,
                 edges=[edge('next','P1','P2','stage_link',expected_source='P1',expected_target='P2'),
                        edge('last','P2','P3','handoff')])
    process['steps'][0]['label'] = '37°C hold 2 h'
    rows = nodes + links + stages + route['edges'] + process['steps'] + process['edges']
    for stage in stages:
        rows.extend(stage.get('activities', []))
    rows.append(stages[0]['milestone'])
    for i, row in enumerate(rows):
        row.update(source_id='fixture.json', locator=f'/records/{i}')
    put(case_path.parent / 'fixture.json', dict(title=TITLE, records=rows))
    links[0].pop('locator')
    links[0].pop('source_id')
    links[0]['evidence'] = dict(source_id='notes.pdf', locator='page 2 line 1', quote='Optical bench', status='observed_fact')
    nodes[2].update(source_id='inventory.xlsx', locator='A4')
    spec = dict(illustrative_example=True, diagrams=[apparatus, process, route])
    file = put(root / 'work/spec.json', spec)
    for empty in (False, True):
        out = root / f'multi-{empty}'
        invoke(['render','--case',case_path,'--spec',file,'--out',out], no_tools=empty)
        result = success(out, empty)
        invoke(['verify','--case',case_path,'--out',out], no_tools=empty)
        assert any(r.get('quote') == 'Optical bench' for r in result['evidence'])
        saved = get(out / 'spec.json')
        rig, flow, roadmap = saved['diagrams']
        assert [e['channel'] for e in rig['edges']] == ['energy','material','energy','control_signal','material']
        assert [e['channel_label'] for e in rig['edges']] == [e['channel'] for e in links]
        assert [r['channel'] for r in saved['normalization_notes']] == ['material','control_signal']
        assert flow['step_order'] == ['S1','S2a','S2b','S3']
        assert [(e['source'], e['target']) for e in roadmap['edges']] == [('K','B'),('C','P3-anchor')]
        assert len(roadmap['nodes']) == 5
        assert all(f'data-kind="{k}"' in (out / 'diagram.svg').read_text() for k in kinds)
        if not empty:
            shutil.copyfile(out / 'preview.png', case_path.parent / 'decoration.png')
    assert next(s for s in saved['sources'] if s['name'] == 'decoration.png')['source_id'] not in saved['reviewed_sources']
    rig['edges'][0]['channel'] = 'tampered'
    put(out / 'spec.json', saved)
    remanifest(out, 'spec.json')
    invoke(['verify','--out',out], 1, 'CHANNEL:', no_tools=True)
    decimal = dict(diagram_kind='process_flow', steps=[dict(id=k, label='2 h at 37°C') for k in ('S1','2.1','2.2','S3')],
                   edges=[edge('x','S1','2.1'),edge('y','2.2','S3')])
    for field in ('steps', 'edges'):
        for i, row in enumerate(decimal[field]):
            row.update(source_id='spec', locator=f'/{field}/{i}')
    decimal.update(illustrative_example=True, title=TITLE)
    out = root / 'decimal'
    invoke(['render', '--spec', put(root / 'work/decimal.json', decimal), '--out', out], no_tools=True)
    success(out, True)
    normalized = build_spec(decimal)
    assert not model_errors(normalized) and normalized['edges'][0]['target'] == '2.1'
    decimal['steps'][0]['label'] = 'S3. Wrong'
    invoke(['render', '--spec', put(root / 'work/wrong.json', decimal), '--out', root / 'wrong'],
           expect=1, clue='STEP_ORDER:', no_tools=True)
    normalized['nodes'][0]['label'] = 'S3. Wrong'
    assert any('STEP_ORDER' in e for e in model_errors(normalized))
    return 'success'


def ranked_examples(root):
    from exporter import PDF
    from intake import build_spec, load_case, locate, numeric, record_status
    path = case(root / 'input', 'illustrative-ranked')
    put(path.parent / 'task.md', TITLE)
    put(path.parent / 'notes.md', 'pressure pressure pressure\nPhase 2028 milestone\n')
    put(path.parent / 'sample.csv', 'material,pressure\nGlass,20\n')
    put(path.parent / 'plan.tsv', 'Phase\tyear\nReview\t2028\n')
    put(path.parent / 'values.json', {'temperature': 25})
    pdf = PDF()
    pdf.stream(b'BT (pressure 10) Tj ET')
    pdf.stream('BT (Wave-) Tj (length ５３２ nm tem\u00adperature pressure material) Tj ET'.encode())
    pdf.add('<< /Type /Pages /Count 2 /Kids [4 0 R 5 0 R] >>')
    for number in (1, 2):
        pdf.add(f'<< /Type /Page /Parent 3 0 R /MediaBox [0 0 300 300] /Contents {number} 0 R >>')
    (path.parent / 'study.pdf').write_bytes(pdf.serialize(pdf.add('<< /Type /Catalog /Pages 3 0 R >>')))

    def search(query):
        return json.loads(invoke(['locate', '--case', path, '--query', query], no_tools=True))['matches']

    hits = search('pressure wavelength temperature material')
    assert len({h['source_id'] for h in hits}) == 4
    best = hits[0]
    assert best['locator'] == 'page 2 line 1-2' and best['score'] > hits[1]['score']
    assert best['excerpt'] == 'Wavelength 532 nm temperature pressure material'
    plan = search('milestone,2028 Phase')
    assert len({h['source_id'] for h in plan}) == 2 and plan[0]['excerpt'] == 'Phase 2028 milestone'
    assert [record_status(x) for x in 'verified observed fact inferred derived missing unverified'.split()] == (
        ['observed_fact'] * 3 + ['inference'] * 2 + ['unverified_or_missing'] * 2)
    _, materials = load_case(path)
    sample = dict(id='Q', element_id='X', source=best['source_id'], excerpt='Wavelength 532 nm',
                  locator=dict(page='2', line_start='1', line_end='2'), status='derived')
    for change, expected in [({}, 'inference'), ({'source': 'task'}, 'unverified_or_missing'),
                             ({'page': 1}, 'unverified_or_missing'), ({'excerpt': '5320 nm'}, 'unverified_or_missing')]:
        model = build_spec({'components': [{'id': 'X', 'label': 'Laser'}],
                            'callouts': [{'target': 'X', 'text': 'Beam'}],
                            'evidence': [{**sample, **change}]}, materials=materials)
        assert model['insets'][0]['target'] == 'X'
        assert model['evidence'][0]['status'] == expected
    long_doc = {'source': {'source_id': 'long'}, 'text': 'pressure' + ' ' + 'x'*500 + ' temperature'}
    assert [h['matched_terms'] for h in locate({'documents': [long_doc]}, 'pressure temperature')] == [
        ['pressure'], ['temperature']]
    for value in ('9007199254740993', 'inf', 'nan', '1e999', '1e-999', '25 nm', '1_000'):
        assert numeric(value) == value
    blocks = re.findall(r'```json\n(.*?)\n```', (ROOT / 'SKILL.md').read_text(encoding='utf-8'), re.S)
    apparatus, _, route, _ = map(json.loads, blocks)
    apparatus['modules'] = apparatus.pop('nodes')
    apparatus['modules'][0]['width'] = '245'
    apparatus['flows'] = apparatus.pop('edges')
    apparatus['annotations'] = apparatus.pop('insets')
    apparatus['dpi'] = '120'
    node = apparatus['modules'][0]
    del node['source_id'], node['locator']
    ref = node['evidence'] = dict(id='reading', source=best['source_id'], locator=best['locator'],
                                  excerpt=best['excerpt'], status='verified')
    assert build_spec(apparatus)['nodes'][0]['width'] == 245
    for name, locator, quote in [('valid', best['locator'], best['excerpt']),
                                 ('wrong-page', 'page 1 line 1', '532 nm'),
                                 ('wrong-line', 'page 2 line 1', '532 nm'),
                                 ('changed', best['locator'], 'Wavelength 533 nm'),
                                 ('truncated', best['locator'], '32 nm')]:
        ref.update(locator=locator, excerpt=quote)
        out = root / name
        invoke(['render', '--case', path, '--spec', put(root / 'work/model.json', apparatus), '--out', out], no_tools=True)
        result = get(out / 'result.json')
        item = next(r for r in result['evidence'] if r['evidence_id'] == 'reading')
        assert item['quote'] == quote
        if name == 'valid':
            assert item['status'] == 'observed_fact'
            success(out, True)
        else:
            assert item['status'] == 'unverified_or_missing' and result['status'] == 'partial'
            assert any(i['code'] == 'quote_mismatch' for i in result['uncertainty'])
    route['diagram_kind'] = 'roadmap'
    route['connections'] = route.pop('edges')
    stages = route.pop('stages')
    for alias in ('phases', 'milestones'):
        out = root / alias
        invoke(['render', '--spec', put(root / 'work/route.json', {**route, alias: stages}), '--out', out], no_tools=True)
        assert success(out, True)['diagram_kind'] == 'technical_route'
        assert [s['stage_id'] for s in get(out / 'spec.json')['stages']] == ['P1', 'P2']
    return 'success'


def main():
    with tempfile.TemporaryDirectory(prefix='f03v4-illustrative-', dir='/tmp') as directory:
        run_all(Path(directory))


def run_all(root):
    ranked = ranked_examples(root / 'ranked')
    science = scientific_examples(root / 'science', guide_examples(root / 'guide'))
    run1, first, first_case, mx_counts = scene_one(root / '01')
    run2, second, _, preserved = scene_two(root / '02')
    assert run1['status'] == run2['status'] == 'success'
    run3, third = scene_three(root / '03')
    negatives = scene_four(root / '04', first, first_case)
    hits = reviewed_pdf(root / '05', first)
    ops, kept = templates(root / '06', negatives)
    assert len(negatives) == 18
    summary = dict(ranked=ranked, science=science, failed_tools=failed_tools(root / '07'), title=TITLE, root=str(root), multi=run1['status'], edge_cells=mx_counts,
                   route=run2['status'], preserved_groups=preserved, missing=run3['status'],
                   locate=hits, operations=ops, external_preserved=kept, verify_exit_1=negatives)
    put(root / 'summary.json', summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f'Illustrative Example PASS — {root}')


if __name__ == '__main__':
    main()
