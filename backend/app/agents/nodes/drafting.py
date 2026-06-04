"""Drafter Agent — intelligent selection, sequencing, and grounded assembly."""

import json

from langchain_core.messages import HumanMessage, SystemMessage
from tenacity import retry, stop_after_attempt, wait_exponential

from app.agents.prompts import DRAFTER_ASSEMBLY_PROMPT, DRAFTING_SYSTEM_PROMPT, DRAFTING_USER_TEMPLATE
from app.agents.state import ContractWorkflowState
from app.core.config import get_settings
from app.core.logging_config import get_logger
from app.models.schemas import ClauseRecord, WorkflowStatus
from app.services.clause_selector import apply_plan, select_and_sequence_clauses
from app.services.integrity_checker import verify_grounding
from app.services.llm_provider import get_chat_model, has_llm_configured
from app.services.metadata_store import get_metadata_store
from app.services.placeholder_engine import fill_placeholders
from app.services.special_conditions import (
    apply_requirement_placeholder_overrides,
    build_requirement_tracking,
    generate_special_conditions,
    render_inline_special_conditions_with_tracking,
)
from app.services.requirement_resolver import (
    load_associated_policy_clauses,
    resolve_requirements,
)
from app.services.template_engine import get_template_engine

logger = get_logger(__name__)


def drafting_node(state: ContractWorkflowState) -> ContractWorkflowState:
    job_id = state.get("job_id", "")
    candidates = state.get("candidate_clauses") or state.get("retrieved_clauses", [])
    form_data = state.get("form_data", {})
    doc_metadata = state.get("metadata", {})
    routing = state.get("routing", {}) or {}
    mandatory_dependencies = state.get("mandatory_dependencies", {}) or {}
    collected_requirements = state.get("collected_requirements", {}) or {}
    requirements_text = state.get("requirements_text", "") or ""
    basic_details = state.get("basic_details", {}) or form_data.get("basic_details", {}) or {}

    logger.info("drafting_agent_start", job_id=job_id, candidates=len(candidates))

    if not candidates:
        return {
            **state,
            "status": WorkflowStatus.FAILED,
            "error": "No clauses available for drafting",
        }

    # Phase 1: Analyze requirements → select & sequence clauses
    # Provide orchestrator-derived constraints to the selector via metadata.
    selector_metadata = {
        **doc_metadata,
        "routing": routing,
        "mandatory_dependencies": mandatory_dependencies,
    }
    plan = select_and_sequence_clauses(candidates, form_data, selector_metadata)
    selected_clauses = apply_plan(candidates, plan)

    logger.info(
        "drafting_plan_ready",
        job_id=job_id,
        selected=len(selected_clauses),
        excluded=len(plan.excluded_clause_ids),
        method=plan.selection_method,
    )

    # Phase 2: Deterministic grounded assembly
    engine = get_template_engine()
    selected_clauses = engine.filter_included_clauses(selected_clauses, form_data)
    draft_text, filled, missing = engine.assemble_draft(selected_clauses, form_data, plan)
    standard_draft_text = draft_text

    settings = get_settings()

    # Phase 3: GPT-4o — analyze structure/flow and assemble using ONLY approved clause text
    if has_llm_configured(settings) and len(selected_clauses) > 1:
        try:
            llm_assembled = _llm_assemble_agreement(
                selected_clauses, plan, form_data, doc_metadata, settings
            )
            if llm_assembled and _verify_grounded_assembly(llm_assembled, selected_clauses):
                llm_filled = _fill_with_llm(llm_assembled, form_data, settings)
                draft_text = llm_filled or llm_assembled
                draft_text, filled_keys, missing = fill_placeholders(draft_text, form_data)
                filled = {k: str(form_data.get(k, "")) for k in filled_keys if k in form_data}
                standard_draft_text = draft_text
        except Exception as exc:
            logger.warning("drafter_llm_fallback", job_id=job_id, error=str(exc))

    associated_policy_clauses = load_associated_policy_clauses(state.get("document_type_id", ""))
    requirement_resolution = {
        "requirements": [],
        "total": 0,
        "template_resolved": 0,
        "policy_resolved": 0,
        "unresolved": [],
        "human_review_entries": [],
        "associated_policy_count": len(associated_policy_clauses),
    }
    if requirements_text.strip() or collected_requirements.get("structured_hints"):
        draft_text, requirement_resolution = resolve_requirements(
            template_clauses=selected_clauses,
            policy_clauses=associated_policy_clauses,
            form_data=form_data,
            collected_requirements=collected_requirements,
            requirements_text=requirements_text,
        )
        coverage = requirement_resolution.get("coverage_validation", {})
        if coverage and not coverage.get("passed", False):
            store = get_metadata_store()
            store.update_job(
                job_id,
                status=WorkflowStatus.FAILED,
                draft_text=draft_text,
                validation_report={"requirement_coverage": coverage},
                error="Requirement coverage validation failed",
            )
            return {
                **state,
                "status": WorkflowStatus.FAILED,
                "draft_text": draft_text,
                "requirement_resolution": requirement_resolution,
                "assembly_report": {"requirement_resolution": requirement_resolution},
                "error": "Requirement coverage validation failed",
            }
        _, filled_keys, missing = fill_placeholders(draft_text, form_data)
        filled = {k: str(form_data.get(k, "")) for k in filled_keys if k in form_data}
    else:
        draft_text, filled, missing = engine.assemble_draft(selected_clauses, form_data, plan)
    standard_draft_text = draft_text
    special_conditions = {"conditions": [], "method": "requirement_resolver"}
    placeholder_override_report = {"applied": [], "remaining": 0}
    requirement_tracking = requirement_resolution

    grounding = verify_grounding(standard_draft_text, selected_clauses)
    assembly_report = {
        "selection_method": plan.selection_method,
        "selected_count": len(selected_clauses),
        "excluded_clause_ids": plan.excluded_clause_ids,
        "optional_included": plan.optional_included,
        "sequence": plan.sequence,
        "reasoning": plan.reasoning,
        "grounding": grounding,
        "special_conditions": special_conditions,
        "placeholder_overrides": placeholder_override_report,
        "requirement_tracking": requirement_tracking,
        "requirement_resolution": requirement_resolution,
        "associated_policy_count": len(associated_policy_clauses),
    }

    store = get_metadata_store()
    store.update_job(
        job_id,
        status=WorkflowStatus.DRAFTED,
        draft_text=draft_text,
        placeholders_filled=filled,
        placeholders_missing=missing,
    )

    return {
        **state,
        "status": WorkflowStatus.DRAFTED,
        "retrieved_clauses": selected_clauses,
        "draft_text": draft_text,
        "placeholders_filled": filled,
        "placeholders_missing": missing,
        "drafting_plan": plan.model_dump(),
        "assembly_report": assembly_report,
        "special_conditions": special_conditions,
        "requirement_tracking": requirement_tracking,
        "requirement_resolution": requirement_resolution,
        "metadata": {**doc_metadata, "assembly_report": assembly_report},
        "error": None,
    }


