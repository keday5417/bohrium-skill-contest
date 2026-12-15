#!/usr/bin/env python3
"""Illustrative Example. Generate all inputs, artifacts and sentinels under /tmp."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from xml.parsers import expat

BASE = Path('/tmp')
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
    command = [sys.executable, '-S', str(CLI), action, *(str(arg) for arg in args)]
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
    check(not any(preview['tool_availability'].values()) and record['status'] == 'partial'
          and not preview['uncertainty'] and record['render_report']['tool_notes'] and record['uncertainty'], 'Missing optional tools are honestly reported')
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


def main():
    with tempfile.TemporaryDirectory(prefix='f02-illustrative-', dir=BASE) as folder:
        scenarios(Path(folder))


def scenarios(run_root):
    print(f'{EXAMPLE} | {run_root}', flush=True)
    inputs, baseline = scenario_one(run_root)
    scenario_two(run_root, inputs, baseline)
    scenario_three(run_root)
    scenario_four(run_root, baseline)
    scenario_five(run_root, baseline)
    print(f'{EXAMPLE} | all six scenarios passed')


def scenario_five(root, baseline):
    import re
    import zipfile
    import zlib

    env = {"PATH": ""}
    source = root/"05-input"
    source.mkdir()
    case_path = source/"case.json"
    write_json(case_path, {"case_id":"illustrative-v3", "materials":[{"source_id":"notes", "path":"notes.txt"}]})
    write_text(source/"notes.txt", "Human cytoplasmic proteins A and B. A activates B.\n"
               "A inhibits B under condition II.\n")
    compressed = zlib.compress(b"BT (SingleText) Tj [(Array) 10 (Text)] TJ ET")
    (source/"paper.pdf").write_bytes(
        b"%PDF-1.4\n1 0 obj << /Type /Page /Contents 2 0 R >> endobj\n"
        b"2 0 obj << /Filter /FlateDecode /Length " + str(len(compressed)).encode() +
        b" >>\nstream\n"+compressed+b"\nendstream\nendobj\n%%EOF\n")
    with zipfile.ZipFile(source/"data.xlsx","w",zipfile.ZIP_DEFLATED) as book:
        book.writestr("xl/sharedStrings.xml", "<sst><si><t>entity_id</t></si><si><t>a</t></si></sst>")
        book.writestr("xl/worksheets/sheet1.xml", '<worksheet><sheetData>'
                      '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="inlineStr"><is><t>log2FC</t></is></c></row>'
                      '<row r="4"><c r="A4" t="s"><v>1</v></c><c r="B4"><v>1.375</v></c></row>'
                      '</sheetData></worksheet>')
    for term, anchor in (("SingleText","page:1"), ("ArrayText","page:1"), ("1.375","row:4"),
                         ("activates","line:1"), ("illustrative-v3","#/case_id")):
        hits = json.loads(cli("locate","--case",case_path,"--query",term,"--limit",1,env=env))
        check(len(hits)==1 and hits[0]["locator"]==anchor and term in hits[0]["snippet"]
              and hits[0]["source_id"] and Path(hits[0]["file"]).is_file(), term)
    skill = (CLI.parents[1]/"SKILL.md").read_text(encoding="utf-8")
    templates = re.findall(r"\x60{3}json\n(.*?)\n\x60{3}", skill, re.S)
    model, edit, patch = [root/f"template-{i}.json" for i in range(3)]
    check(len(templates)==3, "Model and both patch templates present")
    for path, contents in zip((model,edit,patch), templates):
        write_text(path, contents)
    base, revised = root/"05-base",root/"05-edit"
    cli("run","--case",case_path,"--model",model,"--out",base,env=env)
    cli("verify","--case",case_path,"--out",base,env=env)
    result = read_json(base/"result.json")
    report = result["render_report"]
    check(result["status"]=="success" and not result["uncertainty"] and not report["uncertainty"]
          and report["preview"]["renderer"]=="stdlib_svg_png" and report["tool_notes"], result["uncertainty"])
    check(result["data_mapping"][0]["locator"]=="row:4" and result["entities"][0]["log2FC"]==1.375,
          "First worksheet supplies metric and physical row")
    check_exports(base, True)
    cli("edit","--spec",base/"spec.json","--svg",base/"pathway.svg","--patch",edit,"--out",revised,env=env)
    check(read_json(revised/"spec.json")["edges"][0]["kind"]=="inhibition","Template B changes sign")
    cli("verify","--out",revised,env=env)
    empty = root/"empty.json"
    write_json(empty, {"nodes":[], "edges":[]})
    fallback = root/"fallback"
    cli("extract","--case",root/"01-input"/"case.json","--model",empty,"--work",fallback,env=env)
    check(len(read_json(fallback/"pathway_model.json")["entities"])==11,"Empty supplement preserves default extraction")
    full = root/"05-full"
    cli("run","--case",root/"01-input"/"case.json","--out",full,env=env)
    check(read_json(full/"result.json")["status"]=="success", "Full pathway with empty PATH")
    check_exports(full, True)
    for folder, filename in ((base,"pathway.pdf"),(base,"preview.png"),(baseline,"preview.png")):
        path = folder/filename
        data = path.read_bytes()
        path.write_bytes(data[:40]+bytes([data[40]^1])+data[41:])
        check("ARTIFACT_HASH" in cli("verify","--out",folder,want=1,env=env), filename)
        path.write_bytes(data)
    def chunk(kind, payload):
        return struct.pack(">I",len(payload)) + kind + payload + struct.pack(">I",zlib.crc32(kind+payload))

    blank = root/"05-blank"
    shutil.copytree(base, blank)
    width, height = report["preview"]["dimensions_px"]
    raw = (b"\0" + b"\xff" * (3*width)) * height
    data = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR",struct.pack(">IIBBBBB",width,height,8,2,0,0,0))
            + chunk(b"IDAT",zlib.compress(raw)) + chunk(b"IEND",b""))
    (blank/"preview.png").write_bytes(data)
    check("Blank PNG" in cli("verify","--out",blank,want=1,env=env),"Valid CRC cannot hide a blank canvas")
    broken = root/"05-tools"
    broken.mkdir()
    for tool in ("pdftoppm","rsvg-convert","pdfinfo","pdftotext"):
        write_text(broken/tool,f"#!{sys.executable} -S\nraise SystemExit(3)\n")
        (broken/tool).chmod(0o700)
    cli("export","--out",revised,env={"PATH":str(broken)})
    failed = read_json(revised/"result.json")
    check(failed["status"]=="partial" and failed["render_report"]["preview"]["renderer"]=="stdlib_svg_png"
          and len(failed["render_report"]["uncertainty"])>=4,"Actual renderer failures remain visible")
    print("05 PATH empty, stdlib_svg_png success, zero uncertainty, PDF/XLSX lookup, templates and tamper checks passed")

    starter, out = source/"starter.svg", root/"06-output"
    protected = """<g id='fixed' data-note="x > y"><circle cx="25" cy="25" r="8"/></g>"""
    original = (f'<svg xmlns="{SVG}" width="320" height="160">' + protected +
                '<rect id="box" x="45" y="45" width="120" height="60" fill="#fff" stroke="#222"/>'
                '<text id="label" x="55" y="80">Old</text><line id="link" x1="165" y1="75" x2="290" y2="75" stroke="red"/>'
                '<text id="obsolete" x="20" y="128">remove</text></svg>')
    write_text(starter, original)
    cli("inspect","--case",case_path,"--work",root/"06-work",env=env)
    check(read_json(root/"06-work"/"inspection.json")["starter_svgs"][0]["name"]=="starter.svg","SVG discovery")
    args = ("--svg",starter,"--patch",patch,"--out",out,"--case",case_path)
    cli("patch-svg",*args,env=env)
    cli("verify","--out",out,"--case",case_path,env=env)
    text = (out/"figure.svg").read_text(encoding="utf-8")
    check(protected in text and 'stroke-width="2"' in text and 'stroke="#22564f"' in text
          and "Protein A" in text and "obsolete" not in text and (out/"original.svg").read_bytes()==starter.read_bytes()
          and len(read_json(out/"result.json")["change_records"])==4, "Preserved SVG byte ranges and applied edits")
    for bad in ('<script/>','<image href="https://example.org"/>','<g onclick="bad"/>',
                '<g fill="url(https://example.org)"/>','<g id="box"/>'):
        write_text(starter,original.replace("</svg>",bad+"</svg>"))
        cli("patch-svg",*args,want=1,env=env)
    write_text(starter,'<!DOCTYPE svg [<!ENTITY x "unsafe">]>'+original)
    cli("patch-svg",*args,want=1,env=env)
    write_text(starter,original)
    write_text(out/"figure.svg",text.replace("fixed","forged"))
    check("disagree" in cli("verify","--out",out,want=1,env=env),"Replay detects collateral edits")
    write_text(starter,original.replace("</svg>",'<text x="30" y="145">中文 🧬</text></svg>'))
    cli("patch-svg",*args,env=env)
    result = read_json(out/"result.json")
    report = result["render_report"]
    check(result["status"]=="partial" and any("question mark" in m for m in report["uncertainty"])
          and any("STSong-Light" in m for m in report["tool_notes"])
          and all("STSong-Light" not in m for m in report["uncertainty"]), "Missing glyph vs font advice")
    print("06 external SVG preserved, four operations, unsafe input and replay negatives passed")


if __name__ == '__main__':
    main()
