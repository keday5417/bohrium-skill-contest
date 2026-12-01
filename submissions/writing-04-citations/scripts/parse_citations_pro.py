#!/usr/bin/env python3
"""Build a work-only citation inventory and four provisional bibliography views."""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
import unicodedata
from urllib.parse import unquote
from xml.etree import ElementTree as ET
from zipfile import BadZipFile

sys.dont_write_bytecode = True
from verify_citations_pro import TEXT, docx_text, fenced_lines, read_json, safe_work, save
STYLES = {"gbt7714": "GB/T 7714—2015", "apa": "APA 7", "ieee": "IEEE", "bibtex": "BibTeX"}
HEAD = re.compile(r"(?im)^[ \t]*(?:#{1,6}[ \t]+)?(?:references|bibliography|works cited|参考文献|文献表)[ \t:：#]*$|\\begin\{thebibliography\}(?:\{[^{}\n]*\})?")
NUMBER = r"\d+(?:\s*[-–—]\s*\d+)?"
KEY = r"[\w][\w.:/+\-]*(?<![.:])"
YEAR = r"(?:1[5-9]\d{2}|20\d{2}|21\d{2})[a-z]?"
CITE = re.compile(
    r"(?P<sup><sup>\s*)?\[(?P<num>" + NUMBER + r"(?:\s*[,，;；、]\s*" + NUMBER + r")*)\](?!\()(?P<end>\s*</sup>)?"
    r"|\[(?P<pandoc>[^\[\]\n]*@" + KEY + r"[^\[\]\n]*)\]"
    r"|\\(?:[a-zA-Z]*[cC]ite[a-zA-Z]*|nocite)\*?(?:[ \t]*\[[^\]\n]*\])*[ \t]*\{(?P<tex>[^{}]+)\}"
    r"|\((?P<ay>[^\n()]*[,，]\s*" + YEAR + r"\b[^()\n]*)\)"
    r"|\[\^(?P<note>[\w.-]+)\]|(?<![\w@/\\])@(?P<bare>" + KEY + r")", re.I)
AUTHOR_YEAR = re.compile(r"^\s*(?P<author>[^\W\d_][^(),，]*?)\s*[,，]\s*(?P<year>" + YEAR + r")\b", re.I)
DOI = re.compile(r"10\.\d{4,9}/[^\s<>\"{}]+(?<![.,;。])", re.I)
DEF = re.compile(r"^[ \t]{0,3}\[\^([\w.-]+)\]:[ \t]*")
BIB_ENTRY = re.compile(r"@([a-zA-Z]+)\s*([({])")
BIB_TOKEN = re.compile(r'\s+|\\.|[{}"#=,()%]|[^\s%\\{}"#=,()]+')
TAG = re.compile(r"^\s*([A-Z][A-Z0-9])\s{0,3}-\s*(.*)$|^\s*(%[A-Z0-9@+])\s+(.*)$")
ROW = re.compile(r"^\s*(?:\[(\d+|@[\w.:/+\-]+)\]|(\d+)[.、)])[ \t]*(\S.*)$")
def import_tables(section):
    table = (Path(__file__).resolve().parents[1] / "references/citation_rubric_and_patterns.md").read_text(encoding="utf-8")
    rows = table.split(f"<!-- import-{section} -->")[1].split(f"<!-- /import-{section} -->")[0].splitlines()[3:]
    return [tuple(cell.strip() for cell in line.strip("|").split("|")) for line in rows if line.startswith("|")]
FIELDS = {name: field for field, tags in import_tables("fields") for name in (field, *tags.split())}
KIND = {name: kind for kind, tags in import_tables("types") for name in tags.split(" / ")}
def blank(text):
    return re.sub(r"[^\r\n]", " ", text)
