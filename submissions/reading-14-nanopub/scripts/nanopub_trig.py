"""Serialize nanopublications in a strict, deterministic TriG subset."""
import hashlib
import json
import re

from nanopub_contract import issue
from nanopub_validation import stable

PREFIXES = {
    "np": "http://www.nanopub.org/nschema#",
    "dct": "http://purl.org/dc/terms/",
    "prov": "http://www.w3.org/ns/prov#",
    "rdfs": "http://www.w3.org/2000/01/rdf-schema#",
    "r14": "urn:r14:nanopub:v1:",
    "rel": "urn:r14:nanopub:v1:relation:",
}
GRAPH_SUFFIXES = ("Head", "assertion", "provenance", "pubinfo")
IRI = r"<[A-Za-z][A-Za-z0-9+.-]*:[^<>\x00-\x20\"{}|^\x60\\]+>"
CURIE = r"[A-Za-z][A-Za-z0-9]*:[A-Za-z_][A-Za-z0-9_]*"
STRING = r'"(?:[^"\\\x00-\x1f]|\\(?:["\\bfnrt]|u[0-9a-fA-F]{4}|U[0-9a-fA-F]{8}))*"'
TRIPLE = re.compile(rf"  ({IRI}|{CURIE}) ({IRI}|{CURIE}) ({IRI}|{CURIE}|{STRING}|[0-9]+) \.")
SAFE_TERM = re.compile(CURIE)


def digest(value):
    return hashlib.sha256(stable(value).encode("utf-8")).hexdigest()


def add_ids(claims):
    return [{**row, "nanopub_id": f"urn:r14:nanopub:sha256:{digest(row)}"} for row in claims]


def literal(value):
    return json.dumps(str(value), ensure_ascii=False)


def iri(value):
    return f"<{value}>"


def structured(rows, subject, prefix, content):
    for key in ("conditions", "qualifiers", "custom_relation"):
        if content.get(key):
            rows.append((subject, f"r14:{prefix}{key}", literal(stable(content[key]))))


def graphs_for(row, conflicts):
    key = row["nanopub_id"]
    np = iri(key)
    names = {suffix: iri(f"{key}#{suffix}") for suffix in GRAPH_SUFFIXES}
    claim, sub = iri(f"{key}#claim"), iri(f"{key}#subject")
    relation = row.get("custom_relation", {}).get("name") if row["relation"] == "custom_relation" else row["relation"]
    assertion = [(sub, f"rel:{relation}", literal(row["object"])),
                 (sub, "rdfs:label", literal(row["subject"])),
                 (claim, "r14:subject", sub), (claim, "r14:relation", f"rel:{relation}"),
                 (claim, "r14:object", literal(row["object"])),
                 (claim, "r14:statement", literal(row["statement"]))]
    structured(assertion, claim, "", row)
    provenance = [(names["assertion"], "prov:wasDerivedFrom", iri(f"{key}#evidence{i}"))
                  for i in range(1, len(row["evidence"]) + 1)]
    sources = {}
    for i, source in enumerate(row["provenance"], 1):
        resource = iri(f"{key}#source{i}")
        sources[source["source_id"]] = resource
        provenance.extend([(resource, "r14:source_id", literal(source["source_id"])),
                           (resource, "r14:sha256", literal(source["sha256"])),
                           (resource, "r14:bytes", str(source["bytes"]))])
        metadata = source["metadata"]
        for field, predicate in (("title", "dct:title"), ("doi", "r14:doi"), ("version", "dct:hasVersion"),
                                 ("publication_identity", "r14:publication_identity"), ("year", "r14:year")):
            if metadata[field] is not None:
                value = str(metadata[field]) if field == "year" else literal(metadata[field])
                provenance.append((resource, predicate, value))
        if metadata["doi"]:
            provenance.append((resource, "dct:identifier", literal(f"https://doi.org/{metadata['doi']}")))
        for author in metadata["authors"] or []:
            provenance.append((resource, "dct:creator", literal(author)))
        provenance.append((resource, "r14:metadata_basis", literal(stable(source["metadata_basis"]))))
    for number, evidence in enumerate(row["evidence"], 1):
        resource = iri(f"{key}#evidence{number}")
        provenance.append((resource, "prov:wasDerivedFrom", sources[evidence["source_id"]]))
        for key_name in ("evidence_quote", "evidence_type", "attribution", "locator", "section_id",
                         "citation", "citation_locator", "inference_basis", "context_basis", "visual_review"):
            if isinstance(evidence.get(key_name), str):
                provenance.append((resource, f"r14:{key_name}", literal(evidence[key_name])))
        for key_name in ("page", "paragraph_index", "sentence_index", "char_start", "char_end"):
            if evidence[key_name] is not None:
                provenance.append((resource, f"r14:{key_name}", str(evidence[key_name])))
        if evidence["bbox"] is not None:
            provenance.append((resource, "r14:bbox", literal(stable(evidence["bbox"]))))
    pubinfo = [(np, "r14:created_with", literal(row["pubinfo"]["created_with"])),
               (np, "dct:identifier", literal(row["id"])),
               (np, "r14:confidence", literal(row["confidence"])),
               (np, "r14:confidence_basis", literal(row["confidence_basis"]))]
    for conflict in conflicts:
        pair = conflict["assertion_ids"]
        if row["id"] in pair:
            other = pair[1] if pair[0] == row["id"] else pair[0]
            pubinfo.extend([(np, "r14:conflicts_with", iri(conflict["nanopub_ids"][other])),
                            (np, "r14:conflict_record", literal(stable(conflict)))])
    head = [(np, "np:hasAssertion", names["assertion"]), (np, "np:hasProvenance", names["provenance"]),
            (np, "np:hasPublicationInfo", names["pubinfo"]),
            (np, iri("http://www.w3.org/1999/02/22-rdf-syntax-ns#type"), "np:Nanopublication")]
    return zip(names.values(), (head, assertion, provenance, pubinfo))


