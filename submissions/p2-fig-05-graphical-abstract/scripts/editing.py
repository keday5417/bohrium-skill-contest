"""Apply panel-scoped edits while retaining the original SVG byte ranges."""

from copy import deepcopy
import re
from drawing import PRESETS
from xml.parsers import expat

from contracts import artifact_path, write_bytes
from model import (PANEL_IDS, add_bindings, bound_text, chart_model, clean, configured_panel,
                   fingerprint_bytes, numeric_tokens, remove_issues, uncertainty)

PANEL_CLOSE = re.compile(rb'</(?:[^:<>\s]+:)?g\s*>')


def panel_spans(raw):
    if re.search(rb'<!\s*(?:DOCTYPE|ENTITY)\b', raw, re.I):
        raise ValueError('SVG declarations are unsupported in a source-preserving edit')
    parser = expat.ParserCreate(namespace_separator=' ')
    queue, spans = [], {}

    def start(tag, attrs):
        panel = attrs.get('data-panel-id') if len(queue) == 1 and tag.rsplit(' ', 1)[-1] == 'g' else None
        queue.append((panel, parser.CurrentByteIndex))

    def end(tag):
        panel, start_offset = queue.pop()
        if panel:
            offset = parser.CurrentByteIndex
            close = PANEL_CLOSE.match(raw, offset)
            if not close or panel in spans:
                raise ValueError(f'Unsupported or repeated SVG panel group: {panel}')
            spans[panel] = (start_offset, close.end())

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.Parse(raw, True)
    if tuple(spans) != PANEL_IDS:
        raise ValueError('SVG must have the four top-level panel groups in reading order')
    return spans


def panel_data(raw):
    return {panel: raw[start:end] for panel, (start, end) in panel_spans(raw).items()}


def sha(raw):
    return fingerprint_bytes(raw)['sha256']


def substitute(original, candidate, touched):
    spans = panel_spans(original)
    new_groups = panel_data(candidate)
    output = original
    for panel in reversed(PANEL_IDS):
        if panel in touched:
            start, end = spans[panel]
            output = output[:start] + new_groups[panel] + output[end:]
    return output


def fine_edit(op, panel, index, model, store):
    operation = op['op']
    is_edge = operation.endswith('_edge')
    group, key = ('edges', 'edge_id') if is_edge else ('items', 'item_id')
    if is_edge and index != 1:
        raise ValueError('Only p2 has method edges')
    entries = deepcopy(panel[group])
    if operation.startswith('add_'):
        entry = dict(op.get('edge' if is_edge else 'item', op))
        entry.setdefault(key, f"{panel['panel_id']}-{group}-new-{len(model['evidence'])+1}-{len(entries)}")
        normalized = configured_panel(index, {group: [entry]}, panel, model, store)[group]
        if not is_edge:
            entries = [item for item in entries if item['evidence_ids']]
            remove_issues(model, panel['panel_id'], {'panel_content_missing'})
        entries.extend(normalized)
    else:
        pos = next((i for i, item in enumerate(entries) if item[key] == op[key]), None)
        if pos is None:
            raise ValueError(f'Unknown {key}: {op[key]}')
        old = entries.pop(pos)
        if operation == 'reverse_edge':
            entry = {key: old[key], 'source': old['target'], 'target': old['source'],
                     'label': op.get('label', old['label']), 'evidence': op['evidence']}
            entries.insert(pos, configured_panel(index, {group: [entry]}, panel, model, store)[group][0])
    if not entries and not is_edge and not (panel.get('entities') or panel.get('chart')):
        raise ValueError('Cannot remove the last panel item without replacement content')
    return {**panel, group: entries}