def masked(text, tex=False):
    if tex:
        literal = r"(?s:\\begin\{(verbatim\*?|lstlisting|minted)\}.*?\\end\{\1\})|\\verb\*?([^\w\s])[^\n]*?\2"
        return re.sub(r"(?<!\\)%[^\n]*|(?<=\\footnote)[ \t]*\[[^\]\n]*\]|(?<=\\caption)[ \t]*\[[^\]\n]*\]|" + literal, lambda m: blank(m[0]), text)
    outside = (blank(line) if covered else line for _, line, covered, _ in fenced_lines(text))
    noncite = r"(?s:<!--.*?-->)|(`+)[^\n]*?\1|\[[^\]\n]+\]\([^\n)]*\)|<https?://[^>\n]+>"
    return re.sub(noncite, lambda m: blank(m[0]), "".join(outside))
def split_manuscript(text, tex=False):
    scan, chunks = masked(text, tex), []
    for heading in HEAD.finditer(scan):
        if chunks and heading.start() < chunks[-1][1]:
            continue
        level = len(heading[0].lstrip()) - len(heading[0].lstrip().lstrip("#"))
        boundary = (r"\\end\{thebibliography\}" if tex else
                    rf"(?m)^[ \t]*(?:#{{1,{level or 6}}}[ \t]+|appendix\b|附录|\[\^[\w.-]+\]:)")
        stop = re.compile(boundary, re.I).search(scan, heading.end())
        data_end = stop.start() if stop else len(text)
        end = stop.end() if stop and tex else data_end
        chunks.append((heading.start(), end, text[heading.end():data_end], text.count("\n", 0, heading.end())))
    for start, end, _, _ in reversed(chunks):
        scan = scan[:start] + blank(scan[start:end]) + scan[end:]
    return scan, [(data, offset) for _, _, data, offset in chunks]
def marker_refs(match):
    if match["num"]:
        refs = []
        for first, last in re.findall(r"(\d+)(?:\s*[-–—]\s*(\d+))?", match["num"]):
            if len(first) > 9 or len(last) > 9 or not 0 <= int(last or first) - int(first) <= 1000:
                return "number", []
            refs.extend(range(int(first), int(last or first) + 1))
        return "number", refs
    if match["ay"]:
        names = (AUTHOR_YEAR.match(part) for part in re.split(r"[;；]", match["ay"]))
        return "author_year", [f"{m['author'].strip()}|{m['year'].lower()}" for m in names if m]
    if match["tex"]:
        return ("nocite" if match[0].startswith(r"\nocite") else "key"), [k.strip() for k in match["tex"].split(",") if k.strip()]
    return "key", re.findall(r"@(" + KEY + r")", match["pandoc"] or match[0])

def markers(text, tex=False, scan=None):
    scan = split_manuscript(text, tex)[0] if scan is None else scan
    hits, anchors, pending, area = [], {}, None, "body"
    for n, (line, raw) in enumerate(zip(scan.splitlines(), text.splitlines()), 1):
        definition = DEF.match(line)
        pending = definition[1] if definition else pending if line.startswith(("    ", "\t")) or not raw.strip() else None
        if re.match(r"^\s*(?:#{1,6}\s*)?(?:appendix\b|附录|\\appendix\b)", line, re.I):
            area = "appendix"
        caption = re.search(r"^\s*[*_]*(?:(?:fig(?:ure)?\.?|table|[图表])\s*\d|(?:note|表注|图注)\s*[:：]|\\caption\b)", line, re.I)
        scopes = list(re.finditer(r"\\(footnote|caption)(?:\[[^\]]*\])?\s*\{(?:[^{}]|\{[^{}]*\})*\}", line)) if tex else []
        region = "footnote" if pending else "caption" if caption and not tex else area
        for match in CITE.finditer(line, definition.end() if definition else 0):
            position = n, match.start() + 1
            if match["note"]:
                if not pending:
                    anchors.setdefault(match["note"], position)
                continue
            kind, refs = marker_refs(match)
            location = next((m[1] for m in scopes if m.start() <= match.start() < m.end()), region)
            hit = {"line": n, "column": position[1], "marker": raw[match.start():match.end()],
                   "kind": kind, "refs": refs, "region": location}
            hits.append({**hit, "note": pending} if pending else hit)
    for hit in (h for h in hits if "note" in h):
        hit["anchor_line"] = anchors.get(hit["note"], (None,))[0]
    return sorted(hits, key=lambda h: (*anchors.get(h.get("note"), (h["line"], h["column"])), h["line"], h["column"]))
