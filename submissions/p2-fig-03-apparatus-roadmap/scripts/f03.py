#!/usr/bin/env python3
"""Build, revise, export, and verify source-bound technical diagrams."""

from __future__ import annotations

import argparse
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
from xml.parsers.expat import ExpatError

from contracts import (CORE, artifact_errors, artifact_path, artifact_rules, as_schema, data_errors,
                       fingerprint, read_json, schema_errors, write_bytes, write_json)
from drawing import CHANNELS, layout, render_drawio, render_svg
from editing import apply_patch, digest, preserve_svg, patch_bytes
from exporter import export_artifacts
from gate import EVIDENCE_STATES, KINDS, model_errors, verify
from intake import build_spec, load_case, remaining_issues


VERSION = '3.0.0'
OUT = Path('/app/output')
HOME = Path(__file__).resolve().parent.parent
FORMATS = {'.svg': 'svg', '.drawio': 'drawio', '.pdf': 'pdf', '.png': 'png'}
ALIASES = {
    'svg': 'svg', 'svg_path': 'svg', 'svg_file': 'svg', 'source_svg': 'svg', 'editable_svg': 'svg',
    'editable_source': 'svg', 'editable_source_file': 'svg', 'editable_source_path': 'svg',
    'editable_file': 'svg', 'source_file': 'svg', 'figure_svg': 'svg', 'diagram_svg': 'svg',
    'drawio': 'drawio', 'drawio_path': 'drawio', 'drawio_file': 'drawio', 'source_drawio': 'drawio',
    'editable_drawio': 'drawio', 'pdf': 'pdf', 'pdf_path': 'pdf', 'pdf_file': 'pdf', 'vector_pdf': 'pdf',
    'export_pdf': 'pdf', 'figure_pdf': 'pdf', 'png': 'png', 'png_path': 'png', 'png_file': 'png',
    'preview': 'png', 'preview_path': 'png', 'preview_png': 'png', 'rendered_png': 'png',
    'render_report_path': 'render_report',
}
FIXED = set(CORE) | {'output_contract', 'diagram_kind', 'diagram_id', 'diagrams', 'artifact_manifest',
                    'render_report', 'spec_path', 'evidence', 'evidence_map', 'components', 'nodes',
                    'connections', 'edges', 'steps', 'stages', 'insets', 'step_order'}


def issue(code, message, element_id=None):
    result = {'code': code, 'message': str(message), 'status': 'unverified_or_missing'}
    if element_id is not None:
        result['element_id'] = element_id
    return result


def load_inputs(args):
    case = getattr(args, 'case', None)
    task = getattr(args, 'task', None)
    here = Path.cwd()
    if case is None:
        case = next((path for path in (Path('/input/case.json'), here / 'case.json') if path.is_file()), None)
    if task is None:
        candidates = ([case.parent / 'task.md'] if case is not None else []) + [Path('/input/task.md'), here / 'task.md']
        task = next((path for path in candidates if path.is_file()), None)
    if case is None and task is None:
        return {}, {'sources': [], 'documents': [], 'uncertainty': []}
    excluded = [getattr(args, key) for key in ('out', 'base', 'spec', 'patch', 'fields') if getattr(args, key, None)]
    return load_case(case, task, exclude=excluded)


def diagrams_for(spec):
    return spec['diagrams'] if isinstance(spec.get('diagrams'), list) and spec['diagrams'] else [spec]


def set_diagrams(spec, diagrams):
    if spec.get('diagrams'):
        spec['diagrams'] = diagrams
        fields = ('diagram_kind', 'diagram_id', 'title', 'nodes', 'edges', 'stages', 'insets', 'step_order',
                  'width', 'height', 'legend_y', 'orientation')
        spec.update({key: diagrams[0][key] for key in fields if key in diagrams[0]})
        return spec
    return diagrams[0]


