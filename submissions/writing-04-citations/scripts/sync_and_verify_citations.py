#!/usr/bin/env python3
"""Synchronize citation identities and verify the saved citation artifacts."""
from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from difflib import SequenceMatcher
import json
from pathlib import Path
import re
import sys

from bib_manager import (
    LIB_EXT, STYLES, apa_sort_key, apa_suffixes, fingerprint, format_bibtex,
    format_list, format_reference, json_records, load_library, name_norm, norm, normalize_doi, save_library,
    tex_escape, title_keys,
)
from citation_contract import atomic_write, contract_problems, issue, project_contract, read_json

MANUSCRIPT_EXT = {".md", ".markdown", ".txt", ".tex"}
HEADING = re.compile(r"(?mi)^[ \t]*(?:([#]{1,6})[ \t]+)?(?:references|bibliography|works cited|参考文献)"
                     r"[ \t]*(?:#+[ \t]*)?:?[ \t]*\r?$")
ANY_HEADING = re.compile(r"(?m)^[ \t]*(#{1,6})[ \t]+\S|^(?i:Appendix\b|附录)\S*[ \t]*[^\n]*")
TEX_BIB = re.compile(r"\\begin\s*\{thebibliography\}(?:\{[^{}]*\})?.*?\\end\s*\{thebibliography\}", re.S)
TEX_ITEM = re.compile(r"\\bibitem\s*(?:\[[^\n]*?\]\s*)?\{([^{}]+)\}")
BIB_RESOURCE = re.compile(r"\\(addbibresource|bibliography)(\[[^\]\n]*\])?\s*\{([^{}]+)\}")
TEX_STYLE = re.compile(r"\\bibliographystyle\s*\{([^{}]+)\}")
TEX_BEGIN = re.compile(r"\\begin\s*\{document\}")
TEX_END = re.compile(r"\\end\s*\{document\}")
TEX_MANAGED = re.compile(r"(?ms)^% w04 references begin[ \t]*\n.*?^% w04 references end[ \t]*\n?")
MARKDOWN_BLOCK = re.compile(
    r"(?ms)^[ \t]{0,3}(" + chr(96) + r"{3,}|~{3,})[^\n]*\n.*?(?:^[ \t]{0,3}\1[ \t]*$|\Z)|"
    r"<!--.*?(?:-->|\Z)|(" + chr(96) + r"+)[^\n]*?\2|!?\[[^\]\n]*\]\([^\n]*?\)|"
    r"!?\[(?!\d+\]\[\d+\])[^\]\n]*\]\[[^\]\n]*\]|^[ \t]{0,3}\[(?!\^)[^\]\n]+\]:[^\n]*|"
    r"<(?:https?://|mailto:)[^>\n]*>", re.S,
)
TEX_LITERAL = re.compile(
    r"\\begin\{(verbatim\*?|lstlisting|minted)\}.*?\\end\{\1\}|"
    r"\\(?:verb|lstinline)\*?([^\w\s]).*?\2|(?<!\\)%[^\n]*|"
    r"\\[A-Za-z]+\[[^\]\n]*\](?=\{)", re.S,
)
# Citation optional arguments are kept visible when masking unrelated TeX options.
TEX_OPTIONS = re.compile(r"\\[A-Za-z]+\[[^\]\n]*\](?=\{)")
TEX_CITE_TOKEN = r"\\(?P<command>(?:no|text|paren|auto|super|foot|smart|full|[fF]ootfull)?[cC]ite(?:[tp]|author|year(?:par)?|alp|alt)?)\*?(?:\s*\[[^\]\n]*\]){0,2}\s*\{(?P<keys>[^{}\n]+)\}"
NUMBERS = r"\d{1,8}(?:\s*[-–—−]\s*\d{1,8})?(?:\s*[,，;；]\s*\d{1,8}(?:\s*[-–—−]\s*\d{1,8})?)*"
DATE = r"(?:[12][0-9]{3}[a-z]*|n\.d\.(?:-[a-z]+)?)"
AUTHOR_WORD = r"[^\W\d_][\wÀ-ž'’.-]*"
AUTHOR = rf"(?:{AUTHOR_WORD}(?:[ \t]+{AUTHOR_WORD}){{0,9}}(?:[ \t]*(?:\\?&|[与和])[ \t]*{AUTHOR_WORD}(?:[ \t]+{AUTHOR_WORD}){{0,5}})?)"
LOCATOR = r"(?:[,，]\s*(?:pp?\.|paras?\.|§|ch(?:apter)?\.?|页)\s*[^;；()（）]+)?"
AUTHOR_ITEM = rf"{AUTHOR}\s*[,，]\s*{DATE}{LOCATOR}"
TOKEN = re.compile(
    TEX_CITE_TOKEN + rf"|(?<!\\)(?P<num>\^?\[\s*(?P<numbers>{NUMBERS})\s*\])"
    r"|(?<!\\)\[(?P<pandoc>\s*-?@[\w.:\-+/]+[^\]\n]*)\]"
    rf"|(?P<auth>[(（]\s*(?P<authors>{AUTHOR_ITEM}(?:\s*[;；]\s*{AUTHOR_ITEM})*)\s*[)）])"
    rf"|(?<![\w\\])(?P<narrative>{AUTHOR})\s*[(（]\s*(?P<narrative_year>{DATE})\s*[)）]",
)
NUM_ROW = re.compile(r"(?m)^[ \t]*(?:\[\s*(\d{1,8})\s*\]|(\d{1,8})[.)])[ \t]*(.*)$")
SOURCE_DOI = re.compile(r"(?:https?://(?:dx\.)?doi\.org/|doi\s*:\s*)(10\.\S+)", re.I)
MD_KEY = re.compile(r"^\s*@([\w.:\-+/]+)(?:\s*[,，]\s*(.+))?\s*$")
HARD = {"ORPHAN_CITATION", "NUMBERING", "INVALID_DOI", "REPLACEMENT_CHARACTER", "CONTRACT_FIELD_INVALID"}
MISSING = object()


@dataclass
class Marker:
    start: int
    end: int
    line: int
    column: int
    kind: str
    text: str
    labels: list
    locators: list
    key_start: int = 0
    key_end: int = 0


def blanks(match):
    return re.sub(r"[^\r\n]", " ", match[0])


def mask(text, ext):
    if ext != ".tex":
        return MARKDOWN_BLOCK.sub(blanks, text)

    def keep_cites(match):
        if TEX_OPTIONS.fullmatch(match[0]):
            if re.match(r"\\[A-Za-z]*[cC]ite", match[0]):
                return match[0]
            return re.sub(r"\[[^\]\n]*\]", blanks, match[0])
        return blanks(match)

    return TEX_LITERAL.sub(keep_cites, text)


