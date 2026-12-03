#!/usr/bin/env python3
"""Index citations and preview bibliography formats in a work directory."""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
import re
import sys
import unicodedata
from urllib.parse import unquote
from xml.etree import ElementTree as ET
from zipfile import BadZipFile

sys.dont_write_bytecode = True
from verify_citations_pro import artifact_values, docx_text, fenced_lines, read_json, safe_work, save, within

WORK = ("citation_outline.json", "citation_workbench.md")
TRIAL = ("renumber_plan.json", "draft_renumbered.md")
FINAL = Path("/app/output")
DRAFT_EXT = {".md", ".markdown", ".txt", ".tex", ".docx"}
LIB_EXT = {".bib", ".ris", ".enw", ".cnki"}
STYLES = ("GB/T 7714—2015", "APA 7", "IEEE", "BibTeX")
KEY = r"[\w][\w.:/+\-]*(?<![.:])"
YEAR = r"(?:1[5-9]\d{2}|20\d{2}|21\d{2})[a-z]?"
RANGE = r"\d+(?:[ \t]*[-–—−][ \t]*\d+)?"
NUMBERS = RANGE + r"(?:[ \t]*[,，;；、][ \t]*" + RANGE + r")*"
HEAD = re.compile(r"(?im)^[ \t]*(#{1,6}[ \t]+)?(?:references|bibliography|works cited|参考文献|文献表)[ \t:：#]*$"
                  r"|\\begin\{thebibliography\}(?:\{[^{}\n]*\})?")
ROW = re.compile(r"^[ \t]*(?:[\[［](\d+|@" + KEY + r")[\]］]|(\d+)[.、)])[ \t]*(\S.*)$")
NOTE = re.compile(r"^[ \t]{0,3}\[\^([\w.-]+)\]:[ \t]*")
DOI = re.compile(r"10\.\d{4,9}/[^\s<>\"{}]+", re.I)
NAME = r"[^\W\d_][\w’'\-]*"
AY = re.compile(rf"^\s*([^,，();；]+?)[,，]\s*({YEAR})\b", re.I)
CITE = re.compile(
    rf"(?P<num>[\[［][ \t]*{NUMBERS}[ \t]*[\]］]|(?<=<sup>){NUMBERS}(?=</sup>))"
    rf"|\[(?P<pandoc>[^\[\]\n]*?@{KEY}[^\[\]\n]*)\]"
    r"|\\(?P<command>(?:[a-zA-Z]*[cC]ite[a-zA-Z]*|nocite))\*?(?:[ \t]*\[[^\]\n]*\])*[ \t]*\{(?P<tex>[^{}\n]+)\}"
    rf"|\((?P<ay>[^()\n]*?[,，]\s*{YEAR}\b[^()\n]*)\)"
    rf"|(?<![\w@])(?P<name>{NAME}(?:(?:\s+(?:and|&|和)\s+){NAME}|\s+et al\.|等)?)\s*[\(（](?P<year>{YEAR})[\)）]"
    rf"|\[\^(?P<note>[\w.-]+)\]|(?<![\w@/\\])@(?P<key>{KEY})", re.I)
BIB_HEAD = re.compile(r"@([a-zA-Z]+)\s*([({])")
BIB_TOKEN = re.compile(r'\\.|[{}"#=,()%]|\s+|[^\s\\{}"#=,()%]+')
TAG = re.compile(r"^[ \t]*([A-Z][A-Z0-9])[ \t]{0,3}-[ \t]*(.*)$|^[ \t]*(%[A-Z0-9@+])[ \t]+(.*)$")


REFERENCE = (Path(__file__).resolve().parents[1] / "references/citation_rubric_and_patterns.md").read_text(encoding="utf-8")


def import_table(name):
    table = REFERENCE.split(f"<!-- import-{name} -->")[1].split(f"<!-- /import-{name} -->")[0]
    return [tuple(cell.strip() for cell in line.strip("|").split("|")) for line in table.splitlines()[3:] if line.startswith("|")]