def attach_source(spec, source, role):
    if not source:
        return None
    source = Path(source).resolve()
    summary = fingerprint(source)
    known = spec.setdefault('sources', [])
    existing = next((item for item in known if item.get('path') == str(source) and item.get('sha256') == summary['sha256']), None)
    if existing:
        return existing['source_id']
    source_id = role + '-' + summary['sha256'][:12]
    known.append({'source_id': source_id, 'path': str(source), 'role': role,
                  'kind': source.suffix.lstrip('.').lower(), 'version': 'sha256:' + summary['sha256'], **summary})
    return source_id


def safe_output(path):
    out = path.resolve()
    if out == HOME or HOME in out.parents or out == Path('/input') or Path('/input') in out.parents:
        raise ValueError('Set --out to /app/output or an isolated local directory')
    return out


def unique_notes(notes):
    output = []
    for note in notes:
        if isinstance(note, str):
            note = issue('source_uncertainty', note)
        if isinstance(note, dict) and note not in output:
            output.append(note)
    return output


def provenance_notes(spec):
    sources = {row.get('source_id') for row in spec.get('sources', []) if isinstance(row, dict) and row.get('sha256') and row.get('path')}
    notes = list(spec.get('uncertainty', []))
    for diagram in diagrams_for(spec):
        raw_evidence = [*spec.get('evidence', []), *diagram.get('evidence', [])]
        evidence = [item for item in raw_evidence if isinstance(item, dict)]
        by_element = {}
        for item in evidence:
            by_element.setdefault(item.get('element_id'), []).append(item)
            if item.get('status') not in EVIDENCE_STATES[:2] or item.get('source_id') not in sources or not item.get('locator'):
                notes.append(issue('unresolved_evidence', item.get('message') or item.get('locator') or 'Source evidence is unresolved.', item.get('element_id')))
        for key, identifier in (('nodes', 'id'), ('edges', 'edge_id'), ('stages', 'stage_id'), ('insets', 'element_id')):
            for row in diagram.get(key, []):
                if not isinstance(row, dict):
                    continue
                name = row.get('element_id') or row.get(identifier)
                linked = by_element.get(name, []) + by_element.get(row.get(identifier), [])
                linked += [item for item in row.get('evidence', []) if isinstance(item, dict)] if isinstance(row.get('evidence'), list) else []
                if not any(item.get('source_id') in sources and item.get('locator') and item.get('status') in EVIDENCE_STATES[:2]
                           for item in linked):
                    notes.append(issue('element_source_unverified', 'Provide a source ID and exact locator for this element.', name))
    return unique_notes(notes)


def drawable(spec):
    """Retain invalid input for verify while drawing the subset with resolved ends."""
    candidate = deepcopy(spec)
    if candidate.get('diagram_kind') not in KINDS:
        candidate['diagram_kind'] = 'apparatus'
    nodes = {row['id']: row for row in candidate.get('nodes', []) if isinstance(row, dict) and isinstance(row.get('id'), str)}
    candidate['nodes'] = list(nodes.values())
    port_ids = {name: {port['port_id'] for port in row.get('ports', []) if isinstance(port, dict) and 'port_id' in port}
                for name, row in nodes.items()}
    candidate['edges'] = [edge for edge in candidate.get('edges', []) if isinstance(edge, dict) and edge.get('edge_id')
                          and edge.get('source') in nodes and edge.get('target') in nodes and edge.get('channel') in CHANNELS
                          and (edge.get('source_port') is None or edge['source_port'] in port_ids[edge['source']])
                          and (edge.get('target_port') is None or edge['target_port'] in port_ids[edge['target']])]
    candidate['insets'] = [inset for inset in candidate.get('insets', []) if isinstance(inset, dict) and inset.get('target') in nodes]
    return candidate


def result_base(spec, notes):
    result = {'case_id': spec['case_id'], 'status': 'partial', 'skill_version': VERSION,
              'output_contract': spec.get('output_contract', {}), 'sources': spec.get('sources', []),
              'uncertainty': list(notes), 'change_records': spec.get('change_records', [])}
    if spec.get('illustrative_example'):
        result['example'] = 'Illustrative Example'
    return result


