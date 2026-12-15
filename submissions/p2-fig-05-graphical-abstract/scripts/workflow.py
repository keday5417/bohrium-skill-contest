"""Assemble reviewable panel decisions, caption and Harbor runtime output."""

from copy import deepcopy
from pathlib import Path
import shutil

from contracts import artifact_path, artifact_rules, as_schema, schema_errors, write_bytes, write_json
from model import FACT, INFERENCE, MISSING, aliases, check_id, uncertainty

OUTPUTS = {
    'editable_svg': 'abstract.svg', 'editable_drawio': 'abstract.drawio',
    'pdf': 'abstract.pdf', 'png': 'abstract.png', 'panel_point_map': 'panel_point_map.json',
    'render_report': 'render_report.json', 'model': 'model.json', 'caption': 'caption.md',
}
ALIASES = {'svg': 'editable_svg', 'svg_path': 'editable_svg', 'svg_file': 'editable_svg',
           'drawio': 'editable_drawio', 'drawio_path': 'editable_drawio', 'drawio_file': 'editable_drawio',
           'pdf_path': 'pdf', 'pdf_preview': 'pdf', 'png_path': 'png', 'png_preview': 'png',
           'caption_path': 'caption', 'panel_point_map_path': 'panel_point_map',
           'render_report_path': 'render_report', 'editable_source': 'editable_svg',
           'editable_source_path': 'editable_svg', 'rendered_pdf': 'pdf', 'rendered_png': 'png',
           'source_svg': 'editable_svg', 'source_drawio': 'editable_drawio'}


STATES = {'verified': FACT, 'observed': FACT, 'fact': FACT,
          'inferred': INFERENCE, 'derived': INFERENCE,
          'missing': MISSING, 'unverified': MISSING}


def normalize_spec(raw):
    """Translate Agent shorthand before the normal four-panel validation."""
    spec = deepcopy(raw)
    aliases(spec, 'panels', 'sections', 'stages')
    panels = spec.setdefault('panels', [])
    catalog = {}
    for record in spec.get('evidence', []):
        aliases(record, 'evidence_id', 'id')
        key = check_id(record.pop('evidence_id'), 'evidence_id')
        if key in catalog:
            raise ValueError(f'Duplicate evidence reference {key}')
        catalog[key] = record

    def resolve(obj, field='evidence', *, claim=False):
        if field not in obj:
            return
        refs = obj[field]
        if isinstance(refs, (str, dict)):
            refs = [refs]
        resolved = []
        for ref in refs:
            if isinstance(ref, dict):
                aliases(ref, 'evidence_id', 'id')
                if set(ref) == {'evidence_id'}:
                    ref = ref['evidence_id']
            if isinstance(ref, str):
                if ref not in catalog:
                    raise ValueError(f'Unknown evidence reference {ref}')
                ref = catalog[ref]
            state = STATES.get(ref.get('status'), ref.get('status', FACT))
            if state != FACT:
                if not claim or state not in (INFERENCE, MISSING) or obj.get('status', state) != state:
                    raise ValueError('Conflicting evidence classification')
                obj['status'] = state
                if 'reason' in ref:
                    obj.setdefault('reason', ref['reason'])
            resolved.append(ref)
        obj[field] = resolved

    def shorthand(obj):
        aliases(obj, 'headline', 'takeaway', 'key_finding')
        aliases(obj, 'metrics', 'highlights')
        for name in ('headline', 'metrics'):
            if name not in obj:
                continue
            values = obj.pop(name)
            if not isinstance(values, list):
                values = [values]
            target = obj
            if obj is spec:
                pid = 'p4' if name == 'headline' else 'p3'
                target = next((p for p in panels if p.get('panel_id') == pid), None)
                if target is None:
                    target = {'panel_id': pid}
                    panels.append(target)
            for value in values:
                item = {'text': value} if isinstance(value, str) else value
                if obj is not spec:
                    for key in ('evidence', 'evidence_id', 'evidence_ids', 'status', 'reason'):
                        if key in obj:
                            item.setdefault(key, obj[key])
                target.setdefault('items', []).append(item)

    resolve(spec, 'title_evidence')
    shorthand(spec)
    for panel in panels:
        shorthand(panel)
        resolve(panel, 'title_evidence')
        for group in ('items', 'caption', 'entities', 'edges'):
            for item in panel.get(group, []):
                if group in ('items', 'caption'):
                    aliases(item, 'text', 'headline', 'takeaway', 'key_finding')
                if 'status' in item:
                    item['status'] = STATES.get(item['status'], item['status'])
                aliases(item, 'evidence', 'evidence_id', 'evidence_ids')
                if 'evidence' not in item and group in ('items', 'caption') and ('source' in item or 'source_id' in item):
                    keys = ('source', 'source_id', 'quote', 'excerpt', 'locator', 'line', 'end_line', 'page',
                            'pointer', 'row', 'columns', 'cells')
                    item['evidence'] = [{key: item[key] for key in keys if key in item}]
                resolve(item, claim=True)
    for obj in [spec, *panels]:
        if isinstance(obj.get('chart'), dict):
            aliases(obj['chart'], 'source_id', 'source')
            resolve(obj['chart'])
    return spec


