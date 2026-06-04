"""Shared document graph helper utilities that are independent of the vector store."""

import re
from collections import Counter
from typing import Any

STOPWORDS = {
    "the", "and", "or", "of", "to", "be", "is", "are", "shall", "will", "by",
    "for", "only", "a", "an", "in", "on", "with", "from", "this", "that",
    "party", "parties", "agreement", "contract", "section", "clause",
}

LEGAL_ROLE_HINTS = {
    "formation": {"whereas", "entered", "effective", "between", "party", "parties"},
    "definition": {"means", "defined", "definition", "includes"},
    "commercial": {"payment", "rent", "fee", "invoice", "salary", "compensation", "tax"},
    "performance": {"perform", "service", "duties", "obligations", "responsibilities"},
    "restriction": {"not", "prohibit", "restrict", "consent", "approval", "approval", "approved"},
    "risk_allocation": {"liability", "damage", "indemnity", "breach", "default", "remedy"},
    "agreement_lifecycle": {"term", "termination", "expiration", "notice", "survive", "return"},
    "dispute_resolution": {"governing", "law", "jurisdiction", "venue", "dispute"},
    "execution": {"signature", "witness", "executed", "signatory"},
    "schedule": {"schedule", "annexure", "exhibit", "appendix"},
}


def tokenize_legal_text(text: str) -> list[str]:
    aliases = {
        "alteration": "modification",
        "alterations": "modification",
        "modified": "modification",
        "modifications": "modification",
        "approval": "consent",
        "approved": "consent",
        "authorize": "consent",
        "authorized": "consent",
        "premises": "property",
        "fixture": "fixtures",
        "vacate": "termination",
        "vacating": "termination",
        "move-out": "termination",
        "moveout": "termination",
        "leaving": "termination",
    }
    tokens: list[str] = []
    for token in re.findall(r"[a-z][a-z0-9_-]{2,}", text.lower()):
        token = aliases.get(token, token)
        if token not in STOPWORDS:
            tokens.append(token)
    return tokens


def infer_legal_role(text: str, metadata: dict[str, Any] | None = None) -> str:
    metadata = metadata or {}
    haystack = " ".join([
        text,
        " ".join(str(r) for r in metadata.get("roles", []) or []),
        " ".join(str(t) for t in metadata.get("topic_tags", []) or []),
    ]).lower()
    scores = {
        role: len(set(tokenize_legal_text(haystack)) & hints)
        for role, hints in LEGAL_ROLE_HINTS.items()
    }
    best_role, best_score = max(scores.items(), key=lambda item: item[1])
    return best_role if best_score > 0 else "general_obligation"


def infer_lifecycle_stage(legal_role: str, text: str) -> str:
    lower = text.lower()
    if legal_role == "formation":
        return "formation"
    if legal_role == "definition":
        return "definitions"
    if legal_role == "commercial":
        return "commercial"
    if legal_role == "agreement_lifecycle":
        if any(k in lower for k in ("termination", "expiration", "vacat", "return", "survive")):
            return "post_contract"
        return "term"
    if legal_role in {"dispute_resolution", "execution", "schedule"}:
        return legal_role
    return "operation"


def summarize_section(text: str, limit: int = 320) -> str:
    compact = re.sub(r"\s+", " ", text).strip()
    if len(compact) <= limit:
        return compact
    return compact[: limit - 3].rstrip() + "..."


def infer_topics(text: str, metadata: dict[str, Any] | None = None, limit: int = 8) -> list[str]:
    metadata = metadata or {}
    tokens = tokenize_legal_text(text)
    counts = Counter(tokens)
    metadata_topics = [
        str(t).lower().replace(" ", "_")
        for t in metadata.get("topic_tags", []) or []
        if str(t).strip()
    ]
    metadata_roles = [
        str(r).lower().replace(" ", "_")
        for r in metadata.get("roles", []) or []
        if str(r).strip()
    ]
    ranked = metadata_topics + metadata_roles + [token for token, _ in counts.most_common(limit)]
    seen: set[str] = set()
    topics: list[str] = []
    for topic in ranked:
        if topic not in seen:
            seen.add(topic)
            topics.append(topic)
        if len(topics) >= limit:
            break
    return topics


def section_number(title: str | None, fallback: int) -> str:
    if not title:
        return str(fallback + 1)
    match = re.match(r"^(\d+(?:\.\d+)*)\.", title.strip())
    return match.group(1) if match else str(fallback + 1)


def section_level(number: str) -> int:
    return number.count(".") + 1 if number else 1
