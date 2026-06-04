"""Template ingestion endpoints."""

from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from app.api.deps import get_current_user
from app.core.config import Settings, get_settings
from app.core.logging_config import get_logger
from app.core.monitoring import INGESTION_COUNT
from app.models.schemas import IngestDocumentResponse
from app.services.ingestion import get_ingestion_service

logger = get_logger(__name__)
router = APIRouter(prefix="/ingest", tags=["ingestion"])

ALLOWED_EXTENSIONS = {".docx", ".pdf", ".txt", ".md"}


@router.post("", response_model=IngestDocumentResponse)
async def ingest_document(
    file: UploadFile = File(...),
    policy_files: list[UploadFile] | None = File(None),
    document_type_id: str | None = Form(None),
    display_name: str | None = Form(None),
    description: str | None = Form(None),
    category: str | None = Form(None),
    _user: dict = Depends(get_current_user),
    settings: Settings = Depends(get_settings),
):
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported format. Allowed: {', '.join(ALLOWED_EXTENSIONS)}",
        )

    settings.ensure_directories()
    save_path = settings.uploads_dir / f"{uuid4()}{suffix}"
    policy_paths: list[Path] = []

    try:
        content = await file.read()
        save_path.write_bytes(content)

        if policy_files:
            for policy_file in policy_files:
                policy_suffix = Path(policy_file.filename or "").suffix.lower()
                if policy_suffix not in ALLOWED_EXTENSIONS:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Unsupported policy file format. Allowed: {', '.join(ALLOWED_EXTENSIONS)}",
                    )
                policy_path = settings.uploads_dir / f"{uuid4()}_{policy_file.filename}"
                policy_paths.append(policy_path)
                policy_content = await policy_file.read()
                policy_path.write_bytes(policy_content)

        service = get_ingestion_service()
        result = service.ingest_file(
            save_path,
            document_type_id=document_type_id,
            display_name=display_name,
            description=description,
            category=category,
            policy_file_paths=policy_paths or None,
        )
        INGESTION_COUNT.labels(format=suffix, status="success").inc()
        return result
    except HTTPException:
        raise
    except Exception as exc:
        INGESTION_COUNT.labels(format=suffix, status="error").inc()
        logger.error("ingestion_failed", error=str(exc))
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        if save_path.exists():
            save_path.unlink(missing_ok=True)
        for policy_path in policy_paths:
            if policy_path.exists():
                policy_path.unlink(missing_ok=True)
