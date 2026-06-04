"""JSON metadata persistence for document types and jobs."""

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.core.config import Settings, get_settings
from app.core.logging_config import get_logger
from app.models.schemas import DocumentTypeMetadata, JobStatusResponse, PlaceholderField, WorkflowStatus

logger = get_logger(__name__)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class MetadataStore:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or get_settings()
        self.settings.ensure_directories()

    def _doc_type_path(self, document_type_id: str) -> Path:
        return self.settings.metadata_dir / "document_types" / f"{document_type_id}.json"

    def _job_path(self, job_id: str) -> Path:
        return self.settings.metadata_dir / "jobs" / f"{job_id}.json"

    def save_document_type(self, metadata: DocumentTypeMetadata) -> DocumentTypeMetadata:
        path = self._doc_type_path(metadata.document_type_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        now = _utcnow()
        if not metadata.created_at:
            metadata.created_at = now
        metadata.updated_at = now
        path.write_text(metadata.model_dump_json(indent=2), encoding="utf-8")
        logger.info("document_type_saved", document_type_id=metadata.document_type_id)
        return metadata

    def get_document_type(self, document_type_id: str) -> DocumentTypeMetadata | None:
        path = self._doc_type_path(document_type_id)
        if not path.exists():
            return None
        return DocumentTypeMetadata.model_validate_json(path.read_text(encoding="utf-8"))

    def list_document_types(self) -> list[DocumentTypeMetadata]:
        base = self.settings.metadata_dir / "document_types"
        if not base.exists():
            return []
        types: list[DocumentTypeMetadata] = []
        for path in base.glob("*.json"):
            try:
                types.append(DocumentTypeMetadata.model_validate_json(path.read_text(encoding="utf-8")))
            except Exception as exc:
                logger.warning("document_type_load_failed", path=str(path), error=str(exc))
        return sorted(types, key=lambda d: d.display_name)

    def delete_document_type(self, document_type_id: str) -> bool:
        path = self._doc_type_path(document_type_id)
        if path.exists():
            path.unlink()
            return True
        return False

    def create_job(
        self,
        document_type_id: str,
        form_data: dict[str, Any],
        metadata: dict[str, Any] | None = None,
    ) -> str:
        job_id = str(uuid4())
        job = JobStatusResponse(
            job_id=job_id,
            status=WorkflowStatus.INITIALIZED,
            document_type_id=document_type_id,
            form_data=form_data,
            created_at=_utcnow(),
            updated_at=_utcnow(),
        )
        if metadata:
            job.validation_report = {"request_metadata": metadata}
        self._save_job(job)
        return job_id

    def get_job(self, job_id: str) -> JobStatusResponse | None:
        path = self._job_path(job_id)
        if not path.exists():
            return None
        return JobStatusResponse.model_validate_json(path.read_text(encoding="utf-8"))

    def update_job(self, job_id: str, **updates: Any) -> JobStatusResponse:
        job = self.get_job(job_id)
        if not job:
            raise ValueError(f"Job not found: {job_id}")
        data = job.model_dump()
        data.update(updates)
        data["updated_at"] = _utcnow()
        updated = JobStatusResponse.model_validate(data)
        self._save_job(updated)
        return updated

    def _save_job(self, job: JobStatusResponse) -> None:
        path = self._job_path(job.job_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(job.model_dump_json(indent=2), encoding="utf-8")

    def merge_placeholders(
        self,
        document_type_id: str,
        new_placeholders: list[str],
        display_name: str | None = None,
    ) -> DocumentTypeMetadata:
        existing = self.get_document_type(document_type_id)
        from app.services.placeholder_engine import build_schema_from_placeholders

        if existing:
            all_names = sorted(set(p.name for p in existing.placeholders) | set(new_placeholders))
            fields = build_schema_from_placeholders(all_names, existing.metadata)
            existing.placeholders = fields
            existing.clause_count = existing.clause_count
            if display_name:
                existing.display_name = display_name
            return self.save_document_type(existing)

        fields = build_schema_from_placeholders(new_placeholders)
        meta = DocumentTypeMetadata(
            document_type_id=document_type_id,
            display_name=display_name or document_type_id,
            placeholders=fields,
            clause_count=0,
        )
        return self.save_document_type(meta)


_metadata_store: MetadataStore | None = None


def get_metadata_store() -> MetadataStore:
    global _metadata_store
    if _metadata_store is None:
        _metadata_store = MetadataStore()
    return _metadata_store
