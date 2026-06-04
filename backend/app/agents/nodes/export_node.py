"""Export Agent - generates DOCX/PDF after approval."""

from app.agents.state import ContractWorkflowState
from app.core.logging_config import get_logger
from app.models.schemas import WorkflowStatus
from app.services.export_service import get_export_service
from app.services.final_generation_validator import validate_final_generation
from app.services.metadata_store import get_metadata_store

logger = get_logger(__name__)


def export_node(state: ContractWorkflowState) -> ContractWorkflowState:
    job_id = state.get("job_id", "")
    draft = state.get("edited_text") or state.get("draft_text", "")
    fmt = state.get("export_format", "docx")
    branding = state.get("metadata", {}).get("branding", {})

    if not draft:
        return {**state, "status": WorkflowStatus.FAILED, "error": "No draft text to export"}

    if state.get("reviewer_approved") is not True:
        return {
            **state,
            "status": WorkflowStatus.FAILED,
            "error": "Document must be approved before export",
        }

    logger.info("export_agent_start", job_id=job_id, format=fmt)
    store = get_metadata_store()
    job = store.get_job(job_id) if job_id else None
    validation_report = job.validation_report if job else {}
    assembly_report = (validation_report or {}).get("assembly_report") or state.get("assembly_report") or {}
    final_validation = validate_final_generation(draft, assembly_report)
    if not final_validation.get("passed"):
        merged_validation = {**(validation_report or {}), "final_generation_validation": final_validation}
        if job_id:
            store.update_job(
                job_id,
                status=WorkflowStatus.FAILED_VALIDATION,
                validation_report=merged_validation,
                error="Final generation validation failed",
            )
        return {
            **state,
            "status": WorkflowStatus.FAILED_VALIDATION,
            "validation_report": merged_validation,
            "error": "Final generation validation failed",
        }

    export_service = get_export_service()
    path, filename = export_service.export(draft, job_id, fmt, branding)

    store.update_job(job_id, status=WorkflowStatus.EXPORTED)

    return {
        **state,
        "status": WorkflowStatus.EXPORTED,
        "export_path": str(path),
        "metadata": {**state.get("metadata", {}), "export_filename": filename},
        "error": None,
    }
