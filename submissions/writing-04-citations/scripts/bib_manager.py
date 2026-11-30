#!/usr/bin/env python3
"""Normalize, audit, deduplicate and format local bibliography exports."""
from __future__ import annotations

import argparse
from collections import defaultdict
from difflib import SequenceMatcher
import hashlib
import json
from pathlib import Path
import re
import sys
import unicodedata as ud
from urllib.parse import quote, unquote, urlsplit

from citation_contract import atomic_write, issue, read_json

LIB_EXT = {".bib", ".ris", ".json", ".txt", ".enw"}
STYLES = ("gbt7714", "apa", "ieee", "bibtex")
TYPES = {
    "journal": "journal article-journal article periodical journal-article jour jfull j 杂志 期刊",
    "conference": "conference paper-conference inproceedings proceedings conference-paper conf cpaper c 会议",
    "preprint": "preprint posted-content arxiv 预印本",
    "thesis": "thesis phdthesis mastersthesis thes dissertation d 学位 学位论文",
    "book": "book monograph m 图书 专著",
    "engineering": "engineering report techreport standard webpage web elec rprt std computer-program software "
                   "online manual dataset document eb/ol r s 工程文档 网页 电子资源 报告 标准",
}
TYPE_BY_NAME = {tag: kind for kind, tags in TYPES.items() for tag in tags.split()}
TYPE_BY_NAME.update({"journal article": "journal", "conference paper": "conference", "web page": "engineering"})
TEXT_KEYS = {
    "标题": "title", "题名": "title", "篇名": "title", "英文篇名": "title_en", "英文题名": "title_en",
    "作者": "author", "英文作者": "author_en", "作者英文名": "author_en",
    "来源": "venue", "期刊": "journal", "学位授予单位": "school", "机构": "institution",
    "出版者": "publisher", "出版地": "address", "年": "year", "年份": "year", "出版年": "year",
    "发表时间": "date", "卷": "volume", "期": "issue", "页码": "pages",
    "文献类型": "type", "类型": "type", "网址": "url", "链接": "url", "参考文献号": "number",
}
TEXT_KEYS.update({k: k for k in ("author", "title", "year", "venue", "journal", "volume", "issue",
                                  "pages", "doi", "url", "type", "language", "number")})
TEX_ACCENTS = dict(zip("'"+chr(96)+"^\"~=.uvHckrb", "\u0301\u0300\u0302\u0308\u0303\u0304\u0307"
                                                             "\u0306\u030c\u030b\u0327\u0328\u030a\u0331"))
TEX_SPECIAL = {"ae": "æ", "AE": "Æ", "oe": "œ", "OE": "Œ", "o": "ø", "O": "Ø",
               "l": "ł", "L": "Ł", "ss": "ß", "textendash": "–", "textemdash": "—",
               "textbackslash": "\\", "textasciicircum": "^", "textasciitilde": "~"}
RANGE = re.compile(r"(?<=\w)\s*(?:--+|[–—])\s*(?=\w)")
YEAR = re.compile(r"(?<!\d)(?:1[0-9]{3}|2[0-9]{3})(?!\d)")
KEY = re.compile(r"^[\w.:\-+/]+$")
CJK = re.compile(r"[\u3400-\u9fff]")
DOI_PREFIX = re.compile(r"10(?:\.[0-9]+)+/(.+)\Z")
DOI_PROXY = re.compile(r"^https?://(?:dx\.)?doi\.org/", re.I)
MAX_REVIEW_CANDIDATES = 40


def fingerprint(path, kind, raw=None):
    raw = path.read_bytes() if raw is None else raw
    digest = hashlib.sha256(raw).hexdigest()
    return {"source_id": f"{kind}-{digest[:16]}", "kind": kind, "path": str(path.resolve()),
            "bytes": len(raw), "sha256": digest}


def tex_plain(value):
    def accent(match):
        char = (match[2] or match[3]).replace(r"\i", "i").replace(r"\j", "j")
        return ud.normalize("NFC", char + TEX_ACCENTS[match[1]])

    chars = re.escape("".join(TEX_ACCENTS))
    value = re.sub(r"\\([" + chars + r"])\s*(?:\{(\\[ij]|[^{}])\}|([a-zA-Z]))", accent, value)
    value = re.sub(r"~", " ", value)
    value = re.sub(r"\\([A-Za-z]+)(?:\{\}|(?![A-Za-z]))",
                   lambda m: TEX_SPECIAL.get(m[1], m[0]), value)
    value = re.sub(r"(?<!\\)[{}]", "", value)
    return re.sub(r"\\([&%_$#{}])", r"\1", value)


def text_field(value):
    if isinstance(value, list):
        for entry in value:
            if selected := text_field(entry):
                return selected
        return ""
    return " ".join(str(value).split()) if type(value) in (str, int, float) else ""


def selection(record, *keys):
    for key in keys:
        value = text_field(record.get(key))
        if value:
            return value
    return ""


def norm(value):
    return "".join(c for c in ud.normalize("NFKC", value).casefold() if c.isalnum())


def name_norm(value):
    return norm("".join(c for c in ud.normalize("NFKD", value) if not ud.combining(c)))


def normalize_doi(value):
    value = re.sub(r"^doi\s*:\s*", "", value.strip(), flags=re.I)
    if DOI_PROXY.match(value):
        try:
            value = unquote(urlsplit(value).path[1:])
        except ValueError:
            return ""
    match = DOI_PREFIX.fullmatch(value)
    if match and not (match[1][0].isspace() or match[1][-1].isspace()) and all(
        ud.category(c)[0] in "LMNPS" or ud.category(c) == "Zs" for c in match[1]
    ):
        return value.casefold()
    return ""


