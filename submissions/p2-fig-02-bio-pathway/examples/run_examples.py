#!/usr/bin/env python3
"""Illustrative Example. Generate all inputs, artifacts and sentinels under /tmp/f02v2_example_test."""

from __future__ import annotations

import hashlib
import json
import os
import re
import zlib
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from xml.parsers import expat

BASE = Path('/tmp/f02v2_example_test')
CLI = Path(__file__).resolve().parents[1] / 'scripts' / 'f02.py'
EXAMPLE = 'Illustrative Example'
SVG = 'http://www.w3.org/2000/svg'
ET.register_namespace('', SVG)
ET.register_namespace('inkscape', 'http://www.inkscape.org/namespaces/inkscape')

CONTRACT = {
    'direct_fields': {
        'case_id': 'string',
        'status': {'enum': ['success', 'partial', 'failed']},
        'sources': {'type': 'array', 'minItems': 1},
        'uncertainty': 'array',
        'change_records': 'array',
        'pathway_svg': 'string',
        'drawio_path': 'string',
        'pdf_path': 'string',
        'evidence_map': {'type': 'array', 'minItems': 1},
    },
    'artifacts': [{'field': field} for field in ('pathway_svg', 'drawio_path', 'pdf_path')],
}
COMPARTMENTS = [
    {'compartment_id': name, 'kind': name, 'label': label}
    for name, label in (
        ('extracellular', 'Extracellular space'),
        ('plasma_membrane', 'Plasma membrane'),
        ('cytoplasm', 'Cytoplasm'),
        ('nucleus', 'Nucleus'),
    )
]
SOURCES = {
    'wrana1994': ('Wrana et al., Nature 1994, doi:10.1038/370341a0', '8047140', [
        'The extracellular TGF-beta ligand binds the type II receptor. Both type I and type II receptors span the plasma membrane.',
        'The ligand-receptor assembly recruits type I receptor, which is phosphorylated by type II receptor.',
    ]),
    'nakao1997': ('Nakao et al., EMBO J 1997, doi:10.1093/emboj/16.17.5353', '9311995', [
        'TGF-beta1 induces receptor-dependent phosphorylation of SMAD2 and SMAD3.',
        'SMAD2 and SMAD3 associate with SMAD4 (DPC4), and the study supports heteromeric SMAD complexes.',
        'SMAD2, SMAD3 and SMAD4 accumulate in the nucleus following TGF-beta1 stimulation.',
    ]),
    'dennler1998': ('Dennler et al., EMBO J 1998, doi:10.1093/emboj/17.11.3091', '9606191', [
        'A nuclear SMAD3/SMAD4-containing complex binds CAGA elements required for induction of the human PAI-1 gene SERPINE1.',
    ]),
    'denissova2000': ('Denissova et al., PNAS 2000, doi:10.1073/pnas.090099297', '10823886', [
        'TGF-beta promotes SMAD binding to the human SMAD7 promoter and induces SMAD7 transcription.',
    ]),
    'nakao_feedback1997': ('Nakao et al., Nature 1997, doi:10.1038/39369', '9335507', [
        'TGF-beta rapidly induces SMAD7 mRNA, and the resulting inhibitory function supports a negative-feedback pathway.',
    ]),
    'hayashi1997': ('Hayashi et al., Cell 1997, doi:10.1016/S0092-8674(00)80303-7', '9215638', [
        'SMAD7 interacts with activated type I receptor and blocks recruitment, phosphorylation and activation of SMAD2.',
    ]),
}


def check(condition, detail):
    if not condition:
        raise AssertionError(detail)


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def write_text(path, text):
    path.write_text(text, encoding='utf-8')