def bib_records(text):
    macros = dict(zip("jan feb mar apr may jun jul aug sep oct nov dec".split(), "January February March April May June July August September October November December".split()))
    offset = 0
    while entry := BIB_ENTRY.search(text, offset):
        offset = entry.end()
        if text[text.rfind("\n", 0, entry.start()) + 1:entry.start()].lstrip().startswith("%"):
            continue
        typ, close = entry[1].lower(), "}" if entry[2] == "{" else ")"
        parts, group, depth, quoted, literal = [], [], 0, False, False
        for token in BIB_TOKEN.finditer(text, offset):
            t = token[0]
            if not depth and not quoted and t in {",", "=", "#", close}:
                value = "".join(group) if literal else "".join(group).strip()
                parts.extend((value if literal else macros.get(value.lower(), value), t))
                group, literal = [], False
                if t == close:
                    offset = token.end()
                    break
            elif t == '"' and not depth:
                quoted, literal = not quoted, True
            elif t == "{" or t == "}" and depth:
                depth += 1 if t == "{" else -1
                literal = True
            elif quoted or depth or not t.isspace():
                group.append(t)
        else:
            raise ValueError(f"Unclosed BibTeX entry near offset {entry.start()}")
        raw, field = {}, None
        for value, operator in zip(parts[::2], parts[1::2]):
            if operator == "=":
                field = value.lower()
                raw[field] = ""
            elif field:
                raw[field] += value
                field = field if operator == "#" else None
        if typ == "string":
            macros.update(raw)
        elif raw and typ not in {"comment", "preamble"}:
            yield {**raw, "type": typ, "id": parts[0]}, text.count("\n", 0, entry.start()) + 1
def prose_record(value):
    doi, typ = DOI.search(value), re.search(r"\[(J|C|D|M|R|EB/OL|Preprint|Thesis|预印本|学位论文)\]", value, re.I)
    year = re.search(r"(?<![\d/])(" + YEAR + r")(?!\d)", DOI.sub("", value))
    parts = (re.match(r"(.+?)\s*\((?:\d{4}[a-z]?|n\.d\.)\)\.\s*(.+?)\.\s*(.*)", value)
             or re.match(r"(.+?)[.。]\s*(.+?)\[(?:J|C|D|M|R|EB/OL)\]\.?(.*)", value, re.I)
             or re.match(r'(.+?)[,，]\s*["“](.+?)["”][,.]?\s*(.*)', value))
    authors, title, venue = parts.groups() if parts else ("", "", "")
    extra = {}
    gbt = re.match(r"(.*?)\s*[,，]\s*\d{4}\s*[,，]\s*(\w+)(?:\(([^)]+)\))?\s*[:：]\s*([^.,;。\s]+)", venue)
    apa = re.match(r"\*?([^,*]+)\*?,\s*\*?(\w+)\*?(?:\(([^)]+)\))?,\s*(?:Article\s+)?([^.,;\s]+)", venue)
    if parts and (tail := gbt or apa):
        venue, volume, issue, locator = tail.groups()
        extra = {"volume": volume, "number": issue, "article-number" if "Article " in tail[0] else "pages": locator}
    elif typ and typ[1].upper() in {"J", "C"}:
        venue = re.split(r"[,，]\s*\d{4}\b", venue, maxsplit=1)[0].strip()
    typ = typ or re.search(r"\b(arxiv|biorxiv|medrxiv|preprint)\b", value, re.I)
    title = re.sub(r"\s*\[(?:preprint|thesis|预印本|学位论文)\]$", "", title, flags=re.I).strip("*")
    return {"raw_text": value, "author": authors, "title": title, "journal": venue.strip(), "year": year[0] if year else "",
            "doi": doi[0] if doi else "", "type": typ[1] if typ else "article" if apa else "", **extra}