def doi_link(value):
    return "https://doi.org/" + quote(value, safe="/;:().-")


class BibParser:
    """BibTeX values with nested groups, quoted values, macros and concatenation."""

    MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
    SPACE = re.compile(r"(?:\s+|%[^\n]*)*")
    TOKEN = re.compile(r"[^ \t\r\n\"{}()=,#%]+")
    ENTRY = re.compile(r"@([a-z]+)\s*([({])", re.I)

    def __init__(self, text):
        self.text = text
        self.position = 0
        self.macros = {month: str(i) for i, month in enumerate(self.MONTHS, 1)}

    def skip(self):
        self.position = self.SPACE.match(self.text, self.position).end()

    def char(self):
        self.skip()
        return self.text[self.position:self.position + 1]

    def take(self, expected):
        if self.char() != expected:
            line = self.text.count("\n", 0, self.position) + 1
            raise ValueError(f"BibTeX line {line}: expected {expected!r}")
        self.position += 1

    def group(self, left, right):
        self.take(left)
        start = pos = self.position
        depth = 0
        while pos < len(self.text):
            char = self.text[pos]
            if char == "\\":
                pos += 2
                continue
            if char == right and not depth:
                self.position = pos + 1
                return self.text[start:pos]
            if char == "{" or left == "(" and char == "(":
                depth += 1
            elif char == "}" or left == "(" and char == ")":
                depth -= 1
            pos += 1
        raise ValueError(f"Unclosed BibTeX group at character {start}")

    def token(self):
        self.skip()
        match = self.TOKEN.match(self.text, self.position)
        if not match:
            raise ValueError(f"Expected BibTeX identifier at character {self.position}")
        self.position = match.end()
        return match[0]

    def value(self):
        pieces = []
        while True:
            char = self.char()
            if char in ('{', '"'):
                pieces.append(self.group(char, "}" if char == "{" else char))
            else:
                token = self.token()
                pieces.append(self.macros.get(token.casefold(), token))
            if self.char() != "#":
                return "".join(pieces)
            self.position += 1

    def records(self):
        rows = []
        previous_entry, line = 0, 1
        while True:
            self.skip()
            match = self.ENTRY.search(self.text, self.position)
            if not match:
                break
            kind, left = match[1].lower(), match[2]
            right = "}" if left == "{" else ")"
            line += self.text.count("\n", previous_entry, match.start())
            previous_entry = match.start()
            self.position = match.end() - 1
            if kind == "comment":
                self.group(left, right)
                continue
            self.take(left)
            if kind == "preamble":
                self.value()
                self.take(right)
                continue
            row = {"type": kind}
            if kind != "string":
                row.update(id=self.token(), _line=line)
                if self.char() != right:
                    self.take(",")
            while self.char() != right:
                field = self.token().lower()
                self.take("=")
                value = self.value()
                if kind == "string":
                    self.macros[field] = value
                else:
                    row[field] = value
                if self.char() != right:
                    self.take(",")
            self.take(right)
            if kind != "string":
                rows.append(row)
        by_key = {row["id"]: row for row in rows}
        for row in rows:
            parent = by_key.get(row.get("crossref"))
            if parent and parent is not row:
                for field in ("year", "publisher", "address", "editor"):
                    if field in parent:
                        row.setdefault(field, parent[field])
                if "title" in parent:
                    row.setdefault("booktitle", parent["title"])
        return rows


def tagged_records(text, ris=True):
    aliases = {
        "TY": "type", "ID": "id", "AN": "accession", "TI": "title", "T1": "title", "TT": "title_en",
        "PY": "year", "Y1": "date", "DA": "date", "JO": "journal", "JF": "journal", "JA": "shortjournal",
        "T2": "venue", "BT": "booktitle", "VL": "volume", "IS": "issue", "SP": "startpage", "EP": "endpage",
        "DO": "doi", "UR": "url", "PB": "publisher", "CY": "address", "LA": "language", "AB": "abstract",
        "M3": "genre", "SN": "isbn",
    } if ris else {
        "0": "type", "F": "id", "T": "title", "D": "year", "J": "journal", "B": "booktitle",
        "V": "volume", "N": "issue", "P": "pages", "R": "doi", "U": "url", "I": "publisher",
        "C": "address", "X": "abstract",
    }
    rows, row, last = [], {}, None
    pattern = re.compile(r"^([A-Z0-9]{2})\s*-\s*(.*)$" if ris else r"^%([A-Z0-9])\s+(.*)$")
    for line, raw in enumerate(text.splitlines(), 1):
        match = pattern.match(raw)
        if not match:
            if not ris and not raw.strip() and row:
                rows.append(row)
                row, last = {}, None
            elif raw.strip() and last and isinstance(row[last], str):
                row[last] += " " + raw.strip()
            continue
        tag, value = match[1], match[2].strip()
        if tag in {"TY", "0", "ER"}:
            if row:
                rows.append(row)
            row, last = {}, None
        if tag == "ER":
            continue
        row.setdefault("_line", line)
        if tag in ({"AU", "A1", "A2", "ED"} if ris else {"A", "E"}):
            row.setdefault("_names_" + tag, []).append(value)
            last = None
        elif tag in aliases and value:
            last = aliases[tag]
            row.setdefault(last, value)
        else:
            last = None
    if row:
        rows.append(row)
    for row in rows:
        row["authors"] = row.get("_names_AU") or row.get("_names_A1") or row.get("_names_A") or []
        row["editors"] = row.get("_names_ED") or row.get("_names_A2") or row.get("_names_E") or []
    return rows


