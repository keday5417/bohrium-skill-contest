"""Runtime JSON, safe artifact paths, and case-declared output checks."""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import tempfile
import unicodedata


CORE = ('case_id', 'status', 'sources', 'uncertainty', 'change_records')
RESERVED_ID = '_'.join(('unit', 'id'))
JSON_TYPES = {'object': dict, 'array': list, 'string': str, 'integer': int,
              'number': (int, float), 'boolean': bool, 'null': type(None)}
FIELD_GROUPS = ('fields', 'required_fields', 'result_fields', 'required_keys', 'output_fields')
SCHEMA_KEYS = frozenset(('type', 'properties', 'required', 'additionalProperties', '$defs',
                         'definitions', '$ref', '$schema', 'allOf', 'anyOf', 'oneOf',
                         'description', 'title', 'minProperties', 'maxProperties'))


def fingerprint(path):
    raw = Path(path).read_bytes()
    return {'sha256': hashlib.sha256(raw).hexdigest(), 'bytes': len(raw)}


def data_errors(item, location='$'):
    if isinstance(item, dict):
        errors = [f'{location}: reserved identifier key'] if RESERVED_ID in item else []
        for name, value in item.items():
            errors.extend(data_errors(name, location))
            errors.extend(data_errors(value, f'{location}.{name}'))
        return errors
    if isinstance(item, list):
        return [error for index, value in enumerate(item)
                for error in data_errors(value, f'{location}[{index}]')]
    if isinstance(item, str) and any(char == '\ufffd' or unicodedata.category(char) in {'Co', 'Cs'}
                                     or ord(char) < 32 and char not in '\t\n\r' for char in item):
        return [f'{location}: replacement, private-use, surrogate or invalid control character']
    if isinstance(item, float) and not math.isfinite(item):
        return [f'{location}: non-finite number']
    return []


def read_json(path):
    with Path(path).open(encoding='utf-8-sig') as stream:
        return json.load(stream)


