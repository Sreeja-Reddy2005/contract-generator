"""Contract generation, review, and export endpoints."""

import time
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse

from app.agents.graph import resume_after_review, run_generation_pipeline
from app.api.deps import get_current_user
from app.core.logging_config import get_logger
from app.core.monitoring import GENERATION_COUNT, GENERATION_LATENCY
from app.models.schemas import (
    ExportRequest,
    ExportResponse,
    GenerateContractRequest,
    GenerateContractResponse,
    JobStatusResponse,
    ReviewDecisionRequest,
    ReviewDecisionResponse,
    WorkflowStatus,
)
from app.services.metadata_store import get_metadata_store
from app.services.placeholder_engine import (
    build_schema_from_clauses,
    detect_placeholders,
    is_valid_placeholder_name,
    normalize_placeholder_name,
)
from app.services.vector_store import get_vector_store
from app.services.placement_feedback import record_review_feedback
from app.services.template_matcher import best_match

logger = get_logger(__name__)
router = APIRouter(prefix="/contracts", tags=["contracts"])


def _resolve_document_type(request: GenerateContractRequest) -> str:
    if request.document_type_id:
        return request.document_type_id

    bd = request.basic_details
    if not bd:
        raise HTTPException(
            status_code=400,
            detail="Provide document_type_id or basic_details for template matching",
        )

    match = best_match(
        category=bd.category,
        intent=bd.intent,
        contract_name=bd.contract_name,
    )
    if not match:
        raise HTTPException(status_code=404, detail="No matching template found in knowledge base")
    return match["document_type_id"]


def _missing_required_placeholders(doc, form_data: dict) -> list[str]:
    values = {
        normalize_placeholder_name(str(key)): value
        for key, value in form_data.items()
        if value is not None and str(value).strip() != ""
    }
    missing: list[str] = []
    clauses = get_vector_store().get_clauses_by_document_type(doc.document_type_id)
    fields = build_schema_from_clauses(clauses, doc.metadata) if clauses else doc.placeholders
    for field in fields:
        if field.default_value and normalize_placeholder_name(field.name) not in values:
            form_data[field.name] = field.default_value
            values[normalize_placeholder_name(field.name)] = field.default_value
        if field.required and normalize_placeholder_name(field.name) not in values:
            missing.append(field.name)
    return sorted(set(missing))


