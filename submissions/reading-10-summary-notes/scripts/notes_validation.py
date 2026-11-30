"""Structural checks for source anchors, scope coverage, cards, and terminology."""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from urllib.parse import unquote, urlsplit

from note_structure import anchor
from notes_contract import contract_problems, issue

LEVELS = {"observed_fact", "inference", "unverified_or_missing"}
LIMITATIONS = {
    "author_acknowledged": ("observed_fact",),
    "reader_observed": ("observed_fact", "inference"),
    "unverified_hypothesis": ("unverified_or_missing",),
}
POINT_KINDS = {"concept", "variable", "method", "finding", "condition"}
SUMMARY_EVIDENCE_KINDS = {"paragraph", "table", "figure", "equation"}
SECTION_FIELDS = {
    "section_title": "title", "section_number": "number", "section_level": "level",
    "parent_section_id": "parent_id",
}
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
QUOTE = re.compile(r"^ {0,3}>[ \t]?")
INLINE_CODE = re.compile(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)", re.S)
DESTINATION = r"(<[^<>\n]+>|(?:\\[^\n]|[^()\s\\]|\((?:\\.|[^()\n])*\))+)"
INLINE_LINK = re.compile(r"(?<!\\)\[(?:\\.|[^\[\]]|\[[^\[\]]*\])*\]\(\s*" + DESTINATION
                         + r"""(?:\s+(?:"[^"]*"|'[^']*'|\([^()]*\)))?\s*\)""")
LINK_DEFINITION = re.compile(r"^ {0,3}\[[^\[\]\n]+\]:[ \t]*" + DESTINATION, re.M)
HTML_LINK = re.compile(r"""<(?:img|a)\s+[^>]*?\b(?:src|href)\s*=\s*["']([^"'<>]+)["']""", re.I)