def text_records(text):
    bibitems = list(re.finditer(r"\\bibitem(?:\[([^\]]+)\])?\{([^{}]+)\}(.*?)(?=\\bibitem|\Z)", text, re.S))
    if bibitems:
        yield from (({**prose_record(" ".join(m[3].split())), "id": m[2], "label": m[1] or ""}, text.count("\n", 0, m.start()) + 1) for m in bibitems)
        return
    raw, line, content_field = {}, 1, None
    for n, value in enumerate(text.splitlines(), 1):
        tag, row = TAG.match(value), ROW.match(value)
        label, content = tuple(x for x in tag.groups() if x is not None) if tag else (re.split(r"[:：]", value, maxsplit=1) + [""])[:2]
        field = FIELDS.get(label.strip()) or FIELDS.get(label.strip().partition("-")[2]) or FIELDS.get(label.strip().casefold())
        if raw and (not value.strip() or label.strip() in {"TY", "ER", "%0"} or field == "title" and field in raw):
            yield raw, line
            raw = {}
        if row:
            key = row[1] or row[2]
            yield {**prose_record(row[3]), "id": key.lstrip("@"), "label": key}, n
        elif field:
            line = line if raw else n
            content_field = field
            raw[field] = "; ".join(filter(None, (raw.get(field), content.strip()))) if field == "author" else content.strip()
        elif raw and value[:1].isspace() and not tag and content_field:
            raw[content_field] += " " + value.strip()
        elif not raw and not tag and re.search(r"\b(?:19|20)\d{2}\b|10\.\d{4,9}/|\[(?:J|C|D|M|R|EB/OL)\]", value):
            yield prose_record(value.strip().removeprefix("- ")), n
    if raw:
        yield raw, line
def json_rows(data):
    if isinstance(data, dict):
        data = next((data[k] for k in ("references", "items", "records", "bibliography", "entries") if k in data), [data])
    return (r for r in data if isinstance(r, dict) and {"title", "题名", "DOI", "doi"} & r.keys()) if isinstance(data, list) else ()
def normalize(raw):
    raw = {key.lower(): value for key, value in raw.items()}
    def get(*keys):
        return next((raw[key] for key in keys if raw.get(key)), "")
    def word(*keys):
        value = get(*keys)
        return str(value).strip() if isinstance(value, (str, int)) and type(value) is not bool else ""
    authors = get("author", "authors", "作者")
    authors = re.split(r"\s+and\s+|[;；、]", authors) if isinstance(authors, str) else authors
    authors = [(", ".join(filter(None, (str(a.get("family", "")), str(a.get("given", ""))))) or str(a.get("literal", ""))
                if isinstance(a, dict) else str(a)).strip() for a in authors] if isinstance(authors, list) else []
    dates = raw["issued"].get("date-parts") if isinstance(raw.get("issued"), dict) else None
    year = re.search(r"\b\d{4}\b", word("year", "publication_year", "date", "年份") or str(dates or ""))
    venue = word("journal", "journaltitle", "container-title", "booktitle", "venue", "source")
    doi = unquote(word("doi") or (word("url") if re.match(r"https?://(?:dx\.)?doi\.org/", word("url"), re.I) else ""))
    doi = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", doi, flags=re.I)
    pub = word("type", "entrytype", "publication_type").lower()
    kind, archive = KIND.get(pub, "unknown"), word("archiveprefix", "eprinttype", "repository")
    preprint = re.search(r"^10\.48550/arxiv\.|\b(?:arxiv|biorxiv|medrxiv)\b", " ".join((doi, venue, archive, word("url"))), re.I)
    kind = "preprint" if preprint and kind in {"unknown", "journal", "engineering"} else kind
    identity = {"journal": "published_formal", "conference": "published_formal", "book": "published_formal",
                "thesis": "thesis", "engineering": "engineering_doc", "preprint": "preprint"}.get(kind, "unknown")
    span = "-".join(filter(None, (word("sp"), word("ep"))))
    return {"key": word("id", "key", "citekey", "citation_key"), "title": word("title", "题名"), "alternate_title": word("alternate_title", "translated-title"),
            "authors": list(filter(None, authors)), "year": year[0] if year else "", "kind": kind, "publication_identity": identity, "venue": venue or archive,
            "doi": doi if DOI.fullmatch(doi) else "", "raw_doi": doi, "raw_type": pub, "url": word("url"),
            "publisher": word("publisher", "institution", "school"), "eprint": word("eprint"), "archive": archive, "address": word("address", "publisher-place"),
            "version": word("version", "edition"), "volume": word("volume"), "issue": word("number", "issue"), "pages": word("pages", "page") or span,
            "article": word("article-number", "eid", "articlenumber"), "label": word("label"), "raw_text": word("raw_text")}
