"""Requirement Collector Agent — gathers and structures NL business requirements."""

from app.agents.state import ContractWorkflowState
from app.core.logging_config import get_logger
from app.models.schemas import WorkflowStatus
from app.services.metadata_store import get_metadata_store
from app.services.requirement_collector import build_requirements_query, collect_requirements

logger = get_logger(__name__)


def requirement_collector_node(state: ContractWorkflowState) -> ContractWorkflowState:
    job_id = state.get("job_id", "")
    requirements_text = state.get("requirements_text", "") or ""
    form_data = state.get("form_data", {}) or {}
    basic_details = state.get("basic_details", {}) or form_data.get("basic_details", {}) or {}

    # Also accept requirements from form if pasted there
    if not requirements_text:
        requirements_text = str(
            form_data.get("requirements_text")
            or form_data.get("business_requirements")
            or ""
        )

    logger.info("requirement_collector_start", job_id=job_id, text_len=len(requirements_text))

    collected = collect_requirements(
        requirements_text=requirements_text,
        basic_details=basic_details if isinstance(basic_details, dict) else {},
        use_llm=True,
    )

    base_query = state.get("retrieval_query", "")
    enriched_query = build_requirements_query(base_query, collected)

    store = get_metadata_store()
    job = store.get_job(job_id)
    merged_validation = dict(job.validation_report or {}) if job else {}
    merged_validation["collected_requirements"] = collected

    store.update_job(job_id, validation_report=merged_validation)

    logger.info(
        "requirement_collector_complete",
        job_id=job_id,
        topics=collected.get("topics"),
        method=collected.get("collection_method"),
    )

    return {
        **state,
        "status": WorkflowStatus.INITIALIZED,
        "requirements_text": requirements_text,
        "collected_requirements": collected,
        "retrieval_query": enriched_query,
        "metadata": {
            **state.get("metadata", {}),
            "collected_requirements": collected,
        },
        "error": None,
    }