FIELDS = {tag.casefold(): field for field, tags in import_table("fields") for tag in (field, *tags.split())}
KINDS = {tag: kind for kind, tags in import_table("types") for tag in tags.split(" / ")}
LAYOUTS = {kind: tuple(layout.split()) for kind, layout in import_table("layouts")}
BIB_FIELDS = import_table("bib-fields")
PATH_FIELDS = dict(import_table("paths"))


def blank(text):
    return re.sub(r"[^\r\n]", " ", text)


def manuscript_parts(text, tex):
    math = r"(?s:\$\$.*?\$\$)|(?<![\\$])\$(?!\$)[^$\n]+(?<!\\)\$(?!\$)"
    if tex:
        ignore = r"(?s:\\begin\{(verbatim\*?|lstlisting|minted)\}.*?\\end\{\1\})|\\verb\*?([^\w\s])[^\n]*?\2"
        ignore += r"|(?<!\\)%[^\n]*|(?<=\\caption)\s*\[\d+\]|(?<=\\footnote)\s*\[\d+\]|(?s:\\\(.*?\\\)|\\\[.*?\\\])"
        scan = text
    else:
        scan = "".join(blank(line) if covered else line for _, line, covered, _ in fenced_lines(text))
        ignore = r"(?s:<!--.*?-->)|(\x60+)[^\n]*?\1|\[[^\]\n]+\]\([^\n)]*\)|<https?://[^>\n]+>"
    scan = re.sub(ignore + "|" + math, lambda m: blank(m[0]), scan)
    blocks, pieces, cursor = [], [], 0
    for head in HEAD.finditer(scan):
        if head.start() < cursor:
            continue
        start = head.end()
        level = head[1].count("#") if head[1] else 6
        boundary = r"\\end\{thebibliography\}" if tex else rf"(?im)^[ \t]*(?:#{{1,{level}}}[ \t]+|appendix\b|附录|\[\^[\w.-]+\]:)"
        stop = re.compile(boundary).search(scan, start)
        end = stop.start() if stop else len(text)
        blocks.append((start, end, text.count("\n", 0, start)))
        pieces.append(scan[cursor:head.start()])
        cursor = stop.end() if stop and tex else end
        pieces.append(blank(scan[head.start():cursor]))
    return "".join((*pieces, scan[cursor:])), blocks


def citation_refs(match):
    if (value := match["num"]) is not None:
        refs = []
        for start, end in re.findall(r"(\d+)(?:[ \t]*[-–—−][ \t]*(\d+))?", value):
            if max(len(start), len(end)) > 9 or not 0 <= int(end or start) - int(start) <= 1000:
                return "number", []
            refs.extend(range(int(start), int(end or start) + 1))
        return "number", refs
    if match["ay"]:
        parts = (AY.match(part) for part in re.split(r"[;；]", match["ay"]))
        return "author_year", [f"{part[1].strip()}|{part[2].lower()}" for part in parts if part]
    if match["year"]:
        return "author_year", [f"{match['name']}|{match['year'].lower()}"]
    if match["tex"]:
        return ("nocite" if match["command"] == "nocite" else "key"), [k.strip() for k in match["tex"].split(",") if k.strip()]
    return "key", re.findall(r"@(" + KEY + r")", match["pandoc"] or match[0])


def markers(text, scan):
    hits, anchors, note, region = [], {}, None, "body"
    for line, (raw, clean) in enumerate(zip(text.splitlines(), scan.splitlines()), 1):
        definition = NOTE.match(clean)
        note = definition[1] if definition else note if clean.startswith(("    ", "\t")) or not raw.strip() else None
        if re.match(r"^\s*(?:#+\s*)?(?:appendix\b|附录|\\appendix\b)", clean, re.I):
            region = "appendix"
        caption = re.match(r"^\s*[*_]*(?:(?:fig(?:ure)?\.?|table|[图表])\s*\d|(?:note|表注|图注)\s*[:：]|\\caption\b)", clean, re.I)
        for match in CITE.finditer(clean, definition.end() if definition else 0):
            if match["note"]:
                if not note:
                    anchors.setdefault(match["note"], (line, match.start() + 1))
                continue
            kind, refs = citation_refs(match)
            hit = {"line": line, "column": match.start() + 1, "marker": raw[match.start():match.end()], "kind": kind,
                   "refs": refs, "region": "footnote" if note else "caption" if caption else region}
            if note:
                hit["note"] = note
            hits.append(hit)
    for hit in hits:
        if anchor := anchors.get(hit.get("note")):
            hit["anchor"] = anchor
    return sorted(hits, key=lambda h: (*h.get("anchor", (h["line"], h["column"])), h["line"], h["column"]))


