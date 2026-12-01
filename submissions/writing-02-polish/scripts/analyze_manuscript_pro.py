#!/usr/bin/env python3
"""Build a read-only manuscript index and an editorial workbench."""
from __future__ import annotations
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
import tempfile

FORMATS = {".txt", ".md", ".markdown", ".tex", ".json", ".pdf", ".docx"}
TEXT_KEYS = set("text manuscript_text draft_text original_text body content markdown latex abstract manuscript draft "
                "introduction methods results discussion conclusion limitations paragraphs sentences sections chapters".split())
TARGETS = set("manuscript manuscripts manuscript_text manuscript_path draft drafts draft_text draft_path target".split())
LOCATORS = ("path", "file", "file_path", "relative_path", "local_path", "mount_path", "filename")
CITE = re.compile(r"\\(?:[A-Za-z]*cite[A-Za-z]*|parencite|textcite)\*?\s*(?:\[[^]\n]*\]\s*){0,2}\{([^{}]+)\}"
                  r"|\[(\s*\d+[a-z]?(?:\s*[,;，；–-]\s*\d+[a-z]?)*\s*)\](?!\()|(\[[^]\n]*@[\w.:/-]+[^]\n]*\])", re.I)
REF_ID = r"[A-Z]?\d+(?:[.-]\d+)*(?:\([a-z]\)|[a-z](?![A-Za-z]))?"
REF = re.compile(r"\\(?:[A-Za-z]*ref|label)\*?\s*\{[^{}\n]+\}|(?<![A-Za-z])"
                 r"(?:figures?|figs?\.?|tables?\.?|equations?|eqs?\.?|公式|图|表|式)\s*(?:"
                 + REF_ID + r"|\(" + REF_ID + r"\))(?:\s*(?:[,，、–—-]|and\b|to\b|和|至)\s*" + REF_ID + r")*", re.I)
FORMULA = re.compile(r"(?<!\\)\$\$[\s\S]+?(?<!\\)\$\$|(?<![\\$])\$(?![\s$])(?:\\.|[^$\n\\])+?(?<!\s)\$(?!\$)"
                     r"|\\\([\s\S]+?\\\)|\\\[[\s\S]+?\\\]"
                     r"|\\begin\s*\{((?:equation|align|alignat|gather|multline|flalign|math|displaymath)\*?)\}"
                     r"[\s\S]*?\\end\s*\{\1\}")
NUM = r"[+\-−]?(?:\d{1,3}(?:[,，]\d{3})+|\d+)(?:[.．]\d+)?(?:[eE][+\-−]?\d+)?|[+\-−]?[.．]\d+(?:[eE][+\-−]?\d+)?"
UNIT = (r"(?:[YZEPTGMkhdcmunpfazyµμ]?(?:mol|Pa|Hz|Bq|Gy|Sv|L|W|J|V|N|T|A|F|Ω|m|g|s)|"
        r"mM|µM|μM|M|min|hr|h|d|wk|rpm|ppm|ppb|kDa|eV|mmHg|°\s*[CFK]|℃|℉|K|%|％|‰|"
        r"seconds?|minutes?|hours?|weeks?|days?|lit(?:er|re)s?|meters?|metres?|grams?|percent|fold|"
        r"摄氏度|小时|分钟|毫秒|秒|公斤|千克|毫克|微克|克|毫米|厘米|微米|纳米|米|万|亿|组|例|名|次|倍)")
UNIT_POWER = UNIT + r"(?:\^?\{?[+\-−]?\d+\}?|[⁻⁺]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)?"
QUANTITY = re.compile(r"(?<![A-Za-z0-9_.．])(?P<number>" + NUM + r")(?!\d)(?:[ \t~]*"
                      r"(?P<unit>" + UNIT_POWER + r"(?:\s*[/·⋅]\s*" + UNIT_POWER
                      + r"|\s+" + UNIT_POWER + r")*)(?![A-Za-z0-9]))?")