def point_map(model, scene):
    output = []
    for panel, geometry in zip(model['panels'], scene['panels']):
        cap_ids = set(geometry.get('caption_item_ids', []))
        figure, caption = [], []
        for group, target in (('items', figure), ('caption', caption), ('entities', figure), ('edges', figure)):
            for entry in panel.get(group, []):
                row = deepcopy(entry)
                if group == 'caption' or entry.get('item_id') in cap_ids:
                    row['placement'] = 'caption'
                    row['reason_for_placement'] = ('layout capacity' if group == 'items' else
                                                    'supporting detail or evidence limitation')
                    caption.append(row)
                else:
                    row['placement'] = 'figure'
                    row['reason_for_placement'] = 'core reading sequence'
                    target.append(row)
        if panel.get('chart'):
            datum_meta = {key: value for key, value in panel['chart'].items() if key != 'rows'}
            figure.append({'item_id': 'p3-chart', 'placement': 'figure', 'status': 'observed_fact',
                           'reason_for_placement': 'core quantitative comparison', **datum_meta})
            for datum in panel['chart']['rows']:
                figure.append({'placement': 'figure', 'status': 'observed_fact',
                               'reason_for_placement': 'exact source record', **datum})
        output.append({'panel_id': panel['panel_id'], 'role': panel['role'], 'title': panel['title'],
                       'title_evidence_ids': panel['title_evidence_ids'], 'geometry': geometry,
                       'figure': figure, 'caption': caption})
    return {'case_id': model['case_id'], 'preset': model['preset'],
            'reading_order': [panel['panel_id'] for panel in model['panels']],
            'panels': output, 'evidence': deepcopy(model['evidence'])}


def caption_bytes(model, mapping):
    title = model['title']
    lines = [f'# {title}', '']
    if model.get('badge'):
        lines.extend([model['badge'], ''])
    for panel in mapping['panels']:
        lines.extend([f"## {panel['title']}", ''])
        for item in panel['figure'] + panel['caption']:
            if 'datum_id' in item:
                chart = next(point for point in panel['figure'] if point.get('item_id') == 'p3-chart')
                text = f"{item['label']} · {item['value']} {chart['unit']}"
            elif item.get('item_id') == 'p3-chart':
                text = f"{item['metric']} ({item['unit']})"
                if item.get('condition'):
                    text += f" · {item['condition']}"
            elif 'source' in item:
                text = item.get('label') or 'Source-described relation'
                text += f" ({item['source']} → {item['target']})"
            else:
                text = item.get('text', item.get('label'))
            identifiers = ', '.join(item['evidence_ids'])
            evidence = f" [{identifiers}]" if identifiers else ''
            state = ' (unverified or missing)' if item.get('status') == MISSING else ''
            lines.append(f"- {text}{state}{evidence}")
        lines.append('')
    return ('\n'.join(lines) + '\n').encode('utf-8')