def bib_records(text):
    macros, offset = {}, 0
    line, previous = 1, 0
    while entry := BIB_HEAD.search(text, offset):
        offset = entry.end()
        line += text.count("\n", previous, entry.start())
        previous = entry.start()
        if text[text.rfind("\n", 0, entry.start()) + 1:entry.start()].lstrip().startswith("%"):
            continue
        kind, close = entry[1].lower(), "}" if entry[2] == "{" else ")"
        depth, quote, literal = 0, False, False
        pieces, token = [], []
        for match in BIB_TOKEN.finditer(text, offset):
            char = match[0]
            if not depth and not quote and char in (",", "=", "#", close):
                value = "".join(token)
                pieces.append((value, char, literal))
                token, literal = [], False
                if char == close:
                    offset = match.end()
                    break
            elif char == '"' and not depth:
                quote, literal = not quote, True
            elif char == "{" or char == "}" and depth:
                depth += 1 if char == "{" else -1
                if quote or depth > (char == "{"):
                    token.append(char)
                literal = True
            elif depth or quote or not char.isspace():
                token.append(char)
        else:
            raise ValueError(f"unclosed BibTeX entry at line {line}")
        if kind in {"comment", "preamble"}:
            continue
        field, values = "", {}
        for value, op, literal in pieces[0 if kind == "string" else 1:]:
            if op == "=" and not field and value.lower() not in values:
                field = value.lower()
                values[field] = ""
            elif field and op != "=":
                values[field] += value if literal else macros.get(value.lower(), value)
                if op != "#":
                    field = ""
            elif value or op != close:
                raise ValueError(f"invalid BibTeX field at line {line}")
        if kind == "string":
            macros.update(values)
        elif pieces[0][0] and pieces[0][1] == ",":
            yield {**values, "id": pieces[0][0], "type": kind}, line
        else:
            raise ValueError(f"missing BibTeX key at line {line}")


def prose_record(value):
    doi = DOI.search(value)
    year = re.search(rf"\b{YEAR}\b", DOI.sub("", value))
    gbt = re.match(r"(.+?)[.。]\s*(.+?)\[(J|C|D|M|R|EB/OL)\][./ ]*(.*)", value, re.I)
    alt = re.match(r"(.+?)\s*\(\d{4}[a-z]?\)\.\s*(.+?)\.\s*(.*)", value) if not gbt else None
    author, title, kind, venue = gbt.groups() if gbt else ("", "", "", "")
    if alt:
        author, title, venue = alt.groups()
        kind = "article"
    elif not gbt and (ieee := re.match(r'(.+?),\s*["“](.+?)["”][,.]?\s*(.*)', value)):
        author, title, venue = ieee.groups()
    return {"raw_text": value, "title": title, "author": author, "journal": venue.split(",")[0].strip("* "),
            "year": year[0] if year else "", "type": kind, "doi": doi[0].rstrip(".,;。") if doi else ""}


