"""Inspect fenced Markdown and links without network requests."""
import html
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

from nanopub_contract import issue

FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
QUOTE = re.compile(r"^ {0,3}>[ \t]?")
INDENT = re.compile(r"^[ \t]*")
INLINE_CODE = re.compile(r"(?<![\\`])(`+)(?!`)(.+?)(?<!`)\1(?!`)")
INLINE_LINK = re.compile(r"(?<!\\)\[([^\[\]\n]|\[[^\[\]\n]*\])*\]\([ \t]*")
REFERENCE_DEF = re.compile(r"^ {0,3}\[(?!\^)([^\[\]\n]+)\]:\s*(<[^>\n]+>|\S+)")
REFERENCE_USE = re.compile(r"(?<!\\)\[([^\[\]]+)\]\[([^\[\]]*)\]")


def fence_scan(value):
    active, prose, problems = None, [], []
    for number, line in enumerate(value.splitlines(), 1):
        depth = 0
        while match := QUOTE.match(line):
            depth += 1
            line = line[match.end():]
        if active and depth < active[0] and line.strip():
            problems.append(active[2])
            active = None
        match = FENCE.match(line)
        if active:
            if match and depth == active[0] and match[1][0] == active[1][0] and (
                    len(match[1]) >= len(active[1]) and not match[2].strip()):
                active = None
        elif match and (match[1][0] != "`" or "`" not in match[2]):
            active = (depth, match[1], number)
        elif len(INDENT.match(line)[0].expandtabs(4)) < 4:
            prose.append((number, line))
    if active:
        problems.append(active[2])
    return prose, problems


def link_destinations(line):
    for match in INLINE_LINK.finditer(line):
        start = match.end()
        if line[start:start + 1] == "<":
            end = line.find(">", start + 1)
            if end >= 0:
                yield line[start + 1:end]
            continue
        depth, escaped = 0, False
        for end in range(start, len(line)):
            char = line[end]
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == "(":
                depth += 1
            elif char == ")" and depth:
                depth -= 1
            elif not depth and (char == ")" or char.isspace()):
                yield line[start:end]
                break


def slug(text):
    text = re.sub(r"<[^>]+>|[`*_~]", "", html.unescape(text)).strip().lower()
    return re.sub(r"\s", "-", re.sub(r"[^\w\s-]", "", text))


def anchors(markdown):
    used = {}
    previous = None
    for _, line in fence_scan(markdown)[0]:
        heading = re.match(r"^ {0,3}#{1,6}\s+(.+?)\s*#*\s*$", line)
        if heading or (previous and re.fullmatch(r" {0,3}(?:=+|-+)", line)):
            base = slug(heading[1] if heading else previous)
            suffix = used.get(base, 0)
            key = base if not suffix else f"{base}-{suffix}"
            while suffix and key in used:
                suffix += 1
                key = f"{base}-{suffix}"
            used[base] = suffix + 1
            used[key] = used.get(key, 1)
        previous = line.strip()
    ids = re.findall(r"""\b(?:id|name)=["']([^"']+)["']""", markdown, re.I)
    return set(used) | set(ids)


def link_valid(destination, directory, current, available):
    destination = re.sub(r"\\([() \[\]<>])", r"\1", html.unescape(destination))
    target = urlsplit(destination)
    if target.scheme and not (target.scheme == "file" and target.netloc in ("", "localhost")):
        return True
    if target.netloc and target.scheme != "file":
        return True
    if not target.path:
        return not target.fragment or unquote(target.fragment) in anchors(current)
    path = (directory / unquote(target.path)).resolve()
    if path in available:
        if target.fragment and path.suffix.lower() == ".md":
            return unquote(target.fragment) in anchors(available[path])
        return True
    if not path.exists():
        return False
    if target.fragment and path.suffix.lower() == ".md":
        return unquote(target.fragment) in anchors(path.read_text(encoding="utf-8"))
    return True


def markup_problems(value, directory, available=None, fragment_context=None):
    available = available or {}
    prose, unclosed = fence_scan(value)
    for number in unclosed:
        yield issue("MARKDOWN_FENCE_UNCLOSED", "Markdown fence has no matching closer", line=number)
    definitions = {}
    candidates = []
    for number, line in prose:
        if definition := REFERENCE_DEF.match(line):
            definitions[" ".join(definition[1].casefold().split())] = definition[2].strip("<>")
            candidates.append((number, definition[2].strip("<>")))
            continue
        line = INLINE_CODE.sub("", line)
        candidates.extend((number, item) for item in link_destinations(line))
        for item in REFERENCE_USE.finditer(line):
            reference = " ".join((item[2] or item[1]).casefold().split())
            candidates.append((number, ("definition", reference)))
    for number, destination in candidates:
        if isinstance(destination, tuple):
            reference = destination[1]
            if reference not in definitions:
                yield issue("MARKDOWN_REFERENCE_MISSING", "Markdown reference definition is missing",
                            line=number, destination=reference)
            continue
        try:
            valid = link_valid(destination, directory, fragment_context or value, available)
        except (OSError, ValueError):
            valid = False
        if not valid:
            yield issue("MARKDOWN_REFERENCE_MISSING", "Local Markdown reference does not resolve",
                        line=number, destination=destination)