@retry(stop=stop_after_attempt(2), wait=wait_exponential(multiplier=1, min=1, max=6))
def _llm_assemble_agreement(
    clauses: list[ClauseRecord],
    plan,
    form_data: dict,
    doc_metadata: dict,
    settings,
) -> str:
    clause_blocks = []
    for cid in plan.sequence:
        clause = next((c for c in clauses if c.clause_id == cid), None)
        if clause:
            title = clause.section_title or f"Section {clause.order_index}"
            clause_blocks.append(f"### [{clause.clause_id}] {title}\n{clause.content}")

    llm = get_chat_model(temperature=0, settings=settings)
    payload = {
        "user_requirements": form_data,
        "drafting_standards": doc_metadata.get("drafting_standards", ""),
        "reference_structure": doc_metadata.get("structure_template", []),
        "selected_clause_ids": plan.sequence,
        "selection_reasoning": plan.reasoning,
        "approved_clauses": "\n\n---\n\n".join(clause_blocks),
    }
    messages = [
        SystemMessage(content=DRAFTER_ASSEMBLY_PROMPT),
        HumanMessage(content=json.dumps(payload, indent=2)),
    ]
    response = llm.invoke(messages)
    return response.content.strip()


def _fill_with_llm(document: str, form_data: dict, settings) -> str | None:
    llm = get_chat_model(temperature=0, settings=settings)
    messages = [
        SystemMessage(content=DRAFTING_SYSTEM_PROMPT),
        HumanMessage(content=DRAFTING_USER_TEMPLATE.format(
            form_data=json.dumps(form_data, indent=2),
            document=document,
        )),
    ]
    try:
        return llm.invoke(messages).content.strip()
    except Exception:
        return None


def _verify_grounded_assembly(llm_output: str, clauses: list[ClauseRecord]) -> bool:
    result = verify_grounding(llm_output, clauses)
    return result.get("grounding_passed", False) or result.get("grounding_score", 0) >= 0.85
