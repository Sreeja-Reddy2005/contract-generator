"""Clause locator and policy-clause placement for semantic legal orchestration."""

from __future__ import annotations

from typing import Any

from app.models.schemas import ClauseRecord
from app.services.clause_materializer import infer_semantic_label, sanitize_requirement_text
from app.services.document_graph import (
    build_semantic_clause_profiles,
    infer_policy_topic,
    infer_legal_order_role,
    infer_section_topic,
    is_policy_topic_allowed,
    section_priority_rank,
    semantic_match_existing_clause,
    tokenize_legal_text,
    _cosine,
)
from app.services.embedding_provider import get_embedding_service


DEFAULT_OVERLOAD_THRESHOLD = 2
GENERIC_SECTION_OVERLOAD_THRESHOLD = 0
MAX_SECTION_DENSITY = 0.04
MAX_TOPIC_DIVERSITY = 2


def build_document_sections(clauses: list[ClauseRecord]) -> list[dict[str, Any]]:
    """Compatibility wrapper: return clause profiles, not insertion targets."""
    return build_semantic_clause_profiles(clauses)


def _overload_stats(
    clause: ClauseRecord,
    policy_topic: str,
    insertion_counts: dict[str, int],
    section_topics: dict[str, set[str]],
) -> dict[str, Any]:
    section_text = f"{clause.section_title or ''} {clause.content}"
    section_topic = infer_section_topic(section_text, clause.metadata)
    inserted_count = insertion_counts.get(clause.clause_id, 0)
    topic_set = set(section_topics.get(clause.clause_id, set()))
    topic_diversity = len(topic_set | {policy_topic})
    section_density = inserted_count / max(len(tokenize_legal_text(section_text)), 1)
    threshold = (
        GENERIC_SECTION_OVERLOAD_THRESHOLD
        if section_topic == "general_terms"
        else int(clause.metadata.get("overload_threshold", DEFAULT_OVERLOAD_THRESHOLD))
    )
    is_overloaded = (
        inserted_count >= threshold
        or section_density > MAX_SECTION_DENSITY
        or topic_diversity > MAX_TOPIC_DIVERSITY
    )
    return {
        "inserted_clause_count": inserted_count,
        "section_density": round(section_density, 4),
        "topic_diversity": topic_diversity,
        "overload_threshold": threshold,
        "is_overloaded": is_overloaded,
    }