def write_bytes(path, raw):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.f03-', delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(raw)
            stream.close()
            temporary.chmod(0o644)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def write_json(path, value):
    errors = data_errors(value)
    if errors:
        raise ValueError(', '.join(errors[:8]))
    write_bytes(path, (json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode('utf-8'))


def artifact_path(out, name):
    if not isinstance(name, str) or not name.strip() or '\\' in name:
        raise ValueError('Artifact path must name a file under the output directory')
    out = Path(out).resolve()
    path = Path(name)
    if '..' in path.parts:
        raise ValueError(f'Artifact path leaves output: {name}')
    if path.is_absolute() and path.is_relative_to('/app/output') and out != Path('/app/output'):
        path = path.relative_to('/app/output')
    destination = path if path.is_absolute() else out / path
    if out not in destination.resolve().parents:
        raise ValueError(f'Artifact path leaves output: {name}')
    return destination


def as_schema(contract):
    if isinstance(contract, list):
        contract = {'fields': contract}
    if not isinstance(contract, dict):
        raise ValueError('output_contract must be an object or field list')
    root = contract.get('json_schema', contract.get('schema'))
    root = dict(root) if isinstance(root, dict) else {key: contract[key] for key in SCHEMA_KEYS if key in contract}
    properties = root.get('properties', {})
    if not isinstance(properties, dict):
        raise ValueError('output_contract properties must be an object')
    properties = dict(properties)
    required = root.get('required', [])
    if not isinstance(required, list) or not all(isinstance(name, str) for name in required):
        raise ValueError('output_contract required must be a list of strings')
    required = list(required)
    meta = SCHEMA_KEYS | set(FIELD_GROUPS) | {'artifacts', 'output_artifacts', 'files', 'schema', 'json_schema',
                                             'version', 'notes', 'instructions', 'file', 'path', 'format', 'filename'}
    flat = {name: rule for name, rule in contract.items() if name not in meta}
    for group in [flat] + [contract[key] for key in FIELD_GROUPS if key in contract]:
        if isinstance(group, list):
            entries = []
            for entry in group:
                if isinstance(entry, str):
                    entries.append((entry, {}))
                elif isinstance(entry, dict):
                    key = next((key for key in ('field', 'name', 'key', 'field_name') if key in entry), None)
                    if not key or not isinstance(entry[key], str):
                        raise ValueError('output_contract field descriptor requires a name')
                    entries.append((entry[key], {k: v for k, v in entry.items() if k != key}))
                else:
                    raise ValueError('output_contract field descriptors must be strings or objects')
        elif isinstance(group, dict):
            entries = group.items()
        else:
            raise ValueError('output_contract field group must be an object or array')
        for name, rule in entries:
            if name in properties and isinstance(properties[name], dict) and isinstance(rule, dict):
                properties[name] = {**properties[name], **{k: v for k, v in rule.items() if k != 'required' or isinstance(v, list)}}
            else:
                properties[name] = rule
            if rule is not False and (not isinstance(rule, dict) or rule.get('required') is not False):
                required.append(name)
    root.setdefault('type', 'object')
    root.update(properties=properties, required=list(dict.fromkeys(required)))
    return root


def normalize_rule(rule):
    if isinstance(rule, str):
        if rule.endswith('[]') and rule[:-2] in JSON_TYPES:
            return {'type': 'array', 'items': {'type': rule[:-2]}}
        return {'type': rule} if rule in JSON_TYPES else {}
    if isinstance(rule, list) and all(isinstance(name, str) for name in rule):
        return {'type': 'object', 'required': rule}
    return rule


def schema_errors(value, rule, location='$', root=None, depth=0):
    rule = normalize_rule(rule)
    if rule is False:
        return [f'{location}: schema forbids this value']
    if not isinstance(rule, dict):
        return []
    if depth > 32:
        return [f'{location}: schema nesting exceeds 32 levels']
    if root is None:
        root = rule

    def check(item, child, at=location):
        return schema_errors(item, child, at, root, depth + 1)

    errors = []
    if '$ref' in rule:
        ref = rule['$ref']
        try:
            if not isinstance(ref, str) or (ref != '#' and not ref.startswith('#/')):
                raise KeyError(ref)
            pointer = root
            for key in ref[2:].split('/') if ref != '#' else []:
                pointer = pointer[key.replace('~1', '/').replace('~0', '~')]
            errors.extend(check(value, pointer))
        except (KeyError, TypeError):
            errors.append(f'{location}: unresolved local schema reference {ref}')
    for key in ('allOf', 'anyOf', 'oneOf'):
        if key in rule:
            variants = [check(value, child) for child in rule[key]]
            matches = sum(not errors for errors in variants)
            if key == 'allOf':
                errors.extend(error for group in variants for error in group)
            elif (key == 'anyOf' and matches == 0) or (key == 'oneOf' and matches != 1):
                errors.append(f'{location}: {key} matched {matches} alternatives')
    if value is None and rule.get('nullable'):
        return errors
    types = rule.get('type', [])
    types = [types] if isinstance(types, str) else types
    if types and not any(kind in JSON_TYPES and isinstance(value, JSON_TYPES[kind])
                         and not (isinstance(value, bool) and kind in ('integer', 'number')) for kind in types):
        return errors + [f'{location}: expected {types}']
    if 'enum' in rule and value not in rule['enum'] or 'const' in rule and value != rule['const']:
        errors.append(f'{location}: value outside the declared choices')
    if isinstance(value, dict):
        required = rule.get('required', [])
        if isinstance(required, list):
            errors.extend(f'{location}.{key}: required field missing' for key in required if key not in value)
        properties = rule.get('properties', {})
        for key, item in value.items():
            requirement = properties.get(key, rule.get('additionalProperties', True))
            errors.extend(check(item, requirement, f'{location}.{key}'))
        lengths = ('minProperties', 'maxProperties')
    elif isinstance(value, list):
        if rule.get('uniqueItems') and len({json.dumps(item, sort_keys=True) for item in value}) != len(value):
            errors.append(f'{location}: duplicate array items')
        if 'items' in rule:
            errors.extend(error for index, item in enumerate(value)
                          for error in check(item, rule['items'], f'{location}[{index}]'))
        lengths = ('minItems', 'maxItems')
    elif isinstance(value, str):
        if 'pattern' in rule and not re.search(rule['pattern'], value):
            errors.append(f'{location}: value does not match pattern')
        lengths = ('minLength', 'maxLength')
    else:
        lengths = None
    if lengths:
        minimum, maximum = lengths
        if minimum in rule and len(value) < rule[minimum]:
            errors.append(f'{location}: {minimum}={rule[minimum]}, found {len(value)}')
        if maximum in rule and len(value) > rule[maximum]:
            errors.append(f'{location}: {maximum}={rule[maximum]}, found {len(value)}')
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        for name, invalid in (('minimum', lambda bound: value < bound), ('maximum', lambda bound: value > bound),
                              ('exclusiveMinimum', lambda bound: value <= bound),
                              ('exclusiveMaximum', lambda bound: value >= bound)):
            if name in rule and invalid(rule[name]):
                errors.append(f'{location}: violates {name}={rule[name]}')
    return errors


def artifact_rules(contract):
    if not isinstance(contract, dict):
        return []
    value = contract.get('artifacts', contract.get('output_artifacts', contract.get('files', [])))
    if isinstance(value, dict):
        value = [dict(spec, field=field) if isinstance(spec, dict) else {'field': field, 'path': spec}
                 for field, spec in value.items()]
    if not isinstance(value, list):
        raise ValueError('output_contract artifacts must be a list or mapping')
    return [{'path': item} if isinstance(item, str) else item for item in value]


def artifact_errors(out, contract, result):
    errors = []
    for rule in artifact_rules(contract):
        if not isinstance(rule, dict):
            errors.append('Invalid artifact declaration')
            continue
        if rule.get('required') is False:
            continue
        declared = rule.get('path') or rule.get('file') or rule.get('filename')
        field = rule.get('field')
        name = declared
        if field:
            value = result
            for key in field.lstrip('$.').split('.'):
                value = value.get(key) if isinstance(value, dict) else None
            if isinstance(value, dict):
                value = value.get('path')
            if not value:
                errors.append(f'Artifact field {field} missing')
            elif declared:
                try:
                    if artifact_path(out, declared) != artifact_path(out, value):
                        errors.append(f'Artifact field {field} disagrees with {declared}')
                except ValueError as exc:
                    errors.append(f'Artifact field {field}: {exc}')
            name = value or declared
        try:
            path = artifact_path(out, name)
            if not path.is_file() or not path.stat().st_size:
                errors.append(f'Artifact missing or empty: {name}')
        except ValueError as exc:
            errors.append(str(exc))
    return errors
