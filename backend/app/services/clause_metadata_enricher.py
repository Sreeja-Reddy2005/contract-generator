"""Infer clause metadata from structure — no hardcoded contract types."""

import re
from typing import Any

# Universal legal section roles (structure types, not specific contract names)
ROLE_KEYWORDS: dict[str, list[str]] = {
    "preamble": ["agreement", "parties", "witness", "recitals", "whereas"],
    "definitions": ["definition", "defined terms", "interpretation"],
    "term_duration": ["term", "duration", "effective date", "expiration"],
    "confidentiality": ["confidential", "non-disclosure", "proprietary", "nda"],
    "payment": ["payment", "fee", "compensation", "invoice", "pricing"],
    "schedule": ["schedule", "location", "working hours", "office hours", "office timing", "office timings", "lunch break"],
    "employment": ["employment", "employee", "employer", "duties", "position", "probationary"],
    "conduct": ["conduct", "policy", "procedure", "manual", "prohibit", "restriction", "instruction"],
    "representations": ["representation", "warranty", "covenant"],
    "liability": ["liability", "limitation", "damages"],
    "indemnification": ["indemnif", "hold harmless"],
    "termination": ["terminat", "cancel", "breach"],
    "governing_law": ["governing law", "jurisdiction", "venue", "dispute"],
    "miscellaneous": ["miscellaneous", "general", "severability", "entire agreement", "amendment", "notices"],
    "signatures": ["signature", "execution", "in witness", "signed"],
}

OPTIONAL_TITLE_HINTS = ("optional", "schedule", "exhibit", "appendix", "annex", "attachment")
JURISDICTION_FIELD_HINTS = ("state", "jurisdiction", "governing_law", "country", "venue")


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower().strip())


def infer_clause_roles(section_title: str | None, content: str) -> list[str]:
    haystack = _normalize(f"{section_title or ''} {content[:800]}")
    roles: list[str] = []
    for role, keywords in ROLE_KEYWORDS.items():
        if any(kw in haystack for kw in keywords):
            roles.append(role)
    return roles or ["general"]


def infer_is_optional(section_title: str | None, metadata: dict[str, Any]) -> bool:
    if metadata.get("is_optional") is True:
        return True
    title = _normalize(section_title or "")
    return any(hint in title for hint in OPTIONAL_TITLE_HINTS)


def infer_jurisdiction_tags(section_title: str | None, content: str, doc_metadata: dict) -> list[str]:
    tags: set[str] = set(doc_metadata.get("default_jurisdictions", []))
    haystack = _normalize(f"{section_title or ''} {content[:500]}")
    # Extract "State of X" / "laws of X" patterns generically
    for match in re.finditer(r"(?:state of|laws of|jurisdiction of)\s+([a-z][a-z\s]{1,30})", haystack):
        tags.add(match.group(1).strip().title())
    return sorted(tags)


def build_applies_when_hints(roles: list[str], placeholders: list[str]) -> dict[str, Any]:
    """Dynamic inclusion hints derived from clause shape (not contract-specific)."""
    hints: dict[str, Any] = {"roles": roles}
    if "payment" in roles:
        hints["suggest_include_field"] = "include_payment_terms"
    if "confidentiality" in roles:
        hints["suggest_include_field"] = "include_confidentiality"
    if "indemnification" in roles:
        hints["suggest_include_field"] = "include_indemnification"
    return hints


from app.services.contract_catalog import list_requirement_topics


def infer_topic_tags(section_title: str | None, content: str) -> list[str]:
    """Map clause text to requirement topic tags for NL retrieval."""
    haystack = f"{section_title or ''} {content[:800]}".lower()
    tags: list[str] = []
    for topic in list_requirement_topics():
        tid = topic.get("id", "")
        for kw in topic.get("keywords", []):
            if kw.lower() in haystack:
                tags.append(tid)
                break
    return sorted(set(tags))


def enrich_clause(clause: dict[str, Any], doc_metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    doc_metadata = doc_metadata or {}
    section_title = clause.get("section_title")
    content = clause.get("content", "")
    placeholders = clause.get("placeholders", [])

    meta = dict(clause.get("metadata", {}))
    roles = infer_clause_roles(section_title, content)
    meta["roles"] = roles
    meta["is_optional"] = infer_is_optional(section_title, meta)
    meta["jurisdiction_tags"] = infer_jurisdiction_tags(section_title, content, doc_metadata)
    meta["applies_when"] = {**meta.get("applies_when", {}), **build_applies_when_hints(roles, placeholders)}
    meta["clause_type"] = roles[0] if roles else "general"
    meta["placeholder_count"] = len(placeholders)
    meta["topic_tags"] = infer_topic_tags(section_title, content)

    clause["metadata"] = meta
    return clause


def build_document_structure(clauses: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Reference agreement structure from ingested clause order."""
    return [
        {
            "order_index": c.get("order_index", i),
            "section_title": c.get("section_title"),
            "roles": c.get("metadata", {}).get("roles", []),
            "is_optional": c.get("metadata", {}).get("is_optional", False),
        }
        for i, c in enumerate(sorted(clauses, key=lambda x: x.get("order_index", 0)))
    ]
