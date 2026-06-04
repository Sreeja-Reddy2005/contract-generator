"""Load orchestration policies/config from the legal knowledge base (metadata store).

This module is intentionally metadata-driven:
- No contract-type hardcoding
- Config is loaded from DocumentTypeMetadata.metadata fields written during ingestion
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.models.schemas import DocumentTypeMetadata


@dataclass(frozen=True)
class OrchestratorConfig:
    drafting_standards: str
    structure_template: list[dict[str, Any]]
    clause_role_map: dict[str, Any]
    mandatory_sections: list[dict[str, Any]]
    jurisdiction_rules: dict[str, Any]
    compliance_policies: dict[str, Any]
    workflow_config: dict[str, Any]


DEFAULT_DRAFTING_STANDARDS = (
    "Enterprise drafting standards: (1) Preserve exact approved legal wording. "
    "(2) Maintain logical flow: parties/recitals → definitions → operative terms → "
    "restrictions/obligations → term/termination → boilerplate → governing law → execution. "
    "(3) Include optional schedules only when user requirements indicate. "
    "(4) Align governing law and jurisdiction with user specifications. "
    "(5) Never add unauthorized clauses."
)


def load_orchestrator_config(doc_type: DocumentTypeMetadata) -> OrchestratorConfig:
    meta = doc_type.metadata or {}
    ingestion_meta = meta.get("ingestion_metadata", {}) or {}

    # Allow ingestion-time metadata to override config keys.
    # This keeps ingestion endpoint generic while still enabling policy configuration.
    drafting_standards = (
        meta.get("drafting_standards")
        or ingestion_meta.get("drafting_standards")
        or DEFAULT_DRAFTING_STANDARDS
    )

    structure_template = meta.get("structure_template") or ingestion_meta.get("structure_template") or []
    clause_role_map = meta.get("clause_role_map") or ingestion_meta.get("clause_role_map") or {}
    mandatory_sections = meta.get("mandatory_sections") or ingestion_meta.get("mandatory_sections") or []
    jurisdiction_rules = meta.get("jurisdiction_rules") or ingestion_meta.get("jurisdiction_rules") or {}
    compliance_policies = meta.get("compliance_policies") or ingestion_meta.get("compliance_policies") or {}
    workflow_config = meta.get("workflow_config") or ingestion_meta.get("workflow_config") or {}

    return OrchestratorConfig(
        drafting_standards=str(drafting_standards),
        structure_template=list(structure_template),
        clause_role_map=dict(clause_role_map),
        mandatory_sections=list(mandatory_sections),
        jurisdiction_rules=dict(jurisdiction_rules),
        compliance_policies=dict(compliance_policies),
        workflow_config=dict(workflow_config),
    )