def add_field(result, field, value):
    parts = field.lstrip('$.').split('.')
    for key in parts[:-1]:
        result = result.setdefault(key, {})
        if not isinstance(result, dict):
            raise ValueError(f'Cannot populate nested artifact field {field}')
    result[parts[-1]] = value


def artifact_value(out, schema, field, path):
    rule = schema
    for name in field.lstrip('$.').split('.'):
        properties = rule.get('properties', {}) if isinstance(rule, dict) else {}
        rule = properties.get(name, {})
    short = {'path': path}
    options = [path, short]
    destination = artifact_path(out, path)
    if destination != out / 'result.json':
        options.append({**short, **fingerprint(destination)})
    return next((value for value in options if not schema_errors(value, rule, root=schema)), path)


def enrich(result, spec, out, listings, names, reviewed, aliases):
    schema = as_schema(spec.get('output_contract', {}))
    declared = set(schema['required']) | set(schema['properties'])
    primary = listings[0]
    first = diagrams_for(spec)[0]
    all_models = diagrams_for(spec)
    all_edges = [edge for model in all_models for edge in model.get('edges', [])]
    all_nodes = [node for model in all_models for node in model.get('nodes', [])]
    all_stages = [stage for model in all_models for stage in model.get('stages', [])]
    all_steps = [next((node for node in model.get('nodes', []) if node['id'] == node_id), {'step_id': node_id})
                 for model in all_models for node_id in model.get('step_order', [])]
    evidence = list(spec.get('evidence', []))
    for diagram in all_models:
        for entry in diagram.get('evidence', []):
            if entry not in evidence:
                evidence.append(entry)
    reports = [read_json(out / item['render_report']) for item in listings if (out / item['render_report']).is_file()]
    result.update(diagram_kind=first['diagram_kind'], diagram_id=first['diagram_id'], diagrams=listings,
                  spec_path='spec.json', evidence=evidence, evidence_map=evidence,
                  render_report=reports[0] if len(reports) == 1 else {'diagrams': reports},
                  artifact_manifest={name: fingerprint(out / name) for name in sorted(names) if (out / name).is_file()})
    sources = [item[key] for item in listings for key in ('svg', 'drawio') if key in item and item[key] in names]
    exports = [item[key] for item in listings for key in ('pdf', 'png') if key in item and item[key] in names]
    result.update(editable_sources=sources, exports=exports)
    for key in ('svg', 'drawio', 'pdf', 'png'):
        if key in primary and primary[key] in names:
            result[key + '_path'] = primary[key]
    options = {
        'nodes': [all_nodes], 'elements': [all_nodes], 'components': [all_nodes], 'apparatus_components': [all_nodes],
        'steps': [all_steps], 'stages': [all_stages], 'phases': [all_stages], 'edges': [all_edges], 'connections': [all_edges],
        'insets': [[item for model in all_models for item in model.get('insets', [])]],
        'step_order': [first.get('step_order', [])], 'title': [first.get('title')],
        'evidence': [evidence, {row['evidence_id']: row for row in evidence if 'evidence_id' in row}],
        'evidence_map': [evidence, {row['evidence_id']: row for row in evidence if 'evidence_id' in row}],
        'data_mapping': [evidence], 'element_sources': [evidence],
        'dimension': [{'width': first.get('width'), 'height': first.get('height'), 'unit': 'px'}],
        'editable_sources': [sources, [{'path': path} for path in sources]],
        'exports': [exports, [{'path': path} for path in exports]],
        'artifacts': [[{'path': key, **item} for key, item in result['artifact_manifest'].items()], result['artifact_manifest']],
        'diagram': [primary, primary['svg']], 'render_checks': [result['render_report']],
    }
    for field, key in ALIASES.items():
        if key in primary and primary[key] in names:
            file = primary[key]
            options[field] = [file, {'path': file, **result['artifact_manifest'].get(file, {})}]
    for field in declared & options.keys():
        rule = schema['properties'].get(field, {})
        valid = next((value for value in options[field] if not schema_errors(value, rule, root=schema)), None)
        if valid is not None:
            result[field] = valid
    for field, path in aliases.items():
        add_field(result, field, artifact_value(out, schema, field, path))
    for field, value in reviewed.items():
        if field in FIXED or field in ALIASES or field in ('spec_path', 'svg_path', 'drawio_path', 'pdf_path', 'png_path'):
            raise ValueError(f'Reviewed fields cannot override measured result field {field}')
        result[field] = value
    if result['uncertainty']:
        result['status'] = 'partial'
    else:
        result['status'] = 'success'
    fields = set(schema['properties']) | set(schema['required'])
    checked = {key: value for key, value in result.items() if key in fields or key in reviewed} if schema.get('additionalProperties') is False else result
    issues = schema_errors(checked, schema) + artifact_errors(out, spec.get('output_contract', {}), result)
    if issues:
        result['status'] = 'partial'
        result['uncertainty'] = unique_notes([*result['uncertainty'], *[issue('output_contract_unmet', message) for message in issues]])
    return result


