"""Template-first requirement resolution with approved-clause evidence."""

from __future__ import annotations

import re
from typing import Any

from app.core.logging_config import get_logger
from app.models.schemas import ClauseRecord
from app.services.clause_materializer import patch_template_clause_values
from app.services.document_graph import (
    match_agreement_clause,
    policy_registry_status,
    tokenize_legal_text,
)
from app.services.document_graph import get_associated_policy_document_type_ids
from app.services.embedding_provider import get_embedding_service
from app.services.placeholder_engine import fill_placeholders
from app.services.vector_store import get_vector_store
from app.core.config import get_settings
from app.services.template_engine import remove_duplicate_execution_blocks

logger = get_logger(__name__)

PATCH_EXISTING_CLAUSE = "PATCH_EXISTING_CLAUSE"
INSERT_POLICY_CLAUSE = "INSERT_POLICY_CLAUSE"
ALREADY_SATISFIED = "ALREADY_SATISFIED"
HUMAN_REVIEW = "HUMAN_REVIEW"
CONTRADICTION_REVIEW = "CONTRADICTION_REVIEW"


def _source_name(clause: ClauseRecord | None) -> str:
    if not clause:
        return ""
    return str(
        clause.metadata.get("source_file")
        or clause.metadata.get("policy_source")
        or clause.document_type_id
    )


def _evidence(
    *,
    requirement_id: str,
    requirement: str,
    resolution_type: str,
    source_document: str,
    source_clause: str,
    similarity_score: float,
    contract_section: str,
    action: str,
    clause_id: str | None = None,
    before_clause: str | None = None,
    after_clause: str | None = None,
    message: str | None = None,
    target_clause_id: str | None = None,
    selected_clause: str | None = None,
    rejected_candidates: list[dict[str, Any]] | None = None,
    matched_clause_id: str | None = None,
    matched_section: str | None = None,
    status: str | None = None,
    reason: str | None = None,
    decision: str | None = None,
    selected_template_clause: str | None = None,
    selected_policy_clause: str | None = None,
    patch_target: str | None = None,
    insertion_location: str | None = None,
    review_reason: str | None = None,
    conflicting_clause: str | None = None,
    contradiction_reason: str | None = None,
) -> dict[str, Any]:
    resolved_decision = decision or {
        ("template", "patched"): PATCH_EXISTING_CLAUSE,
        ("template", "already_satisfied"): ALREADY_SATISFIED,
        ("policy", "inserted"): INSERT_POLICY_CLAUSE,
        ("policy", "already_satisfied"): ALREADY_SATISFIED,
        ("unresolved", "unresolved"): HUMAN_REVIEW,
        ("contradiction", "contradiction_review"): CONTRADICTION_REVIEW,
    }.get((resolution_type, action), HUMAN_REVIEW)
    return {
        "requirement_id": requirement_id,
        "requirement": requirement,
        "requirement_text": requirement,
        "resolution_type": resolution_type,
        "decision": resolved_decision,
        "status": status or ("resolved" if resolution_type != "unresolved" else "human_review"),
        "selected_clause": selected_clause if selected_clause is not None else after_clause or source_clause,
        "selected_template_clause": selected_template_clause,
        "selected_policy_clause": selected_policy_clause,
        "patch_target": patch_target,
        "insertion_location": insertion_location,
        "source_document": source_document,
        "source_clause": source_clause,
        "matched_clause_id": matched_clause_id or clause_id,
        "matched_section": matched_section or contract_section,
        "similarity_score": similarity_score,
        "score": similarity_score,
        "contract_section": contract_section,
        "action": action,
        "clause_id": clause_id,
        "target_clause_id": target_clause_id,
        "before_clause": before_clause,
        "after_clause": after_clause,
        "message": message,
        "reason": reason,
        "review_reason": review_reason or reason,
        "conflicting_clause": conflicting_clause,
        "contradiction_reason": contradiction_reason,
        "rejected_candidates": rejected_candidates or [],
        "requires_review": resolved_decision in {HUMAN_REVIEW, CONTRADICTION_REVIEW},
    }


