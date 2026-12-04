#!/usr/bin/env python3
"""Audit manuscript structure, citation identity, and quotations against local inputs."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import Path
import re

from extract_lit_pro import (INPUT, OUTPUT, WORK, anchor, atomic_text, author_names, bibliography,
                             digest_bytes, file_blocks, first_value, heading_name, input_file,
                             json_digest, json_object, json_text, normalized, read_json, work_directory)

DRAFT_SUFFIXES = {".md", ".markdown", ".qmd", ".tex", ".txt"}
DRAFT_PATHS = set("manuscript_path manuscript_file draft_path draft_file intro_related_path introduction_path "
                  "intro_path related_work_path sections_path".split())
DRAFT_CONTENT = set("manuscript manuscript_text draft draft_text intro_related intro_related_text intro introduction "
                    "related_work sections markdown latex".split())
PATH_NAMES = {"path", "file", "file_path", "filename", "artifact_path", "relative_path", "output_path"}
LEDGER_FIELDS = ("sources", "citations", "citation_inventory", "reference_map", "references",
                 "gap_sources", "gap_evidence", "contribution_evidence")
COVERAGE = {
    "background": r"^introduction\b|^background\b|^motivation\b|背景|引言|动机|"
                  r"\b(?:in practice|the task requires|the problem is|depends on)\b|任务要求|面临|例如",
    "related_work": r"related work|prior work|literature review|previous (?:studies|work)|相关工作|文献综述|既有(?:研究|方法)",
    "gap": r"research gap|remaining (?:gap|question)|\bgap\b|(?:has|have|did|do|does) not "
           r"(?:address|cover|test|evaluate)|remains? (?:unresolved|unclear|unexamined)|"
           r"研究空白|未(?:覆盖|检验|验证|评估)|尚未|仍(?:缺少|缺乏|待)",
    "contributions": r"contributions?|\bwe (?:propose|introduce|develop|evaluate|provide|release|compare)\b|"
                     r"贡献|本文(?:提出|构建|评估|实现|报告|给出)",
}
COMPARISON = re.compile(r"\b(?:whereas|unlike|in contrast|both|by comparison|trade[- ]off|"
                        r"compared (?:with|to)|on the other hand)\b|相比|相比之下|与之相对|相较|二者|共同|分别|组(?:合)?比较", re.I)
AXES = re.compile(r"\b(?:data(?:set)?|scale|metric|cost|latency|error|input|output|assumption|"
                  r"annotation|evaluation|scope|constraint|supervision|resource)\w*\b|数据|规模|指标|成本|误差|输入|输出|条件|约束|标注|评价|适用", re.I)
FILLER = re.compile(r"近年来.{0,25}(?:广泛|高度)关注|日益受到.{0,12}关注|随着.{0,22}快速发展|"
                    r"(?:rapidly growing|increasing|considerable|widespread|significant) attention|"
                    r"\b(?:in today's rapidly evolving|plays an increasingly important role)\b", re.I)
TEX_CITE = re.compile(r"(?<!\\)\\(?:cite[a-z]*|parencites?|textcites?|autocites?|footcites?|smartcites?|supercite)\*?"
                      r"((?:\s*(?:\[[^\]\n]*\]\s*)*\{[^{}\n]+\})+)", re.I)
PANDOC_CITE = re.compile(r"(?<![\w/@.])@([\w][\w:./+-]*)(?<![.:/])")
NUMBER_CITE = re.compile(r"\[([0-9]{1,7}(?:\s*[,;，；–—-]\s*[0-9]{1,7})*)\](?![(:\[])")
AUTHOR_YEAR = re.compile(r"^\s*([^0-9,()]+?)\s*[,，]?\s*((?:18|19|20|21)\d{2}[a-z]?)"
                         r"(?:\s*[,，]\s*(?:p{1,2}\.?|ch\.?)\s*\d[\d–-]*)?\s*$", re.I)
NAME_WORD = r"(?:[A-Z][\w'’.-]+|[\u3400-\u9fff]{1,12})"
NARRATIVE = re.compile(rf"(?<!\w)({NAME_WORD}(?:[ \t]+{NAME_WORD}){{0,2}}"
                       rf"(?:[ \t]+(?:et al\.?|and[ \t]+{NAME_WORD})|[ \t]*&[ \t]*{NAME_WORD}|等)?)"
                       r"[ \t]*[（(]((?:18|19|20|21)\d{2}[a-z]?)[）)]")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
REFERENCE_TITLE = re.compile(r"^(?:references|bibliography|参考文献|引用文献)\s*$", re.I)


def clean_lines(body):
    """Preserve line numbers while removing common prose-inert regions."""
    fence, references, latex_bibliography = None, None, False
    for number, raw in enumerate(body.splitlines(), 1):
        line = re.sub(r"^(?: {0,3}> ?)+", "", raw)
        match = FENCE.match(line)
        if match:
            marker, tail = match.groups()
            if fence and marker[0] == fence[0] and len(marker) >= len(fence) and not tail.strip():
                fence = None
            elif not fence and (marker[0] == "~" or "`" not in tail):
                fence = marker
            continue
        if fence:
            continue
        heading = heading_name(line)
        if heading and references is not None and heading[0] <= references:
            references = None
        if heading and REFERENCE_TITLE.fullmatch(heading[1]):
            references = heading[0]
        if re.search(r"\\begin\s*\{thebibliography\}", line):
            latex_bibliography = True
        if latex_bibliography:
            latex_bibliography = not bool(re.search(r"\\end\s*\{thebibliography\}", line))
            continue
        if references is not None or re.search(r"\\(?:bibitem|bibliography)\b", line):
            continue
        line = re.split(r"(?<!\\)(?:\\\\)*%", line, maxsplit=1)[0] if line.lstrip().startswith(("%", "\\")) else line
        line = re.sub(r"(`+)[^`]*\1", "", line)
        yield number, line


def artifact_name(raw, root):
    """Normalize the Harbor alias or an explicit path below the active output root."""
    if not isinstance(raw, str) or not raw.strip() or re.search(r"[\r\n\0]", raw) or "://" in raw:
        raise ValueError("artifact path must be a nonempty local path")
    path = Path(raw)
    if ".." in path.parts:
        raise ValueError(f"artifact path traverses a parent directory: {raw}")
    if path.is_relative_to(OUTPUT):
        path = path.relative_to(OUTPUT)
    elif path.is_absolute():
        if not path.is_relative_to(root):
            path = path.resolve()
            if not path.is_relative_to(root):
                raise ValueError(f"artifact is outside output-dir: {raw}")
        path = path.relative_to(root)
    if not path.parts:
        raise ValueError("artifact path names the output directory")
    return path.as_posix()


def placed_file(name, root):
    path = (root / name).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError(f"expected an existing artifact under output-dir: {name}")
    return path


def document_specs(result, explicit=()):
    def describe(key, value, location):
        if isinstance(value, str):
            path = key in PATH_NAMES | DRAFT_PATHS or (
                not re.search(r"[\r\n]", value) and len(value) < 280
                and Path(value).suffix.lower() in DRAFT_SUFFIXES and not re.search(r"[{}#`]", value)
                and len(value.split()) <= 4
            )
            if path:
                yield "file", location, value
            elif value.strip():
                yield "latex" if key == "latex" or key.endswith("_latex") else "markdown", location, value
        elif isinstance(value, list):
            for i, entry in enumerate(value):
                yield from describe(key, entry, f"{location}[{i}]")
        elif isinstance(value, dict):
            for child, entry in value.items():
                if child in PATH_NAMES | DRAFT_CONTENT | DRAFT_PATHS | {"content", "text", "body"} or child.endswith(("_latex", "_markdown")):
                    yield from describe(child, entry, f"{location}.{child}")

    for key, value in result.items():
        if key in DRAFT_CONTENT | DRAFT_PATHS or key.endswith(("_latex", "_markdown")):
            yield from describe(key, value, f"$.{key}")
    for name in explicit:
        yield "file", "--manuscript", str(name)


def ledger_hash(result):
    return json_digest({name: result[name] for name in LEDGER_FIELDS if name in result})


def manuscript_hashes(documents):
    return sorted({digest_bytes(body.encode("utf-8")) for _, body in documents})


def check_structure(documents, warn):
    coverage = {part: [] for part in COVERAGE}
    comparisons, groups = [], []
    for name, body in documents:
        contexts = {}
        for line, text in clean_lines(body):
            heading = heading_name(text)
            if heading:
                depth, title = heading
                contexts = {level: value for level, value in contexts.items() if level < depth}
                part = next((part for part, signal in COVERAGE.items() if re.search(signal, title, re.I)), None)
                if part:
                    contexts[depth] = part
                elif "related_work" in contexts.values():
                    groups.append({"path": name, "line": line, "heading": title})
                continue
            if not text.strip():
                continue
            location = {"path": name, "line": line}
            for part, signal in COVERAGE.items():
                if (part in contexts.values() or re.search(signal, text, re.I)) and len(coverage[part]) < 12:
                    coverage[part].append(location)
            if COMPARISON.search(text) and AXES.search(text):
                comparisons.append(location)
            for match in FILLER.finditer(text):
                warn("GENERIC_BACKGROUND", location, "Replace a generic opening with a specific condition or problem.",
                     phrase=match[0])
    for part, locations in coverage.items():
        if not locations:
            warn("MISSING_" + part.upper(), {"path": "manuscript"},
                 "No clear passage detected. Review coverage within the requested scope.")
    if coverage["related_work"] and not comparisons:
        warn("REVIEW_COMPARISON", {"path": "manuscript"},
             "Compare routes on a shared axis such as inputs, evaluation, cost, or operating conditions.")
    return {"sections": {key: {"detected": bool(values), "anchors": values} for key, values in coverage.items()},
            "comparison_anchors": comparisons, "related_work_groups": groups}


def numeric_values(raw):
    for part in re.split(r"\s*[,;，；]\s*", raw):
        ends = re.split(r"\s*[-–—]\s*", part)
        if len(ends) == 1:
            yield int(ends[0])
        elif len(ends) == 2 and 0 <= int(ends[1]) - int(ends[0]) <= 150:
            yield from range(int(ends[0]), int(ends[1]) + 1)
        else:
            yield None


def mentions(documents):
    for location, body in documents:
        for line, text in clean_lines(body):
            where = {"path": location, "line": line}
            for match in TEX_CITE.finditer(text):
                for group in re.findall(r"\{([^{}]+)\}", match[1]):
                    for key in re.split(r"\s*[,;]\s*", group.strip()):
                        if key and key != "*":
                            yield {"style": "key", "value": key, "raw": match[0], "location": where}
            for match in PANDOC_CITE.finditer(text):
                yield {"style": "key", "value": match[1], "raw": match[0], "location": where}
            # LaTeX optional arguments are not numbered citations.
            numbered = TEX_CITE.sub("", text)
            for match in NUMBER_CITE.finditer(numbered):
                for number in numeric_values(match[1]):
                    yield {"style": "numeric", "value": number, "raw": match[0], "location": where}
            pairs = [(match[1], match[2], match[0]) for match in NARRATIVE.finditer(text)]
            for group in re.finditer(r"[(（]([^()（）\n]+)[)）]", text):
                for item in re.split(r"[;；]", group[1]):
                    match = AUTHOR_YEAR.fullmatch(item)
                    if match:
                        pairs.append((match[1], match[2], group[0]))
            for author, year, raw in pairs:
                yield {"style": "author_year", "value": {"authors": author.strip(), "year": year.lower()},
                       "raw": raw, "location": where}


def surnames(value):
    if isinstance(value, str):
        value = re.sub(r"\bet al\.?|等$", "", value, flags=re.I).strip(" ,，")
        if re.search(r"\s(?:and|&|与|和)\s|[、;；]", value, re.I):
            value = re.split(r"\s+(?:and|&|与|和)\s+|[、;；]", value, flags=re.I)
        elif re.search(r",\s*\S+", value) and not re.match(r"^[^,]+,\s*(?:[A-Z]\.?(?:\s|$)|[A-Z][a-z]+$)", value):
            value = value.split(",")
    parts = author_names(value)
    return [normalized(part.split(",", 1)[0].strip().split()[-1]) for part in parts if part.strip(" ,{}")]


def author_matches(provided, recorded, strict=False):
    left, right = surnames(provided), surnames(recorded)
    return bool(left and right and left == (right if strict else right[:len(left)]))


def year_matches(provided, recorded):
    return bool(provided and recorded and (provided == recorded
                or (str(provided)[:4] == str(recorded)[:4] and min(len(str(provided)), len(str(recorded))) == 4)))


def compare_metadata(key, claimed, actual, where, warn):
    authors = first_value(claimed, "authors", "author")
    year = first_value(claimed, "year", "publication_year", "citation_year")
    if authors and actual.get("authors") and not author_matches(authors, actual["authors"], strict=isinstance(authors, list)):
        warn("CITATION_AUTHOR_DRIFT", where, f"Author list disagrees with local record for {key}.",
             cite_key=key, observed=authors, expected=actual["authors"])
    if year and actual.get("year") and not year_matches(year, actual["year"]):
        warn("CITATION_YEAR_DRIFT", where, f"Publication year disagrees with local record for {key}.",
             cite_key=key, observed=year, expected=actual["year"])


def local_library(index, root, extra_bib, warn):
    live_bib = defaultdict(list)
    indexed_files = {item["path"]: item.get("sha256") for item in index.get("files", [])}
    bib_paths = {name for name in indexed_files if name.lower().endswith(".bib")}
    paths, output_bib, snapshots, observed = {}, [], {}, {}
    for name in sorted(bib_paths) + list(extra_bib):
        try:
            path = input_file(name, root)
            paths[path.relative_to(root).as_posix()] = path
        except (OSError, ValueError) as error:
            if name in bib_paths:
                warn("INPUT_BIB_UNAVAILABLE", {"path": name}, str(error))
            else:
                output_bib.append(name)
    for name, path in paths.items():
        try:
            data = path.read_bytes()
            for record in bibliography(data.decode("utf-8-sig"), name):
                live_bib[record["cite_key"]].append(record)
            snapshots[name] = digest_bytes(data)
        except (OSError, UnicodeError) as error:
            warn("INPUT_BIB_UNAVAILABLE", {"path": name}, str(error))

    alias, core, records = {}, {}, defaultdict(list)
    for i, card in enumerate(index.get("literature", [])):
        label = card.get("cite_key") or card.get("title") or f"unkeyed record {i + 1}"
        trusted = []
        for row in card.get("records", []):
            key, where = row.get("cite_key"), row["source_anchor"]
            if row["origin"] == "bib":
                matches = [item for item in live_bib.get(key, []) if item["source_anchor"]["path"] == where["path"]]
                if not matches:
                    warn("INDEX_BIB_MISMATCH", where, f"{key!r} occurs in the index but is absent from its current .bib file.")
                for item in matches:
                    compare_metadata(key, row, item, where, warn)
            else:
                try:
                    name = where["path"]
                    if name not in observed:
                        path = input_file(name, root)
                        observed[name] = digest_bytes(path.read_bytes()) if indexed_files.get(name) else None
                        if indexed_files.get(name) != observed[name]:
                            warn("INDEX_SOURCE_CHANGED", {"path": name}, "Rebuild the index to use the revised input.")
                except (ValueError, OSError) as error:
                    warn("INDEX_SOURCE_UNAVAILABLE", where, str(error))
                    continue
                if indexed_files.get(name) == observed[name]:
                    trusted.append(row)
        for key in [card.get("cite_key"), *card.get("aliases", [])]:
            matching = live_bib.get(key, [])
            trusted.extend(matching)
            if key and (matching or any(row.get("cite_key") == key for row in trusted)):
                alias[key] = i
        if trusted:
            records[i].extend(sorted(trusted, key=lambda row: row["origin"] != "bib"))
            if card.get("core"):
                core[i] = label
    for key, rows in live_bib.items():
        if key not in alias:
            if key in index.get("core_keys", []) or any(row.get("core") for row in rows):
                core[key] = key
            alias[key] = key
            records[key].extend(rows)
    for key in index.get("core_keys", []):
        if key not in alias:
            warn("CORE_RECORD_UNAVAILABLE", {"path": "source_index.json"},
                 "A required citation key has no current input record.", cite_key=key)
    for key, rows in live_bib.items():
        for row in rows[1:]:
            compare_metadata(key, row, rows[0], row["source_anchor"], warn)
    for name, actual in snapshots.items():
        expected = indexed_files.get(name)
        if expected and expected != actual:
            warn("INPUT_BIB_CHANGED", {"path": name}, "Local .bib differs from the indexed snapshot.")
    return alias, records, core, output_bib


def inventory(result):
    for field in ("citations", "citation_inventory", "reference_map", "references"):
        value = result.get(field)
        if isinstance(value, list):
            for position, entry in enumerate(value):
                if isinstance(entry, dict):
                    yield entry, {"path": f"$.{field}[{position}]"}
        elif isinstance(value, dict):
            for label, entry in value.items():
                location = {"path": f"$.{field}.{label}"}
                if label.isascii() and label.isdigit() and len(label) <= 7:
                    if isinstance(entry, str):
                        yield {"cite_key": entry, "citation_number": label}, location
                    elif isinstance(entry, dict):
                        yield {"citation_number": label, **entry}, location
                elif isinstance(entry, dict):
                    yield {"cite_key": label, **entry}, location


def cited_number(row):
    raw = str(first_value(row, "citation_number", "reference_number", "number", "label") or "")
    return int(raw) if re.fullmatch(r"[0-9]{1,7}", raw) else None


def citation_audit(documents, result, alias, records, core, output_bib, out, warn):
    enumeration = defaultdict(set)
    display = {identity: key for key, identity in reversed(list(alias.items()))}
    for identity, rows in records.items():
        for row in rows:
            if row.get("citation_number") is not None:
                enumeration[row["citation_number"]].add(identity)

    def keyed_record(key):
        rows = records[alias[key]]
        return next((row for row in rows if row.get("cite_key") == key), rows[0])

    for row, where in inventory(result):
        key = first_value(row, "cite_key", "citation_key", "key")
        if not isinstance(key, str) or key not in alias:
            warn("INVENTORY_UNKNOWN_CITATION", where, "The citation inventory entry has no matching input key.", cite_key=key)
            continue
        identity = alias[key]
        compare_metadata(key, row, keyed_record(key), where, warn)
        number = cited_number(row)
        if number is not None:
            enumeration[number].add(identity)
    for name in output_bib:
        for row in bibliography(placed_file(artifact_name(name, out), out).read_text(encoding="utf-8-sig"), name):
            key = row["cite_key"]
            if key not in alias:
                warn("OUTPUT_BIB_UNKNOWN_CITATION", row["source_anchor"],
                     f"Delivery bibliography entry {key!r} is absent from the inputs.", cite_key=key)
            else:
                compare_metadata(key, row, keyed_record(key), row["source_anchor"], warn)

    cited, report = set(), []
    for mention in mentions(documents):
        style, value, where = (mention[field] for field in ("style", "value", "location"))
        ids, code, detail = set(), "UNKNOWN_CITATION", "No cited identity found in the input record set."
        if style == "key" and value in alias:
            ids.add(alias[value])
        elif style == "numeric":
            ids = enumeration.get(value, set())
            code, detail = "UNMAPPED_NUMERIC_CITATION", "No explicit input or inventory mapping for this label."
        elif style == "author_year":
            matches = {identity: [row for row in rows if author_matches(value["authors"], row["authors"])]
                       for identity, rows in records.items()}
            ids = {identity for identity, rows in matches.items()
                   if any(year_matches(value["year"], row["year"]) for row in rows)}
            years = sorted({row["year"] for rows in matches.values() for row in rows if row["year"]})
            if not ids and years:
                code, detail = "CITATION_YEAR_DRIFT", f"Matching author names are recorded for {', '.join(years)}."
        if len(ids) == 1:
            identity = next(iter(ids))
            cited.add(identity)
            mention.update(status="matched", cite_key=display.get(identity))
        else:
            if ids:
                code, detail = "AMBIGUOUS_CITATION", "The citation could resolve to more than one input record."
            warn(code, where, detail, citation=value, raw=mention["raw"])
            mention.update(status="ambiguous" if ids else "unresolved")
        report.append(mention)
    absent = [{"cite_key": key, "source_anchor": records[identity][0]["source_anchor"]}
              for identity, key in core.items() if identity not in cited]
    for item in absent:
        warn("MISSING_CORE_CITATION", item["source_anchor"], "A core input work is absent from the manuscript body.",
             cite_key=item["cite_key"])
    return report, absent, cited


LOCATOR = re.compile(r"^(.*?)(?::p([0-9]+)|#page=([0-9]+))?(?::L?([0-9]+)(?:-L?([0-9]+))?)?$", re.I)
QUOTE_KINDS = {"contribution", "paraphrase", "prior_work", "gap", "贡献", "转述", "空白"}


def evidence_rows(value):
    if isinstance(value, list):
        for item in value:
            yield from evidence_rows(item)
    elif isinstance(value, dict):
        if ({"quote", "claim", "cite_key"} & value.keys()) or str(value.get("kind", "")) in QUOTE_KINDS:
            yield value
        else:
            for item in value.values():
                yield from evidence_rows(item)


def evidence_locator(entry):
    locator = entry.get("source_anchor", entry.get("locator", entry.get("anchor", entry.get("source"))))
    at = {key: entry[key] for key in ("path", "line", "end_line", "page", "json_pointer") if key in entry}
    if isinstance(locator, dict):
        at.update(locator)
    elif isinstance(locator, str):
        if "#/" in locator:
            path, pointer = locator.split("#", 1)
            at.update(path=path, json_pointer=pointer)
        elif match := LOCATOR.fullmatch(locator):
            name, page, hash_page, line, end = match.groups()
            at.setdefault("path", name)
            for key, value in (("page", page or hash_page), ("line", line), ("end_line", end)):
                if value is not None:
                    at[key] = int(value)
    if "path" not in at and isinstance(entry.get("source_path"), str):
        at["path"] = entry["source_path"]
    return at


def json_pointer(path, pointer):
    value = read_json(path)
    if pointer and not pointer.startswith("/"):
        raise ValueError("JSON pointer must start with /")
    for token in pointer[1:].split("/") if pointer else ():
        key = token.replace("~1", "/").replace("~0", "~")
        value = value[int(key)] if isinstance(value, list) and key.isdigit() else value[key]
    return value if isinstance(value, str) else json_text(value)


def nearest_match(needle, regions, name, pdf):
    best = (0, "", None)
    height = min(8, len(needle.splitlines()))
    wanted = " ".join(needle.split())[:480]
    for page, start, body in regions:
        lines = body.splitlines()
        for number, line in enumerate(lines):
            snippet = "\n".join(lines[number:number + height]).strip()
            probe = " ".join(snippet.split())[:600]
            if not probe:
                continue
            matcher = SequenceMatcher(None, wanted, probe)
            if matcher.quick_ratio() <= best[0]:
                continue
            if (score := matcher.ratio()) > best[0]:
                best = (score, snippet[:500], anchor(name, start + number, page if pdf else None))
    return {"similarity": round(best[0], 3), "quote": best[1], "source_anchor": best[2]} if best[2] else None


def quotation_regions(path, at, cache, quote):
    pdf = path.suffix.lower() == ".pdf"
    pointer = at.get("json_pointer")
    if pointer is not None:
        pages = [json_pointer(path, pointer)]
    else:
        if path not in cache:
            cache[path] = file_blocks(path)
        pages = cache[path]
    page, line, end = (at.get(key) for key in ("page", "line", "end_line"))
    for value in (page, line, end):
        if value is not None and (type(value) is not int or value < 1):
            raise ValueError("page and line coordinates must be positive integers")
    if page and (not pdf or page > len(pages)):
        raise ValueError("page must identify an existing physical PDF page")
    if end and (not line or end < line):
        raise ValueError("end_line must be at or after line")
    full = [(i, 1, text) for i, text in enumerate(pages, 1)]
    selected = [(i, offset, text) for i, offset, text in full if page is None or i == page]
    if line:
        selected = [(i, line, "".join(text.splitlines(keepends=True)[line - 1:end or line - 1 + len(quote.splitlines())]))
                    for i, _, text in selected]
    return selected, full, pdf


def quote_audit(result, root, index, alias, records, cited, warn):
    checked, cache, bound_gaps = [], {}, set()
    roles = {item["path"]: item["role"] for item in index.get("files", [])}
    seen = set()
    for field in ("sources", "gap_sources", "gap_evidence", "contribution_evidence"):
        for entry in evidence_rows(result.get(field)):
            fingerprint = json_digest(entry)
            if fingerprint in seen:
                continue
            seen.add(fingerprint)
            kind = str(entry.get("kind", ""))
            at = evidence_locator(entry)
            quote = entry.get("quote")
            key = entry.get("cite_key")
            label = {"kind": kind, "claim": entry.get("claim"), "source_anchor": at}
            if not isinstance(quote, str) or not quote.strip():
                if kind in QUOTE_KINDS or "quote" in entry:
                    warn("QUOTE_MISSING", at or {"path": f"$.{field}"}, "The evidence entry lacks a verbatim excerpt.", claim=label["claim"])
                    checked.append({**label, "status": "missing"})
                continue
            quote = quote.replace("\r\n", "\n").replace("\r", "\n")
            try:
                path = input_file(at["path"], root)
                name = path.relative_to(root).as_posix()
                selected, full, pdf = quotation_regions(path, at, cache, quote)
            except (OSError, ValueError, TypeError, KeyError, IndexError, RuntimeError) as error:
                warn("QUOTE_SOURCE_UNAVAILABLE", at or {"path": f"$.{field}"}, str(error), claim=label["claim"])
                checked.append({**label, "status": "unavailable"})
                continue
            found = next((anchor(name, start + text.count("\n", 0, text.index(quote)), page if pdf else None)
                          for page, start, text in selected if quote in text), None)
            identity = alias.get(key) if isinstance(key, str) else None
            linked = True
            if identity is not None:
                locations = [row["source_anchor"] for row in records[identity]
                             if row["source_anchor"]["path"] == name]
                linked = bool(locations) and (not found or any(
                    "end_line" not in span or span.get("page") == found.get("page")
                    and span["line"] <= found["line"] <= span["end_line"] for span in locations
                ))
                if not linked:
                    warn("QUOTE_CITATION_LINK", at, f"Confirm that this excerpt belongs to the cited work {key}.")
            if found:
                checked.append({**label, "status": "matched", "matched_anchor": found})
                if kind in {"gap", "空白"} or field.startswith("gap_"):
                    if linked and identity in cited:
                        bound_gaps.add(key)
            else:
                elsewhere = any(quote in text for _, _, text in full)
                nearest = nearest_match(quote, full if elsewhere else (selected or full), name, pdf)
                code = "QUOTE_LOCATOR_MISMATCH" if elsewhere else "QUOTE_MISMATCH"
                warn(code, at, "Exact excerpt is absent at the declared input location.",
                     claim=label["claim"], quote=quote, nearest=nearest)
                checked.append({**label, "status": "mismatch", "nearest": nearest})
            if kind in {"contribution", "贡献"} and roles.get(name) == "literature":
                warn("CONTRIBUTION_SOURCE_ROLE", at, "Check that the contribution also has an own-paper anchor.")
    return checked, bound_gaps


def audit(args, root, out, work):
    index = json_object(args.index or work / "source_index.json")
    result_path = args.result_json or out / "result.json"
    result = json_object(result_path) if result_path.is_file() or args.result_json else {}
    if args.evidence:
        evidence = read_json(args.evidence)
        if isinstance(evidence, list):
            result["sources"] = evidence
        elif isinstance(evidence, dict):
            result.update({key: evidence[key] for key in LEDGER_FIELDS if key in evidence})
        else:
            raise ValueError("evidence must be a ledger object or sources array")
    if "case_id" in result and json_digest(result["case_id"]) != json_digest(index["case_id"]):
        raise ValueError("result and source index belong to different cases")
    warnings = []

    def warn(code, location, detail, **context):
        warnings.append({"code": code, "location": location, "detail": detail, **context})

    documents, seen_files = [], set()
    for kind, label, value in document_specs(result, args.manuscript):
        if kind == "file":
            if label == "--manuscript" and Path(value).is_absolute() and Path(value).resolve().is_relative_to(work):
                path = Path(value).resolve()
            else:
                path = placed_file(artifact_name(value, out), out)
            if path in seen_files:
                continue
            seen_files.add(path)
            label, value = path.name if path.is_relative_to(work) else path.relative_to(out).as_posix(), path.read_text(encoding="utf-8-sig")
        documents.append((label, value))
    if not documents:
        raise ValueError("no manuscript found; pass --manuscript or supply a manuscript field in result.json")
    coverage = check_structure(documents, warn)
    alias, records, core, output_bib = local_library(index, root, args.bib, warn)
    citations, omitted, cited = citation_audit(documents, result, alias, records, core, output_bib, out, warn)
    quotes, bound_gaps = quote_audit(result, root, index, alias, records, cited, warn)
    if coverage["sections"]["gap"]["detected"] and not bound_gaps:
        warn("REVIEW_GAP_EVIDENCE", {"path": "manuscript"}, "Connect the stated gap to a cited input limitation with an exact excerpt.")
    if coverage["sections"]["contributions"]["detected"] and not any(
        row["status"] == "matched" and row["kind"] in {"contribution", "贡献"} for row in quotes
    ):
        warn("REVIEW_CONTRIBUTION_EVIDENCE", {"path": "manuscript"}, "Link each contribution to a method, artifact, or result in the supplied paper materials.")
    tally = Counter(warning["code"] for warning in warnings)
    return {"case_id": index["case_id"], "status": "review" if warnings else "success",
            "manuscript_sha256": manuscript_hashes(documents), "evidence_sha256": ledger_hash(result),
            "coverage": coverage, "citations": citations, "omitted_core": omitted, "quotes": quotes,
            "gap_keys_with_exact_quotes": sorted(bound_gaps), "warnings": warnings,
            "counts": {"mentions": len(citations), "distinct_cited": len(cited), "omitted_core": len(omitted),
                       "quote_checks": len(quotes), "quote_mismatches": tally["QUOTE_MISMATCH"] + tally["QUOTE_LOCATOR_MISMATCH"],
                       "warnings_by_code": dict(sorted(tally.items()))}}


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, default=INPUT)
    parser.add_argument("--output-dir", type=Path, default=OUTPUT)
    parser.add_argument("--work-dir", type=Path, default=WORK)
    parser.add_argument("--index", "--source-index", type=Path)
    parser.add_argument("--result-json", "--result", type=Path)
    parser.add_argument("--manuscript", action="append", default=[])
    parser.add_argument("--evidence", type=Path, help="optional sources array or supplemental ledger")
    parser.add_argument("--bib", action="append", default=[], help="additional input or explicitly checked delivery .bib")
    args = parser.parse_args()
    try:
        root, out = args.input_dir.resolve(), args.output_dir.resolve()
        work = work_directory(args.work_dir, args.input_dir, args.output_dir)
        report = audit(args, root, out, work)
        where = work / "intro_audit.json"
        atomic_text(where, json_text(report))
    except (OSError, ValueError, RuntimeError, KeyError, TypeError) as error:
        parser.exit(1, f"audit: {error}\n")
    print(f"{where} | {report['counts']['mentions']} citation mention(s) | "
          f"{report['counts']['quote_checks']} quote check(s) | {len(report['warnings'])} warning(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(cli())