def names_for(model, index):
    suffix = '' if index == 0 else f'-{index + 1}'
    return {'diagram_id': model['diagram_id'], 'diagram_kind': model['diagram_kind'],
            'svg': f'diagram{suffix}.svg', 'drawio': f'diagram{suffix}.drawio',
            'pdf': f'diagram{suffix}.pdf', 'png': f'preview{suffix}.png',
            'render_report': f'render_report{suffix}.json'}


def materialize_aliases(out, spec, listings, names):
    aliases = {}
    for rule in artifact_rules(spec.get('output_contract', {})):
        if not isinstance(rule, dict):
            continue
        path = rule.get('path') or rule.get('file') or rule.get('filename')
        field = rule.get('field')
        if not path:
            key = ALIASES.get(field)
            if key in listings[0] and listings[0][key] in names:
                aliases[field] = listings[0][key]
            continue
        destination = artifact_path(out, path)
        relative = str(destination.relative_to(out))
        if relative in names or relative == 'result.json':
            if field:
                aliases[field] = path
            continue
        key = FORMATS.get(destination.suffix.lower())
        selected = next((item for item in listings if item['diagram_id'] == rule.get('diagram_id')), listings[0])
        if key not in selected or selected[key] not in names:
            continue
        write_bytes(destination, (out / selected[key]).read_bytes())
        names.add(relative)
        if field:
            aliases[field] = path
    return aliases


