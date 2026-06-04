"""Review Agent - human-in-the-loop gate."""

from app.agents.state import ContractWorkflowState
from app.core.logging_config import get_logger
from app.models.schemas import WorkflowStatus
from app.services.metadata_store import get_metadata_store

logger = get_logger(__name__)


def review_node(state: ContractWorkflowState) -> ContractWorkflowState:
    """Prepare document for human review - pause workflow."""
    job_id = state.get("job_id", "")

    logger.info("review_agent_start", job_id=job_id)

    store = get_metadata_store()
    store.update_job(job_id, status=WorkflowStatus.PENDING_REVIEW)

    return {
        **state,
        "status": WorkflowStatus.PENDING_REVIEW,
        "requires_human_review": True,
        "error": None,
    }


def human_review_gate(state: ContractWorkflowState) -> str:
    """Route based on human approval status."""
    if state.get("reviewer_approved") is True:
        return "approved"
    if state.get("reviewer_approved") is False:
        return "rejected"
    return "pending"


def apply_human_decision(
    job_id: str,
    approved: bool,
    edited_text: str | None = None,
    notes: str | None = None,
) -> ContractWorkflowState:
    store = get_metadata_store()
    job = store.get_job(job_id)
    if not job:
        raise ValueError(f"Job not found: {job_id}")

    status = WorkflowStatus.APPROVED if approved else WorkflowStatus.REJECTED
    updates: dict = {
        "status": status,
        "reviewer_notes": notes,
    }
    if edited_text:
        updates["draft_text"] = edited_text

    store.update_job(job_id, **updates)

    return {
        "job_id": job_id,
        "document_type_id": job.document_type_id,
        "form_data": job.form_data,
        "draft_text": edited_text or job.draft_text,
        "retrieved_clauses": job.original_clauses,
        "original_clause_text": "\n\n".join(c.content for c in job.original_clauses),
        "status": status,
        "reviewer_approved": approved,
        "edited_text": edited_text,
        "reviewer_notes": notes,
        "validation_report": job.validation_report,
        "assembly_report": (job.validation_report or {}).get("assembly_report", {}),
        "requires_human_review": False,
    }
