"""Render through optional system tools and independently verify P01 deliverables."""

from collections import Counter
from itertools import combinations
import hashlib
import json
import math
import os
from pathlib import Path
import posixpath
import re
import shutil
import subprocess
import tempfile
import unicodedata
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile
import zlib

import preview_pdf
from raster import valid_preview as _valid_png


P = "http://schemas.openxmlformats.org/presentationml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PR = "http://schemas.openxmlformats.org/package/2006/relationships"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
NS = {"p": P, "a": A, "r": R, "rel": PR, "ct": CT}
EMU_PER_POINT = 12700
GARBLED = re.compile(r"[\uE000-\uF8FF\U000F0000-\U000FFFFD\U00100000-\U0010FFFD]|\(cid:\s*\d+\)", re.I)
LABEL = re.compile(r"\b(fig(?:ure)?\.?|tab(?:le)?\.?)\s*([SA]?\d+(?:[-.]\d+)*[a-z]?)\b|([图圖表])\s*([SA]?\d+(?:[-.]\d+)*[a-z]?)", re.I)
EVIDENCE_STATES = {"observed_fact", "inference", "unverified_or_missing"}
FORBIDDEN_FIELD = "unit" + "_id"
SCHEMA_WRAPPERS = {"schema", "json_schema", "result_schema", "output_schema"}
FIELD_WRAPPERS = {"fields", "direct_fields", "required_fields", "required_keys", "output_fields"}
ARTIFACT_GROUPS = {"artifacts", "files", "output_files", "output_artifacts", "required_artifacts",
                   "deliverables", "outputs"}
SCHEMA_WORDS = set((
    "$schema $id $ref $defs definitions type properties required additionalProperties patternProperties "
    "allOf anyOf oneOf not if then else enum const items prefixItems contains minContains maxContains "
    "minItems maxItems uniqueItems minProperties maxProperties dependentRequired dependentSchemas "
    "propertyNames minLength maxLength pattern minimum maximum exclusiveMinimum exclusiveMaximum multipleOf "
    "nullable unevaluatedProperties additionalItems"
).split())
ANNOTATIONS = {"title", "description", "notes", "instructions", "constraints", "format", "version",
               "default", "examples", "example", "contentMediaType", "contentEncoding", "$comment"}
JSON_TYPES = {
    "object": lambda v: type(v) is dict,
    "array": lambda v: type(v) is list,
    "string": lambda v: type(v) is str,
    "integer": lambda v: type(v) is int or (type(v) is float and v.is_integer()),
    "number": lambda v: type(v) in {int, float},
    "boolean": lambda v: type(v) is bool,
    "null": lambda v: v is None,
}


def read_json(path):
    """Reject duplicate keys and non-JSON numeric constants."""
    def object_from_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    def invalid_constant(_):
        raise ValueError("non-finite JSON numeric constant")

    return json.loads(Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=object_from_pairs,
                      parse_constant=invalid_constant)


def _schema_rule(rule):
    if isinstance(rule, str):
        return {"type": rule} if rule in JSON_TYPES else {}
    if type(rule) is bool:
        return rule
    if isinstance(rule, dict):
        if FIELD_WRAPPERS.intersection(rule):
            return _normalized_schema(rule)
        result = dict(rule)
        if type(result.get("required")) is bool:
            result.pop("required")
        if isinstance(result.get("schema"), (dict, bool)):
            inner = result.pop("schema")
            result["allOf"] = [*result.get("allOf", []), inner]
        return result
    return {}


def _field_group(group):
    if isinstance(group, list):
        mapped = {}
        for item in group:
            if isinstance(item, str):
                mapped[item] = {}
            elif isinstance(item, dict):
                name = item.get("name") or item.get("field") or item.get("key")
                if isinstance(name, str):
                    mapped[name] = {key: value for key, value in item.items() if key not in {"name", "field", "key"}}
                else:
                    mapped.update(item)
        group = mapped
    if not isinstance(group, dict):
        return {}, []
    properties = {name: _schema_rule(rule) for name, rule in group.items()}
    required = [name for name, rule in group.items()
                if rule is not False and (not isinstance(rule, dict) or rule.get("required") is not False)]
    return properties, required


def _normalized_schema(contract):
    """Accept standard object schemas and Harbor field declaration wrappers."""
    if isinstance(contract, list):
        properties, required = _field_group(contract)
        return {"properties": properties, "required": required}
    if type(contract) is bool:
        return contract
    if not isinstance(contract, dict):
        return {}
    node = {key: value for key, value in contract.items() if key in SCHEMA_WORDS}
    properties = dict(node.get("properties", {}))
    required = list(node.get("required", []))
    extra = []
    for key, value in contract.items():
        if key in SCHEMA_WRAPPERS:
            extra.append(_normalized_schema(value))
        elif key in FIELD_WRAPPERS:
            fields, names = _field_group(value)
            properties.update(fields)
            required.extend(names)
        elif key not in SCHEMA_WORDS:
            defines_field = isinstance(value, dict) and bool(SCHEMA_WORDS.intersection(value))
            type_name = isinstance(value, str) and value in JSON_TYPES
            if key in ARTIFACT_GROUPS and not (defines_field or type_name):
                continue
            if key in ANNOTATIONS and not (isinstance(value, dict) or type_name):
                continue
            if isinstance(value, (str, dict, bool)) or value is None:
                properties[key] = _schema_rule(value)
                if value is not False and (not isinstance(value, dict) or value.get("required") is not False):
                    required.append(key)
    if properties:
        node["properties"] = {name: _schema_rule(rule) for name, rule in properties.items()}
    if required:
        node["required"] = list(dict.fromkeys(required))
    if extra:
        node["allOf"] = [*node.get("allOf", []), *extra]
        for child in extra:
            if isinstance(child, dict):
                for key in ("$defs", "definitions"):
                    if key in child:
                        node[key] = {**child[key], **node.get(key, {})}
    return node


def _schema_layers(schema, root, active=()):
    if isinstance(schema, dict):
        yield schema
        reference = schema.get("$ref")
        if isinstance(reference, str) and reference not in active:
            try:
                target = _local_ref(reference, root)
            except (KeyError, TypeError, ValueError):
                target = {}
            yield from _schema_layers(target, root, (*active, reference))
        for key in ("allOf", "anyOf", "oneOf"):
            for child in schema.get(key, []):
                yield from _schema_layers(child, root, active)


def contract_fields(contract):
    """Return declared result fields and their rules for candidate construction."""
    result = {}
    schema = _normalized_schema(contract)
    for layer in _schema_layers(schema, schema):
        for name, rule in layer.get("properties", {}).items():
            if isinstance(rule, dict):
                result.setdefault(name, {}).update(rule)
            else:
                result.setdefault(name, {})
        for name in layer.get("required", []):
            result.setdefault(name, {})
    return result


def contract_required_fields(contract):
    root = _normalized_schema(contract)

    def required(schema, active=()):
        if not isinstance(schema, dict):
            return set()
        names = set(schema.get("required", []))
        reference = schema.get("$ref")
        if isinstance(reference, str) and reference not in active:
            try:
                names.update(required(_local_ref(reference, root), (*active, reference)))
            except (KeyError, TypeError, ValueError):
                pass
        for child in schema.get("allOf", []):
            names.update(required(child, active))
        for key in ("anyOf", "oneOf"):
            alternatives = [required(child, active) for child in schema.get(key, [])]
            if alternatives:
                names.update(set.intersection(*alternatives))
        return names

    return required(root)


def contract_allows_field(contract, name):
    root = _normalized_schema(contract)

    def allows(schema, active=()):
        if type(schema) is bool:
            return schema
        if not isinstance(schema, dict):
            return True
        reference = schema.get("$ref")
        if isinstance(reference, str) and reference not in active:
            try:
                if not allows(_local_ref(reference, root), (*active, reference)):
                    return False
            except (KeyError, TypeError, ValueError):
                pass
        if schema.get("additionalProperties") is False:
            named = name in schema.get("properties", {})
            patterned = any(re.search(pattern, name) for pattern in schema.get("patternProperties", {}))
            if not named and not patterned:
                return False
        return (all(allows(child, active) for child in schema.get("allOf", []))
                and all(any(allows(child, active) for child in schema[key]) for key in ("anyOf", "oneOf")
                        if schema.get(key)))

    return allows(root)