def produce(spec, out, dpi, reviewed, svg_overrides=None, revisions=None, retained=None):
    svg_overrides, revisions, retained = svg_overrides or {}, revisions or {}, retained or {}
    safe_output(out)
    errors = data_errors(spec) + data_errors(reviewed)
    if errors:
        raise ValueError(', '.join(errors[:8]))
    layouts, listings, rendered_models, notes = [], [], [], provenance_notes(spec)
    explicit = spec.get('status')
    if explicit in ('partial', 'failed', 'unverified_or_missing') and not notes:
        notes.append(issue('source_marked_partial', 'The input specification reports an incomplete drawing.'))
    for index, model in enumerate(diagrams_for(spec)):
        model.setdefault('diagram_id', 'diagram-' + str(index + 1))
        if model.get('diagram_kind') == 'external_svg':
            layouts.append(model)
            rendered_models.append(model)
            files = names_for(model, index)
            del files['drawio']
            listings.append(files)
            continue
        diagnosed = model_errors(model)
        notes.extend(issue('invalid_model', error, model['diagram_id']) for error in diagnosed)
        usable = drawable(model) if diagnosed else model
        scene = layout(usable)
        if diagnosed:
            saved = {**scene, **{key: model[key] for key in ('nodes', 'edges', 'stages', 'insets') if key in model}}
        else:
            saved = scene
        rendered_models.append(scene)
        layouts.append(saved)
        listings.append(names_for(scene, index))
        if not scene.get('nodes') and not scene.get('stages'):
            notes.append(issue('no_supported_diagram_content', 'No source-supported diagram elements were extracted. Review materials and render a structured specification.', model['diagram_id']))
    spec = set_diagrams(spec, layouts)
    planned = {item[key] for item in listings for key in ('svg', 'drawio', 'pdf', 'png', 'render_report') if key in item}
    planned.update({'spec.json', 'result.json', *revisions, *retained})
    for rule in artifact_rules(spec.get('output_contract', {})):
        name = (rule.get('path') or rule.get('file') or rule.get('filename')) if isinstance(rule, dict) else None
        if name:
            planned.add(str(artifact_path(out, name).relative_to(out)))
    destinations = {artifact_path(out, name).resolve() for name in planned}
    for source in spec.get('sources', []):
        if isinstance(source, dict) and source.get('path') and Path(source['path']).resolve() in destinations:
            if source.get('role') not in ('prior_output_svg',):
                raise ValueError(f'Output would overwrite the protected source {source["path"]}')
    out.mkdir(parents=True, exist_ok=True)
    write_json(out / 'result.json', result_base(spec, [*unique_notes(notes), issue('in_progress', 'Editable files and previews are being generated.')]))
    write_json(out / 'spec.json', spec)
    names = {'spec.json'}
    for name, raw in {**retained, **revisions}.items():
        write_bytes(artifact_path(out, name), raw)
        names.add(name)
    for model, item in zip(rendered_models, listings):
        requested_dpi = dpi if dpi is not None else model.get('dpi', spec.get('dpi', 120))
        try:
            resolution = float(requested_dpi)
        except (ValueError, TypeError):
            resolution = 0
        if not 36 <= resolution <= 600 or not resolution.is_integer():
            notes.append(issue('invalid_export_resolution', f'Requested DPI {requested_dpi!r} is unsupported. Preview uses 120 DPI.', model['diagram_id']))
            resolution = 120
        source = svg_overrides.get(model['diagram_id']) or render_svg(model).encode('utf-8')
        write_bytes(out / item['svg'], source)
        names.add(item['svg'])
        if 'drawio' in item:
            write_bytes(out / item['drawio'], render_drawio(model).encode('utf-8'))
            names.add(item['drawio'])
        with tempfile.TemporaryDirectory(prefix='.f03-export-', dir=out) as job:
            job = Path(job)
            try:
                report = export_artifacts(out / item['svg'], job / item['pdf'], job / item['png'], dpi=resolution)
            except (OSError, ValueError, RuntimeError) as exc:
                report = {'status': 'partial', 'dpi': resolution, 'uncertainty': [f'Export failed: {exc}'], 'dimensions_px': None}
            for key in ('pdf', 'png'):
                path = job / item[key]
                if path.is_file():
                    path.replace(out / item[key])
                    names.add(item[key])
                else:
                    (out / item[key]).unlink(missing_ok=True)
        write_json(out / item['render_report'], report)
        names.add(item['render_report'])
        notes.extend(issue('render_uncertainty', detail, model['diagram_id']) for detail in report.get('uncertainty', []))
        if report.get('status') != 'passed' and not report.get('uncertainty'):
            notes.append(issue('render_uncertainty', 'One or more preview checks could not be completed.', model['diagram_id']))
    aliases = materialize_aliases(out, spec, listings, names)
    result = result_base(spec, unique_notes(notes))
    enrich(result, spec, out, listings, names, reviewed, aliases)
    write_json(out / 'result.json', result)
    problems = verify(out)
    if problems:
        result['status'] = 'partial'
        result['uncertainty'] = unique_notes([*result['uncertainty'], *[issue('verification_failed', error) for error in problems]])
        write_json(out / 'result.json', result)
        problems = verify(out)
    print(f'{result["status"]}: {out / "result.json"}')
    if problems:
        print('\n'.join(problems), file=sys.stderr)
    return int(bool(problems))


