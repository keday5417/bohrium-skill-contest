"""Source discovery, exact locators, and the four-panel graphical abstract model."""

from __future__ import annotations

from copy import deepcopy
import csv
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import unicodedata

from contracts import artifact_path, data_errors, read_json, write_bytes

ROLES = ('problem', 'method', 'results', 'takeaway')
TITLES = ('Research problem', 'Method route', 'Core results', 'Takeaway')
ALIASES = (
    ('problem', 'research problem', 'research question', 'objective', '研究问题', '问题', '研究目的'),
    ('method', 'methods', 'method route', 'approach', 'workflow', '方法', '方法路线', '实验方法'),
    ('result', 'results', 'core results', 'key results', 'findings', '结果', '核心结果', '主要结果'),
    ('takeaway', 'conclusion', 'conclusions', 'implications', '结论', '结论与意义', '主要结论'),
)
PANEL_IDS = ('p1', 'p2', 'p3', 'p4')
MISSING = 'unverified_or_missing'
FACT = 'observed_fact'
INFERENCE = 'inference'
PLACEHOLDERS = (
    'Research question needs source confirmation.',
    'Method or entity details need source confirmation.',
    'Quantitative comparison not reported in available data.',
    'Conclusion requires source confirmation.',
)
TEXT_SUFFIXES = {'.md', '.txt', '.rst', '.json', '.csv', '.tsv', '.pdf', '.xml', '.svg', '.drawio'}
ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\Z')
AMBIGUOUS = re.compile(r'\b(?:ambiguous|unclear|unresolved|unknown|uncertain)\b|歧义|未确认|尚不明确|不明确|\?', re.I)
UNVERIFIED = re.compile(r'\b(?:unverified|not (?:reported|supplied|confirmed)|remains unknown)\b|未报告|未提供|未经验证', re.I)
NUMBERS = re.compile(r'(?<![\d.])[+−-]?(?:[0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?')
DECIMAL = re.compile(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z')


def clean(value, label='text'):
    if not isinstance(value, str) or not value.strip() or data_errors(value):
        raise ValueError(f'{label} must be nonempty valid Unicode text')
    return ' '.join(value.split())


def check_id(value, field):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError(f'{field} must be an ASCII identifier')
    return value


def uncertainty(code, detail, **other):
    return {'code': code, 'status': MISSING, 'classification': MISSING, 'detail': detail, **other}


def source_specs(value):
    if isinstance(value, str):
        return [{'path': value}]
    if isinstance(value, list):
        return [entry if isinstance(entry, dict) else {'path': entry} for entry in value]
    if isinstance(value, dict):
        if any(key in value for key in ('path', 'file', 'filename', 'relative_path')):
            return [value]
        return [dict(entry, source_id=key) if isinstance(entry, dict) else {'source_id': key, 'path': entry}
                for key, entry in value.items()]
    return []


PAGE_BREAK = '=== PDF PAGE BREAK ==='
# Join letters only. Never consume a sign, a numeric range or a blank line.
FOLD_PART = re.compile(r'(?P<join>(?<=[^\W\d_])(?:[-‐\u00ad][ \t]*(?:\r\n?|\n)[ \t]*|\u00ad)(?=[^\W\d_]))'
                       r'|\s+|\S[\u0300-\u036f]*')


def folded(text):
    """Map each normalized character back to the complete original cluster."""
    chars, spans = [], []
    for match in FOLD_PART.finditer(text):
        if match.lastgroup == 'join':
            continue
        raw = match.group()
        # Preserve superscripts, subscripts and fractions as distinct scientific notation.
        normalized = raw if raw[0].isnumeric() and not raw[0].isdecimal() else unicodedata.normalize('NFKC', raw)
        for char in normalized:
            if char.isspace():
                if chars and chars[-1] == ' ':
                    spans[-1] = (spans[-1][0], match.end())
                    continue
                char = ' '
            chars.append(char)
            spans.append(match.span())
    return ''.join(chars), spans


def find_quote(text, quote, limit):
    def complete_number(start, end):
        # A substring of a longer measurement is not an exact quotation.
        for boundary in (start, end):
            if 0 < boundary < len(text) and (text[boundary-1].isdigit() or text[boundary].isdigit()):
                context = unicodedata.normalize('NFKC', text[max(0, boundary-64):boundary+64])
                offset = len(unicodedata.normalize('NFKC', text[max(0, boundary-64):boundary]))
                if any(m.start() < offset < m.end() for m in NUMBERS.finditer(context)):
                    return False
        return True

    pos = text.find(quote)
    while 0 <= pos < limit:
        if complete_number(pos, pos + len(quote)):
            return pos, quote
        pos = text.find(quote, pos + 1)
    needle = folded(quote)[0].strip()
    haystack, spans = folded(text)
    at = haystack.find(needle)
    while at >= 0 and needle:
        start, end = spans[at][0], spans[at+len(needle)-1][1]
        if start >= limit:
            break
        if complete_number(start, end) and folded(text[start:end])[0] == needle:
            return start, text[start:end]
        at = haystack.find(needle, at+1)
    raise ValueError('source quote not found within declared location')


def aliases(obj, key, *names):
    for name in names:
        if name in obj:
            value = obj.pop(name)
            if key in obj and obj[key] != value:
                raise ValueError(f'Conflicting {key} and {name}')
            obj[key] = value


def binding_fields(binding):
    fields = dict(binding)
    aliases(fields, 'source_id', 'source')
    aliases(fields, 'quote', 'excerpt')
    locator = fields.pop('locator', {})
    if not isinstance(locator, dict) or set(locator) - {'line', 'end_line', 'page', 'pointer', 'row', 'columns'}:
        raise ValueError('Invalid evidence locator')
    for key, value in locator.items():
        if key in fields and fields[key] != value:
            raise ValueError(f'Conflicting locator {key}')
        fields[key] = value
    if 'pointer' in fields or 'row' in fields:
        if ('pointer' in fields and 'row' in fields or 'row' in fields and 'quote' in fields
                or any(fields.get(key) is not None for key in ('line', 'end_line', 'page'))):
            raise ValueError('Conflicting physical and structured locators')
    return fields


class Sources:
    def __init__(self, out):
        self.out = Path(out)
        self.entries = {}
        self.raw = {}
        self.issues = []

    def add(self, source_id, path, role='material', version=None, **metadata):
        check_id(source_id, 'source_id')
        path = Path(path).resolve()
        if not path.is_file():
            self.issues.append(uncertainty('source_missing', str(path), source_id=source_id))
            return
        raw = path.read_bytes()
        digest = fingerprint_bytes(raw)
        if source_id in self.entries:
            if self.entries[source_id]['sha256'] != digest['sha256']:
                raise ValueError(f'Source {source_id} already exists at a different version. Use a new source ID.')
            return
        suffix = path.suffix.lower()
        snapshot = f"sources/{source_id}-{digest['sha256'][:16]}{suffix if suffix in TEXT_SUFFIXES else '.bin'}"
        write_bytes(artifact_path(self.out, snapshot), raw)
        self.entries[source_id] = {
            'source_id': source_id, 'file': str(path), 'snapshot': snapshot, 'role': role,
            'format': suffix, 'version': version or digest['sha256'], 'classification': FACT, **digest, **metadata,
        }
        self.raw[source_id] = raw

    def add_declared(self, declaration, root, *, discovery=False):
        for index, entry in enumerate(source_specs(declaration), 1):
            name = next((entry.get(key) for key in ('path', 'file', 'filename', 'relative_path') if entry.get(key)), None)
            if not isinstance(name, str):
                if not discovery:
                    raise ValueError('Each source declaration needs a file path')
                continue
            path = Path(root) / name
            if discovery and (path.suffix.lower() not in TEXT_SUFFIXES or '\n' in name or len(name) > 300):
                continue
            if any(Path(item['file']) == path.resolve() for item in self.entries.values()) and not entry.get('source_id'):
                continue
            default = re.sub(r'[^A-Za-z0-9_.-]', '-', path.stem).strip('.-') or f'file-{index}'
            source_id = entry.get('source_id') or default[:60]
            if not entry.get('source_id'):
                while source_id in self.entries and Path(self.entries[source_id]['file']) != path.resolve():
                    source_id += '-file'
            role = 'table' if path.suffix.lower() in {'.csv', '.tsv'} else 'material'
            metadata = {key: entry[key] for key in ('publication_type', 'doi', 'citation') if key in entry}
            self.add(source_id, path, 'starter_svg' if path.suffix.lower() == '.svg' else role, entry.get('version'), **metadata)
            if source_id in self.entries and path.suffix.lower() == '.pdf':
                self.pdf_text(source_id, path)

    def pdf_text(self, source_id, path):
        text_id = source_id + '-text'
        if text_id in self.entries or len(text_id) > 80:
            return
        executable = shutil.which('pdftotext')
        try:
            if executable:
                command = subprocess.run([executable, '-layout', '-enc', 'UTF-8', str(path.resolve()), '-'],
                                         capture_output=True, timeout=12, check=True)
                decoded = command.stdout.decode('utf-8')
                method = 'pdftotext -layout'
            else:
                # Narrow fallback for our own single-page embedded ActualText format.
                from exporter import pdf_details
                labels = []
                details = pdf_details(path, labels)
                if not details['source_svg_sha256']:
                    raise ValueError('pdftotext unavailable for this PDF')
                decoded = '\n'.join(labels)
                method = 'stdlib F05 ActualText'
            if not decoded.strip():
                raise ValueError('PDF yielded no selectable text')
            # Form feeds carry page boundaries. Locators retain these within the extracted view.
            decoded = decoded.replace('\f', '\n=== PDF PAGE BREAK ===\n')
            if data_errors(decoded):
                raise ValueError('PDF text contains unsupported display characters')
            dest = self.out / 'sources' / (text_id + '-extracted.txt')
            write_bytes(dest, decoded.encode('utf-8'))
            self.add(text_id, dest, 'pdf_text', parent_source_id=source_id, extraction=method)
            dest.unlink()
            self.entries[text_id]['file'] = str(path)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            self.issues.append(uncertainty('pdf_text_unavailable', str(exc), source_id=source_id))

    def text_id(self, sid):
        if self.entries[sid]['format'] != '.pdf':
            return sid
        view = sid + '-text'
        if self.entries.get(view, {}).get('parent_source_id') != sid:
            raise ValueError(f'{sid}: PDF text unavailable, inspect original pages')
        return view

    def text(self, source_id):
        return self.raw[self.text_id(source_id)].decode('utf-8-sig')

    def table(self, source_id):
        ext = self.entries[source_id]['format']
        if ext == '.json':
            content = json.loads(self.text(source_id), parse_int=str, parse_float=str)
            if isinstance(content, dict):
                content = next((content[key] for key in ('rows', 'records', 'data') if key in content), None)
            if not isinstance(content, list) or not all(isinstance(row, dict) for row in content):
                raise ValueError('JSON table requires a row array')
            if any(not isinstance(value, (str, type(None))) for row in content for value in row.values()):
                raise ValueError('JSON table cells must be scalar strings or decimal lexemes')
            return content
        if ext not in ('.csv', '.tsv'):
            raise ValueError('Chart source needs CSV, TSV or a JSON row array')
        reader = csv.reader(io.StringIO(self.text(source_id), newline=''),
                            delimiter='\t' if ext == '.tsv' else ',', strict=True)
        header = next(reader, [])
        if not header or any(not key.strip() for key in header) or len(header) != len(set(header)):
            raise ValueError('Table column names must be nonempty and unique')
        rows = []
        for cells in reader:
            if not cells:
                continue
            if len(cells) != len(header):
                raise ValueError(f'Table record ending on line {reader.line_num} has the wrong field count')
            rows.append(dict(zip(header, cells)))
        return rows

    def locate(self, binding):
        binding = binding_fields(binding)
        sid = binding['source_id']
        if sid not in self.raw:
            raise ValueError(f'Unknown source {sid!r}')
        if 'row' in binding:
            row = binding['row']
            columns = binding['columns']
            rows = self.table(sid)
            if type(row) is not int or not 1 <= row <= len(rows) or not columns:
                raise ValueError(f'{sid}: invalid data row locator')
            cells = {name: rows[row - 1][name] for name in columns}
            if binding.get('cells', cells) != cells:
                raise ValueError(f'{sid}: supplied cells disagree with record {row}')
            return {'source_id': sid, 'row': row, 'columns': list(columns), 'cells': cells}
        if 'pointer' in binding:
            pointer = binding['pointer']
            if not isinstance(pointer, str) or pointer and not pointer.startswith('/'):
                raise ValueError(f'{sid}: JSON pointer must be empty or start with /')
            content = json.loads(self.text(sid), parse_int=str, parse_float=str)
            for token in pointer.split('/')[1:]:
                key = token.replace('~1', '/').replace('~0', '~')
                if isinstance(content, list):
                    if not re.fullmatch(r'0|[1-9][0-9]*', key):
                        raise ValueError(f'{sid}: JSON array index is invalid')
                    content = content[int(key)]
                else:
                    content = content[key]
            if not isinstance(content, str):
                raise ValueError(f'{sid}: evidence JSON pointer must resolve to text or a numeric scalar')
            quoted = binding.get('quote', content)
            if not isinstance(quoted, str) or not quoted.strip():
                raise ValueError(f'{sid}: exact quote missing at {pointer}')
            _, quoted = find_quote(content, quoted, len(content))
            return {'source_id': sid, 'pointer': pointer, 'quote': quoted}
        quote = binding.get('quote')
        if not isinstance(quote, str) or not quote.strip():
            raise ValueError(f'{sid}: evidence requires an exact quote')
        view = self.text_id(sid)
        text = self.text(view)
        pdf = self.entries[view]['role'] == 'pdf_text'
        page = binding.get('page')
        line = binding.get('line')
        last = binding.get('end_line')
        lines = text.splitlines(keepends=True)
        if page is not None and (not pdf or type(page) is not int or page < 1):
            raise ValueError(f'{sid}: invalid page')
        if line is not None and (type(line) is not int or not 1 <= line <= len(lines)):
            raise ValueError(f'{sid}: line locator invalid')
        if last is not None and (type(last) is not int or not line or not line <= last <= len(lines)):
            raise ValueError(f'{sid}: invalid end_line')
        start = sum(map(len, lines[:line-1])) if line else 0
        stop = sum(map(len, lines[:last])) if last else len(text)
        # Slice first so an earlier occurrence cannot mask the requested page.
        if pdf and page is not None:
            pages = text.split(PAGE_BREAK)
            if page > len(pages):
                raise ValueError(f'{sid}: invalid page')
            left = sum(len(part) + len(PAGE_BREAK) for part in pages[:page-1])
            right = left + len(pages[page-1])
            if line and not left <= start < right:
                raise ValueError(f'{sid}: line outside declared page')
            start, stop = max(start, left), min(stop, right)
        limit = len(lines[line-1]) if line else stop-start
        pos, quote = find_quote(text[start:stop], quote, limit)
        prefix = text[:start+pos]
        located = {'source_id': sid, 'line': len((prefix + 'x').splitlines()), 'quote': quote}
        if pdf:
            if PAGE_BREAK in quote:
                raise ValueError(f'{sid}: cross-page quote')
            located.update(page=1 + prefix.count(PAGE_BREAK), text_source_id=view,
                           parent_source_id=self.entries[view]['parent_source_id'])
        return located

    @classmethod
    def from_output(cls, out, entries, destination=None):
        store = cls(destination or out)
        for entry in entries:
            sid = check_id(entry['source_id'], 'source_id')
            raw = artifact_path(out, entry['snapshot']).read_bytes()
            if (sid in store.entries or entry.get('classification') != FACT
                    or any(entry.get(key) != value for key, value in fingerprint_bytes(raw).items())):
                raise ValueError(f'Source snapshot fingerprint or ID differs for {sid}')
            if destination:
                write_bytes(artifact_path(destination, entry['snapshot']), raw)
            store.entries[sid] = deepcopy(entry)
            store.raw[sid] = raw
        return store


def fingerprint_bytes(raw):
    return {'sha256': sha256(raw).hexdigest(), 'bytes': len(raw)}


def collect(case_path, task_path, spec, spec_path, out):
    case = read_json(case_path)
    if not isinstance(case, dict):
        raise ValueError('Case must be an object')
    clean(case.get('case_id'), 'case_id')
    problems = data_errors(case)
    if problems:
        raise ValueError(problems[0])
    store = Sources(out)
    store.add('case', case_path, 'case')
    store.add('task', task_path, 'task')
    source_root = Path(case_path).resolve().parent
    for key in ('sources', 'materials', 'material', 'input_files', 'files', 'attachments', 'artifacts', 'inputs'):
        if key in case:
            store.add_declared(case[key], source_root, discovery=key != 'sources')
    # Fixture layouts may provide materials as standalone files under /input without a manifest.
    # Explicit material inventory is the authority when it is available.
    if not any(entry['role'] in {'material', 'table', 'pdf_text'} for entry in store.entries.values()):
        candidates = [path for path in sorted(source_root.iterdir())
                      if path.is_file() and path.suffix.lower() in TEXT_SUFFIXES
                      and path.resolve() not in {Path(case_path).resolve(), Path(task_path).resolve(),
                                                 Path(spec_path).resolve() if spec_path else None}]
        if source_root == Path('/input'):
            candidates += [path for path in sorted(source_root.glob('*/*'))
                           if path.is_file() and path.suffix.lower() in TEXT_SUFFIXES]
        if not case.get('sources'):
            store.add_declared([str(path) for path in candidates], source_root, discovery=True)
    if spec_path:
        store.add('agent-spec', spec_path, 'spec')
        store.add_declared(spec.get('sources'), Path(spec_path).resolve().parent)
    return case, store


def add_bindings(registry, source, bindings):
    if not isinstance(bindings, list):
        raise ValueError('evidence must be an array of exact source locators')
    normalized = []
    for binding in bindings:
        item = source.locate(binding)
        match = next((existing['evidence_id'] for existing in registry
                      if {key: value for key, value in existing.items() if key != 'evidence_id'} == item), None)
        if not match:
            match = f'e{len(registry) + 1:04d}'
            registry.append({'evidence_id': match, **item})
        normalized.append(match)
    return list(dict.fromkeys(normalized))


def numeric_tokens(text):
    def value(token):
        return Decimal(token.replace(',', '').replace('−', '-'))
    # Preserve superscripts and scientific notation while matching fullwidth decimals.
    text = text.translate(str.maketrans('０１２３４５６７８９．，＋－', '0123456789.,+-'))
    return {value(match.group()) for match in NUMBERS.finditer(text)}


def bound_text(evidence, ids):
    values = []
    for entry in evidence:
        if entry['evidence_id'] in ids:
            if 'quote' in entry:
                values.append(entry['quote'])
            else:
                values.extend(str(value) for value in entry['cells'].values() if value is not None)
    return ' '.join(values)


def normalize_item(item, element_id, field, store, model):
    text = clean(item[field], field)
    state = item.get('status', FACT)
    if state not in (FACT, INFERENCE, MISSING):
        raise ValueError(f'Unsupported evidence classification {state!r}')
    ids = add_bindings(model['evidence'], store, item.get('evidence', []))
    if state != MISSING and not ids:
        raise ValueError(f'{element_id} needs source evidence')
    if state == INFERENCE:
        reason = clean(item.get('reason'), 'inference rationale')
        model['uncertainty'].append(uncertainty('inference_review', reason, element_id=element_id))
    if state == MISSING:
        model['uncertainty'].append(uncertainty('content_unverified', text, element_id=element_id))
    if numeric_tokens(text) - numeric_tokens(bound_text(model['evidence'], ids)):
        raise ValueError(f'Unbound number in {element_id}: {text}')
    result = {field: text, 'evidence_ids': ids, 'status': state}
    if state == INFERENCE:
        result['reason'] = reason
    return result


def role_for(name):
    if not isinstance(name, str):
        return None
    name = ' '.join(re.sub(r'[_-]', ' ', name.casefold()).split())
    return next((index for index, aliases in enumerate(ALIASES)
                 if name in aliases or name == PANEL_IDS[index]), None)


def raw_sections(store):
    sections = [[] for _ in ROLES]
    for sid, entry in store.entries.items():
        if entry['role'] not in {'case', 'material', 'pdf_text'}:
            continue
        if entry['format'] not in {'.json', '.md', '.txt', '.rst'}:
            continue
        try:
            text = store.text(sid)
            if entry['format'] == '.json':
                content = json.loads(text)
            if data_errors(text):
                raise ValueError('Text contains unsupported display characters')
        except (ValueError, UnicodeError) as exc:
            store.issues.append(uncertainty('material_unreadable', str(exc), source_id=sid))
            continue
        if entry['format'] == '.json':
            def walk(value, path):
                if not isinstance(value, dict):
                    return
                for k, v in value.items():
                    key = k.replace('~', '~0').replace('/', '~1')
                    pointer = path + '/' + key
                    role = role_for(k)
                    if role is not None:
                        entries = [v] if isinstance(v, str) else v if isinstance(v, list) else []
                        for idx, item in enumerate(entries):
                            if isinstance(item, str) and item.strip():
                                locator = pointer + (f'/{idx}' if isinstance(v, list) else '')
                                sections[role].append((clean(item), {'source_id': sid, 'pointer': locator}))
                    elif k in ('material', 'study', 'research', 'abstract', 'sections', 'graphical_abstract'):
                        walk(v, pointer)
            walk(content, '')
        else:
            index = None
            for line_number, raw in enumerate(text.splitlines(), 1):
                line = raw.strip()
                heading = re.match(r'^#{1,6}\s+(.+?)\s*#*$', line)
                key_value = re.match(r'^([^:：]{1,32})[:：]\s*(.*)$', line)
                if heading:
                    index = role_for(heading[1])
                    continue
                if key_value and role_for(key_value[1]) is not None:
                    index = role_for(key_value[1])
                    line = key_value[2]
                if index is None or not line:
                    continue
                quote = re.sub(r'^(?:[-*]\s+|>\s+)', '', line).strip()
                if quote:
                    sections[index].append((clean(quote), {'source_id': sid, 'line': line_number, 'quote': quote}))
    return sections


def empty_panel(index):
    pid = PANEL_IDS[index]
    panel = {'panel_id': pid, 'role': ROLES[index], 'title': TITLES[index], 'title_evidence_ids': [],
             'theme': 'okabe_ito', 'items': [], 'caption': []}
    if index == 1:
        panel.update(entities=[], edges=[])
    return panel


def default_panel(index, lines, model, store):
    panel = empty_panel(index)
    pid = panel['panel_id']
    for position, (text, binding) in enumerate(lines, 1):
        ids = add_bindings(model['evidence'], store, [binding])
        ambiguous = bool(AMBIGUOUS.search(text)) and index == 1
        if ambiguous:
            model['uncertainty'].append(uncertainty('entity_ambiguity', text, panel_id=pid, evidence_ids=ids))
        if index == 1 and not ambiguous and not panel['entities'] and re.search(r'\s*(?:->|→)\s*', text):
            nodes = re.split(r'\s*(?:->|→)\s*', text)
            if 2 <= len(nodes) <= 6 and all(0 < len(node) <= 48 for node in nodes):
                for number, node in enumerate(nodes, 1):
                    panel['entities'].append({'entity_id': f'p2-node-{number}', 'label': node,
                                              'status': FACT, 'evidence_ids': ids})
                for left, right in zip(panel['entities'], panel['entities'][1:]):
                    panel['edges'].append({'edge_id': f"edge-{left['entity_id']}", 'source': left['entity_id'],
                                           'target': right['entity_id'], 'label': '', 'status': FACT,
                                           'evidence_ids': ids})
                continue
        item = {'item_id': f'{pid}-point-{position}', 'text': text, 'evidence_ids': ids,
                'status': MISSING if ambiguous or UNVERIFIED.search(text) else FACT}
        if ambiguous or position > 1 or len(text) > 115:
            panel['caption'].append(item)
        else:
            panel['items'].append(item)
    if not panel['items'] and not panel.get('entities'):
        model['uncertainty'].append(uncertainty('panel_content_missing', PLACEHOLDERS[index], panel_id=pid))
        panel['items'].append(placeholder(index))
    return panel


def placeholder(index):
    return {'item_id': f'{PANEL_IDS[index]}-unverified', 'text': PLACEHOLDERS[index], 'evidence_ids': [], 'status': MISSING}


def configured_panel(index, config, old, model, store):
    panel = deepcopy(old)
    pid = PANEL_IDS[index]
    if 'title' in config:
        title = clean(config['title'], 'panel title')
        ids = add_bindings(model['evidence'], store, config.get('title_evidence', []))
        if numeric_tokens(title) - numeric_tokens(bound_text(model['evidence'], ids)):
            raise ValueError(f'Unbound number in {pid} title')
        panel.update(title=title, title_evidence_ids=ids)
    if 'theme' in config:
        panel['theme'] = config['theme']
    for group in ('items', 'caption', 'entities', 'edges'):
        if group not in config:
            continue
        if group in ('entities', 'edges') and index != 1:
            raise ValueError('Method entities and edges belong to panel p2')
        id_key = {'entities': 'entity_id', 'edges': 'edge_id'}.get(group, 'item_id')
        fields = {'entities': 'label', 'edges': 'label'}
        normalized = []
        for position, entry in enumerate(config[group], 1):
            key = check_id(entry.get(id_key, f'{pid}-{group}-{position}'), id_key)
            field = fields.get(group, 'text')
            if group == 'edges' and not entry.get('label'):
                built = normalize_item({**entry, 'label': 'Source-described relation'}, key, 'label', store, model)
                built['label'] = ''
            else:
                built = normalize_item(entry, key, field, store, model)
            built[id_key] = key
            if group == 'edges':
                built.update(source=check_id(entry['source'], 'source'), target=check_id(entry['target'], 'target'))
            if built['status'] == MISSING and group in ('entities', 'edges'):
                raise ValueError('Place ambiguous entities and relationships in the caption, preserving the source quote.')
            if built['status'] == MISSING and group == 'items':
                raise ValueError('Put unverified scientific text in the caption. The model generates a figure placeholder.')
            normalized.append(built)
        panel[group] = normalized
    if not panel['items'] and not panel.get('entities') and not panel.get('chart'):
        panel['items'] = [placeholder(index)]
    return panel


def chart_model(config, model, store, *, require=False):
    def fail(detail):
        if require:
            raise ValueError(detail)
        model['uncertainty'].append(uncertainty('quantitative_evidence_missing', detail, panel_id='p3'))
        return None

    if not isinstance(config, dict):
        return fail('No source-bound quantitative chart was specified or discovered.')
    sid = config.get('source_id')
    if sid not in store.entries:
        return fail(f'Quantitative source is unavailable: {sid}')
    try:
        rows = store.table(sid)
        indices = config.get('rows', list(range(1, len(rows) + 1)))
        kind = {'line': 'trend', 'comparison': 'bar'}.get(config.get('kind'), config.get('kind', 'bar'))
        if kind not in ('bar', 'trend') or not isinstance(indices, list):
            raise ValueError('Chart needs bar/trend kind and an optional list of source record indices')
        if not (2 if kind == 'trend' else 1) <= len(indices) <= 6:
            raise ValueError('Select up to six source rows for a miniature chart; trends require at least two')
        if (any(type(row) is not int or row < 1 or row > len(rows) for row in indices)
                or len(set(indices)) != len(indices)):
            raise ValueError('Chart row indices must be distinct one-based records')
        label_col = config.get('label_column', 'label')
        value_col = config.get('value_column', 'value')
        unit_col = config.get('unit_column', 'unit')
        condition_col = config.get('condition_column', 'condition')
        metric_col = config.get('metric_column')
        valid_columns = {column for index in indices for column in rows[index - 1]}
        columns = [label_col, value_col]
        columns += [col for col in (unit_col, condition_col, metric_col) if col and col in valid_columns]
        columns = list(dict.fromkeys(columns))
        if any(col not in valid_columns for col in columns):
            raise ValueError('At least one required chart column is absent')
        if unit_col not in valid_columns and 'unit' not in config:
            raise ValueError('Measurement unit is absent. Supply source-backed unit or an explicit dimensionless label.')
        meta_ids = add_bindings(model['evidence'], store, config.get('evidence', []))
        selected = []
        units, conditions, metrics = set(), set(), set()
        all_ids = list(meta_ids)
        output_rows = []
        for index in indices:
            values = rows[index - 1]
            source_label, raw = clean(values.get(label_col), 'series label'), clean(values.get(value_col), 'chart value')
            if source_label.casefold() in {'na', 'n/a', 'unknown', 'null', 'none'} or AMBIGUOUS.search(source_label):
                raise ValueError(f'Chart series label is missing or ambiguous in row {index}')
            if not DECIMAL.fullmatch(raw):
                raise ValueError(f'Non-decimal value in row {index}')
            number = Decimal(raw)
            if not number.is_finite() or abs(number.adjusted()) > 100 or len(raw) > 28:
                raise ValueError(f'Value magnitude or precision outside miniature notation in row {index}')
            if source_label in selected:
                raise ValueError(f'Chart labels must be distinct: {source_label}')
            selected.append(source_label)
            for key, column, accumulator in (('unit', unit_col, units), ('condition', condition_col, conditions),
                                             ('metric', metric_col, metrics)):
                source_value = values.get(column) if column in columns else None
                if source_value:
                    accumulator.add(clean(source_value, key))
                elif key == 'unit' and column in columns:
                    raise ValueError(f'Unit absent in row {index}')
                elif key == 'condition' and column in columns:
                    accumulator.add('')
            ids = add_bindings(model['evidence'], store, [{'source_id': sid, 'row': index, 'columns': columns}])
            all_ids.extend(ids)
            output_rows.append({'datum_id': f'datum-{index}', 'label': source_label, 'value': raw,
                                'evidence_ids': ids})
        keys = {}
        for key, observed in (('metric', metrics), ('unit', units), ('condition', conditions)):
            declared = config.get(key)
            if len(observed) > 1 or (observed and declared is not None and clean(declared, key) not in observed):
                raise ValueError(f'Selected rows or metadata disagree on {key}')
            if observed:
                keys[key] = next(iter(observed))
            elif declared:
                keys[key] = clean(declared, key)
                if keys[key] not in bound_text(model['evidence'], meta_ids) and not (
                        key == 'metric' and keys[key] == value_col):
                    binding = metric_binding(store, keys[key]) if key == 'metric' else None
                    if not binding:
                        raise ValueError(f'Explicit {key} requires a source quote or actual table column')
                    found = add_bindings(model['evidence'], store, [binding])
                    meta_ids.extend(found)
                    all_ids.extend(found)
            else:
                keys[key] = value_col if key == 'metric' else ''
            if numeric_tokens(keys[key]) - numeric_tokens(bound_text(model['evidence'], all_ids)):
                raise ValueError(f'Chart {key} includes a number with no matching source')
        if not keys['unit']:
            raise ValueError('Chart measurement unit is missing')
        if not keys['condition']:
            model['uncertainty'].append(uncertainty('condition_unreported',
                'The selected records do not state comparison conditions.', panel_id='p3'))
        return {'kind': kind, 'source_id': sid, **keys, 'rows': output_rows, 'evidence_ids': all_ids,
                'columns': {'label': label_col, 'value': value_col, 'unit': unit_col,
                            'condition': condition_col, 'metric': metric_col}}
    except (TypeError, KeyError, ValueError, IndexError, InvalidOperation, csv.Error) as exc:
        return fail(str(exc))


def metric_binding(store, metric):
    try:
        return store.locate({'source_id': 'case', 'pointer': '/chart/metric', 'quote': metric})
    except (ValueError, KeyError, TypeError):
        pass
    for sid, entry in store.entries.items():
        if entry['role'] not in {'material', 'pdf_text'} or entry['format'] not in {'.md', '.txt', '.rst', '.json'}:
            continue
        try:
            match = re.search(r'(?<!\w)' + re.escape(metric) + r'(?!\w)', store.text(sid), re.I)
            if match:
                return {'source_id': sid, 'quote': match.group()}
        except UnicodeError:
            continue
    return None


def choose_chart(case, spec, store):
    if 'chart' in spec:
        return spec['chart']
    if 'chart' in case:
        return case['chart']
    tables = [sid for sid, entry in store.entries.items() if entry['role'] == 'table']
    if len(tables) == 1:
        return {'source_id': tables[0]}
    return None


def build(case, spec, sources):
    replace = spec.get('mode') == 'replace'
    sections = [[] for _ in PANEL_IDS] if replace else raw_sections(sources)
    title = spec.get('title', case.get('title', 'Graphical abstract'))
    model = {'case_id': case['case_id'], 'preset': spec.get('preset', case.get('preset', 'elsevier_wide')),
             'title': clean(title, 'title'), 'title_evidence_ids': [],
             'badge': spec.get('badge', case.get('badge', '')), 'panels': [],
             'evidence': [], 'uncertainty': list(sources.issues)}
    if model['badge'] not in ('', 'Illustrative Example'):
        raise ValueError('The optional badge is reserved for Illustrative Example')
    if 'title_evidence' in spec:
        model['title_evidence_ids'] = add_bindings(model['evidence'], sources, spec['title_evidence'])
    elif 'title' in case and 'title' not in spec:
        model['title_evidence_ids'] = add_bindings(model['evidence'], sources, [{'source_id': 'case', 'pointer': '/title'}])
    if numeric_tokens(model['title']) - numeric_tokens(bound_text(model['evidence'], model['title_evidence_ids'])):
        raise ValueError('Figure title includes an unbound number')
    configs = {}
    for panel in spec.get('panels', []):
        pid = panel.get('panel_id')
        if pid not in PANEL_IDS or pid in configs:
            raise ValueError(f'Unknown or duplicate spec panel {pid}')
        configs[pid] = panel
    if replace and set(configs) != set(PANEL_IDS):
        raise ValueError('replace requires p1 through p4')
    for index, lines in enumerate(sections):
        panel = empty_panel(index) if replace else default_panel(index, lines, model, sources)
        if panel['panel_id'] in configs:
            cfg = configs[panel['panel_id']]
            model['uncertainty'] = [item for item in model['uncertainty']
                                    if not (item.get('panel_id') == panel['panel_id']
                                            and item['code'] == 'panel_content_missing'
                                            and (cfg.get('items') or cfg.get('entities')))]
            panel = configured_panel(index, cfg, panel, model, sources)
            if replace and not (cfg.get('items') or cfg.get('entities')):
                model['uncertainty'].append(uncertainty('panel_content_missing', PLACEHOLDERS[index],
                                                        panel_id=panel['panel_id']))
        model['panels'].append(panel)
    results = model['panels'][2]
    config = configs.get('p3', {})
    fallback = spec.get('chart') if replace else choose_chart(case, spec, sources)
    results['chart'] = chart_model(config.get('chart', fallback), model, sources)
    if results['chart']:
        results['items'] = [point for point in results['items'] if point['status'] != MISSING]
        remove_issues(model, 'p3', {'panel_content_missing'})
    return model


def remove_issues(model, pid, codes):
    model['uncertainty'] = [item for item in model['uncertainty']
                            if item.get('panel_id') != pid or item.get('code') not in codes]
