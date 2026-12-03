#!/usr/bin/env python3
"""Check the runtime envelope, declared artifacts and citation diagnostics."""
import argparse
from io import BytesIO
import json
import math
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

sys.dont_write_bytecode = True
CORE = {"case_id", "status", "sources", "uncertainty", "change_records"}
TYPES = {"object": (dict,), "array": (list,), "string": (str,), "integer": (int,),
         "number": (int, float), "boolean": (bool,), "null": (type(None),)}
WRAPPERS = {"schema", "json_schema", "result_schema", "direct_fields", "fields", "required_fields", "required_keys", "output_fields"}
RULES = {"type", "properties", "required", "enum", "const", "allOf", "items", "additionalProperties",
         "minItems", "maxItems", "minLength", "maxLength"}
MANIFEST = {"outputs", "output", "artifacts", "files", "output_files", "deliverables", "artifact_manifest"}
DESCRIPTOR = {"file", "path", "filename", "relative_path", "artifact"}
ATTRIBUTES = {"description", "format", "title", "role", "type", "name", "sha256", "bytes", "mime_type", "media_type", "status", "required"}
MANUSCRIPT = {"manuscript", "revised_manuscript", "revised_draft", "editable_manuscript"}
REFERENCES = {"references", "bibliography", "references_formatted", "reference_list", "formatted_references", "references_clean", "bibtex"}
FILE_ROLES = MANUSCRIPT | REFERENCES | {"citation_audit", "preview", "bibliography_export"}
TEXT = {".md", ".markdown", ".txt", ".tex", ".bib", ".json", ".ris", ".enw", ".cnki",
        ".csv", ".tsv", ".html", ".xml", ".yaml", ".yml", ".svg"}
EXT = TEXT | {".docx", ".odt", ".rtf", ".pdf", ".png", ".jpg", ".xlsx", ".pptx"}
PATH_SUFFIX = re.compile(r"_(?:path|paths|file|files|filename|filenames|artifact|artifacts)$")
GARBLED = re.compile(r"[\x00\ufffd\ud800-\udfff\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]|\(cid:\d+\)", re.I)
ENV = re.compile(r"(?<!\\)\\(begin|end)\{([\w*.-]+)\}")


def within(path, root):
    return path.absolute().is_relative_to(root.absolute()) or path.resolve().is_relative_to(root.resolve())


def safe_work(path):
    if any(within(path, root) for root in (Path("/input"), Path("/app/output"))):
        raise ValueError("work directory overlaps /input or /app/output")
    return path.resolve()


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=2) + "\n")
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def read_json(raw):
    def unique(pairs):
        value = dict(pairs)
        if len(value) != len(pairs):
            raise ValueError("duplicate JSON key")
        return value

    def number(token):
        value = float(token)
        if not math.isfinite(value):
            raise ValueError(f"non-finite JSON number: {token}")
        return value

    return json.loads(raw, object_pairs_hook=unique, parse_constant=number, parse_float=number)


def docx_text(data):
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    lines, locations = [], []
    with ZipFile(BytesIO(data)) as archive:
        for part, owner in (("document", "body"), ("footnotes", "footnote"), ("endnotes", "endnote")):
            path = f"word/{part}.xml"
            if part != "document" and path not in archive.namelist():
                continue
            nodes = ET.fromstring(archive.read(path)).iter(ns + owner)
            for node in nodes:
                if node.get(ns + "type", "normal") != "normal":
                    continue
                note = f"{part}-{node.get(ns + 'id', '')}" if part != "document" else ""
                for i, paragraph in enumerate(node.iter(ns + "p"), 1):
                    fragments = []
                    for item in paragraph.iter():
                        tag = item.tag.removeprefix(ns)
                        if tag == "t":
                            fragments.append(" ".join((item.text or "").splitlines()))
                        elif tag in {"tab", "br"}:
                            fragments.append(" ")
                        elif tag in {"footnoteReference", "endnoteReference"}:
                            fragments.append(f"[^{tag.removesuffix('Reference')}s-{item.get(ns + 'id', '')}]")
                    style = paragraph.find(f"./{ns}pPr/{ns}pStyle")
                    title = style is not None and style.get(ns + "val", "").lower().startswith("heading")
                    prefix = (f"[^{note}]: " if i == 1 else "    ") if note else "# " if title else ""
                    lines.append(prefix + "".join(fragments))
                    locations.append({"part": path, "paragraph": i, "note": note or None})
    return "\n".join(lines), locations