def text_records(text):
    if re.search(r"(?m)^%[0T]\s", text):
        return tagged_records(text, ris=False)
    rows, row = [], {}
    labels = re.compile(r"^\s*([A-Za-z][A-Za-z _]{1,25}|[\u3400-\u9fff]{1,12})\s*[:：=]\s*(.*)$")
    tagged = re.compile(r"^\s*(?:\[\s*(\d+)\s*\]\s*)?(.+?)[.．。]\s*(.+?)\s*"
                        r"\[([JCDMRSPN]|EB/OL|J/OL)\]\s*[.．。]?\s*(.*)$", re.I)
    for line, raw in enumerate(text.splitlines(), 1):
        match = labels.match(raw)
        if match and match[1].casefold() in TEXT_KEYS:
            field = TEXT_KEYS[match[1].casefold()]
            if field == "title" and row.get("title"):
                rows.append(row)
                row = {}
            row.setdefault("_line", line)
            row[field] = match[2].strip()
            continue
        if not raw.strip() and row.get("title"):
            rows.append(row)
            row = {}
            continue
        match = tagged.match(raw)
        if match:
            if row:
                rows.append(row)
                row = {}
            number, authors, title, kind, tail = match.groups()
            year = YEAR.search(tail)
            doi = re.search(r"(?:https?://(?:dx\.)?doi\.org/|\bdoi\s*[:：]\s*)(\S+)", tail, re.I)
            tail_parts = tail[year.end():] if year else ""
            locator = re.match(r"\s*[,，]\s*([^:：.(（]+)?(?:\s*[（(]([^）)]+)[）)])?"
                               r"(?:\s*[:：]\s*([^。.\s]+))?", tail_parts)
            if not locator:
                locator = re.match(r"\s*[:：]\s*([^。.\s]+)", tail_parts)
                volume, issue_no, pages = "", "", locator[1] if locator else ""
            else:
                volume, issue_no, pages = locator.groups()
            venue = tail[:year.start()].strip(" ,，.．。") if year else tail.strip(" .。")
            rows.append({"_line": line, "number": number, "author": authors, "title": title,
                         "type": "J" if kind.upper() == "J/OL" else kind,
                         "venue": venue, "year": year[0] if year else "", "volume": volume,
                         "issue": issue_no, "pages": pages,
                         "doi": doi[1].rstrip("。.,;") if doi else ""})
    if row:
        rows.append(row)
    return rows


def json_records(value):
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        if value.get("title"):
            return [value]
        for key in ("references", "items", "records", "bibliography", "entries"):
            items = value.get(key)
            if isinstance(items, dict):
                return [dict(row, id=row.get("id", k)) for k, row in items.items() if isinstance(row, dict)]
            if isinstance(items, list):
                return items
        if value and all(isinstance(row, dict) and row.get("title") for row in value.values()):
            return [dict(row, id=row.get("id", k)) for k, row in value.items()]
    return []


def split_names(value, bib=False):
    if isinstance(value, list):
        return value
    if not isinstance(value, str):
        return []
    if bib:
        depth, start, names = 0, 0, []
        for part in re.finditer(r"(?<!\\)[{}]|\s+and\s+", value, re.I):
            if part[0] == "{":
                depth += 1
            elif part[0] == "}":
                depth -= 1
            elif depth == 0:
                names.append(value[start:part.start()])
                start = part.end()
        return names + [value[start:]]
    pattern = r"\s*[;；、]\s*|\s+and\s+" if not CJK.search(value) else r"\s*[,，;；、]\s*"
    return re.split(pattern, value, flags=re.I)


def author_name(value):
    if isinstance(value, dict):
        if value.get("literal"):
            return {"literal": text_field(value["literal"])}
        return {key: text_field(value[key]) for key in ("family", "given", "suffix") if value.get(key)}
    if not isinstance(value, str):
        return {}
    value = value.strip()
    if value.startswith("{") and value.endswith("}") and value.count("{") == value.count("}") == 1:
        return {"literal": tex_plain(value)}
    value = tex_plain(value)
    if not value or value.casefold() in {"others", "et al.", "等"}:
        return {}
    if "," in value:
        parts = [p.strip() for p in value.split(",")]
        return {"family": parts[0], "given": parts[-1], **({"suffix": parts[1]} if len(parts) == 3 else {})}
    words = value.split()
    if len(words) == 1 or CJK.search(value):
        return {"family": value}
    if words[0].isupper() and all(re.fullmatch(r"(?:[A-Z]\.?){1,4}", word) for word in words[1:]):
        return {"family": words[0].title(), "given": " ".join(words[1:])}
    family_start = len(words) - 1
    while family_start > 1 and words[family_start - 1][:1].islower():
        family_start -= 1
    return {"family": " ".join(words[family_start:]), "given": " ".join(words[:family_start])}


def author_list(value, bib=False):
    return [name for raw in split_names(value, bib) if (name := author_name(raw))]


def missing_fields(record):
    fields = ["title", "authors", "year"]
    kind = record["pub_type"]
    if kind in {"journal", "conference", "book", "thesis", "preprint"}:
        fields.append("venue")
    if kind == "journal":
        fields.extend(("volume", "issue"))
    if kind in {"journal", "conference"} and not record["article_number"]:
        fields.append("pages")
    fields.append("doi")
    return [key for key in fields if not record.get(key) and (key != "authors" or not record["editors"])]