SI = re.compile(r"\\(?:SI|qty)\*?(?:\[[^]\n]*\])?\{(" + NUM + r")\}\{([^{}]+)\}")
CUES = {
    "tentative": r"\b(?:may|might|could|potentially|possibly|suggest(?:s|ed)?|appear(?:s|ed)?|seem(?:s|ed)?)\b|可能|或许|似乎|提示|初步",
    "assertive": r"\b(?:prove[sd]?|demonstrat(?:e[sd]?|ing)|establish(?:es|ed)?|confirm(?:s|ed)?|certainly)\b|证实|证明|必然|明确表明",
    "scope": r"\b(?:only|all|each|every|always|generally|at least|at most|likely|typically|approximately|about|under|unless|if)\b|仅|所有|每个|通常|至少|至多|大约|约|除非|若",
    "causality": r"\b(?:caus(?:e[sd]?|al(?:ity)?)|lead(?:s)? to|result(?:s|ed)? in|because|associat(?:e[sd]?|ion)|correlat(?:e[sd]?|ion))\b|导致|造成|源于|引起|相关|关联",
    "negation": r"\b(?:not|no|never|neither|nor|without|lack(?:s|ed|ing)?|cannot|\w+n['’]t)\b|并非|未必|没有|尚未|未见|不能|未|无|不",
}
CUES = {key: re.compile(pattern, re.I) for key, pattern in CUES.items()}
FIRST_READ = {key: re.compile(pattern, re.I) for key, pattern in {
    "meta_discourse": r"\b(?:as requested|as discussed in (?:our|the) (?:chat|conversation)|here(?:'s| is) (?:the|your) (?:polished|revised)|I (?:have )?(?:revised|polished)|as an AI|I can help (?:you )?(?:rewrite|polish))\b|根据(?:您的?|你的?)要求|以下是(?:润色|修改)|已按要求|作为(?:一个)?AI",
    "referent": r"^\s*(?:this|that|these|those|it)\b|上述|前述|该项|其结果|由此可见",
    "nominalization": r"\b(?:conduct(?:ed|ing)? an? (?:analysis|evaluation)|perform(?:ed|ing)? an? (?:assessment|evaluation)|implementation of|in order to|undergo(?:es|ne)? a process of)\b|进行.{0,12}的(?:分析|评估|研究)|对.{1,18}进行",
    "genre_review": r"\b(?:groundbreaking|revolutionary|unprecedented)\b|颠覆性|世界领先|史无前例",
    "double_negation": r"\b(?:not unlikely|not impossible|not uncommon|cannot rule out)\b|并非不|不无|不能排除|不可忽略",
}.items()}
ABBR_DOT = re.compile(r"\b(?:e\.g|i\.e|et al|vs|etc|cf|Dr|Mr|Ms|Prof|No|Vol|pp|Fig|Figs|Eq|Eqs)\.", re.I)
ENDING = re.compile(r'[。！？｡]+[”’」』）】]*|[.!?]+["”’\x27)\]]*(?=\s|$|[\u3400-\u9fff])')
HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+(.+?)\s*#*\s*$|^\s*\\(?:chapter|(?:sub){0,2}section)\*?(?:\[[^]]*\])?\{([^{}]+)\}\s*$", re.M)
FENCE = re.compile(r"^[ \t]*(?:(?:>[ \t]*)+)?(?:(?:[-+*]|\d+[.)])[ \t]+)?(?P<mark>\x60{3,}|~{3,})(?P<tail>.*)$")
INLINE_CODE = re.compile(r"(?<!\x60)(\x60+)(?!\x60)[^\n]*?(?<!\x60)\1(?!\x60)")
TEX_LITERAL = re.compile(r"\\begin\s*\{(verbatim\*?|Verbatim|lstlisting|minted)\}[\s\S]*?\\end\s*\{\1\}"
                         r"|\\verb\*?([^A-Za-z\s])[^\n]*?\2"
                         r"|\\[\\%]|%[^\r\n]*")
ACRONYM = re.compile(r"(?<![A-Za-z0-9-])(?=[A-Z0-9-]*[A-Z])[A-Z][A-Z0-9-]{1,11}(?![A-Za-z0-9-])")
LONG_FORM = re.compile(r"([\u3400-\u9fff]{2,12}|[A-Za-z][A-Za-z-]*(?: +[A-Za-z][A-Za-z-]*){1,10})"
                       r"\s*[（(]([A-Z][A-Z0-9-]{1,11})[)）]")