def norm(value):
    return "".join(c for c in unicodedata.normalize("NFKC", value).casefold() if c.isalnum())
def name_parts(author):
    if author.startswith("{") and author.endswith("}"):
        return author[1:-1], ""
    parts = author.rsplit(None, 1) if "," not in author else [author.split(",")[-1], author.split(",")[0]]
    return parts[-1].strip(), " ".join(word[0].upper() + "." for word in re.findall(r"[^\W\d_]+", parts[0] if len(parts) == 2 else ""))
def titles(record):
    return {" ".join(re.findall(r"[^\W_]+|[+−×=<>/]", unicodedata.normalize("NFKC", record[key]).casefold()))
            for key in ("title", "alternate_title")} - {""}
def compare(a, b):
    same_doi = a["doi"] and a["doi"].casefold() == b["doi"].casefold()
    same_title = bool(titles(a) & titles(b))
    if not (same_title or same_doi):
        return None
    if a["kind"] != b["kind"] and "unknown" not in {a["kind"], b["kind"]}:
        return "keep", "distinct publication types or versions"
    if a["raw_doi"] and b["raw_doi"] and not same_doi:
        return "keep", "conflicting doi"
    for key in ("year", "volume", "issue", "pages", "article", "venue", "publisher", "eprint", "version"):
        if a[key] and b[key] and norm(a[key]) != norm(b[key]):
            return "keep", f"conflicting {key}"
    names_a, names_b = ([tuple(map(norm, author.split(",", 1) if "," in author else author.rsplit(None, 1)[::-1]))
                       for author in row["authors"]] for row in (a, b))
    if names_a and names_b and names_a != names_b:
        return "keep", "author lists or spellings differ"
    if same_title and same_doi:
        return "merge", "same normalized DOI with compatible identity fields"
    if (same_title and names_a and names_a == names_b and a["year"] and b["year"]
            and a["kind"] == b["kind"] != "unknown" and a["venue"] and b["venue"]):
        return "merge", "matching title, author order, year and publication type"
    return "keep", "insufficient identity evidence"