def library_rows(path, text):
    if path.suffix.lower() == ".bib":
        yield from bib_records(text)
        return
    if path.suffix.lower() == ".json":
        data = read_json(text)
        if isinstance(data, dict):
            data = next((data[k] for k in ("references", "items", "records", "bibliography", "entries") if k in data), [data])
        if isinstance(data, list):
            yield from ((row, None) for row in data if isinstance(row, dict))
        return
    raw, first = {}, 1
    for n, line in enumerate(text.splitlines(), 1):
        if row := ROW.match(line):
            label = row[1] or row[2]
            yield {**prose_record(row[3]), ("id" if label.startswith("@") else "label"): label.lstrip("@")}, n
            continue
        if item := re.match(r"\\bibitem(?:\[([^\]]+)\])?\{([^{}]+)\}(.*)", line.lstrip()):
            yield {**prose_record(item[3].strip()), "id": item[2], "label": item[1] or ""}, n
            continue
        tag = TAG.match(line)
        label, _, value = line.replace("：", ":", 1).partition(":")
        if tag:
            label, value = tag[1] or tag[3], tag[2] or tag[4] or ""
        label = label.strip().casefold()
        field = FIELDS.get(label) or FIELDS.get(label.partition("-")[2])
        if raw and (not line.strip() or label in {"ty", "er", "%0"} or field == "title" and field in raw):
            yield raw, first
            raw = {}
        if field and value.strip():
            first = first if raw else n
            raw[field] = raw[field] + "; " + value.strip() if field == "author" and field in raw else value.strip()
        elif not raw and not tag and line.strip() and re.search(rf"\b{YEAR}\b|10\.\d{{4,9}}/|\[[JCDMR]\]", line):
            yield prose_record(line.strip().removeprefix("- ")), n
    if raw:
        yield raw, first


def normalize(raw):
    data = {FIELDS.get(k.casefold(), k.casefold()): v for k, v in raw.items()}
    fields = "id label title alternate_title year journal type url doi volume number pages article publisher address eprint archiveprefix version"
    row = {k: str(data[k]).strip() if type(data.get(k)) in (str, int) else "" for k in fields.split()}
    names = data.get("author") or []
    if isinstance(names, str):
        names = re.split(r"\s+and\s+|[;；、]", names)
    if isinstance(names, list):
        names = [", ".join(str(n[k]) for k in ("family", "given") if n.get(k)) or str(n.get("literal", ""))
                 if isinstance(n, dict) else str(n) for n in names]
    year = re.search(rf"\b{YEAR}\b", row["year"] or str(data.get("issued", "")), re.I)
    prefix = r"https?://(?:dx\.)?doi\.org/"
    doi = row["doi"] or (row["url"] if re.match(prefix, row["url"], re.I) else "")
    doi = unquote(re.sub(rf"^(?:{prefix}|doi:\s*)", "", doi, flags=re.I))
    kind = KINDS.get(row["type"].lower(), "unknown")
    if kind in {"unknown", "journal", "engineering"} and re.search(r"\b(?:arxiv|biorxiv|medrxiv)\b", f"{doi} {row['journal']} {row['archiveprefix']}", re.I):
        kind = "preprint"
    row.update(key=row.pop("id"), venue=row.pop("journal") or row["archiveprefix"], issue=row.pop("number"))
    return {**row,
            "authors": [n.strip() for n in names if n.strip()] if isinstance(names, list) else [],
            "year": year[0].lower() if year else "", "kind": kind, "type": row["type"].lower(),
            "doi": doi if DOI.fullmatch(doi) else "", "raw_doi": doi,
            "pages": row["pages"] or "–".join(str(data[k]) for k in ("sp", "ep") if data.get(k))}


def clean(value):
    return "".join(c for c in unicodedata.normalize("NFKC", value).casefold() if c.isalnum())


def name_parts(name):
    if name.startswith("{") and name.endswith("}"):
        return name[1:-1], ""
    if "," in name:
        surname, given = name.split(",", 1)
    else:
        given, _, surname = name.rpartition(" ")
    return surname.strip(), given.strip()