WORD = re.compile(r"(?<![A-Za-z])[A-Za-z][A-Za-z-]{3,}(?![A-Za-z])")
STOP = set("about after also among been between does from have however more only same such than that their "
           "these they this those used were what when where which while will with would figure table".split())

def read_json(data):
    def pairs(entries):
        result = dict(entries)
        if len(result) != len(entries):
            raise ValueError("duplicate JSON object key")
        return result

    def finite(token):
        value = float(token)
        if not math.isfinite(value):
            raise ValueError("non-finite JSON number")
        return value

    value = json.loads(data, object_pairs_hook=pairs, parse_float=finite, parse_constant=finite)
    json.dumps(value, ensure_ascii=False).encode("utf-8")
    return value

def json_equal(first, second):
    if type(first) in (int, float) and type(second) in (int, float):
        return first == second
    if type(first) is not type(second):
        return False
    if isinstance(first, dict):
        return first.keys() == second.keys() and all(json_equal(first[key], second[key]) for key in first)
    if isinstance(first, list):
        return len(first) == len(second) and all(json_equal(a, b) for a, b in zip(first, second))
    return first == second

def workspace(path):
    path = Path(path)
    resolved = path.resolve()
    for blocked in (Path("/app/output"), Path("/input")):
        if any(candidate.is_relative_to(root) for candidate in (path.absolute(), resolved)
               for root in (blocked, blocked.resolve())):
            raise ValueError("work directory must be outside /app/output and /input")
    return resolved

def write_work(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".w02-", delete=False,
                                     mode="w", encoding="utf-8", newline="\n") as handle:
        pending = Path(handle.name)
        try:
            handle.write(text)
            handle.close()
            os.replace(pending, path)
        finally:
            pending.unlink(missing_ok=True)

def erase(text):
    return re.sub(r"[^\r\n]", " ", text)

def markdown_body(text):
    """Mask fenced blocks and return the opening line of any unclosed fence."""
    lines, opened = [], None
    for line_no, line in enumerate(text.splitlines(keepends=True), 1):
        match = FENCE.fullmatch(line.rstrip("\r\n"))
        if opened:
            lines.append(erase(line))
            if match and match["mark"][0] == opened[0] and len(match["mark"]) >= opened[1] and not match["tail"].strip():
                opened = None
        elif match and (match["mark"][0] == "~" or "\x60" not in match["tail"]):
            opened = (match["mark"][0], len(match["mark"]), line_no)
            lines.append(erase(line))
        else:
            lines.append(line)
    return "".join(lines), opened[2] if opened else None

def tex_body(text, comments=True):
    return TEX_LITERAL.sub(lambda m: m[0] if m[0] in (r"\%", r"\\") or
                           not comments and m[0].startswith("%") else erase(m[0]), text)

def fingerprint(raw):
    return {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}

def quantities(text):
    def entry(number, unit):
        normalized = number.translate(str.maketrans("−．，,", "-.,,")).replace(",", "").lower()
        mantissa, marker, exponent = normalized.partition("e")
        return {"number": number, "unit": unit or "", "written_value": normalized,
                "decimal_places": len(mantissa.partition(".")[2]), "exponent": exponent if marker else None}

    found = [entry(m[1], m[2]) for m in SI.finditer(text)]
    text = SI.sub(lambda m: erase(m[0]), text)
    text = re.sub(r"\\(?:mathrm|text|textrm)\s*\{([^{}]*)\}", r"\1", text)
    text = re.sub(r"\\([%,;:!])", lambda m: "%" if m[1] == "%" else " ", text)
    return found + [entry(m["number"], m["unit"]) for m in QUANTITY.finditer(text)]

def extract_locks(text):
    output = {"formulas": [m[0] for m in FORMULA.finditer(text)]}
    for name, pattern in (("citations", CITE), ("references", REF)):
        output[name] = [m[0] for m in pattern.finditer(text)]
        text = pattern.sub(lambda m: erase(m[0]), text)
    output["quantities"] = quantities(text)
    prose = FORMULA.sub(lambda m: erase(m[0]), text)
    for name, pattern in CUES.items():
        output[name] = [{"cue": m[0], "offset": m.start(),
                         "context": text[max(0, m.start() - 18):m.end() + 48].strip()}
                        for m in pattern.finditer(prose)]
    return output

