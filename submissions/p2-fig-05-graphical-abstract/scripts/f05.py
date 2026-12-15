#!/usr/bin/env python3
"""F05 local and Harbor entry points."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET
import svg_patch
from xml.parsers import expat

from contracts import artifact_path, data_errors, read_json, write_bytes, write_json
from drawing import render
from editing import apply_patch, record_revision, substitute
from exporter import export_artifacts
from model import PAGE_BREAK, PANEL_IDS, Sources, build, collect, fingerprint_bytes, folded, uncertainty
from workflow import (OUTPUTS, caption_bytes, contract_result, declared_artifacts, normalize_spec, point_map,
                      write_result)


def read_object(path):
    value = read_json(path)
    if not isinstance(value, dict):
        raise ValueError(f'{path} must contain a JSON object')
    problems = data_errors(value)
    if problems:
        raise ValueError(problems[0])
    return value


def input_path(given, name, beside=None):
    if given:
        return Path(given).resolve()
    if beside is not None and (beside / name).is_file():
        return beside / name
    relative = Path(name).resolve()
    return relative if relative.is_file() else Path('/input') / name


@contextmanager
def transaction(out):
    """Stage a full revision and publish its result receipt last."""
    out.mkdir(parents=True, exist_ok=True)
    lock = out / '.f05.lock'
    try:
        lock.mkdir()
    except FileExistsError as exc:
        raise ValueError(f'Another F05 write is active under {out}; lock location {lock}') from exc
    try:
        with tempfile.TemporaryDirectory(prefix='.f05-stage-', dir=out.parent) as temp:
            stage = Path(temp)
            yield stage
            files = sorted((path for path in stage.rglob('*') if path.is_file()),
                           key=lambda path: (path.name == 'result.json' and path.parent == stage, str(path)))
            destinations = [(path, artifact_path(out, str(path.relative_to(stage)))) for path in files]
            for source, dest in destinations:
                dest.parent.mkdir(parents=True, exist_ok=True)
                os.replace(source, dest)
    finally:
        lock.rmdir()


def report_preview(stage, args):
    report = export_artifacts(stage / OUTPUTS['editable_svg'], stage / OUTPUTS['pdf'], stage / OUTPUTS['png'],
                              dpi=args.dpi, native=not args.no_external)
    write_json(stage / OUTPUTS['render_report'], report)
    return report


def gate(out, case_path=None):
    from verify import verify
    return verify(out, case_path)


def render_case(stage, case, model, source, args, *, history=None, original=None, operations=None, values=None):
    scene = render(model)
    svg = scene['svg']
    changes = list(history if history is not None else [{'operation': 'create', 'panel_ids': ['p1', 'p2', 'p3', 'p4']}])
    if original is not None:
        selected = {entry['panel_id'] for entry in operations}
        if 'all' in selected:
            selected = set(PANEL_IDS)
        else:
            svg = substitute(original, svg, selected)
        changes.append(record_revision(stage, original, svg, selected, operations))
    mapping = point_map(model, scene)
    write_bytes(stage / OUTPUTS['editable_svg'], svg)
    write_bytes(stage / OUTPUTS['editable_drawio'], scene['drawio'])
    write_json(stage / OUTPUTS['model'], model)
    write_json(stage / OUTPUTS['panel_point_map'], mapping)
    write_bytes(stage / OUTPUTS['caption'], caption_bytes(model, mapping))
    report = report_preview(stage, args)
    result = contract_result(case, model, mapping, source, report, changes, values)
    declared_artifacts(stage, case, result)
    write_result(stage, case, result)


def model_from_args(args, stage):
    case_path = input_path(args.case, 'case.json')
    task_path = input_path(args.task, 'task.md', case_path.parent)
    spec_path = Path(args.spec).resolve() if getattr(args, 'spec', None) else None
    spec = read_object(spec_path) if spec_path else {}
    case, sources = collect(case_path, task_path, spec, spec_path, stage)
    return case, sources, spec


def ranked_matches(sources, query, source_id):
    phrase = folded(query)[0].strip().casefold()
    terms = set(phrase.split())
    if not terms:
        raise ValueError('locate needs a nonempty query')
    ranked = []
    for sid, entry in sources.entries.items():
        if source_id and sid != source_id:
            continue
        if not source_id and entry['role'] == 'pdf_text':
            continue
        try:
            text = sources.text(sid)
        except ValueError:
            continue
        lines = text.splitlines(keepends=True)
        try:
            hit = sources.locate({'source_id': sid, 'quote': query})
            score = (len(terms), 2, 0)
        except ValueError:
            # Retrieval only. Bind the original passage, never the search terms.
            best = None
            for index, raw in enumerate(lines):
                if PAGE_BREAK in raw or not raw.strip():
                    continue
                for size in (1, 2):
                    if size == 2 and (index+1 == len(lines) or PAGE_BREAK in lines[index+1]):
                        continue
                    excerpt = ''.join(lines[index:index+size]).strip()
                    normalized = folded(excerpt)[0].casefold()
                    count = sum(term in normalized for term in terms)
                    score = (count, int(phrase in normalized), -size, -len(normalized))
                    if count and (best is None or score > best[0]):
                        best = score, index+1, excerpt
            if not best:
                continue
            score, line, excerpt = best
            hit = sources.locate({'source_id': sid, 'line': line, 'quote': excerpt})
        locator = {'line': hit['line'], 'end_line': hit['line'] + len(hit['quote'].splitlines()) - 1}
        if 'page' in hit:
            locator['page'] = hit['page']
        hit.setdefault('page', None)
        hit.update(locator=locator, excerpt=hit['quote'], snippet=lines[hit['line']-1].rstrip(),
                   matched_terms=score[0])
        ranked.append((score, hit))
    return [hit for _, hit in sorted(ranked, key=lambda pair: pair[0], reverse=True)]


def fresh_command(args, stage):
    case, sources, spec = model_from_args(args, stage)
    if args.command in ('inspect', 'locate'):
        folder = Path(sources.entries['case']['file']).parent
        candidates = [str(p) for p in sorted(folder.rglob('*')) if p.is_file() and p.suffix.lower() == '.svg'
                      and stage not in p.parents and Path(args.out).resolve() not in p.parents]
        sources.add_declared(candidates, folder, discovery=True)
    if args.command == 'locate':
        return {'matches': ranked_matches(sources, args.query, args.source_id),
                'uncertainty': sources.issues}
    if args.command == 'inspect':
        findings = {'case_id': case['case_id'], 'output_contract': case.get('output_contract', {}),
                    'task_text': sources.text('task') if 'task' in sources.entries else None,
                    'sources': list(sources.entries.values()), 'uncertainty': sources.issues}
        write_json(stage / 'inspection.json', findings)
        return findings
    model = build(case, normalize_spec(spec), sources)
    if args.command in ('extract', 'plan'):
        name = 'extraction.json' if args.command == 'extract' else 'plan.json'
        findings = model
        if args.command == 'plan':
            scene = render(model)
            findings = point_map(model, scene)
            write_json(stage / OUTPUTS['panel_point_map'], findings)
        write_json(stage / name, findings)
        return findings
    render_case(stage, case, model, sources, args, values=spec.get('result_fields'))


def load_base(base, stage):
    old = read_object(base / 'result.json')
    model = read_object(base / OUTPUTS['model'])
    source = Sources.from_output(base, old['sources'], stage)
    case = json.loads(source.text('case'))
    for record in old['change_records']:
        for snapshot in record.get('snapshots', {}).values():
            raw = artifact_path(base, snapshot['path']).read_bytes()
            write_bytes(artifact_path(stage, snapshot['path']), raw)
    return old, model, source, case


def svg_command(args, stage):
    if not args.starter:
        raise ValueError('Specify --base for model editing or --starter for standalone SVG')
    starter = Path(args.starter).resolve()
    patch = read_object(args.patch)
    store = Sources(stage)
    case_path = input_path(args.case, 'case.json', starter.parent)
    case = {'case_id': patch.get('case_id', starter.stem)}
    if args.case or case_path.is_file():
        case = read_object(case_path)
        store.add('case', case_path, 'case')
    task = input_path(args.task, 'task.md', case_path.parent)
    if task.is_file():
        store.add('task', task, 'task')
    store.add('starter', starter, 'starter_svg')
    store.add('patch', args.patch, 'patch')
    original = store.raw['starter']
    revised = svg_patch.apply(original, patch['svg_edits'])
    record = svg_patch.revision(original, revised, patch['svg_edits'], stage)
    write_bytes(stage / OUTPUTS['editable_svg'], revised)
    report = report_preview(stage, args)
    result = svg_patch.receipt(case, store, record, report, patch)
    declared_artifacts(stage, case, result)
    write_result(stage, case, result)


def edit_command(args, stage):
    base = Path(args.base).resolve()
    issues = gate(base, args.case)
    if issues:
        raise ValueError('Base verification failed: ' + '; '.join(issues[:5]))
    old, model, source, case = load_base(base, stage)
    patch_path = Path(args.patch).resolve()
    patch = read_object(patch_path)
    patch_id = 'patch-' + fingerprint_bytes(patch_path.read_bytes())['sha256'][:16]
    source.add(patch_id, patch_path, 'patch')
    revised_model, operations = apply_patch(model, patch, patch_path.parent, source)
    original = (base / OUTPUTS['editable_svg']).read_bytes()
    if args.starter:
        from verify import read_xml, xml_tree

        starter = Path(args.starter).resolve()
        incoming = starter.read_bytes()
        if xml_tree(read_xml(original, 'svg')) != xml_tree(read_xml(incoming, 'svg')):
            raise ValueError('Starter SVG does not match the verified base geometry and content')
        if incoming != original and any(record.get('operation') == 'panel_edit' for record in old['change_records']):
            raise ValueError('Starter byte formatting differs from the recorded revision history')
        original = incoming
        source.add('starter-' + fingerprint_bytes(original)['sha256'][:16], starter, 'starter')
    values = {**old, **patch.get('result_fields', {})}
    render_case(stage, case, revised_model, source, args, history=old['change_records'],
                original=original, operations=operations, values=values)


def export_command(args, stage, out):
    old, model, source, case = load_base(out, stage)
    for key in ('editable_svg', 'editable_drawio', 'model', 'panel_point_map', 'caption'):
        name = OUTPUTS[key]
        shutil.copyfile(out / name, stage / name)
    report = report_preview(stage, args)
    mapping = read_object(stage / OUTPUTS['panel_point_map'])
    result = contract_result(case, model, mapping, source, report, old['change_records'], old)
    declared_artifacts(stage, case, result)
    write_result(stage, case, result)


def parser():
    root = argparse.ArgumentParser(description=__doc__)
    commands = root.add_subparsers(dest='command', required=True)
    for name in ('inspect', 'locate', 'extract', 'plan', 'run', 'render', 'patch-svg', 'edit', 'export', 'verify'):
        cmd = commands.add_parser(name)
        cmd.add_argument('--out', default='/app/output', help='Artifact directory')
        if name in ('inspect', 'locate', 'extract', 'plan', 'run', 'render', 'patch-svg', 'edit', 'verify'):
            cmd.add_argument('--case', help='Path to case.json')
        if name in ('inspect', 'locate', 'extract', 'plan', 'run', 'render'):
            cmd.add_argument('--task', help='Path to task.md')
            cmd.add_argument('--spec', required=name == 'render', help='Source-bound Agent plan in JSON')
        if name in ('run', 'render', 'patch-svg', 'edit', 'export'):
            cmd.add_argument('--dpi', type=int, default=96)
            cmd.add_argument('--no-external', action='store_true', help='Skip optional preview cross-checks')
        if name == 'locate':
            cmd.add_argument('--query', required=True)
            cmd.add_argument('--source-id')
        if name == 'edit':
            cmd.add_argument('--base', help='Existing F05 output directory')
        if name in ('edit', 'patch-svg'):
            cmd.add_argument('--task')
            cmd.add_argument('--patch', required=True, help='Source-bound local edit operations in JSON')
            cmd.add_argument('--starter', help='Compatible starter SVG whose original group bytes are retained')
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    out = Path(args.out).resolve()
    if args.command == 'verify':
        errors = gate(out, args.case)
        if errors:
            print('\n'.join(errors), file=sys.stderr)
            return 1
        print('Verified source records, editable artwork, previews and runtime contract.')
        return 0
    try:
        with transaction(out) as stage:
            if args.command == 'patch-svg' or args.command == 'edit' and not args.base:
                svg_command(args, stage)
            elif args.command == 'edit':
                edit_command(args, stage)
            elif args.command == 'export':
                export_command(args, stage, out)
            else:
                findings = fresh_command(args, stage)
            if args.command in ('inspect', 'locate', 'extract', 'plan'):
                print(json.dumps(findings, ensure_ascii=False, indent=2))
                return 0
            errors = gate(stage)
            if errors:
                result = read_object(stage / 'result.json')
                result['status'] = 'failed' if any(not error.startswith('CONTRACT:') for error in errors) else 'partial'
                result['uncertainty'].extend(uncertainty('verification', error) for error in errors)
                write_json(stage / 'result.json', result)
                if args.command in ('edit', 'export') or (out / 'result.json').exists():
                    raise ValueError('\n'.join(errors))
                print('\n'.join(errors), file=sys.stderr)
                return 1
        result = read_object(out / 'result.json')
        print(f"{result['status']} · {out / 'result.json'}")
        return 0
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, ET.ParseError, expat.ExpatError) as exc:
        print(f'F05: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