def split_bibliography(text, ext):
    masked = mask(text, ext)
    if ext == ".tex":
        match = TEX_MANAGED.search(text) or TEX_BIB.search(masked)
        return (match.start(), match.end(), text[match.start():match.end()]) if match else (len(text), len(text), "")
    heading = HEADING.search(masked)
    if not heading:
        return len(text), len(text), ""
    level = len(heading[1] or "#")
    following = next((m for m in ANY_HEADING.finditer(masked, heading.end()) if not m[1] or len(m[1]) <= level), None)
    end = following.start() if following else len(text)
    return heading.start(), end, text[heading.start():end]


def number_list(value):
    found = []
    for chunk in re.split(r"\s*[,，;；]\s*", value.strip()):
        sequence = re.split(r"\s*[-–—−]\s*", chunk)
        low, high = int(sequence[0]), int(sequence[-1])
        if low < 1 or high < low or high - low > 5000:
            raise ValueError(f"Invalid citation range or number: {chunk}")
        found.extend(range(low, high + 1))
    return found


def citations(text, ext, bibliography, problems):
    start, end, block = bibliography
    masked = mask(text, ext)
    if block:
        masked = masked[:start] + re.sub(r"[^\r\n]", " ", masked[start:end]) + masked[end:]
    # Markdown notes and table captions remain visible, even when they precede an appendix.
    newlines = [m.start() for m in re.finditer("\n", text)]
    for match in TOKEN.finditer(masked):
        line = bisect_right(newlines, match.start())
        column = match.start() - (newlines[line - 1] if line else -1)
        line += 1
        locators = []
        if match["command"]:
            labels = [x.strip() for x in match["keys"].split(",")]
            if match["command"].lower() == "nocite":
                kind = "nocite"
            else:
                kind = "key"
        elif match["num"]:
            kind = "numeric"
            try:
                labels = number_list(match["numbers"])
            except ValueError as error:
                problems.append(issue("NUMBERING", str(error), line=line, column=column, marker=match[0]))
                continue
        elif match["pandoc"]:
            kind = "pandoc"
            parts = [MD_KEY.fullmatch(x) for x in match["pandoc"].split(";")]
            if not all(parts):
                problems.append(issue("UNSUPPORTED_CITATION_FORM", "Inspect prefixed or suppressed Pandoc citation.",
                                      line=line, column=column, marker=match[0]))
                continue
            labels, locators = [p[1] for p in parts], [p[2] or "" for p in parts]
        else:
            kind = "author" if match["auth"] else "narrative"
            if kind == "author":
                labels = []
                for part in re.split(r"[;；]\s*", match["authors"]):
                    item = re.fullmatch(rf"({AUTHOR})\s*[,，]\s*({DATE})({LOCATOR})", part.strip())
                    labels.append((item[1], item[2]))
                    locators.append(item[3].lstrip(",， ").strip())
            else:
                labels = [(match["narrative"].strip(), match["narrative_year"])]
        key_start, key_end = match.span("keys") if match["command"] else (0, 0)
        yield Marker(match.start(), match.end(), line, column, kind, text[match.start():match.end()],
                     labels, locators, key_start, key_end)


def keyed_records(library):
    buckets = defaultdict(set)
    for row in library["raw_references"]:
        target = library["aliases"][row["ref_id"]]
        for key in (row["ref_id"], *row["aliases"]):
            buckets[key].add(target)
    return buckets


def author_label(record, max_names=2):
    names = record["authors"] or record["editors"]
    families = [n.get("family") or n.get("literal", "") for n in names]
    if len(families) > max_names:
        return " & ".join(families[:max_names - 1]) + " et al."
    if names:
        if len(families) == 2 and all(re.search(r"[\u3400-\u9fff]", s) for s in families):
            return "和".join(families)
        return " & ".join(families)
    return " ".join(record["title"].split()[:5]) or "缺作者"


def author_norm(label):
    label = re.sub(r"\s*(?:et\s+al\.?|等)\s*$", "", label, flags=re.I)
    label = re.sub(r"\s+(?:and|&)\s+|[和与]", " & ", label, flags=re.I)
    return name_norm(label)


def date_label(record, suffixes):
    year = record["year"] or "n.d."
    suffix = suffixes.get(record["ref_id"], "")
    return year + ("-" if suffix and year == "n.d." else "") + suffix


def author_lookup(library, export_records, ordered_suffixes, final=False):
    lookup = defaultdict(set)
    eligible = {row["ref_id"] for row in export_records}
    for row in export_records if final else [*library["raw_references"], *export_records]:
        names = row["authors"] or row["editors"]
        first = names[0] if names else {}
        year = row["year"] or "n.d."
        key = library["aliases"].get(row["ref_id"], row["ref_id"])
        if key not in eligible:
            continue
        labels = {author_label(row), first.get("family") or first.get("literal", ""),
                  *(n.get("family") or n.get("literal", "") for n in row["author_aliases"][:1])}
        for label in labels - {""}:
            lookup[(author_norm(label), year)].add(key)
    for row in export_records:
        key = row["ref_id"]
        names = row["authors"] or row["editors"]
        labels = [author_label(row)] + ([names[0].get("family") or names[0].get("literal", "")] if names else [])
        for label in labels:
            if label:
                lookup[(author_norm(label), date_label(row, ordered_suffixes))].add(key)
    return lookup


def narrative_choices(label, date, authors):
    words = list(re.finditer(r"\S+", label))
    for word in words:
        tail = label[word.start():]
        matches = authors.get((author_norm(tail), date), set())
        if matches:
            return matches, word.start()
    # Unknown trailing proper name still merits checking. Lowercase prose, e.g.
    # "the cohort (2024)", is not sufficient evidence of a narrative citation.
    if words and words[-1][0][:1].isupper():
        return set(), 0
    return None, 0


def numbered_rows(block):
    matches = list(NUM_ROW.finditer(block))
    return [(int(m[1] or m[2]), block[m.start(3):matches[i+1].start() if i+1 < len(matches) else len(block)].strip())
            for i, m in enumerate(matches)]


def resolve_bibliography_row(value, library, keys):
    explicit = re.search(r"(?:<!--\s*(?:ref_id|key)\s*:\s*([^ >]+)\s*-->|(?:^|\s)@([\w.:\-+/]+))", value)
    if explicit:
        return keys.get(explicit[1] or explicit[2], set())
    doi = SOURCE_DOI.search(value)
    if doi:
        doi = normalize_doi(doi[1].rstrip(".,;。"))
        available = {library["aliases"][r["ref_id"]] for r in library["raw_references"] if doi and r["doi"] == doi}
        if available:
            return available
    flattened = norm(value)
    matches = {library["aliases"][r["ref_id"]] for r in library["raw_references"]
               if any(len(t) >= (4 if re.search(r"[\u3400-\u9fff]", t) else 8) and t in flattened for t in title_keys(r))}
    return matches