def json_blocks(value, pointer=(), prose=False):
    if isinstance(value, str) and prose and value.strip():
        yield value, {"json_path": list(pointer)}
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from json_blocks(item, (*pointer, index), prose)
    elif isinstance(value, dict):
        named_sections = bool(pointer and pointer[-1] in ("sections", "chapters"))
        for key, item in value.items():
            if key.lower() in TEXT_KEYS or named_sections or isinstance(item, (dict, list)):
                yield from json_blocks(item, (*pointer, key), key.lower() in TEXT_KEYS or named_sections)

def read_blocks(raw, kind):
    if kind == "pdf":
        if shutil.which("pdftotext"):
            data = subprocess.run(["pdftotext", "-layout", "-enc", "UTF-8", "-", "-"], input=raw,
                                  capture_output=True, check=True, timeout=90).stdout.decode("utf-8")
            pages = data.removesuffix("\f").split("\f")
        else:
            import fitz
            with fitz.open(stream=raw, filetype="pdf") as document:
                pages = [page.get_text(sort=True) for page in document]
        yield from ((page, {"page": index}) for index, page in enumerate(pages, 1))
    elif kind == "docx":
        from io import BytesIO
        from docx import Document
        document = Document(BytesIO(raw))
        yield from ((p.text, {"docx_paragraph": index}) for index, p in enumerate(document.paragraphs, 1))
        for table_no, table in enumerate(document.tables, 1):
            for row_no, row in enumerate(table.rows, 1):
                for col_no, cell in enumerate(row.cells, 1):
                    yield cell.text, {"docx_cell": [table_no, row_no, col_no]}
    elif kind == "json":
        yield from json_blocks(read_json(raw), prose=True)
    else:
        yield raw.decode("utf-8-sig"), {}

def case_targets(value, root, pointer=(), active=False):
    if isinstance(value, dict):
        role = str(value.get("role", value.get("kind", value.get("type", "")))).lower()
        active = active or role in TARGETS
        if role in {"reference", "glossary", "source", "style", "evidence", "background"}:
            return
        for key in LOCATORS if active else ():
            if isinstance(value.get(key), str):
                yield root / value[key], None, (*pointer, key)
                return
        for key, item in value.items():
            if key not in {"output_contract", "task", "instructions", "constraints", "artifacts_out"}:
                named_sections = bool(pointer and pointer[-1] in ("sections", "chapters"))
                nested = active and (named_sections or key in TEXT_KEYS or key in {"files", "parts", "path"}) or key in TARGETS
                yield from case_targets(item, root, (*pointer, key), nested)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from case_targets(item, root, (*pointer, index), active)
    elif active and isinstance(value, str) and value.strip():
        text_key = pointer[-1] in {"text", "original_text", "manuscript_text", "draft_text", "body", "content"}
        if not text_key and "\n" not in value and Path(value).suffix.lower() in FORMATS:
            yield root / value, None, pointer
        else:
            yield None, value, pointer

def paragraphs(text, body):
    cursor, section = 0, ""
    for heading in HEADING.finditer(body):
        if heading.start() > cursor:
            yield cursor, heading.start(), section
        section = (heading[1] or heading[2]).strip()
        cursor = heading.end()
    yield cursor, len(text), section

def sentence_spans(body):
    protected = ABBR_DOT.sub(lambda m: m[0].replace(".", "_"), body)
    for pattern in (FORMULA, CITE, REF, re.compile(r"https?://\S*[A-Za-z0-9/#_-]")):
        protected = pattern.sub(lambda m: re.sub(r"\S", "_", m[0]), protected)
    start = 0
    for boundary in ENDING.finditer(protected):
        yield start, boundary.end()
        start = boundary.end()
    if start < len(body):
        yield start, len(body)