def normalized(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def is_text(value):
    return isinstance(value, str) and bool(value.strip())


def anchor_key(value):
    return value.get("source_id"), value.get("section_id"), value.get("paragraph_index")


def section_key(value):
    return value.get("source_id"), value.get("section_id")


def key_label(key):
    return f"{key[0]}:{key[1]}"


def unsafe_glyphs(text):
    return (chr(0xfffd) in text or any(unicodedata.category(c) in {"Co", "Cs"} or
            (unicodedata.category(c) == "Cc" and not c.isspace()) for c in text) or
            re.search(r"\(cid\s*:\s*\d+\)", text, re.I) is not None)


def markdown_prose(text):
    """Return lines outside fenced blocks and whether a closing marker is missing."""
    prose = []
    fence = None
    for original in text.splitlines():
        depth, line = 0, original
        while quote := QUOTE.match(line):
            depth += 1
            line = line[quote.end():]
        match = FENCE.match(line)
        if fence is None:
            if match and (match[1][0] == "~" or "`" not in match[2]):
                fence = (depth, match[1])
                prose.append("")
            else:
                prose.append(line)
        elif match and depth == fence[0]:
            token, suffix = match.groups()
            if token[0] == fence[1][0] and len(token) >= len(fence[1]) and not suffix.strip():
                fence = None
    return "\n".join(prose), fence is not None


def check_markdown_links(review, prose, path, directory, generated):
    prose = INLINE_CODE.sub("", prose)
    seen = set()
    for pattern in (INLINE_LINK, LINK_DEFINITION, HTML_LINK):
        for match in pattern.finditer(prose):
            target = re.sub(r"\\([^\w\s])", r"\1", match[1].removeprefix("<").removesuffix(">"))
            if target in seen:
                continue
            seen.add(target)
            try:
                url = urlsplit(target)
                if url.scheme in {"http", "https", "mailto"} or not url.scheme and url.netloc:
                    continue
                if url.scheme not in {"", "file"} or url.netloc not in {"", "localhost"}:
                    raise ValueError("unsupported local link URI")
                if not url.path:
                    continue
                resolved = (directory / Path(unquote(url.path))).resolve()
                if resolved not in generated and not resolved.exists():
                    review.error("MARKDOWN_LINK_MISSING", path, f"Local link target is missing: {target}")
            except (OSError, RuntimeError, ValueError):
                review.error("MARKDOWN_LINK_INVALID", path, f"Invalid local link target: {target}")


def covered_texts(value, path="$"):
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for key, child in value.items():
            yield f"{path}.<key>", key
            yield from covered_texts(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from covered_texts(child, f"{path}[{index}]")


class Review:
    def __init__(self, skeleton):
        self.skeleton = skeleton
        self.sources = {item["source_id"]: item for item in skeleton["sources"]}
        self.sections = {section_key(item): item for item in skeleton["sections"]}
        self.scope = skeleton["scope"]
        self.expected = self.scope["sections"]
        self.nodes = {anchor_key(item): item for item in skeleton["sections"] + skeleton["paragraphs"]}
        self.substantive_sections = {section_key(item) for item in skeleton["paragraphs"]
                                     if item["kind"] in SUMMARY_EVIDENCE_KINDS}
        self.errors = []
        self.gaps = []
        self.warnings = []
        self.anchor_count = 0

    def error(self, code, path, detail):
        self.errors.append(issue(code, detail, path=path))

    def gap(self, code, path, detail):
        self.gaps.append(issue(code, detail, path=path))

    def shape(self, value, cls, path, required=True):
        if isinstance(value, cls):
            return True
        if value is None and required:
            self.gap("MISSING_FIELD", path, f"Expected {cls.__name__}")
        elif value is not None:
            self.error("FIELD_TYPE", path, f"Expected {cls.__name__}")
        return False

    def strings(self, obj, fields, path):
        for field in fields:
            if not is_text(obj.get(field)):
                self.gap("MISSING_TEXT", f"{path}.{field}", "Expected source-backed text or an explicit reporting gap")

    def array(self, obj, field, path, minimum=0):
        value = obj.get(field)
        path = f"{path}.{field}"
        if not self.shape(value, list, path):
            return []
        if len(value) < minimum:
            self.gap("TOO_FEW_ITEMS", path, f"Expected at least {minimum} entries")
        return value

    def check_anchor(self, value, path):
        self.anchor_count += 1
        if (not isinstance(value, dict) or not is_text(value.get("source_id")) or
                not is_text(value.get("section_id")) or type(value.get("paragraph_index")) is not int):
            self.error("ANCHOR_SHAPE", path, "Expected source_id, section_id and integer paragraph_index")
            return None
        source = self.sources.get(value["source_id"])
        node = self.nodes.get(anchor_key(value))
        if node is None:
            self.error("ANCHOR_NOT_FOUND", path, f"No source node for {anchor_key(value)!r}")
        page = value.get("page")
        if page is not None:
            page_count = source.get("page_count", 0) if source else 0
            if type(page) is not int or not 1 <= page <= page_count:
                self.error("ANCHOR_PAGE_OUT_OF_RANGE", path, f"Physical page must be in 1..{page_count}")
            elif node and node.get("page") != page:
                self.error("ANCHOR_PAGE_MISMATCH", path, f"Node occurs on physical page {node.get('page')}")
        if node:
            for key in ("locator", "bbox", "native_id", "kind", "label"):
                if key in value and value[key] != node.get(key):
                    self.error("ANCHOR_LOCATOR_MISMATCH", f"{path}.{key}",
                               "Supplied locator differs from the indexed source node")
            quote = value.get("quote")
            if quote is not None:
                candidates = [node.get("text") or node.get("title") or "", " ".join(node.get("raw_lines", []))]
                if not is_text(quote) or not any(normalized(quote) in normalized(text) for text in candidates):
                    self.error("ANCHOR_QUOTE_MISMATCH", f"{path}.quote", "Quote is absent at the cited node")
        return node

    def complete_anchors(self, obj):
        """Enrich valid anchors without replacing any value the caller supplied."""
        if isinstance(obj, list):
            for child in obj:
                self.complete_anchors(child)
        elif isinstance(obj, dict):
            if {"source_id", "section_id", "paragraph_index"} <= obj.keys():
                identity = anchor_key(obj)
                if (all(isinstance(value, str) for value in identity[:2]) and
                        type(identity[2]) is int and identity in self.nodes):
                    for key, value in anchor(self.nodes[identity]).items():
                        if obj.get(key) is None and key == "page":
                            obj[key] = value
                        else:
                            obj.setdefault(key, value)
            for child in obj.values():
                self.complete_anchors(child)

    def walk_anchors(self, obj, path="$"):
        if isinstance(obj, list):
            for index, item in enumerate(obj):
                self.walk_anchors(item, f"{path}[{index}]")
        elif isinstance(obj, dict):
            if {"source_id", "section_id", "paragraph_index"} <= obj.keys():
                self.check_anchor(obj, path)
            for field, value in obj.items():
                child_path = f"{path}.{field}"
                if field == "anchors":
                    if not isinstance(value, list):
                        self.error("ANCHOR_LIST_TYPE", child_path, "Expected an anchor array")
                    else:
                        for index, candidate in enumerate(value):
                            if not isinstance(candidate, dict) or not {
                                "source_id", "section_id", "paragraph_index"
                            } <= candidate.keys():
                                self.check_anchor(candidate, f"{child_path}[{index}]")
                            elif isinstance(candidate, dict):
                                self.walk_anchors(candidate, f"{child_path}[{index}]")
                else:
                    self.walk_anchors(value, child_path)

    def need_anchor(self, obj, path, source_id=None):
        values = obj.get("anchors")
        if not isinstance(values, list) or not values:
            self.gap("EVIDENCE_MISSING", f"{path}.anchors", "Expected at least one exact source anchor")
        elif source_id is not None and not any(isinstance(value, dict) and value.get("source_id") == source_id
                                                for value in values):
            self.error("EVIDENCE_SOURCE_MISMATCH", f"{path}.anchors", "Card entry lacks an anchor in its own paper")

    def evidence(self, obj, path, expected=None):
        level = obj.get("evidence_level")
        if not isinstance(level, str) or level not in LEVELS:
            self.gap("EVIDENCE_LEVEL_MISSING", f"{path}.evidence_level", "Identify the claim's evidence level")
        elif expected and level not in expected:
            self.error("LIMITATION_EVIDENCE_MISMATCH", f"{path}.evidence_level", f"Expected {' or '.join(expected)}")
        elif level != "observed_fact":
            self.strings(obj, ("reasoning",), path)

    def complete_summary(self, item):
        key = section_key(item)
        if all(is_text(value) for value in key) and key in self.sections:
            for field, original in SECTION_FIELDS.items():
                item.setdefault(field, self.sections[key][original])

    def summaries(self, rows):
        expected = set(self.expected)
        order = {key: index for index, key in enumerate(self.sections)}
        last = -1
        seen = set()
        for index, item in enumerate(rows):
            path = f"section_summaries[{index}]"
            if not self.shape(item, dict, path):
                continue
            key = section_key(item)
            if not all(is_text(value) for value in key) or key not in order:
                self.error("SUMMARY_SECTION_UNKNOWN", path, f"Unknown original section {key!r}")
                continue
            for field, original in SECTION_FIELDS.items():
                if field not in item or item[field] != self.sections[key][original]:
                    self.error("SUMMARY_METADATA_MISMATCH", f"{path}.{field}",
                               "Section metadata differs from the source index")
            label = key_label(key)
            if label in seen:
                self.error("SUMMARY_SECTION_DUPLICATE", path, label)
            elif order[key] < last:
                self.error("SUMMARY_SECTION_ORDER", path, f"{label} is out of original order")
            seen.add(label)
            last = max(last, order[key])
            if self.scope["mode"] == "explicit_sections" and label not in expected:
                self.error("SUMMARY_OUTSIDE_SCOPE", path, label)
            self.strings(item, ("summary", "transition"), path)
            self.evidence(item, path)
            self.need_anchor(item, path)
            supporting = item.get("anchors")
            if isinstance(supporting, list) and supporting:
                allowed = {key[1]}
                for sec_key, section in self.sections.items():
                    if sec_key[0] == key[0] and section.get("parent_id") in allowed:
                        allowed.add(sec_key[1])
                matching = [ref for ref in supporting if isinstance(ref, dict) and ref.get("source_id") == key[0]
                            and isinstance(ref.get("section_id"), str) and ref["section_id"] in allowed]
                if not matching:
                    self.error("SUMMARY_EVIDENCE_MISMATCH", path, "Cite this section or one of its subsections")
                elif any((key[0], section_id) in self.substantive_sections for section_id in allowed):
                    if not any(type(ref.get("paragraph_index")) is int and self.nodes.get(
                            anchor_key(ref), {}).get("kind") in SUMMARY_EVIDENCE_KINDS for ref in matching):
                        self.error("SUMMARY_BODY_EVIDENCE_MISSING", f"{path}.anchors",
                                   "Cite actual text, a figure, a table or an equation in the section")
        for missing in self.expected:
            if missing not in seen:
                self.gap("SUMMARY_SECTION_MISSING", "section_summaries", missing)

    def covered_card_item(self, item, fields, path, source_id):
        if not self.shape(item, dict, path):
            return False
        self.strings(item, fields, path)
        self.need_anchor(item, path, source_id)
        return True

    def card(self, card, path):
        if not card:
            self.gap("PAPER_CARD_MISSING", path, "An in-scope publication needs a paper card")
            return
        source_id = card.get("source_id")
        if not is_text(source_id) or source_id not in self.sources:
            self.error("PAPER_CARD_SOURCE_UNKNOWN", f"{path}.source_id", "Use a source_id in the extracted materials")
            return
        question = card.get("research_question")
        self.covered_card_item(question, ("description", "input", "failure_phenomenon", "impact"),
                               f"{path}.research_question", source_id)
        self.covered_card_item(card.get("data_conditions"), ("data", "conditions", "sample_size", "period"),
                               f"{path}.data_conditions", source_id)
        for index, item in enumerate(self.array(card, "prior_methods", path)):
            self.covered_card_item(item, ("assumption", "mechanism_gap"),
                                   f"{path}.prior_methods[{index}]", source_id)
        methods = card.get("method_mechanisms")
        if self.shape(methods, dict, f"{path}.method_mechanisms"):
            method_path = f"{path}.method_mechanisms"
            for group in ("existing_components", "new_mechanisms"):
                for index, item in enumerate(self.array(methods, group, method_path)):
                    item_path = f"{method_path}.{group}[{index}]"
                    if self.covered_card_item(item, ("text",), item_path, source_id):
                        self.evidence(item, item_path)
            if not (methods.get("existing_components") or methods.get("new_mechanisms")):
                self.gap("METHOD_UNDOCUMENTED", method_path, "Describe the source setup or mark its reporting gap")
        for index, item in enumerate(self.array(card, "key_experiments", path, 1)):
            self.covered_card_item(item, ("question", "data_source", "baseline", "evaluation_unit", "metric",
                                          "budget", "result", "reason_selected"),
                                   f"{path}.key_experiments[{index}]", source_id)
        for index, item in enumerate(self.array(card, "conclusions", path, 1)):
            item_path = f"{path}.conclusions[{index}]"
            if self.covered_card_item(item, ("text",), item_path, source_id):
                self.evidence(item, item_path)
                premises = self.array(item, "preconditions", item_path, 1)
                if any(not is_text(value) for value in premises):
                    self.error("PRECONDITION_TYPE", f"{item_path}.preconditions", "Use nonempty strings")
        limits = card.get("limitations")
        if self.shape(limits, dict, f"{path}.limitations"):
            for group, evidence in LIMITATIONS.items():
                for index, item in enumerate(self.array(limits, group, f"{path}.limitations")):
                    item_path = f"{path}.limitations.{group}[{index}]"
                    if self.covered_card_item(item, ("text",), item_path, source_id):
                        self.evidence(item, item_path, evidence)
        for index, item in enumerate(self.array(card, "open_verification_questions", path)):
            self.covered_card_item(item, ("text",), f"{path}.open_verification_questions[{index}]", source_id)


def point_keys(item):
    aliases = item.get("aliases")
    return {normalized(value) for value in [item.get("term"), *(aliases if isinstance(aliases, list) else [])]
            if is_text(value)}


def point_groups(points):
    groups = []
    for index, item in enumerate(points):
        names = point_keys(item) if isinstance(item, dict) else set()
        if not names:
            continue
        context = normalized(item["context"]) if is_text(item.get("context")) else ""
        matching = [group for group in groups if group["context"] == context and
                    group["names"] & names]
        indices = {index}
        for match in matching:
            names |= match["names"]
            indices |= match["indices"]
            groups.remove(match)
        groups.append({"context": context, "names": names, "indices": indices})
    return sorted((sorted(group["indices"]) for group in groups if len(group["indices"]) > 1),
                  key=lambda group: group[0])


def point_signature(point):
    return tuple(normalized(point[field]) if is_text(point.get(field)) else ""
                 for field in ("definition", "kind", "evidence_level", "reasoning"))


def merge_points(points):
    removed = set()
    warnings = []
    for group in point_groups(points):
        items = [points[index] for index in group]
        if len({point_signature(item) for item in items}) != 1:
            continue
        if any(not isinstance(item.get("anchors"), list) or not isinstance(item.get("aliases"), list)
               or not is_text(item.get("term")) or any(not is_text(alias) for alias in item["aliases"])
               or set(item) - {"term", "aliases", "definition", "context", "kind", "evidence_level",
                               "reasoning", "anchors"} for item in items):
            continue
        first = items[0]
        names = {normalized(first["term"])}
        aliases = []
        evidence = []
        for item in items:
            for name in [item["term"], *item["aliases"]]:
                key = normalized(name)
                if key not in names:
                    names.add(key)
                    aliases.append(name)
            for item_anchor in item["anchors"]:
                if item_anchor not in evidence:
                    evidence.append(item_anchor)
        first.update(aliases=aliases, anchors=evidence)
        removed.update(group[1:])
        warnings.append(issue("KNOWLEDGE_POINTS_MERGED", first["term"], original_entries=len(group)))
    return [item for index, item in enumerate(points) if index not in removed], warnings


def inspect_prose(review, result, directory, generated=()):
    for path, value in covered_texts(result):
        if unsafe_glyphs(value):
            review.error("UNHEALTHY_CHARACTERS", path, "Replacement, private-use or malformed glyph")
        prose, unclosed = markdown_prose(value)
        if unclosed:
            review.error("UNBALANCED_MARKDOWN_FENCE", path, "Markdown code fence is unclosed")
        if not path.startswith("$.sources") and not path.endswith(".quote"):
            check_markdown_links(review, prose, path, directory, generated)


def inspect_markdown(review, text, path, directory, generated=()):
    prose, unclosed = markdown_prose(text)
    invalid_glyphs = unsafe_glyphs(text)
    if invalid_glyphs:
        review.error("UNHEALTHY_CHARACTERS", path, "Malformed glyph in Markdown")
    if unclosed:
        review.error("UNBALANCED_MARKDOWN_FENCE", path, "Markdown code fence is unclosed")
    if invalid_glyphs or unclosed:
        review.error("ARTIFACT_TEXT_HEALTH", path, "Markdown has malformed glyphs or fences")
    check_markdown_links(review, prose, path, directory, generated)


def validate_result(review, result):
    review.summaries(review.array(result, "section_summaries", "$"))
    cards = review.array(result, "additional_paper_cards", "$")
    main_card = result.get("paper_card")
    if review.shape(main_card, dict, "paper_card"):
        cards = [main_card, *cards]
    represented_sources = set()
    for index, card in enumerate(cards):
        path = "paper_card" if index == 0 else f"additional_paper_cards[{index-1}]"
        if not review.shape(card, dict, path):
            continue
        review.card(card, path)
        identifier = card.get("source_id")
        if is_text(identifier):
            if identifier in represented_sources:
                review.error("PAPER_CARD_DUPLICATE", path, identifier)
            represented_sources.add(identifier)
    expected_sources = list(dict.fromkeys(key.rsplit(":", 1)[0] for key in review.expected))
    for identifier in expected_sources:
        if identifier not in represented_sources:
            review.gap("PAPER_CARD_MISSING", "paper_card", identifier)
    if main_card and isinstance(main_card, dict) and expected_sources and main_card.get("source_id") != expected_sources[0]:
        review.error("PAPER_CARD_PRIMARY_MISMATCH", "paper_card", f"Primary card must describe {expected_sources[0]}")
    points = review.array(result, "knowledge_points", "$", 1)
    for index, point in enumerate(points):
        path = f"knowledge_points[{index}]"
        if not review.shape(point, dict, path):
            continue
        review.strings(point, ("term", "definition", "context"), path)
        aliases = review.array(point, "aliases", path)
        if any(not is_text(alias) for alias in aliases):
            review.error("KNOWLEDGE_ALIAS_TYPE", path, "Aliases require nonempty strings")
        else:
            names = [normalized(value) for value in [point.get("term"), *aliases] if is_text(value)]
            if len(names) != len(set(names)):
                review.error("KNOWLEDGE_ALIAS_DUPLICATE", path, "Canonical term and aliases repeat")
        kind = point.get("kind")
        if not is_text(kind) or kind not in POINT_KINDS:
            review.gap("KNOWLEDGE_KIND_MISSING", path, "Classify the knowledge point")
        review.evidence(point, path)
        review.need_anchor(point, path)
    for group in point_groups(points):
        signatures = {point_signature(points[index]) for index in group}
        code = "KNOWLEDGE_CONFLICT_CANDIDATE" if len(signatures) > 1 else "KNOWLEDGE_DUPLICATE"
        review.error(code, "knowledge_points", f"Overlapping canonical names or aliases in one context: {group}")
    review.walk_anchors(result)
    for problem in contract_problems(result, review.skeleton["output_contract"]):
        review.gaps.append(problem)