def normalize_record(raw, source, ordinal):
    row = {str(key).casefold(): value for key, value in raw.items()}
    bib = Path(source["path"]).suffix.lower() == ".bib"
    extra = {key: selection(row, key) for key in
             ("publisher", "address", "school", "institution", "edition", "language", "abstract", "genre", "isbn")}
    extra["address"] = extra["address"] or selection(row, "publisher-place", "place")
    extra["school"] = extra["school"] or selection(row, "university")
    extra["container_title_short"] = selection(row, "shortjournal", "container-title-short")
    extra["accessed"] = selection(row, "urldate")
    if not extra["accessed"] and isinstance(row.get("accessed"), dict):
        parts = row["accessed"].get("date-parts")
        if isinstance(parts, list) and parts and isinstance(parts[0], list):
            extra["accessed"] = "-".join(str(n).zfill(2) for n in parts[0])
    kind = selection(row, "pub_type", "type").casefold()
    subtype = selection(row, "entrysubtype").casefold()
    pub_type = TYPE_BY_NAME.get(subtype) or TYPE_BY_NAME.get(kind, "unknown")
    venue = selection(row, "container-title", "journaltitle", "journal", "booktitle", "venue",
                      "repository", "archive", "eprinttype", "archiveprefix", "howpublished")
    if (pub_type in {"unknown", "engineering", "journal"} and
            (re.match(r"^(?:arxiv|biorxiv|medrxiv|ssrn|research square)\b", venue, re.I) or
             selection(row, "eprinttype", "archiveprefix").casefold() == "arxiv")):
        pub_type = "preprint"
    degree = ""
    if pub_type == "thesis":
        venue = venue or extra["school"] or extra["institution"] or extra["publisher"]
        degree = ("master" if kind == "mastersthesis" or "master" in extra["genre"].lower()
                  else "phd" if kind == "phdthesis" or "doctoral" in extra["genre"].lower() else "")
    if pub_type in {"book", "engineering", "preprint"}:
        venue = venue or extra["publisher"] or extra["institution"]
    year_text = selection(row, "year", "date", "issued", "published")
    issued = row.get("issued")
    if not year_text and isinstance(issued, dict):
        dates = issued.get("date-parts")
        if isinstance(dates, list) and dates and isinstance(dates[0], list) and dates[0]:
            year_text = text_field(dates[0][0])
        else:
            year_text = selection(issued, "literal", "raw")
    year = YEAR.search(year_text)
    pages = selection(row, "pages", "page")
    start, end = selection(row, "startpage", "sp"), selection(row, "endpage", "ep")
    pages = pages or (f"{start}-{end}" if start and end and end != start else start or end)
    article = selection(row, "article_number", "article-number", "eid")
    if article and pages == article:
        pages = ""
    raw_doi = row.get("doi")
    raw_doi = raw_doi.strip() if isinstance(raw_doi, str) else text_field(raw_doi)
    url = selection(row, "url", "link")
    raw_doi = raw_doi or (url if DOI_PROXY.match(url) else "")
    doi = normalize_doi(raw_doi.replace(r"\{", "{").replace(r"\}", "}") if bib else raw_doi)
    locator = {"source_id": source["source_id"], "path": source["path"], "sha256": source["sha256"],
               "record": ordinal}
    if row.get("_line"):
        locator["line"] = row["_line"]
    native_id = selection(row, "ref_id", "id", "citation-key", "key")
    explicit_number = selection(row, "citation_number", "reference_number", "number_label")
    if not explicit_number and not bib:
        explicit_number = selection(row, "number")
    ref = {
        "ref_id": native_id, "title": tex_plain(selection(row, "title")) if bib else selection(row, "title"),
        "authors": author_list(row.get("authors") or row.get("author") or row.get("creator"), bib),
        "editors": author_list(row.get("editor") or row.get("editors"), bib),
        "year": year[0] if year else "", "venue": tex_plain(venue) if bib else venue,
        "volume": selection(row, "volume"), "issue": selection(row, "issue", "number") if bib else selection(row, "issue"),
        "pages": RANGE.sub("-", pages), "article_number": article, "doi": doi, "url": url,
        "pub_type": pub_type, "sha256": source["sha256"], "origins": [locator], "aliases": [native_id] if native_id else [],
        "alternate_titles": [tex_plain(x) if bib else x for key in
                             ("title_en", "title_zh", "translated_title", "original-title", "translation",
                              "translated-title", "originaltitle")
                             if (x := selection(row, key))],
        "author_aliases": author_list(row.get("author_en") or row.get("translated_author"), bib),
        "related_dois": [normalize_doi(x) for key in ("published_doi", "preprint_doi", "related_doi",
                                                     "published-doi", "preprint-doi")
                         if (x := selection(row, key)) and normalize_doi(x)],
        "source_number": int(explicit_number) if re.fullmatch(r"[0-9]{1,8}", explicit_number) else None,
        "invalid_doi": raw_doi if raw_doi and not doi else "",
        "accession": selection(row, "accession", "eprint", "arxiv"),
        "degree": degree, **extra,
    }
    ref["missing_fields"] = missing_fields(ref)
    return ref