def make_document(blocks, kind, source_id, wanted_terms, diagnostics):
    doc = {"source_id": source_id, "paragraphs": [], "terms": [], "abbreviations": []}
    terms, acronyms, sentence_no = {}, {}, 0
    counts, corpus = Counter(), []
    for text, origin in blocks:
        if not text.strip() and "page" in origin:
            diagnostics.append({"code": "EMPTY_PAGE_TEXT", "source_id": source_id, **origin})
        body = tex_body(text) if kind == "tex" else INLINE_CODE.sub(lambda m: erase(m[0]), markdown_body(text)[0])
        segmented = FORMULA.sub(lambda m: m[0].replace("\r", "_").replace("\n", "_"), body)
        for start, end, section in paragraphs(text, segmented):
            for part in re.finditer(r"\S[\s\S]*?(?=\r?\n[ \t]*\r?\n|$)", segmented[start:end]):
                left, right = start + part.start(), start + part.end()
                p_id = f"{source_id}-P{len(doc['paragraphs']) + 1:04d}"
                paragraph = {"paragraph_id": p_id, "section": section, **origin,
                             "line": text.count("\n", 0, left) + 1, "locks": extract_locks(body[left:right]),
                             "sentences": []}
                for a, b in sentence_spans(body[left:right]):
                    span = body[left + a:left + b]
                    if not span.strip():
                        continue
                    offset = left + a + len(span) - len(span.lstrip())
                    finish = offset + len(span.strip())
                    sentence_no += 1
                    s_id = f"{source_id}-S{sentence_no:05d}"
                    clean = body[offset:finish]
                    where = {"sentence_id": s_id, "line": text.count("\n", 0, offset) + 1, **origin}
                    cues = [{"kind": label, "match": m[0]} for label, pattern in FIRST_READ.items()
                            for m in pattern.finditer(clean)]
                    sentence = {**where, "start": offset, "end": finish, "text": text[offset:finish],
                                "locks": extract_locks(clean), "first_read": cues}
                    paragraph["sentences"].append(sentence)
                    prose = FORMULA.sub(" ", CITE.sub(" ", REF.sub(" ", clean)))
                    corpus.append((prose.casefold(), where))
                    for term in (m[0] for m in WORD.finditer(prose) if m[0].casefold() not in STOP):
                        counts[term.casefold()] += 1
                        terms.setdefault(term.casefold(), {"term": term, "first": where})
                    for match in ACRONYM.finditer(prose):
                        acronyms.setdefault(match[0], {"short": match[0], "first": where, "definitions": []})
                    for match in LONG_FORM.finditer(prose):
                        words, short = match[1].split(), match[2]
                        while len(words) > 1 and "".join(word[0] for word in words).upper() != short:
                            words.pop(0)
                        if short in acronyms and (len(words) > 1 or re.search(r"[\u3400-\u9fff]", words[0])):
                            name = " ".join(words)
                            acronyms[short]["definitions"].append({"candidate": name, **where})
                            wanted_terms.add(name)
                doc["paragraphs"].append(paragraph)
    for term in sorted(wanted_terms, key=lambda value: (value.casefold(), value)):
        key = term.casefold()
        pattern = re.escape(key)
        if key.isascii():
            pattern = r"(?<![a-z0-9-])" + pattern + r"(?![a-z0-9-])"
        hits = [where for prose, where in corpus if re.search(pattern, prose)]
        if hits:
            terms[key], counts[key] = {"term": term, "first": hits[0]}, len(hits)
    chosen = {term.casefold() for term in wanted_terms}
    doc["terms"] = [dict(row, count=counts[key]) for key, row in terms.items() if counts[key] > 1 or key in chosen]
    doc["abbreviations"] = list(acronyms.values())
    return doc

