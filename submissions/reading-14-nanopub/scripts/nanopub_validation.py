"""Deterministic checks for claims, near evidence, citations and conflicts."""
from collections import defaultdict
import json
import re

from nanopub_contract import issue, json_equal
from nanopub_source import sentence_spans

TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,79}\Z")
CUSTOM = re.compile(r"[a-z][a-z0-9_]{1,63}\Z")
COMPOUND = re.compile(
    r"\b(?:and|but|whereas|while|so|therefore|thus|hence)\s*,?\s+"
    r"(?:[\w%.-]+\s+){0,4}"
    r"(?:is|are|was|were|has|have|had|does|did|can|may|"
    r"increases?|decreases?|ris(?:es?|ing)|falls?|fell|rose|remains?|"
    r"show(?:s|ed)?|reduc(?:e|es|ed)|improv(?:e|es|ed)|predicts?|"
    r"outperforms?|correlates?|supports?|contradicts?|causes?|requires?|"
    r"enables?|limits?|contains?|changed?|doubled?|reached?|used?)\b"
    r"|[，,]\s*(?:而且|同时|因此|并且|然而|所以|而(?=\S{0,12}(?:为|是|高于|低于|升高|下降)))",
    re.I,
)
EVIDENCE_TYPES = {"direct_evidence", "indirect_inference"}
ATTRIBUTIONS = {"author_claim", "cited_prior_work"}
CONFIDENCE = {"high", "medium", "low"}
GLYPH_PATTERNS = {
    "REPLACEMENT_CHARACTER": (re.compile(r"\ufffd"), "Unicode replacement character U+FFFD"),
    "PRIVATE_USE_CHARACTER": (re.compile(r"[\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]"),
                              "Unicode private-use character"),
    "CID_PLACEHOLDER": (re.compile(r"\(\s*cid\s*:\s*\d+\s*\)", re.I), "Unresolved PDF CID placeholder"),
}
CHINESE_COMPOUND = re.compile(r"并且|同时|从而|以及|并(?=\s*(?:提高|降低|改善|缩短|延长|增加|减少|支持|导致|改变))")
NUMERIC_ONLY = re.compile(r"[+−-]?\d+(?:[.,，．]\d+)*(?:[eE][+−-]?\d+)?\s*[%％‰]?")


def text(value):
    return isinstance(value, str) and bool(value.strip())