def citation_index(hits, records):
    groups, sightings, decisions = {}, {}, []
    used, reserved = set(), {r["key"] for r in records}
    aliases, counts = defaultdict(set), Counter()
    for row in records:
        rid, doi = row["record_id"], row["doi"].casefold()
        titles = tuple(sorted({" ".join(row[k].casefold().split()) for k in ("title", "alternate_title")} - {""}))
        names = tuple(tuple(map(clean, name_parts(n))) for n in row["authors"])
        fields = tuple(clean(row[k]) for k in "kind year venue volume issue pages article eprint version".split())
        identity = (doi, titles, names, fields) if titles and (doi or names and row["year"] and row["venue"] and row["kind"] != "unknown") else rid
        if group := groups.get(identity):
            decisions.append({"records": [group["record_id"], rid], "candidate": "duplicate", "reason": "matching identity"})
        else:
            key = row["key"]
            if key in used or not re.fullmatch(KEY, key):
                key = f"ref{rid}"
                while key in reserved or key in used:
                    key += "_"
            used.add(key)
            group = groups[identity] = {"key": key, "record_id": rid, "members": []}
            for token in [("title", clean(t)) for t in titles] + ([("DOI", doi)] if doi else []):
                first = sightings.setdefault(token, rid)
                if first != rid:
                    decisions.append({"records": [first, rid], "candidate": "review", "reason": f"shared {token[0]}; check version and metadata"})
        group["members"].append(rid)
        if row["key"]:
            counts[row["key"]] += 1
            aliases["key", row["key"]].add(group["key"])
        label = row["label"]
        if label.isdecimal() and len(label) <= 9:
            aliases["number", int(label)].add(group["key"])
        if names and row["year"]:
            for year in {row["year"], row["year"][:4]}:
                aliases["author_year", f"{names[0][0]}|{year}"].add(group["key"])

    back = {g["key"]: [] for g in groups.values()}
    order, kept = {}, set()
    qa = {"orphan": [], "ambiguous": [], "unparsed_markers": []}
    for i, hit in enumerate(hits, 1):
        kind = hit["kind"]
        hit.update(id=i, matches=[])
        if not hit["refs"]:
            qa["unparsed_markers"].append(i)
        for ref in dict.fromkeys(hit["refs"]):
            token = ref
            if kind == "author_year":
                author, year = ref.rsplit("|", 1)
                surname = re.split(r"\s+(?:et al\.?|and|&)\s*|[和等]", author, 1, flags=re.I)[0]
                token = f"{clean(surname)}|{year}"
            keys = sorted(aliases.get(("key" if kind == "nocite" else kind, token), ()))
            hit["matches"].append({"ref": ref, "keys": keys})
            if kind == "nocite" and ref == "*":
                kept.update(back)
                continue
            if len(keys) != 1:
                qa["ambiguous" if keys else "orphan"].append({"marker_id": i, "ref": ref})
            if kind == "nocite":
                kept.update(keys)
                continue
            for key in keys:
                if not back[key] or back[key][-1] != i:
                    back[key].append(i)
            if len(keys) == 1:
                order[keys[0]] = None
    qa["uncited"] = sorted(k for k in back if not back[k] and k not in kept)
    qa["duplicate_library_keys"] = {k: n for k, n in counts.items() if n > 1}
    return list(groups.values()), decisions, back, list(order), qa


def preview(row, key, n):
    title, year, kind, venue, vol, issue, pages, article, doi = (row[k] for k in
        "title year kind venue volume issue pages article doi".split())
    tag, entry, container = LAYOUTS.get(kind, ("", "misc", "howpublished"))
    pages = re.sub(r"(?<=\d)[–—−-]+(?=\d)", "–", pages)
    authors = ", ".join(row["authors"])
    link = f"https://doi.org/{doi}" if doi else row["url"]
    issue_text = f"({issue})" if issue else ""
    def join(values, separator=", "):
        return separator.join(filter(None, values))

    gbt = [authors, title + tag, join((venue, year, vol + issue_text)), pages or article, link]
    journal = join((f"*{venue}*" if venue else "", f"*{vol}*{issue_text}" if vol else "", pages or article))
    apa = [authors, f"({year or 'n.d.'})", title, journal]
    ieee = [authors, f"“{title}”" if title else "", venue, f"vol. {vol}" if vol else "", f"no. {issue}" if issue else "",
            f"pp. {pages}" if pages else "", f"Art. no. {article}" if article else "", year, f"doi: {doi}" if doi else link]
    bib = {out: row[src] for out, src in BIB_FIELDS}
    bib.update({container: venue or row["publisher"], "author": " and ".join(row["authors"]), "year": year[:4], "pages": pages.replace("–", "--")})
    typ = row["type"] if row["type"] in {"phdthesis", "mastersthesis", "techreport", "manual"} else entry
    return (f"[{n}] " + join(gbt, ". "), join(apa, ". ") + "." + (f" {link}" if link else ""), f"[{n}] " + join(ieee) + ".",
            f"@{typ}{{{key},\n" + "".join(f"  {k} = {{{v}}},\n" for k, v in bib.items() if v) + "}")


