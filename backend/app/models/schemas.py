"""Pydantic schemas - metadata-driven, no hardcoded contract types."""

from datetime import datetime
from enum import Enum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class WorkflowStatus(str, Enum):
    INITIALIZED = "initialized"
    RETRIEVED = "retrieved"
    DRAFTED = "drafted"
    VALIDATED = "validated"
    FAILED_VALIDATION = "failed_validation"
    PENDING_REVIEW = "pending_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPORTED = "exported"
    FAILED = "failed"


class PlaceholderField(BaseModel):
    name: str
    label: str | None = None
    field_type: str = "text"
    required: bool = True
    default_value: str | None = None
    description: str | None = None


class DocumentTypeMetadata(BaseModel):
    document_type_id: str
    display_name: str
    description: str | None = None
    category: str | None = None
    placeholders: list[PlaceholderField] = Field(default_factory=list)
    clause_count: int = 0
    created_at: datetime | None = None
    updated_at: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class ClauseRecord(BaseModel):
    clause_id: str
    document_type_id: str
    section_title: str | None = None
    content: str
    placeholders: list[str] = Field(default_factory=list)
    order_index: int = 0
    metadata: dict[str, Any] = Field(default_factory=dict)


class IngestDocumentRequest(BaseModel):
    document_type_id: str | None = None
    display_name: str | None = None
    description: str | None = None
    category: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class IngestDocumentResponse(BaseModel):
    document_type_id: str
    display_name: str
    clauses_extracted: int
    placeholders_detected: list[str]
    message: str


class BasicDetails(BaseModel):
    contract_name: str | None = None
    category: str | None = None
    intent: str | None = None
    party_a_role: str | None = None
    party_b_role: str | None = None
    approval_workflow: str | None = None
    timezone: str | None = None
    jurisdiction: str | None = None


class MatchTemplateRequest(BaseModel):
    category: str | None = None
    intent: str | None = None
    contract_name: str | None = None
    limit: int = 5


class MatchTemplateResponse(BaseModel):
    best_match: dict[str, Any] | None = None
    alternatives: list[dict[str, Any]] = Field(default_factory=list)
    total: int = 0


class CatalogResponse(BaseModel):
    categories: list[dict[str, Any]] = Field(default_factory=list)
    intents: list[dict[str, Any]] = Field(default_factory=list)
    party_roles: list[str] = Field(default_factory=list)
    requirement_topics: list[dict[str, Any]] = Field(default_factory=list)


class ContextualPartyRolesResponse(BaseModel):
    party_a_roles: list[str] = Field(default_factory=list)
    party_b_roles: list[str] = Field(default_factory=list)


class GenerateContractRequest(BaseModel):
    document_type_id: str | None = None
    basic_details: BasicDetails | None = None
    form_data: dict[str, Any] = Field(default_factory=dict)
    requirements_text: str | None = Field(
        None,
        description="Natural language business requirements (e.g. utilities, pet policy, tax)",
    )
    retrieval_query: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class GenerateContractResponse(BaseModel):
    job_id: str
    status: WorkflowStatus
    document_type_id: str
    draft_text: str | None = None
    retrieved_clauses: list[ClauseRecord] = Field(default_factory=list)
    drafting_plan: dict[str, Any] | None = None
    assembly_report: dict[str, Any] | None = None
    retrieval_report: dict[str, Any] | None = None
    collected_requirements: dict[str, Any] | None = None
    validation_report: dict[str, Any] | None = None
    placeholders_filled: dict[str, str] = Field(default_factory=dict)
    placeholders_missing: list[str] = Field(default_factory=list)
    requires_review: bool = True


class ReviewDecisionRequest(BaseModel):
    job_id: str
    approved: bool
    edited_text: str | None = None
    reviewer_notes: str | None = None


class ReviewDecisionResponse(BaseModel):
    job_id: str
    status: WorkflowStatus
    message: str
    downloads: list[dict[str, str]] = Field(default_factory=list)
    validation_report: dict[str, Any] | None = None


class ExportRequest(BaseModel):
    job_id: str
    format: str = "docx"
    branding: dict[str, Any] = Field(default_factory=dict)


class ExportResponse(BaseModel):
    job_id: str
    format: str
    download_url: str
    filename: str


class JobStatusResponse(BaseModel):
    job_id: str
    status: WorkflowStatus
    document_type_id: str
    form_data: dict[str, Any] = Field(default_factory=dict)
    draft_text: str | None = None
    original_clauses: list[ClauseRecord] = Field(default_factory=list)
    validation_report: dict[str, Any] | None = None
    placeholders_filled: dict[str, Any] = Field(default_factory=dict)
    placeholders_missing: list[str] = Field(default_factory=list)
    reviewer_notes: str | None = None
    # Orchestration snapshot (central shared memory persisted per job)
    routing: dict[str, Any] | None = None
    mandatory_dependencies: dict[str, Any] | None = None
    workspace: dict[str, Any] | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    error: str | None = None


class DocumentTypeListResponse(BaseModel):
    document_types: list[DocumentTypeMetadata]
    total: int


class HealthResponse(BaseModel):
    status: str
    version: str
    vector_store_ready: bool


class DynamicSchemaResponse(BaseModel):
    document_type_id: str
    display_name: str
    fields: list[PlaceholderField]
