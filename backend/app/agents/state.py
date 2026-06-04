"""LangGraph workflow state."""

from typing import Annotated, Any, TypedDict

from langgraph.graph.message import add_messages

from app.models.schemas import ClauseRecord, WorkflowStatus


class ContractWorkflowState(TypedDict, total=False):
    job_id: str
    document_type_id: str
    form_data: dict[str, Any]
    user_requirements: dict[str, Any]
    retrieval_query: str
    status: WorkflowStatus
    retrieved_clauses: list[ClauseRecord]
    candidate_clauses: list[ClauseRecord]
    drafting_plan: dict[str, Any]
    assembly_report: dict[str, Any]
    draft_text: str
    original_clause_text: str
    placeholders_filled: dict[str, str]
    placeholders_missing: list[str]
    validation_report: dict[str, Any]
    requires_human_review: bool
    reviewer_approved: bool | None
    edited_text: str | None
    reviewer_notes: str | None
    export_path: str | None
    export_format: str | None
    error: str | None
    messages: Annotated[list, add_messages]
    metadata: dict[str, Any]
    workspace: dict[str, Any]
    routing: dict[str, Any]
    mandatory_dependencies: dict[str, Any]
    requirements_text: str
    basic_details: dict[str, Any]
    collected_requirements: dict[str, Any]
    retrieval_report: dict[str, Any]
    kb_context: dict[str, Any]
    special_conditions: dict[str, Any]