def render(args):
    out = safe_output(args.out)
    case, materials = load_inputs(args)
    raw = read_json(args.spec) if args.spec else None
    if args.command == 'render' and not args.spec:
        raise ValueError('render requires --spec; use run for automatic input extraction')
    if raw is not None:
        errors = data_errors(raw)
        if errors:
            raise ValueError(', '.join(errors[:8]))
    spec = build_spec(raw, case, materials)
    if not isinstance(spec, dict):
        raise ValueError('No normalized drawing specification was produced')
    spec['case_id'] = case.get('case_id', spec.get('case_id') or 'local-f03')
    spec['output_contract'] = case.get('output_contract', spec.get('output_contract', {}))
    if data_errors(spec):
        raise ValueError('Input includes a reserved identifier or invalid text; review the materials and render a clean specification.')
    source = attach_source(spec, args.spec, 'structured_spec')
    if args.spec and isinstance(raw, dict) and raw.get('illustrative_example'):
        spec['illustrative_example'] = True
    if source:
        for row in spec.get('evidence', []):
            if row.get('source_id') in ('spec', 'spec.json', 'structured_spec'):
                row['source_id'] = source
        for diagram in diagrams_for(spec):
            for row in diagram.get('evidence', []):
                if row.get('source_id') in ('spec', 'spec.json', 'structured_spec'):
                    row['source_id'] = source
    reviewed = deepcopy(spec.get('result_fields', {}))
    if args.fields:
        reviewed.update(read_json(args.fields))
        attach_source(spec, args.fields, 'reviewed_fields')
    return produce(spec, out, args.dpi, reviewed)


def external_edit(args):
    out = safe_output(args.out)
    case, materials = load_inputs(args)
    patch = read_json(args.patch)
    if data_errors(patch):
        raise ValueError('Invalid SVG patch data')
    operations = patch.get('svg_edits', patch.get('operations')) if isinstance(patch, dict) else patch
    if args.source_svg.resolve() == (out / 'diagram.svg').resolve():
        raise ValueError('The external original and output must be separate files')
    original = args.source_svg.read_bytes()
    revised, audit = patch_bytes(original, operations)
    before, after = (f'revisions/{digest(raw)}.svg' for raw in (original, revised))
    record = dict(operation='patch-svg', original_svg=before, revised_svg=after, svg_edits=operations, **audit)
    spec = dict(case_id=case.get('case_id', 'local-f03'), output_contract=case.get('output_contract', {}),
                diagram_id='external', diagram_kind='external_svg', sources=materials['sources'],
                change_records=[record], evidence=[])
    source = attach_source(spec, args.source_svg, 'starter_svg')
    request = attach_source(spec, args.patch, 'edit_request')
    metadata = patch if isinstance(patch, dict) else {}
    cited = {source}
    cited.update(row.get('source_id') for row in metadata.get('evidence', [])
                 if row.get('locator') and row.get('status', 'observed_fact') in EVIDENCE_STATES[:2])
    checked = cited.copy()
    for entry in metadata.get('reviewed_sources', []):
        if isinstance(entry, str):
            checked.add(entry)
    spec['uncertainty'] = remaining_issues(materials, checked, cited)
    spec['uncertainty'].extend(case.get('uncertainty', []))
    spec['uncertainty'].extend(metadata.get('uncertainty', []))
    for index, op in enumerate(operations):
        target = op.get('target') or op.get('id') or op.get('element_id')
        for role, ident, locator in [('original', source, '#' + target), ('request', request, f'/svg_edits/{index}')]:
            spec['evidence'].append(dict(element_id=target, evidence_id=f'{role}-{index}', source_id=ident,
                                         locator=locator, status='observed_fact'))
    spec['evidence'].extend(metadata.get('evidence', []))
    reviewed = metadata.get('result_fields', {}).copy()
    if args.fields:
        reviewed.update(read_json(args.fields))
        attach_source(spec, args.fields, 'reviewed_fields')
    return produce(spec, out, args.dpi, reviewed, {'external': revised}, {before: original, after: revised})