def numeric_lookup(library, keys, embedded, bibitems, explicit, problems):
    mapping = defaultdict(set)
    labels = []
    if embedded:
        for number, value in numbered_rows(embedded):
            labels.append(number)
            matches = resolve_bibliography_row(value, library, keys)
            mapping[number].update(matches)
            if len(matches) != 1 and str(number) not in explicit:
                problems.append(issue("UNRESOLVED_BIBLIOGRAPHY_ROW", "Match this old list row by DOI, key or an explicit number map.",
                                      number=number, candidates=sorted(matches)))
    if bibitems:
        labels = list(range(1, len(bibitems) + 1))
        mapping.update({number: keys.get(key, set()) for number, key in enumerate(bibitems, 1)})
    if not labels:
        rows = library["raw_references"]
        has_labels = any(r["source_number"] is not None for r in rows)
        for i, row in enumerate(rows, 1):
            number = row["source_number"] if has_labels else i
            if number is not None:
                if has_labels:
                    labels.append(number)
                mapping[number].add(library["aliases"][row["ref_id"]])
    for number, key in explicit.items():
        if not isinstance(number, str) or not re.fullmatch(r"[1-9]\d{0,7}", number) or not isinstance(key, str):
            raise ValueError("number map must map positive integer strings to reference keys")
        mapping[int(number)] = keys.get(key, set())
    return mapping, labels


def resolve_markers(text, markers, numbers, keys, authors, problems):
    references, occurrences = [], []
    for marker in markers:
        candidates = []
        shifted = 0
        if marker.kind == "narrative":
            candidates, shifted = narrative_choices(*marker.labels[0], authors)
            if candidates is None:
                continue
            if shifted:
                marker.start += shifted
                marker.column += shifted
                marker.text = text[marker.start:marker.end]
            candidates = [candidates]
        else:
            for label in marker.labels:
                if marker.kind == "nocite" and label == "*":
                    candidates.append(set())
                elif marker.kind == "author":
                    candidates.append(authors.get((author_norm(label[0]), label[1].lower()), set()))
                else:
                    candidates.append((numbers if marker.kind == "numeric" else keys).get(label, set()))
        refs = []
        for label, found in zip(marker.labels, candidates):
            if marker.kind == "nocite" and label == "*":
                refs.extend(key for key, values in keys.items() if values == {key})
            elif len(found) == 1:
                refs.append(next(iter(found)))
            else:
                problems.append(issue("ORPHAN_CITATION", "Citation needs a unique source identity.",
                                      line=marker.line, column=marker.column, marker=marker.text, label=label,
                                      candidates=sorted(found)))
                refs.append(None)
        occurrences.append((marker, refs))
        if marker.kind != "nocite":
            references.extend(ref for ref in refs if ref)
    return occurrences, list(dict.fromkeys(references))


def check_numbering(occurrences, embedded_labels, problems, check_order):
    if len(set(embedded_labels)) != len(embedded_labels):
        problems.append(issue("NUMBERING", "Duplicate reference-list numbers.", numbers=embedded_labels))
    if not check_order:
        return
    if embedded_labels and embedded_labels != list(range(1, len(embedded_labels) + 1)):
        problems.append(issue("NUMBERING", "Reference-list numbers must be continuous and ordered.",
                              numbers=embedded_labels))
    seen = set()
    for marker, _ in occurrences:
        if marker.kind != "numeric":
            continue
        if len(set(marker.labels)) != len(marker.labels):
            problems.append(issue("NUMBERING", "Duplicate number within a citation.", line=marker.line,
                                  column=marker.column, marker=marker.text))
        for label in marker.labels:
            if label not in seen:
                expected = len(seen) + 1
                if label != expected:
                    problems.append(issue("NUMBERING", "First-appearance number is out of sequence.",
                                          line=marker.line, column=marker.column, expected=expected, actual=label))
                seen.add(label)


def render_marker(marker, ids, style, ext, positions, records, suffixes, text):
    if ext == ".tex" and marker.kind in {"key", "nocite"}:
        if marker.kind == "nocite" and "*" in marker.labels:
            return marker.text
        return text[marker.start:marker.key_start] + ",".join(dict.fromkeys(ids)) + text[marker.key_end:marker.end]
    pairs = list(dict.fromkeys(zip(ids, marker.locators or [""] * len(ids))))
    if style == "apa":
        if marker.kind == "narrative":
            head = author_label(records[ids[0]]).replace(" & ", " and ")
            return f"{head} ({date_label(records[ids[0]], suffixes)})"
        chunks = [f"{author_label(records[key])}, {date_label(records[key], suffixes)}" + (f", {locator}" if locator else "")
                  for key, locator in sorted(pairs, key=lambda pair: apa_sort_key(records[pair[0]]))]
        rendered = "(" + "; ".join(chunks) + ")"
        return tex_escape(rendered) if ext == ".tex" else rendered
    if marker.kind == "narrative":
        head = re.split(r"\s*[(（]", marker.text, maxsplit=1)[0].strip()
        return f"{head} [{positions[ids[0]]}]"
    values = [positions[key] for key, _ in pairs]
    prefix = "^" if marker.text.startswith("^[") else ""
    suffix = " " + ", ".join(loc for _, loc in pairs if loc) if any(loc for _, loc in pairs) else ""
    if style == "ieee" or suffix:
        return ", ".join(f"{prefix}[{positions[key]}]" + (f", {loc}" if loc else "") for key, loc in pairs)
    return prefix + "[" + ", ".join(map(str, values)) + "]"


def mutate(text, edits):
    parts, position = [], 0
    for start, end, replacement in sorted(edits):
        if start < position:
            raise ValueError("Overlapping citation and bibliography edits")
        parts.extend((text[position:start], replacement))
        position = end
    return "".join([*parts, text[position:]])


def latex_reference(value):
    parts = re.split(r"(?<!\\)\*([^*]+)(?<!\\)\*", value)
    parts = [tex_escape(re.sub(r"\\([\\*_\[\]<>])", r"\1", part)) for part in parts]
    return "".join(r"\emph{" + part + "}" if i % 2 else part for i, part in enumerate(parts))


