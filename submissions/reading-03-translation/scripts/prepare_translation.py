#!/usr/bin/env python3
"""Extract anchored translation units and optionally save an early partial result."""
import argparse
from collections import Counter
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import unquote, urlsplit
import xml.etree.ElementTree as ET

SUFFIXES = {".pdf", ".md", ".tex", ".txt", ".json", ".xml"}
MATERIALS = set("materials documents document files artifacts attachments sources assets pdf pdfs "
                "pdf_paths input_file input_files input_artifacts material".split())
LOCATORS = ("path", "file", "local_path", "absolute_path", "relative_path", "filepath", "file_path",
            "mount_path", "pdf_path", "pdf_paths", "uri", "url")
BAD_TEXT = re.compile(r"[\x00\uFFFD\uE000-\uF8FF\ud800-\udfff\U000F0000-\U000FFFFD"
                      r"\U00100000-\U0010FFFD]|\(cid:\s*\d+\)", re.I)
FENCE = re.compile(r"^ {0,3}(\x60{3,}|~{3,})(.*)$")
HEADING = re.compile(r"^(?:#{1,6}\s+|\\(?:sub)*section\*?\{|(?:\d+(?:\.\d+)*[. ]+)"
                     r"(?=[A-Z][A-Za-z -]{2,70}$)|(?=(?:Abstract|Introduction|Methods|Results|"
                     r"Discussion|Conclusions?|References|摘要|引言|方法|结果|讨论|结论|参考文献)$))", re.I)
LABEL = re.compile(r"(?:(?<![A-Za-z0-9])(Fig(?:ure)?\.?|Table|Eq(?:uation)?\.?)\s*|([图表式])\s*)"
                   r"(\(?[A-Z]?\d+(?:[.-]\d+)*[a-z]?\)?)", re.I)
NUMBER = r"[+−-]?(?:\d+(?:[,.]\d+)*|\.\d+)(?:[eE][+−-]?\d+)?"
UNIT = (r"(?:°\s?[CF]|[μµu]?[gmLsM]|[kmcnpμµu]?(?:m|g|s|L|Hz|Pa|W|V|A|J|mol)|"
        r"wt\.?\s?%|[%‰]|K|eV|rpm|bpm|min(?:utes?)?|h(?:ours?|rs?)?|"
        r"days?|weeks?|months?|years?|天|小时|分钟|秒)(?:[²³]|[−^-]?\d)?")
TOKENS = re.compile(
    r"(?P<formula>\$\$[\s\S]+?\$\$|(?<!\\)\$(?!\s)[^\n$]+?\$|\\\([\s\S]+?\\\)|\\\[[\s\S]+?\\\]|"
    r"\\begin\{(?P<env>equation\*?|align\*?|gather\*?|multline\*?|eqnarray\*?|displaymath)\}"
    r"[\s\S]+?\\end\{(?P=env)\}|\\(?:label|eqref|ref)\{[^{}]+\})"
    r"|(?P<citation>\\(?:cite[A-Za-z*]*|parencite|textcite|autocite)(?:\[[^\]\n]*\]){0,2}\{[^{}\n]+\}"
    r"|\[\s*\d+(?:\s*[,;–—-]\s*\d+)*\s*\](?!\())"
    r"|(?P<link>(?:https?://|10\.\d{4,9}/)[^\s<>\"{}\x60\]]+)"
    r"|(?P<label>" + LABEL.pattern + r")"
    r"|(?P<number>(?:[≤≥≈≠<>±=]\s*)?(?<![\w/\\])" + NUMBER +
    r"(?:\s*[×x]\s*10(?:\^?\{?[−+-]?\d+\}?|[⁻⁰¹²³⁴⁵⁶⁷⁸⁹]+))?"
    r"(?:[ \u00a0\u202f]*" + UNIT + r"(?:(?:/|·)" + UNIT + r")*(?![A-Za-z]))?)",
    re.I,
)
CUES = {
    "negation": r"\b(?:not|no|never|neither|without|cannot)\b|n['’]t\b|并未|未能|未|没有|不|无|非",
    "restrictive": r"\b(?:only|solely|exclusively|unless|except)\b|仅|只在|只有|除非|除外",
    "tentative": r"\b(?:may|might|could|suggests?|possibly|likely|preliminary)\b|可能|或许|提示|初步|推测",
    "bounds": r"\b(?:at least|at most|up to|more than|less than)\b|至少|至多|最多|超过|低于|不超过|不低于",
}