def fenced_lines(text):
    fence = None
    for n, line in enumerate(text.splitlines(keepends=True), 1):
        match = re.match(r"^[ \t]{0,3}(\x60{3,}|~{3,})(.*)$", line.rstrip("\r\n"))
        if match and fence and match[1].startswith(fence[0]) and not match[2].strip():
            fence = None
            yield n, line, True, fence
        else:
            if match and not fence and not (match[1][0] == "\x60" and "\x60" in match[2]):
                fence = match[1], n
            yield n, line, bool(fence), fence


def check_text(text, name, errors):
    if found := GARBLED.search(text):
        line = text.count("\n", 0, found.start()) + 1
        errors.append(f"{name}:{line}: damaged text (U+{ord(found[0][0]):04X} or CID placeholder)")


def load_artifact(path, errors):
    ext = path.suffix.lower()
    if ext == ".docx":
        value, _ = docx_text(path.read_bytes())
    else:
        value = path.read_text(encoding="utf-8-sig")
    check_text(json.dumps(read_json(value), ensure_ascii=False) if ext == ".json" else value, path.name, errors)
    if ext in {".md", ".markdown"}:
        fence = None
        for _, _, _, fence in fenced_lines(value):
            pass
        if fence:
            errors.append(f"{path.name}:{fence[1]}: unclosed Markdown fence")
    if ext == ".tex":
        stack = []
        for n, line in enumerate(value.splitlines(), 1):
            for match in ENV.finditer(re.sub(r"\\verb\*?([^\w\s]).*?\1|(?<!\\)%.*", "", line)):
                action, name = match.groups()
                if stack and stack[-1][0] in {"verbatim", "verbatim*", "lstlisting", "minted"} and (action, name) != ("end", stack[-1][0]):
                    continue
                if action == "begin":
                    stack.append((name, n))
                elif not stack or stack.pop()[0] != name:
                    errors.append(f"{path.name}:{n}: unmatched LaTeX end {{{name}}}")
        errors.extend(f"{path.name}:{n}: unclosed LaTeX environment {{{name}}}" for name, n in stack)
    return value


def equals(left, right):
    if type(left) is not type(right):
        return {type(left), type(right)} == {int, float} and left == right
    if isinstance(left, list):
        return len(left) == len(right) and all(equals(a, b) for a, b in zip(left, right))
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(equals(left[k], right[k]) for k in left)
    return left == right


def fragments(rule, schema=False, direct=False):
    if isinstance(rule, list):
        fields = {}
        for item in rule:
            if isinstance(item, str):
                fields[item] = {}
            elif isinstance(item, dict):
                name = next((item[k] for k in ("name", "field", "key") if isinstance(item.get(k), str)), None)
                if name:
                    fields[name] = item.get("schema", item)
                else:
                    yield from fragments(item)
        rule = {"fields": fields}
    if not isinstance(rule, dict):
        return
    if not direct and (schema or RULES & rule.keys() or "$schema" in rule):
        fields = rule.get("properties") if isinstance(rule.get("properties"), dict) else {}
        required = rule.get("required") if isinstance(rule.get("required"), list) else []
        yield rule, fields, {k for k in required if isinstance(k, str)}
    else:
        fields = rule if direct else {k: v for k, v in rule.items() if k not in WRAPPERS | MANIFEST | {"description", "$id", "$comment"}}
        yield {}, fields, {k for k, v in fields.items() if not isinstance(v, dict) or v.get("required") is not False}
    for key in sorted(rule.keys() & WRAPPERS) if not direct else ():
        yield from fragments(rule[key], key.endswith("schema"), key == "direct_fields")
    if not direct and isinstance(rule.get("allOf"), list):
        for child in rule["allOf"]:
            yield from fragments(child, True)