def export_issues(report):
    """Only diagnostics affect evidence quality. Availability stays in the render inventory."""
    return [uncertainty('export_check', note) for note in report['uncertainty']]


def contract_result(case, model, mapping, sources, report, changes, values=None):
    contract = case.get('output_contract', {})
    output = {
        'case_id': model['case_id'], 'status': 'success', 'sources': list(sources.entries.values()),
        'uncertainty': list(model['uncertainty']),
        'change_records': changes, **OUTPUTS, 'artifacts': dict(OUTPUTS),
    }
    output['uncertainty'].extend(export_issues(report))
    science_partial = any(item.get('status') == MISSING for item in model['uncertainty'])
    for panel in mapping['panels']:
        if (not any(item.get('status') != MISSING for item in panel['figure'])
                or any(item.get('status') == MISSING for item in panel['caption'])):
            science_partial = True
    if report['status'] != 'passed' or science_partial:
        output['status'] = 'partial' if report['status'] != 'failed' else 'failed'
    rule = as_schema(contract)
    properties = rule['properties']
    fields = set(properties) | set(rule['required'])
    facts = {'evidence': model['evidence'], 'source_mapping': model['evidence'], 'panels': mapping['panels'],
             'panel_map': mapping['panels'], 'reading_order': mapping['reading_order'], 'preset': model['preset'],
             'workorder': 'graphical_abstract', 'workorder_kind': 'graphical_abstract',
             'editable_sources': [output['editable_svg'], output['editable_drawio']],
             'exports': [output['pdf'], output['png']],
             'export_report': report, 'render_report': report, 'panel_point_map': mapping,
             'caption': caption_bytes(model, mapping).decode('utf-8')}
    for field in sorted(fields):
        canonical = ALIASES.get(field, field)
        prop = properties.get(field)
        expected = prop.get('type') if isinstance(prop, dict) else prop
        if canonical in facts and (field not in output or expected in ('object', 'array')):
            if field != 'caption' or expected != 'string':
                output[field] = mapping['panels'] if canonical == 'panel_point_map' and expected == 'array' else facts[canonical]
        elif field not in output and canonical in OUTPUTS:
            output[field] = OUTPUTS[canonical]
    for key, value in (values or {}).items():
        if key in fields and key not in output:
            output[key] = value
    if rule.get('additionalProperties') is False:
        output = {field: value for field, value in output.items() if field in properties}
    return output


def declared_artifacts(out, case, result):
    for rule in artifact_rules(case.get('output_contract', {})):
        if not isinstance(rule, dict) or rule.get('required') is False:
            continue
        name = rule.get('path') or rule.get('file') or rule.get('filename')
        if not name:
            continue
        field = rule.get('field', '')
        ext = Path(name).suffix.lower()
        by_extension = {'.svg': 'editable_svg', '.drawio': 'editable_drawio', '.pdf': 'pdf', '.png': 'png'}
        source = OUTPUTS.get(ALIASES.get(field, field)) or OUTPUTS.get(by_extension.get(ext))
        if not source and field.startswith('artifacts.'):
            source = OUTPUTS.get(field.removeprefix('artifacts.'))
        if not source:
            continue
        dest = artifact_path(out, name)
        if dest != out / source:
            if dest.is_file() and dest.read_bytes() != (out / source).read_bytes():
                raise ValueError(f'Conflicting artifact destination {name}')
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(out / source, dest)
        if field.startswith('artifacts.'):
            result['artifacts'][field.removeprefix('artifacts.')] = name
        elif field and '.' not in field and isinstance(result.get(field, name), str):
            result[field] = name


def write_result(out, case, result):
    problems = schema_errors(result, as_schema(case.get('output_contract', {})))
    if problems and result['status'] == 'success':
        result['status'] = 'partial'
    if problems:
        result['uncertainty'].extend(uncertainty('contract_incomplete', problem) for problem in problems)
    write_json(out / 'result.json', result)