def render(index):
    yield "# Manuscript workbench · v3.0\n\nRead the original before editing. Cues mark locations to review.\n"
    for item in index["sources"]:
        yield f"- {item['source_id']} · {item['role']} · {item['name']} · {item['bytes']} bytes · {item['sha256']}\n"
    for diagnostic in index["diagnostics"]:
        yield "\n- " + json.dumps(diagnostic, ensure_ascii=False) + "\n"
    for doc in index["documents"]:
        yield f"\n## {doc['source_id']}\n\n"
        for row in doc["abbreviations"]:
            yield f"- Abbreviation {row['short']} first seen at {row['first']['sentence_id']}; verify its meaning and scope.\n"
        for row in sorted(doc["terms"], key=lambda item: -item["count"])[:20]:
            yield f"- Term candidate {row['term']} first seen at {row['first']['sentence_id']} ({row['count']} matches).\n"
        for p in doc["paragraphs"]:
            yield f"\n### {p['paragraph_id']} · {p['section'] or '(source order)'}\n"
            for s in p["sentences"]:
                cues = ", ".join(sorted({cue["kind"] for cue in s["first_read"]}))
                locks = ", ".join(f"{key}={len(value)}" for key, value in s["locks"].items() if value)
                excerpt = re.sub(r"\s+", " ", s["text"])[:180]
                yield f"\n- {s['sentence_id']} · line {s['line']} · {excerpt} · {locks or 'no lexical locks'} · {cues or 'read in context'}\n"

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", "--manuscript", action="append", type=Path, default=[])
    parser.add_argument("--case-json", type=Path)
    parser.add_argument("--task-md", type=Path)
    parser.add_argument("--reference", action="append", type=Path, default=[])
    parser.add_argument("--term", action="append", default=[])
    parser.add_argument("--work-dir", type=Path, default=Path("/app/work"))
    args = parser.parse_args()
    try:
        work = workspace(args.work_dir)
        case_raw = args.case_json.read_bytes() if args.case_json else None
        case = read_json(case_raw) if case_raw is not None else {}
        if not isinstance(case, dict):
            raise ValueError("case JSON must be an object")
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))
    targets = [(path, None, ()) for path in args.input]
    if not targets and args.case_json:
        targets = list(case_targets(case, args.case_json.parent))
    index = {"version": "3.0", "case_id": case.get("case_id"), "sources": [], "documents": [], "diagnostics": []}
    sources, documents, diagnostics = (index[key] for key in ("sources", "documents", "diagnostics"))
    support = [(args.case_json, "case"), (args.task_md, "task")] + [(p, "reference") for p in args.reference]
    entries = [(path or args.case_json, inline, pointer, "manuscript") for path, inline, pointer in targets]
    entries += [(path, None, (), role) for path, role in support if path is not None]
    seen = set()
    for number, (path, inline, pointer, role) in enumerate(entries, 1):
        source_id = f"S{number:03d}"
        try:
            resolved = path.resolve()
            if resolved in (work / "manuscript_workbench.md", work / "invariants.json"):
                parser.error("workspace reports would replace a source file")
            key = (resolved, pointer if inline is not None else (), role)
            if key in seen:
                continue
            seen.add(key)
            raw = inline.encode("utf-8") if inline is not None else case_raw if path == args.case_json else path.read_bytes()
            kind = path.suffix.lower().lstrip(".") if inline is None else "txt"
            sources.append({"source_id": source_id, "name": path.name, "role": role, "format": kind,
                            **({"case_json_path": list(pointer)} if pointer else {}), **fingerprint(raw)})
            if role == "manuscript":
                blocks = [(inline, {"json_path": list(pointer)})] if inline is not None else read_blocks(raw, kind)
                if inline is None and path.suffix.lower() not in FORMATS:
                    raise ValueError("unsupported manuscript format")
                doc = make_document(blocks, kind, source_id, set(args.term), diagnostics)
                if doc["paragraphs"]:
                    documents.append(doc)
                else:
                    diagnostics.append({"code": "NO_EDITABLE_TEXT", "source_id": source_id})
        except Exception as exc:
            diagnostics.append({"code": "SOURCE_UNAVAILABLE", "source_id": source_id, "name": path.name,
                                "reason": type(exc).__name__})
    if not documents:
        diagnostics.append({"code": "NO_MANUSCRIPT_INDEX", "action": "Inspect the task and pass the exact draft via --input."})
    write_work(work / "manuscript_workbench.md", "".join(render(index)))
    write_work(work / "invariants.json", json.dumps(index, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"documents": len(documents), "sources": len(sources), "diagnostics": len(diagnostics)}))
    return 0 if documents else 1


if __name__ == "__main__":
    raise SystemExit(main())