def group_records(records):
    groups, buckets, decisions = [], defaultdict(set), []
    for row in records:
        identity = titles(row) | ({row["doi"].casefold()} if row["doi"] else set())
        candidates = sorted({i for token in identity for i in buckets[token]})
        tests = {i: [compare(other, row) for other in groups[i]] for i in candidates}
        compatible = [i for i, rules in tests.items() if all(rule and rule[0] == "merge" for rule in rules)]
        index = compatible[0] if len(compatible) == 1 else len(groups)
        for i, rules in tests.items():
            for other, rule in zip(groups[i], rules):
                if rule:
                    action, reason = rule if i == index or rule[0] == "keep" else ("keep", "no unique compatible group")
                    decisions.append({"records": [other["record_id"], row["record_id"]], "action": action, "reason": reason})
        if index == len(groups):
            groups.append([])
        groups[index].append(row)
        for token in identity:
            buckets[token].add(index)
    canonical, used, reserved = [], set(), {row["key"] for row in records}
    for group in groups:
        best = max(group, key=lambda row: sum(bool(row[k]) for k in ("title", "authors", "year", "venue", "doi", "pages", "volume", "issue")))
        row = {k: value or next((r[k] for r in group if r[k]), value) for k, value in best.items()}
        identity = next((r for r in group if r["publication_identity"] != "unknown"), best)
        row.update({field: identity[field] for field in ("kind", "publication_identity", "raw_type")})
        if not re.fullmatch(KEY, key := best["key"]) or key.isdecimal() or key in used:
            key = f"ref{best['record_id']}"
            while key in used or key in reserved:
                key += "_"
        used.add(key)
        canonical.append({**row, "key": key, "aliases": list(dict.fromkeys(alias for r in group for alias in (r["key"], r["label"]) if alias)),
                          "members": [r["record_id"] for r in group],
                          "fingerprints": [r.get("sha256") for r in group if r.get("sha256")]})
    return canonical, decisions
def format_entry(r, style, index, suffix=""):
    names = [name_parts(name) for name in r["authors"]]
    title, year, venue, vol, issue, pages, article, doi, kind, publisher = (r[k] for k in ("title", "year", "venue", "volume", "issue", "pages", "article", "doi", "kind", "publisher"))
    link = "https://doi.org/" + doi if doi else r["url"]
    if style == "bibtex":
        fields = {"author": " and ".join(r["authors"]), "title": title, "year": year, "volume": vol, "number": issue,
                  "pages": re.sub(r"(?<=\d)[–—-](?=\d)", "--", pages), "eid": article, "doi": doi, "url": r["url"], "address": r["address"],
                  "eprint": r["eprint"], "archivePrefix": r["archive"], "note": " ".join(filter(None, ("Preprint" if kind == "preprint" else "", r["version"])))}
        fields.update({"journal" if kind == "journal" else "booktitle" if kind == "conference" else "howpublished": venue,
                       "school" if kind == "thesis" else "institution" if kind == "engineering" else "publisher": publisher})
        types = {"journal": "article", "conference": "inproceedings", "book": "book", "engineering": "techreport" if r["raw_type"] in {"techreport", "report", "rprt", "r"} else "misc"}
        typ = r["raw_type"] if r["raw_type"] in {"phdthesis", "mastersthesis", "manual"} else types.get(kind, "misc")
        return "@" + typ + "{" + r["key"] + ",\n" + "".join("  " + k + " = {" + value + "},\n" for k, value in fields.items() if value) + "}"
    imprint = ": ".join(filter(None, (r["address"], publisher)))
    if style == "gbt7714":
        authors = ", ".join(s + (" " + i.replace(".", "") if i else "") for s, i in names[:3])
        if len(names) > 3:
            authors += ", 等" if re.search(r"[\u3400-\u9fff]", authors) else ", et al."
        tag = {"journal": "[J]", "conference": "[C]", "thesis": "[D]", "book": "[M]", "preprint": "[EB/OL] [Preprint]", "engineering": "[R]"}.get(kind, "")
        publication = ", ".join(filter(None, (venue or imprint, year, vol + (f"({issue})" if issue else ""))))
        work = title + tag + ("//" if kind == "conference" and venue else ". ") if title else ""
        return f"[{index}] " + (authors + ". " if authors else "") + work + ". ".join(filter(None, (publication + (": " + (pages or article) if pages or article else ""), link)))
    if style == "apa":
        pages = re.sub(r"(?<=\d)[–—-]+(?=\d)", "–", pages)
        names = [f"{s}, {i}" if i else s for s, i in names]
        authors = ", ".join(names[:-1]) + ", & " + names[-1] if len(names) > 1 else "".join(names)
        authors = ", ".join(names[:19]) + ", … " + names[-1] if len(names) > 20 else authors
        venue = (f"*{venue}*" if venue else "") + (f", *{vol}*" if vol else "") + (f"({issue})" if issue else "")
        title = (f"*{title}*" if title and kind in {"book", "thesis", "preprint", "engineering"} else title)
        label = {"preprint": " [Preprint]", "thesis": " [Thesis]"}.get(kind, "")
        tail = ", ".join(filter(None, (venue.strip(", "), pages or ("Article " + article if article else ""))))
        return " ".join(filter(None, (authors.rstrip(".") + "." if authors else "", f"({(year or 'n.d.') + suffix}).",
                                       title.rstrip(".") + label + ("" if title.endswith(("?", "!")) and not label else ".") if title else "", tail + "." if tail else "", publisher + "." if publisher and kind != "journal" else "", link)))
    authors = ", ".join((i + " " if i else "") + s for s, i in names)
    authors = " ".join(filter(None, (names[0][1], names[0][0], "et al."))) if len(names) > 6 else authors
    pub = ", ".join(filter(None, (venue or imprint, f"vol. {vol}" if vol else "", f"no. {issue}" if issue else "",
                                 ("pp. " if re.search(r"[-–—]", pages) else "p. ") + pages if pages else "", "Art. no. " + article if article else "", year)))
    return f"[{index}] " + ", ".join(filter(None, (authors, f"“{title}”" if title else "", "preprint" if kind == "preprint" else "", pub, "doi: " + doi if doi else link))) + "."
