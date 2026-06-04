"""Production Retriever engine — semantic search + metadata/rule filtering.

Never generates legal text. Returns only approved clauses and KB context.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.core.config import Settings, get_settings
from app.core.logging_config import get_logger
from app.models.schemas import ClauseRecord
from app.services.retrieval_filters import (
    detect_conflicts,
    matches_compliance,
    matches_jurisdiction,
    resolve_conflicts,
    should_include_optional,
)
from app.services.vector_store import VectorStoreService, get_vector_store
from app.services.document_graph import get_associated_policy_document_type_ids

logger = get_logger(__name__)


def _is_template_clause(clause: ClauseRecord, document_type_id: str) -> bool:
    return (
        clause.document_type_id == document_type_id
        and clause.metadata.get("source_document", "agreement") != "policy"
    )


@dataclass
class KBContext:
    """Non-clause knowledge attached to retrieval results."""
    drafting_standards: str = ""
    structure_template: list[dict[str, Any]] = field(default_factory=list)
    clause_role_map: dict[str, Any] = field(default_factory=dict)
    jurisdiction_rules: dict[str, Any] = field(default_factory=dict)
    compliance_policies: dict[str, Any] = field(default_factory=dict)


@dataclass
class RetrievalResult:
    clauses: list[ClauseRecord]
    ranked_clauses: list[tuple[ClauseRecord, float]]
    kb_context: KBContext
    retrieval_report: dict[str, Any]


def build_enriched_query(
    document_type_id: str,
    display_name: str | None,
    category: str | None,
    form_data: dict[str, Any],
    requirements_text: str | None = None,
    user_requirements: dict[str, Any] | None = None,
) -> str:
    """Combine structured form data + natural language requirements for embedding search."""
    parts: list[str] = [
        document_type_id,
        display_name or "",
        category or "",
    ]

    if requirements_text and requirements_text.strip():
        parts.append(f"business requirements: {requirements_text.strip()}")

    if user_requirements:
        nl = user_requirements.get("natural_language")
        if nl and nl not in parts:
            parts.append(str(nl))

    for key, value in (form_data or {}).items():
        if value is None or value == "":
            continue
        # Skip internal orchestration keys
        if str(key).startswith("_"):
            continue
        parts.append(f"{key}: {value}")

    return " ".join(p for p in parts if p)


def retrieve_approved_clauses(
    document_type_id: str,
    query: str,
    form_data: dict[str, Any],
    orchestrator_metadata: dict[str, Any],
    routing: dict[str, Any] | None = None,
    mandatory_dependencies: dict[str, Any] | None = None,
    collected_requirements: dict[str, Any] | None = None,
    vector_store: VectorStoreService | None = None,
    settings: Settings | None = None,
) -> RetrievalResult:
    """
    Full retrieval pipeline:
    1. Semantic similarity search (FAISS + OpenAI embeddings)
    2. Metadata filtering (jurisdiction, compliance, optional)
    3. Mandatory dependency injection
    4. Conflict detection + resolution
    5. Relevance-only output (no unauthorized clauses)
    """
    settings = settings or get_settings()
    vector_store = vector_store or get_vector_store()
    routing = routing or {}
    mandatory_dependencies = mandatory_dependencies or {}

    workflow_config = orchestrator_metadata.get("workflow_config", {}) or {}
    full_template_mode = workflow_config.get("full_template_mode", True)
    min_semantic_results = int(workflow_config.get("min_semantic_results", 3))

    kb_context = KBContext(
        drafting_standards=orchestrator_metadata.get("drafting_standards", ""),
        structure_template=orchestrator_metadata.get("structure_template", []) or [],
        clause_role_map=orchestrator_metadata.get("clause_role_map", {}) or {},
        jurisdiction_rules=orchestrator_metadata.get("jurisdiction_rules", {}) or {},
        compliance_policies=orchestrator_metadata.get("compliance_policies", {}) or {},
    )

    jurisdiction = routing.get("jurisdiction")
    compliance = kb_context.compliance_policies

    associated_policy_ids = []
    if document_type_id:
        associated_policy_ids = get_associated_policy_document_type_ids(document_type_id)
    search_document_ids = [document_type_id] if document_type_id else []
    search_document_ids.extend([pid for pid in associated_policy_ids if pid and pid != document_type_id])
    if not search_document_ids:
        search_document_ids = None

    # --- Phase 1: Semantic search ---
    top_k = settings.retrieval_top_k
    if query and len(query) > 200:
        top_k = min(top_k * 2, 40)

    ranked = vector_store.search(query, document_type_id=search_document_ids, top_k=top_k)
    semantic_ids = {c.clause_id for c, _ in ranked}

    # --- Phase 2: Candidate pool ---
    if full_template_mode:
        all_clauses = [
            clause
            for clause in vector_store.get_clauses_by_document_type(document_type_id)
            if _is_template_clause(clause, document_type_id)
        ]
        candidates = list(all_clauses)
        pool_source = "full_template"
    else:
        candidates = [c for c, _ in ranked if _is_template_clause(c, document_type_id)]
        pool_source = "semantic_only"

        # Always include mandatory role clauses even if low semantic score
        required_roles = set(mandatory_dependencies.get("required_roles", []) or [])
        if required_roles:
            all_clauses = [
                clause
                for clause in vector_store.get_clauses_by_document_type(document_type_id)
                if _is_template_clause(clause, document_type_id)
            ]
            for clause in all_clauses:
                roles = clause.metadata.get("roles", []) or []
                if any(r in required_roles for r in roles) and clause.clause_id not in semantic_ids:
                    candidates.append(clause)

        # If semantic search returned too few, expand with best matches above threshold
        if len(candidates) < min_semantic_results:
            all_clauses = [
                clause
                for clause in vector_store.get_clauses_by_document_type(document_type_id)
                if _is_template_clause(clause, document_type_id)
            ]
            for clause in sorted(all_clauses, key=lambda c: c.order_index):
                if clause.clause_id not in {c.clause_id for c in candidates}:
                    candidates.append(clause)
                if len(candidates) >= min_semantic_results:
                    break
            pool_source = "semantic_plus_mandatory"

    # Boost: include clauses matching collected requirement topics
    req_topics = set((collected_requirements or {}).get("topics", []))
    if req_topics:
        all_clauses = [
            clause
            for clause in vector_store.get_clauses_by_document_type(document_type_id)
            if _is_template_clause(clause, document_type_id)
        ]
        existing = {c.clause_id for c in candidates}
        for clause in all_clauses:
            tags = set(clause.metadata.get("topic_tags", []) or [])
            if tags & req_topics and clause.clause_id not in existing:
                candidates.append(clause)
                existing.add(clause.clause_id)
        pool_source = f"{pool_source}+topic_boost"

    # --- Phase 3: Metadata + rule filtering ---
    filtered: list[ClauseRecord] = []
    excluded: list[dict[str, Any]] = []

    for clause in candidates:
        reason = None
        if not matches_jurisdiction(clause, form_data, jurisdiction):
            reason = "jurisdiction_mismatch"
        elif not matches_compliance(clause, compliance):
            reason = "compliance_blocked"
        elif not should_include_optional(clause, form_data, routing):
            reason = "optional_excluded"

        if reason:
            excluded.append({"clause_id": clause.clause_id, "reason": reason})
            continue
        filtered.append(clause)

    # --- Phase 4: Conflict resolution ---
    filtered, conflicts = resolve_conflicts(filtered, form_data)

    # Score map for report
    score_map = {c.clause_id: s for c, s in ranked}

    retrieval_report = {
        "pool_source": pool_source,
        "query_length": len(query),
        "semantic_hits": len(ranked),
        "candidates_before_filter": len(candidates),
        "retrieved_count": len(filtered),
        "excluded": excluded,
        "conflicts_detected": detect_conflicts(filtered),
        "conflicts_resolved": conflicts,
        "full_template_mode": full_template_mode,
        "top_scores": [
            {"clause_id": c.clause_id, "score": round(score_map.get(c.clause_id, 0.0), 4)}
            for c in filtered[:10]
        ],
    }

    logger.info(
        "retrieval_engine_complete",
        document_type_id=document_type_id,
        retrieved=len(filtered),
        excluded=len(excluded),
        semantic_hits=len(ranked),
    )

    return RetrievalResult(
        clauses=filtered,
        ranked_clauses=ranked,
        kb_context=kb_context,
        retrieval_report=retrieval_report,
    )