def renumber(text, blocks, hits):
    hits = [h for h in hits if h["kind"] == "number"]
    numbers = dict.fromkeys(n for h in hits for n in h["refs"])
    change = {n: i for i, n in enumerate(numbers, 1)}
    plan = {"old_to_new": change, "new_to_old": {v: k for k, v in change.items()}, "blockers": [], "bibliography_number_changes": {},
            "orphan_numbers": sorted({m["ref"] for h in hits for m in h["matches"] if not m["keys"]})}
    if any(not h["refs"] or any(len(m["keys"]) > 1 for m in h["matches"]) for h in hits):
        plan["blockers"].append("Resolve ambiguous numbers or invalid ranges.")
        return plan, text
    if not change:
        return plan, text
    offsets = [0]
    for line in text.splitlines(keepends=True):
        offsets.append(offsets[-1] + len(line))
    edits = []
    for h in hits:
        marker = h["marker"]
        start = offsets[h["line"] - 1] + h["column"] - 1
        group = ", ".join(str(change[n]) for n in h["refs"])
        if marker[0] in "[［":
            group = marker[0] + group + marker[-1]
        edits.append((start, start + len(marker), group))
    for start, end, _ in blocks:
        lines = [line for line in text[start:end].splitlines() if line.strip()]
        labels = [(m[1] or m[2]) if (m := ROW.match(line)) else "" for line in lines]
        if not any(label.isdecimal() for label in labels):
            continue
        if plan["bibliography_number_changes"] or not all(n.isdecimal() and len(n) <= 9 for n in labels):
            plan["blockers"].append("Resolve complex embedded numbering.")
            return plan, text
        old = list(map(int, labels))
        if len(set(old)) != len(old):
            plan["blockers"].append("Resolve repeated bibliography numbers.")
            return plan, text
        added = iter(range(len(change) + 1, len(change) + len(lines) + 1))
        bib = {n: change[n] if n in change else next(added) for n in old}
        plan["bibliography_number_changes"] = bib
        rows = sorted((bib[n], re.sub(r"\d+", str(bib[n]), line, count=1)) for n, line in zip(old, lines))
        edits.append((start, end, "\n\n" + "\n".join(row for _, row in rows) + "\n\n"))
    parts, cursor = [], 0
    for start, end, value in sorted(edits):
        parts.extend((text[cursor:start], value))
        cursor = end
    return plan, "".join((*parts, text[cursor:]))


def read_inputs(args, work, targets):
    def source(path):
        if within(path, FINAL):
            raise ValueError(f"input points inside /app/output: {path}")
        return path.resolve()

    case_path = source(args.case_json)
    data = {case_path: case_path.read_bytes()}
    case = read_json(data[case_path].decode("utf-8-sig"))
    if not isinstance(case, dict) or type(case.get("case_id")) not in (str, int) or not str(case["case_id"]).strip():
        raise ValueError("case.json needs a nonempty case_id")
    root = case_path.parent
    task = source(args.task_md or root / "task.md")
    scopes = [case] + [case[k] for k in ("input", "inputs", "materials", "files") if isinstance(case.get(k), dict)]

    def paths(explicit, names):
        declared = (root / value for scope in scopes for name in names.split()
                    for _, value in artifact_values(scope.get(name), name, True) if value.strip())
        return list(dict.fromkeys(map(source, explicit or declared)))

    books = paths(args.bib, PATH_FIELDS["library"])
    proof = paths([], PATH_FIELDS["evidence"]) + list(map(source, args.source))
    drafts = paths([args.manuscript] if args.manuscript else [], PATH_FIELDS["draft"])
    if not books or not drafts:
        ignore = {*WORK, *TRIAL, "result.json", "verify_report.json"}
        pool = [p.resolve() for p in sorted(root.rglob("*")) if p.name not in ignore and not within(p, FINAL)
                and (work == root or not within(p, work)) and p.is_file()]
        books = books or [p for p in pool if p.suffix.lower() in LIB_EXT or
                          p.suffix.lower() in {".md", ".txt", ".json"} and re.search(r"bib|reference|library|文献|知网", p.stem, re.I)]
        drafts = drafts or [p for p in pool if p.suffix.lower() in DRAFT_EXT and p not in [task, *books, *proof]]
    if len(drafts) != 1 or drafts[0].suffix.lower() not in DRAFT_EXT:
        raise ValueError("select one editable draft with --manuscript")
    inputs = dict.fromkeys([case_path, task, drafts[0], *books, *proof])
    if inputs.keys() & set(targets):
        raise ValueError("workbench target overlaps an input")
    data.update({p: p.read_bytes() for p in inputs if p != case_path})
    return case["case_id"], drafts[0], books, data


