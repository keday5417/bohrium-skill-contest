#!/usr/bin/env python3
"""Index the supplied manuscript and bibliographies without rewriting them."""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import unicodedata
from urllib.parse import unquote

TEXT = {".md", ".markdown", ".txt", ".tex"}
STYLES = ("gbt7714", "apa", "ieee", "bibtex")
HEAD = re.compile(r"(?im)^\s*(?:#{1,6}\s+)?(?:references|bibliography|works cited|参考文献|文献表)\s*[:：#]*[ \t]*$|\\begin\{thebibliography\}(?:\{\d+\})?")
NUMBER = r"\d+(?:\s*[–—-]\s*\d+)?"
KEY = r"[\w][\w.:/+\-]*(?<![.:])"
CITE = re.compile(r"\[(?P<n>" + NUMBER + r"(?:\s*[,，;；、]\s*" + NUMBER + r")*)\](?![(])"
                  r"|\[(?P<m>[^\[\]\n]*@" + KEY + r"[^\[\]\n]*)\]"
                  r"|\\(?:[a-zA-Z]*[cC]ite[a-zA-Z]*|nocite)\*?(?:\s*\[[^\]\n]*\])*\s*\{(?P<t>[^{}]+)\}"
                  r"|(?P<a>@" + KEY + r")")
DOI = re.compile(r"10\.\d{4,9}/[^\s<>]+(?<![.,;。])", re.I)
BIB_ENTRY = re.compile(r"@([a-zA-Z]+)\s*([({])")
BIB_TOKEN = re.compile(r'\s+|\\.|[{}"#=,()%]|[^\s%\\{}"#=,()]+')
TAG = re.compile(r"^\s*([A-Z][A-Z0-9])\s{0,3}-\s*(.*)$|^\s*(%[A-Z0-9@+])\s+(.*)$")
ROW = re.compile(r"^\s*(?:\[(\d+|@[\w.:/+\-]+)\]|(\d+)[.、)])[ \t]*(\S.*)$")
FIELDS = {tag: field for field, names in {
    "title": "TI T1 %T 题名 标题 篇名", "author": "AU A1 %A 作者", "year": "PY Y1 %D 年 年份 出版年",
    "journal": "JO JF T2 JA %J 来源 刊名 期刊 刊物名称", "volume": "VL %V 卷 卷号",
    "number": "IS %N 期 期号 issue", "sp": "SP", "ep": "EP", "pages": "PG %P 页码",
    "doi": "DO %R", "url": "UR %U", "id": "ID %F", "type": "TY %0 文献类型 类型",
    "publisher": "PB %I 出版者 出版社", "address": "CY %C 出版地", "alternate_title": "TT 英文题名 中文题名",
}.items() for tag in [field, *names.split()]}
KIND = {key: value.split("|") for key, value in {
    "journal": "article|article-journal|jour|jfull|journal|journal article|期刊|期刊论文|j",
    "conference": "inproceedings|proceedings|conference|paper-conference|conf|cpaper|conference paper|会议|c",
    "thesis": "phdthesis|mastersthesis|thesis|thes|dissertation|学位论文|博士论文|硕士论文|d",
    "preprint": "preprint|arxiv|posted-content|预印本",
    "book": "book|monograph|图书|m",
    "engineering": "manual|techreport|report|rprt|software|webpage|elec|web|computer program|工程文档|r|eb/ol",
}.items()}

def read_json(path):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("Duplicate JSON key")
        return obj
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique, parse_constant=int)

def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=2) + "\n")
            stream.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)