def edit(args):
    base = args.base.resolve()
    if args.source_svg and not (base if base.is_file() else base / 'spec.json').is_file():
        return external_edit(args)
    old = read_json(base / 'spec.json') if base.is_dir() else read_json(base)
    if args.source_svg and old.get('diagram_kind') == 'external_svg':
        return external_edit(args)
    out = safe_output(args.out)
    case, materials = load_inputs(args)
    if case and case.get('case_id') is not None and case['case_id'] != old['case_id']:
        raise ValueError('Edit case ID differs from the base diagram')
    if case and case.get('output_contract', old.get('output_contract', {})) != old.get('output_contract', {}):
        raise ValueError('Edit contract differs from the base diagram')
    spec = deepcopy(old)
    revision = read_json(args.patch)
    errors = data_errors(revision)
    if errors:
        raise ValueError(', '.join(errors[:8]))
    model_list = diagrams_for(spec)
    selector = args.diagram or (revision.get('diagram_id') if isinstance(revision, dict) else None)
    index = next((i for i, item in enumerate(model_list) if item.get('diagram_id') == selector), None) if selector else 0
    if index is None:
        raise ValueError(f'Unknown diagram {selector!r}')
    model = model_list[index]
    if 'width' not in model or 'height' not in model:
        raise ValueError('Edit requires a saved laid-out spec.json from run/render and its SVG')
    prior_dir = base if base.is_dir() else base.parent
    files = names_for(model, index)
    source_path = args.source_svg or prior_dir / files['svg']
    if args.source_svg and source_path.resolve() == (out / files['svg']).resolve():
        raise ValueError('The explicit source SVG and revised output must be separate files')
    original = source_path.read_bytes()
    prior = render_svg(model).encode('utf-8')
    updated, touched, operations = apply_patch(model, revision)
    diagnosed = model_errors(updated)
    if diagnosed:
        raise ValueError(', '.join(diagnosed))
    updated = layout(updated)
    candidate = render_svg(updated).encode('utf-8')
    spliced, audit = preserve_svg(original, prior, candidate, touched)
    model_list[index] = updated
    spec = set_diagrams(spec, model_list)
    evidence_source = attach_source(spec, args.patch, 'edit_request')
    sources = spec.setdefault('sources', [])
    for entry in materials.get('sources', []):
        if entry not in sources:
            sources.append(entry)
    evidence = spec.setdefault('evidence', [])
    for number, operation in enumerate(operations, 1):
        if operation['after'] is None:
            continue
        supplied = operation.get('evidence')
        if isinstance(supplied, dict) and supplied.get('source_id') and supplied.get('locator'):
            record = {**supplied, 'element_id': operation['element_id']}
            record.setdefault('status', 'observed_fact')
        else:
            record = {'element_id': operation['element_id'], 'source_id': evidence_source,
                      'locator': f'/operations/{number-1}', 'status': 'observed_fact',
                      'scope': 'requested revision'}
        record.setdefault('evidence_id', f'{evidence_source}-{number}')
        evidence.append(record)
    history = spec.setdefault('change_records', [])
    retained = {}
    for item in history:
        if isinstance(item, dict) and item.get('operation') == 'source_preserving_edit':
            for key in ('original_svg', 'revised_svg'):
                if item.get(key):
                    retained[item[key]] = artifact_path(prior_dir, item[key]).read_bytes()
    before = f'revisions/{digest(original)}.svg'
    after = f'revisions/{digest(spliced)}.svg'
    history.append({'operation': 'source_preserving_edit', 'diagram_id': model['diagram_id'],
                    'original_svg': before, 'revised_svg': after, 'original_svg_sha256': digest(original),
                    'revised_svg_sha256': digest(spliced), 'original_source': str(source_path.resolve()),
                    'operations': operations,
                    'removed_nodes': sorted({n['id'] for n in model['nodes']} - {n['id'] for n in updated['nodes']}),
                    'original_coordinates': {node['id']: [node[key] for key in ('x', 'y', 'width', 'height')] for node in model['nodes']},
                    **audit})
    reviewed = deepcopy(spec.get('result_fields', {}))
    if args.fields:
        reviewed.update(read_json(args.fields))
        attach_source(spec, args.fields, 'reviewed_fields')
    overrides = {item['diagram_id']: (prior_dir / names_for(item, i)['svg']).read_bytes()
                 for i, item in enumerate(model_list) if i != index and (prior_dir / names_for(item, i)['svg']).is_file()}
    overrides[model['diagram_id']] = spliced
    return produce(spec, out, args.dpi, reviewed, overrides, {before: original, after: spliced}, retained)


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('run', 'render', 'edit', 'verify', 'inspect', 'locate', 'patch-svg'):
        command = commands.add_parser(name)
        command.add_argument('--case', type=Path, help='Case JSON; default /input/case.json or ./case.json')
        if name == 'verify':
            command.add_argument('--out', '--output', '--output-dir', type=Path, default=OUT)
            continue
        command.add_argument('--task', type=Path, help='Task Markdown; default task.md beside the case')
        if name == 'locate':
            command.add_argument('--query', required=True)
            continue
        if name == 'inspect':
            continue
        command.add_argument('--out', '--output', '--output-dir', type=Path, default=OUT)
        command.add_argument('--dpi', type=int, help='Override the diagram DPI, otherwise use its requested DPI or 120')
        command.add_argument('--fields', type=Path, help='Reviewed extra result fields required by the case')
        if name in ('edit', 'patch-svg'):
            command.add_argument('--base', '--spec', type=Path, default=OUT, help='Prior output folder or saved spec.json')
            command.add_argument('--patch', '--edits', type=Path, required=True)
            command.add_argument('--source-svg', '--source', type=Path, required=name == 'patch-svg', help='Original editable SVG')
            command.add_argument('--diagram', help='Diagram ID for a multi-diagram result')
        else:
            command.add_argument('--spec', type=Path, help='Reviewed structured diagram specification')
    return parser.parse_args()