def find_policy_insertion_location(
    agreement_clauses: list[ClauseRecord],
    policy_clause: ClauseRecord,
    user_requirement: str | None = None,
    insertion_counts: dict[str, int] | None = None,
    section_topics: dict[str, set[str]] | None = None,
) -> dict[str, Any]:
    """Find the best agreement clause after which to insert a retrieved policy clause."""
    if not agreement_clauses:
        return {
            "target_index": 0,
            "target_clause_id": None,
            "target_section_title": None,
            "similarity_score": 0.0,
            "placement_valid": False,
            "reason": "No agreement clauses available for policy insertion.",
        }

    embedder = get_embedding_service()
    policy_text = " ".join([
        user_requirement or "",
        policy_clause.section_title or "",
        policy_clause.content,
    ])
    policy_embedding = embedder.embed_query(policy_text)
    policy_tokens = set(tokenize_legal_text(policy_text))
    policy_topic = infer_policy_topic(policy_text, policy_clause.metadata)
    policy_role = infer_legal_order_role(policy_text)
    insertion_counts = insertion_counts or {}
    section_topics = section_topics or {}

    candidate_indexes_by_rank: dict[int, list[int]] = {}
    fallback_indexes: list[int] = []
    for index, clause in enumerate(agreement_clauses):
        section_text = f"{clause.section_title or ''} {clause.content}"
        section_topic = infer_section_topic(section_text, clause.metadata)
        if is_policy_topic_allowed(policy_topic, section_topic):
            rank = section_priority_rank(policy_topic, section_topic)
            candidate_indexes_by_rank.setdefault(rank, []).append(index)
        if section_topic == "general_terms":
            fallback_indexes.append(index)

    if candidate_indexes_by_rank:
        ranked_tiers = sorted(candidate_indexes_by_rank.items(), key=lambda item: item[0])
    else:
        ranked_tiers = [(999, fallback_indexes or list(range(len(agreement_clauses))))]

    best_rank = 999
    candidate_indexes: list[int] = []
    overloaded_candidates: list[dict[str, Any]] = []
    for rank, indexes in ranked_tiers:
        available: list[int] = []
        for index in indexes:
            stats = _overload_stats(
                agreement_clauses[index],
                policy_topic,
                insertion_counts,
                section_topics,
            )
            if stats["is_overloaded"]:
                overloaded_candidates.append({
                    "target_clause_id": agreement_clauses[index].clause_id,
                    "target_section_title": agreement_clauses[index].section_title,
                    **stats,
                })
            else:
                available.append(index)
        if available:
            best_rank = rank
            candidate_indexes = available
            break

    if not candidate_indexes:
        return {
            "target_index": None,
            "target_clause_id": None,
            "target_section_title": None,
            "policy_topic": policy_topic,
            "policy_legal_order_role": policy_role,
            "target_section_topic": None,
            "priority_rank": best_rank,
            "candidate_count": 0,
            "placement_valid": False,
            "overload_blocked": True,
            "overloaded_candidates": overloaded_candidates,
            "similarity_score": 0.0,
            "reason": "All topic-compatible sections are overloaded; insertion blocked.",
        }

    best_index = 0
    best_score = -1.0
    for index in candidate_indexes:
        clause = agreement_clauses[index]
        agreement_text = f"{clause.section_title or ''} {clause.content}"
        agreement_embedding = embedder.embed_query(agreement_text)
        cosine = _cosine(policy_embedding, agreement_embedding)
        agreement_tokens = set(tokenize_legal_text(agreement_text))
        section_topic = infer_section_topic(agreement_text, clause.metadata)
        lexical = len(policy_tokens & agreement_tokens) / max(len(policy_tokens), 1)
        specific_overlap = len((policy_tokens & agreement_tokens) - {
            "tenant", "landlord", "written", "notice", "property", "shall", "before",
            "after", "may", "agreement",
        })
        score = (cosine * 0.7) + (lexical * 0.3)
        if specific_overlap >= 2:
            score += min(specific_overlap * 0.08, 0.24)
        lifecycle_terms = {"termination", "vacating", "vacate", "move-out", "moveout", "occupancy", "lease"}
        if policy_tokens & lifecycle_terms and agreement_tokens & {"term", "tenancy", "lease", "commence", "deposit", "move-out"}:
            score += 0.22
        alteration_terms = {"modification", "structural", "painting", "fixture", "fixtures", "damage"}
        if policy_tokens & alteration_terms and agreement_tokens & {"premises", "maintain", "condition", "furniture", "fixtures", "damage"}:
            score += 0.18
        if is_policy_topic_allowed(policy_topic, section_topic):
            score += 0.25
        if policy_topic == section_topic:
            score += 0.2
        stats = _overload_stats(clause, policy_topic, insertion_counts, section_topics)
        inserted_count = stats["inserted_clause_count"]
        topic_diversity = stats["topic_diversity"]
        section_density = stats["section_density"]
        overload_penalty = 0.0
        if inserted_count >= 2:
            overload_penalty += min(0.35, inserted_count * 0.08)
        if section_topic == "general_terms" and inserted_count >= 1:
            overload_penalty += 0.2
        if topic_diversity >= 2 and policy_topic not in section_topics.get(clause.clause_id, set()):
            overload_penalty += 0.12
        if section_density > 0.04:
            overload_penalty += 0.1
        score -= overload_penalty
        roles = {str(r).lower() for r in clause.metadata.get("roles", []) or []}
        title = (clause.section_title or "").lower()
        if "signature" in roles or "witness" in title or "signature" in title:
            score -= 0.5
        if score > best_score:
            best_score = score
            best_index = index

    target = agreement_clauses[best_index]
    target_section_topic = infer_section_topic(f"{target.section_title or ''} {target.content}", target.metadata)
    placement_valid = is_policy_topic_allowed(policy_topic, target_section_topic)
    target_stats = _overload_stats(target, policy_topic, insertion_counts, section_topics)
    return {
        "target_index": best_index,
        "target_clause_id": target.clause_id,
        "target_section_title": target.section_title,
        "policy_topic": policy_topic,
        "policy_legal_order_role": policy_role,
        "target_section_topic": target_section_topic,
        "priority_rank": best_rank,
        "candidate_count": len(candidate_indexes),
        "inserted_clause_count": target_stats["inserted_clause_count"],
        "section_density": target_stats["section_density"],
        "topic_diversity": target_stats["topic_diversity"],
        "overload_threshold": target_stats["overload_threshold"],
        "placement_valid": placement_valid,
        "similarity_score": round(max(best_score, 0.0), 4),
        "reason": (
            "Policy clause inserted after topic-compatible agreement section scoring."
            if placement_valid
            else "Placement topic mismatch; insertion must be rejected."
        ),
    }


def find_existing_clause_location(
    clauses: list[ClauseRecord],
    user_requirement: str,
    threshold: float | None = None,
) -> dict[str, Any]:
    """Locate an existing current-document clause eligible for replacement."""
    requirement = sanitize_requirement_text(user_requirement)
    match = semantic_match_existing_clause(clauses, requirement, threshold=threshold)
    if not match:
        return {
            "clause_type": infer_semantic_label(requirement),
            "action": "no_change",
            "matched": False,
            "target_clause_id": None,
            "target_section_title": None,
            "similarity_score": 0.0,
            "requires_review": True,
            "reason": "Matching policy or clause does not exist in the current agreement document.",
        }

    clause: ClauseRecord = match["matched_clause"]
    return {
        "clause_type": infer_semantic_label(requirement),
        "action": "replace_existing_clause",
        "matched": True,
        "target_clause_id": clause.clause_id,
        "target_section_title": clause.section_title,
        "target_order_index": clause.order_index,
        "matched_profile": match.get("matched_profile"),
        "similarity_score": match.get("similarity_score"),
        "requires_review": False,
        "reason": "Requirement matched an existing clause in the current agreement document.",
    }


def plan_requirement_placement(
    clauses: list[ClauseRecord],
    condition: dict[str, Any],
) -> dict[str, Any]:
    """Backward-compatible name; no insertion planning is performed."""
    return find_existing_clause_location(
        clauses,
        str(condition.get("source_detail") or condition.get("text") or ""),
    )