def read_json(path, raw=None):
    def unique(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError(f"duplicate JSON key {key!r}")
            obj[key] = value
        return obj

    def finite(literal):
        value = float(literal)
        if not math.isfinite(value):
            raise ValueError(f"non-finite JSON number {literal}")
        return value

    text = (raw if raw is not None else path.read_bytes()).decode("utf-8-sig")
    return json.loads(text, object_pairs_hook=unique, parse_constant=finite, parse_float=finite)


def atomic_json(path, value):
    payload = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", errors="backslashreplace", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(payload)
            stream.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def issue(code, detail, **anchor):
    return {"code": code, "detail": detail, **anchor}


def protected(text):
    result = Counter()
    for match in TOKENS.finditer(text):
        kind = match.lastgroup
        raw = match[0]
        if kind == "label":
            label = LABEL.fullmatch(raw)
            group = (label[1] or label[2]).rstrip(".").lower()
            aliases = {"figure": "fig", "图": "fig", "表": "table", "equation": "eq", "式": "eq"}
            key = aliases.get(group, group) + label[3].strip("()").casefold()
        elif kind == "link":
            key = raw.rstrip(".,;:。；，")
            while key.endswith(")") and key.count(")") > key.count("("):
                key = key[:-1]
        else:
            key = re.sub(r"\s+", "", raw) if kind in {"number", "citation"} else raw
            if kind == "number":
                key = key.replace("−", "-").replace("µ", "μ")
        result[kind, key] += 1
    return result


def declarations(value, active=False, explicit=False):
    if isinstance(value, dict):
        if active:
            for key in LOCATORS:
                if key in value:
                    paths = value[key] if isinstance(value[key], list) else [value[key]]
                    for path in paths or [""]:
                        yield path, value.get("source_id") or value.get("id"), True
                    return
            for key in ("filename", "file_name", "name", "display_name", "title"):
                name = value.get(key)
                if isinstance(name, str) and Path(name).suffix.lower() in SUFFIXES:
                    yield name, value.get("source_id"), "/" in name
                    return
        for key, child in value.items():
            if key not in {"output_contract", "rubric", "examples", "example", "expected_output"}:
                yield from declarations(child, active or key in MATERIALS or key in LOCATORS,
                                        key in LOCATORS)
    elif isinstance(value, list):
        for child in value:
            yield from declarations(child, active, explicit)
    elif active and (explicit or isinstance(value, str) and "\n" not in value and
                     Path(value).suffix.lower() in SUFFIXES):
        yield value, None, explicit or "/" in value


def materials(args, case, excluded, issues):
    root = args.input_dir.resolve()
    declared = ([(path, None, True) for path in args.material] if args.material else
                list(declarations(case)))
    if args.input:
        return {args.input.resolve(): None}

    def mounted():
        generated_dirs = {args.work_dir.resolve(), args.output_dir.resolve()} - {root}
        return sorted({p.resolve() for p in root.rglob("*") if p.is_file() and
                       p.suffix.lower() in SUFFIXES and p.resolve() not in excluded and
                       not any(p.resolve().is_relative_to(d) for d in generated_dirs)})

    if not declared:
        return dict.fromkeys(mounted())
    paths = {}
    for locator, identifier, explicit in declared:
        path = None
        if isinstance(locator, str) and locator.strip() and "\x00" not in locator:
            uri = urlsplit(locator)
            if not uri.scheme or uri.scheme == "file" and uri.netloc in {"", "localhost"}:
                local = Path(unquote(uri.path) if uri.scheme else locator)
                candidate = (root / local).resolve()
                if candidate.is_file() and candidate not in excluded:
                    path = candidate
                elif not explicit:
                    matches = [p for p in mounted() if p.name == local.name]
                    if len(matches) > 1:
                        issues.append(issue("material_ambiguous", locator))
                        continue
                    if matches:
                        path = matches[0]
        if path is None:
            issues.append(issue("material_not_found", str(locator)))
        else:
            paths.setdefault(path, identifier if isinstance(identifier, str) and identifier.strip() else None)
    return paths


def blocks(text, anchor):
    """Keep source line order and leave tables and fenced material together."""
    pending = []
    fence = None
    section = ""
    for number, line in enumerate(text.splitlines() + [""], 1):
        marker = FENCE.match(line)
        heading = not fence and HEADING.match(line)
        if not fence and (marker or heading or not line.strip()) and pending:
            first, last = pending[0][0], pending[-1][0]
            yield "\n".join(value for _, value in pending).strip(), {
                **anchor, "line_start": first, "line_end": last, "section": section}
            pending.clear()
        if heading:
            section = line.strip()
            yield section, {**anchor, "line_start": number, "line_end": number, "section": section}
        elif fence or line.strip():
            pending.append((number, line))
            if marker:
                marks, suffix = marker.groups()
                if fence is None:
                    fence = marks
                elif marks[0] == fence[0] and len(marks) >= len(fence) and not suffix.strip():
                    fence = None
    if pending:
        yield "\n".join(value for _, value in pending).strip(), {
            **anchor, "line_start": pending[0][0], "line_end": pending[-1][0], "section": section}


def json_text(value, pointer=""):
    if isinstance(value, dict):
        for key, child in value.items():
            escaped = key.replace("~", "~0").replace("/", "~1")
            yield from json_text(child, pointer + "/" + escaped)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from json_text(child, f"{pointer}/{index}")
    elif value is not None:
        yield str(value) if isinstance(value, str) else json.dumps(value), {"json_pointer": pointer}


def xml_text(element, anchor=None, xpath=""):
    tag = element.tag.rsplit("}", 1)[-1]
    here = {**(anchor or {}), "element": xpath or f"/{tag}[1]"}
    identifier = element.get("id") or element.get("{http://www.w3.org/XML/1998/namespace}id")
    if identifier:
        here["xml_id"] = identifier
    children = list(element)
    if tag in {"p", "title", "td", "th", "label", "mixed-citation", "disp-formula", "tex-math", "math"}:
        yield (ET.tostring(element, encoding="unicode").strip() if tag in {"disp-formula", "math"}
               else "".join(element.itertext()).strip()), here
        return
    if element.text and element.text.strip():
        yield element.text.strip(), here
    counts = Counter()
    for child in children:
        name = child.tag.rsplit("}", 1)[-1]
        counts[name] += 1
        yield from xml_text(child, here, f"{here['element']}/{name}[{counts[name]}]")
        if child.tail and child.tail.strip():
            yield child.tail.strip(), here


def extract(path, raw, args, anchor, issues, deadline):
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        executable = shutil.which("pdftotext")
        if not executable:
            issues.append(issue("pdftotext_unavailable", "Inspect or OCR rendered pages.", **anchor))
            return
        seconds = deadline - time.monotonic()
        if seconds <= 0:
            raise ValueError("shared PDF extraction time budget exhausted")
        first, last = args.pages or (1, None)
        limit = ["-f", str(first), "-l", str(last)] if last else []
        run = subprocess.run([executable, "-enc", "UTF-8", *limit, *(["-layout"] if args.pdf_layout else []), "-", "-"],
                             input=raw, capture_output=True, timeout=seconds, check=True)
        pages = run.stdout.decode("utf-8").split("\f")
        if pages[-1] == "":
            pages.pop()
        for number, page in enumerate(pages, first):
            located = {**anchor, "page": number}
            if not page.strip():
                issues.append(issue("pdf_page_no_text", "Inspect the physical page.", **located))
            yield from blocks(page, located)
        if last and first + len(pages) <= last:
            issues.append(issue("pdf_page_missing", f"Requested physical pages through {last}.", **anchor))
    elif args.pages:
        issues.append(issue("page_scope_not_applicable", "Physical page scope applies to PDFs.", **anchor))
    elif suffix == ".json":
        yield from json_text(read_json(path, raw))
    elif suffix == ".xml":
        yield from xml_text(ET.fromstring(raw))
    elif suffix in SUFFIXES:
        yield from blocks(raw.decode("utf-8-sig"), {})
    else:
        raise ValueError(f"unsupported material extension {suffix}")


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--input", type=Path, help="standalone material")
    mode.add_argument("--case-json", type=Path)
    parser.add_argument("--task-md", type=Path)
    parser.add_argument("--input-dir", type=Path)
    parser.add_argument("--material", type=Path, action="append", default=[], help="explicit case material override")
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--output-dir", "--out-dir", type=Path)
    parser.add_argument("--init-checkpoint", action="store_true")
    parser.add_argument("--pages", metavar="FIRST[-LAST]")
    parser.add_argument("--pdf-layout", action="store_true", help="preserve visual spacing instead of reading order")
    args = parser.parse_args()
    args.case_json = args.case_json or (None if args.input else Path("/input/case.json"))
    args.input_dir = args.input_dir or (args.input or args.case_json).parent
    args.task_md = args.task_md or (args.case_json.with_name("task.md") if args.case_json else None)
    if args.input and (args.output_dir is None or args.work_dir is None or args.material):
        parser.error("standalone mode requires --output-dir and --work-dir and uses only --input")
    args.output_dir = args.output_dir or Path("/app/output")
    args.work_dir = args.work_dir or Path("/app/work")
    if args.pages:
        match = re.fullmatch(r"([1-9]\d*)(?:-([1-9]\d*))?", args.pages)
        if not match or int(match[1]) > int(match[2] or match[1]):
            parser.error("--pages expects a positive page or ascending range")
        args.pages = (int(match[1]), int(match[2] or match[1]))
    return args


def prepare(args):
    case = read_json(args.case_json) if args.case_json else {"case_id": args.input.stem}
    if not isinstance(case, dict) or type(case.get("case_id")) not in (str, int) or not str(case["case_id"]).strip():
        raise ValueError("case.json must supply a nonempty string or integer case_id")
    issues, sources, units = [], [], []
    if args.task_md:
        try:
            if not args.task_md.read_text(encoding="utf-8-sig").strip():
                raise ValueError("task.md is empty")
        except (OSError, ValueError) as exc:
            issues.append(issue("task_unreadable", str(exc)))
    index, result = args.work_dir / "source_units.json", args.output_dir / "result.json"
    inputs = {p.resolve() for p in (args.case_json, args.task_md) if p}
    paths = materials(args, case, inputs, issues)
    if {index.resolve(), result.resolve()} & (inputs | paths.keys()):
        raise ValueError("an output would overwrite a material, the case or task")
    if not paths and not any(item["code"].startswith("material_") for item in issues):
        issues.append(issue("material_not_found", "No mounted supported material found."))
    prepared = {"case_id": case["case_id"], "sources": sources, "units": units, "issues": issues,
                "physical_page_scope": args.pages, "term_candidates": []}
    checkpoint = {"case_id": case["case_id"], "status": "partial", "sources": sources,
                  "uncertainty": [], "change_records": [{"action": "prepare", "phase": "pending"}]}
    create = args.init_checkpoint and not result.exists()
    if create:
        checkpoint["uncertainty"] = [*issues, issue("translation_pending", "Extraction and translation are pending.")]
        atomic_json(result, checkpoint)
    deadline, terms = time.monotonic() + 70, Counter()
    used_ids = {identifier for identifier in paths.values() if identifier}
    for index_number, (path, identifier) in enumerate(paths.items(), 1):
        generated = f"S{index_number:02d}"
        while generated in used_ids:
            generated = "S" + generated
        source_id, prefix = identifier or generated, f"S{index_number:02d}"
        anchor = {"source_id": source_id}
        count = 0
        try:
            raw = path.read_bytes()
            if any(s["source_id"] == source_id for s in sources):
                raise ValueError("duplicate declared source_id")
            sources.append({**anchor, "path": str(path), "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()})
            for text, location in extract(path, raw, args, anchor, issues, deadline):
                if not text.strip():
                    continue
                count += 1
                unit_id = f"{prefix}-U{count:04d}"
                if BAD_TEXT.search(text):
                    issues.append(issue("source_text_suspect", "Inspect original glyphs.", unit_id=unit_id, **anchor))
                terms.update(word.casefold() for word in re.findall(r"\b[A-Za-z][A-Za-z-]{4,}\b", text))
                units.append({"unit_id": unit_id, **anchor, "anchor": location, "source_text": text,
                              "protected": [{"kind": kind, "token": token, "count": n}
                                            for (kind, token), n in protected(text).items()]})
        except (OSError, ValueError, ET.ParseError, subprocess.SubprocessError) as exc:
            issues.append(issue("material_unreadable", str(exc), path=str(path), **anchor))
        if not count:
            issues.append(issue("source_empty", "No usable units were extracted.", **anchor))
    stop = set("about after also among before between could first found however other should since their there these those through using where which while would".split())
    prepared["term_candidates"] = [{"term": term, "count": n} for term, n in terms.most_common()
                                   if n > 1 and term not in stop][:40]
    atomic_json(index, prepared)
    if create:
        checkpoint["change_records"][0].update(phase="extracted", unit_count=len(units))
        checkpoint["uncertainty"] = [*issues, issue("translation_pending", "Translation and review are pending.")]
        atomic_json(result, checkpoint)
    print(f"{len(sources)} source(s), {len(units)} unit(s), {len(issues)} issue(s): {index}")
    return 0 if units else 1


if __name__ == "__main__":
    try:
        sys.exit(prepare(cli()))
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