def main():
    args = parse_args()
    try:
        if args.command == 'verify':
            case = read_json(args.case) if args.case else None
            errors = verify(args.out, case)
            print('\n'.join(errors) if errors else 'VERIFY PASS')
            return int(bool(errors))
        if args.command == 'locate':
            import json
            _, materials = load_inputs(args)
            query = args.query.strip().casefold()
            if not query:
                raise ValueError('locate requires a nonempty query')
            matches = []
            for doc in materials['documents']:
                for page, body in enumerate(doc.get('pages', [doc.get('text', '')]), 1):
                    for number, line in enumerate(body.splitlines(), 1):
                        at = line.casefold().find(query)
                        if at >= 0:
                            matches.append({'source_id': doc['source']['source_id'], 'page': page,
                                            'line_start': number, 'line_end': number,
                                            'snippet': line[max(0, at-150):at+len(query)+150]})
            print(json.dumps({'matches': matches, 'uncertainty': materials['uncertainty']}, ensure_ascii=False, indent=2))
            return 0
        if args.command == 'inspect':
            case, materials = load_inputs(args)
            import json
            print(json.dumps({'case_id': case.get('case_id'), 'output_contract': case.get('output_contract', {}),
                              'sources': materials['sources'], 'uncertainty': materials['uncertainty']}, ensure_ascii=False, indent=2))
            return 0
        if args.dpi is not None and not 36 <= args.dpi <= 600:
            raise ValueError('--dpi must be between 36 and 600')
        if args.command == 'patch-svg':
            return external_edit(args)
        return edit(args) if args.command == 'edit' else render(args)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, ExpatError) as exc:
        print(f'F03: {exc}', file=sys.stderr)
        if args.command in ('run', 'render'):
            try:
                out = safe_output(args.out)
                if not (out / 'result.json').exists() and not args.spec == out / 'result.json':
                    case = {}
                    candidate = args.case or Path('/input/case.json')
                    if candidate.is_file():
                        case = read_json(candidate)
                    fallback = {'case_id': case.get('case_id') or 'local-f03', 'status': 'failed',
                                'output_contract': case.get('output_contract', {}), 'sources': [], 'change_records': [],
                                'uncertainty': [issue('runtime_failed', str(exc))]}
                    if data_errors(fallback):
                        fallback['uncertainty'] = [issue('runtime_failed', 'The input contains invalid text or a reserved identifier field.')]
                        fallback['output_contract'] = {}
                    write_json(out / 'result.json', fallback)
            except (OSError, ValueError, TypeError, AttributeError):
                pass
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