def _json_equal(left, right):
    """Keep booleans distinct from numbers, including inside nested values."""
    if type(left) is not type(right):
        return type(left) in {int, float} and type(right) in {int, float} and left == right
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(_json_equal(left[key], right[key]) for key in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(_json_equal(a, b) for a, b in zip(left, right))
    return left == right


def _local_ref(reference, root):
    if reference == "#":
        return root
    if not isinstance(reference, str) or not reference.startswith("#/"):
        raise ValueError("only local JSON Schema references are supported")
    current = root
    for token in unquote(reference[2:]).split("/"):
        current = current[token.replace("~1", "/").replace("~0", "~")]
    return current


def _check_schema(value, rule, root, where, depth=0, active=()):
    if depth > 80:
        return [f"{where}: contract nesting limit exceeded"]
    if rule is False:
        return [f"{where}: rejected by contract"]
    if not isinstance(rule, dict):
        return []
    errors = []

    def check(child, schema, path=where):
        return _check_schema(child, schema, root, path, depth + 1, active)

    types = rule.get("type", [])
    types = [types] if isinstance(types, str) else types
    if any(name not in JSON_TYPES for name in types):
        errors.append(f"{where}: unknown contract type")
    elif types and not any(JSON_TYPES[name](value) for name in types):
        if value is not None or rule.get("nullable") is not True:
            errors.append(f"{where}: expected {' or '.join(types)}")
    if "const" in rule and not _json_equal(value, rule["const"]):
        errors.append(f"{where}: differs from contract const")
    if "enum" in rule and not any(_json_equal(value, choice) for choice in rule["enum"]):
        errors.append(f"{where}: outside contract enum")
    for kind, word in ((str, "Length"), (list, "Items"), (dict, "Properties")):
        if isinstance(value, kind):
            if "min" + word in rule and len(value) < rule["min" + word]:
                errors.append(f"{where}: below min{word} {rule['min' + word]}")
            if "max" + word in rule and len(value) > rule["max" + word]:
                errors.append(f"{where}: above max{word} {rule['max' + word]}")
    if isinstance(value, str) and "pattern" in rule and not re.search(rule["pattern"], value):
        errors.append(f"{where}: does not match contract pattern")
    if type(value) in {int, float}:
        limits = (
            ("minimum", lambda limit: value < limit), ("maximum", lambda limit: value > limit),
            ("exclusiveMinimum", lambda limit: value <= limit),
            ("exclusiveMaximum", lambda limit: value >= limit),
            ("multipleOf", lambda divisor: not math.isclose(value / divisor, round(value / divisor),
                                                           rel_tol=0, abs_tol=1e-9)),
        )
        for keyword, mismatch in limits:
            if keyword in rule and mismatch(rule[keyword]):
                errors.append(f"{where}: violates {keyword}")
    if isinstance(value, dict):
        properties = rule.get("properties", {})
        patterns = rule.get("patternProperties", {})
        for name in sorted(set(rule.get("required", [])) - value.keys()):
            errors.append(f"{where}.{name}: missing contract field")
        for name, child in value.items():
            location = f"{where}.{name}"
            matching = [schema for pattern, schema in patterns.items() if re.search(pattern, name)]
            if name in properties:
                matching.append(properties[name])
            if not matching and "additionalProperties" in rule:
                matching.append(rule["additionalProperties"])
            for schema in matching:
                errors.extend(check(child, _schema_rule(schema), location))
            if "propertyNames" in rule:
                errors.extend(check(name, rule["propertyNames"], location))
        for name, dependencies in rule.get("dependentRequired", {}).items():
            if name in value:
                for missing in sorted(set(dependencies) - value.keys()):
                    errors.append(f"{where}.{missing}: required when {name} is present")
        for name, schema in rule.get("dependentSchemas", {}).items():
            if name in value:
                errors.extend(check(value, schema))
    if isinstance(value, list):
        items = rule.get("items", {})
        prefix = rule.get("prefixItems", [])
        if isinstance(items, list):
            prefix, items = items, rule.get("additionalItems", {})
        for index, child in enumerate(value):
            errors.extend(check(child, _schema_rule(prefix[index] if index < len(prefix) else items),
                                f"{where}[{index}]"))
        if rule.get("uniqueItems") and any(_json_equal(a, b) for a, b in combinations(value, 2)):
            errors.append(f"{where}: duplicate array items")
        if "contains" in rule:
            count = sum(not check(child, rule["contains"], f"{where}[{index}]")
                        for index, child in enumerate(value))
            if count < rule.get("minContains", 1) or count > rule.get("maxContains", math.inf):
                errors.append(f"{where}: violates contains count")
    for clause in rule.get("allOf", []):
        errors.extend(check(value, clause))
    for key in ("oneOf", "anyOf"):
        if key in rule:
            count = sum(not check(value, clause) for clause in rule[key])
            if not count or key == "oneOf" and count != 1:
                errors.append(f"{where}: does not match {key}")
    if "not" in rule and not check(value, rule["not"]):
        errors.append(f"{where}: matches contract's excluded schema")
    if "if" in rule:
        branch = "else" if check(value, rule["if"]) else "then"
        if branch in rule:
            errors.extend(check(value, rule[branch]))
    if "$ref" in rule:
        reference = rule["$ref"]
        marker = (reference, where)
        if marker not in active:
            try:
                target = _local_ref(reference, root)
                errors.extend(_check_schema(value, target, root, where, depth + 1, (*active, marker)))
            except (KeyError, TypeError, ValueError):
                errors.append(f"{where}: unresolved local contract reference")
    return errors


def contract_errors(result, contract):
    """Validate concrete contract assertions without installing JSON Schema packages."""
    try:
        schema = _normalized_schema(contract)
        return _check_schema(result, schema, schema, "$")
    except (TypeError, ValueError, OverflowError, RecursionError, ZeroDivisionError, re.error):
        return ["$: invalid or unsupported output_contract declaration"]


def _string_issues(value, where, errors, warnings):
    if isinstance(value, str):
        if "\ufffd" in value or any(0xD800 <= ord(char) <= 0xDFFF for char in value):
            errors.append(f"{where}: replacement character or invalid Unicode surrogate")
        if GARBLED.search(value):
            warnings.append(f"{where}: private-use or CID characters require inspection")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _string_issues(child, f"{where}[{index}]", errors, warnings)
    elif isinstance(value, dict):
        for key, child in value.items():
            if key == FORBIDDEN_FIELD:
                errors.append(f"{where}: forbidden identifier field is present")
                continue
            _string_issues(key, where, errors, warnings)
            _string_issues(child, f"{where}.{key}", errors, warnings)
    elif type(value) is float and not math.isfinite(value):
        errors.append(f"{where}: non-finite number")


def _command(argv, timeout):
    try:
        proc = subprocess.run([str(arg) for arg in argv], capture_output=True, check=False, timeout=timeout)
        return proc.returncode, proc.stdout, proc.stderr
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, b"", str(exc).encode("utf-8", errors="backslashreplace")


def _diagnostic(stdout, stderr):
    combined = (stderr or stdout).decode("utf-8", errors="backslashreplace")
    return " ".join(combined.replace("\ufffd", "[replacement]").split())[:500]


def _sha256(path):
    hash_value = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1 << 20), b""):
            hash_value.update(block)
    return hash_value.hexdigest()


def _pdf_count(path, engine):
    if engine.startswith("stdlib_ooxml_pdf"):
        return len(preview_pdf.inspect_pdf(path))
    data = path.read_bytes()
    if not data.startswith(b"%PDF-") or not data.rstrip().endswith(b"%%EOF"):
        raise ValueError("invalid PDF header or trailer")
    # Impress normally emits plain page dictionaries. Skip embedded binary streams.
    objects = re.sub(rb"\bstream\r?\n.*?\bendstream\b", b"", data, flags=re.S)
    return len(re.findall(rb"/Type\s*/Page\b", objects))


