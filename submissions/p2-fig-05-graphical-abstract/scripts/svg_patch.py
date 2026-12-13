"""UTF-8 SVG surgery with byte-exact replay and no XML reserialization."""

import re
from xml.parsers import expat
from xml.sax.saxutils import escape

from contracts import artifact_path, as_schema, write_bytes
from editing import sha
from exporter import safe_svg
from workflow import OUTPUTS, ALIASES, export_issues

ATTR = re.compile(rb"""([^\s=<>/]+)\s*=\s*(["'])(.*?)\2""", re.S)
OPEN = re.compile(rb"""(?:[^"'>]|"[^"]*"|'[^']*')*>""")
FILES = {k: OUTPUTS[k] for k in ('editable_svg', 'pdf', 'png', 'render_report')}


def spans(raw):
    safe_svg(raw)
    parser = expat.ParserCreate('UTF-8', namespace_separator=' ')
    stack, result = [], {}

    def begin(tag, attrs):
        start = parser.CurrentByteIndex
        stop = OPEN.match(raw, start).end()
        stack.append((attrs.get('id'), start, stop, tag.rsplit(' ', 1)[-1]))

    def end(tag):
        key, start, stop, name = stack.pop()
        if key is None:
            return
        if not key or key in result:
            raise ValueError(f'Missing or duplicate SVG id {key!r}')
        close = parser.CurrentByteIndex
        finish = stop if raw[stop-2:stop] == b'/>' else raw.index(b'>', close) + 1
        result[key] = (start, stop, close, finish, name)

    parser.StartElementHandler, parser.EndElementHandler = begin, end
    parser.Parse(raw, True)
    return result


def replace_attr(tag, name, value):
    if not re.fullmatch(r'[A-Za-z_][\w.-]*', name) or name in ('id', 'xmlns'):
        raise ValueError(f'Invalid or reserved SVG attribute {name}')
    encoded = escape(str(value), {'"': '&quot;', "'": '&apos;'}).encode()
    attrs = {match[1].decode(): match for match in ATTR.finditer(tag)}
    if name != 'style' and 'style' in attrs:
        style = attrs['style']
        matches = list(re.finditer(rb'(?:^|;)\s*' + re.escape(name.encode()) +
                                   rb'\s*:\s*([^;]*)', style[3]))
        if matches:
            left, right = matches[-1].span(1)
            return tag[:style.start(3)+left] + encoded + tag[style.start(3)+right:]
    if name in attrs:
        match = attrs[name]
        return tag[:match.start(3)] + encoded + tag[match.end(3):]
    at = -2 if tag.endswith(b'/>') else -1
    return tag[:at] + b' ' + name.encode() + b'="' + encoded + b'"' + tag[at:]


def apply(raw, edits):
    if not isinstance(edits, list) or not edits:
        raise ValueError('Expected nonempty svg_edits array')
    for edit in edits:
        key = edit.get('id', edit.get('element_id'))
        start, stop, close, finish, tag = spans(raw)[key]
        op = edit['op']
        if op == 'remove_element':
            raw = raw[:start] + raw[finish:]
        elif op == 'replace_text':
            if tag not in ('text', 'tspan', 'title', 'desc') or close == finish or b'<' in raw[stop:close]:
                raise ValueError('Target a single text leaf to preserve nested elements')
            value = edit.get('text', edit.get('value'))
            raw = raw[:stop] + escape(value).encode() + raw[close:]
        elif op in ('set_attr', 'recolor'):
            attr = edit.get('attr', edit.get('name', 'fill' if op == 'recolor' else None))
            if op == 'recolor' and attr not in ('fill', 'stroke'):
                raise ValueError('recolor uses fill or stroke')
            value = edit.get('value', edit.get('color'))
            if value is None:
                raise ValueError('Missing attribute value')
            raw = raw[:start] + replace_attr(raw[start:stop], attr, value) + raw[stop:]
        else:
            raise ValueError(f'Unknown SVG edit {op}')
    return raw


def revision(original, revised, edits, destination=None):
    snapshots, hashes = {}, {}
    for key, raw in (('before', original), ('after', revised)):
        digest = sha(raw)
        path = f'revisions/{digest}.svg'
        if destination:
            write_bytes(artifact_path(destination, path), raw)
        snapshots[key] = {'path': path, 'sha256': digest}
        hashes[key] = {k: sha(raw[v[0]:v[3]]) for k, v in spans(raw).items()}
    changed = sorted(k for k, v in hashes['before'].items() if hashes['after'].get(k) != v)
    return {'operation': 'patch-svg', 'operations': edits, 'snapshots': snapshots,
            'changed_ids': changed, 'preserved_ids': sorted(set(hashes['before']) - set(changed)),
            'element_sha256': hashes}


def receipt(case, store, record, report, patch):
    issues = export_issues(report)
    result = {'case_id': case['case_id'], 'status': 'success' if report['status'] == 'passed' else 'partial',
              'sources': list(store.entries.values()), 'change_records': [record], 'uncertainty': issues,
              'changed_ids': record['changed_ids'], 'preserved_ids': record['preserved_ids'],
              **FILES, 'artifacts': dict(FILES)}
    schema = as_schema(case.get('output_contract', {}))
    for field in set(schema['properties']) | set(schema['required']):
        canonical = ALIASES.get(field, field)
        prop = schema['properties'].get(field)
        if canonical == 'render_report' and isinstance(prop, dict) and prop.get('type') == 'object':
            result[field] = report
        elif canonical in FILES:
            result[field] = FILES[canonical]
        elif field == 'editable_sources':
            result[field] = [FILES['editable_svg']]
        elif field == 'exports':
            result[field] = [FILES['pdf'], FILES['png']]
        elif field in patch.get('result_fields', {}):
            result.setdefault(field, patch['result_fields'][field])
    if schema.get('additionalProperties') is False:
        result = {k: v for k, v in result.items() if k in schema['properties']}
    return result