def bibliography_edits(text, ext, embedded, entries, style, problems, cite_kinds):
    start, end, block = embedded
    if ext != ".tex":
        if not entries:
            return [(start, end, "")] if block else []
        heading = block.splitlines()[0] if block else ("## References" if ext != ".txt" else "References")
        formatted = format_list(entries, style)
        if style == "apa":
            suffixes = apa_suffixes(entries)
            formatted = "\n\n".join(format_reference(r, style, suffixes.get(r["ref_id"], "")) +
                                    f" <!-- ref_id: {r['ref_id']} -->"
                                    for r in sorted(entries, key=apa_sort_key)) + "\n"
        return [(start, end, ("\n\n" if not block else "") + heading + "\n\n" + formatted +
                 ("\n" if end < len(text) else ""))]
    masked = mask(text, ext)
    resources = list(BIB_RESOURCE.finditer(masked))
    key_cites = cite_kinds & {"key", "nocite"}
    if resources and not block:
        edits, seen = [], set()
        for match in resources:
            command = match[1]
            value = "references_clean" if command == "bibliography" else "references_clean.bib"
            edits.append((match.start(), match.end(), "\\" + command + (match[2] or "") + "{" + value + "}"
                          if command not in seen else ""))
            seen.add(command)
        if style != "apa":
            existing = TEX_STYLE.search(masked)
            if "bibliography" in seen and existing is None:
                location = resources[0].start()
                edits.append((location, location, "\\bibliographystyle{unsrt}\n"))
            elif "bibliography" in seen and existing[1] not in {"unsrt", "unsrtnat", "IEEEtran", "gbt7714-numerical"}:
                problems.append(issue("TEX_STYLE_REVIEW", "Preserved custom BibTeX style. Confirm first-citation ordering after compilation."))
            if "addbibresource" in seen:
                begin = TEX_BEGIN.search(masked)
                if begin and r"\ExecuteBibliographyOptions{sorting=none}" not in masked:
                    edits.append((begin.start(), begin.start(), "\\ExecuteBibliographyOptions{sorting=none}\n"))
        if style == "apa" or style == "gbt7714":
            problems.append(issue("TEX_STYLE_REVIEW", "Confirm the document bibliography package/style implements the requested norm."))
        return edits
    if not entries and not block:
        return []
    if not block:
        closing = TEX_END.search(masked)
        start = end = closing.start() if closing else len(text)
    if style == "apa" and key_cites:
        problems.append(issue("TEX_STYLE_REVIEW", "APA key citations require an author–date bibliography package; review the document preamble."))
    heading = r"\begin{thebibliography}{" + str(max(1, len(entries))) + "}"
    ordered = sorted(entries, key=apa_sort_key) if style == "apa" else entries
    suffixes = apa_suffixes(entries) if style == "apa" else {}
    items = [latex_reference(format_reference(r, style, suffixes.get(r["ref_id"], ""))) for r in ordered]
    if style == "apa" and not key_cites:
        content = r"\section*{References}" + "\n\n" + "\n\n".join(items)
    else:
        content = heading + "\n" + "\n\n".join(
            r"\bibitem{" + row["ref_id"] + "} " + item for row, item in zip(ordered, items)) + "\n" + r"\end{thebibliography}"
    prefix = "" if block.startswith("% w04 references begin") or not start or text[start-1] == "\n" else "\n"
    return [(start, end, prefix + "% w04 references begin\n" + content + "\n% w04 references end\n")]


def metadata_warnings(library, selected, review, issues):
    declared = {(row.get("ref_id"), row.get("value")): row["reason"]
                for row in review.get("invalid_dois", [])
                if isinstance(row, dict) and all(isinstance(row.get(k), str) and row[k].strip()
                                                for k in ("ref_id", "value", "reason"))}
    for row in library["raw_references"]:
        if row["invalid_doi"]:
            ref_id, raw = row["ref_id"], row["invalid_doi"]
            reason = declared.get((ref_id, raw))
            issues.append(issue("DECLARED_BAD_DOI" if reason else "INVALID_DOI",
                                reason or "Malformed DOI in the input. Confirm or declare the problem explicitly.",
                                ref_id=ref_id, value=raw))
    for row in selected:
        if row["missing_fields"]:
            issues.append(issue("MISSING_METADATA", "Not reported in the available record.", ref_id=row["ref_id"],
                                missing_fields=row["missing_fields"]))
        if row.get("conflicts"):
            issues.append(issue("METADATA_CONFLICT", "Review differing values from equivalent records.",
                                ref_id=row["ref_id"], conflicts=row["conflicts"]))



def reviewed_occurrences(text, occurrences, review, sources, records, issues, reviewed_name):
    source_ids = {s[key] for s in sources for key in ("source_id", "path")}
    lines = text.splitlines()
    links = {(marker.line, marker.column, key): marker for marker, ids in occurrences if marker.kind != "nocite"
             for key in ids if key}
    line_keys = defaultdict(list)
    for link in links:
        line_keys[(link[0], link[2])].append(link)
    claims = {}

    def has_evidence(row):
        source, location = row.get("source"), row.get("source_location")
        return (isinstance(source, str) and (source in source_ids or source.startswith(("http://", "https://")))
                and isinstance(location, str) and location.strip())

    for row in review.get("claim_records", ()):
        line, key, claim = (row.get(k) if isinstance(row, dict) else None for k in ("line", "ref_id", "claim"))
        candidates = line_keys.get((line, key), ()) if type(line) is int and isinstance(key, str) else ()
        if candidates and row.get("column") is not None:
            candidates = [link for link in candidates if link[1] == row["column"]]
        if (len(candidates) != 1 or not isinstance(claim, str) or not claim.strip()
                or row.get("verdict") not in ("observed_fact", "inference", "unverified_or_missing")):
            issues.append(issue("CLAIM_REVIEW_ANCHOR", "Use the final line, citation key, claim and optional column.",
                                line=line, ref_id=key))
            continue
        link = candidates[0]
        marker = links[link]
        start = marker.column - 1
        end = start + len(marker.text)
        content = lines[line - 1]
        gaps = [content[end:m.start()] if m.start() >= end else content[m.end():start]
                for m in re.finditer(re.escape(claim), content)]
        if not any(not re.search(r"[.!?](?:\s|$)|[。！？]", gap) for gap in gaps):
            issues.append(issue("CLAIM_REVIEW_ANCHOR", "Locate the claim in the same sentence as its citation.",
                                line=line, ref_id=key))
            continue
        checked = dict(row, column=marker.column)
        reason = row.get("reason")
        if not has_evidence(row) or row["verdict"] == "inference" and (
                not isinstance(reason, str) or not reason.strip()):
            checked.update(verdict="unverified_or_missing")
        claims[link] = checked

    for line, column, key in links.keys() - claims.keys():
        claims[line, column, key] = {"line": line, "column": column, "ref_id": key,
                                     "verdict": "unverified_or_missing",
                                     "reason": f"Compare the claim in the {reviewed_name} with source evidence."}
    pending = sum(row["verdict"] == "unverified_or_missing" for row in claims.values())
    if pending:
        issues.append(issue("CLAIM_REVIEW_REQUIRED", "Review claim scope, direction, numbers and qualifiers.",
                            count=pending, see="citation_audit.json#claim_records"))

    metadata = {key: {"ref_id": key, "status": "unverified"} for key in records}
    for row in review.get("metadata_checks", ()):
        key = row.get("ref_id") if isinstance(row, dict) else None
        if (not isinstance(key, str) or key not in metadata or not has_evidence(row)
                or row.get("status") not in ("verified", "conflict", "unverified")):
            issues.append(issue("METADATA_REVIEW_ANCHOR", "Use a listed key, source location and verification status."))
            continue
        metadata[key] = row
        if row["status"] == "conflict":
            issues.append(issue("SOURCE_METADATA_MISMATCH", "The source and bibliography metadata conflict.",
                                ref_id=key))
    pending = sum(row["status"] != "verified" for row in metadata.values())
    if pending:
        issues.append(issue("SOURCE_VERIFICATION_PENDING", "Review publication records.",
                            count=pending, see="citation_audit.json#metadata_checks"))
    return [claims[link] for link in links], list(metadata.values())