def markers(text, tex=False):
    fenced = r"(?ms)^[ \t]{0,3}(`{3,}|~{3,})[^\n]*\n.*?^[ \t]{0,3}\1[`~]*[ \t]*$"
    ignored = (r"(?m)(?<!\\)%[^\n]*|(?s:\\begin\{(?:verbatim\*?|lstlisting|minted)\}.*?\\end\{(?:verbatim\*?|lstlisting|minted)\})"
               if tex else fenced + r"|(?s:<!--.*?-->)|(`+)[^`\n]+\2|\[[^\]\n]+\]\([^\n)]*\)")
    rows = []
    for line, value in enumerate(re.sub(ignored, lambda m: "\n" * m[0].count("\n"), text).splitlines(), 1):
        for match in CITE.finditer(value):
            if match["a"] and (match.start() and re.match(r"[\w@/\\\-]", value[match.start() - 1]) or tex):
                continue
            refs = re.findall(r"@(" + KEY + r")", match["m"] or match["a"] or "")
            if match["t"]:
                refs = [key.strip() for key in match["t"].split(",") if key.strip()]
            if match["n"]:
                for first, last in re.findall(r"(\d+)(?:\s*[–—-]\s*(\d+))?", match["n"]):
                    if len(first) <= 9 and len(last) <= 9 and 0 <= int(last or first) - int(first) <= 1000:
                        refs.extend(range(int(first), int(last or first) + 1))
            rows.append({"line": line, "marker": match[0], "refs": refs})
    return rows

def bib_records(text):
    macros, offset = {}, 0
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
    year = re.search(r"(?<![\d/])(1[89]\d{2}|20\d{2})(?!\d)", DOI.sub("", value))
    parts = (re.match(r"(.+?)\s*\((?:\d{4}[a-z]?|n\.d\.)\)\.\s*(.+?)\.\s*(.*)", value)
             or re.match(r"(.+?)[.。]\s*(.+?)\[(?:J|C|D|M|R|EB/OL)\]\.?(.*)", value, re.I)
             or re.match(r'(.+?)[,，]\s*["“](.+?)["”][,.]?\s*(.*)', value))
    authors, title, venue = parts.groups() if parts else ("", "", "")
    title = re.sub(r"\s*\[(?:preprint|thesis|预印本|学位论文)\]$", "", title, flags=re.I).strip("*")
    return {"raw_text": value, "author": authors, "title": title, "journal": venue.strip(), "year": year[0] if year else "",
            "doi": doi[0] if doi else "", "type": typ[1] if typ else ""}

def text_records(text):
    raw, line = {}, 1
    for n, value in enumerate(text.splitlines(), 1):
        tag, row = TAG.match(value), ROW.match(value)
        label, _, content = value.partition(":" if ":" in value else "：")
        if tag:
            label, content = tag.groups()[:2] if tag[1] else tag.groups()[2:]
        field = FIELDS.get(label.strip())
        if (not value.strip() or label.strip() in {"TY", "ER", "%0"}) and raw:
            yield raw, line
            raw = {}
        if row:
            key = row[1] or row[2]
            yield {**prose_record(row[3]), "id": key.lstrip("@"), "label": key}, n
        elif field:
            line = line if raw else n
            old = raw.get(field)
            raw[field] = old + "; " + content.strip() if field == "author" and old else content.strip()
        elif not raw and not tag and re.search(r"\b(?:19|20)\d{2}\b|10\.\d{4,9}/|\[(?:J|C|D|M|R|EB/OL)\]", value):
            yield prose_record(value.strip().removeprefix("- ")), n
    if raw:
        yield raw, line

def json_rows(data):
    if isinstance(data, dict):
        data = next((data[k] for k in ("references", "items", "records", "bibliography", "entries") if k in data), [data])
    return [row for row in data if isinstance(row, dict) and {"title", "题名", "DOI", "doi"} & row.keys()] if isinstance(data, list) else []

