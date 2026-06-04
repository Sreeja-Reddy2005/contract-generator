"""Semantic document graph helpers for legal orchestration."""

from __future__ import annotations

import re
import json
from collections import Counter
from pathlib import Path
from typing import Any
from uuid import uuid5, NAMESPACE_URL

from app.models.schemas import ClauseRecord
from app.core.config import get_settings
from app.services.document_parser import extract_text_from_file
from app.services.document_graph_utils import (
    infer_legal_role,
    infer_lifecycle_stage,
    infer_topics,
    section_level,
    section_number,
    summarize_section,
)
from app.services.embedding_provider import get_embedding_service
from app.services.metadata_store import get_metadata_store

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
    "restriction": {"not", "prohibit", "restrict", "consent", "approval", "confidential"},
    "risk_allocation": {"liability", "damage", "indemnity", "breach", "default", "remedy"},
    "agreement_lifecycle": {"term", "termination", "expiration", "notice", "survive", "return"},
    "dispute_resolution": {"governing", "law", "jurisdiction", "venue", "dispute"},
    "execution": {"signature", "witness", "executed", "signatory"},
    "schedule": {"schedule", "annexure", "exhibit", "appendix"},
}

POLICY_TOPIC_KEYWORDS = {
    "utilities": {"utility", "utilities", "electricity", "water", "gas", "meter", "energy"},
    "payment": {"rent", "payment", "fee", "deposit", "charge", "invoice", "tax", "increase", "billing"},
    "pets": {"pet", "pets", "animal", "animals", "service"},
    "termination": {"termination", "terminate", "notice", "vacating", "vacate", "move-out", "moveout", "surrender", "eviction"},
    "maintenance": {"maintenance", "repair", "repairs", "appliance", "plumbing", "electrical", "clean", "habitability"},
    "alterations": {"alteration", "alterations", "modification", "modifications", "painting", "drilling", "fixture", "fixtures", "installation"},
    "occupancy": {"occupancy", "occupant", "occupants", "guest", "guests", "sublease", "assignment", "residential"},
    "conduct": {"noise", "conduct", "disturb", "harassment", "violent", "gambling", "party", "community"},
    "security": {"security", "access", "keys", "lock", "inspection", "entry", "emergency"},
    "confidentiality": {"confidential", "privacy", "data", "non-disclosure", "secret"},
    "compliance": {"law", "legal", "compliance", "regulation", "municipal", "federal", "state"},
    "liability": {"liability", "damage", "damages", "negligence", "indemnity", "responsibility"},
}

ALLOWED_SECTION_TOPICS = {
    "utilities": {"utilities", "payment", "tenant_obligations", "general_terms"},
    "payment": {"payment", "utilities", "security_deposit", "general_terms"},
    "pets": {"pets", "property_rules", "general_terms"},
    "termination": {"termination", "security_deposit", "term", "employment", "property_rules", "general_terms"},
    "maintenance": {"maintenance", "property_rules", "general_terms"},
    "alterations": {"alterations", "property_rules", "maintenance", "general_terms"},
    "occupancy": {"occupancy", "property_rules", "term", "general_terms"},
    "conduct": {"conduct", "property_rules", "general_terms"},
    "security": {"security", "security_deposit", "property_rules", "general_terms"},
    "confidentiality": {"confidentiality", "privacy", "employment", "general_terms"},
    "privacy": {"privacy", "confidentiality", "employment", "general_terms"},
    "data_protection": {"privacy", "confidentiality", "employment", "general_terms"},
    "compliance": {"compliance", "governing_law", "general_terms"},
    "employment": {"employment", "general_terms"},
    "vendor_management": {"vendor_management", "performance", "general_terms"},
    "liability": {"liability", "property_rules", "maintenance", "general_terms"},
    "general": {"general_terms"},
}