def diff_lines(before, after):
    return [{"action": tag, "original_lines": [i+1, j], "working_lines": [k+1, l]}
            for tag, i, j, k, l in SequenceMatcher(None, before.splitlines(), after.splitlines()).get_opcodes()
            if tag != "equal"]


def locators_for(occurrences, records):
    return [{"line": marker.line, "column": marker.column, "marker": marker.text, "kind": marker.kind,
             "ref_ids": ids, "source_ids": sorted({origin["source_id"] for key in ids if key in records
                                                  for origin in records[key]["origins"]})}
            for marker, ids in occurrences]


def synchronize(text, ext, library, style, number_map, keep, check_only, review, sources, previous=None):
    problems = list(library["warnings"])
    if "\ufffd" in text:
        problems.append(issue("REPLACEMENT_CHARACTER", "Input manuscript contains U+FFFD."))
    embedded = split_bibliography(text, ext)
    all_records = library["references"]
    by_id = {r["ref_id"]: r for r in all_records}
    keys = keyed_records(library)
    bibitems = TEX_ITEM.findall(embedded[2]) if ext == ".tex" else []
    numbers, labels = numeric_lookup(library, keys, embedded[2] if ext != ".tex" else "",
                                     bibitems, number_map, problems)
    authors = author_lookup(library, all_records, apa_suffixes(all_records))
    input_markers = list(citations(text, ext, embedded, problems))
    points, cited = resolve_markers(text, input_markers, numbers, keys, authors, problems)
    check_numbering(points, labels, problems, check_only)
    if len(set(bibitems)) != len(bibitems):
        problems.append(issue("NUMBERING", "Duplicate LaTeX bibliography keys.", keys=bibitems))
    list_rows = set().union(*(numbers[n] for n in labels)) if labels else set()
    list_rows.update(key for item in bibitems for key in keys.get(item, set()))
    list_rows.update(key for item in re.findall(r"<!--\s*ref_id:\s*([^ >]+)\s*-->", embedded[2])
                     for key in keys.get(item, ()))
    uncited = list(dict.fromkeys(key for marker, ids in points if marker.kind == "nocite"
                                 for key in ids if key and key not in cited))
    extras = [key for key in by_id if key not in cited]
    kept = extras if keep else uncited
    if kept:
        problems.append(issue("UNUSED_RETAINED", "Uncited bibliography entries kept by request or explicit nocite.",
                              ref_ids=kept))
    uncited_rows = sorted(list_rows - set(cited) - set(kept))
    if uncited_rows:
        problems.append(issue("UNUSED_PRESENT" if check_only else "UNUSED_REMOVED",
                              "Existing bibliography rows have no body citation.", ref_ids=uncited_rows))
    selection = cited + kept
    selected = [by_id[key] for key in selection]
    metadata_warnings(library, selected, review, problems)
    if not selected and not any(p["code"] == "ORPHAN_CITATION" for p in problems):
        problems.append(issue("NO_CITATIONS", "No supported citation markers were resolved."))
    changes = []
    edits = []
    final_text = text
    pending_structure = any(p["code"] in {"ORPHAN_CITATION", "NUMBERING", "UNSUPPORTED_CITATION_FORM"}
                            for p in problems)
    if not check_only and not pending_structure:
        suffixes = apa_suffixes(selected)
        positions = {key: i for i, key in enumerate(selection, 1)}
        for marker, ids in points:
            replacement = render_marker(marker, ids, style, ext, positions, by_id, suffixes, text)
            if replacement != marker.text:
                edits.append((marker.start, marker.end, replacement))
                changes.append({"action": "citation_updated", "line": marker.line, "column": marker.column,
                                "before": marker.text, "after": replacement, "ref_ids": ids})
        bib_edits = bibliography_edits(text, ext, embedded, selected, style, problems,
                                       {marker.kind for marker, _ in points})
        if bib_edits and any(text[start:end] != value for start, end, value in bib_edits):
            changes.append({"action": "bibliography_synchronized", "entry_count": len(selected),
                            "first_appearance_ref_ids": cited, "removed_ref_ids": uncited_rows,
                            "retained_uncited_ref_ids": kept})
        final_text = mutate(text, edits + bib_edits)
    if previous is not None and previous != text:
        changes.insert(0, {"action": "manuscript_edited_before_sync", "line_ranges": diff_lines(previous, text)})

    # After rendering, verify the same identities are reachable in the revised text.
    final_points = points
    if not check_only and not pending_structure:
        new_list = split_bibliography(final_text, ext)
        new_markers = list(citations(final_text, ext, new_list, problems))
        new_numbers = {i: {key} for i, key in enumerate(selection, 1)}
        new_keys = {key: {key} for key in selection}
        new_authors = author_lookup(library, selected, apa_suffixes(selected), final=True)
        final_points, final_cited = resolve_markers(final_text, new_markers, new_numbers, new_keys, new_authors, problems)
        check_numbering(final_points, [], problems, style != "apa" and not any(m.kind == "key" for m, _ in final_points))
        if set(cited) != set(final_cited):
            problems.append(issue("ORPHAN_CITATION", "Resolved source identities changed after rendering.",
                                  input_ref_ids=cited, final_ref_ids=final_cited))
    final_by_id = {r["ref_id"]: r for r in selected}
    claim_rows, verification = reviewed_occurrences(final_text, final_points, review, sources, final_by_id, problems,
                                                     "input manuscript" if check_only else "revised manuscript")
    formatted = format_list(selected, style)
    entries = [{key: row[key] for key in ("ref_id", "title", "authors", "year", "venue", "pub_type", "doi", "url",
                                          "volume", "issue", "pages", "article_number", "missing_fields", "origins",
                                          "field_sources", "versions")} for row in selected]
    audit = {"style": style, "bibliography": entries, "sources": sources,
             "number_map": {str(i): key for i, key in enumerate(selection, 1)} if style != "apa" else {},
             "input_citations": locators_for(points, by_id), "citations": locators_for(final_points, by_id),
             "claim_records": claim_rows, "metadata_checks": verification, "changes": changes,
             "counts": {"input_entries": len(library["raw_references"]), "canonical_entries": len(all_records),
                        "cited_entries": len(cited), "bibliography_entries": len(selected),
                        "citation_markers": sum(marker.kind != "nocite" for marker, _ in final_points),
                        "claim_links": len(claim_rows), "verified_claim_links": sum(r["verdict"] != "unverified_or_missing"
                                                                                 for r in claim_rows),
                        "verified_metadata_entries": sum(r["status"] == "verified" for r in verification)}}
    return final_text, formatted, format_bibtex(selected), audit, problems


