"""Validate text, fenced blocks, and the generated bilingual Markdown."""
import html
from pathlib import Path
import re
import unicodedata
from urllib.parse import quote, unquote, urlsplit

from translation_contract import issue

CID = re.compile(r"\(\s*cid\s*:\s*\d+\s*\)", re.I)
FENCE = re.compile(r"^ {0,3}(\x60{3,}|~{3,})(.*)$")
INLINE_LINK = re.compile(r"(?<!\\)\[([^\[\]\n]|\[[^\[\]\n]*\])*\]\([ \t]*")
INLINE_CODE = re.compile(r"(?<![\\\x60])(\x60+)(?!\x60)(.+?)(?<!\x60)\1(?!\x60)")
ANGLE_DESTINATION = re.compile(r"(?<!\\)\]\([ \t]*<([^<>\r\n]+)>")
REFERENCE_DEF = re.compile(
    r"^ {0,3}\[(?!\^)[^\[\]\n]+\]:\s*(<[^>\n]+>|\S+)"
    r"""(?:[ \t]+(?:"[^"]*"|'[^']*'|\([^)]*\)))?\s*$"""
)


def character_problems(value):
    counts = (
        ("REPLACEMENT_CHARACTER", value.count("\ufffd"), "Unicode replacement character U+FFFD"),
        ("PRIVATE_USE_CHARACTER", sum(unicodedata.category(char) == "Co" for char in value),
         "Private-use character"),
        ("CID_PLACEHOLDER", len(CID.findall(value)), "Unresolved PDF CID placeholder"),
    )
    for code, count, detail in counts:
        if count:
            yield issue(code, detail, count=count)


def fence_transition(line, active):
    match = FENCE.match(line)
    if not match:
        return active
    marker, tail = match.groups()
    if not active:
        return None if marker[0] == chr(96) and chr(96) in tail else marker
    if marker[0] == active[0] and len(marker) >= len(active) and not tail.strip():
        return None
    return active


def fence_scan(value):
    active = None
    opening = None
    prose = []
    for number, line in enumerate(value.splitlines(), 1):
        updated = fence_transition(line, active)
        if not active and updated:
            opening = number
        if not active and not updated:
            prose.append((number, line))
        active = updated
    return prose, opening if active else None


def destinations(line):
    definition = REFERENCE_DEF.fullmatch(line)
    if definition:
        yield definition[1].strip("<>")
    literals = [match.span() for match in INLINE_CODE.finditer(line)]
    for match in INLINE_LINK.finditer(line):
        if any(start <= match.start() < end for start, end in literals):
            continue
        start = match.end()
        if line.startswith("&lt;", start):
            end = line.find("&gt;", start + 4)
            if end >= 0:
                yield line[start + 4:end]
            continue
        if line[start:start + 1] == "<":
            end = line.find(">", start + 1)
            if end >= 0:
                yield line[start + 1:end]
            continue
        depth = 0
        escaped = False
        for end in range(start, len(line)):
            char = line[end]
            if escaped:
                escaped = False
                continue
            if char == "\\":
                escaped = True
            elif char == "(":
                depth += 1
            elif char == ")" and depth:
                depth -= 1
            elif not depth and (char == ")" or char.isspace()):
                yield line[start:end]
                break


def reference_problem(destination, directory):
    path = None
    # Backslash-escaped punctuation and percent-encoded filenames are common in links.
    decoded = re.sub(r"\\([() \[\]<>])", r"\1", destination)
    try:
        target = urlsplit(decoded)
        if not target.scheme and not target.netloc:
            if target.path:
                path = directory / unquote(target.path)
        elif target.scheme == "file" and target.netloc in ("", "localhost"):
            path = Path(unquote(target.path))
        if path is None or path.exists():
            return None
    except (OSError, ValueError):
        pass
    return issue("MARKDOWN_REFERENCE_MISSING", "Internal Markdown reference does not resolve",
                 destination=destination)


def markup_problems(value, directory, rendered=False):
    prose, opening = fence_scan(value)
    if opening is not None:
        yield issue("MARKDOWN_FENCE_UNCLOSED", "Markdown code block has no closing fence", line=opening)
    for number, line in prose:
        for destination in destinations(line):
            problem = reference_problem(html.unescape(destination) if rendered else destination, directory)
            if problem:
                yield {**problem, "line": number}


def table_cell(value):
    if value is None:
        return "⟦未译 / UNTRANSLATED⟧"
    active = None
    result = []

    def escape(chunk):
        return html.escape(chunk, quote=False).replace("|", "&#124;").replace(chr(96), "&#96;")

    def literal(chunk):
        return escape(chunk).replace("[", "&#91;").replace("]", "&#93;").replace("\\", "&#92;")

    for raw_line in str(value).splitlines() or [""]:
        updated = fence_transition(raw_line, active)
        if active or updated:
            result.append(literal(raw_line))
        else:
            parts, offset = [], 0
            for match in INLINE_CODE.finditer(raw_line):
                parts.extend([escape_link_text(raw_line[offset:match.start()], escape), literal(match[0])])
                offset = match.end()
            parts.append(escape_link_text(raw_line[offset:], escape))
            result.append("".join(parts))
        active = updated
    return "<br>".join(result)


def escape_link_text(value, escape):
    value = ANGLE_DESTINATION.sub(lambda match: "](" + quote(match[1], safe="/%:@?=&#+!$*,;-_~"),
                                  value)
    return escape(value)


def alignment_markdown_problems(value, expected, count, directory):
    yield from character_problems(value)
    yield from markup_problems(value, directory, rendered=True)
    lines = value.splitlines()
    if len(lines) != count + 4 or any(
        not line.startswith("|") or not line.endswith("|") or line.count("|") != 6
        for line in lines[2:]
    ):
        yield issue("MARKDOWN_TABLE_INVALID", "Expected one escaped five-cell table row per aligned unit")
    if value != expected:
        yield issue("MARKDOWN_ALIGNMENT_MISMATCH", "Markdown differs from the canonical rendering of the audited rows")