def normalize(raw):
    raw = {key.lower(): value for key, value in raw.items()}
    def get(*keys):
        return next((raw[key] for key in keys if raw.get(key)), "")
    def word(*keys):
        value = get(*keys)
        return str(value).strip() if isinstance(value, (str, int)) and type(value) is not bool else ""
    authors = get("author", "authors", "作者")
    if isinstance(authors, str):
        authors = re.split(r"\s+and\s+|[;；、]", authors)
    authors = [(", ".join(filter(None, (str(a.get("family", "")), str(a.get("given", ""))))) or str(a.get("literal", ""))
                if isinstance(a, dict) else str(a)).strip() for a in authors] if isinstance(authors, list) else []
    issued = get("issued")
    dates = issued.get("date-parts") if isinstance(issued, dict) else None
    year = re.search(r"\b\d{4}\b", word("year", "publication_year", "date", "年份") or str(dates or ""))
    venue = word("journal", "journaltitle", "container-title", "booktitle", "venue", "source", "institution", "school", "archiveprefix")
    doi = unquote(word("doi") or (word("url") if re.match(r"https?://(?:dx\.)?doi\.org/", word("url"), re.I) else ""))
    doi = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", doi, flags=re.I)
    pub = word("type", "entrytype", "publication_type").lower()
    kind = next((kind for kind, names in KIND.items() if pub in names), "unknown")
    if kind in {"unknown", "journal"} and re.search(r"^10\.48550/arxiv\.|\b(?:arxiv|biorxiv|medrxiv)\b", doi + " " + venue, re.I):
        kind = "preprint"
    span = "-".join(filter(None, (word("sp"), word("ep"))))
    return {"key": word("id", "key", "citekey", "citation_key"), "title": word("title", "题名"), "alternate_title": word("alternate_title", "translated-title"),
            "authors": list(filter(None, authors)), "year": year[0] if year else "", "kind": kind, "venue": venue,
            "doi": doi if DOI.fullmatch(doi) else "", "raw_doi": doi, "raw_type": pub, "url": word("url"),
            "publisher": word("publisher", "institution", "school"), "address": word("address", "publisher-place"),
            "volume": word("volume"), "issue": word("number", "issue"), "pages": word("pages", "page") or span,
            "article": word("article-number", "eid", "articlenumber"), "label": word("label"), "raw_text": word("raw_text")}

def norm(value):
    return "".join(c for c in unicodedata.normalize("NFKC", value).casefold() if c.isalnum())

def name_parts(author):
    parts = author.rsplit(None, 1) if "," not in author else author.split(",", 1)[::-1]
    return parts[-1].strip(), " ".join(word[0].upper() + "." for word in re.findall(r"[^\W\d_]+", parts[0] if len(parts) == 2 else ""))

def titles(record):
    return {norm(record[key]) for key in ("title", "alternate_title")} - {""}

def compare(a, b):
    same_doi = a["doi"] and a["doi"].casefold() == b["doi"].casefold()
    same_title = bool(titles(a) & titles(b))
    if not (same_title or same_doi):
        return None
    if a["kind"] != b["kind"] and "unknown" not in {a["kind"], b["kind"]}:
        return "keep", "distinct publication types or versions"
    if a["doi"] and b["doi"] and not same_doi:
        return "keep", "conflicting doi"
    for key in ("year", "volume", "issue", "pages", "article"):
        if a[key] and b[key] and norm(a[key]) != norm(b[key]):
            return "keep", f"conflicting {key}"
    names = [tuple(tuple(map(norm, name_parts(name))) for name in row["authors"]) for row in (a, b)]
    same_authors = names[0] and names[0] == names[1]
    if names[0] and names[1] and not same_authors:
        return "keep", "different author lists"
    if all(r["venue"] for r in (a, b)) and not same_doi and norm(a["venue"]) != norm(b["venue"]):
        return "keep", "different venues"
    if same_doi and (same_title or not titles(a) or not titles(b)):
        return "merge", "same normalized DOI with compatible identity fields"
    if same_title and same_authors and a["year"] and b["year"] and a["kind"] == b["kind"] != "unknown":
        return "merge", "matching title, author order, year and publication type"
    return "keep", "insufficient identity evidence"