def load_library(paths, dedup=True, keep_versions=False):
    sources, references, warnings = [], [], []
    ids = set()
    for path in dict.fromkeys(Path(p).resolve() for p in paths):
        raw = path.read_bytes()
        source = fingerprint(path, "bibliography", raw)
        sources.append(source)
        content = raw.decode("utf-8-sig")
        if "\ufffd" in content:
            warnings.append(issue("REPLACEMENT_CHARACTER", "Bibliography contains U+FFFD.", path=str(path)))
        ext = path.suffix.lower()
        if ext == ".bib":
            records = BibParser(content).records()
        elif ext == ".ris":
            records = tagged_records(content)
        elif ext == ".json":
            records = json_records(read_json(path))
        elif ext in {".txt", ".enw"}:
            records = text_records(content)
        else:
            raise ValueError(f"Unsupported bibliography format {path.suffix}: {path}")
        if not records:
            warnings.append(issue("NO_PARSED_RECORDS", "No supported entry found.", path=str(path)))
        for i, row in enumerate(records, 1):
            if not isinstance(row, dict):
                warnings.append(issue("MALFORMED_ENTRY", "Expected a record object.", path=str(path), record=i))
                continue
            record = normalize_record(row, source, i)
            candidate = record["ref_id"]
            if not KEY.fullmatch(candidate) or re.fullmatch(r"\d+", candidate) or candidate in ids:
                candidate = "ref-" + source["sha256"][:10] + f"-{i}"
            while candidate in ids:
                candidate += "-2"
            ids.add(candidate)
            record["ref_id"] = candidate
            references.append(record)
    if dedup:
        canonical, aliases, decisions = deduplicate(references, keep_versions)
    else:
        canonical, aliases, decisions = references, {r["ref_id"]: r["ref_id"] for r in references}, []
    return {"references": canonical, "raw_references": references, "aliases": aliases,
            "sources": sources, "warnings": warnings, "decisions": decisions}


def author_keys(record):
    names = record["authors"] or record["editors"]
    keys = set()
    for name in (names[:1] + record["author_aliases"][:1]):
        family = name_norm(name.get("family") or name.get("literal", ""))
        given = name_norm(name.get("given", ""))
        if family:
            keys.add((family, given))
    return keys


def same_author(left, right):
    for lf, lg in author_keys(left):
        for rf, rg in author_keys(right):
            if lf == rf and (not lg or not rg or lg == rg or
                             min(len(lg), len(rg)) == 1 and lg[0] == rg[0]):
                return True
    return False


def title_keys(record):
    return {norm(x) for x in [record["title"], *record["alternate_titles"]] if norm(x)}


def author_families(record):
    return [name_norm(x.get("family") or x.get("literal", "")) for x in record["authors"]]


def decide(left, right, keep_versions=False):
    lt, rt = title_keys(left), title_keys(right)
    intersection = lt & rt
    first = same_author(left, right)
    ldoi, rdoi = left["doi"], right["doi"]
    kinds = {left["pub_type"], right["pub_type"]}
    cross_version = "preprint" in kinds and bool(kinds & {"journal", "conference"})
    explicit_version = bool(ldoi and ldoi in right["related_dois"] or rdoi and rdoi in left["related_dois"])
    same_kind = len(kinds) == 1 or "unknown" in kinds
    years = [r["year"] for r in (left, right)]
    distance = abs(int(years[0]) - int(years[1])) if all(years) else None
    if cross_version and keep_versions:
        return False, "version_specific_citation_requested"
    if ldoi and ldoi == rdoi:
        if not (same_kind or cross_version) or lt and rt and not intersection and author_keys(left) and author_keys(right) and not first:
            return False, "identical_doi_with_conflicting_title_author_or_type"
        return True, "exact_normalized_doi"
    if not (same_kind or cross_version):
        return False, "publication_types_distinct"
    if cross_version:
        if explicit_version and (first or intersection):
            return True, "declared_version_link_with_corroboration"
        la, ra = author_families(left), author_families(right)
        if intersection and first and la and la == ra and distance is not None and distance <= 1:
            return True, "preprint_formal_exact_title_author_list_near_year"
        return False, "version_equivalence_needs_title_author_list_year_or_version_link"
    if ldoi and rdoi and ldoi != rdoi:
        return False, "conflicting_dois"
    if not first or distance != 0:
        return False, "first_author_or_year_not_confirmed"
    locators = ("volume", "issue", "pages", "article_number")
    if any(left[k] and right[k] and norm(left[k]) != norm(right[k]) for k in locators):
        return False, "conflicting_publication_locators"
    language_variant = bool(intersection and norm(left["title"]) != norm(right["title"]))
    if (not language_variant and left["venue"] and right["venue"] and norm(left["venue"]) != norm(right["venue"])
            and not any(left[k] and right[k] for k in ("pages", "article_number"))):
        return False, "unconfirmed_different_venues"
    la, ra = author_families(left), author_families(right)
    if len(la) > 1 and len(la) == len(ra) and la[1:] != ra[1:]:
        return False, "conflicting_coauthors"
    if intersection and max(map(len, intersection)) >= (4 if any(CJK.search(x) for x in intersection) else 8):
        return True, "normalized_title_or_explicit_translation_first_author_year"
    same_venue = norm(left["venue"]) and norm(left["venue"]) == norm(right["venue"])
    same_locator = any(left[k] and norm(left[k]) == norm(right[k]) for k in ("pages", "article_number"))
    if same_venue and same_locator:
        def tokens(value):
            return sorted(re.findall(r"[^\W_]+", ud.normalize("NFKC", value).casefold()))
        high_similarity = any(SequenceMatcher(None, a, b, autojunk=False).ratio() >= .95 for a in lt for b in rt)
        if high_similarity and tokens(left["title"]) == tokens(right["title"]):
            return True, "title_token_variant_similarity_first_author_year_and_locator"
    return False, "title_differs_same_author_year"