def _requirements(collected: dict[str, Any], requirements_text: str | None) -> list[str]:
    seen: set[str] = set()
    items: list[str] = []
    for hint in collected.get("structured_hints", []) or []:
        detail = str(hint.get("detail") or "").strip()
        if detail and detail.lower() not in seen:
            seen.add(detail.lower())
            items.append(detail)
    if not items and requirements_text:
        for part in requirements_text.replace("\n", ".").split("."):
            detail = part.strip(" ;")
            if detail and detail.lower() not in seen:
                seen.add(detail.lower())
                items.append(detail)
    return items


def _requirement_id(index: int) -> str:
    return f"REQ-{index:03d}"


def _legal_polarity(text: str) -> str | None:
    lowered = re.sub(r"\s+", " ", text.lower())
    negative_patterns = (
        r"\bmust\s+not\b",
        r"\bshall\s+not\b",
        r"\bmay\s+not\b",
        r"\bnot\s+be\s+(?:allowed|permitted|required|shared|disclosed)\b",
        r"\b(?:prohibited|forbidden|disallowed|barred|banned|restricted)\b",
    )
    positive_patterns = (
        r"\b(?:allowed|permitted|authorized|required|obligated)\b",
        r"\bmay\s+(?:be\s+)?(?:share|shared|disclose|disclosed|sublease|sublet|keep|have|use)\b",
        r"\b(?:shall|must)\s+(?:be\s+)?(?:shared|disclosed|allowed|permitted|required|returned|paid)\b",
    )
    if any(re.search(pattern, lowered) for pattern in negative_patterns):
        return "negative"
    if any(re.search(pattern, lowered) for pattern in positive_patterns):
        return "positive"
    return None


def _material_tokens(text: str) -> set[str]:
    common = {
        "shall",
        "must",
        "may",
        "be",
        "is",
        "are",
        "the",
        "a",
        "an",
        "and",
        "or",
        "party",
        "parties",
        "agreement",
        "employee",
        "employer",
        "tenant",
        "landlord",
        "company",
    }
    return set(tokenize_legal_text(text)) - common


def _detect_contradiction(
    requirement: str,
    clauses: list[ClauseRecord],
    *,
    minimum_overlap: float = 0.25,
) -> dict[str, Any] | None:
    requirement_polarity = _legal_polarity(requirement)
    if not requirement_polarity:
        return None

    requirement_tokens = _material_tokens(requirement)
    best: tuple[float, ClauseRecord] | None = None
    for clause in clauses:
        if clause.metadata.get("source_document") == "policy" or clause.metadata.get("document_role") == "policy":
            continue
        clause_polarity = _legal_polarity(clause.content)
        if not clause_polarity or clause_polarity == requirement_polarity:
            continue
        clause_tokens = _material_tokens(" ".join([clause.section_title or "", clause.content]))
        if not requirement_tokens or not clause_tokens:
            continue
        overlap = len(requirement_tokens & clause_tokens) / max(len(requirement_tokens), 1)
        if best is None or overlap > best[0]:
            best = (overlap, clause)

    if not best or best[0] < minimum_overlap:
        return None

    return {
        "conflicting_clause": best[1].content,
        "conflicting_clause_id": best[1].clause_id,
        "conflicting_section": best[1].section_title or _section_name(best[1]),
        "contradiction_reason": f"Requirement polarity is {requirement_polarity}; matched clause has opposite legal polarity.",
        "similarity_score": round(best[0], 4),
    }


