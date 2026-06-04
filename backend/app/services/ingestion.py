"""Generic ingestion pipeline for any DOCX/PDF template."""

import re
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.core.logging_config import get_logger
from app.models.schemas import DocumentTypeMetadata, IngestDocumentResponse
from app.services.clause_metadata_enricher import build_document_structure, enrich_clause
from app.services.document_parser import extract_clauses, extract_text_from_file
from app.services.metadata_store import get_metadata_store
from app.services.placeholder_engine import build_schema_from_placeholders, detect_placeholders
from app.services.vector_store import get_vector_store

logger = get_logger(__name__)


def _slugify(name: str) -> str:
    slug = re.sub(r"[^\w\s-]", "", name.lower())
    slug = re.sub(r"[\s_-]+", "-", slug).strip("-")
    return slug or str(uuid4())[:8]


class IngestionService:
    def ingest_file(
        self,
        file_path: Path,
        document_type_id: str | None = None,
        display_name: str | None = None,
        description: str | None = None,
        category: str | None = None,
        metadata: dict[str, Any] | None = None,
        policy_file_paths: list[Path] | None = None,
        replace_existing: bool = True,
    ) -> IngestDocumentResponse:
        metadata = metadata or {}
        policy_document_ids: list[str] = []

        if policy_file_paths:
            for policy_path in policy_file_paths:
                policy_meta = self.ingest_policy_file(
                    policy_path,
                    document_type_id=None,
                    display_name=None,
                    description=f"Policy document associated with {display_name or file_path.stem}",
                    category="policy",
                    metadata={"policy_source_file": policy_path.name},
                    replace_existing=replace_existing,
                )
                policy_document_ids.append(policy_meta.document_type_id)

        raw_text = extract_text_from_file(file_path)
        clauses = extract_clauses(raw_text, metadata)

        if not clauses:
            raise ValueError("No clauses could be extracted from the document")

        clauses = [enrich_clause(c, metadata) for c in clauses]
        structure_template = build_document_structure(clauses)

        doc_id = document_type_id or _slugify(display_name or file_path.stem)
        display = display_name or file_path.stem.replace("_", " ").title()

        all_placeholders: set[str] = set()
        required_placeholders: set[str] = set()
        optional_placeholders: set[str] = set()
        for clause in clauses:
            clause_placeholders = set(clause.get("placeholders", []))
            clause_placeholders.update(detect_placeholders(clause["content"]))
            all_placeholders.update(clause_placeholders)
            if clause.get("metadata", {}).get("is_optional"):
                optional_placeholders.update(clause_placeholders)
            else:
                required_placeholders.update(clause_placeholders)

        store = get_metadata_store()
        vector_store = get_vector_store()

        if replace_existing:
            vector_store.delete_by_document_type(doc_id)

        indexed = vector_store.add_clauses(doc_id, clauses, metadata={
            "source_file": file_path.name,
            "category": category,
            "document_role": "template",
            **metadata,
        })

        field_metadata = dict(metadata)
        field_overrides = dict(field_metadata.get("field_overrides", {}))
        for placeholder in optional_placeholders - required_placeholders:
            override = dict(field_overrides.get(placeholder, {}))
            override.setdefault("required", False)
            field_overrides[placeholder] = override
        field_metadata["field_overrides"] = field_overrides
        fields = build_schema_from_placeholders(sorted(all_placeholders), field_metadata)
        doc_meta = DocumentTypeMetadata(
            document_type_id=doc_id,
            display_name=display,
            description=description,
            category=category,
            placeholders=fields,
            clause_count=len(indexed),
            metadata={
                "source_file": file_path.name,
                "ingestion_metadata": metadata,
                "structure_template": structure_template,
                "drafting_standards": metadata.get(
                    "drafting_standards",
                    "Preserve approved legal wording. Follow standard corporate agreement "
                    "structure and compliance standards from ingested reference document.",
                ),
                "document_role": "template",
                "associated_policy_document_type_ids": policy_document_ids,
                "required_placeholders": sorted(required_placeholders),
                "optional_placeholders": sorted(optional_placeholders),
            },
        )
        store.save_document_type(doc_meta)

        logger.info(
            "ingestion_complete",
            document_type_id=doc_id,
            clauses=len(indexed),
            placeholders=len(all_placeholders),
        )

        return IngestDocumentResponse(
            document_type_id=doc_id,
            display_name=display,
            clauses_extracted=len(indexed),
            placeholders_detected=sorted(all_placeholders),
            message=f"Successfully ingested {len(indexed)} clauses with {len(all_placeholders)} placeholders",
        )

    def ingest_policy_file(
        self,
        file_path: Path,
        document_type_id: str | None = None,
        display_name: str | None = None,
        description: str | None = None,
        category: str | None = None,
        metadata: dict[str, Any] | None = None,
        replace_existing: bool = True,
    ) -> DocumentTypeMetadata:
        metadata = metadata or {}
        raw_text = extract_text_from_file(file_path)
        from app.services.document_graph import _extract_policy_clauses

        clauses = _extract_policy_clauses(
            raw_text,
            file_path.name,
            agreement_type=str(metadata.get("agreement_type") or metadata.get("catalog_category") or ""),
            version=str(metadata.get("version") or "1.0.0"),
            last_updated=str(metadata.get("last_updated") or ""),
        ) or extract_clauses(raw_text, metadata)

        if not clauses:
            raise ValueError("No clauses could be extracted from the policy document")

        doc_id = document_type_id or _slugify(display_name or file_path.stem)
        display = display_name or file_path.stem.replace("_", " ").title()
        category = category or "policy"
        clauses = [enrich_clause(c, metadata) for c in clauses]
        for index, clause in enumerate(clauses):
            clause_metadata = dict(clause.get("metadata", {}))
            clause_metadata.update({
                "policy_id": f"{doc_id}:{index + 1}",
                "version": str(metadata.get("version") or "1.0.0"),
                "last_updated": str(metadata.get("last_updated") or ""),
                "source_document": "policy",
                "document_role": "policy",
            })
            clause["metadata"] = clause_metadata

        all_placeholders: set[str] = set()
        for clause in clauses:
            all_placeholders.update(clause.get("placeholders", []))
            all_placeholders.update(detect_placeholders(clause["content"]))

        store = get_metadata_store()
        vector_store = get_vector_store()

        if replace_existing:
            vector_store.delete_by_document_type(doc_id)

        indexed = vector_store.add_clauses(doc_id, clauses, metadata={
            "source_file": file_path.name,
            "category": category,
            "source_document": "policy",
            "document_role": "policy",
            **metadata,
        })

        fields = build_schema_from_placeholders(sorted(all_placeholders), metadata)
        doc_meta = DocumentTypeMetadata(
            document_type_id=doc_id,
            display_name=display,
            description=description,
            category=category,
            placeholders=fields,
            clause_count=len(indexed),
            metadata={
                "source_file": file_path.name,
                "ingestion_metadata": metadata,
                "document_role": "policy",
                "policy_template_source": document_type_id,
            },
        )
        store.save_document_type(doc_meta)
        return doc_meta


_ingestion_service: IngestionService | None = None


def get_ingestion_service() -> IngestionService:
    global _ingestion_service
    if _ingestion_service is None:
        _ingestion_service = IngestionService()
    return _ingestion_service