def apply_patch(model, patch, patch_dir, store):
    operations = patch.get('operations')
    if not isinstance(operations, list) or not operations:
        raise ValueError('Patch requires at least one operation')
    revised = deepcopy(model)
    changes = []
    store.add_declared(patch.get('sources'), patch_dir)
    for op in operations:
        if op['op'] == 'set_preset':
            if op.get('panel_id') not in (None, 'all') or op['preset'] not in PRESETS:
                raise ValueError('set_preset selects the entire page and requires a known preset')
            changes.append({'operation': 'set_preset', 'panel_id': 'all',
                            'before': revised['preset'], 'after': op['preset']})
            revised['preset'] = op['preset']
            continue
        pid = op.get('panel_id')
        if pid not in PANEL_IDS:
            raise ValueError(f'Unknown edit panel {pid!r}')
        index = PANEL_IDS.index(pid)
        previous = revised['panels'][index]
        operation = op.get('op')
        store.add_declared(op.get('sources'), patch_dir)
        if operation == 'set_chart':
            if pid != 'p3':
                raise ValueError('Quantitative charts belong to p3')
            updated = deepcopy(previous)
            remove_issues(revised, pid, {'quantitative_evidence_missing', 'panel_content_missing',
                                        'condition_unreported'})
            updated['chart'] = chart_model(op['chart'], revised, store, require=True)
            updated['items'] = [item for item in updated['items'] if item['evidence_ids']]
            before, after = previous.get('chart'), updated['chart']
        elif operation in ('add_item', 'remove_item', 'add_edge', 'remove_edge', 'reverse_edge'):
            updated = fine_edit(op, previous, index, revised, store)
            before, after = previous, updated
        elif operation == 'set_caption':
            updated = configured_panel(index, {'caption': op['caption']}, previous, revised, store)
            before, after = previous['caption'], updated['caption']
        elif operation == 'set_title':
            title = clean(op.get('title'), 'panel title')
            ids = add_bindings(revised['evidence'], store, op.get('evidence', []))
            if numeric_tokens(title) - numeric_tokens(bound_text(revised['evidence'], ids)):
                raise ValueError(f'Unbound number in {pid} title')
            updated = {**previous, 'title': title, 'title_evidence_ids': ids}
            before, after = previous['title'], title
        elif operation == 'set_theme':
            updated = {**previous, 'theme': op['theme']}
            before, after = previous['theme'], op['theme']
        elif operation in ('set_label', 'set_panel'):
            changeset = op['panel'] if operation == 'set_panel' else {
                'items': [{key: op[key] for key in ('text', 'evidence', 'status', 'reason') if key in op}]}
            if 'chart' in changeset:
                raise ValueError('Use set_chart to revise quantitative evidence')
            if changeset.get('items'):
                remove_issues(revised, pid, {'panel_content_missing'})
            if changeset.get('entities'):
                remove_issues(revised, pid, {'entity_ambiguity'})
            updated = configured_panel(index, changeset, previous, revised, store)
            before, after = previous, updated
        else:
            raise ValueError(f'Unsupported edit operation {operation!r}')
        revised['panels'][index] = updated
        changes.append({'operation': operation, 'panel_id': pid, 'before': before, 'after': after})
    before, after = (item['panels'][2].get('chart') for item in (model, revised))
    p4_updated = any(item['panel_id'] == 'p4' and item['operation'] in {'set_label', 'set_panel'}
                     and item['before']['items'] != item['after']['items'] for item in changes)
    if before != after or p4_updated:
        remove_issues(revised, 'p4', {'takeaway_review'})
        if not p4_updated:
            revised['uncertainty'].append(uncertainty('takeaway_review',
                'Recheck the preserved takeaway against the revised observations.', panel_id='p4'))
    revised['uncertainty'].extend(store.issues)
    return revised, changes


def record_revision(out, original, revised, touched, operations):
    snapshots = {}
    for key, raw in (('before', original), ('after', revised)):
        digest = sha(raw)
        name = f'revisions/{digest}.svg'
        write_bytes(artifact_path(out, name), raw)
        snapshots[key] = {'path': name, 'sha256': digest}
    before, after = panel_data(original), panel_data(revised)
    panels = [{'panel_id': panel, 'selected': panel in touched,
               'changed': before[panel] != after[panel],
               'before_sha256': sha(before[panel]), 'after_sha256': sha(after[panel])}
              for panel in PANEL_IDS]
    return {'operation': 'panel_edit', 'snapshots': snapshots, 'panels': panels, 'operations': operations}


def validate_records(out, records, svg_raw):
    errors, last = [], None
    for record_index, entry in enumerate(records, 1):
        if entry.get('operation') != 'panel_edit':
            continue
        try:
            raw = {name: artifact_path(out, entry['snapshots'][name]['path']).read_bytes()
                   for name in ('before', 'after')}
            for name, value in raw.items():
                if sha(value) != entry['snapshots'][name]['sha256']:
                    raise ValueError(f'{name} whole-file hash differs')
            if last is not None and raw['before'] != last:
                raise ValueError('Edit history is discontinuous')
            if [item['panel_id'] for item in entry['panels']] != list(PANEL_IDS):
                raise ValueError('Panel snapshot inventory differs')
            before, after = panel_data(raw['before']), panel_data(raw['after'])
            selected = {op['panel_id'] for op in entry['operations']}
            global_edit = 'all' in selected
            if global_edit:
                if not any(op['operation'] == 'set_preset' and op['panel_id'] == 'all' for op in entry['operations']):
                    raise ValueError('Only set_preset may select the entire page')
                selected = set(PANEL_IDS)
            for row in entry['panels']:
                panel = row['panel_id']
                changed = before[panel] != after[panel]
                if (row['selected'] != (panel in selected) or row['changed'] != changed
                        or row['before_sha256'] != sha(before[panel]) or row['after_sha256'] != sha(after[panel])
                        or changed and panel not in selected):
                    raise ValueError(f'Panel {panel} change record differs')
            if not global_edit and substitute(raw['before'], raw['after'], selected) != raw['after']:
                raise ValueError('SVG bytes outside selected groups changed')
            last = raw['after']
        except (ValueError, OSError, KeyError, TypeError, expat.ExpatError) as exc:
            errors.append(f'EDIT: revision {record_index}: {exc}')
    if last is not None and last != svg_raw:
        errors.append('EDIT: current SVG differs from the final recorded revision')
    return errors