def _coverage_report(requirements: list[str], evidence: list[dict[str, Any]]) -> dict[str, Any]:
    allowed = {
        PATCH_EXISTING_CLAUSE,
        INSERT_POLICY_CLAUSE,
        ALREADY_SATISFIED,
        HUMAN_REVIEW,
        CONTRADICTION_REVIEW,
    }
    by_text = {str(item.get("requirement_text") or item.get("requirement")): item for item in evidence}
    missing = [requirement for requirement in requirements if requirement not in by_text]
    invalid = [
        item
        for item in evidence
        if item.get("decision") not in allowed
    ]
    resolved = [
        item for item in evidence
        if item.get("decision") in {PATCH_EXISTING_CLAUSE, INSERT_POLICY_CLAUSE, ALREADY_SATISFIED}
    ]
    human_review = [item for item in evidence if item.get("decision") == HUMAN_REVIEW]
    contradictions = [item for item in evidence if item.get("decision") == CONTRADICTION_REVIEW]
    total = len(requirements)
    counted = len(resolved) + len(human_review) + len(contradictions)
    return {
        "passed": not missing and not invalid and counted == total,
        "total_requirements": total,
        "resolved_count": len(resolved),
        "review_count": len(human_review),
        "contradiction_count": len(contradictions),
        "total_count": total,
        "resolved_requirements": resolved,
        "human_review_requirements": human_review,
        "contradiction_requirements": contradictions,
        "missing_requirements": missing,
        "invalid_requirements": invalid,
    }


def load_associated_policy_clauses(document_type_id: str) -> list[ClauseRecord]:
    policy_ids = get_associated_policy_document_type_ids(document_type_id)
    if not policy_ids:
        return []
    clauses = get_vector_store().get_clauses_by_document_type(policy_ids)
    return [
        clause.model_copy(update={"metadata": {**clause.metadata, "source_document": "policy"}})
        for clause in clauses
    ]


def _rank_policy_candidates(
    policy_clauses: list[ClauseRecord],
    requirement: str,
    policy_document_type_ids: list[str] | None = None,
    threshold: float | None = None,
) -> dict[str, Any]:
    settings = get_settings()
    threshold = threshold if threshold is not None else getattr(settings, "policy_match_threshold", settings.similarity_threshold)
    vector_store = get_vector_store()
    document_ids = policy_document_type_ids or sorted({clause.document_type_id for clause in policy_clauses})
    semantic_query = f"{requirement} {' '.join(tokenize_legal_text(requirement))}"
    hits = vector_store.search(
        semantic_query,
        document_type_id=document_ids,
        top_k=max(25, min(len(policy_clauses), 100)),
        min_score=0.0,
    )
    hit_ids = {clause.clause_id for clause, _ in hits}
    by_id = {clause.clause_id: clause for clause in policy_clauses}
    scored = []
    for clause, score in hits:
        if clause.clause_id not in by_id:
            continue
        if clause.metadata.get("source_document") != "policy" and clause.metadata.get("document_role") != "policy":
            continue
        if _is_policy_heading(clause):
            continue
        rerank = _policy_rerank_features(requirement, clause, float(score))
        similarity_score = rerank["combined_score"] if rerank["material_overlap"] else min(float(score), 0.05)
        scored.append(
            {
                "clause": by_id[clause.clause_id],
                "clause_id": clause.clause_id,
                "source_document": _source_name(clause),
                "source_clause": clause.content,
                "matched_section": _section_name(clause),
                "similarity_score": round(similarity_score, 4),
                "faiss_score": round(float(score), 4),
                "material_overlap": bool(rerank["material_overlap"]),
            }
        )
    for clause in policy_clauses:
        if clause.clause_id in hit_ids or _is_policy_heading(clause):
            continue
        scored.append(
            {
                "clause": clause,
                "clause_id": clause.clause_id,
                "source_document": _source_name(clause),
                "source_clause": clause.content,
                "matched_section": _section_name(clause),
                "similarity_score": 0.0,
                "faiss_score": 0.0,
                "material_overlap": False,
            }
        )
    scored.sort(key=lambda item: item["similarity_score"], reverse=True)
    eligible = [
        item
        for item in scored
        if item["similarity_score"] >= threshold and item.get("material_overlap", False)
    ]
    selected = eligible[0] if eligible else None
    rejected: list[dict[str, Any]] = [
        {
            "clause_id": item["clause_id"],
            "source_document": item["source_document"],
            "selected_clause": item["source_clause"],
            "matched_section": item["matched_section"],
            "similarity_score": item["similarity_score"],
            "faiss_score": item.get("faiss_score", item["similarity_score"]),
            "rejection_reason": (
                "lower_similarity_than_selected"
                if selected and item["similarity_score"] >= threshold and item.get("material_overlap", False)
                else "no_material_policy_concept_overlap"
                if item["similarity_score"] >= threshold and not item.get("material_overlap", False)
                else "below_similarity_threshold"
            ),
        }
        for item in scored
        if not selected or item["clause_id"] != selected["clause_id"]
    ]
    return {
        "selected": selected,
        "rejected_candidates": rejected,
        "threshold": threshold,
    }


