"""Retriever Agent — production RAG retrieval engine (never generates legal text)."""

from app.agents.state import ContractWorkflowState
from app.core.logging_config import get_logger
from app.models.schemas import WorkflowStatus
from app.services.metadata_store import get_metadata_store
from app.services.retrieval_engine import retrieve_approved_clauses
from app.services.document_graph import semantic_match_existing_clause

logger = get_logger(__name__)


def retrieval_node(state: ContractWorkflowState) -> ContractWorkflowState:
    """
    Legal knowledge retrieval engine:
    - Semantic similarity (FAISS + OpenAI embeddings)
    - Metadata filtering (jurisdiction, compliance, optional)
    - Rule-based filtering
    - Clause dependency injection
    - Conflict detection/resolution
    - Returns KB context (drafting standards, structure template)
    """
    job_id = state.get("job_id", "")
    document_type_id = state.get("document_type_id", "")
    query = state.get("retrieval_query", document_type_id)
    form_data = state.get("form_data", {}) or {}
    routing = state.get("routing", {}) or {}
    mandatory_dependencies = state.get("mandatory_dependencies", {}) or {}
    orchestrator_metadata = state.get("metadata", {}) or {}

    logger.info("retrieval_agent_start", job_id=job_id, query_preview=query[:250])

    result = retrieve_approved_clauses(
        document_type_id=document_type_id,
        query=query,
        form_data=form_data,
        orchestrator_metadata=orchestrator_metadata,
        routing=routing,
        mandatory_dependencies=mandatory_dependencies,
        collected_requirements=state.get("collected_requirements"),
    )

    if not result.clauses:
        return {
            **state,
            "status": WorkflowStatus.FAILED,
            "error": "No approved clauses matched retrieval criteria. "
            "Upload more templates or broaden requirements.",
        }

    original_text = "\n\n---\n\n".join(
        f"[{c.section_title or f'Clause {c.order_index}'}]\n{c.content}"
        for c in sorted(result.clauses, key=lambda x: x.order_index)
    )

    kb_context_dict = {
        "drafting_standards": result.kb_context.drafting_standards,
        "structure_template": result.kb_context.structure_template,
        "clause_role_map": result.kb_context.clause_role_map,
        "jurisdiction_rules": result.kb_context.jurisdiction_rules,
        "compliance_policies": result.kb_context.compliance_policies,
    }

    metadata_store = get_metadata_store()
    existing_job = metadata_store.get_job(job_id)
    merged_validation = dict(existing_job.validation_report or {}) if existing_job else {}
    merged_validation["retrieval"] = result.retrieval_report
    metadata_store.update_job(
        job_id,
        status=WorkflowStatus.RETRIEVED,
        original_clauses=result.clauses,
        validation_report=merged_validation,
    )

    logger.info(
        "retrieval_agent_complete",
        job_id=job_id,
        retrieved=len(result.clauses),
        semantic_hits=result.retrieval_report.get("semantic_hits"),
        excluded=len(result.retrieval_report.get("excluded", [])),
    )

    return {
        **state,
        "status": WorkflowStatus.RETRIEVED,
        "candidate_clauses": result.clauses,
        "retrieved_clauses": result.clauses,
        "original_clause_text": original_text,
        "retrieval_report": result.retrieval_report,
        "kb_context": kb_context_dict,
        "routing": routing,
        "metadata": {
            **orchestrator_metadata,
            **kb_context_dict,
            "retrieval_report": result.retrieval_report,
        },
        "error": None,
    }