def group_records(records):
    groups, buckets, decisions = [], defaultdict(set), []
    for row in records:
        identity = titles(row) | ({row["doi"].casefold()} if row["doi"] else set())
        candidates = sorted(set().union(*(buckets[key] for key in identity)))
        tests = {i: [(other["record_id"], compare(other, row)) for other in groups[i]] for i in candidates}
        matches = [i for i, pairs in tests.items() if all(rule and rule[0] == "merge" for _, rule in pairs)]
        index = matches[0] if len(matches) == 1 else len(groups)
        if index < len(groups):
            groups[index].append(row)
        else:
            groups.append([row])
        for i, pairs in tests.items():
            for other, rule in pairs:
                if rule:
                    action, reason = rule if i == index or rule[0] == "keep" else ("keep", "no unique compatible group")
                    decisions.append({"records": [other, row["record_id"]], "action": action, "reason": reason})
        for key in identity:
            buckets[key].add(index)
    canonical, used, reserved = [], set(), {row["key"] for row in records}
    for group in groups:
        best = max(group, key=lambda row: sum(bool(row[k]) for k in ("title", "authors", "year", "venue", "doi", "pages", "volume", "issue")))
        row = {k: value or next((r[k] for r in group if r[k]), value) for k, value in best.items()}
        if not re.fullmatch(KEY, key := best["key"]) or key.isdecimal() or key in used:
            key = f"ref{best['record_id']}"
            while key in used or key in reserved:
                key += "_"
        used.add(key)
        canonical.append({**row, "key": key, "aliases": list(dict.fromkeys(r["key"] for r in group if r["key"])),
                          "members": [r["record_id"] for r in group]})
    return canonical, decisions

def format_entry(r, style, index):
    names = [name_parts(name) for name in r["authors"]]
    title, year, venue, vol, issue, pages, article, doi, kind, publisher = (r[k] for k in ("title", "year", "venue", "volume", "issue", "pages", "article", "doi", "kind", "publisher"))
    link = "https://doi.org/" + doi if doi else r["url"]
    if style == "bibtex":
        fields = {"author": " and ".join(r["authors"]), "title": title, "year": year, "volume": vol, "number": issue,
                  "pages": re.sub(r"(?<=\d)[–—-](?=\d)", "--", pages), "eid": article, "doi": doi, "url": r["url"], "address": r["address"]}
        fields.update({"journal" if kind == "journal" else "booktitle" if kind == "conference" else "howpublished": venue,
                       "school" if kind == "thesis" else "institution" if kind == "engineering" else "publisher": publisher})
        typ = {"journal": "article", "conference": "inproceedings", "book": "book", "thesis": "mastersthesis" if "master" in r["raw_type"] else "phdthesis" if "phd" in r["raw_type"] else "misc"}.get(kind, "misc")
        return "@" + typ + "{" + r["key"] + ",\n" + "".join("  " + k + " = {" + value + "},\n" for k, value in fields.items() if value) + "}"
    imprint = ": ".join(filter(None, (r["address"], publisher)))
    if style == "gbt7714":
        authors = ", ".join(s + (" " + i.replace(".", "") if i else "") for s, i in names[:3])
        if len(names) > 3:
            authors += ", 等" if re.search(r"[\u3400-\u9fff]", authors) else ", et al."
        tag = {"journal": "[J]", "conference": "[C]", "thesis": "[D]", "book": "[M]", "preprint": "[EB/OL]", "engineering": "[R]"}.get(kind, "")
        publication = ", ".join(filter(None, (venue or imprint, year, vol + (f"({issue})" if issue else ""))))
        separator = "//" if kind == "conference" and venue else ". "
        work = title + tag + separator if title else ""
        return f"[{index}] " + (authors + ". " if authors else "") + work + ". ".join(filter(None, (publication + (": " + (pages or article) if pages or article else ""), link)))
    if style == "apa":
        names = [f"{s}, {i}" if i else s for s, i in names]
        authors = ", ".join(names[:-1]) + ", & " + names[-1] if len(names) > 1 else "".join(names)
        authors = ", ".join(names[:19]) + ", … " + names[-1] if len(names) > 20 else authors
        venue = (f"*{venue}*" if venue else "") + (f", *{vol}*" if vol else "") + (f"({issue})" if issue else "")
        title = (f"*{title}*" if title and kind in {"book", "thesis", "preprint", "engineering"} else title)
        label = {"preprint": " [Preprint]", "thesis": " [Thesis]"}.get(kind, "")
        tail = ", ".join(filter(None, (venue.strip(", "), pages or ("Article " + article if article else ""))))
        return " ".join(filter(None, (authors.rstrip(".") + "." if authors else "", f"({year or 'n.d.'}).",
                                       title.rstrip(".") + label + "." if title else "", tail + "." if tail else "", publisher + "." if publisher and kind != "journal" else "", link)))
    authors = ", ".join((i + " " if i else "") + s for s, i in names)
    pub = ", ".join(filter(None, (venue or imprint, f"vol. {vol}" if vol else "", f"no. {issue}" if issue else "",
                                 ("pp. " if re.search(r"[-–—]", pages) else "p. ") + pages if pages else "", "Art. no. " + article if article else "", year)))
    return f"[{index}] " + ", ".join(filter(None, (authors, f"“{title}”" if title else "", pub, "doi: " + doi if doi else link))) + "."