def _policy_rerank_features(requirement: str, clause: ClauseRecord, faiss_score: float) -> dict[str, Any]:
    """Rerank FAISS policy hits with legal concept overlap from stored clause metadata."""
    requirement_tokens = set(tokenize_legal_text(requirement))
    clause_tokens = set(tokenize_legal_text(" ".join([_section_name(clause), clause.section_title or "", clause.content])))
    if not requirement_tokens or not clause_tokens:
        return {"material_overlap": False, "combined_score": faiss_score}

    common_legal_words = {
        "shall",
        "must",
        "may",
        "employee",
        "employer",
        "company",
        "agreement",
        "party",
        "parties",
        "comply",
        "compliance",
    }
    overlap = requirement_tokens & clause_tokens
    concept_overlap = len(overlap) / max(len(requirement_tokens), 1)
    important_overlap = overlap - common_legal_words
    important_score = len(important_overlap) / max(len(requirement_tokens - common_legal_words), 1)
    material_overlap = bool(important_overlap)

    # Preserve value/obligation semantics when FAISS returns several clauses from the same policy area.
    concept_pairs = (
        {"returned", "termination"},
        {"property", "equipment"},
        {"confidential", "disclosed"},
        {"conflict", "interest"},
        {"intellectual", "property"},
        {"workplace", "safety"},
        {"passwords", "secure"},
    )
    pair_bonus = 0.0
    for pair in concept_pairs:
        if pair <= requirement_tokens and pair <= clause_tokens:
            pair_bonus += 0.12
            material_overlap = True

    return {
        "material_overlap": material_overlap,
        "concept_overlap": concept_overlap,
        "important_overlap": sorted(important_overlap),
        "important_score": important_score,
        "pair_bonus": pair_bonus,
        "combined_score": min(faiss_score + (concept_overlap * 0.25) + (important_score * 0.35) + pair_bonus, 1.0),
    }


def _is_policy_heading(clause: ClauseRecord) -> bool:
    text = clause.content.strip()
    return (
        text.isupper()
        or text.lower().startswith("section ")
        or " policies" in text.lower()
    ) and len(text.split()) <= 12


def _is_broad_template_match(clause: ClauseRecord, requirement: str) -> bool:
    content_tokens = set(tokenize_legal_text(clause.content))
    requirement_tokens = set(tokenize_legal_text(requirement))
    if len(clause.content.split()) < 30:
        return False
    overlap = len(content_tokens & requirement_tokens) / max(len(requirement_tokens), 1)
    has_many_topics = "," in clause.content or len(content_tokens) > max(len(requirement_tokens) * 3, 18)
    return has_many_topics and not requirement.strip().lower().rstrip(".") == clause.content.strip().lower().rstrip(".")