def cli(action, *args, want=0, env=None):
    command = [sys.executable, *(['-S'] if sys.flags.no_site else []), str(CLI), action, *(str(arg) for arg in args)]
    process = subprocess.run(command, capture_output=True, text=True, timeout=90,
                             env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', **(env or {})})
    detail = (process.stdout + process.stderr).strip()
    check(process.returncode == want,
          f'{command!r}\nexit {process.returncode}, expected {want}\n{detail}')
    return detail


def svg_element(root, identity):
    element = root.find(f".//*[@id='{identity}']")
    check(element is not None, f'SVG ID missing: {identity}')
    return element


def child(element, role):
    found = next((part for part in element.iter() if role in part.get('class', '').split()), None)
    check(found is not None, f"Missing {role} in {element.get('id')}")
    return found


def edge_tip(element):
    return [part for part in element.iter() if 'data-endpoint' in part.attrib]


def bytes_of_elements(data, identities):
    """Find exact source byte ranges so a coordinate-preserving reserialize cannot pass."""
    parser = expat.ParserCreate()
    stack, ranges = [], {}

    def start(_name, attrs):
        stack.append((attrs.get('id'), parser.CurrentByteIndex))

    def end(_name):
        identity, begin = stack.pop()
        if identity in identities:
            close = parser.CurrentByteIndex
            if data[close:close + 2] == b'</':
                close = data.index(b'>', close) + 1
            ranges[identity] = data[begin:close]

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.Parse(data, True)
    check(set(ranges) == set(identities), 'Required byte ranges are missing')
    return ranges


def citations(folder):
    materials = []
    for identity, (citation, pmid, lines) in SOURCES.items():
        filename = identity + '.txt'
        write_text(folder / filename, f'{EXAMPLE}. Paraphrased abstract notes.\n' + '\n'.join(lines) + '\n')
        materials.append({'path': filename, 'source_id': identity, 'version': 'version of record',
                          'citation': citation, 'publication_type': 'journal_article',
                          'url': f'https://pubmed.ncbi.nlm.nih.gov/{pmid}/'})
    return materials


def evidence(source_id, line, status='observed_fact', reasoning=None):
    record = {'source_id': source_id, 'locator': f'line:{line}', 'status': status}
    if reasoning:
        record['reasoning'] = reasoning
    return record


def entity(identity, label, kind, compartment, symbol, source, line, **extra):
    return {'entity_id': identity, 'label': label, 'kind': kind, 'compartment_id': compartment,
            'species': 'Homo sapiens', 'official_symbol': symbol,
            'aliases': extra.pop('aliases', []), 'transmembrane': extra.pop('transmembrane', False),
            'source_id': source, 'evidence': evidence(source, line), **extra}


def edge(identity, source, target, kind, evidence_record, **extra):
    return {'edge_id': identity, 'source': source, 'target': target, 'kind': kind,
            'evidence_status': evidence_record['status'], 'evidence': evidence_record, **extra}


def case(folder, key, title, entities, edges, materials):
    path = folder / 'case.json'
    write_json(path, {'case_id': key, 'title': f'{EXAMPLE} | {title}', 'example_notice': EXAMPLE,
                      'compartments': COMPARTMENTS, 'materials': materials, 'entities': entities,
                      'edges': edges, 'output_contract': CONTRACT})
    write_text(folder / 'task.md', f'# {EXAMPLE}\n\nDraw an editable pathway grounded in the supplied notes.\n')
    return path


def baseline_inputs(folder):
    folder.mkdir()
    material = citations(folder)
    entities = [
        entity('tgfb1', 'TGF-beta1', 'protein', 'extracellular', 'TGFB1', 'wrana1994', 2, role='ligand'),
        entity('r2', 'TGFBR2', 'protein', 'plasma_membrane', 'TGFBR2', 'wrana1994', 2,
               aliases=['TGF-beta receptor II'], transmembrane=True, role='receptor'),
        entity('r1', 'TGFBR1', 'protein', 'plasma_membrane', 'TGFBR1', 'wrana1994', 3,
               aliases=['ALK5', 'TGF-beta receptor I'], transmembrane=True, role='receptor'),
        entity('smad2', 'SMAD2', 'protein', 'cytoplasm', 'SMAD2', 'nakao1997', 2),
        entity('smad3', 'SMAD3', 'protein', 'cytoplasm', 'SMAD3', 'nakao1997', 2),
        entity('smad4', 'SMAD4', 'protein', 'cytoplasm', 'SMAD4', 'nakao1997', 3, aliases=['DPC4']),
        entity('smad7p', 'SMAD7', 'protein', 'cytoplasm', 'SMAD7', 'hayashi1997', 2),
        entity('complex_c', 'SMAD complex', 'complex', 'cytoplasm', 'SMAD2/3/4', 'nakao1997', 3,
               members=['smad2', 'smad3', 'smad4']),
        entity('complex_n', 'Nuclear SMAD complex', 'complex', 'nucleus', 'SMAD2/3/4', 'nakao1997', 4,
               members=['smad2', 'smad3', 'smad4']),
        entity('serpine1', 'SERPINE1', 'gene', 'nucleus', 'SERPINE1', 'dennler1998', 2, aliases=['PAI-1']),
        entity('smad7g', 'SMAD7', 'gene', 'nucleus', 'SMAD7', 'denissova2000', 2),
    ]
    edges = [
        edge('ligand_binding', 'tgfb1', 'r2', 'binding', evidence('wrana1994', 2)),
        edge('receptor_phosphorylation', 'r2', 'r1', 'modification', evidence('wrana1994', 3), modification='+P'),
        edge('smad2_phosphorylation', 'r1', 'smad2', 'modification', evidence('nakao1997', 2), modification='+P'),
        edge('smad3_phosphorylation', 'r1', 'smad3', 'modification', evidence('nakao1997', 2), modification='+P'),
        edge('smad2_assembly', 'smad2', 'complex_c', 'binding', evidence('nakao1997', 3)),
        edge('smad3_assembly', 'smad3', 'complex_c', 'binding', evidence('nakao1997', 3)),
        edge('smad4_assembly', 'smad4', 'complex_c', 'binding', evidence('nakao1997', 3)),
        edge('nuclear_import', 'complex_c', 'complex_n', 'transport',
             evidence('nakao1997', 4, 'inference', 'The co-assembly and accumulation data support complex import.')),
        edge('serpine1_induction', 'complex_n', 'serpine1', 'activation', evidence('dennler1998', 2)),
        edge('smad7_induction', 'complex_n', 'smad7g', 'activation',
             evidence('denissova2000', 2)),
        edge('smad7_expression', 'smad7g', 'smad7p', 'activation',
             evidence('nakao_feedback1997', 2, 'inference', 'Condenses production of inhibitory SMAD7 from its mRNA.'),
             feedback=True, label='expression'),
        edge('smad7_blocks_smad2', 'smad7p', 'smad2', 'inhibition', evidence('hayashi1997', 2),
             feedback=True, label='blocks phosphorylation'),
        edge('smad7_receptor', 'r1', 'smad7p', 'binding', evidence('hayashi1997', 2)),
    ]
    path = case(folder, 'illustrative-tgfb', 'TGF-beta signaling and SMAD7 feedback (synthetic data)',
                entities, edges, material)
    write_text(folder / 'illustrative_expression.csv',
               'entity_id,log2FC,p_val\nserpine1,2,0.01\nsmad7g,-2,0.1\n')
    write_text(folder / 'illustrative_confidence.csv',
               'edge_id,confidence\nserpine1_induction,0.9\nsmad7_blocks_smad2,0.4\n')
    write_text(folder / 'data-notice.md', f'# {EXAMPLE}\n\nCSV values are synthetic display inputs. '
               'They represent no measured expression or confidence.\n')
    return path


def verify_drawio(output, spec):
    cells = {item.get('id'): item for item in ET.parse(output / 'pathway.drawio').iter('mxCell')}
    expected = {item['edge_id']: item for item in spec['edges']}
    all_connectors = {identity: item for identity, item in cells.items() if item.get('edge') == '1'}
    connectors = {identity.removeprefix('edge-'): item for identity, item in all_connectors.items()
                  if identity.startswith('edge-')}
    check(all(item.get(endpoint) in cells and cells[item.get(endpoint)].get('vertex') == '1'
              for item in all_connectors.values() for endpoint in ('source', 'target')),
          'Every connector, including legend samples, has both terminal cells')
    check(set(connectors) == set(expected), 'Every semantic edge has exactly one attached draw.io connector')
    for identity, connector in connectors.items():
        for endpoint in ('source', 'target'):
            vertex = connector.get(endpoint)
            check(vertex == f"entity-{expected[identity][endpoint]}" and cells[vertex].get('vertex') == '1',
                  f'Incorrect {endpoint} for draw.io edge {identity}')
    return len(all_connectors)


def check_exports(output, required_png):
    pdf = (output / 'pathway.pdf').read_bytes()
    check(pdf.startswith(b'%PDF-') and b'/Type /Page' in pdf and b'/Font' in pdf
          and b'/Subtype /Image' not in pdf, 'PDF is a font-bearing vector page')
    report = read_json(output / 'render_report.json')
    check(isinstance(report, dict) and report, 'Render report records checks and optional tools')
    previews = sorted(output.glob('*.png'))
    check(previews or not required_png, 'A real PNG preview is required with an available renderer')
    dimensions = []
    for path in previews:
        data = path.read_bytes()
        check(data.startswith(b'\x89PNG\r\n\x1a\n') and data[12:16] == b'IHDR' and b'IDAT' in data
              and data.endswith(b'\x00\x00\x00\x00IEND\xaeB`\x82'), 'PNG is a complete raster export')
        shape = struct.unpack('>II', data[16:24])
        check(min(shape) > 100 and len(data) > 1000, 'PNG preview carries substantial figure pixels')
        dimensions.append(shape)
    if previews:
        check(report['preview']['dimensions_px'] == list(dimensions[0]), 'Reported preview dimensions match IHDR')
    return len(pdf), dimensions


def colors(root):
    return {float(item.get('data-legend-log2fc')): item.get('fill') for item in root.iter()
            if item.get('data-legend-log2fc') is not None}


def artwork_boxes(root, spec):
    attrs = ('x', 'y', 'width', 'height', 'cx', 'cy', 'rx', 'ry', 'points', 'd', 'transform')
    return {item['entity_id']: tuple(child(svg_element(root, 'entity-' + item['entity_id']), 'node-shape').get(key)
                                    for key in attrs) for item in spec['entities']}


def scenario_one(run_root):
    inputs, output = run_root / '01-input', run_root / '01-output'
    source = baseline_inputs(inputs)
    cli('run', '--case', source, '--out', output,
        '--csv', inputs / 'illustrative_expression.csv', '--csv', inputs / 'illustrative_confidence.csv')
    print('01 independent verify:', cli('verify', '--out', output))
    result, spec = (read_json(output / name) for name in ('result.json', 'spec.json'))
    check(result['case_id'] == 'illustrative-tgfb' and result['status'] in ('success', 'partial'), 'Source-bound result')
    check(set(CONTRACT['direct_fields']) <= set(result), 'All demonstrator contract fields retained')
    retained = {item['source_id']: item for item in result['sources']}
    for source_id in SOURCES:
        source_bytes = (inputs / f'{source_id}.txt').read_bytes()
        check(retained[source_id].get('sha256') == hashlib.sha256(source_bytes).hexdigest(),
              f'Fingerprint must match the actual bytes of {source_id}')
    root = ET.parse(output / 'pathway.svg').getroot()
    positions = {item['entity_id']: item for item in spec['entities']}
    compartments = {item['compartment_id']: item for item in spec['compartments']}
    membrane = compartments['plasma_membrane']['membrane_lines']
    for identity in ('r1', 'r2'):
        node = positions[identity]
        check(node['y'] < min(membrane) < max(membrane) < node['y'] + node['height'],
              f'{identity} must span both plasma membrane lines')
    check(positions['tgfb1']['y'] + positions['tgfb1']['height'] < min(membrane),
          'Ligand is on the extracellular side')
    nuclear = next(item for item in spec['edges'] if item['edge_id'] == 'nuclear_import')
    y_coords = [point[1] for point in nuclear['route']]
    check(min(y_coords) < min(compartments['nucleus']['membrane_lines'])
          and max(y_coords) > max(compartments['nucleus']['membrane_lines']),
          'A nuclear import route crosses both nuclear membrane lines')
    check(svg_element(root, 'entity-complex_c').get('data-kind') == 'complex', 'Complex has its own editable entity')
    for identity, style in (('entity-serpine1', 'italic'), ('entity-smad7g', 'italic'), ('entity-smad7p', 'normal')):
        label = child(svg_element(root, identity), 'entity-label')
        check(label.get('font-style', 'normal') == style, f'Correct gene/protein type for {identity}')
    endpoints = {
        'serpine1_induction': ['triangle'], 'smad7_blocks_smad2': ['bar'],
        'smad3_phosphorylation': ['modification'], 'ligand_binding': ['dot', 'dot'],
        'nuclear_import': ['transport'],
    }
    for identity, marks in endpoints.items():
        points = edge_tip(svg_element(root, f'edge-{identity}'))
        check([mark.get('data-endpoint') for mark in points] == marks, f'Correct visible endpoint for {identity}')
    phospho = svg_element(root, 'edge-smad3_phosphorylation')
    check('+P' in ''.join(phospho.itertext()), 'The phosphorylation has a visible +P badge')
    ramp = colors(root)
    for identity, value in (('serpine1', 2.0), ('smad7g', -2.0)):
        shape = child(svg_element(root, 'entity-' + identity), 'node-shape')
        check(shape.get('fill') == ramp[value], f'The rendered legend uses the node color for {identity}')
    positive = svg_element(root, 'entity-serpine1')
    negative = svg_element(root, 'entity-smad7g')
    check(float(child(positive, 'node-shape').get('stroke-width'))
          > float(child(negative, 'node-shape').get('stroke-width')), 'p-value changes node outlines')
    widths = [float(child(svg_element(root, 'edge-' + name), 'edge-line').get('stroke-width'))
              for name in ('serpine1_induction', 'smad7_blocks_smad2')]
    check(widths[0] > widths[1], 'Confidence rows lead to different connector widths')
    connected = verify_drawio(output, spec)
    size, previews = check_exports(output, required_png=any(shutil.which(tool) for tool in ('pdftoppm', 'rsvg-convert')))
    print(f'   {len(positions)} editable entities, {connected}/{connected} attached connectors, '
          f'{size} PDF bytes, PNG px {previews}, confidence widths {widths}')
    return inputs, output


def scenario_two(run_root, inputs, baseline):
    folder, output = run_root / '02-input', run_root / '02-output'
    folder.mkdir()
    patch = folder / 'edit.json'
    write_json(patch, {'example_notice': EXAMPLE, 'reason': 'Show the inhibitory effect described in Hayashi et al.',
                       'operations': [
                           {'entity_id': 'smad7p', 'label': 'Inhibitory SMAD7'},
                           {'edge_id': 'smad7_receptor', 'reverse': True, 'kind': 'inhibition', 'feedback': True,
                            'source_id': 'hayashi1997', 'locator': 'line:2', 'evidence_status': 'observed_fact'},
                       ]})
    csv_path = folder / 'illustrative_expression_update.csv'
    write_text(csv_path, 'entity_id,log2FC,p_val\nserpine1,0,0.25\n')
    originals = {path: path.read_bytes() for path in [baseline / 'pathway.svg', baseline / 'spec.json',
                 inputs / 'illustrative_expression.csv']}
    cli('edit', '--spec', baseline / 'spec.json', '--svg', baseline / 'pathway.svg', '--patch', patch,
        '--csv', csv_path, '--out', output)
    print('02 independent verify:', cli('verify', '--out', output))
    for path, original in originals.items():
        check(path.read_bytes() == original, f'Input file was modified: {path}')
    base_root, output_root = (ET.parse(folder / 'pathway.svg').getroot() for folder in (baseline, output))
    base_spec, spec = (read_json(folder / 'spec.json') for folder in (baseline, output))
    check(artwork_boxes(base_root, base_spec) == artwork_boxes(output_root, spec), 'Every entity keeps its coordinates')
    check(base_spec['compartments'] == spec['compartments'], 'Compartment layout metadata is unchanged')
    unchanged = {'layer-compartments'}
    unchanged.update('entity-' + item['entity_id'] for item in spec['entities']
                     if item['entity_id'] not in ('smad7p', 'serpine1'))
    unchanged.update('edge-' + item['edge_id'] for item in spec['edges'] if item['edge_id'] != 'smad7_receptor')
    before = originals[baseline / 'pathway.svg']
    after = (output / 'pathway.svg').read_bytes()
    check(bytes_of_elements(before, unchanged) == bytes_of_elements(after, unchanged),
          'Unedited SVG entity and connector groups and the compartment layer retain exact source bytes')
    protein = svg_element(output_root, 'entity-smad7p')
    label = ' '.join(part.text for part in protein if part.get('class') == 'entity-label')
    check(label == 'Inhibitory SMAD7', 'Edited label stays searchable')
    edited = next(item for item in spec['edges'] if item['edge_id'] == 'smad7_receptor')
    check((edited['source'], edited['target'], edited['kind']) == ('smad7p', 'r1', 'inhibition'),
          'Edge endpoints reverse and the molecular sign becomes inhibitory')
    check([tip.get('data-endpoint') for tip in edge_tip(svg_element(output_root, 'edge-smad7_receptor'))] == ['bar'],
          'The replacement shows a visible T-bar')
    mapped = child(svg_element(output_root, 'entity-serpine1'), 'node-shape').get('fill')
    original_fill = child(svg_element(base_root, 'entity-serpine1'), 'node-shape').get('fill')
    check(mapped != original_fill and mapped == colors(output_root)[0], 'New expression value maps to the neutral swatch')
    edits = read_json(output / 'edit_diff.json')
    result = read_json(output / 'result.json')
    changed = {record['element_id'] for record in edits['changes'] if record['changes']}
    check({'smad7p', 'smad7_receptor', 'serpine1'} <= changed,
          'edit_diff records the rename, edge change and data update')
    check(len(result['change_records']) >= 3, 'Result retains at least three explicit change records')
    verify_drawio(output, spec)
    print(f'   {len(unchanged)} unchanged SVG groups are byte-identical; all {len(spec["entities"])} entity boxes are stable')


def scenario_three(run_root):
    inputs, output = run_root / '03-input', run_root / '03-output'
    inputs.mkdir()
    write_text(inputs / 'ambiguous_notes.txt', f'{EXAMPLE}. Synthetic fragment for uncertainty testing.\n'
               'SMAD7 is listed as a gene and as a protein; SERPINE1 is listed as a gene.\n'
               'The relation note says SMAD7 / SERPINE1, with no direction or entity type for SMAD7.\n')
    common = 'ambiguity_notes'
    entities = [
        entity('smad7g', 'SMAD7', 'gene', 'nucleus', 'SMAD7', common, 2),
        entity('smad7p', 'SMAD7', 'protein', 'cytoplasm', 'SMAD7', common, 2),
        entity('serpine1', 'SERPINE1', 'gene', 'nucleus', 'SERPINE1', common, 2),
    ]
    edges = [edge('unclear_relation', 'SMAD7', 'serpine1', 'uncertain', evidence(common, 3, 'unverified_or_missing'),
                  direction='unknown')]
    path = case(inputs, 'illustrative-uncertain', 'Unresolved name and edge direction', entities, edges,
                [{'source_id': common, 'path': 'ambiguous_notes.txt', 'version': 'illustrative'}])
    cli('run', '--case', path, '--out', output)
    print('03 independent verify:', cli('verify', '--out', output))
    result, spec = (read_json(output / name) for name in ('result.json', 'spec.json'))
    check(result['status'] == 'partial' and result['uncertainty'], 'Missing direction and ambiguous entity produce partial')
    unresolved = spec['edges'][0]
    check(unresolved['source'] not in {'smad7g', 'smad7p'} and unresolved['target'] == 'serpine1'
          and unresolved['kind'] == 'uncertain' and unresolved.get('direction') == 'unknown',
          'The ambiguous SMAD7 endpoint remains separate from the gene and protein')
    check(unresolved.get('confidence') is None, 'No confidence score is invented')
    check(all(item.get('log2FC') is None and item.get('p_val') is None for item in spec['entities']),
          'No experimental values are invented')
    root = ET.parse(output / 'pathway.svg').getroot()
    relation = svg_element(root, 'edge-unclear_relation')
    check(relation.get('data-evidence-status') == 'unverified_or_missing'
          and '?' in ''.join(relation.itertext()) and not edge_tip(relation)
          and child(relation, 'edge-line').get('stroke-dasharray', 'none') != 'none',
          'Uncertain interaction has a visible dashed mark and question mark, with no directed tip')
    verify_drawio(output, spec)
    print('   unresolved alias kept as a placeholder; missing direction, p-value and confidence remain unknown')
    staged, work = run_root / '03-no-preview-tools', run_root / '03-staged-work'
    environment = {'PATH': str(run_root / 'no-optional-executables')}
    common = ('--out', staged, '--work', work)
    cli('inspect', '--case', path, *common, env=environment)
    cli('extract', '--inspection', work / 'inspection.json', *common, env=environment)
    cli('plan', *common, env=environment)
    cli('render', *common, env=environment)
    cli('export', '--out', staged, env=environment)
    cli('verify', '--out', staged, env=environment)
    check_exports(staged, required_png=False)
    record = read_json(staged / 'result.json')
    preview = record['render_report']['preview']
    check(all(x["status"]=="unavailable" for x in preview["tool_availability"].values()) and record['status'] == 'partial'
          and not preview["uncertainty"] and record['uncertainty'], 'Missing optional tools are honestly reported')
    print('   staged inspect/extract/plan/render/export/verify also pass with every optional tool absent')


def mutate_svg(path, identity, transform):
    tree = ET.parse(path)
    transform(svg_element(tree.getroot(), identity))
    tree.write(path, encoding='utf-8', xml_declaration=True)


def receptor_in_nucleus(folder):
    path = folder / 'spec.json'
    spec = read_json(path)
    receptor = next(item for item in spec['entities'] if item['entity_id'] == 'r1')
    nucleus = next(item for item in spec['compartments'] if item['compartment_id'] == 'nucleus')
    receptor.update(compartment_id='nucleus', y=nucleus['boundary_y'] + 65)
    write_json(path, spec)


def inhibition_as_activation(folder):
    tree = ET.parse(folder / 'pathway.svg')
    root = tree.getroot()
    inhibitor = svg_element(root, 'edge-smad7_blocks_smad2')
    triangle = edge_tip(svg_element(root, 'edge-serpine1_induction'))[0]
    for point in inhibitor.iter():
        if point.get('data-endpoint') == 'bar':
            point.tag = triangle.tag
            point.attrib.clear()
            point.attrib.update(triangle.attrib)
    tree.write(folder / 'pathway.svg', encoding='utf-8', xml_declaration=True)


def protein_slanted(folder):
    mutate_svg(folder / 'pathway.svg', 'entity-smad7p',
               lambda element: child(element, 'entity-label').set('font-style', 'italic'))


def missing_badge(folder):
    def remove(element):
        for part in element.iter():
            if part.tag == f'{{{SVG}}}text' and '+P' in ''.join(part.itertext()):
                part.text = ''
    mutate_svg(folder / 'pathway.svg', 'edge-smad3_phosphorylation', remove)


def legend_mismatch(folder):
    path = folder / 'pathway.svg'
    tree = ET.parse(path)
    swatch = next(item for item in tree.iter() if item.get('data-legend-log2fc') not in (None, '0'))
    swatch.set('fill', '#101010')
    tree.write(path, encoding='utf-8', xml_declaration=True)


def detached_connector(folder):
    path = folder / 'pathway.drawio'
    tree = ET.parse(path)
    connector = next(item for item in tree.iter('mxCell') if item.get('id') == 'edge-nuclear_import')
    del connector.attrib['target']
    tree.write(path, encoding='utf-8', xml_declaration=True)


def missing_contract(folder):
    path = folder / 'result.json'
    result = read_json(path)
    del result['evidence_map']
    write_json(path, result)


def scenario_four(run_root, baseline):
    sentinels = (
        ('receptor_in_nucleus', receptor_in_nucleus, 'spec.json', 'RECEPTOR_BOUNDARY'),
        ('inhibition_as_activation', inhibition_as_activation, 'pathway.svg', 'SVG_EDGE'),
        ('protein_slanted', protein_slanted, 'pathway.svg', 'SVG_ENTITY'),
        ('missing_badge', missing_badge, 'pathway.svg', 'SVG_EDGE'),
        ('legend_mismatch', legend_mismatch, 'pathway.svg', 'SVG_LEGEND'),
        ('detached_connector', detached_connector, 'pathway.drawio', 'DRAWIO_EDGE'),
        ('missing_contract', missing_contract, None, 'CONTRACT'),
    )
    for name, change, artifact, expected_code in sentinels:
        folder = run_root / f'04-{name}'
        shutil.copytree(baseline, folder)
        change(folder)
        if artifact:
            # Recompute the manifest so this test exercises the semantic gate beyond hash mismatch.
            path = folder / 'result.json'
            result = read_json(path)
            data = (folder / artifact).read_bytes()
            result['artifact_manifest'][artifact] = {'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}
            write_json(path, result)
        detail = cli('verify', '--out', folder, want=1)
        diagnostic = next((line for line in detail.splitlines() if f'{expected_code}:' in line), None)
        check(diagnostic is not None, f'{name} failed without the expected {expected_code} diagnostic:\n{detail}')
        print(f'04 {name}: verify 1\n   {diagnostic.strip()}')



def manifest(out, empty=False):
    result = read_json(out/'result.json')
    preview = result['render_report']['preview']
    check(result['status']=='success' and not result['uncertainty'], str(result['uncertainty']))
    for name, info in result['artifact_manifest'].items():
        data = (out/name).read_bytes()
        check(info == {'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()},name)
    check(preview['checks']['png']['status']=='passed','PNG validation')
    if empty:
        check(preview['renderer']=='stdlib_svg_png','Expected internal renderer')
        for key in ('pdfinfo','pdftotext'):
            check(preview['checks'][key]['status']==preview['tool_availability'][key]['status']=='unavailable',key)
        data = (out/'preview.png').read_bytes()
        check(data[24:26]==bytes([8,2]),'PNG must contain RGB8')
        pos, pixels = 8, bytearray()
        while pos < len(data):
            length, tag = struct.unpack_from('>I4s',data,pos)
            end = pos+8+length
            check(zlib.crc32(data[pos+4:end])==struct.unpack_from('>I',data,end)[0],'CRC')
            if tag==b'IDAT':
                pixels.extend(data[pos+8:end])
            pos=end+4
        raw = zlib.decompress(pixels)
        w,h = preview['dimensions_px']
        check(len(raw)==(3*w+1)*h and len(set(raw))>1,'Substantial pixel data')
        if out.name.startswith("06-"):
            rows = [raw[j*(3*w+1)+1:(j+1)*(3*w+1)] for j in range(h)]
            check(rows[100][75*3:78*3]==bytes.fromhex('276477')*3,'ellipse interior')
            check(any(bytes.fromhex('112233')*4 in r[370*3:400*3] for r in rows[90:110]),'marker interior')
    print(out.name,preview['renderer'],check_exports(out,True),result['status'])


def templates(root):
    doc = (CLI.parents[1]/'SKILL.md').read_text(encoding='utf-8')
    model, patch = [json.loads(block) for block in re.findall(r'```json\n(.*?)```',doc,re.S)]
    folder = root/'05-input'
    folder.mkdir()
    source = folder/'case.json'
    notes = folder/'notes.txt'
    write_text(notes, re.search(r'```text\n(.*?)```',doc,re.S)[1])
    write_text(folder/'noise.txt','X activates Y.\n')
    write_text(folder/'task.md',EXAMPLE)
    write_json(source,{'case_id':'demo','materials':[{'path':'notes.txt','source_id':'notes'}]})
    model_path, patch_path = root/'model.json', root/'patch.json'
    write_json(model_path,model)
    write_json(patch_path,patch)
    table = folder/'data.csv'
    header = 'entity_id,log2FC,p_val,edge_id,confidence\n'
    write_text(table,header+'g,-2,0.3,act,0.2\n')
    for name,env in [('05-normal',{}),('05-empty',{'PATH':''})]:
        out = root/name
        cli('run','--case',source,'--model',model_path,'--csv',table,'--out',out,env=env)
        cli('verify','--case',source,'--out',out,env=env)
        manifest(out,bool(env))
        spec = read_json(out/'spec.json')
        check(len(spec['entities'])==8 and len({e['kind'] for e in spec['edges']})==6,'six classes')
        check(len(spec['data_mapping'])==3 and all(m['locator']=='line:2' for m in spec['data_mapping']),'CSV rows')
        check({e.get('modification') for e in spec['edges']}=={None,'+P','Ub','Ac'},'badges')
        verify_drawio(out,spec)
    edited,update = root/'05-edit',root/'update.csv'
    write_text(update,header+'g,1,0.01,act,0.8\n')
    cli('edit','--spec',out/'spec.json','--svg',out/'pathway.svg','--patch',patch_path,'--csv',update,'--out',edited)
    cli('verify','--out',edited)
    manifest(edited)
    revised = read_json(edited/'spec.json')
    nodes = {e['entity_id']:e for e in revised['entities']}
    edges = {e['edge_id']:e for e in revised['edges']}
    check(nodes['r']['label']=='Receptor R' and nodes['a']['aliases']==['Factor A'],'rename and alias')
    check(nodes['g']['log2FC']==1 and nodes['g']['p_val']==.01 and edges['act']['confidence']==.8,'CSV update')
    check([edges['act'][k] for k in ('source','kind','target')]==['a','inhibition','r'],'reversal')
    check('c' in nodes and 'cb' in edges and 'stop' not in edges,'add/remove')
    check(spec['compartments']==revised['compartments'] and all(
        nodes[e['entity_id']][k]==e[k] for e in spec['entities'] for k in ('x','y','width','height')),'locked boxes')
    protected = {'layer-compartments','layer-background'} | {'entity-'+i for i in nodes if i not in ('r','g','c')}
    protected |= {'edge-'+i for i in edges if i not in ('act','cb')}
    before,after = [bytes_of_elements((d/'pathway.svg').read_bytes(),protected) for d in (out,edited)]
    check(before==after,'Protected bytes')
    print('05 locked',len(protected),'groups and',len(spec['entities']),'entity boxes')
    cleanup = root/'remove.json'
    write_json(cleanup,{'operations':[{'op':'remove_edge','edge_id':'cb'},{'op':'remove_entity','entity_id':'c'},
                                    {'op':'rename_compartment','compartment_id':'nucleus','label':'Nuclear space'}]})
    cli('edit','--spec',edited/'spec.json','--svg',edited/'pathway.svg','--patch',cleanup,'--out',root/'05-remove')
    cli('verify','--out',root/'05-remove')
    return edited,patch_path,model


def external(root,patch):
    folder = root/'06-input'
    folder.mkdir()
    source,case_file = folder/'starter.svg', folder/'case.json'
    write_json(case_file,{'case_id':'external'})
    write_text(source,'''<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">
<svg xmlns="http://www.w3.org/2000/svg" width="400" height="160">
<defs><marker id="tip" markerWidth="8" markerHeight="8" viewBox="0 0 8 8" refX="8" refY="4" orient="auto"><path d="M0 0 L8 4 L0 8 Z" fill="#112233"/></marker></defs>
<rect id="frame" x="4" y="4" width="392" height="152" stroke="#456" fill="white"/>
<text id="caption" x="30" y="30">Original</text>
<ellipse id="sample" cx="60" cy="80" rx="32" ry="20" fill="red"/>
<path id='curve'   d="M 92 80 Q 140 40 180 80 C 200 140 250 40 320 80" fill="none" stroke-width="3" stroke="#123" marker-end="url(#tip)"/>
<circle id="obsolete" cx="200" cy="30" r="3"/>
</svg>''')
    cli('inspect','--case',case_file,'--work',root/'06-work')
    check(any(s['role']=='starter_svg' for s in read_json(root/'06-work/inspection.json')['sources']),'starter')
    for cmd,env in [('patch-svg',{'PATH':''}),('edit',{})]:
        out = root/('06-'+cmd)
        cli(cmd,'--case',case_file,'--svg',source,'--patch',patch,'--out',out,env=env)
        cli('verify','--case',case_file,'--out',out,env=env)
        manifest(out,bool(env))
        diff=read_json(out/'edit_diff.json')
        check(set(diff['preserved_ids'])=={'tip','curve'} and
              set(diff['changed_ids'])=={'caption','sample','frame','obsolete'},'SVG diff')
        check((out/'edit_base.svg').read_bytes()==source.read_bytes(),'saved original')
        svg=(out/'pathway.svg').read_bytes()
        check(bytes_of_elements(svg,{'curve','tip'})==bytes_of_elements(source.read_bytes(),{'curve','tip'}),'marker')
        check(b'Revised pathway' in svg and b'#276477' in svg and b'obsolete' not in svg,'external edits')


def pdf_source(root,model):
    folder = root/'07-input'
    folder.mkdir()
    sys.path.insert(0,str(CLI.parent))
    from drawing import export_pdf
    lines = (root/'05-input/notes.txt').read_text().splitlines()
    body = ''.join(f'<text x="25" y="{30+i*27}">{t}</text>' for i,t in enumerate(lines))
    svg = f'<svg viewBox="0 0 950 260">{body}</svg>'
    (folder/'paper.pdf').write_bytes(export_pdf({},svg))
    case_file = folder/'case.json'
    write_json(case_file,{'case_id':'pdf','materials':[{'path':'paper.pdf','source_id':'notes'}]})
    for e in model['evidence']+[e['evidence'] for e in model['edges'] if 'evidence' in e]:
        e.update(locator='page:1',reviewed_original=True)
    if shutil.which('pdftotext'):
        matches = json.loads(cli('locate','--case',case_file,'--query','phosphorylates'))
        match = next(m for m in matches if m['source_id']=='notes')
        check(match['page']==1 and match['line']>0 and 'phosphorylates' in match['quote'],'PDF locate')
        from model import _source, check_locator
        original = _source(folder/'paper.pdf','material')
        for locator,quote in [('page:2',match['quote']),('line:1',match['quote']),('page:1','nonexistent quote')]:
            check(not check_locator(original,locator,quote)[0],'wrong PDF anchor accepted')
        model['edges'][2]['evidence'].update(locator=match['locator'],quote='R   phosphorylates B．')
        write_json(root/'paper.json',model)
        out=root/'07-out'
        cli('run','--case',case_file,'--model',root/'paper.json','--out',out)
        cli('verify','--case',case_file,'--out',out)
        manifest(out)
        check(all(e['location_check']=='matched' for e in read_json(out/'spec.json')['evidence']),'PDF matched')
        print('07 PDF locate',match)
    else:
        print('07 pdftotext unavailable, checking caller review only')
    model['edges'][2]['evidence']['locator']='page:1'
    write_json(root/'review.json',model)
    out=root/'07-reviewed'
    cli('run','--case',case_file,'--model',root/'review.json','--model-only','--out',out,env={'PATH':''})
    check(read_json(out/'result.json')['status']=='partial','PDF review limitation')



def more_gates(root, baseline, edited):
    def corrupt(name, base, file, change, code, refresh=True):
        out = root/('08-'+name)
        shutil.copytree(base,out)
        path = out/file
        if file.endswith('.json'):
            data = read_json(path)
            change(data)
            write_json(path,data)
        elif file.endswith('.svg'):
            tree = ET.parse(path)
            change(tree.getroot())
            tree.write(path,encoding='utf-8',xml_declaration=True)
        else:
            path.write_bytes(path.read_bytes()+b'!')
        if refresh and file!='result.json':
            result = read_json(out/'result.json')
            result['artifact_manifest'][file]={'bytes':path.stat().st_size,
                                               'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
            write_json(out/'result.json',result)
        detail = cli('verify','--out',out,want=1)
        check(code in detail,detail)
        print('08',name,'verify 1',code)

    def overlap(spec):
        a,b=spec['entities'][1:3]
        b.update(x=a['x'],y=a['y'])

    corrupt('gene',baseline,'pathway.svg',lambda r:child(svg_element(r,'entity-serpine1'),'entity-label').set(
        'font-style','normal'),'SVG_ENTITY')
    corrupt('overlap',baseline,'spec.json',overlap,'ENTITY_OVERLAP')
    corrupt('reversed',baseline,'spec.json',lambda s:s['edges'][1]['route'].reverse(),'EDGE_TERMINALS')
    corrupt('dangling',baseline,'spec.json',lambda s:s['edges'][0].update(target='absent'),'EDGE_TERMINALS')
    corrupt('move',edited,'spec.json',lambda s:s['entities'][0].update(x=111),'EDIT_INTEGRITY')
    corrupt('layer',edited,'pathway.svg',lambda r:svg_element(r,'layer-compartments').set('transform','translate(5)'),
            'EDIT_INTEGRITY')
    for file in ('preview.png','pathway.pdf'):
        corrupt(file,baseline,file,None,'ARTIFACT_HASH',False)
    corrupt('minimum',baseline,'result.json',lambda r:r.update(evidence_map=[]),'minItems')
    corrupt('forbidden',baseline,'result.json',lambda r:r.update({'unit'+'_id':'bad'}),'invalid field name')
    source = root/'01-input/wrana1994.txt'
    original = source.read_bytes()
    try:
        source.write_bytes(original+b'!')
        check('SOURCE_FINGERPRINT' in cli('verify','--out',baseline,want=1),'changed input')
        print('08 source verify 1 SOURCE_FINGERPRINT')
    finally:
        source.write_bytes(original)
    cli('verify','--out',baseline)


def partial_and_fallback(root):
    folder = root/'09-input'
    folder.mkdir()
    source = folder/'case.json'
    write_json(source,{'case_id':'diagnostics','species':'human',
                       'entities':[{'entity_id':i,'kind':'protein','compartment_id':'cytoplasm',
                                    'label':i,'official_symbol':i} for i in 'ABC'],
                       'edges':[{'source':'A','target':'B','edge_id':'one','kind':'activation','direction':'unknown'},
                                {'source':'A','target':'C','edge_id':'two','kind':'activation'},
                                {'source':'A','target':'C','edge_id':'three','kind':'inhibition'}]})
    write_text(folder/'metrics.csv','entity_id,log2FC,p_val\nA,2,\nA,-1,\n')
    out = root/'09-partial'
    cli('run','--case',source,'--out',out)
    cli('verify','--out',out)
    result = read_json(out/'result.json')
    codes = {r['code'] for r in result['uncertainty']}
    check(result['status']=='partial' and {'relationship_conflict','direction_unresolved','data_metric_missing',
                                         'data_metric_conflict'}<=codes,str(codes))
    check(all(e['kind']=='uncertain' for e in result['edges']) and not result['data_mapping'],'no invented values')
    print('09 partial',sorted(codes))
    tools = root/'broken-tools'
    tools.mkdir()
    for tool in ('pdftoppm','rsvg-convert'):
        path = tools/tool
        write_text(path,'#!/bin/sh\nexit 1\n')
        path.chmod(0o700)
    out = root/'09-fallback'
    cli('run','--case',root/'05-input/case.json','--model',root/'model.json','--out',out,env={'PATH':str(tools)})
    cli('verify','--out',out)
    manifest(out,True)
    checks = read_json(out/'render_report.json')['preview']['checks']
    check(all(checks[t]['status']=='failed' for t in ('pdftoppm','rsvg-convert')),'both external attempts failed')


def main():
    BASE.mkdir(parents=True, exist_ok=True)
    run_root = Path(tempfile.mkdtemp(prefix='illustrative-', dir=BASE))
    print(f'{EXAMPLE} | {run_root}', flush=True)
    edited,patch,model=templates(run_root)
    external(run_root,patch)
    pdf_source(run_root,model)
    inputs, baseline = scenario_one(run_root)
    scenario_two(run_root, inputs, baseline)
    scenario_three(run_root)
    scenario_four(run_root, baseline)
    more_gates(run_root,baseline,edited)
    partial_and_fallback(run_root)
    print(f'{EXAMPLE} | all scenarios passed, 18 verify rejection tests')


if __name__ == '__main__':
    main()