def collect(libraries, warnings):
    records = []
    for source, rows in libraries:
        first = len(records)
        try:
            for raw, line in rows:
                records.append({**normalize(raw), **source, "record_id": len(records) + 1, "line": line, "raw_fields": raw})
        except ValueError as error:
            warnings.append(f"{source['path']}: {error}")
        if len(records) == first:
            warnings.append(f"{source['path']}: no recognized bibliography rows")
    return records


def run(args):
    work = safe_work(args.work_dir)
    targets = [work / name for name in WORK + (TRIAL if args.renumber else ())]
    if any(p.is_symlink() or p.exists() and not p.is_file() for p in targets):
        raise ValueError("workbench targets must be regular files")
    case_id, draft, libraries, data = read_inputs(args, work, targets)
    ext = draft.suffix.lower()
    text, locations = docx_text(data[draft]) if ext == ".docx" else (data[draft].decode("utf-8-sig"), ())
    scan, blocks = manuscript_parts(text, ext == ".tex")
    sources = {p: {"source_id": i, "path": str(p), "sha256": sha256(data[p]).hexdigest()} for i, p in enumerate(data, 1)}
    books = [(sources[p], library_rows(p, data[p].decode("utf-8-sig"))) for p in libraries]
    if blocks:
        books.append((sources[draft], [(r, offset + n) for start, end, offset in blocks for r, n in library_rows(draft, text[start:end])]))
    warnings = []
    records = collect(books, warnings)
    hits = markers(text, scan)
    if locations:
        for hit in hits:
            hit["location"] = locations[hit["line"] - 1]
    groups, decisions, back, first, findings = citation_index(hits, records)
    outline = {"case_id": case_id, "sources": list(sources.values()), "records": records, "canonical": groups, "decisions": decisions,
               "markers": hits, "first_appearance_keys": first, "reference_to_markers": back, "diagnostics": findings, "warnings": warnings}
    bench = ["# Citation workbench", "Provisional views. Full index in citation_outline.json.", "## Review"]
    bench.extend(f"- {k}: {len(v)}. {list(v)[:8]}" for k, v in findings.items() if v)
    bench.extend(f"- Rows {d['records']}: {d['reason']}" for d in decisions[:18])
    bench.extend(f"- {w}" for w in warnings)
    order = {key: i for i, key in enumerate(first)}
    ranked = sorted(groups, key=lambda g: order.get(g["key"], len(order)))
    previews = [preview(records[g["record_id"] - 1], g["key"], i) for i, g in enumerate(ranked, 1)]
    for i, style in enumerate(STYLES):
        body = "\n\n".join(row[i] for row in previews)
        bench.append(f"## {style}\n\n" + (f"~~~bibtex\n{body}\n~~~" if style == "BibTeX" else body))
    payloads = (outline, "\n\n".join(bench) + "\n")
    if args.renumber:
        payloads += renumber(text, blocks, hits)
    for path, payload in zip(targets, payloads):
        save(path, payload)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name, default in (("case-json", "/input/case.json"), ("task-md", None), ("work-dir", "/app/work"), ("manuscript", None)):
        cli.add_argument("--" + name, type=Path, default=default)
    for name in ("--bib", "--source"):
        cli.add_argument(name, nargs="+", action="extend", type=Path, default=[])
    cli.add_argument("--renumber", "--plan-renumber", action="store_true")
    try:
        run(cli.parse_args())
    except (ValueError, OSError, RuntimeError, BadZipFile, ET.ParseError, KeyError) as error:
        raise SystemExit(f"parse_citations_pro: {error}")