def contract(value, spec, errors, warnings, path="$", depth=0, required=True):
    if isinstance(spec, str) and spec in TYPES:
        spec = {"type": spec}
    for rule, fields, mandatory in fragments(spec, depth > 0):
        types = rule.get("type", [])
        types = types if isinstance(types, list) else [types]
        if types and all(isinstance(t, str) and t in TYPES for t in types):
            if not any(type(value) in TYPES[t] for t in types):
                (errors if depth <= 1 and required else warnings).append(f"{path}: expected {' / '.join(types)}")
        if "const" in rule and not equals(value, rule["const"]):
            pair = {type(value), type(rule["const"])}
            (errors if bool in pair and pair & {int, float} else warnings).append(f"{path}: value differs from declared const")
        if isinstance(rule.get("enum"), list) and not any(equals(value, item) for item in rule["enum"]):
            warnings.append(f"{path}: value outside declared enum")
        for name, cls in (("Items", list), ("Length", str)):
            if isinstance(value, cls):
                low, high = rule.get("min" + name), rule.get("max" + name)
                if type(low) is int and len(value) < low or type(high) is int and len(value) > high:
                    warnings.append(f"{path}: size {len(value)} outside declared {name.lower()} bounds")
        if isinstance(value, list) and "items" in rule:
            for i, item in enumerate(value):
                contract(item, rule["items"], errors, warnings, f"{path}[{i}]", depth + 1)
        elif isinstance(value, dict):
            (errors if not depth else warnings).extend(f"{path}: missing required field {k}" for k in sorted(mandatory - value.keys()))
            if rule.get("additionalProperties") is False and (extra := value.keys() - fields.keys() - (CORE if not depth else set())):
                warnings.append(f"{path}: review extra fields {' / '.join(sorted(extra))}")
            for key in sorted(fields.keys() & value.keys()):
                contract(value[key], fields[key], errors, warnings, f"{path}.{key}", depth + 1, key in mandatory)


def artifact_values(value, role, explicit=False):
    if isinstance(value, str):
        if explicit or ("\n" not in value and (value.startswith("/app/output/") or Path(value).suffix.lower() in EXT)):
            yield role, value
    elif isinstance(value, list):
        for item in value:
            yield from artifact_values(item, role, explicit)
    elif isinstance(value, dict):
        fields = sorted(value.keys() & DESCRIPTOR)
        if fields:
            for key in fields:
                yield from artifact_values(value[key], str(value.get("role", role)), True)
        elif explicit:
            for key, item in value.items():
                if key not in ATTRIBUTES:
                    yield from artifact_values(item, key, True)


def declared_outputs(case, result, spec):
    contracted = set()
    for _, fields, mandatory in fragments(spec):
        contracted.update(fields.keys() | mandatory)
        for role, rule in fields.items():
            if isinstance(rule, dict) and (role in mandatory or role in result):
                for key in sorted(rule.keys() & DESCRIPTOR):
                    yield from artifact_values(rule[key], role, True)
                if role in FILE_ROLES or PATH_SUFFIX.search(role):
                    yield from artifact_values(rule.get("const"), role)
    for scope in (case, spec if isinstance(spec, dict) else {}, result):
        for role, value in scope.items():
            if role in (MANIFEST - {"files"} if scope is case else MANIFEST):
                yield from artifact_values(value, role, True)
            elif scope is case and role in {"deliverable_path", "deliverable_paths", "output_path", "output_paths"}:
                yield from artifact_values(value, role, True)
            elif scope is result:
                if role in CORE:
                    continue
                if PATH_SUFFIX.sub("", role) in FILE_ROLES or role in contracted and (PATH_SUFFIX.search(role) or isinstance(value, dict)):
                    yield from artifact_values(value, role, bool(PATH_SUFFIX.search(role)))


def output_path(root, name):
    path = (root / name).resolve()
    if not str(name).strip() or not path.is_relative_to(root) or not path.is_file():
        raise ValueError(f"missing output file or path outside output directory: {name}")
    return path


def audit(draft, body, books, warnings):
    from parse_citations_pro import citation_index, collect, library_rows, manuscript_parts, markers

    scan, blocks = manuscript_parts(body, bool(draft and draft.suffix.lower() == ".tex"))
    hits = markers(body, scan)
    cited = {h["line"] for h in hits if h["refs"] and h["kind"] != "nocite"}
    cue = re.compile(r"prior work|previous studies|outperform|significan|研究表明|显著|首次|优于|提高|降低|据报道", re.I)
    gaps = [n for n, line in enumerate(scan.splitlines(), 1) if n not in cited and cue.search(line)]
    if gaps:
        warnings.append(f"CITATION_COVERAGE: review lines {gaps[:24]}")
    numbers = list(dict.fromkeys(ref for h in hits if h["kind"] == "number" for ref in h["refs"]))
    if numbers and numbers != list(range(1, len(numbers) + 1)):
        warnings.append(f"NUMBER_ORDER: noncontinuous first appearances {numbers[:24]}")
    libraries = [({"path": p.name}, library_rows(p, value)) for p, value in books]
    libraries.extend(({"path": draft.name}, library_rows(draft, body[a:b])) for a, b, _ in blocks)
    records = collect(libraries, warnings)
    _, decisions, _, _, findings = citation_index(hits, records)
    for kind, items in findings.items():
        if items:
            warnings.append(f"{kind.upper()}: {len(items)}; {list(items)[:12]}")
    for row in records:
        if not (row["title"] and row["authors"] and row["year"]) or row["raw_doi"] and not row["doi"]:
            warnings.append(f"REFERENCE_FIELDS: {row['path']}:{row['line'] or '?'}: review metadata and DOI")
    if decisions:
        warnings.append(f"IDENTITY_REVIEW: {decisions[:8]}")
    if any(h["kind"] == "author_year" for h in hits):
        warnings.append("AUTHOR_YEAR_REVIEW: verify author lists and suffixes")
    if re.search(r"(?i)(?:\bdoi\s*:\s*|https?://doi\.org/)10\.[^\s]+[.,;。](?:\s|$)", "\n".join(t for _, t in books)):
        warnings.append("REFERENCE_PUNCTUATION: review punctuation at DOI boundaries")
    return {"markers": len(hits), "bibliography_rows": len(records)}