def render_deck(pptx_path, output_dir, work_dir):
    """Stage and check a complete pair of exports from the same deck revision."""
    pptx_path, output_dir, work_dir = (Path(v).resolve() for v in (pptx_path, output_dir, work_dir))
    tools = {name: shutil.which(name) for name in ("soffice", "libreoffice", "pdftoppm", "pdfinfo", "pdftotext", "pdffonts")}
    renderer = tools["soffice"] or tools["libreoffice"]
    notes, issues, checks = [], [], {}
    report = {"status": "failed", "tools": tools, "pdf": None, "previews": [], "engine": None,
              "engine_notes": notes, "page_count": None, "expected_page_count": None,
              "checks": checks, "uncertainty": issues}
    if not renderer:
        notes.append("LibreOffice unavailable on PATH.")
    if not tools["pdftoppm"]:
        notes.append("pdftoppm unavailable on PATH. Using the built-in rasterizer.")
    for tool in ("pdfinfo", "pdftotext", "pdffonts"):
        if not tools[tool]:
            notes.append(f"Optional {tool} unavailable on PATH.")
    try:
        report["pptx_sha256"] = _sha256(pptx_path)
        _, xml, rels, _ = _package(pptx_path, issues, [])
        parts = _slide_parts(xml, rels, issues)
        if not parts:
            return report
        headings = [_generated_text(xml.get(part), "title") for part in parts]
        count = report["expected_page_count"] = len(parts)
        work_dir.mkdir(parents=True, exist_ok=True)
        output_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="p01-render-", dir=work_dir) as temporary:
            root = Path(temporary)
            for native, poppler in ((True, True), (False, True), (False, False)):
                if (native and not renderer) or (poppler and not tools["pdftoppm"]):
                    continue
                engine = ("libreoffice" if native else "stdlib_ooxml_pdf") + ("+pdftoppm" if poppler else "+stdlib_png")
                staging = root / engine
                staging.mkdir()
                pdf = staging / (pptx_path.stem + ".pdf")
                scene = None
                try:
                    if native:
                        code, data, err = _command([renderer, "--version"], 10)
                        if not code:
                            report["renderer_version"] = _diagnostic(data, err)
                        else:
                            issues.append(f"LibreOffice version probe failed (exit {code})")
                        code, data, err = _command([
                            renderer, "-env:UserInstallation=" + (root / "profile").as_uri(), "--headless",
                            "--convert-to", "pdf:impress_pdf_Export", "--outdir", staging, pptx_path], 100)
                        if code:
                            raise ValueError(f"Office conversion exit {code}: {_diagnostic(data, err)}")
                    else:
                        scene = preview_pdf.draw(pptx_path, pdf, None if poppler else staging, headings)
                    pages = _pdf_count(pdf, engine)
                    if pages != count:
                        raise ValueError(f"PDF has {pages} pages, expected {count}")
                    if poppler:
                        code, data, err = _command([tools["pdftoppm"], "-r", "110", "-png", pdf, staging / "slide"], 75)
                        if code:
                            raise ValueError(f"pdftoppm exit {code}: {_diagnostic(data, err)}")
                        paths = sorted(staging.glob("slide-*.png"), key=lambda p: int(p.stem[6:]))
                        if [int(p.stem[6:]) for p in paths] != list(range(1, count + 1)):
                            raise ValueError("Incomplete PNG sequence")
                    else:
                        paths = scene["previews"]
                    if len(paths) != count or not all(map(_valid_png, paths)):
                        raise ValueError("Invalid, blank or missing PNG")
                except Exception as exc:
                    issues.append(f"{engine}: {exc}")
                    continue
                if scene:
                    report["preview_fonts"] = scene["fonts"]
                    issues.extend(scene["limitations"])
                    if scene["outside"]:
                        issues.append(f"Text outside slide on pages {scene['outside']}")
                    checks["scene_titles"] = not scene["missing_titles"]
                    checks["scene_characters"] = scene["valid_text"]
                    if not all(checks.values()):
                        issues.append(f"Invalid characters or missing titles on pages {scene['missing_titles']}")
                checks.update(pdf_page_count=True, png_page_count=True)
                _check_pdf_tools(tools, pdf, headings, report)
                names = [f"previews/slide-{i:03}.png" for i in range(1, count + 1)]
                _publish_file(pdf, output_dir / "presentation.pdf")
                for path, name in zip(paths, names):
                    _publish_file(path, output_dir / name)
                for old in (output_dir / "previews").glob("slide-*.png"):
                    if re.fullmatch(r"slide-\d+\.png", old.name) and "previews/" + old.name not in names:
                        old.unlink()
                report.update(engine=engine, pdf="presentation.pdf", pdf_sha256=_sha256(pdf),
                              previews=names, preview_sha256=dict(zip(names, map(_sha256, paths))),
                              page_count=pages, status="partial" if issues else "success")
                break
    except Exception as exc:
        issues.append(f"Deck preview failed: {exc}")
    return report


def _check_pdf_tools(tools, pdf, headings, report):
    checks, issues = report["checks"], report["uncertainty"]
    if tools["pdfinfo"]:
        code, data, err = _command([tools["pdfinfo"], pdf], 25)
        match = re.search(br"^Pages:\s*(\d+)\s*$", data, re.M)
        checks["pdfinfo_page_count"] = bool(not code and match and int(match[1]) == len(headings))
        if not checks["pdfinfo_page_count"]:
            issues.append(f"pdfinfo did not confirm the expected page count (exit {code})")
    if tools["pdftotext"]:
        code, data, err = _command([tools["pdftotext"], "-enc", "UTF-8", "-layout", pdf, "-"], 30)
        extracted = data.decode("utf-8", errors="replace")
        pages = extracted.split("\f")
        lost = [i+1 for i, title in enumerate(headings) if title and
                (i >= len(pages) or _normalized(title) not in _normalized(pages[i]))]
        checks["pdftotext_characters"] = not code and "\ufffd" not in extracted and not GARBLED.search(extracted)
        checks["pdftotext_headings"] = not lost
        if not checks["pdftotext_characters"]:
            issues.append(f"PDF extraction failed or found invalid glyphs (exit {code})")
        if lost:
            issues.append(f"PDF titles missing on pages {lost}")
    if tools["pdffonts"]:
        code, data, err = _command([tools["pdffonts"], pdf], 20)
        if code:
            issues.append(f"pdffonts failed (exit {code})")
        else:
            report["pdf_fonts"] = data.decode("utf-8", errors="backslashreplace").splitlines()[2:]


