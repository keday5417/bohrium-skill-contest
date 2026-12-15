"""Read table cells faithfully, preserve source versions, and interpret case contracts."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
from pathlib import Path
import re
import unicodedata
import zipfile
import xml.etree.ElementTree as ET
import posixpath


IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}\Z")
TABLE_FORMATS = {".csv", ".tsv", ".json", ".xlsx"}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def distinct_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"Repeated JSON key {key!r}")
        obj[key] = value
    return obj


def read_json(path):
    def invalid(value):
        raise ValueError(f"Nonfinite JSON value {value!r} in {path}")
    return json.loads(Path(path).read_text(encoding="utf-8-sig"),
                      object_pairs_hook=distinct_object, parse_constant=invalid)


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def write_json(path, value):
    Path(path).write_bytes(json_bytes(value))


def identifier(value, field):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValueError(f"{field} must be 1–80 ASCII identifier characters")
    return value


def artifact(folder, name):
    if not isinstance(name, str) or not name:
        raise ValueError("Missing relative artifact path")
    base = Path(folder).resolve()
    path = (base / name).resolve()
    if Path(name).is_absolute() or not path.is_relative_to(base) or path == base:
        raise ValueError(f"Artifact path leaves output directory: {name}")
    return path


def resolve_input(value, base, fallback=None):
    path = Path(value)
    if not path.is_absolute():
        path = Path(base) / path
        if not path.is_file() and fallback is not None:
            path = Path(fallback) / value
    if not path.is_file():
        raise ValueError(f"Input file does not exist: {value}")
    return path.resolve()


def check_text(text, location):
    for char in text:
        value = ord(char)
        if char == "\ufffd" or unicodedata.category(char) == "Co" or (
                value < 32 and char not in "\t\r\n") or value in (0xfffe, 0xffff):
            raise ValueError(f"Unsupported display character U+{value:04X} in {location}")


def cell(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)) and math.isfinite(value):
        return str(value)
    raise ValueError("Table cells must be strings, finite numbers, booleans, or null")


def workbook_table(raw, sheet):
    """Read cached cell strings without applying Excel display formats."""
    with zipfile.ZipFile(io.BytesIO(raw)) as book:
        def xml(name):
            if book.getinfo(name).file_size > 64_000_000:
                raise ValueError(f"Oversized workbook part {name}")
            data = book.read(name)
            if b"<!DOCTYPE" in data.upper():
                raise ValueError("Workbook DTD not allowed")
            return ET.fromstring(data)

        def rich(node):
            return "".join(t.text or "" for t in node.findall("{*}t") + node.findall("{*}r/{*}t"))

        names = set(book.namelist())
        part = "xl/worksheets/sheet1.xml"
        if "xl/workbook.xml" in names:
            sheets = xml("xl/workbook.xml").findall("{*}sheets/{*}sheet")
            selected = next(((i, item) for i, item in enumerate(sheets, 1)
                             if sheet is None or item.get("name") == sheet), None)
            if not selected:
                raise ValueError(f"No matching worksheet {sheet!r}")
            index, item = selected
            sheet = item.get("name")
            part = f"xl/worksheets/sheet{index}.xml"
            rel = "xl/_rels/workbook.xml.rels"
            if rel in names:
                rid = next((v for k, v in item.attrib.items() if k.endswith("}id")), None)
                targets = {r.get("Id"): r.get("Target") for r in xml(rel) if r.get("TargetMode") != "External"}
                part = posixpath.normpath(posixpath.join("xl", targets[rid])).lstrip("/")
                if not part.startswith("xl/worksheets/"):
                    raise ValueError("Expected an internal worksheet")
        elif sheet is not None:
            raise ValueError("Named sheets require workbook metadata")
        shared = [rich(si) for si in xml("xl/sharedStrings.xml")] if "xl/sharedStrings.xml" in names else []
        columns, rows = [], []
        for row in xml(part).findall("{*}sheetData/{*}row"):
            cells = {}
            col = 0
            for c in row.findall("{*}c"):
                if "r" in c.attrib:
                    ref = re.fullmatch(r"([A-Z]{1,3})[1-9]\d*", c.get("r"))
                    if not ref:
                        raise ValueError("Invalid worksheet cell address")
                    col = 0
                    for letter in ref[1]:
                        col = col * 26 + ord(letter) - 64
                else:
                    col += 1
                if col in cells or col > 16384:
                    raise ValueError("Invalid or duplicate worksheet column")
                value = c.findtext("{*}v", "")
                if c.get("t") == "s":
                    if not value.isdecimal() or int(value) >= len(shared):
                        raise ValueError("Invalid shared string index")
                    value = shared[int(value)]
                elif c.get("t") == "inlineStr":
                    value = rich(c.find("{*}is")) if c.find("{*}is") is not None else ""
                check_text(value, c.get("r", part))
                cells[col] = value
            if not any(cells.values()):
                continue
            if not columns:
                columns = [cells.get(i, "") for i in range(1, max(cells)+1)]
            else:
                if any(i > len(columns) and v for i, v in cells.items()):
                    raise ValueError("Worksheet value outside header columns")
                rows.append({key: cells.get(i, "") for i, key in enumerate(columns, 1)})
        return columns, rows, sheet


def read_table(raw, file, suffix, row_key=None, sheet=None):
    if suffix == ".xlsx":
        try:
            columns, rows, sheet = workbook_table(raw, sheet)
        except (zipfile.BadZipFile, RuntimeError, KeyError, ET.ParseError) as exc:
            raise ValueError(f"{file}: invalid workbook: {exc}") from exc
    else:
        text = raw.decode("utf-8-sig")
        check_text(text, file)
    if suffix in (".csv", ".tsv"):
        reader = csv.reader(io.StringIO(text, newline=""), delimiter="\t" if suffix == ".tsv" else ",",
                            strict=True)
        columns = next(reader, [])
        rows = []
        for values in reader:
            if not values:
                continue
            if len(values) != len(columns):
                raise ValueError(f"{file}: row {len(rows) + 1} ending on line {reader.line_num} "
                                 f"has {len(values)} cells for {len(columns)} columns")
            rows.append(dict(zip(columns, values)))
    elif suffix == ".json":
        contents = json.loads(text, parse_int=str, parse_float=str, parse_constant=str,
                              object_pairs_hook=distinct_object)
        if isinstance(contents, dict):
            if row_key is None:
                row_key = next((key for key in ("rows", "records", "data") if key in contents), None)
            contents = contents.get(row_key)
        if not isinstance(contents, list) or not all(isinstance(row, dict) for row in contents):
            raise ValueError(f"{file}: JSON table requires an array of row objects")
        columns = list(dict.fromkeys(key for row in contents for key in row))
        rows = [{name: cell(value) for name, value in row.items()} for row in contents]
    elif suffix != ".xlsx":
        raise ValueError(f"Unsupported source table format for {file}")
    if not columns or any(not name.strip() for name in columns) or len(set(columns)) != len(columns):
        raise ValueError(f"{file}: column names must be nonempty and unique")
    return {"file": file, "columns": columns, "rows": rows, **({"sheet": sheet} if sheet else {})}


def table_bytes(table, suffix, row_key=None):
    rows = table["rows"]
    if suffix == ".json":
        return json_bytes({row_key: rows} if row_key else rows)
    output = io.StringIO(newline="")
    writer = csv.writer(output, delimiter="\t" if suffix == ".tsv" else ",", lineterminator="\r\n")
    writer.writerow(table["columns"])
    writer.writerows([[row.get(name, "") for name in table["columns"]] for row in rows])
    return output.getvalue().encode("utf-8")


def source_entry(folder, source_id, file, raw, role, **info):
    identifier(source_id, "source_id")
    suffix = Path(file).suffix.lower()
    if suffix == ".xlsx" and info.get("format") == ".csv":
        suffix = ".csv"
    relative = f"sources/{source_id}-{sha(raw)[:16]}{suffix}"
    path = artifact(folder, relative)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return {"source_id": source_id, "file": file, "snapshot": relative, "role": role,
            "sha256": sha(raw), "bytes": len(raw), "classification": "observed_fact", **info}


def table_inputs(spec, base, fallback=None):
    sources = spec.get("sources", [])
    if isinstance(sources, dict):
        sources = [dict(value, source_id=key) if isinstance(value, dict)
                   else {"source_id": key, "file": value} for key, value in sources.items()]
    if not isinstance(sources, list):
        raise ValueError("Chart spec sources must be a list or source ID mapping")
    tables, source_bytes = {}, {}
    for src in sources:
        if not isinstance(src, dict):
            raise ValueError("A source needs a source_id, file, and optional format or row_key")
        sid = identifier(src.get("source_id"), "source_id")
        file = src.get("file", src.get("path"))
        if sid in tables or not isinstance(file, str) or not file:
            raise ValueError(f"Repeated source_id or missing file for {sid!r}")
        path = resolve_input(file, base, fallback)
        suffix = "." + str(src["format"]).lstrip(".").lower() if "format" in src else path.suffix.lower()
        raw = path.read_bytes()
        tables[sid] = read_table(raw, file, suffix, src.get("row_key"), src.get("sheet"))
        source_bytes[sid] = (raw, suffix, src.get("row_key"))
    return tables, source_bytes


def snapshot_tables(folder, tables, source_bytes):
    return [source_entry(folder, sid, table["file"], source_bytes[sid][0], "table",
                         format=source_bytes[sid][1], row_key=source_bytes[sid][2],
                         data_rows=len(table["rows"]), columns=table["columns"],
                         **({"sheet": table["sheet"]} if "sheet" in table else {}))
            for sid, table in tables.items()]


def load_snapshots(folder, entries):
    tables, copied = {}, {}
    for entry in entries:
        sid = identifier(entry["source_id"], "source_id")
        if entry.get("classification") != "observed_fact" or entry.get("role") not in (
                "table", "case", "task", "spec", "document"):
            raise ValueError(f"Invalid source classification or role for {sid}")
        if sid in copied:
            raise ValueError(f"Repeated provenance identifier {sid}")
        raw = artifact(folder, entry["snapshot"]).read_bytes()
        if sha(raw) != entry["sha256"] or len(raw) != entry["bytes"]:
            raise ValueError(f"Source snapshot fingerprint differs for {sid}")
        copied[sid] = raw
        if entry["role"] == "table":
            table = read_table(raw, entry["file"], entry["format"], entry.get("row_key"), entry.get("sheet"))
            if entry["data_rows"] != len(table["rows"]) or entry["columns"] != table["columns"]:
                raise ValueError(f"Source inventory differs for {sid}")
            tables[sid] = table
    return tables, copied


def check_entities(spec, tables, texts):
    """Flag exact-token discrepancies for supplied canonical entities; retain the input spelling."""
    def position(sid, offset):
        prefix = texts[sid][:offset]
        location = {"source_id": sid, "line": prefix.rsplit("\f", 1)[-1].count("\n") + 1}
        if "\f" in texts[sid]:
            location["page"] = prefix.count("\f") + 1
        return location

    findings = []
    for item in spec.get("entities", []):
        if not isinstance(item, dict) or not isinstance(item.get("canonical"), str) or not item["canonical"].strip():
            raise ValueError("Entity checks require a nonempty canonical name")
        canonical = item["canonical"]
        mentions = []
        selected = item.get("sources", [])
        for location in selected:
            sid, column = location["source_id"], location["column"]
            if sid not in tables or column not in tables[sid]["columns"]:
                raise ValueError(f"Entity source is absent: {sid}/{column}")
            mentions.extend((row.get(column, ""), {"source_id": sid, "row_index": index, "column": column})
                            for index, row in enumerate(tables[sid]["rows"], 1)
                            if row.get(column, "").strip().casefold() not in ("", "na", "nan", "n/a", "null"))
        for mention in item.get("mentions", []):
            value, location = mention["value"], mention["source_id"]
            if location not in texts or not isinstance(value, str) or not value or value not in texts[location]:
                findings.append({"code": "entity_mention_unlocated", "classification": "unverified_or_missing",
                                 "canonical": canonical, "source_id": location, "mention": value})
            else:
                offset = texts[location].index(value)
                mentions.append((value, position(location, offset)))
        # Identical names and case-only discrepancies can be located automatically in actual text.
        if re.fullmatch(r"[\w.-]+", canonical):
            pattern = re.compile(r"(?<![\w.-])" + re.escape(canonical) + r"(?![\w.-])", re.I)
            for source_id, content in texts.items():
                for found in pattern.finditer(content):
                    if found.group() != canonical:
                        mentions.append((found.group(), position(source_id, found.start())))
        for value, location in mentions:
            if value != canonical:
                finding = {"code": "entity_spelling_conflict", "classification": "unverified_or_missing",
                           "canonical": canonical, "observed": value, "entity_type": item.get("type"), **location}
                if finding not in findings:
                    findings.append(finding)
    return findings


def schema_for(contract):
    if not contract:
        return {}
    if isinstance(contract, list):
        if not all(isinstance(key, str) for key in contract):
            if not all(isinstance(item, dict) and isinstance(item.get("name", item.get("field")), str)
                       for item in contract):
                raise ValueError("Unrecognized output contract field list")
            properties = {item.get("name", item.get("field")): item for item in contract}
            return {"type": "object", "properties": properties,
                    "required": [key for key, value in properties.items() if value.get("required", True)]}
        return {"type": "object", "required": contract}
    if not isinstance(contract, dict):
        raise ValueError("Output contract requires an object or field list")
    if isinstance(contract.get("schema"), (dict, list)):
        return schema_for(contract["schema"])
    if "fields" in contract or "required_fields" in contract:
        fields = contract.get("fields", {})
        schema = schema_for(fields)
        if "required_fields" in contract:
            schema["required"] = contract["required_fields"]
        return schema
    keys = {"type", "required", "properties", "$schema", "$ref", "$defs", "definitions",
            "allOf", "anyOf", "oneOf", "additionalProperties", "minProperties"}
    if keys & contract.keys():
        return contract
    return {"type": "object", "properties": contract,
            "required": [key for key, desc in contract.items()
                         if not isinstance(desc, dict) or desc.get("required", True)]}


def contract_errors(result, contract):
    root = schema_for(contract)
    types = {"object": dict, "array": list, "string": str, "integer": int, "number": (int, float),
             "boolean": bool, "null": type(None)}

    def visit(value, schema, path, depth=0):
        if depth > 65:
            return [f"{path}: recursive schema exceeds supported depth"]
        if schema is False:
            return [f"{path}: disallowed by contract"]
        if not isinstance(schema, dict):
            return []
        problems = []
        ref = schema.get("$ref")
        if ref:
            if not isinstance(ref, str) or not ref.startswith("#/"):
                return [f"{path}: only local contract schema references are supported"]
            resolved = root
            for key in ref[2:].split("/"):
                if not isinstance(resolved, dict) or key.replace("~1", "/").replace("~0", "~") not in resolved:
                    return [f"{path}: unresolved contract reference {ref}"]
                resolved = resolved[key.replace("~1", "/").replace("~0", "~")]
            problems.extend(visit(value, resolved, path, depth + 1))
        expected = schema.get("type")
        if expected:
            options = expected if isinstance(expected, list) else [expected]
            if not any(name in types and isinstance(value, types[name]) and
                       (name not in ("integer", "number") or not isinstance(value, bool)) for name in options):
                return [f"{path}: expected {expected}"]
        def matches(item):
            return type(item) is type(value) and item == value or (
                type(item) in (int, float) and type(value) in (int, float) and item == value)

        if ("enum" in schema and not any(matches(item) for item in schema["enum"])) or (
                "const" in schema and not matches(schema["const"])):
            problems.append(f"{path}: value falls outside the contract")
        if isinstance(value, dict):
            required = schema.get("required", [])
            properties = schema.get("properties", {})
            if isinstance(required, list):
                problems.extend(f"{path}.{key}: required field missing" for key in required if key not in value)
            if len(value) < schema.get("minProperties", 0):
                problems.append(f"{path}: too few properties")
            for key, entry in value.items():
                rule = properties.get(key, schema.get("additionalProperties", True))
                if isinstance(rule, str) and rule in types:
                    rule = {"type": rule}
                problems.extend(visit(entry, rule, f"{path}.{key}", depth + 1))
        elif isinstance(value, list):
            if len(value) < schema.get("minItems", 0) or len(value) > schema.get("maxItems", math.inf):
                problems.append(f"{path}: item count outside the contract")
            if schema.get("uniqueItems") and len({json.dumps(entry, sort_keys=True) for entry in value}) < len(value):
                problems.append(f"{path}: contract requires unique items")
            if "items" in schema:
                for index, entry in enumerate(value):
                    problems.extend(visit(entry, schema["items"], f"{path}[{index}]", depth + 1))
        elif isinstance(value, str):
            if len(value) < schema.get("minLength", 0) or len(value) > schema.get("maxLength", math.inf):
                problems.append(f"{path}: string length outside the contract")
            if schema.get("pattern") and not re.search(schema["pattern"], value):
                problems.append(f"{path}: string does not match the contract pattern")
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            if value < schema.get("minimum", -math.inf) or value > schema.get("maximum", math.inf):
                problems.append(f"{path}: numeric value outside the contract")
        for keyword in ("allOf", "anyOf", "oneOf"):
            if keyword in schema:
                matches = [visit(value, item, path, depth + 1) for item in schema[keyword]]
                if keyword == "allOf":
                    problems.extend(error for bucket in matches for error in bucket)
                elif (keyword == "anyOf" and all(matches)) or (keyword == "oneOf" and matches.count([]) != 1):
                    problems.append(f"{path}: failed {keyword} contract constraint")
        return problems

    return visit(result, root, "result")


def folded(text):
    """Normalize evidence only. Keep numeric signs and ordinary intra-line hyphens."""
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"(?<=[^\W\d_])[-‐\xad][ \t]*\r?\n[ \t]*(?=[^\W\d_])", "", text)
    return " ".join(text.replace("\xad", "").split())


def normalize_spec(spec):
    def rename(obj, key, *aliases):
        for alias in aliases:
            if alias in obj:
                value = obj.pop(alias)
                if key in obj and json.dumps(obj[key], sort_keys=True) != json.dumps(value, sort_keys=True):
                    raise ValueError(f"Conflicting {key} and {alias}")
                obj[key] = value

    rename(spec, "panels", "subplots")
    if isinstance(spec.get("sources"), list):
        for source in spec["sources"]:
            rename(source, "source_id", "source")
    for doc in spec.get("documents", []):
        rename(doc, "source_id", "source")
    for entity in spec.get("entities", []):
        for ref in entity.get("sources", []) + entity.get("mentions", []):
            rename(ref, "source_id", "source")
    for panel in spec.get("panels", []):
        rename(panel, "source_id", "source")
        rename(panel, "series", "traces")
        rename(panel, "error", "error_bars", "ci")
        for axis in ("x", "y"):
            key = axis + "_label"
            rename(panel, key, axis + "label")
            if isinstance(panel.get(axis), str):
                panel[axis] = {"column": panel[axis]}
            if key in panel:
                obj = panel.setdefault(axis, {})
                if "label" in obj and obj["label"] != panel[key]:
                    raise ValueError(f"Conflicting {axis}.label and {key}")
                obj["label"] = panel.pop(key)
    statuses = {"verified": "observed_fact", "observed": "observed_fact", "fact": "observed_fact",
                "inferred": "inference", "derived": "inference", "missing": "unverified_or_missing",
                "unverified": "unverified_or_missing"}
    seen = set()
    for item in spec.get("evidence", []):
        rename(item, "id", "evidence_id")
        rename(item, "source_id", "source")
        rename(item, "excerpt", "quote")
        key = identifier(item.get("id"), "evidence id")
        if key in seen:
            raise ValueError(f"Duplicate evidence id {key}")
        seen.add(key)
        status = item.get("status", "unverified_or_missing").strip().casefold()
        item["status"] = statuses.get(status, status)
        if item["status"] not in statuses.values():
            raise ValueError(f"Unknown evidence status {status}")


def check_quotes(spec, tables, texts):
    for item in spec.get("evidence", []):
        if item["status"] in ("inference", "unverified_or_missing"):
            continue
        if item["status"] != "observed_fact":
            raise ValueError("Invalid evidence status")
        sid, locator, quote = item.get("source_id"), item.get("locator", ""), item.get("excerpt")
        if sid in tables:
            table = tables[sid]
            match = re.fullmatch(r"(header|row ([1-9]\d*)), col (.+)", locator, re.S)
            if match and match[3] in table["columns"]:
                if match[1] == "header":
                    value = match[3]
                elif int(match[2]) <= len(table["rows"]):
                    value = table["rows"][int(match[2])-1].get(match[3])
                else:
                    value = None
                if isinstance(quote, str) and quote and quote == value:
                    continue
        elif sid in texts and isinstance(quote, str) and folded(quote):
            match = re.fullmatch(r"(?:p\. (\d+), )?line (\d+)(?:-(\d+))?", locator)
            if match:
                pages = texts[sid].split("\f")
                page, start, end = int(match[1] or 1), int(match[2]), int(match[3] or match[2])
                lines = pages[page-1].splitlines() if 1 <= page <= len(pages) else []
                if 1 <= start <= end <= min(start + 2, len(lines)):
                    window = folded("\n".join(lines[start-1:end]))
                    needle = folded(quote)
                    left = r"(?<![\d.+−-])" if needle[0].isdigit() else ""
                    right = r"(?!\d|\.\d|[eE][+-]?\d)" if needle[-1].isdigit() else ""
                    if re.search(left + re.escape(needle) + right, window):
                        continue
        raise ValueError(f"Unmatched source quote for evidence {item['id']}")