@router.post("/generate", response_model=GenerateContractResponse)
async def generate_contract(
    request: GenerateContractRequest,
    user: dict = Depends(get_current_user),
):
    store = get_metadata_store()
    document_type_id = _resolve_document_type(request)

    doc = store.get_document_type(document_type_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document type not found")

    form_data = dict(request.form_data or {})
    if request.basic_details:
        form_data["basic_details"] = request.basic_details.model_dump(exclude_none=True)
        if request.basic_details.jurisdiction and "governing_law_state" not in form_data:
            form_data["governing_law_state"] = request.basic_details.jurisdiction

    missing_required = _missing_required_placeholders(doc, form_data)
    if missing_required:
        raise HTTPException(
            status_code=400,
            detail={
                "message": "Required placeholders are missing",
                "missing_placeholders": missing_required,
            },
        )

    job_id = store.create_job(
        document_type_id,
        form_data,
        request.metadata,
    )

    start = time.perf_counter()
    try:
        result = await run_generation_pipeline(
            job_id=job_id,
            document_type_id=document_type_id,
            form_data=form_data,
            retrieval_query=request.retrieval_query,
            requirements_text=request.requirements_text,
            basic_details=request.basic_details.model_dump(exclude_none=True) if request.basic_details else {},
            metadata={
                **request.metadata,
                "user_id": user.get("user_id"),
                "matched_template": {
                    "document_type_id": document_type_id,
                    "display_name": doc.display_name,
                },
            },
        )
        GENERATION_COUNT.labels(
            document_type=request.document_type_id or document_type_id,
            status="success",
        ).inc()

        unresolved = detect_placeholders(result.get("draft_text") or "")
        status = result.get("status", WorkflowStatus.PENDING_REVIEW)
        requires_review = status == WorkflowStatus.PENDING_REVIEW

        return GenerateContractResponse(
            job_id=job_id,
            status=status,
            document_type_id=document_type_id,
            draft_text=result.get("draft_text"),
            retrieved_clauses=result.get("retrieved_clauses", []),
            drafting_plan=result.get("drafting_plan"),
            assembly_report=result.get("assembly_report"),
            retrieval_report=result.get("retrieval_report"),
            collected_requirements=result.get("collected_requirements"),
            validation_report=result.get("validation_report"),
            placeholders_filled=result.get("placeholders_filled", {}),
            placeholders_missing=sorted(
                {
                    item
                    for item in result.get("placeholders_missing", []) + unresolved
                    if is_valid_placeholder_name(str(item))
                }
            ),
            requires_review=requires_review,
        )
    except Exception as exc:
        GENERATION_COUNT.labels(
            document_type=request.document_type_id or document_type_id,
            status="error",
        ).inc()
        store.update_job(job_id, status=WorkflowStatus.FAILED, error=str(exc))
        logger.error("generation_failed", job_id=job_id, error=str(exc))
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        GENERATION_LATENCY.observe(time.perf_counter() - start)


@router.get("/jobs/{job_id}", response_model=JobStatusResponse)
async def get_job_status(
    job_id: str,
    _user: dict = Depends(get_current_user),
):
    store = get_metadata_store()
    job = store.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@router.post("/review", response_model=ReviewDecisionResponse)
async def submit_review(
    request: ReviewDecisionRequest,
    _user: dict = Depends(get_current_user),
):
    store = get_metadata_store()
    job = store.get_job(request.job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    if job.status not in (WorkflowStatus.PENDING_REVIEW, WorkflowStatus.VALIDATED):
        raise HTTPException(status_code=400, detail=f"Job not in reviewable state: {job.status}")

    try:
        result = await resume_after_review(
            job_id=request.job_id,
            approved=request.approved,
            edited_text=request.edited_text,
            notes=request.reviewer_notes,
        )
        record_review_feedback(
            job_id=request.job_id,
            approved=request.approved,
            edited_text=request.edited_text,
            notes=request.reviewer_notes,
        )
        status = result.get("status", WorkflowStatus.REJECTED)
        downloads: list[dict[str, str]] = []
        validation_report = result.get("validation_report")
        if request.approved:
            from app.agents.nodes.export_node import export_node

            export_results = []
            for fmt in ("docx", "pdf"):
                export_state = {
                    "job_id": request.job_id,
                    "draft_text": result.get("draft_text"),
                    "edited_text": result.get("edited_text") or result.get("draft_text"),
                    "reviewer_approved": True,
                    "export_format": fmt,
                    "assembly_report": validation_report.get("assembly_report", {}) if validation_report else {},
                    "metadata": {"branding": {}},
                }
                exported = export_node(export_state)
                if exported.get("error"):
                    raise HTTPException(
                        status_code=400,
                        detail={
                            "message": exported["error"],
                            "validation_report": exported.get("validation_report"),
                        },
                    )
                export_results.append(exported)
                export_path = Path(exported["export_path"])
                downloads.append(
                    {
                        "format": fmt,
                        "download_url": f"/api/v1/contracts/download/{request.job_id}?format={fmt}",
                        "filename": exported.get("metadata", {}).get("export_filename", export_path.name),
                    }
                )
            status = export_results[-1].get("status", status) if export_results else status
            audit = {
                "approved": True,
                "reviewer_notes": request.reviewer_notes,
                "downloads": downloads,
                "requirement_traceability": (validation_report or {}).get("assembly_report", {}).get("requirement_resolution", {}),
                "resolution_evidence": (validation_report or {}).get("assembly_report", {}).get("requirement_resolution", {}).get("requirements", []),
            }
            current = store.get_job(request.job_id)
            merged_validation = {**((current.validation_report if current else None) or {}), "approval_audit": audit}
            store.update_job(request.job_id, validation_report=merged_validation)
        return ReviewDecisionResponse(
            job_id=request.job_id,
            status=status,
            message="Approved and ready for export" if request.approved else "Rejected",
            downloads=downloads,
            validation_report=validation_report,
        )
    except Exception as exc:
        logger.error("review_failed", job_id=request.job_id, error=str(exc))
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/export", response_model=ExportResponse)
async def export_contract(
    request: ExportRequest,
    _user: dict = Depends(get_current_user),
):
    from app.agents.nodes.export_node import export_node

    store = get_metadata_store()
    job = store.get_job(request.job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    if job.status not in (WorkflowStatus.APPROVED, WorkflowStatus.EXPORTED):
        raise HTTPException(status_code=400, detail="Job must be approved before export")

    state = {
        "job_id": request.job_id,
        "draft_text": job.draft_text,
        "edited_text": job.draft_text,
        "reviewer_approved": True,
        "export_format": request.format,
        "metadata": {"branding": request.branding},
    }

    result = export_node(state)
    if result.get("error"):
        raise HTTPException(status_code=500, detail=result["error"])

    export_path = Path(result["export_path"])
    filename = result.get("metadata", {}).get("export_filename", export_path.name)

    return ExportResponse(
        job_id=request.job_id,
        format=request.format,
        download_url=f"/api/v1/contracts/download/{request.job_id}",
        filename=filename,
    )


@router.get("/download/{job_id}")
async def download_export(
    job_id: str,
    format: str | None = None,
    _user: dict = Depends(get_current_user),
):
    from app.core.config import get_settings

    settings = get_settings()
    exports = list(settings.exports_dir.glob(f"contract_{job_id[:8]}_*"))
    if format:
        wanted_suffix = f".{format.lower().lstrip('.')}"
        exports = [path for path in exports if path.suffix.lower() == wanted_suffix]
    if not exports:
        raise HTTPException(status_code=404, detail="Export file not found")

    latest = max(exports, key=lambda p: p.stat().st_mtime)
    media = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    if latest.suffix == ".pdf":
        media = "application/pdf"

    return FileResponse(latest, media_type=media, filename=latest.name)