def stable(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def norm(value):
    if isinstance(value, str):
        return " ".join(value.casefold().split())
    if isinstance(value, dict):
        return {key: norm(val) for key, val in value.items()}
    if isinstance(value, list):
        return [norm(val) for val in value]
    return value


def character_problems(node, path="$"):
    if isinstance(node, str):
        for code, (pattern, detail) in GLYPH_PATTERNS.items():
            if pattern.search(node):
                yield issue(code, detail, path=path)
    elif isinstance(node, dict):
        for key, value in node.items():
            key_issues = list(character_problems(key, f"{path}.<key>"))
            yield from key_issues
            yield from character_problems(value, f"{path}.<value>" if key_issues else f"{path}.{key}")
    elif isinstance(node, list):
        for i, item in enumerate(node):
            yield from character_problems(item, f"{path}[{i}]")


def semantic_review(claims):
    reminders = []
    for claim in claims:
        identifier = claim["id"]
        if CHINESE_COMPOUND.search(claim["statement"]):
            reminders.append(issue("REVIEW_CHINESE_COMPOUND", "复核连接词是否引入另一个可独立判断的主张",
                                   assertion_id=identifier, path="statement"))
        for position, evidence in enumerate(claim["evidence"]):
            if NUMERIC_ONLY.fullmatch(evidence["evidence_quote"].strip()):
                reminders.append(issue("REVIEW_NUMERIC_ONLY_QUOTE", "复核数值所指指标、对象、单位与条件，补足有锚点的上下文",
                                       assertion_id=identifier, path=f"evidence[{position}].evidence_quote"))
    return reminders


def orient(relation, left, right, relations):
    definition = relations.get(relation, {})
    inverse = definition.get("inverse")
    if canonical := definition.get("canonical"):
        relation, left, right = canonical, right, left
    elif inverse and inverse < relation and relations.get(inverse, {}).get("inverse") == relation and (
            not relations[inverse].get("canonical")):
        relation, left, right = inverse, right, left
    if definition.get("symmetric"):
        left, right = sorted((left, right))
    return relation, left, right


def signature(claim, relations):
    left, right = norm(claim["subject"]), norm(claim["object"])
    relation, left, right = orient(claim["relation"], left, right, relations)
    if relation == "custom_relation":
        relation = claim["custom_relation"]["name"]
    scope = stable(norm(claim["conditions"])), stable(norm(claim["qualifiers"]))
    return relation, left, right, scope


class ClaimReview:
    def __init__(self, index, vocab):
        self.issues = []
        self.relations = vocab["relations"]
        self.sources = {row["source_id"]: row for row in index["sources"]}
        self.anchors = {}
        self.ambiguous_anchors = set()
        for paragraph in index["paragraphs"]:
            for item in [paragraph, *paragraph["sentences"]]:
                key = item["source_id"], item["locator"]
                if key in self.ambiguous_anchors:
                    continue
                if key in self.anchors:
                    del self.anchors[key]
                    self.ambiguous_anchors.add(key)
                    self.error("DUPLICATE_ANCHOR_LOCATOR", "Source locator is ambiguous; prepare the source again",
                               "source_index.json", source_id=key[0], locator=key[1])
                else:
                    self.anchors[key] = (item, paragraph)

    def error(self, code, detail, path, **location):
        self.issues.append(issue(code, detail, path=path, **location))

    def evidence(self, raw, path):
        if not isinstance(raw, dict):
            self.error("EVIDENCE_INVALID", "Expected one evidence object", path)
            return None
        sid, locator = raw.get("source_id"), raw.get("locator")
        key = (sid, locator) if text(sid) and text(locator) else None
        if key in self.ambiguous_anchors:
            self.error("ANCHOR_AMBIGUOUS", "Source locator has more than one target", path)
            return None
        pair = self.anchors.get(key)
        if not pair:
            self.error("ANCHOR_NOT_FOUND", "Locator does not resolve within the designated source", path)
            return None
        anchor, parent = pair
        source = self.sources[sid]
        if "page" in raw and not json_equal(raw["page"], anchor["page"]):
            self.error("EVIDENCE_PAGE_MISMATCH", "Page differs from the physical page of the locator", path)
        if source["format"] == "pdf":
            pages = source["page_count"]
            declared = raw.get("page")
            if "page" not in raw or type(declared) is not int or not 1 <= declared <= pages:
                self.error("EVIDENCE_PAGE_RANGE", "Provide a physical PDF page in range", path)
        for key in ("section_id", "paragraph_index", "sentence_index", "bbox"):
            if key in raw and not json_equal(raw[key], anchor[key]):
                self.error("EVIDENCE_LOCATION_MISMATCH", f"{key} differs from the indexed anchor", path)
        quote = raw.get("evidence_quote")
        span = None
        if not text(quote) or quote != quote.strip() or quote not in anchor["text"]:
            self.error("QUOTE_NOT_VERBATIM", "Quote must match a contiguous substring of this indexed anchor", path)
        else:
            start = raw.get("char_start", anchor["text"].find(quote))
            if (type(start) is not int or start < 0 or not anchor["text"].startswith(quote, start) or
                    ("char_end" in raw and not json_equal(raw["char_end"], start + len(quote)))):
                self.error("QUOTE_OFFSET_MISMATCH", "Quote offsets disagree with the anchored text", path)
            elif anchor["text"].count(quote) > 1 and "char_start" not in raw:
                self.error("QUOTE_AMBIGUOUS", "Repeated quote requires explicit char_start", path)
            else:
                span = start, start + len(quote)
            n_sentences = sum(1 for _ in sentence_spans(quote))
            if len(quote) > 720 or n_sentences > 2 or (n_sentences > 1 and not text(raw.get("context_basis"))):
                self.error("EVIDENCE_NOT_MINIMAL", "Trim quote or justify its second sentence in context_basis", path)
        kind, attribution = raw.get("evidence_type"), raw.get("attribution")
        if not isinstance(kind, str) or kind not in EVIDENCE_TYPES:
            self.error("EVIDENCE_TYPE_INVALID", "Choose direct_evidence or indirect_inference", path)
        if not isinstance(attribution, str) or attribution not in ATTRIBUTIONS:
            self.error("ATTRIBUTION_INVALID", "Choose author_claim or cited_prior_work", path)
        if kind == "indirect_inference" and not text(raw.get("inference_basis")):
            self.error("INFERENCE_BASIS_MISSING", "State the inference connecting the quote to the claim", path)
        if attribution == "cited_prior_work":
            cite, cite_locator = raw.get("citation"), raw.get("citation_locator")
            where = self.anchors.get((sid, cite_locator)) if text(cite_locator) else None
            if not text(cite) or cite not in (where[0]["text"] if where else parent["text"]) or (
                    cite_locator is not None and not where):
                self.error("CITATION_NOT_ANCHORED", "Provide the exact citation marker or attribution wording", path)
        if not text(raw.get("visual_review")):
            if "ocr" in (parent.get("extraction_method") or "").lower():
                self.error("OCR_REVIEW_REQUIRED", "Describe how the OCR quote was checked against the page image", path)
            if parent["kind"] in {"table_row", "table_cell", "equation"}:
                self.error("VISUAL_REVIEW_REQUIRED", "Describe the row, header or formula checked on the original page",
                           path)
        if not span:
            return None
        return {**raw, **{key: anchor[key] for key in ("page", "locator", "section_id",
                "paragraph_index", "sentence_index", "bbox")}, "char_start": span[0], "char_end": span[1]}

    def claim(self, raw, path):
        original_errors = len(self.issues)
        if not isinstance(raw, dict):
            self.error("ASSERTION_INVALID", "Expected one assertion object", path)
            return None
        local_id, statement = raw.get("id"), raw.get("statement")
        if not text(local_id) or not TOKEN.fullmatch(local_id):
            self.error("ASSERTION_ID_INVALID", "Provide a safe, unique local ID", path)
        if not text(statement):
            self.error("STATEMENT_MISSING", "Supply one verifiable statement", path)
        elif (len(statement) > 420 or sum(1 for _ in sentence_spans(statement)) > 1
              or re.search(r"[;；]|\n\s*\n", statement) or COMPOUND.search(statement)):
            self.error("ASSERTION_NOT_ATOMIC", "Split independent propositions and retain their conditions", path,
                       assertion_id=local_id if text(local_id) else None)
        for key in ("subject", "object"):
            value = raw.get(key)
            if not text(value) or len(value) > 280:
                self.error("RELATION_SLOT_INVALID", f"Provide a concise, nonempty {key} in the declared direction", path)
        if text(raw.get("subject")) and text(raw.get("object")) and norm(raw["subject"]) == norm(raw["object"]):
            self.error("RELATION_SLOT_INVALID", "Subject and object resolve to the same label", path)
        relation = raw.get("relation")
        if relation == "custom_relation":
            custom = raw.get("custom_relation")
            if not (isinstance(custom, dict) and text(custom.get("name")) and CUSTOM.fullmatch(custom["name"])
                    and custom["name"] not in self.relations and custom["name"] != "custom_relation"
                    and all(text(custom.get(key)) for key in ("basis", "subject", "object"))):
                self.error("CUSTOM_RELATION_INVALID", "Register custom name, basis, subject role and object role", path)
        elif not isinstance(relation, str) or relation not in self.relations:
            self.error("RELATION_UNKNOWN", "Use the controlled vocabulary or register custom_relation", path)
        elif raw.get("custom_relation") is not None:
            self.error("CUSTOM_RELATION_INVALID", "Use custom_relation fields only with that relation", path)
        for key in ("conditions", "qualifiers"):
            if not isinstance(raw.get(key, {}), dict):
                self.error("SCOPE_INVALID", f"{key} must be an object", path)
        confidence = raw.get("confidence")
        if not (isinstance(confidence, str) and confidence in CONFIDENCE and text(raw.get("confidence_basis"))):
            self.error("CONFIDENCE_BASIS_MISSING", "Provide confidence and the reason for it", path)
        evidence = raw.get("evidence")
        if not isinstance(evidence, list) or not 1 <= len(evidence) <= 8:
            self.error("EVIDENCE_MISSING", "Use one to eight anchored evidence fragments", path)
            evidence = []
        bound = [self.evidence(item, f"{path}.evidence[{i}]") for i, item in enumerate(evidence)]
        if len(self.issues) != original_errors:
            return None
        provenance = []
        seen = set()
        for item in bound:
            sid = item["source_id"]
            if sid in seen:
                continue
            seen.add(sid)
            source = self.sources[sid]
            provenance.append({key: source[key] for key in ("source_id", "sha256", "bytes", "metadata", "metadata_basis")})
        pubinfo = {"created_with": "nanopublication-extractor/1", "source_ids": [p["source_id"] for p in provenance],
                   "source_sha256": {p["source_id"]: p["sha256"] for p in provenance}}
        for key, expected in (("provenance", provenance), ("pubinfo", pubinfo)):
            if key in raw and not json_equal(raw[key], expected):
                self.error("PROVENANCE_MISMATCH", f"{key} must equal source-bound data", path)
        return {**raw, "conditions": raw.get("conditions", {}), "qualifiers": raw.get("qualifiers", {}),
                "evidence": bound, "provenance": provenance, "pubinfo": pubinfo}

    def claims(self, rows, conflicts):
        if not isinstance(rows, list):
            self.error("ASSERTIONS_INVALID", "assertions must be an array", "assertions")
            rows = []
        by_id, equivalents, found = {}, defaultdict(list), set()
        custom_definitions = {}
        for i, row in enumerate(rows):
            path = f"assertions[{i}]"
            claim = self.claim(row, path)
            if claim is None:
                continue
            identifier = claim["id"]
            if identifier in by_id:
                self.error("ASSERTION_ID_DUPLICATE", f"ID {identifier} is already assigned", path)
                continue
            by_id[identifier] = claim
            key = signature(claim, self.relations)
            relation, left, right, scope = key
            if relation not in self.relations:
                custom = claim["custom_relation"]
                definition = tuple(custom[key] for key in ("subject", "object", "basis"))
                if custom_definitions.setdefault(relation, definition) != definition:
                    self.error("CUSTOM_RELATION_INCONSISTENT", f"Extension {relation} is defined differently", path)
            if equivalents[key]:
                self.error("ASSERTION_DUPLICATE", f"Merge equivalent claim with {equivalents[key][0]}", path)
            opposite = self.relations.get(relation, {}).get("opposite")
            if opposite:
                conflict_key = (*orient(opposite, left, right, self.relations), scope)
                found.update(tuple(sorted((other, identifier))) for other in equivalents[conflict_key])
            equivalents[key].append(identifier)
        if not isinstance(conflicts, list):
            self.error("CONFLICTS_INVALID", "conflicts must be an array", "conflicts")
            conflicts = []
        registered = set()
        for i, conflict in enumerate(conflicts):
            path = f"conflicts[{i}]"
            pair = conflict.get("assertion_ids") if isinstance(conflict, dict) else None
            if not (isinstance(pair, list) and len(pair) == 2 and all(text(key) and key in by_id for key in pair)
                    and len(set(pair)) == 2 and text(conflict.get("basis"))):
                self.error("CONFLICT_INVALID", "Name two existing assertions and explain the disagreement", path)
                continue
            key = tuple(sorted(pair))
            if key in registered:
                self.error("CONFLICT_DUPLICATE", "This conflict is already recorded", path)
            registered.add(key)
        for pair in sorted(found - registered):
            self.error("UNREGISTERED_CONFLICT", "Opposed relations under matching conditions and qualifiers need a conflict record",
                       "conflicts", assertion_ids=list(pair))
        return list(by_id.values()), conflicts