def canonical_version(records):
    ranks = {"journal": 5, "conference": 4, "book": 3, "thesis": 3, "engineering": 3, "preprint": 2}
    winner = max(records, key=lambda r: (ranks.get(r["pub_type"], 0), bool(r["doi"]), -len(r["missing_fields"])))
    merged = dict(winner)
    merged["origins"] = [origin for row in records for origin in row["origins"]]
    merged["aliases"] = list(dict.fromkeys(key for row in records for key in [row["ref_id"], *row["aliases"]]))
    merged["alternate_titles"] = list(dict.fromkeys(t for r in records for t in [r["title"], *r["alternate_titles"]]
                                                    if t and t != winner["title"]))
    merged["versions"] = [{key: row[key] for key in ("ref_id", "pub_type", "title", "doi", "invalid_doi",
                                                    "url", "year", "venue", "origins")} for row in records]
    fields = ("title", "authors", "editors", "year", "venue", "volume", "issue", "pages", "article_number",
              "doi", "url", "publisher", "address", "school", "institution", "edition", "abstract",
              "language", "container_title_short", "accessed", "degree")
    merged["field_sources"] = {key: winner["ref_id"] for key in (*fields, "pub_type") if winner[key]}
    conflicts = []
    for row in records:
        if row is winner or row["pub_type"] not in {winner["pub_type"], "unknown"}:
            continue
        for field in fields:
            if row[field] and not merged[field]:
                merged[field] = row[field]
                merged["field_sources"][field] = row["ref_id"]
            elif field in {"year", "volume", "issue", "pages", "article_number"} and row[field] and row[field] != merged[field]:
                conflicts.append({"field": field, "kept": merged[field], "other": row[field], "ref_id": row["ref_id"]})
    merged["conflicts"] = conflicts
    merged["missing_fields"] = missing_fields(merged)
    return merged


def deduplicate(records, keep_versions):
    groups, membership, indexed = [], {}, defaultdict(list)
    decisions = []
    for record in records:
        rid = record["ref_id"]
        exact = [("doi", doi) for doi in [record["doi"], *record["related_dois"]] if doi]
        exact.extend(("title", title) for title in sorted(title_keys(record)))
        approximate = [("author_year", family, record["year"])
                       for family, _ in sorted(author_keys(record)) if record["year"]]
        potential = dict.fromkeys(r for key in exact for r in indexed[key])
        limited = False
        for key in approximate:
            limited |= len(indexed[key]) > MAX_REVIEW_CANDIDATES
            potential.update(dict.fromkeys(indexed[key][-MAX_REVIEW_CANDIDATES:]))
        considered, eligible = set(), {}
        for candidate in potential:
            other_group = membership[candidate]
            if other_group in considered:
                continue
            considered.add(other_group)
            checks = [(other, *decide(record, other, keep_versions)) for other in groups[other_group]]
            if all(ok for _, ok, _ in checks):
                eligible[other_group] = {row["ref_id"]: reason for row, _, reason in checks}
            else:
                decisions.append(issue("kept_separate", next(reason for _, ok, reason in checks if not ok),
                                       ref_id=rid, other_ref_ids=[r["ref_id"] for r, _, _ in checks]))
        if len(eligible) == 1:
            group, evidence = next(iter(eligible.items()))
            reason = ("exact_normalized_doi" if "exact_normalized_doi" in evidence.values()
                      else next(iter(evidence.values())))
            decisions.append(issue("merged", reason, ref_id=rid, other_ref_ids=list(evidence), pair_reasons=evidence))
        else:
            group = len(groups)
            groups.append([])
            if eligible or limited:
                decisions.append(issue("kept_separate",
                                       "ambiguous_multiple_matching_groups" if eligible else "fuzzy_candidate_limit",
                                       ref_id=rid))
        groups[group].append(record)
        membership[rid] = group
        for key in set(exact + approximate):
            indexed[key].append(rid)
    canonical = [canonical_version(group) for group in groups]
    aliases = {rid: canonical[group]["ref_id"] for rid, group in membership.items()}
    for decision in decisions:
        decision["canonical_ref_id"] = aliases[decision["ref_id"]]
    return canonical, aliases, decisions


def given_initials(name):
    words = re.findall(r"[^\W\d_]+(?:[-‐][^\W\d_]+)*", name)
    return " ".join("-".join(part[0].upper() + "." for part in re.split("[-‐]", word)) for word in words)


def name_string(name, style):
    if name.get("literal"):
        return name["literal"]
    family, given = name.get("family", ""), name.get("given", "")
    suffix = name.get("suffix", "")
    if CJK.search(family + given):
        return family + given
    initials = given_initials(given)
    if style == "apa":
        return ", ".join(x for x in (family, initials, suffix) if x)
    if style == "ieee":
        return " ".join(x for x in (initials, family, suffix) if x)
    if style == "bibtex":
        return ", ".join(x for x in (family, suffix, given) if x)
    return " ".join(x for x in (family.upper(), initials.replace(".", ""), suffix) if x)


def author_string(record, style):
    names = record["authors"] or record["editors"]
    parts = [name_string(name, style) for name in names]
    if style == "apa":
        if len(parts) > 20:
            return ", ".join(parts[:19]) + ", … " + parts[-1]
        if len(parts) > 1:
            return ", ".join(parts[:-1]) + ", & " + parts[-1]
    if style == "gbt7714" and len(parts) > 3:
        return ", ".join(parts[:3]) + (", 等" if CJK.search(record["title"]) else ", et al.")
    if style == "ieee":
        if len(parts) > 6:
            return parts[0] + " et al."
        if len(parts) > 1:
            return ", ".join(parts[:-1]) + (" and " if len(parts) == 2 else ", and ") + parts[-1]
    return ", ".join(parts)


def apa_sort_key(record):
    names = record["authors"] or record["editors"]
    return (tuple(norm(name_string(n, "apa")) for n in names) or (norm(record["title"]),),
            record["year"], norm(record["title"]))


