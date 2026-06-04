"""Workflow Orchestrator (Initialize Agent).

Acts as the central controller of the contract generation pipeline:
- Creates shared workspace/session memory
- Normalizes + validates user inputs using dynamic schema
- Loads drafting standards + workflow/policy config from knowledge base metadata
- Computes routing flags and clause dependency constraints for downstream agents
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.agents.state import ContractWorkflowState
from app.core.logging_config import get_logger
from app.models.schemas import WorkflowStatus
from app.services.input_normalizer import (
    extract_user_requirements,
    normalize_form_data,
    validate_against_schema,
)
from app.services.metadata_store import get_metadata_store
from app.services.orchestrator_config import load_orchestrator_config
from app.services.placeholder_engine import build_schema_from_clauses
from app.services.retrieval_engine import build_enriched_query
from app.services.vector_store import get_vector_store
from app.services.workspace_manager import create_workspace

logger = get_logger(__name__)


def initialize_node(state: ContractWorkflowState) -> ContractWorkflowState:
    job_id = state.get("job_id", "")
    document_type_id = state.get("document_type_id", "")
    raw_form_data = state.get("form_data", {}) or {}
    requirements_text = (
        state.get("requirements_text")
        or raw_form_data.get("requirements_text")
        or raw_form_data.get("business_requirements")
        or ""
    )
    if isinstance(requirements_text, str):
        requirements_text = requirements_text.strip()
    else:
        requirements_text = str(requirements_text or "").strip()

    started_at = datetime.now(timezone.utc).isoformat()
    logger.info(
        "orchestrator_initialize_start",
        job_id=job_id,
        document_type_id=document_type_id,
        form_keys=len(raw_form_data),
    )

    store = get_metadata_store()
    doc_type = store.get_document_type(document_type_id)
    if not doc_type:
        return {
            **state,
            "status": WorkflowStatus.FAILED,
            "error": f"Document type not found: {document_type_id}",
        }

    # Shared workspace/session memory
    workspace = create_workspace(job_id)

    # Normalize and validate inputs
    normalized_form_data = normalize_form_data(raw_form_data)
    clauses = get_vector_store().get_clauses_by_document_type(document_type_id)
    if clauses:
        doc_type = doc_type.model_copy(
            update={"placeholders": build_schema_from_clauses(clauses, doc_type.metadata)}
        )
    ok, missing_required, validation = validate_against_schema(normalized_form_data, doc_type)
    user_requirements = extract_user_requirements(normalized_form_data, requirements_text)

    # Load knowledge-base orchestration config
    config = load_orchestrator_config(doc_type)

    # Compute routing flags + dependencies (metadata-driven, but key-pattern aware)
    routing = _compute_routing_flags(user_requirements, config.workflow_config)
    dependencies = _compute_mandatory_dependencies(config.mandatory_sections, routing)

    retrieval_query = state.get("retrieval_query") or build_enriched_query(
        document_type_id=document_type_id,
        display_name=doc_type.display_name,
        category=doc_type.category,
        form_data=normalized_form_data,
        requirements_text=requirements_text,
        user_requirements=user_requirements,
    )

    orchestration_snapshot: dict[str, Any] = {
        "started_at": started_at,
        "workspace_root": str(workspace.root),
        "document_type": {
            "id": doc_type.document_type_id,
            "display_name": doc_type.display_name,
            "category": doc_type.category,
            "clause_count": doc_type.clause_count,
        },
        "input_validation": validation,
        "requirements_text": requirements_text,
        "retrieval_query_preview": retrieval_query[:500],
        "routing": routing,
        "mandatory_dependencies": dependencies,
        "drafting_standards": config.drafting_standards,
        "structure_template_size": len(config.structure_template),
    }

    # Persist the normalized inputs and orchestration snapshot for traceability
    store.update_job(
        job_id,
        status=WorkflowStatus.INITIALIZED if ok else WorkflowStatus.INITIALIZED,
        form_data=normalized_form_data,
        routing=routing,
        mandatory_dependencies=dependencies,
        workspace={
            "root": str(workspace.root),
            "artifacts_dir": str(workspace.artifacts_dir),
            "logs_dir": str(workspace.logs_dir),
        },
        validation_report={"orchestrator": orchestration_snapshot},
    )

    if not ok:
        # Do not fail hard here: allow retrieval/drafting to proceed and surface in review,
        # but expose missing fields explicitly for UI and downstream agents.
        logger.warning(
            "orchestrator_input_validation_failed",
            job_id=job_id,
            missing_required=missing_required,
        )

    logger.info(
        "orchestrator_initialize_complete",
        job_id=job_id,
        missing_required=len(missing_required),
        routing=routing,
    )

    return {
        **state,
        "status": WorkflowStatus.INITIALIZED,
        "retrieval_query": retrieval_query,
        "requirements_text": requirements_text,
        "workspace": {
            "root": str(workspace.root),
            "artifacts_dir": str(workspace.artifacts_dir),
            "logs_dir": str(workspace.logs_dir),
        },
        "form_data": normalized_form_data,
        "user_requirements": user_requirements,
        "routing": routing,
        "mandatory_dependencies": dependencies,
        "validation_report": {"orchestrator": orchestration_snapshot},
        "metadata": {
            **state.get("metadata", {}),
            "display_name": doc_type.display_name,
            "category": doc_type.category,
            "expected_placeholders": [p.name for p in doc_type.placeholders],
            # KB-driven policies/config
            "drafting_standards": config.drafting_standards,
            "structure_template": config.structure_template,
            "clause_role_map": config.clause_role_map,
            "mandatory_sections": config.mandatory_sections,
            "jurisdiction_rules": config.jurisdiction_rules,
            "compliance_policies": config.compliance_policies,
            "workflow_config": config.workflow_config,
            "orchestration_snapshot": orchestration_snapshot,
        },
        "error": None,
    }


def _compute_routing_flags(user_requirements: dict[str, Any], workflow_config: dict[str, Any]) -> dict[str, Any]:
    """Determine conditional routing decisions for downstream agents."""
    raw = user_requirements.get("raw", {})
    confidentiality_type = str(user_requirements.get("confidentiality_type") or "").lower()

    # Generic NDA mode inference (mutual/unilateral) via common key patterns
    nda_mode = None
    if "mutual" in confidentiality_type:
        nda_mode = "mutual"
    elif "unilateral" in confidentiality_type or "one-way" in confidentiality_type:
        nda_mode = "unilateral"

    jurisdiction = user_requirements.get("jurisdiction")
    include_flags = user_requirements.get("include_flags", {})

    routing: dict[str, Any] = {
        "nda_mode": nda_mode,
        "jurisdiction": jurisdiction,
        "optional_pipelines_enabled": True,
        "include_flags": include_flags,
    }

    # Allow KB config to override/extend routing behavior
    routing.update(workflow_config.get("routing_overrides", {}) if isinstance(workflow_config, dict) else {})
    return routing


def _compute_mandatory_dependencies(
    mandatory_sections: list[dict[str, Any]],
    routing: dict[str, Any],
) -> dict[str, Any]:
    """Compute mandatory clause/section dependencies from KB config."""
    nda_mode = routing.get("nda_mode")
    deps: dict[str, Any] = {"required_roles": set(), "required_sections": []}

    for item in mandatory_sections or []:
        when = item.get("when", {})
        roles = item.get("roles", [])
        if nda_mode and when.get("nda_mode") and when.get("nda_mode") != nda_mode:
            continue
        for r in roles:
            deps["required_roles"].add(str(r))
        deps["required_sections"].append(item)

    deps["required_roles"] = sorted(deps["required_roles"])
    return deps