SECTION_PRIORITY = {
    "utilities": ["utilities", "payment", "tenant_obligations", "general_terms"],
    "payment": ["payment", "utilities", "security_deposit", "general_terms"],
    "pets": ["pets", "property_rules", "general_terms"],
    "termination": ["termination", "term", "employment", "property_rules", "security_deposit", "general_terms"],
    "maintenance": ["maintenance", "property_rules", "general_terms"],
    "alterations": ["alterations", "property_rules", "maintenance", "general_terms"],
    "occupancy": ["occupancy", "property_rules", "term", "general_terms"],
    "conduct": ["conduct", "property_rules", "general_terms"],
    "security": ["security", "security_deposit", "property_rules", "general_terms"],
    "confidentiality": ["confidentiality", "privacy", "employment", "general_terms"],
    "privacy": ["privacy", "confidentiality", "employment", "general_terms"],
    "data_protection": ["privacy", "confidentiality", "employment", "general_terms"],
    "compliance": ["compliance", "governing_law", "general_terms"],
    "employment": ["employment", "general_terms"],
    "vendor_management": ["vendor_management", "performance", "general_terms"],
    "liability": ["liability", "property_rules", "maintenance", "general_terms"],
    "general": ["general_terms"],
}

SECTION_TOPIC_ALIASES = {
    "term": {"term", "tenancy", "lease", "commence", "duration"},
    "payment": {"rent", "payment", "fee", "billing", "charge", "tax"},
    "utilities": {"utility", "utilities", "electricity", "water", "gas"},
    "security_deposit": {"security", "deposit", "refund"},
    "pets": {"pet", "pets", "animal"},
    "maintenance": {"maintenance", "repair", "appliance", "clean", "habitability"},
    "alterations": {"alteration", "modification", "painting", "drilling", "fixture", "installation"},
    "occupancy": {"occupancy", "occupant", "guest", "sublease", "assignment", "residential"},
    "conduct": {"noise", "conduct", "community", "disturbance"},
    "property_rules": {"property", "premises", "furniture", "fixtures", "damage", "condition", "structural"},
    "termination": {"termination", "terminate", "notice", "vacating", "move-out", "surrender", "eviction"},
    "governing_law": {"governing", "law", "jurisdiction", "legal"},
    "confidentiality": {"confidential", "privacy", "data"},
    "liability": {"liability", "damage", "damages", "negligence", "responsibility"},
    "general_terms": {"standard", "terms", "conditions", "obligations", "rules"},
    "privacy": {"privacy", "data", "protection"},
    "employment": {"employment", "employee", "employer", "duties", "salary"},
    "vendor_management": {"vendor", "supplier", "services", "procurement"},
    "performance": {"perform", "performance", "service", "duties"},
}

CLAUSE_EFFECT_KEYWORDS = {
    "permission": {"may", "permitted", "allowed", "authorized", "approval", "approved"},
    "prohibition": {"prohibited", "not", "forbidden", "unauthorized", "shall not", "may not"},
    "obligation": {"shall", "must", "required", "responsible", "obligation", "pay", "provide"},
    "restriction": {"only", "unless", "subject", "limited", "restrict", "consent"},
    "exception": {"except", "unless", "excluding", "provided that"},
    "penalty": {"penalty", "fee", "fine", "interest", "charge"},
    "remedy": {"remedy", "eviction", "terminate", "deduct", "recover", "relief"},
}