def explicit_value(case, keys):
    containers = [case]
    for label in ("inputs", "input", "materials", "files", "artifacts", "constraints", "requirements"):
        if isinstance(case.get(label), dict):
            containers.append(case[label])
    for container in containers:
        for key in keys:
            if key in container:
                return container[key]
    return None


def path_items(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from path_items(item)
    elif isinstance(value, dict):
        path = next((value[k] for k in ("path", "file", "filename", "relative_path") if isinstance(value.get(k), str)), None)
        if path:
            yield path
        else:
            for item in value.values():
                yield from path_items(item)



def discovered_material(case, root, manuscript, libraries):
    def declared(keys, extensions):
        return [candidate for raw in path_items(explicit_value(case, keys))
                if (candidate := root / raw).suffix.lower() in extensions and candidate.is_file()]

    candidates = sorted(p for p in root.rglob("*") if p.is_file())
    if not libraries:
        libraries = declared(("bib", "bib_files", "library", "library_path", "reference_library",
                              "bibliography", "bibliography_files", "reference_files"), LIB_EXT)
        if not libraries:
            for path in candidates:
                ext = path.suffix.lower()
                if ext in {".bib", ".ris", ".enw"} or ext == ".txt" and re.search(
                        r"bib|reference|cnki|literature|文献|知网", path.stem, re.I):
                    libraries.append(path)
                if ext == ".json" and path.name != "case.json":
                    try:
                        rows = json_records(read_json(path))
                    except ValueError:
                        continue
                    if rows and all(isinstance(r, dict) and r.get("title") and
                                    {"type", "pub_type", "DOI", "doi", "author", "authors"} & r.keys() for r in rows):
                        libraries.append(path)
    if manuscript is None:
        possible = declared(("manuscript", "manuscript_path", "manuscript_file", "draft", "draft_path", "draft_file"),
                            MANUSCRIPT_EXT | {".docx", ".odt"})
        if not possible:
            possible = [p for p in candidates if p.suffix.lower() in MANUSCRIPT_EXT and p not in libraries
                        and p.name.casefold() not in {"task.md", "readme.md", "instructions.md"}]
        possible = list(dict.fromkeys(p.resolve() for p in possible))
        if len(possible) != 1:
            raise ValueError("Use --manuscript to select the actual manuscript: " + ", ".join(map(str, possible)))
        manuscript = possible[0]
    return manuscript.resolve(), [p.resolve() for p in libraries]


def requested_style(case, task, override):
    if override:
        return override
    name = explicit_value(case, ("citation_style", "reference_style", "bibliography_style", "style"))
    if isinstance(name, str):
        choices = {"gbt7714": r"\bgb\s*/?\s*t\s*7714|^gbt7714$",
                   "apa": r"\bAPA\b", "ieee": r"\bIEEE\b", "bibtex": r"\bBibTeX\b"}
        for style, pattern in choices.items():
            if re.search(pattern, name, re.I):
                return style
    detected = [style for style, pattern in (("gbt7714", r"\bgb\s*/?\s*t\s*7714"),
                                            ("apa", r"\bAPA\b"), ("ieee", r"\bIEEE\b"))
                if re.search(pattern, task, re.I)]
    if len(detected) > 1:
        raise ValueError("Multiple target styles mentioned. Select the requested manuscript style with --style.")
    return detected[0] if detected else "gbt7714"


def input_contract(case):
    problems = []
    if not isinstance(case.get("case_id"), str) or not case["case_id"].strip():
        problems.append(issue("CONTRACT_FIELD_INVALID", "Missing nonempty case_id.", path="$.case_id"))
    spec = case.get("output_contract")
    valid = isinstance(spec, (dict, list)) and bool(spec)
    if not valid:
        problems.append(issue("CONTRACT_FIELD_INVALID", "Missing nonempty output_contract object or field list.",
                              path="$.output_contract"))
    return spec, problems


def split_issues(problems):
    return ([p for p in problems if p["code"] in HARD], [p for p in problems if p["code"] not in HARD])


def unique_issues(problems):
    return list({json.dumps(p, sort_keys=True, ensure_ascii=False): p for p in problems}.values())


def status_for(issues, counts, harbor):
    if issues[0] or not counts["cited_entries"]:
        return "partial"
    codes = {row["code"] for row in issues[1]}
    pending = {"UNSUPPORTED_CITATION_FORM", "UNUSED_PRESENT", "SOURCE_METADATA_MISMATCH", "TEX_STYLE_REVIEW"}
    if harbor:
        pending |= {"CLAIM_REVIEW_REQUIRED", "SOURCE_VERIFICATION_PENDING"}
    return "partial" if codes & pending else "success"


def results(case_id, spec, audit, files, changes, problems, harbor, extra):
    problems = unique_issues(problems)
    hard, warnings = split_issues(problems)
    counts = audit["counts"]
    result = {"case_id": case_id, "output_contract": spec,
              "status": status_for((hard, warnings), counts, harbor),
              "sources": audit["sources"], "uncertainty": [issue(code, detail, count=count) for (code, detail), count
                                                         in Counter((p["code"], p["detail"]) for p in problems).items()],
              "change_records": [{"action": action, "count": total, "detail_artifact": "citation_audit.json"}
                                 for action, total in Counter(c["action"] for c in changes).items()],
              "artifacts": files, "counts": counts, "stage": "final"}
    available = {**result, **files, "warnings": warnings, "claims": audit["claim_records"],
                 "claim_records": audit["claim_records"], "citation_map": audit["citations"],
                 "references": audit["bibliography"], "metadata_checks": audit["metadata_checks"], **extra}
    if isinstance(spec, (dict, list)):
        project_contract(result, spec, available)
        contract_review, violations = contract_problems(result, spec)
        problems = unique_issues([*problems, *contract_review, *violations])
        hard, warnings = split_issues(problems)
    if hard or any(w["code"] == "CONTRACT_REVIEW" for w in warnings):
        result["status"] = "partial"
    result["uncertainty"] = [
        issue(code, detail, count=count) for (code, detail), count in
        Counter((p["code"], p["detail"]) for p in problems).items()
    ]
    if "warnings" in result:
        result["warnings"] = warnings
    return result, hard, warnings



def verify_saved(output, case, spec, input_problems):
    result_path, audit_path = output / "result.json", output / "citation_audit.json"
    result, audit = object_file(result_path, "Saved result"), object_file(audit_path, "Saved audit")
    problems = [*input_problems, *audit.get("errors", ()), *audit.get("warnings", ())]
    if case is not None:
        for field in ("case_id", "output_contract"):
            if result.get(field, MISSING) != case.get(field, MISSING):
                problems.append(issue("CONTRACT_FIELD_INVALID", "Result differs from original case.", path=f"$.{field}"))
    for field, kind in {"case_id": str, "sources": list, "uncertainty": list,
                        "change_records": list, "artifacts": dict}.items():
        if not isinstance(result.get(field), kind) or kind == str and not result[field].strip():
            problems.append(issue("CONTRACT_FIELD_INVALID", "Invalid runtime field.", path=f"$.{field}"))
    if result.get("status") not in ("success", "partial", "unverifiable", "refused", "failed"):
        problems.append(issue("CONTRACT_FIELD_INVALID", "Invalid runtime status.", path="$.status"))
    if case is None:
        spec = result.get("output_contract")
    if isinstance(spec, (dict, list)):
        warnings, errors = contract_problems(result, spec)
        problems += warnings + errors
    if any("\ufffd" in json.dumps(obj, ensure_ascii=False) for obj in (result, audit)):
        problems.append(issue("REPLACEMENT_CHARACTER", "U+FFFD in saved result or audit."))
    manifest = audit.get("artifact_manifest", {})
    expected = {"revised_manuscript", "references_formatted", "references_clean"}
    intact = result.get("stage") == "final" and set(manifest) == expected
    if not intact:
        problems.append(issue("INCOMPLETE_CHECKPOINT", "The saved artifact set is incomplete."))
    texts = {}
    for role, entry in manifest.items():
        name = entry["file"]
        if Path(name).name != name:
            raise ValueError("Artifact manifest requires relative basenames")
        if not isinstance(result.get("artifacts"), dict) or result["artifacts"].get(role) != name:
            problems.append(issue("CONTRACT_FIELD_INVALID", "Result artifact link differs from audit.",
                                  path=f"$.artifacts.{role}"))
        path = output / name
        if not path.is_file():
            problems.append(issue("ARTIFACT_MISSING", "Expected artifact is absent.", path=str(path)))
            intact = False
            continue
        body, source = read_material(path, "artifact")
        if "\ufffd" in body:
            problems.append(issue("REPLACEMENT_CHARACTER", "U+FFFD in saved artifact.", path=str(path)))
        if entry["sha256"] != source["sha256"]:
            problems.append(issue("ARTIFACT_CHANGED", "Artifact changed after synchronization. Rerun sync.", path=str(path)))
            intact = False
        texts[role] = (body, path)
    if "references_clean" in texts and "revised_manuscript" in texts:
        library = load_library([texts["references_clean"][1]], dedup=False)
        metadata_warnings(library, [], {}, problems)
        entries = library["references"]
        if [r["ref_id"] for r in entries] != [r["ref_id"] for r in audit["bibliography"]]:
            problems.append(issue("BIBLIOGRAPHY_CHANGED", "Clean BibTeX keys differ from the audit."))
            intact = False
        body, path = texts["revised_manuscript"]
        block = split_bibliography(body, path.suffix)
        keys = keyed_records(library)
        numbers = {int(n): {key} for n, key in audit["number_map"].items() if key in keys}
        authors = author_lookup(library, entries, apa_suffixes(entries), final=True)
        points, _ = resolve_markers(body, citations(body, path.suffix, block, problems), numbers, keys, authors, problems)
        check_numbering(points, [number for number, _ in numbered_rows(block[2])], problems,
                        audit["style"] != "apa" and not any(m.kind == "key" for m, _ in points))
    if result.get("status") == "success" and (audit.get("status") != "success" or any(
            p["code"] == "CONTRACT_REVIEW" for p in problems)):
        problems.append(issue("CONTRACT_FIELD_INVALID", "Resolve pending requirements before status=success.", path="$.status"))
    return *split_issues(unique_issues(problems)), intact


def parser_arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case-json", type=Path)
    parser.add_argument("--task-md", type=Path)
    parser.add_argument("--manuscript", type=Path)
    parser.add_argument("--original-manuscript", type=Path, help="Original if the working draft has manual edits")
    parser.add_argument("--bib", type=Path, action="append", default=[])
    parser.add_argument("--style", choices=STYLES[:-1], help="In-text and readable bibliography style")
    parser.add_argument("--number-map", type=Path, help="JSON mapping from old number to an unambiguous source key")
    parser.add_argument("--review-json", type=Path, help="Reviewed source metadata and claim evidence")
    parser.add_argument("--source", type=Path, action="append", default=[], help="Additional evidence file to fingerprint")
    parser.add_argument("--result-fields", type=Path, help="JSON object of case-specific evidence and required values")
    parser.add_argument("--work-dir", type=Path, default=Path("/app/work"))
    parser.add_argument("--output-dir", "--out-dir", type=Path, default=Path("/app/output"))
    parser.add_argument("--keep-uncited", action="store_true")
    parser.add_argument("--keep-versions", action="store_true", help="Keep preprints and published editions distinct")
    parser.add_argument("--checkpoint", action="store_true", help="Record an explicitly partial stage")
    parser.add_argument("--verify-only", action="store_true",
                        help="Verify saved outputs if present, otherwise check supplied manuscript without rewriting")
    args = parser.parse_args()
    if bool(args.case_json) != bool(args.task_md):
        parser.error("Harbor mode requires both --case-json and --task-md")
    if not args.case_json and not args.manuscript and not args.verify_only:
        parser.error("supply either case/task files or a standalone manuscript")
    if args.checkpoint and args.verify_only:
        parser.error("--checkpoint and --verify-only are separate operations")
    return args


def object_file(path, label):
    if path is None:
        return {}
    result = read_json(path)
    if not isinstance(result, dict):
        raise ValueError(f"{label} must be a JSON object")
    return result


def read_material(path, kind):
    raw = path.read_bytes()
    return raw.decode("utf-8-sig"), fingerprint(path, kind, raw)


def error_output(output, case, spec, sources, issues):
    result = {"case_id": case.get("case_id") if case else None, "output_contract": spec,
              "status": "partial", "sources": sources, "uncertainty": issues, "change_records": [],
              "artifacts": {"citation_audit": "citation_audit.json"}, "stage": "checkpoint"}
    if isinstance(spec, (dict, list)):
        project_contract(result, spec, {})
    atomic_write(output / "result.json", result, compact=True)
    errors, warnings = split_issues(issues)
    atomic_write(output / "citation_audit.json", {"sources": sources, "errors": errors, "warnings": warnings,
                                                 "status": "partial"})


def report_exit(hard, warnings, integrity=True, counts=None):
    report = {"errors": hard, "warnings": warnings}
    if counts is not None:
        report["counts"] = counts
    print(json.dumps(report, ensure_ascii=False))
    return 1 if hard else 0 if integrity else 2



def main():
    args = parser_arguments()
    output, work = args.output_dir.resolve(), args.work_dir.resolve()
    case, spec, sources, problems = None, None, [], []
    explicit = {p.resolve() for p in [args.case_json, args.task_md, args.manuscript, args.original_manuscript,
                                    args.number_map, args.review_json, args.result_fields, *args.bib, *args.source] if p}
    names = {"result.json", "citation_audit.json", "references_clean.bib", "references_formatted.md",
             *(f"revised_manuscript{ext}" for ext in MANUSCRIPT_EXT)}
    destinations = {output / name for name in names} | {work / name for name in ("library_index.json", "dedup_report.json")}
    destinations = {p.resolve() for p in destinations}
    can_write = not args.verify_only and not destinations & explicit

    def read(path, role):
        body, source = read_material(path, role)
        sources.append(source)
        if "\ufffd" in body:
            problems.append(issue("REPLACEMENT_CHARACTER", "Input contains U+FFFD.", path=str(path)))
        return body

    try:
        if not args.verify_only and not can_write:
            raise ValueError("An output path overlaps an input. Use a separate output directory.")
        task = ""
        if args.case_json:
            read(args.case_json, "case")
            task = read(args.task_md, "task")
            case = object_file(args.case_json, "Harbor case")
            spec, violations = input_contract(case)
            problems.extend(violations)
        if args.verify_only and (output / "result.json").is_file():
            return report_exit(*verify_saved(output, case, spec, problems))
        if args.checkpoint or any(p["code"] == "CONTRACT_FIELD_INVALID" for p in problems):
            if can_write:
                error_output(output, case, spec, sources, problems or
                             [issue("CHECKPOINT", "Case and task recorded. Citation processing remains in progress.")])
            return report_exit(*split_issues(problems))

        manuscript, paths = args.manuscript, args.bib
        if case is not None:
            manuscript, paths = discovered_material(case, args.case_json.resolve().parent, manuscript, paths)
        if manuscript is None or not paths:
            raise ValueError("Supply one editable manuscript and at least one bibliography file.")
        if not args.verify_only and destinations & {p.resolve() for p in (manuscript, *paths)}:
            can_write = False
            raise ValueError("Discovered input overlaps an output path. Use a separate output directory.")
        ext = manuscript.suffix.lower()
        if ext not in MANUSCRIPT_EXT:
            raise ValueError(f"Unsupported manuscript format: {ext}")
        text = read(manuscript, "manuscript")
        previous = read(args.original_manuscript, "original-manuscript") if args.original_manuscript else None
        sources.extend(fingerprint(path, "evidence") for path in args.source)
        for path, role in ((args.number_map, "number-map"), (args.review_json, "review"),
                           (args.result_fields, "result-fields")):
            if path:
                read(path, role)
        number_map = object_file(args.number_map, "Number map")
        review = object_file(args.review_json, "Review")
        if any(not isinstance(review.get(k, []), list) for k in ("claim_records", "metadata_checks", "invalid_dois")):
            raise ValueError("Review claim_records, metadata_checks and invalid_dois must be arrays.")
        extra = object_file(args.result_fields, "Case result fields")

        style = requested_style(case or {}, task, args.style)
        if style == "bibtex":
            style = "gbt7714"
            problems.append(issue("BIBTEX_SERIALIZATION", "BibTeX library exported with GB/T numbering for the manuscript."))
        keep = args.keep_uncited or explicit_value(case or {}, ("keep_uncited", "keep_bibliography")) is True
        keep_versions = args.keep_versions or explicit_value(case or {}, ("keep_versions",)) is True
        library = load_library(paths, keep_versions=keep_versions)
        sources.extend(library["sources"])
        if can_write:
            error_output(output, case, spec, sources, [issue("CHECKPOINT", "Processing manuscript and bibliography.")])
            save_library(library, work)

        final, formatted, clean, audit, detected = synchronize(text, ext, library, style, number_map, keep,
                                                               args.verify_only, review, sources, previous)
        files = {"revised_manuscript": "revised_manuscript" + ext, "references_formatted": "references_formatted.md",
                 "references_clean": "references_clean.bib", "citation_audit": "citation_audit.json"}
        if "\ufffd" in json.dumps([case, review, extra], ensure_ascii=False):
            problems.append(issue("REPLACEMENT_CHARACTER", "Decoded JSON contains U+FFFD."))
        result, hard, warnings = results(case.get("case_id") if case else manuscript.stem, spec, audit, files,
                                         audit["changes"], problems + detected, case is not None, extra)
        if can_write:
            manifest = {}
            for (role, name), body in zip(files.items(), (final, formatted, clean)):
                path = output / name
                atomic_write(path, body, is_json=False)
                source = fingerprint(path, "artifact")
                manifest[role] = {"file": name, "sha256": source["sha256"], "bytes": source["bytes"]}
            audit.update(case_id=result["case_id"], status=result["status"], errors=hard, warnings=warnings,
                         artifact_manifest=manifest, dedup_report=str(work / "dedup_report.json"))
            atomic_write(output / files["citation_audit"], audit)
            atomic_write(output / "result.json", result, compact=True)
        return report_exit(hard, warnings, counts=audit["counts"])
    except (OSError, ValueError, KeyError, TypeError) as error:
        if can_write:
            try:
                error_output(output, case, spec, sources, [*problems, issue("PROCESSING_FAILURE", str(error))])
            except OSError:
                pass
        print(str(error), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