def paths(value):
    for item in value if isinstance(value, list) else [value]:
        if isinstance(item, dict):
            item = next((item[k] for k in ("path", "file", "filename", "relative_path") if isinstance(item.get(k), str)), None)
        if isinstance(item, str):
            yield item

def run(args):
    case_path, case = args.case_json.resolve(), read_json(args.case_json)
    if not isinstance(case, dict) or type(case.get("case_id")) not in (str, int) or not str(case["case_id"]).strip():
        raise ValueError("case.json needs a nonempty case_id")
    task = (args.task_md or case_path.parent / "task.md").resolve()
    containers = [case] + [case[k] for k in ("inputs", "input", "materials", "files", "constraints") if isinstance(case.get(k), dict)]
    def declared(keys):
        return [case_path.parent / p for data in containers for key in keys.split() for p in paths(data.get(key))]
    found = sorted(p.resolve() for p in case_path.parent.rglob("*") if p.is_file())
    def discover(p):
        ext = p.suffix.lower()
        if ext == ".json" and p != case_path:
            try:
                return bool(json_rows(read_json(p)))
            except ValueError:
                return False
        return ext in {".bib", ".ris", ".enw", ".cnki"} or ext in {".md", ".txt"} and re.search(r"bib|reference|library|cnki|文献|知网", p.stem, re.I)
    libraries = args.bib or declared("bib bib_files library library_path reference_library bibliography bibliography_files reference_files")
    libs = list(dict.fromkeys(p.resolve() for p in (libraries or filter(discover, found))))
    drafts = [args.manuscript] if args.manuscript else declared("manuscript manuscript_path manuscript_file draft draft_path draft_file")
    drafts = list(dict.fromkeys(p.resolve() for p in (drafts or [p for p in found if p.suffix.lower() in TEXT
        and p not in [task, *libs] and p.name.casefold() not in {"readme.md", "instructions.md"}])))
    if len(drafts) != 1 or (draft := drafts[0]).suffix.lower() not in TEXT:
        raise ValueError(f"Select one UTF-8 .md/.txt/.tex manuscript or extraction with --manuscript; found {drafts}")
    text = draft.read_text(encoding="utf-8-sig")
    heading = HEAD.search(text)
    body, embedded = (text[:heading.start()], text[heading.end():]) if heading else (text, "")
    if end := re.search(r"\\end\{thebibliography\}|(?im:^#{1,6}\s+(?:appendix\b|附录))", embedded):
        embedded, tail = embedded[:end.start()], embedded[end.start():]
        body += "\n" * text[heading.start():heading.end() + end.start()].count("\n") + tail
    sources, records, warnings, old = [], [], [], defaultdict(list)
    inputs = [case_path, task, draft, *libs, *args.source, *declared("source_files evidence_files")]
    for path in dict.fromkeys(p.resolve() for p in inputs):
        data = path.read_bytes()
        sources.append({"source_id": f"s{len(sources) + 1}", "path": str(path), "sha256": sha256(data).hexdigest(), "bytes": len(data)})
        if path not in libs and (path != draft or not embedded.strip()):
            continue
        material = embedded if path == draft else data.decode("utf-8-sig")
        readers = {".bib": bib_records, ".json": lambda text: ((row, None) for row in json_rows(json.loads(text)))}
        rows = readers.get(path.suffix.lower(), text_records)(material)
        start, offset = len(records), text.count("\n", 0, heading.end()) if path == draft else 0
        for raw, line in rows:
            records.append({**normalize(raw), "record_id": len(records) + 1, "source_id": sources[-1]["source_id"],
                            "line": line + offset if line else None, "ordinal": len(records) - start + 1})
        if start == len(records):
            warnings.append(f"No bibliography entries found in {path}")
    canonical, decisions = group_records(records)
    for row in (r for r in records if r["label"].isdigit()):
        doi_hits = [r["key"] for r in canonical if row["doi"] and row["doi"].casefold() == r["doi"].casefold()]
        title_hits = [r["key"] for r in canonical if titles(row) & titles(r) and (not row["year"] or row["year"] == r["year"])]
        old[row["label"]].extend(doi_hits or title_hits or [r["key"] for r in canonical if row["record_id"] in r["members"]])
    hints = " ".join(str(d[k]) for d in containers for k in ("citation_style", "reference_style", "bibliography_style", "style") if k in d)
    hint = re.sub(r"gb\s*/?\s*t\s*7714", "gbt7714", hints or task.read_text(encoding="utf-8-sig"), flags=re.I).lower()
    inferred = re.findall(r"\b(?:" + "|".join(STYLES) + r")\b", hint)
    style = args.format or (inferred[0] if len(set(inferred)) == 1 else "all")
    sections = ["# Bibliography candidates (provisional numbering)"]
    for fmt in STYLES if style == "all" else (style,):
        ordered = sorted(canonical, key=lambda r: (tuple(map(norm, r["authors"])), r["year"], norm(r["title"]))) if fmt == "apa" else canonical
        lines = "\n\n".join(format_entry(r, fmt, i) for i, r in enumerate(ordered, 1))
        sections.append(f"## {fmt}\n\n" + (f"```bibtex\n{lines}\n```" if fmt == "bibtex" else lines))
    save(args.work_dir / "citation_index.json", {"sources": sources, "markers": markers(body, draft.suffix.lower() == ".tex"),
         "old_number_candidates": {k: sorted(set(v)) for k, v in old.items()}, "records": records,
         "canonical": canonical, "decisions": decisions, "warnings": warnings})
    save(args.work_dir / "formatted_candidates.md", "\n\n".join(sections) + "\n")
    if args.init_checkpoint and not (result := args.output_dir / "result.json").exists():
        save(result, {"case_id": case["case_id"], "status": "partial", "sources": sources, "change_records": [],
                      "uncertainty": ["Citation editing and source verification are pending."]})
    print(f"{len(records)} records -> {len(canonical)} candidates; {args.work_dir / 'citation_index.json'}")

def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    for name, default in (("case-json", "/input/case.json"), ("task-md", None), ("work-dir", "/app/work"), ("output-dir", "/app/output"), ("manuscript", None)):
        parser.add_argument("--" + name, type=Path, default=default)
    for flag in ("--bib", "--source"):
        parser.add_argument(flag, nargs="+", action="extend", type=Path, default=[])
    parser.add_argument("--format", choices=(*STYLES, "all"))
    parser.add_argument("--init-checkpoint", action="store_true")
    return parser.parse_args()
if __name__ == "__main__":
    try:
        run(arguments())
    except (OSError, ValueError) as error:
        raise SystemExit(f"inspect_citations: {error}")