def apa_suffixes(records):
    groups = defaultdict(list)
    for record in sorted(records, key=apa_sort_key):
        authors, year, _ = apa_sort_key(record)
        groups[(authors, year)].append(record["ref_id"])

    def letters(index):
        prefix, character = divmod(index, 26)
        return (letters(prefix - 1) if prefix else "") + chr(97 + character)

    return {key: letters(index) for keys in groups.values() if len(keys) > 1 for index, key in enumerate(keys)}


def sentence_case(title):
    # Preserve case in supplied acronyms, proper names and mixed-case tokens.
    return re.sub(r"(^|:\s+)([a-z])", lambda m: m[1] + m[2].upper(), title)


def markdown(value):
    return re.sub(r"([\\*_\[\]<>])", r"\\\1", value).replace(chr(96), "\\" + chr(96))


def venue_imprint(r, venue):
    publisher = markdown(r["publisher"]) or venue
    return (markdown(r["address"]) + ": " if r["address"] else "") + publisher if publisher else ""


def format_reference(r, style, year_suffix=""):
    names = markdown(author_string(r, style))
    raw_title = r["title"] or "[缺题名]"
    title = markdown(sentence_case(raw_title) if style == "apa" else raw_title)
    venue = markdown(r["venue"])
    year = r["year"] or ("n.d." if style == "apa" else "[缺年份]")
    if year_suffix:
        year += ("-" if year == "n.d." else "") + year_suffix
    volume, issue_no = markdown(r["volume"]), markdown(r["issue"])
    pages = markdown(r["pages"].replace("-", "–"))
    article = markdown(r["article_number"])
    publisher, address = markdown(r["publisher"]), markdown(r["address"])
    doi, url = (doi_link(r["doi"]) if r["doi"] else ""), r["url"]
    if not doi and DOI_PROXY.match(url):
        url = ""
    kind = r["pub_type"]
    if style == "gbt7714":
        label = {"journal": "J", "conference": "C", "preprint": "EB/OL", "thesis": "D",
                 "book": "M", "engineering": "EB/OL" if url or doi else "R", "unknown": "Z"}[kind]
        if kind == "journal":
            serial = volume + (f"({issue_no})" if issue_no else "")
            detail = ", ".join(x for x in (venue, year, serial) if x)
        elif kind == "conference":
            detail = ", ".join(x for x in (venue, venue_imprint(r, ""), year) if x)
        else:
            imprint = venue_imprint(r, venue)
            detail = ", ".join(x for x in (imprint, year) if x)
        if pages or article:
            detail += ": " + (pages or article)
        delimiter = "//" if kind == "conference" else ". "
        access = (f"[{r['accessed']}]" if r["accessed"] and label.endswith("/OL") else "")
        ending = (f" {url}." if url and (label.endswith("/OL") or not doi) else "") + (
            f" DOI:{quote(r['doi'], safe='/;:().-')}." if doi else "")
        return f"{names + '. ' if names else ''}{title}[{label}]{delimiter}{detail}{access}.{ending}"
    if style == "apa":
        work = title
        if kind == "journal":
            lead = ", ".join(x for x in (f"*{venue}*" if venue else "",
                                         f"*{volume}*{f'({issue_no})' if issue_no else ''}" if volume
                                         else f"({issue_no})" if issue_no else "",
                                         f"Article {article}" if article else pages) if x)
        elif kind == "conference":
            pagination = f"(pp. {pages})" if pages else ""
            lead = " ".join(x for x in (f"In *{venue}*" if venue else "", pagination) if x)
            if r["editors"]:
                lead = "In " + markdown(", ".join(name_string(n, "ieee") for n in r["editors"])) + (
                    " (Ed.), " if len(r["editors"]) == 1 else " (Eds.), ") + lead.removeprefix("In ")
            lead = ". ".join(x for x in (lead, publisher) if x)
        else:
            degree = {"phd": "Doctoral dissertation", "master": "Master’s thesis"}.get(r["degree"], "Thesis")
            tag = {"preprint": "Preprint", "thesis": degree + (f", {venue}" if venue else "")}.get(kind, "")
            work = f"*{title}*" + (f" ({markdown(r['edition'])})" if r["edition"] and kind == "book" else "")
            work += f" [{tag}]" if tag else ""
            lead = publisher if kind == "thesis" and publisher != venue else "" if kind == "thesis" else publisher or venue
            if len(r["authors"]) == 1 and r["authors"][0].get("literal") and norm(names) == norm(lead):
                lead = ""
        date = f"({year})."
        if names:
            if not r["authors"] and r["editors"]:
                names += " (Ed.)" if len(r["editors"]) == 1 else " (Eds.)"
            base = f"{names.rstrip('.')}. {date} {work.rstrip('.')}."
        else:
            base = f"{work.rstrip('.')}. {date}"
        return base + (f" {lead.rstrip('.')}." if lead else "") + (f" {doi or url}" if doi or url else "")
    journal = markdown(r["container_title_short"]) or venue
    work = f"“{title.rstrip('.,')},”" if kind not in {"book", "engineering"} else f"*{title}*,"
    places = {
        "journal": [f"*{journal}*" if journal else "", f"vol. {volume}" if volume else "",
                    f"no. {issue_no}" if issue_no else ""],
        "conference": [f"in *Proc. {venue}*" if venue else "", address],
        "thesis": [{"master": "M.S. thesis", "phd": "Ph.D. dissertation"}.get(r["degree"], "thesis"), venue],
        "book": [venue_imprint(r, venue)],
        "preprint": [venue or "preprint"],
        "engineering": [venue_imprint(r, venue)],
    }.get(kind, [venue])
    page_part = f"{'pp.' if '–' in pages else 'p.'} {pages}" if pages else ""
    tail = ", ".join(x for x in [*places, page_part, f"Art. no. {article}" if article else "", year] if x)
    suffix = f", doi: {quote(r['doi'], safe='/;:().-')}" if doi else f". [Online]. Available: {url}" if url else ""
    return f"{names + ', ' if names else ''}{work} {tail}{suffix}."