def _publish_file(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as temporary:
        staging = Path(temporary.name)
        try:
            with source.open("rb") as file:
                shutil.copyfileobj(file, temporary)
            temporary.close()
            os.replace(staging, target)
        finally:
            staging.unlink(missing_ok=True)


def _relationship_part(source):
    if not source:
        return "_rels/.rels"
    folder, name = posixpath.split(source)
    return posixpath.join(folder, "_rels", name + ".rels")


def _owning_part(relationship):
    if relationship == "_rels/.rels":
        return ""
    directory, name = posixpath.split(relationship)
    parent, folder = posixpath.split(directory)
    if folder != "_rels" or not name.endswith(".rels"):
        return None
    return posixpath.join(parent, name[:-5])


def _target_part(source, target):
    uri = urlsplit(target)
    if uri.scheme or uri.netloc or uri.query:
        raise ValueError("invalid internal relationship URI")
    name = unquote(uri.path)
    if "\\" in name or "\0" in name:
        raise ValueError("invalid package part URI")
    if not name and uri.fragment and source:
        return source
    target = posixpath.normpath(name.lstrip("/") if name.startswith("/") else
                                posixpath.join(posixpath.dirname(source), name))
    if target in {"", ".", ".."} or target.startswith("../"):
        raise ValueError("relationship escapes the package")
    return target


def _package(path, errors, warnings):
    roots, relationships, content_types, names = {}, {}, {}, set()
    try:
        with ZipFile(path) as file:
            raw_names = [item.filename for item in file.infolist() if not item.is_dir()]
            names = set(raw_names)
            if len(names) != len(raw_names):
                errors.append("PPTX contains duplicate package part names")
            if any(name.startswith("/") or "\\" in name or posixpath.normpath(name) != name
                   or name.startswith("../") for name in names):
                errors.append("PPTX contains invalid package part names")
            damaged = file.testzip()
            if damaged is not None:
                errors.append(f"PPTX archive checksum failed in {damaged}")
            def parse_part(name):
                try:
                    root = ET.fromstring(file.read(name))
                    roots[name] = root
                    if any("\ufffd" in value for value in root.itertext()) or any(
                            "\ufffd" in value for elem in root.iter() for value in elem.attrib.values()):
                        errors.append(f"{name}: XML contains a replacement character")
                except ET.ParseError:
                    errors.append(f"{name}: invalid XML")

            xml_names = {name for name in names if name.lower().endswith((".xml", ".rels", ".svg", ".vml"))}
            for name in sorted(xml_names):
                parse_part(name)
            content_types = _content_types(names, roots.get("[Content_Types].xml"), errors)
            for name, mime in sorted(content_types.items()):
                if name not in xml_names and (mime.endswith("+xml") or mime == "application/xml"):
                    parse_part(name)
    except (BadZipFile, OSError, NotImplementedError, RuntimeError, ValueError, zlib.error) as exc:
        errors.append(f"PPTX unreadable: {type(exc).__name__}")
        return names, roots, relationships, content_types

    relationships = _relationships(names, roots, errors)
    for name, root in roots.items():
        if name.endswith(".rels") or name == "[Content_Types].xml":
            continue
        known = relationships.get(name, {})
        for element in root.iter():
            for key, value in element.attrib.items():
                if (key.startswith("{" + R + "}") or
                        key.startswith("{http://purl.oclc.org/ooxml/officeDocument/relationships}")) and value not in known:
                    errors.append(f"{name}: dangling relationship {value}")
    return names, roots, relationships, content_types


def _content_types(names, root, errors):
    if root is None or root.tag != f"{{{CT}}}Types":
        errors.append("PPTX content type registry is missing or invalid")
        return {}
    defaults, overrides = {}, {}
    for node in root:
        mime = node.get("ContentType")
        if node.tag == f"{{{CT}}}Default":
            key = node.get("Extension", "").lower()
            if not key or key in defaults or not mime:
                errors.append("PPTX invalid or duplicate content type default")
            defaults[key] = mime
        elif node.tag == f"{{{CT}}}Override":
            raw = node.get("PartName", "")
            key = unquote(raw[1:]) if raw.startswith("/") else ""
            if not key or key in overrides or key not in names or not mime:
                errors.append(f"PPTX content type override has no unique part: {raw}")
            overrides[key] = mime
        else:
            errors.append("PPTX unrecognized content type declaration")
    types = {}
    for name in sorted(names - {"[Content_Types].xml"}):
        mime = overrides.get(name, defaults.get(name.rsplit(".", 1)[-1].lower()))
        if mime is None:
            errors.append(f"{name}: unregistered content type")
        elif name.endswith(".rels") and mime != "application/vnd.openxmlformats-package.relationships+xml":
            errors.append(f"{name}: relationship part content type is incorrect")
        else:
            types[name] = mime
    return types


def _relationships(names, roots, errors):
    by_owner = {}
    for name, root in roots.items():
        if not name.endswith(".rels"):
            continue
        owner = _owning_part(name)
        if owner is None or owner and owner not in names or root.tag != f"{{{PR}}}Relationships":
            errors.append(f"{name}: invalid relationship owner or XML root")
            continue
        part_rels = by_owner.setdefault(owner, {})
        for rel in root:
            rel_id, rel_type, target = (rel.get(key, "") for key in ("Id", "Type", "Target"))
            if rel.tag != f"{{{PR}}}Relationship" or not all((rel_id, rel_type, target)) or rel_id in part_rels:
                errors.append(f"{name}: invalid or duplicate relationship")
                continue
            mode = rel.get("TargetMode", "Internal")
            if mode == "External":
                part_rels[rel_id] = (rel_type.rsplit("/", 1)[-1], None)
                continue
            try:
                if mode != "Internal":
                    raise ValueError("unknown relationship target mode")
                target_part = _target_part(owner, target)
                if target_part not in names:
                    raise ValueError("missing relationship target")
                part_rels[rel_id] = (rel_type.rsplit("/", 1)[-1], target_part)
            except ValueError as exc:
                errors.append(f"{name}: {rel_id} {exc}")
    return by_owner


def _only_target(rels, owner, kind, errors):
    targets = [target for role, target in rels.get(owner, {}).values() if role == kind and target]
    if len(targets) != 1:
        errors.append(f"{owner or 'package'}: expected one internal {kind} relationship")
        return None
    return targets[0]


def _slide_parts(xml, rels, errors):
    presentation = _only_target(rels, "", "officeDocument", errors)
    root = xml.get(presentation)
    if root is None or root.tag != f"{{{P}}}presentation":
        errors.append("PPTX has no valid presentation XML")
        return []
    relation_ids, value_ids, parts = set(), set(), []
    for element in root.findall("p:sldIdLst/p:sldId", NS):
        relation = element.get(f"{{{R}}}id")
        identifier = element.get("id")
        kind, part = rels.get(presentation, {}).get(relation, (None, None))
        if relation in relation_ids or identifier in value_ids or not identifier or kind != "slide" or not part:
            errors.append("PPTX has an invalid or duplicate slide list entry")
        else:
            parts.append(part)
        relation_ids.add(relation)
        value_ids.add(identifier)
    if not parts or len(parts) != len(set(parts)):
        errors.append("PPTX has an empty or duplicate slide sequence")
    return parts


def _shape_meta(shape):
    marker = shape.find("./*/p:cNvPr", NS)
    return marker.get("name", "unnamed") if marker is not None else "unnamed"


def _boxes(root):
    """Read visible top-level content boxes; masters and decorative groups are separate."""
    if root is None:
        return
    tree = root.find("p:cSld/p:spTree", NS)
    if tree is None:
        return
    for shape in tree:
        kind = shape.tag.rsplit("}", 1)[-1]
        if kind in {"sp", "pic", "graphicFrame", "cxnSp"}:
            yield shape, kind, _shape_meta(shape)


def _generated_text(root, role):
    return " ".join(_paragraph_text(paragraph) for shape, _, name in _boxes(root)
                    if name.startswith("P01|") and name.endswith("|" + role)
                    for paragraph in shape.findall("p:txBody/a:p", NS)).strip()


def _bbox(shape, kind):
    element = shape.find("p:xfrm" if kind == "graphicFrame" else "p:spPr/a:xfrm", NS)
    if element is None:
        return None
    pos = element.find("a:off", NS)
    size = element.find("a:ext", NS)
    if pos is None or size is None:
        return None
    return tuple(int(value) for value in (pos.get("x"), pos.get("y"), size.get("cx"), size.get("cy")))


def _em_width(char):
    if unicodedata.combining(char) or unicodedata.category(char) == "Cf":
        return 0
    if char.isspace():
        return 0.28
    if unicodedata.east_asian_width(char) in {"F", "W"}:
        return 1.0
    if char in "iIl1!|'.,:;":
        return 0.28
    if char in "MW@%&":
        return 0.85
    return 0.64 if char.isupper() else 0.54


def _glyphs(text, font_pt):
    return [(char, _em_width(char) * font_pt * EMU_PER_POINT, font_pt) for char in text]


def _line_metrics(glyphs, capacity, wrapping, default_pt):
    """Wrap on spaces or CJK breaks where possible, then break oversized words."""
    total_lines, max_width, line_points = 0, 0.0, []
    line, line_width, break_index = [], 0.0, 0

    def finish(glyph_line):
        nonlocal total_lines, max_width
        while glyph_line and glyph_line[-1][0].isspace():
            glyph_line = glyph_line[:-1]
        total_lines += 1
        max_width = max(max_width, sum(item[1] for item in glyph_line))
        line_points.append(max((item[2] for item in glyph_line), default=default_pt))

    for glyph in glyphs:
        char, width, _ = glyph
        if char == "\n":
            finish(line)
            line, line_width, break_index = [], 0.0, 0
            continue
        if wrapping and line and width + line_width > capacity:
            split = break_index or len(line)
            finish(line[:split])
            line = [item for item in line[split:] if not item[0].isspace()] if split < len(line) else []
            line_width = sum(item[1] for item in line)
            break_index = 0
        if line or not char.isspace():
            line.append(glyph)
            line_width += width
            if char.isspace() or unicodedata.east_asian_width(char) in {"F", "W"}:
                break_index = len(line)
    finish(line)
    return total_lines, max_width, line_points


def text_fits(text, width, height, font_pt, insets=(0, 0, 0, 0)):
    """Estimate text fit from explicit line geometry independently of any font renderer."""
    left, top, right, bottom = insets
    available_width, available_height = width - left - right, height - top - bottom
    if min(available_width, available_height) <= 0:
        return False
    _, longest, points = _line_metrics(_glyphs(text, font_pt), available_width, True, font_pt)
    return longest <= available_width * 1.03 and sum(points) * 1.15 * EMU_PER_POINT <= available_height * 1.05


def _paragraph_text(paragraph):
    parts = []
    for node in paragraph:
        if node.tag in {f"{{{A}}}r", f"{{{A}}}fld"}:
            parts.append(node.findtext("a:t", default="", namespaces=NS))
        elif node.tag == f"{{{A}}}br":
            parts.append("\n")
    return "".join(parts)


def _paragraph_metrics(paragraph, width, wrapping, default_pt):
    properties = paragraph.find("a:pPr", NS)
    if properties is not None:
        font = properties.find("a:defRPr", NS)
        if font is not None and font.get("sz"):
            default_pt = int(font.get("sz")) / 100
        width -= max(0, int(properties.get("marL", "0"))) + max(0, int(properties.get("marR", "0")))
    glyphs = []
    for run in paragraph:
        if run.tag == f"{{{A}}}br":
            glyphs.append(("\n", 0, default_pt))
        elif run.tag in {f"{{{A}}}r", f"{{{A}}}fld"}:
            style = run.find("a:rPr", NS)
            font_pt = int(style.get("sz")) / 100 if style is not None and style.get("sz") else default_pt
            glyphs.extend(_glyphs(run.findtext("a:t", default="", namespaces=NS), font_pt))
    lines, longest, points = _line_metrics(glyphs, max(1, width), wrapping, default_pt)
    height = sum(points) * EMU_PER_POINT * 1.15
    if properties is not None:
        exact = properties.find("a:lnSpc/a:spcPts", NS)
        percent = properties.find("a:lnSpc/a:spcPct", NS)
        if exact is not None:
            height = lines * int(exact.get("val")) * EMU_PER_POINT / 100
        elif percent is not None:
            height = sum(points) * EMU_PER_POINT * max(1.0, int(percent.get("val")) / 100000)
        for key in ("spcBef", "spcAft"):
            points = properties.find(f"a:{key}/a:spcPts", NS)
            percent = properties.find(f"a:{key}/a:spcPct", NS)
            if points is not None:
                height += int(points.get("val")) * EMU_PER_POINT / 100
            elif percent is not None:
                height += default_pt * EMU_PER_POINT * int(percent.get("val")) / 100000
    return longest <= width * 1.03, height


def _text_box_fits(body, width, height, size, cell=None):
    if body is None:
        return True
    settings = body.find("a:bodyPr", NS)
    layout = settings.attrib if settings is not None else {}
    margins = cell.attrib if cell is not None else {}
    width -= sum(int(margins.get(key, layout.get(short, 91440))) for key, short in (("marL", "lIns"), ("marR", "rIns")))
    height -= sum(int(margins.get(key, layout.get(short, 45720))) for key, short in (("marT", "tIns"), ("marB", "bIns")))
    if min(width, height) <= 0:
        return False
    wrapping = layout.get("wrap", "square") != "none"
    metrics = [_paragraph_metrics(para, width, wrapping, size) for para in body.findall("a:p", NS)]
    return all(fits for fits, _ in metrics) and sum(required for _, required in metrics) <= height * 1.05


def _table_fits(shape, rect):
    tbl = shape.find(".//a:tbl", NS)
    if tbl is None:
        return None
    widths = [int(col.get("w", "0")) for col in tbl.findall("a:tblGrid/a:gridCol", NS)]
    rows = tbl.findall("a:tr", NS)
    if not widths or not rows or min(widths) <= 0 or abs(sum(widths) - rect[2]) > max(1000, rect[2] * .02):
        return False
    height_total = 0
    for row in rows:
        cells = row.findall("a:tc", NS)
        height = int(row.get("h", "0"))
        height_total += height
        if len(cells) != len(widths) or height <= 0:
            return False
        for index, cell in enumerate(cells):
            if cell.get("hMerge") in {"1", "true"} or cell.get("vMerge") in {"1", "true"}:
                continue
            span = int(cell.get("gridSpan", "1"))
            if span < 1 or index + span > len(widths):
                return False
            if not _text_box_fits(cell.find("a:txBody", NS), sum(widths[index:index + span]),
                                  height, 12, cell.find("a:tcPr", NS)):
                return False
    return height_total <= rect[3] * 1.02


def _overlap(one, two):
    x1, y1, w1, h1 = one
    x2, y2, w2, h2 = two
    width = min(x1 + w1, x2 + w2) - max(x1, x2)
    height = min(y1 + h1, y2 + h2) - max(y1, y2)
    return width > 22500 and height > 22500


def _notes_text(notes):
    if notes is None:
        return []
    lines = []
    for shape, _, _ in _boxes(notes):
        holder = shape.find("./*/p:nvPr/p:ph", NS)
        if holder is not None and holder.get("type") != "body":
            continue
        lines.extend(_paragraph_text(node) for node in shape.findall("p:txBody/a:p", NS))
    return [line.strip() for line in lines if line.strip()]


def _normalized(text):
    return "".join(char for char in unicodedata.normalize("NFKC", text).casefold() if char.isalnum())


def _note_copy_ratio(notes, texts):
    """Compute the share of note characters in lines substantially copied from the slide."""
    sources = [_normalized(text) for text in texts]
    sources = [text for text in sources if len(text) >= 12]
    notes = [_normalized(line) for note in notes for line in re.split(r"[。！？!?;；]|(?<!\d)\.(?!\d)", note)]
    from difflib import SequenceMatcher
    copied = 0
    for note in notes:
        if len(note) < 12:
            continue
        overlap = max((SequenceMatcher(None, note, source, autojunk=False).find_longest_match().size
                       for source in sources), default=0)
        if overlap >= 12 and (overlap / len(note) >= .40 or overlap >= 32):
            copied += overlap
    return round(copied / max(1, sum(map(len, notes))), 4)


def _label_set(texts):
    labels = set()
    for text in texts:
        for figure, number, chinese, chinese_number in LABEL.findall(text):
            kind = figure.casefold() if figure else chinese
            labels.add(("table" if kind.startswith("tab") or kind == "表" else "figure",
                        (number or chinese_number).casefold()))
    return labels


def _slide_details(part, xml, rels, content_types, page_size, errors, warnings, retained=False):
    marked = any(name.startswith("P01|") for _, _, name in _boxes(xml.get(part)))
    local = warnings if retained and not marked else errors
    layout = _only_target(rels, part, "slideLayout", errors)
    master = _only_target(rels, layout, "slideMaster", errors) if layout else None
    notes_part = _only_target(rels, part, "notesSlide", local)
    if notes_part:
        back = _only_target(rels, notes_part, "slide", errors)
        if back != part:
            errors.append(f"{part}: notes refer to a different slide")
        notes_master = _only_target(rels, notes_part, "notesMaster", errors)
    else:
        notes_master = None
    expected = ((part, "slide", "sld"), (layout, "slideLayout", "sldLayout"),
                (master, "slideMaster", "sldMaster"), (notes_part, "notesSlide", "notes"),
                (notes_master, "notesMaster", "notesMaster"))
    for item, kind, root_tag in expected:
        if not item:
            continue
        mime = "application/vnd.openxmlformats-officedocument.presentationml." + kind + "+xml"
        if content_types.get(item) != mime:
            errors.append(f"{item}: incorrect {kind} content type")
        if item not in xml or xml[item].tag != f"{{{P}}}{root_tag}":
            errors.append(f"{item}: incorrect {kind} XML root")
    if layout and master and layout not in [target for role, target in rels.get(master, {}).values() if role == "slideLayout"]:
        errors.append(f"{part}: layout is absent from its master relationships")
    notes = _notes_text(xml.get(notes_part))
    if notes_part and not notes:
        local.append(f"{part}: speaker notes body is empty")

    shape_rects, texts, role_counts = [], [], Counter()
    image_rects, table_rows = {}, {}
    for shape, kind, name in _boxes(xml.get(part)):
        generated = name.startswith("P01|")
        content_text = [_paragraph_text(node) for node in shape.findall("p:txBody/a:p", NS)]
        content_text = [line for line in content_text if line.strip()]
        is_content = bool(content_text or kind == "pic" or shape.find(".//a:tbl", NS) is not None)
        if not is_content:
            continue
        severity = errors if generated or not retained else warnings
        texts.extend(content_text)
        texts.extend(text.text for text in shape.findall(".//a:tbl//a:t", NS) if text.text)
        role = name.rsplit("|", 1)[-1] if generated else kind
        if not generated and kind == "pic":
            role = "image"
        if not generated and kind == "graphicFrame" and shape.find(".//a:tbl", NS) is not None:
            role = "table"
        role_counts[role] += 1
        try:
            rect = _bbox(shape, kind)
            if rect is None:
                if generated:
                    severity.append(f"{part}: {name} missing explicit EMU geometry")
                continue
            x, y, width, height = rect
            if (min(width, height) <= 0 or min(x, y) < 0 or
                    page_size and (x + width > page_size[0] + 100 or y + height > page_size[1] + 100)):
                severity.append(f"{part}: {name} is outside slide bounds")
            shape_rects.append((name, rect, generated))
            fits = _text_box_fits(shape.find("p:txBody", NS), width, height, 28 if role == "title" else 18)
            if content_text and not fits:
                severity.append(f"{part}: {name} estimated text overflow")
            if kind == "graphicFrame" and _table_fits(shape, rect) is False:
                severity.append(f"{part}: {name} native table geometry or cell overflow")
            if generated and role in {"image", "table"}:
                metadata = shape.find("./*/p:cNvPr", NS)
                label = metadata.get("descr", "") if metadata is not None else ""
                if role == "image":
                    image_rects.setdefault(label, []).append(rect)
                else:
                    rows = [[
                        "\n".join(_paragraph_text(paragraph) for paragraph in cell.findall("a:txBody/a:p", NS))
                        for cell in row.findall("a:tc", NS)
                    ] for row in shape.findall(".//a:tbl/a:tr", NS)]
                    table_rows.setdefault(label, []).append(rows)
        except (OverflowError, TypeError, ValueError):
            severity.append(f"{part}: {name} has invalid shape geometry or font metrics")
    for (name1, rect1, gen1), (name2, rect2, gen2) in combinations(shape_rects, 2):
        if _overlap(rect1, rect2):
            severity = errors if gen1 and gen2 or not retained else warnings
            severity.append(f"{part}: overlapping boxes {name1} / {name2}")
    ratio = _note_copy_ratio(notes, texts)
    if ratio >= 0.30:
        local.append(f"{part}: speaker notes copy {ratio:.0%} of their text from the slide")
    return {"part": part, "layout": layout, "master": master, "notes_part": notes_part,
            "notes_master": notes_master, "notes": notes, "labels": _label_set(texts),
            "notes_copy_ratio": ratio, "roles": dict(role_counts), "shape_boxes": len(shape_rects),
            "image_rects": image_rects, "table_rows": table_rows}


def _inside_artifact(output, name):
    if not isinstance(name, str) or not name.strip() or "\0" in name:
        return None
    raw = Path(name)
    if raw.is_absolute() and raw.is_relative_to("/app/output"):
        raw = raw.relative_to("/app/output")
    try:
        path = (output / raw).resolve()
        return path if output in path.parents and path.is_file() else None
    except (OSError, ValueError, RuntimeError):
        return None


def _artifact_values(value, context=False):
    suffixes = {".pptx", ".pdf", ".png", ".json", ".md", ".txt", ".csv", ".tsv"}
    path_keys = {"path", "file", "filename", "file_path", "output_path", "relative_path", "uri",
                 "pptx", "presentation", "pdf", "previews", "slide_plan", "notes_file", "speaker_notes"}
    if isinstance(value, str):
        if context and Path(value).suffix.lower() in suffixes:
            yield value
    elif isinstance(value, list):
        for child in value:
            yield from _artifact_values(child, context)
    elif isinstance(value, dict):
        for key, child in value.items():
            if key in ARTIFACT_GROUPS or key in path_keys or key.endswith(("_path", "_file")):
                yield from _artifact_values(child, True)
            elif context and key not in {"description", "note", "title", "source", "template", "sources"}:
                yield from _artifact_values(child, True)


def contract_artifacts(contract, result):
    """Yield required output path declarations and unresolved artifact fields."""
    if not isinstance(contract, dict):
        return
    for key in sorted(ARTIFACT_GROUPS & contract.keys()):
        group = contract[key]
        if isinstance(group, dict) and any(field in group for field in ("properties", "type", "$ref", "items")):
            continue
        entries = [group]
        if isinstance(group, list):
            entries = group
        elif isinstance(group, dict) and not {"field", "path", "file", "filename"}.intersection(group):
            entries = list(group.values())
        for entry in entries:
            if isinstance(entry, dict):
                if entry.get("required") is False:
                    continue
                field = entry.get("field")
                if isinstance(field, str):
                    paths = list(_artifact_values(result.get(field), True))
                    if not paths:
                        yield None, field
                    for path in paths:
                        yield path, field
                for path in _artifact_values(entry, True):
                    yield path, None
            elif isinstance(entry, str):
                for path in _artifact_values(entry, True):
                    yield path, None


def _read_sidecar(output, name, errors, warnings):
    path = _inside_artifact(output, name)
    if path is None:
        return None
    try:
        data = read_json(path)
        _string_issues(data, name, errors, warnings)
        if not isinstance(data, dict):
            errors.append(f"{name}: expected JSON object")
            return None
        return data
    except (OSError, ValueError, RecursionError):
        errors.append(f"{name}: cannot read strict UTF-8 JSON")
        return None


def _check_companion_files(output, plan, build, errors, warnings):
    map_path = _inside_artifact(output, "evidence_map.json")
    if map_path:
        try:
            exported = read_json(map_path)
            _string_issues(exported, "evidence_map.json", errors, warnings)
            if isinstance(plan, dict) and exported != plan.get("evidence_map"):
                errors.append("Evidence map artifact differs from the saved slide plan")
        except (OSError, ValueError, RecursionError):
            errors.append("evidence_map.json: cannot read strict UTF-8 JSON")
    notes_path = _inside_artifact(output, "speaker_notes.md")
    if notes_path:
        try:
            _string_issues(notes_path.read_text(encoding="utf-8"), "speaker_notes.md", errors, warnings)
        except (OSError, UnicodeError):
            errors.append("speaker_notes.md: cannot read UTF-8 text")
    plan_path = _inside_artifact(output, "slide_plan.json")
    if build.get("plan_sha256") and (plan_path is None or _sha256(plan_path) != build["plan_sha256"]):
        errors.append("Build receipt refers to a different slide plan revision")


def _find_deck(result, build, output):
    names = []
    for key in ("presentation", "pptx", "pptx_path", "deck", "deck_path", "editable_pptx",
                "editable_presentation", "presentation_file"):
        names.extend(_artifact_values(result.get(key), True))
    names.extend(_artifact_values(result.get("artifacts"), True))
    names.extend(_artifact_values(build.get("path"), True))
    for name in names + ["presentation.pptx"]:
        if Path(name).suffix.lower() == ".pptx":
            path = _inside_artifact(output, name)
            if path is not None:
                return path
    decks = sorted(output.glob("*.pptx"))
    return _inside_artifact(output, decks[0].name) if len(decks) == 1 else None


def _check_render(render, deck_path, output, count, result_status, errors, warnings):
    status = render.get("status")
    if status not in {"success", "partial", "failed", "unavailable"}:
        errors.append("Render status is absent or invalid")
        return
    if status != "success" and not render.get("uncertainty"):
        errors.append("Incomplete render has no recorded reason")
    if result_status == "success" and status != "success":
        errors.append("Result claims success without a fully verified real render")
    if render.get("pptx_sha256") and render["pptx_sha256"] != _sha256(deck_path):
        errors.append("Render report refers to a different PPTX revision")
    if render.get("presentation_sha256") and render["presentation_sha256"] != _sha256(deck_path):
        errors.append("Render receipt refers to a different PPTX revision")
    if not render.get("pdf") and not render.get("previews") and status in {"failed", "unavailable"}:
        return
    engine = render.get("engine")
    if engine not in {"libreoffice+pdftoppm", "stdlib_ooxml_pdf+pdftoppm", "stdlib_ooxml_pdf+stdlib_png"}:
        errors.append("Unknown render engine")
        return
    pdf = _inside_artifact(output, "presentation.pdf")
    if render.get("pdf") != "presentation.pdf" or pdf is None:
        errors.append("Missing canonical PDF preview")
    else:
        if _sha256(pdf) != render.get("pdf_sha256"):
            errors.append("Rendered PDF does not match its recorded checksum")
        try:
            if _pdf_count(pdf, engine) != count:
                errors.append("PDF page count differs from PPTX")
        except ValueError as exc:
            errors.append(f"Invalid PDF: {exc}")
    names = [f"previews/slide-{i:03}.png" for i in range(1, count + 1)]
    actual = {path.relative_to(output).as_posix() for path in (output / "previews").glob("slide-*.png")}
    hashes = render.get("preview_sha256")
    if render.get("previews") != names or actual != set(names) or not isinstance(hashes, dict) or set(hashes) != actual:
        errors.append("PNG sequence or checksums incomplete")
    for name in names:
        path = _inside_artifact(output, name)
        if path is None or not _valid_png(path):
            errors.append(f"Missing, invalid or blank PNG: {name}")
        elif not isinstance(hashes, dict) or _sha256(path) != hashes.get(name):
            errors.append(f"PNG checksum mismatch: {name}")
    checks = render.get("checks", {})
    if (render.get("page_count") != count or render.get("expected_page_count") != count
            or not isinstance(checks, dict) or not checks.get("pdf_page_count") or not checks.get("png_page_count")
            or status == "success" and (render.get("uncertainty") or not all(checks.values()))):
        errors.append("Render receipt has inconsistent counts or checks")


def _source_ids(inventory):
    sources = inventory.get("sources", [])
    if isinstance(sources, dict):
        sources = sources.values()
    return {item["source_id"]: item for item in sources if isinstance(item, dict)
            and isinstance(item.get("source_id"), str)}


def _evidence_rows(value):
    if isinstance(value, list):
        for item in value:
            yield from _evidence_rows(item)
    elif isinstance(value, dict):
        if "evidence_id" in value or "source_id" in value and "status" in value:
            yield value
        else:
            for child in value.values():
                yield from _evidence_rows(child)


def _planned_slides(plan):
    slides = plan.get("slides", []) if isinstance(plan, dict) else []
    return [slide for slide in slides if isinstance(slide, dict)] if isinstance(slides, list) else []


def _check_evidence(result, plan, inventory, errors, warnings):
    slides = _planned_slides(plan)
    rows = list(_evidence_rows(plan.get("evidence_map", []))) if isinstance(plan, dict) else []
    exported = list(_evidence_rows(result.get("evidence_map", [])))
    records = rows or exported
    ids, by_slide = {}, {}
    sources = _source_ids(inventory)
    slide_ids = {row.get("slide_id") for row in slides if isinstance(row.get("slide_id"), str)}
    if len(slide_ids) != len(slides):
        errors.append("Slide plan has a duplicate or invalid slide identifier")
    for item in records:
        evidence_id, source_id = item.get("evidence_id"), item.get("source_id")
        slide_id, state = item.get("slide_id"), item.get("status")
        if not isinstance(evidence_id, str) or not evidence_id or evidence_id in ids:
            errors.append("Evidence map has a duplicate or invalid evidence identifier")
            continue
        ids[evidence_id] = item
        if not isinstance(slide_id, str) or (slides and slide_id not in slide_ids):
            errors.append(f"{evidence_id}: unknown slide identifier")
        else:
            by_slide.setdefault(slide_id, []).append(item)
        if not isinstance(state, str) or state not in EVIDENCE_STATES:
            errors.append(f"{evidence_id}: invalid evidence state")
        if state in ("observed_fact", "inference") and (not isinstance(source_id, str) or source_id not in sources):
            errors.append(f"{evidence_id}: evidence lacks a known input source")
        if state in ("observed_fact", "inference") and not item.get("locator"):
            errors.append(f"{evidence_id}: evidence lacks a source locator")
    if rows and exported:
        expected = {item.get("evidence_id"): item for item in rows if isinstance(item.get("evidence_id"), str)}
        for row in exported:
            evidence_id = row.get("evidence_id")
            if (not isinstance(evidence_id, str) or evidence_id not in expected or
                    any(key in row and expected[evidence_id].get(key) != row[key] for key in ("source_id", "slide_id", "status", "locator"))):
                errors.append("Exported evidence conflicts with the slide plan")
        if {item.get("evidence_id") for item in exported if isinstance(item.get("evidence_id"), str)} != set(expected):
            errors.append("Exported evidence coverage differs from the slide plan")
    if not records:
        errors.append("No page-level evidence mapping was provided")
    for slide in slides:
        slide_id = slide.get("slide_id")
        if not isinstance(slide_id, str):
            continue
        links = slide.get("evidence_ids", [])
        if not isinstance(links, list) or not links or any(
                not isinstance(link, str) or link not in ids or ids[link].get("slide_id") != slide_id
                for link in links):
            errors.append(f"{slide_id}: slide plan lacks valid page evidence links")
        elif set(links) != {row["evidence_id"] for row in by_slide[slide_id]}:
            errors.append(f"{slide_id}: slide references differ from the evidence map")
    if result.get("status") == "success" and any(item.get("status") == "unverified_or_missing" for item in records):
        errors.append("Result claims success even though the evidence map has unresolved records")
    return by_slide, len(records)


def _check_sources(result, inventory, errors):
    sources = _source_ids(inventory)
    reported = result.get("sources", [])
    if isinstance(reported, dict):
        reported = list(reported.values())
    if not isinstance(reported, list):
        return
    seen = set()
    for entry in reported:
        if not isinstance(entry, dict):
            continue
        source_id = entry.get("source_id")
        if not isinstance(source_id, str):
            continue
        if source_id in seen or source_id not in sources:
            errors.append("Result sources include a duplicate or unknown source identifier")
            continue
        seen.add(source_id)
        if "sha256" in entry and entry["sha256"] != sources[source_id].get("sha256"):
            errors.append(f"{source_id}: source checksum differs from the inspected input")
    if sources and not reported:
        errors.append("Result omitted inspected source records")


def _check_story(slides, details, by_slide, build, constraints, errors, warnings):
    report_slides = build.get("slides", [])
    report_slides = report_slides if isinstance(report_slides, list) else []
    report_by_slide = {row.get("slide_id"): row for row in report_slides if isinstance(row, dict)
                       and isinstance(row.get("slide_id"), str)}
    details_by_part = {row["part"]: row for row in details}
    visual_limitations = {}
    for item in build.get("uncertainty", []):
        if isinstance(item, dict) and item.get("kind") in {
                "visual_fit", "visual_density", "figure_unavailable", "table_unavailable", "caption_fit"}:
            visual_limitations.setdefault(item.get("slide_id"), []).append(item)
    if slides and not report_slides and len(slides) != len(details):
        errors.append("Actual slide count differs from slide plan")
    for index, slide in enumerate(slides):
        slide_id = slide.get("slide_id")
        if not isinstance(slide_id, str):
            continue
        receipt = report_by_slide.get(slide_id)
        if receipt:
            detail = details_by_part.get(receipt.get("part"))
            if detail is None or any(receipt.get(key) != detail[key] for key in (
                    "part", "layout", "master", "notes_part") if key in receipt):
                errors.append(f"{slide_id}: actual slide, layout, master or notes differs from build record")
                continue
        else:
            detail = details[index] if index < len(details) else None
        if detail is None:
            errors.append(f"{slide_id}: no corresponding editable slide")
            continue
        role_counts = detail["roles"]
        expected_figures = [item for item in slide.get("figures", []) if isinstance(item, dict) and item.get("path")]
        expected_tables = [item for item in slide.get("tables", []) if isinstance(item, dict) and item.get("rows")]
        visual_diagnostics = warnings if visual_limitations.get(slide_id) else errors
        if role_counts.get("image", 0) < len(expected_figures):
            visual_diagnostics.append(f"{slide_id}: slide is missing a planned evidence image")
        if role_counts.get("table", 0) < len(expected_tables):
            visual_diagnostics.append(f"{slide_id}: slide is missing a planned native evidence table")
        for figure in expected_figures:
            label = str(figure.get("label") or "")
            width, height = figure.get("width"), figure.get("height")
            actual = detail["image_rects"].get(label, [])
            if all(type(value) in {int, float} and value > 0 for value in (width, height)) and actual:
                if not any(abs(rect[2] * height / (rect[3] * width) - 1) < .015 for rect in actual if rect[3] > 0):
                    errors.append(f"{slide_id}: {label} image does not preserve the source aspect ratio")
        for table in expected_tables:
            label = str(table.get("label") or "")
            actual = detail["table_rows"].get(label, [])
            valid_rows = isinstance(table["rows"], list) and all(isinstance(row, list) for row in table["rows"])
            if actual and valid_rows:
                expected = [[str(cell).strip() for cell in row] for row in table["rows"]]
                if expected not in actual:
                    errors.append(f"{slide_id}: {label} native table values differ from the slide plan")
        planned_labels = _label_set([str(item.get("label", "")) for item in expected_figures + expected_tables])
        evidence_labels = _label_set([str(row.get("label", "")) + " " + str(row.get("locator", ""))
                                      for row in by_slide.get(slide_id, [])])
        cited_labels = detail["labels"]
        if planned_labels - cited_labels:
            visual_diagnostics.append(f"{slide_id}: planned figure or table label is absent from slide text")
        if cited_labels - (planned_labels | evidence_labels):
            errors.append(f"{slide_id}: slide cites a figure or table absent from its evidence mapping")
        if not detail["notes"]:
            errors.append(f"{slide_id}: planned slide has no editable notes")
        expected_notes = slide.get("notes")
        if isinstance(expected_notes, str) and expected_notes.strip() and (
                _normalized(expected_notes) not in _normalized(" ".join(detail["notes"]))):
            errors.append(f"{slide_id}: notes content differs from the plan")
        spoken = slide.get("seconds")
        if type(spoken) not in {int, float} or spoken < 0:
            errors.append(f"{slide_id}: invalid planned speaking time")
    if isinstance(constraints, dict):
        for key, applies in (
                ("slide_count", lambda cap: len(details) != cap),
                ("min_slides", lambda cap: len(details) < cap),
                ("max_slides", lambda cap: len(details) > cap)):
            limit = constraints.get(key, constraints.get("exact_slides") if key == "slide_count" else None)
            if type(limit) is int and limit > 0 and applies(limit):
                errors.append(f"Actual slide count {len(details)} violates {key} {limit}")
        limit = constraints.get("duration_seconds")
        if type(limit) in {int, float} and limit > 0:
            planned_seconds = sum(slide.get("seconds", 0) for slide in slides
                                  if type(slide.get("seconds")) in {int, float})
            if planned_seconds > limit:
                errors.append(f"Planned speaking time {planned_seconds}s exceeds {limit}s")


def _check_master_registration(xml, rels, presentation, details, errors):
    root = xml[presentation]
    for xpath, kind, key in (("p:sldMasterIdLst/p:sldMasterId", "slideMaster", "master"),
                              ("p:notesMasterIdLst/p:notesMasterId", "notesMaster", "notes_master")):
        declared = set()
        for ref in root.findall(xpath, NS):
            role, target = rels.get(presentation, {}).get(ref.get(f"{{{R}}}id"), (None, None))
            if role == kind and target:
                declared.add(target)
            else:
                errors.append(f"Presentation {kind} registration references an invalid relationship")
        used = {row[key] for row in details if row[key]}
        if used - declared:
            errors.append(f"Presentation has unregistered {kind} parts")


def _template_part_signature(package, part):
    payload = hashlib.sha256(package.read(part)).digest()
    try:
        root = ET.fromstring(package.read(_relationship_part(part)))
    except KeyError:
        return payload, ()
    links = []
    for rel in root:
        target = rel.get("Target", "")
        identity = target
        if rel.get("TargetMode", "Internal") == "Internal":
            target_part = _target_part(part, target)
            identity = (hashlib.sha256(package.read(target_part)).digest(), urlsplit(target).fragment)
        links.append((rel.get("Id"), rel.get("Type"), identity))
    return payload, tuple(sorted(links, key=lambda item: str(item[0])))


def _check_template(template, output_deck, errors, details=(), remapped=False):
    try:
        with ZipFile(template) as original, ZipFile(output_deck) as output:
            prefixes = ("ppt/slideMasters/", "ppt/slideLayouts/", "ppt/theme/")
            parts = sorted(name for name in original.namelist() if name.startswith(prefixes)
                           and not name.endswith("/"))
            actual = set(output.namelist())
            if remapped:
                signatures = {}
                for name in sorted(actual):
                    if name.startswith(prefixes) and name.endswith(".xml"):
                        signatures.setdefault(_template_part_signature(output, name), set()).add(name)
                matched = set()
                preserved = 0
                for part in parts:
                    if not part.endswith(".xml"):
                        continue
                    matches = signatures.get(_template_part_signature(original, part), set())
                    if matches:
                        matched.update(matches)
                        preserved += 1
                    else:
                        errors.append(f"Imported template has no equivalent part and relationship targets for {part}")
                if any(row["master"] not in matched or row["layout"] not in matched
                       for row in details if row["generated"]):
                    errors.append("Adapted slides do not inherit the requested template's master and layout")
                return preserved
            preserved = 0
            for name in parts:
                if name in actual and original.read(name) == output.read(name):
                    preserved += 1
                else:
                    errors.append(f"Template inheritance changed or omitted {name}")
            return preserved
    except (OSError, BadZipFile, RuntimeError, KeyError, ValueError, ET.ParseError):
        errors.append("Original template could not be checked against the output package")
        return 0


def _template_paths(inventory, build):
    root = Path(inventory.get("input_dir") or "/input").resolve()
    template = build.get("template", {})
    template = template if isinstance(template, dict) else {"path": template}
    return (
        _inside_artifact(root, inventory.get("template_path") or template.get("input_path") or template.get("path")),
        _inside_artifact(root, inventory.get("starter_path") or template.get("starter_path")),
    )


def _page_size(xml, presentation, errors):
    root = xml.get(presentation)
    element = root.find("p:sldSz", NS) if root is not None else None
    try:
        size = (int(element.get("cx")), int(element.get("cy"))) if element is not None else ()
        if size and min(size) > 0:
            return size
    except (TypeError, ValueError):
        pass
    errors.append("Presentation lacks a valid EMU slide size")
    return None


def verify_run(result_path, inventory, plan=None):
    """Check the final saved JSON and the real editable and render artifacts."""
    result_path = Path(result_path).resolve()
    output = result_path.parent
    errors, warnings = [], []
    metrics = {"slides": 0, "notes_slides": 0, "native_tables": 0, "images": 0,
               "shape_boxes": 0, "evidence_records": 0, "preserved_template_parts": 0,
               "max_notes_copy_ratio": 0.0}
    report = {"ok": False, "errors": errors, "warnings": warnings, "metrics": metrics}
    try:
        result = read_json(result_path)
    except (OSError, ValueError, RecursionError):
        errors.append("result.json is missing or is not strict UTF-8 JSON")
        return report
    if not isinstance(result, dict):
        errors.append("result.json must contain an object")
        return report
    _string_issues(result, "$", errors, warnings)
    expected_case = inventory.get("case_id")
    if not isinstance(expected_case, (str, int)) or not _json_equal(result.get("case_id"), expected_case):
        errors.append("result.json case_id is missing or differs from input")
    status = result.get("status")
    if status not in ("success", "partial", "failed"):
        errors.append("result.json status must be success, partial or failed")
    for field in ("sources", "uncertainty", "change_records"):
        if field not in result:
            errors.append(f"result.json is missing {field}")
        elif not isinstance(result[field], (list, dict, str)):
            errors.append(f"result.json {field} must contain structured records or text")
    if status in ("partial", "failed") and not result.get("uncertainty"):
        errors.append("Incomplete result must describe its limitations in uncertainty")
    contract = inventory.get("output_contract", {})
    errors.extend(contract_errors(result, contract))
    for path, field in contract_artifacts(contract, result):
        if path is None or _inside_artifact(output, path) is None:
            errors.append(f"Required contract artifact is absent: {field or path}")
    for key, value in result.items():
        if key in {"sources", "uncertainty", "change_records", "evidence_map", "evidence", "template"}:
            continue
        if key in {"presentation", "build_report"} and isinstance(value, dict):
            paths = _artifact_values(value.get("path"), True)
        elif key in {"editable_pptx", "editable_deck", "output_pptx", "deck", "build_report"}:
            paths = _artifact_values(value, True)
        else:
            paths = _artifact_values({key: value})
        for name in set(paths):
            if _inside_artifact(output, name) is None:
                errors.append(f"Missing or out-of-directory output artifact: {name}")
    _check_sources(result, inventory, errors)
    if plan is None:
        plan_name = result.get("slide_plan")
        if not isinstance(plan_name, str):
            plan_name = "slide_plan.json"
        plan = _read_sidecar(output, plan_name, errors, warnings)
    else:
        _string_issues(plan, "slide plan", errors, warnings)
    by_slide, metrics["evidence_records"] = _check_evidence(result, plan, inventory, errors, warnings)
    build_receipt = _read_sidecar(output, "build_report.json", errors, warnings)
    presentation = result.get("presentation")
    build = build_receipt or (presentation if isinstance(presentation, dict) else {})
    _check_companion_files(output, plan, build, errors, warnings)
    render_receipt = _read_sidecar(output, "render_report.json", errors, warnings)
    result_render = result.get("render_report")
    render = render_receipt or (result_render if isinstance(result_render, dict) else None)
    if render_receipt and isinstance(result_render, dict):
        for key in ("status", "pdf", "previews", "page_count", "pptx_sha256", "presentation_sha256",
                    "engine", "pdf_sha256", "preview_sha256"):
            if key in result_render and result_render[key] != render_receipt.get(key):
                errors.append(f"Result render field {key} differs from the saved render receipt")
    if status == "success" and (result.get("uncertainty") or inventory.get("uncertainty") or
                                build.get("uncertainty") or isinstance(plan, dict) and plan.get("uncertainty") or
                                isinstance(render, dict) and render.get("uncertainty")):
        errors.append("Result claims success with unresolved uncertainty")
    deck = _find_deck(result, build, output)
    if deck is None:
        errors.append("Editable presentation artifact is missing")
        return report
    if build.get("sha256") and build["sha256"] != _sha256(deck):
        errors.append("Build record refers to a different PPTX revision")
    if isinstance(presentation, dict) and presentation.get("sha256") and presentation["sha256"] != _sha256(deck):
        errors.append("Result presentation checksum differs from the actual PPTX")
    _, xml, rels, content_types = _package(deck, errors, warnings)
    slide_parts = _slide_parts(xml, rels, errors)
    details = []
    if slide_parts:
        presentation_part = _only_target(rels, "", "officeDocument", errors)
        page_size = _page_size(xml, presentation_part, errors)
        mode = str(build.get("mode", "")).lower()
        starter = "adapt" in mode or "edit" in mode or "starter" in mode
        for part in slide_parts:
            generated = any(name.startswith("P01|") for _, _, name in _boxes(xml.get(part)))
            retained = starter or not generated and bool(build.get("retained_slides"))
            detail = _slide_details(part, xml, rels, content_types, page_size, errors, warnings, retained)
            details.append(dict(detail, generated=generated))
        _check_master_registration(xml, rels, presentation_part, details, errors)
        metrics.update(
            slides=len(details), notes_slides=sum(bool(row["notes"]) for row in details),
            shape_boxes=sum(row["shape_boxes"] for row in details),
            native_tables=sum(row["roles"].get("table", 0) for row in details),
            images=sum(row["roles"].get("image", 0) for row in details),
            max_notes_copy_ratio=max((row["notes_copy_ratio"] for row in details), default=0.0),
        )
        _check_story(_planned_slides(plan), details, by_slide, build, inventory.get("constraints"), errors, warnings)
    template, starter = _template_paths(inventory, build)
    if starter:
        metrics["preserved_template_parts"] += _check_template(starter, deck, errors)
    if template and starter != template:
        size_mismatch = any(isinstance(item, dict) and item.get("kind") == "template_size_mismatch"
                            for item in build.get("uncertainty", []))
        if starter and size_mismatch:
            warnings.append("Template slide size differs from the starting presentation")
        else:
            metrics["preserved_template_parts"] += _check_template(template, deck, errors, details,
                                                                  remapped=starter is not None)
    if isinstance(render, dict):
        try:
            _check_render(render, deck, output, metrics["slides"], status, errors, warnings)
        except (OSError, TypeError, ValueError):
            errors.append("Render report or referenced render artifacts are malformed")
    elif status == "success":
        errors.append("Result claims success without a render report")
    else:
        warnings.append("No render report was recorded")
    report["ok"] = not errors
    return report