def declared_paths(containers, keys, root):
    for container in containers:
        for key in keys.split():
            values = container.get(key, [])
            for item in values if isinstance(values, list) else [values]:
                if isinstance(item, dict):
                    item = next((item[k] for k in ("path", "file", "filename", "relative_path") if isinstance(item.get(k), str)), None)
                if isinstance(item, str) and item.strip():
                    yield (root / item).resolve()
def library_rows(path, text):
    if (ext := path.suffix.lower()) == ".json":
        return ((row, None) for row in json_rows(read_json(text)))
    return {".bib": bib_records}.get(ext, text_records)(text)

def run(args):
    case_path = args.case_json.resolve()
    work, task = safe_work(args.work_dir, case_path), (args.task_md or case_path.with_name("task.md")).resolve()
    case_bytes = case_path.read_bytes()
    case = read_json(case_bytes.decode("utf-8-sig"))
    if not isinstance(case, dict) or type(case.get("case_id")) not in (str, int) or not str(case["case_id"]).strip():
        raise ValueError("case.json needs a nonempty case_id")
    root = case_path.parent
    containers = [case, *(case[k] for k in ("inputs", "input", "materials", "files") if isinstance(case.get(k), dict))]
    def declared(keys):
        return list(declared_paths(containers, keys, root))
    found = sorted(p.resolve() for p in root.rglob("*") if p.is_file() and not p.resolve().is_relative_to(work))
    libraries = args.bib or declared("bib bib_files library library_path reference_library bibliography bibliography_files reference_files")
    libraries = libraries or [p for p in found if p.suffix.lower() in {".bib", ".ris", ".enw", ".cnki"} or
                              p.suffix.lower() in {".txt", ".md", ".json"} and re.search(r"bib|reference|library|cnki|文献|知网", p.stem, re.I)]
    libraries = {p.resolve(): None for p in libraries}
    evidence = {*map(Path.resolve, args.source), *declared("source_files evidence_files")}
    drafts = [args.manuscript.resolve()] if args.manuscript else declared("manuscript manuscript_path manuscript_file draft draft_path draft_file")
    supported = TEXT | {".docx"}
    drafts = list(dict.fromkeys(drafts or [p for p in found if p.suffix.lower() in supported and p not in {task, *libraries, *evidence}]))
    if len(drafts) != 1 or drafts[0].suffix.lower() not in supported:
        raise ValueError(f"Select one .md/.txt/.tex/.docx draft with --manuscript; found {drafts}")
    draft = drafts[0]
    inputs = dict.fromkeys((case_path, task, draft, *libraries, *sorted(evidence)))
    outline, workbench = [work / name for name in ("citation_outline.json", "citation_workbench.md")]
    if outline in inputs or workbench in inputs:
        raise ValueError("workbench filenames would overwrite an input")
    inputs = {p: case_bytes if p == case_path else p.read_bytes() for p in inputs}
    inputs[task].decode("utf-8-sig")
    tex = draft.suffix.lower() == ".tex"
    body, locations = docx_text(inputs[draft]) if draft.suffix.lower() == ".docx" else (inputs[draft].decode("utf-8-sig"), [])
    scan, embedded = split_manuscript(body, tex)
    sources = [{"source_id": f"s{i}", "path": str(path), "sha256": sha256(data).hexdigest(), "bytes": len(data)}
               for i, (path, data) in enumerate(inputs.items(), 1)]
    bibliographies = {path: library_rows(path, inputs[path].decode("utf-8-sig")) for path in libraries}
    if embedded:
        bibliographies[draft] = ((row, line + start) for chunk, start in embedded for row, line in text_records(chunk))
    records, warnings = [], []
    for path, src in zip(inputs, sources):
        rows = bibliographies.get(path, ())
        start = len(records)
        for raw, line in rows:
            digest = sha256(json.dumps(raw, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
            records.append({**normalize(raw), "record_id": len(records) + 1, "source_id": src["source_id"], "sha256": digest,
                            "line": line, "ordinal": len(records) - start + 1, "raw_fields": raw})
        if len(records) == start and path in bibliographies:
            warnings.append(f"No recognizable bibliography entries in {path}")
    canonical, decisions = group_records(records)
    labels = defaultdict(list)
    for row in canonical:
        for alias in row["aliases"]:
            labels[alias].append(row["key"])
    hits = markers(body, tex, scan)
    hits = [{**hit, "location": locations[hit["line"] - 1]} for hit in hits] if locations else hits
    sequence = list(dict.fromkeys(ref for hit in hits if hit["kind"] != "nocite" for ref in hit["refs"]))
    author_dates = {row["key"]: (tuple(map(norm, row["authors"])), row["year"]) for row in canonical}
    apa_order = sorted(canonical, key=lambda row: (*author_dates[row["key"]], norm(row["title"])))
    same_year = defaultdict(list)
    for row in (r for r in apa_order if r["year"]):
        same_year[author_dates[row["key"]]].append(row["key"])
    suffixes = {key: chr(97 + i) for keys in same_year.values() if 1 < len(keys) <= 26 for i, key in enumerate(keys)}
    sections = ["# Citation workbench\n\nProvisional numbering and formatting. Check against the final manuscript and source."]
    for style, title in STYLES.items():
        ordered = apa_order if style == "apa" else canonical
        rows = "\n\n".join(format_entry(row, style, i, suffixes.get(row["key"], "")) for i, row in enumerate(ordered, 1))
        sections.append(f"## {title}\n\n" + ("~~~bibtex\n" + rows + "\n~~~" if style == "bibtex" else rows))
    save(outline, {"case_id": case["case_id"], "sources": sources, "records": records, "canonical": canonical,
                   "decisions": decisions, "warnings": warnings, "markers": hits, "first_appearance": sequence,
                   "label_candidates": dict(labels), "apa_year_suffixes": suffixes})
    save(workbench, "\n\n".join(sections) + "\n")
    print(f"{len(records)} source records, {len(canonical)} candidates, {len(hits)} markers; {outline}")
if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for name, default in (("case-json", "/input/case.json"), ("task-md", None), ("work-dir", "/app/work"), ("manuscript", None)):
        cli.add_argument("--" + name, type=Path, default=default)
    for flag in ("--bib", "--source"):
        cli.add_argument(flag, nargs="+", action="extend", type=Path, default=[])
    try:
        run(cli.parse_args())
    except (ValueError, OSError, BadZipFile, ET.ParseError, KeyError, RecursionError) as error:
        raise SystemExit(f"parse_citations_pro: {error}")