def format_list(records, style):
    if style == "apa":
        suffixes = apa_suffixes(records)
        return "\n\n".join(format_reference(r, style, suffixes.get(r["ref_id"], ""))
                           for r in sorted(records, key=apa_sort_key)) + ("\n" if records else "")
    return "".join(f"[{number}] {format_reference(r, style)}\n\n"
                   for number, r in enumerate(records, 1)).rstrip() + ("\n" if records else "")


def tex_escape(value):
    escapes = {"\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "&": r"\&", "%": r"\%",
               "_": r"\_", "#": r"\#", "$": r"\$", "^": r"\textasciicircum{}", "~": r"\textasciitilde{}"}
    return "".join(escapes.get(char, char) for char in value)


def bib_names(items):
    return " and ".join("{" + tex_escape(n["literal"]) + "}" if n.get("literal")
                        else tex_escape(name_string(n, "bibtex")) for n in items)


def format_bibtex(records):
    entries = []
    for r in records:
        kind = {"journal": "article", "conference": "inproceedings", "book": "book",
                "thesis": "mastersthesis" if r["degree"] == "master" else "phdthesis" if r["degree"] == "phd" else "misc",
                "engineering": "techreport" if r["institution"] else "misc"}.get(r["pub_type"], "misc")
        venue_field = {"journal": "journal", "conference": "booktitle", "thesis": "school",
                       "book": "publisher", "engineering": "institution"}.get(r["pub_type"], "howpublished")
        safe_url = r["url"] if not DOI_PROXY.match(r["url"]) or r["doi"] else ""
        fields = {"title": "{" + tex_escape(r["title"]) + "}" if r["title"] else "", "author": bib_names(r["authors"]),
                  "editor": bib_names(r["editors"]), "year": r["year"], "volume": tex_escape(r["volume"]),
                  "number": tex_escape(r["issue"]), "pages": tex_escape(re.sub(r"(?<=\w)-(?=\w)", "--", r["pages"])),
                  "eid": tex_escape(r["article_number"]), "doi": r["doi"], "url": safe_url,
                  "address": tex_escape(r["address"]), "publisher": tex_escape(r["publisher"]),
                  "edition": tex_escape(r["edition"]), "language": tex_escape(r["language"]),
                  "urldate": tex_escape(r["accessed"]), "eprint": tex_escape(r["accession"]),
                  "entrysubtype": r["pub_type"] if r["pub_type"] in {"thesis", "preprint", "engineering"} else ""}
        if r["pub_type"] == "preprint" and r["accession"] and r["venue"].casefold() == "arxiv":
            fields["archivePrefix"] = "arXiv"
        fields[venue_field] = fields.get(venue_field) or tex_escape(r["venue"])
        for key in ("url", "doi"):
            fields[key] = (fields[key].replace("{", "%7B").replace("}", "%7D") if key == "url"
                           else fields[key].replace("{", r"\{").replace("}", r"\}"))
        body = ",\n".join(f"  {key} = {{{value}}}" for key, value in fields.items() if value)
        entries.append(f"@{kind}{{{r['ref_id']},\n{body}\n}}")
    return "\n\n".join(entries) + ("\n" if entries else "")


def save_library(library, work_dir):
    report = {"sources": library["sources"], "input_entries": len(library["raw_references"]),
              "canonical_entries": len(library["references"]), "decisions": library["decisions"],
              "missing_fields": {r["ref_id"]: r["missing_fields"] for r in library["references"]
                                 if r["missing_fields"]},
              "warnings": library["warnings"]}
    atomic_write(work_dir / "library_index.json", library, compact=True)
    atomic_write(work_dir / "dedup_report.json", report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("libraries", nargs="*", type=Path)
    parser.add_argument("--bib", action="append", default=[], type=Path)
    parser.add_argument("--dedup", action="store_true")
    parser.add_argument("--keep-versions", action="store_true", help="Keep preprints and published editions distinct")
    parser.add_argument("--format", choices=STYLES)
    parser.add_argument("--work-dir", type=Path, default=Path("/app/work"))
    parser.add_argument("--out", type=Path, help="Optional path for formatted output")
    args = parser.parse_args(argv)
    try:
        paths = [*args.libraries, *args.bib]
        if not paths:
            parser.error("supply one or more library files")
        destination = {args.work_dir / "library_index.json", args.work_dir / "dedup_report.json"}
        if args.out:
            destination.add(args.out)
        if {p.resolve() for p in destination} & {p.resolve() for p in paths}:
            raise ValueError("Output path overlaps a bibliography input")
        library = load_library(paths, args.dedup, args.keep_versions)
        report = save_library(library, args.work_dir)
        if args.format:
            records = library["references"]
            value = format_bibtex(records) if args.format == "bibtex" else format_list(records, args.format)
            if args.out:
                atomic_write(args.out, value, is_json=False)
            else:
                sys.stdout.write(value)
        print(json.dumps({key: report[key] for key in ("input_entries", "canonical_entries")}), file=sys.stderr)
        return 1 if any(w["code"] == "REPLACEMENT_CHARACTER" for w in report["warnings"]) else 0
    except (OSError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