def _section_name(clause: ClauseRecord) -> str:
    semantic = clause.metadata.get("semantic_profile", {}) or {}
    return str(
        clause.metadata.get("section_name")
        or semantic.get("section_name")
        or clause.section_title
        or ""
    ).strip()


def _normalize_section_text(text: str) -> str:
    text = text.lower()
    text = text.replace("&", " and ")
    text = " ".join(tokenize_legal_text(text))
    for suffix in ("policies", "policy", "rules", "regulations", "standards", "terms", "conditions"):
        text = text.replace(suffix, "")
    return " ".join(text.split())


def _find_section_target(
    template_clauses: list[ClauseRecord],
    policy_clause: ClauseRecord,
    requirement: str,
) -> dict[str, Any]:
    policy_section = _section_name(policy_clause)
    policy_text = " ".join([policy_section, policy_clause.section_title or "", policy_clause.content, requirement])
    embedder = get_embedding_service()
    policy_embedding = embedder.embed_query(policy_text)
    policy_tokens = set(tokenize_legal_text(policy_text))
    normalized_policy_section = set(_normalize_section_text(policy_section).split())

    best: tuple[float, ClauseRecord, str] | None = None
    for clause in template_clauses:
        if clause.metadata.get("source_document") == "policy" or clause.metadata.get("document_role") == "policy":
            continue
        section_text = " ".join([_section_name(clause), clause.section_title or "", clause.content])
        section_embedding = embedder.embed_query(section_text)
        section_tokens = set(tokenize_legal_text(section_text))
        normalized_section = set(_normalize_section_text(section_text).split())
        overlap = len(policy_tokens & section_tokens) / max(len(policy_tokens), 1)
        section_name_overlap = len(normalized_policy_section & normalized_section) / max(len(normalized_policy_section), 1)
        cosine = sum(a * b for a, b in zip(policy_embedding, section_embedding))
        policy_norm = sum(a * a for a in policy_embedding) ** 0.5
        section_norm = sum(b * b for b in section_embedding) ** 0.5
        semantic = cosine / (policy_norm * section_norm) if policy_norm and section_norm else 0.0
        score = max(semantic, (semantic * 0.7) + (overlap * 0.2) + (section_name_overlap * 0.1))
        if best is None or score > best[0]:
            best = (score, clause, section_text)

    min_section_score = 0.18
    if not best or best[0] < min_section_score:
        return {
            "target_clause_id": None,
            "target_section_title": None,
            "matched_section": policy_section,
            "section_match_score": round(best[0], 4) if best else 0.0,
            "placement_valid": False,
            "reason": "target section not found",
        }
    return {
        "target_clause_id": best[1].clause_id,
        "target_section_title": best[1].section_title or _section_name(best[1]),
        "matched_section": policy_section,
        "section_match_score": round(best[0], 4),
        "placement_valid": True,
        "reason": "section metadata matched",
    }