def run(args, errors, warnings):
    root = args.output_dir.resolve()
    case, result = (read_json(path.read_text(encoding="utf-8-sig")) for path in (args.case_json, output_path(root, "result.json")))
    if not isinstance(case, dict) or not isinstance(result, dict):
        raise ValueError("case.json and result.json must be JSON objects")
    check_text(json.dumps(result, ensure_ascii=False), "result.json", errors)
    errors.extend(f"result.json: missing {key}" for key in sorted(CORE - result.keys()))
    cid = case.get("case_id")
    if type(cid) not in (int, str) or not str(cid).strip() or type(result.get("case_id")) is not type(cid) or result.get("case_id") != cid:
        errors.append("result.json: case_id must exactly match input case_id")
    if not isinstance(result.get("status"), str) or not result["status"].strip():
        errors.append("result.json: status needs a nonempty string")
    spec = case.get("output_contract")
    if not isinstance(spec, (dict, list)):
        errors.append("case.json: output_contract needs a JSON object or list")
    contract(result, spec, errors, warnings)
    files = {}
    for role, name in dict.fromkeys(declared_outputs(case, result, spec)):
        try:
            path = output_path(root, name)
            inferred = PATH_SUFFIX.sub("", role)
            if path not in files or inferred in FILE_ROLES:
                files[path] = inferred
        except ValueError as error:
            errors.append(str(error))
    drafts = ([output_path(root, args.manuscript)] if args.manuscript else
              [path for path, role in files.items() if role in MANUSCRIPT] or sorted(p for p in root.glob("revised_manuscript.*") if p.is_file() and p.resolve().is_relative_to(root)))
    refs = ([output_path(root, path) for path in args.refs] if args.refs else
            [path for path, role in files.items() if role in REFERENCES or path.suffix.lower() == ".bib"] or sorted(p for p in root.glob("references_formatted.*") if p.is_file() and p.resolve().is_relative_to(root)))
    texts = {}
    for path in sorted(set(files) | set(drafts) | set(refs)):
        if path.suffix.lower() in TEXT | {".docx"}:
            texts[path] = load_artifact(output_path(root, path), errors)
    draft = drafts[0] if len(drafts) == 1 and drafts[0] in texts else None
    if draft is None:
        warnings.append("TEXT_REVIEW: select an editable manuscript with --manuscript for citation QA")
    return audit(draft, texts.get(draft, ""), [(p, texts[p]) for p in refs if p in texts], warnings)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name, default in (("case-json", "/input/case.json"), ("output-dir", "/app/output"), ("work-dir", "/app/work"), ("manuscript", None)):
        cli.add_argument("--" + name, type=Path, default=default)
    cli.add_argument("--refs", type=Path, action="append", default=[])
    args = cli.parse_args()
    errors, warnings, counts = [], [], {}
    try:
        target = safe_work(args.work_dir) / "verify_report.json"
        if target.is_symlink() or within(target, args.output_dir) or target.resolve() == args.case_json.resolve():
            raise ValueError("verification report overlaps an input, output or symlink")
        try:
            counts = run(args, errors, warnings)
        except (ValueError, OSError, RuntimeError, BadZipFile, ET.ParseError, KeyError) as error:
            errors.append(str(error))
        status = "error" if errors else "success"
        save(target, {"status": status, "ok": not errors, "errors": list(dict.fromkeys(errors)),
                      "warnings": list(dict.fromkeys(warnings)), **counts})
    except (OSError, RuntimeError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    print(f"{status}: {target}")
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
