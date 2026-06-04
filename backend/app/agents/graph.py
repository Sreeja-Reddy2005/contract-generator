"""LangGraph multi-agent orchestration - the digital assembly line."""

from langgraph.graph import END, StateGraph
from langgraph.checkpoint.memory import MemorySaver

from app.agents.nodes import (
    initialize_node,
    requirement_collector_node,
    retrieval_node,
    drafting_node,
    validation_node,
    review_node,
    human_review_gate,
    export_node,
)
from app.agents.nodes.review import apply_human_decision
from app.agents.state import ContractWorkflowState
from app.core.logging_config import get_logger
from app.models.schemas import WorkflowStatus
from app.services.metadata_store import get_metadata_store

logger = get_logger(__name__)

_checkpointer = MemorySaver()
_compiled_graph = None


def _route_after_review(state: ContractWorkflowState) -> str:
    return human_review_gate(state)


def _route_after_validation(state: ContractWorkflowState) -> str:
    if state.get("status") == WorkflowStatus.FAILED_VALIDATION:
        return "failed_validation"
    return "review"


def build_contract_graph():
    graph = StateGraph(ContractWorkflowState)

    graph.add_node("initialize", initialize_node)
    graph.add_node("collect_requirements", requirement_collector_node)
    graph.add_node("retrieve", retrieval_node)
    graph.add_node("draft", drafting_node)
    graph.add_node("validate", validation_node)
    graph.add_node("review", review_node)
    graph.add_node("export", export_node)

    graph.set_entry_point("initialize")
    graph.add_edge("initialize", "collect_requirements")
    graph.add_edge("collect_requirements", "retrieve")
    graph.add_edge("retrieve", "draft")
    graph.add_edge("draft", "validate")
    graph.add_conditional_edges(
        "validate",
        _route_after_validation,
        {
            "review": "review",
            "failed_validation": END,
        },
    )
    graph.add_conditional_edges(
        "review",
        _route_after_review,
        {
            "approved": "export",
            "rejected": END,
            "pending": END,
        },
    )
    graph.add_edge("export", END)

    return graph.compile(checkpointer=_checkpointer)


def get_contract_graph():
    global _compiled_graph
    if _compiled_graph is None:
        _compiled_graph = build_contract_graph()
    return _compiled_graph


async def run_generation_pipeline(
    job_id: str,
    document_type_id: str | None,
    form_data: dict,
    retrieval_query: str | None = None,
    requirements_text: str | None = None,
    basic_details: dict | None = None,
    metadata: dict | None = None,
) -> ContractWorkflowState:
    graph = get_contract_graph()
    config = {"configurable": {"thread_id": job_id}}

    initial_state: ContractWorkflowState = {
        "job_id": job_id,
        "document_type_id": document_type_id or "",
        "form_data": form_data,
        "basic_details": basic_details or {},
        "retrieval_query": retrieval_query or "",
        "requirements_text": requirements_text or "",
        "status": WorkflowStatus.INITIALIZED,
        "metadata": metadata or {},
        "requires_human_review": True,
    }

    result = await graph.ainvoke(initial_state, config)
    logger.info("pipeline_complete", job_id=job_id, status=result.get("status"))
    return result


async def resume_after_review(
    job_id: str,
    approved: bool,
    edited_text: str | None = None,
    notes: str | None = None,
    export_format: str = "docx",
) -> ContractWorkflowState:
    """Apply human decision without re-running retrieval/drafting."""
    state = apply_human_decision(job_id, approved, edited_text, notes)
    if not approved:
        return state
    return state