def resolve_requirements(
    *,
    template_clauses: list[ClauseRecord],
    policy_clauses: list[ClauseRecord],
    form_data: dict[str, Any],
    collected_requirements: dict[str, Any],
    requirements_text: str | None,
) -> tuple[str, dict[str, Any]]:
    """Resolve requirements without inserting generated/user legal text."""
    requirements = _requirements(collected_requirements, requirements_text)
    replacements: dict[str, str] = {}
    insertions: dict[str, list[ClauseRecord]] = {}
    evidence: list[dict[str, Any]] = []
    insertion_counts: dict[str, int] = {}
    section_topics: dict[str, set[str]] = {}
    policy_document_type_ids = sorted({clause.document_type_id for clause in policy_clauses})
    inserted_clauses: list[dict[str, Any]] = []
    selected_policy_clauses: dict[str, dict[str, Any]] = {}

    for index, requirement in enumerate(requirements, start=1):
        requirement_id = _requirement_id(index)
        contradiction = _detect_contradiction(requirement, template_clauses)
        if contradiction:
            item = _evidence(
                requirement_id=requirement_id,
                requirement=requirement,
                resolution_type="contradiction",
                source_document="template",
                source_clause=str(contradiction["conflicting_clause"]),
                similarity_score=float(contradiction["similarity_score"]),
                contract_section=str(contradiction.get("conflicting_section") or "Contradiction Review"),
                action="contradiction_review",
                message="Conflicting legal obligation detected. Human contradiction review required.",
                selected_clause="",
                matched_clause_id=str(contradiction.get("conflicting_clause_id") or ""),
                matched_section=str(contradiction.get("conflicting_section") or ""),
                status="contradiction_review",
                reason=str(contradiction["contradiction_reason"]),
                decision=CONTRADICTION_REVIEW,
                selected_template_clause=str(contradiction["conflicting_clause"]),
                review_reason=str(contradiction["contradiction_reason"]),
                conflicting_clause=str(contradiction["conflicting_clause"]),
                contradiction_reason=str(contradiction["contradiction_reason"]),
            )
            evidence.append(item)
            logger.info(
                "requirement_contradiction_detected",
                requirement=requirement,
                conflicting_clause_id=contradiction.get("conflicting_clause_id"),
                similarity_score=contradiction.get("similarity_score"),
                reason=contradiction.get("contradiction_reason"),
            )
            continue

        template_match = match_agreement_clause(template_clauses, requirement)
        if template_match:
            clause: ClauseRecord = template_match["matched_clause"]
            patched, patch_report = patch_template_clause_values(clause.content, requirement)
            if not patch_report.get("changed") and _is_broad_template_match(clause, requirement):
                logger.info(
                    "requirement_template_match_too_broad",
                    requirement=requirement,
                    clause_id=clause.clause_id,
                    section=clause.section_title,
                )
            else:
                if patch_report.get("changed"):
                    replacements[clause.clause_id] = patched
                    item = _evidence(
                        requirement_id=requirement_id,
                        requirement=requirement,
                        resolution_type="template",
                        source_document=_source_name(clause),
                        source_clause=clause.content,
                        similarity_score=float(template_match.get("similarity_score") or 0.0),
                        contract_section=clause.section_title or "",
                        action="patched",
                        clause_id=clause.clause_id,
                        before_clause=clause.content,
                        after_clause=patched,
                        message="Template clause matched; only changed values were patched.",
                        selected_clause=patched,
                        decision=PATCH_EXISTING_CLAUSE,
                        selected_template_clause=clause.content,
                        patch_target=clause.clause_id,
                    )
                    evidence.append(item)
                    logger.info("requirement_resolved_template", **item)
                    continue
                item = _evidence(
                    requirement_id=requirement_id,
                    requirement=requirement,
                    resolution_type="template",
                    source_document=_source_name(clause),
                    source_clause=clause.content,
                    similarity_score=float(template_match.get("similarity_score") or 0.0),
                    contract_section=clause.section_title or "",
                    action="already_satisfied",
                    clause_id=clause.clause_id,
                    before_clause=clause.content,
                    after_clause=clause.content,
                    message="Template clause matched; no value patch was required.",
                    selected_clause=clause.content,
                    decision=ALREADY_SATISFIED,
                    selected_template_clause=clause.content,
                )
                evidence.append(item)
                logger.info("requirement_resolved_template", **item)
                continue

        policy_match = None
        if policy_clauses:
            policy_match = _rank_policy_candidates(
                policy_clauses,
                requirement,
                policy_document_type_ids=policy_document_type_ids,
            )
        if policy_match and policy_match.get("selected"):
            selected_policy = policy_match["selected"]
            policy_clause: ClauseRecord = selected_policy["clause"]
            placement = _find_section_target(
                template_clauses,
                policy_clause,
                requirement,
            )
            target_clause_id = placement.get("target_clause_id")
            if target_clause_id and placement.get("placement_valid") is not False:
                reuse = selected_policy_clauses.get(policy_clause.clause_id)
                if not reuse:
                    insertions.setdefault(str(target_clause_id), []).append(policy_clause)
                    insertion_counts[str(target_clause_id)] = insertion_counts.get(str(target_clause_id), 0) + 1
                    section_topics.setdefault(str(target_clause_id), set()).add(str(placement.get("matched_section") or "general"))
                    reuse = {
                        "policy_clause_id": policy_clause.clause_id,
                        "policy_clause": policy_clause.content,
                        "target_clause_id": str(target_clause_id),
                        "target_section": str(placement.get("target_section_title") or ""),
                        "requirements_satisfied": [],
                    }
                    selected_policy_clauses[policy_clause.clause_id] = reuse
                    inserted_clauses.append({
                        "requirement": requirement,
                        "requirements_satisfied": reuse["requirements_satisfied"],
                        "clause_id": policy_clause.clause_id,
                        "clause": policy_clause.content,
                        "target_clause_id": str(target_clause_id),
                        "target_section": str(placement.get("target_section_title") or ""),
                        "score": float(selected_policy.get("similarity_score") or 0.0),
                    })
                reuse["requirements_satisfied"].append(requirement)
                decision = INSERT_POLICY_CLAUSE if len(reuse["requirements_satisfied"]) == 1 else ALREADY_SATISFIED
                action = "inserted" if decision == INSERT_POLICY_CLAUSE else "already_satisfied"
                item = _evidence(
                    requirement_id=requirement_id,
                    requirement=requirement,
                    resolution_type="policy",
                    source_document=_source_name(policy_clause),
                    source_clause=policy_clause.content,
                    similarity_score=float(selected_policy.get("similarity_score") or 0.0),
                    contract_section=str(placement.get("target_section_title") or ""),
                    action=action,
                    clause_id=policy_clause.clause_id,
                    target_clause_id=str(target_clause_id),
                    before_clause=None,
                    after_clause=policy_clause.content,
                    message="Approved policy clause inserted; raw user requirement was not inserted.",
                    selected_clause=policy_clause.content,
                    rejected_candidates=policy_match.get("rejected_candidates", []),
                    matched_clause_id=policy_clause.clause_id,
                    matched_section=str(placement.get("matched_section") or _section_name(policy_clause)),
                    status="resolved",
                    decision=decision,
                    selected_policy_clause=policy_clause.content,
                    insertion_location=str(placement.get("target_section_title") or ""),
                )
                evidence.append(item)
                logger.info(
                    "requirement_resolved_policy",
                    requirement=requirement,
                    matched_clause_id=policy_clause.clause_id,
                    matched_clause=policy_clause.content,
                    matched_section=str(placement.get("matched_section") or _section_name(policy_clause)),
                    similarity_score=float(selected_policy.get("similarity_score") or 0.0),
                    insertion_location=str(placement.get("target_section_title") or ""),
                    insertion="SUCCESS",
                )
                continue
            rejected_candidates = policy_match.get("rejected_candidates", [])
            item = _evidence(
                requirement_id=requirement_id,
                requirement=requirement,
                resolution_type="unresolved",
                source_document=_source_name(policy_clause),
                source_clause=policy_clause.content,
                similarity_score=float(selected_policy.get("similarity_score") or 0.0),
                contract_section="Human Review",
                action="unresolved",
                message="No approved insertion section found. Human review required.",
                selected_clause=policy_clause.content,
                rejected_candidates=rejected_candidates,
                matched_clause_id=policy_clause.clause_id,
                matched_section=str(placement.get("matched_section") or _section_name(policy_clause)),
                status="human_review",
                reason=str(placement.get("reason") or "target section not found"),
                decision=HUMAN_REVIEW,
                selected_policy_clause=policy_clause.content,
                review_reason=str(placement.get("reason") or "target section not found"),
            )
            evidence.append(item)
            logger.info(
                "requirement_unresolved",
                requirement=requirement,
                matched_clause_id=policy_clause.clause_id,
                matched_clause=policy_clause.content,
                matched_section=str(placement.get("matched_section") or _section_name(policy_clause)),
                similarity_score=float(selected_policy.get("similarity_score") or 0.0),
                reason=str(placement.get("reason") or "target section not found"),
                insertion="FAILED",
            )
            continue

        rejected_candidates = policy_match.get("rejected_candidates", []) if policy_match else []
        item = _evidence(
            requirement_id=requirement_id,
            requirement=requirement,
            resolution_type="unresolved",
            source_document="",
            source_clause="",
            similarity_score=0.0,
            contract_section="Human Review",
            action="unresolved",
            message="No approved policy found. Human review required.",
            selected_clause="",
            rejected_candidates=rejected_candidates,
            status="human_review",
            reason="no semantic match found" if not policy_match else "similarity below threshold",
            decision=HUMAN_REVIEW,
            review_reason="no semantic match found" if not policy_match else "similarity below threshold",
        )
        evidence.append(item)
        logger.info(
            "requirement_unresolved",
            requirement=requirement,
            similarity_score=0.0,
            reason=item["reason"],
            insertion="FAILED",
        )

    def assemble(include_insertions: bool) -> str:
        sections: list[str] = []
        for clause in template_clauses:
            if clause.section_title:
                sections.append(f"\n{clause.section_title}\n")
            content = replacements.get(clause.clause_id, clause.content)
            filled, _, _ = fill_placeholders(content, form_data)
            sections.append(filled)
            if include_insertions:
                for policy_clause in insertions.get(clause.clause_id, []):
                    policy_text, _, _ = fill_placeholders(policy_clause.content, form_data)
                    sections.append(policy_text)
        return remove_duplicate_execution_blocks("\n\n".join(s for s in sections if s.strip()))

    draft_before_insertion = assemble(include_insertions=False)
    draft_after_insertion = assemble(include_insertions=True)
    coverage = _coverage_report(requirements, evidence)
    policy_reuse = list(selected_policy_clauses.values())

    report = {
        "requirements": evidence,
        "total": len(evidence),
        "total_requirements": coverage["total_requirements"],
        "resolved_count": coverage["resolved_count"],
        "review_count": coverage["review_count"],
        "contradiction_count": coverage["contradiction_count"],
        "total_count": coverage["total_count"],
        "coverage_validation": coverage,
        "template_resolved": len([e for e in evidence if e["decision"] == PATCH_EXISTING_CLAUSE]),
        "policy_resolved": len([e for e in evidence if e["decision"] == INSERT_POLICY_CLAUSE]),
        "already_satisfied": len([e for e in evidence if e["decision"] == ALREADY_SATISFIED]),
        "unresolved": [e for e in evidence if e["decision"] == HUMAN_REVIEW],
        "human_review_entries": [e for e in evidence if e["decision"] == HUMAN_REVIEW],
        "contradiction_entries": [e for e in evidence if e["decision"] == CONTRADICTION_REVIEW],
        "policy_registry": policy_registry_status(template_clauses),
        "associated_policy_count": len(policy_clauses),
        "draft_before_insertion": draft_before_insertion,
        "draft_after_insertion": draft_after_insertion,
        "inserted_clauses": inserted_clauses,
        "policy_clause_reuse": policy_reuse,
        "resolved_requirements": coverage["resolved_requirements"],
        "unresolved_requirements": coverage["human_review_requirements"],
        "contradiction_requirements": coverage["contradiction_requirements"],
        "missing_requirements": coverage["missing_requirements"],
    }
    logger.info(
        "requirement_resolution_diff",
        inserted_count=len(inserted_clauses),
        resolved=len(report["resolved_requirements"]),
        unresolved=len(report["unresolved_requirements"]),
    )
    return draft_after_insertion, report