def serialize(claims, conflicts):
    lines = [f"@prefix {key}: <{url}> ." for key, url in PREFIXES.items()]
    by_id = {row["id"]: row["nanopub_id"] for row in claims}
    conflicts = [{**item, "nanopub_ids": {key: by_id[key] for key in item["assertion_ids"]}}
                 for item in conflicts]
    for row in claims:
        for name, triples in graphs_for(row, conflicts):
            lines.extend(("", f"{name} {{"))
            lines.extend(f"  {s} {p} {o} ." for s, p, o in triples)
            lines.append("}")
    return "\n".join(lines) + "\n"


def check_trig(value, claims):
    """Check the emitted subset even without an installed RDF package."""
    prefixes, seen, active = {}, set(), None
    for number, line in enumerate(value.split("\n"), 1):
        if not line:
            continue
        if re.fullmatch(rf"@prefix [A-Za-z][A-Za-z0-9]*: {IRI} \.", line) and not active and not seen:
            _, prefix, uri, _ = line.split()
            if prefix[:-1] in prefixes:
                return [issue("TRIG_PREFIX_INVALID", "Duplicate prefix", line=number)]
            prefixes[prefix[:-1]] = uri[1:-1]
        elif re.fullmatch(rf"{IRI} \{{", line) and not active:
            active = line[:-2]
            if active in seen:
                return [issue("TRIG_GRAPH_INVALID", "Duplicate named graph", line=number)]
            seen.add(active)
        elif line == "}" and active:
            active = None
        elif active and (triple := TRIPLE.fullmatch(line)):
            if any(SAFE_TERM.fullmatch(term) and term.split(":", 1)[0] not in prefixes for term in triple.groups()):
                return [issue("TRIG_PREFIX_INVALID", "Undeclared prefix in triple", line=number)]
        else:
            return [issue("TRIG_SYNTAX_INVALID", "Invalid prefix, graph boundary or triple", line=number)]
    expected = {iri(f"{row['nanopub_id']}#{suffix}") for row in claims for suffix in GRAPH_SUFFIXES}
    if active or prefixes != PREFIXES or seen != expected:
        return [issue("TRIG_GRAPH_INVALID", "Expected the fixed prefixes and four closed named graphs per ID")]
    return []