LEGAL_ORDER = {
    "definitions": 10,
    "permissions": 20,
    "obligations": 30,
    "restrictions": 40,
    "compliance_requirements": 50,
    "reporting_duties": 60,
    "violations": 70,
    "penalties": 80,
    "remedies": 90,
    "dispute_resolution": 100,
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
        "equipment": "property",
        "devices": "property",
        "assets": "property",
        "return": "returned",
        "returns": "returned",
        "ending": "termination",
        "ended": "termination",
        "ends": "termination",
        "fixture": "fixtures",
        "vacate": "termination",
        "vacating": "termination",
        "move-out": "termination",
        "moveout": "termination",
        "leaving": "termination",
        "password": "passwords",
        "credential": "passwords",
        "credentials": "passwords",
        "access": "secure",
        "unauthorized": "secure",
        "protected": "secure",
        "protect": "secure",
        "protection": "secure",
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


def infer_policy_topic(text: str, metadata: dict[str, Any] | None = None) -> str:
    metadata = metadata or {}
    haystack = " ".join([
        text,
        " ".join(str(t) for t in metadata.get("topic_tags", []) or []),
        str(metadata.get("clause_type") or ""),
    ])
    if re.search(r"\bpet(?:s|[-\s]?related)?\b|\banimal(?:s)?\b", haystack, re.I):
        return "pets"
    tokens = set(tokenize_legal_text(haystack))
    for topic in (
        "pets",
        "utilities",
        "alterations",
        "occupancy",
        "maintenance",
        "termination",
        "confidentiality",
        "security",
    ):
        if tokens & POLICY_TOPIC_KEYWORDS[topic]:
            return topic
    scores = {
        topic: len(tokens & keywords)
        for topic, keywords in POLICY_TOPIC_KEYWORDS.items()
    }
    best_topic, best_score = max(scores.items(), key=lambda item: item[1])
    return best_topic if best_score > 0 else "general"


def infer_clause_effect(text: str) -> str:
    lower = text.lower()
    scores = {}
    for effect, keywords in CLAUSE_EFFECT_KEYWORDS.items():
        scores[effect] = sum(1 for keyword in keywords if keyword in lower)
    best_effect, best_score = max(scores.items(), key=lambda item: item[1])
    return best_effect if best_score > 0 else "obligation"


def infer_legal_order_role(text: str, legal_role: str | None = None) -> str:
    lower = text.lower()
    effect = infer_clause_effect(text)
    if "definition" in lower or legal_role == "definition":
        return "definitions"
    if any(k in lower for k in ("report", "notify", "notice", "disclose")):
        return "reporting_duties"
    if any(k in lower for k in ("violation", "breach", "default")):
        return "violations"
    if effect == "permission":
        return "permissions"
    if effect == "prohibition" or effect == "restriction":
        return "restrictions"
    if effect == "penalty":
        return "penalties"
    if effect == "remedy":
        return "remedies"
    if legal_role == "dispute_resolution":
        return "dispute_resolution"
    if "comply" in lower or "compliance" in lower or "law" in lower:
        return "compliance_requirements"
    return "obligations"


def infer_section_topic(text: str, metadata: dict[str, Any] | None = None) -> str:
    metadata = metadata or {}
    haystack = " ".join([
        text,
        " ".join(str(t) for t in metadata.get("topic_tags", []) or []),
        " ".join(str(r) for r in metadata.get("roles", []) or []),
        str(metadata.get("clause_type") or ""),
    ])
    tokens = set(tokenize_legal_text(haystack))
    scores = {
        topic: len(tokens & keywords)
        for topic, keywords in SECTION_TOPIC_ALIASES.items()
    }
    best_topic, best_score = max(scores.items(), key=lambda item: item[1])
    return best_topic if best_score > 0 else "general_terms"


def allowed_policy_topics_for_section(section_topic: str) -> list[str]:
    allowed = [
        policy_topic
        for policy_topic, section_topics in ALLOWED_SECTION_TOPICS.items()
        if section_topic in section_topics
    ]
    return sorted(set(allowed or ["general"]))


def is_policy_topic_allowed(policy_topic: str, section_topic: str) -> bool:
    return section_topic in ALLOWED_SECTION_TOPICS.get(policy_topic, {"general_terms"})


def section_priority_rank(policy_topic: str, section_topic: str) -> int:
    priorities = SECTION_PRIORITY.get(policy_topic) or SECTION_PRIORITY["general"]
    try:
        return priorities.index(section_topic) + 1
    except ValueError:
        return 999


def section_number(title: str | None, fallback: int) -> str:
    if not title:
        return str(fallback + 1)
    match = re.match(r"^(\d+(?:\.\d+)*)\.", title.strip())
    return match.group(1) if match else str(fallback + 1)


def section_level(number: str) -> int:
    return number.count(".") + 1 if number else 1


def build_document_graph(clauses: list[ClauseRecord]) -> dict[str, Any]:
    """Return a semantic hierarchy graph for a selected document."""
    embedder = get_embedding_service()
    texts = [f"{clause.section_title or ''}\n{clause.content}" for clause in clauses]
    embeddings = embedder.embed_documents(texts) if texts else []
    nodes: list[dict[str, Any]] = []

    for index, clause in enumerate(clauses):
        text = texts[index]
        number = section_number(clause.section_title, index)
        legal_role = infer_legal_role(text, clause.metadata)
        section_topic = infer_section_topic(text, clause.metadata)
        policy_topic = infer_policy_topic(text, clause.metadata)
        legal_order_role = infer_legal_order_role(text, legal_role)
        node = {
            "section_id": f"sec_{index + 1}",
            "clause_id": clause.clause_id,
            "section_number": number,
            "level": section_level(number),
            "title": clause.section_title or f"Section {index + 1}",
            "content": clause.content,
            "summary": summarize_section(text),
            "topics": infer_topics(text, clause.metadata),
            "section_topic": section_topic,
            "policy_topic": policy_topic,
            "allowed_policy_topics": allowed_policy_topics_for_section(section_topic),
            "clause_effect": infer_clause_effect(text),
            "legal_order_role": legal_order_role,
            "legal_order_rank": LEGAL_ORDER.get(legal_order_role, 999),
            "priority_rank": section_priority_rank(policy_topic, section_topic),
            "legal_role": legal_role,
            "lifecycle_stage": infer_lifecycle_stage(legal_role, text),
            "neighboring_sections": [],
            "relationships": {"previous": None, "next": None, "parent": None, "children": []},
            "embedding": embeddings[index] if index < len(embeddings) else [],
            "order_index": clause.order_index,
            "source_document": clause.metadata.get("source_document", "agreement"),
        }
        nodes.append(node)

    stack: list[dict[str, Any]] = []
    for index, node in enumerate(nodes):
        if index > 0:
            node["relationships"]["previous"] = nodes[index - 1]["section_id"]
        if index + 1 < len(nodes):
            node["relationships"]["next"] = nodes[index + 1]["section_id"]
        while stack and stack[-1]["level"] >= node["level"]:
            stack.pop()
        if stack:
            node["relationships"]["parent"] = stack[-1]["section_id"]
            stack[-1]["relationships"]["children"].append(node["section_id"])
        stack.append(node)

    id_to_node = {node["section_id"]: node for node in nodes}
    for node in nodes:
        neighbor_ids = [
            node["relationships"].get("previous"),
            node["relationships"].get("next"),
            node["relationships"].get("parent"),
            *node["relationships"].get("children", []),
        ]
        node["neighboring_sections"] = [
            id_to_node[nid]["title"]
            for nid in neighbor_ids
            if nid and nid in id_to_node
        ]

    return {"document_id": "selected_document", "nodes": nodes}


def build_semantic_clause_profiles(
    clauses: list[ClauseRecord],
    include_policies: bool = True,
) -> list[dict[str, Any]]:
    """Build clause-level profiles from agreement + linked policy clauses."""
    unified_clauses = build_unified_clause_set(clauses) if include_policies else clauses
    graph = build_document_graph(unified_clauses)
    profiles: list[dict[str, Any]] = []
    for index, node in enumerate(graph["nodes"]):
        numbering = node.get("section_number") or str(index + 1)
        profiles.append({
            "clause_id": node.get("clause_id"),
            "section_title": node.get("title"),
            "clause_text": node.get("content") or "",
            "embedding": node.get("embedding") or [],
            "hierarchy_path": numbering,
            "numbering": numbering,
            "order_index": node.get("order_index", index),
            "source_document": node.get("source_document", "agreement"),
            "section_topic": node.get("section_topic"),
            "policy_topic": node.get("policy_topic"),
            "allowed_policy_topics": node.get("allowed_policy_topics", []),
            "clause_effect": node.get("clause_effect"),
            "legal_order_role": node.get("legal_order_role"),
            "legal_order_rank": node.get("legal_order_rank"),
            "priority_rank": node.get("priority_rank"),
            "legal_role": node.get("legal_role"),
            "lifecycle_stage": node.get("lifecycle_stage"),
            "topics": node.get("topics", []),
            "neighboring_sections": node.get("neighboring_sections", []),
            "relationships": node.get("relationships", {}),
        })
    return profiles


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _samples_dir() -> Path:
    return _repo_root() / "samples"


def load_policy_registry() -> dict[str, Any]:
    """Load agreement-to-policy mappings from samples/policy_registry.json."""
    registry_path = _samples_dir() / "policy_registry.json"
    if not registry_path.exists():
        return {
            "default_version": "1.0.0",
            "default_last_updated": "",
            "agreement_types": {},
        }
    return json.loads(registry_path.read_text(encoding="utf-8"))


def get_associated_policy_document_type_ids(document_type_id: str | None) -> list[str]:
    if not document_type_id:
        return []
    doc_type = get_metadata_store().get_document_type(document_type_id)
    if not doc_type:
        return []
    document_ids = doc_type.metadata.get("associated_policy_document_type_ids") or []
    if isinstance(document_ids, str):
        return [document_ids]
    return [str(d) for d in document_ids if d]


def _policy_key_for_document(clauses: list[ClauseRecord]) -> str | None:
    haystack = " ".join(
        [
            *(c.document_type_id for c in clauses),
            *(c.section_title or "" for c in clauses[:5]),
            *(c.content[:300] for c in clauses[:5]),
            *(
                str(c.metadata.get("agreement_type") or c.metadata.get("category") or "")
                for c in clauses[:5]
            ),
        ]
    ).lower()
    registry = load_policy_registry()
    best_key: str | None = None
    best_score = 0
    for key, entry in registry.get("agreement_types", {}).items():
        aliases = [key, *(entry.get("aliases") or [])]
        score = sum(1 for alias in aliases if str(alias).lower() in haystack)
        if score > best_score:
            best_key = str(key)
            best_score = score
    if best_key == "nda" and "mutual" in haystack:
        agreement_types = registry.get("agreement_types", {})
        if "mutual_nda" in agreement_types:
            return "mutual_nda"
    if best_key == "service" and "software" in haystack and "saas" in registry.get("agreement_types", {}):
        return "saas"
    if best_key:
        return best_key
    return None


def policy_registry_status(clauses: list[ClauseRecord]) -> dict[str, Any]:
    document_type_id = clauses[0].document_type_id if clauses else None
    associated_ids = get_associated_policy_document_type_ids(document_type_id)
    return {
        "document_type_id": document_type_id,
        "associated_policy_document_type_ids": associated_ids,
        "has_associated_policies": bool(associated_ids),
    }


def associated_policy_paths(clauses: list[ClauseRecord]) -> list[Path]:
    return []


def _extract_policy_clauses(
    text: str,
    source_name: str,
    agreement_type: str | None = None,
    version: str = "1.0.0",
    last_updated: str = "",
) -> list[dict[str, Any]]:
    clauses: list[dict[str, Any]] = []
    current_title = "POLICY"

    def clean_section_name(title: str) -> str:
        cleaned = re.sub(r"^SECTION\s+\d+\s*[—-]\s*", "", title.strip(), flags=re.I)
        cleaned = re.sub(r"\bPOLIC(?:Y|IES)\b", "", cleaned, flags=re.I)
        cleaned = re.sub(r"\bRULES?\b|\bREGULATIONS?\b|\bSTANDARDS?\b", "", cleaned, flags=re.I)
        cleaned = re.sub(r"\s+", " ", cleaned).strip(" -—")
        return cleaned.title() if cleaned else title.strip().title()

    def metadata_for(number: str | None, order_index: int, hierarchy_path: str) -> dict[str, Any]:
        policy_suffix = number or str(order_index + 1)
        policy_id = f"{agreement_type or 'generic'}:{source_name}:{policy_suffix}"
        section_name = clean_section_name(current_title)
        return {
            "policy_id": policy_id,
            "version": version,
            "last_updated": last_updated,
            "source_document": "policy",
            "document_role": "policy",
            "policy_source": source_name,
            "policy_numbering": policy_suffix,
            "hierarchy_path": hierarchy_path,
            "agreement_type": agreement_type,
            "section_name": section_name,
            "section_order": order_index,
        }

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if re.match(r"^SECTION\s+[\w.]+\s*[—-]\s+.+$", line, re.I):
            current_title = line
            continue
        heading = re.match(r"^#{1,6}\s+(.+)$", line)
        if heading:
            current_title = heading.group(1).strip()
            continue
        numbered = re.match(r"^(\d+(?:\.\d+)*)\.\s+(.+)$", line)
        if numbered:
            number = numbered.group(1)
            content = numbered.group(2).strip()
            clauses.append({
                "section_title": f"{current_title} - Policy {number}",
                "content": content,
                "placeholders": [],
                "order_index": len(clauses),
                "metadata": metadata_for(number, len(clauses), f"{current_title}/{number}"),
            })
            continue
        if len(line) >= 40:
            clauses.append({
                "section_title": current_title,
                "content": line,
                "placeholders": [],
                "order_index": len(clauses),
                "metadata": metadata_for(None, len(clauses), current_title),
            })
    return clauses


def load_associated_policy_clauses(clauses: list[ClauseRecord]) -> list[ClauseRecord]:
    policy_records: list[ClauseRecord] = []
    base_order = max((c.order_index for c in clauses), default=-1) + 1
    document_type_id = clauses[0].document_type_id if clauses else "policy"
    associated_ids = get_associated_policy_document_type_ids(document_type_id)

    if associated_ids:
        from app.services.vector_store import get_vector_store

        vector_store = get_vector_store()
        for policy_doc_id in associated_ids:
            policy_clauses = vector_store.get_clauses_by_document_type(policy_doc_id)
            for idx, clause in enumerate(policy_clauses):
                policy_records.append(clause.model_copy(update={"order_index": base_order + len(policy_records)}))
        return policy_records

    return policy_records


def build_unified_clause_set(clauses: list[ClauseRecord]) -> list[ClauseRecord]:
    agreement_clauses = [
        c.model_copy(update={
            "metadata": {
                **c.metadata,
                "source_document": c.metadata.get("source_document", "agreement"),
            }
        })
        for c in clauses
    ]
    return agreement_clauses + load_associated_policy_clauses(clauses)


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    an = sum(x * x for x in a) ** 0.5
    bn = sum(y * y for y in b) ** 0.5
    if an == 0 or bn == 0:
        return 0.0
    return dot / (an * bn)


def semantic_match_existing_clause(
    clauses: list[ClauseRecord],
    user_requirement: str,
    threshold: float | None = None,
    source_filter: str | None = None,
    prefer_policy: bool = True,
) -> dict[str, Any] | None:
    """Find the best matching clause, optionally constrained by source_document."""
    settings = get_settings()
    threshold = threshold if threshold is not None else settings.clause_match_threshold
    unified_clauses = build_unified_clause_set(clauses)
    profiles = build_semantic_clause_profiles(unified_clauses, include_policies=False)
    if not profiles:
        return None

    embedder = get_embedding_service()
    requirement_embedding = embedder.embed_query(user_requirement)
    requirement_tokens = set(tokenize_legal_text(user_requirement))
    best_profile: dict[str, Any] | None = None
    best_score = 0.0
    scored: list[tuple[float, dict[str, Any]]] = []
    for profile in profiles:
        if source_filter and profile.get("source_document") != source_filter:
            continue
        cosine_score = _cosine(requirement_embedding, profile.get("embedding", []))
        clause_tokens = set(tokenize_legal_text(
            f"{profile.get('section_title', '')} {profile.get('clause_text', '')}"
        ))
        overlap_count = len(requirement_tokens & clause_tokens)
        common_legal_terms = {
            "tenant", "landlord", "employee", "employer", "written", "consent",
            "prior", "property", "shall", "before", "after", "least", "provide",
        }
        specific_overlap = len((requirement_tokens & clause_tokens) - common_legal_terms)
        lexical_score = len(requirement_tokens & clause_tokens) / max(len(requirement_tokens), 1)
        score = max(cosine_score, (cosine_score * 0.65) + (lexical_score * 0.35))
        if overlap_count >= 4 and lexical_score >= 0.25:
            score = max(score, min(0.94, 0.78 + (overlap_count - 4) * 0.03))
        if specific_overlap >= 2 and overlap_count >= 3:
            score = max(score, min(0.9, 0.78 + (specific_overlap - 2) * 0.04))
        score = min(0.99, score + min(specific_overlap * 0.04, 0.16))
        scored.append((score, profile))
        if score > best_score:
            best_score = score
            best_profile = profile

    policy_candidates = [
        (score, profile)
        for score, profile in scored
        if profile.get("source_document") == "policy" and score >= threshold
    ]
    if prefer_policy and not source_filter and policy_candidates:
        policy_score, policy_profile = max(policy_candidates, key=lambda item: item[0])
        best_score = policy_score
        best_profile = policy_profile

    if not best_profile or best_score < threshold:
        return None

    matched_clause = next(
        (clause for clause in unified_clauses if clause.clause_id == best_profile["clause_id"]),
        None,
    )
    if not matched_clause:
        return None
    return {
        "matched_clause": matched_clause,
        "matched_profile": best_profile,
        "similarity_score": round(float(best_score), 4),
        "threshold": threshold,
    }


def match_agreement_clause(
    clauses: list[ClauseRecord],
    user_requirement: str,
    threshold: float | None = None,
) -> dict[str, Any] | None:
    return semantic_match_existing_clause(
        clauses,
        user_requirement,
        threshold=threshold,
        source_filter="agreement",
        prefer_policy=False,
    )


def match_policy_clause(
    clauses: list[ClauseRecord],
    user_requirement: str,
    threshold: float | None = None,
) -> dict[str, Any] | None:
    return semantic_match_existing_clause(
        clauses,
        user_requirement,
        threshold=threshold,
        source_filter="policy",
        prefer_policy=False,
    )
