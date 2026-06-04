"""Intelligent clause selection — grounded to approved KB only."""

import json
import re
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from app.agents.prompts import CLAUSE_SELECTOR_PROMPT
from app.core.config import Settings, get_settings
from app.core.logging_config import get_logger
from app.models.schemas import ClauseRecord
from app.services.clause_metadata_enricher import ROLE_KEYWORDS
from app.services.llm_provider import get_chat_model, has_llm_configured
from app.services.retrieval_filters import matches_jurisdiction, should_include_optional

logger = get_logger(__name__)


class DraftingPlan(BaseModel):
    selected_clause_ids: list[str] = Field(default_factory=list)
    sequence: list[str] = Field(default_factory=list)
    excluded_clause_ids: list[str] = Field(default_factory=list)
    optional_included: list[str] = Field(default_factory=list)
    reasoning: str = ""
    selection_method: str = "rules"


def rule_based_select(
    candidates: list[ClauseRecord],
    form_data: dict[str, Any],
    routing: dict[str, Any] | None = None,
    jurisdiction: str | None = None,
) -> DraftingPlan:
    routing = routing or {}
    selected: list[ClauseRecord] = []
    excluded_ids: list[str] = []
    optional_included: list[str] = []

    for clause in candidates:
        if not matches_jurisdiction(clause, form_data, jurisdiction):
            excluded_ids.append(clause.clause_id)
            continue
        if not should_include_optional(clause, form_data, routing):
            excluded_ids.append(clause.clause_id)
            continue
        selected.append(clause)
        if clause.metadata.get("is_optional"):
            optional_included.append(clause.clause_id)

    # Legal sequencing: preamble → body roles → signatures
    role_order = list(ROLE_KEYWORDS.keys())

    def sort_key(c: ClauseRecord) -> tuple[int, int]:
        roles = c.metadata.get("roles", ["general"])
        primary = roles[0]
        role_rank = role_order.index(primary) if primary in role_order else 50
        return (role_rank, c.order_index)

    selected.sort(key=lambda c: c.order_index)
    sequence = [c.clause_id for c in selected]

    return DraftingPlan(
        selected_clause_ids=sequence,
        sequence=sequence,
        excluded_clause_ids=excluded_ids,
        optional_included=optional_included,
        reasoning="Rule-based selection by jurisdiction and optional flags while preserving approved template order.",
        selection_method="rules",
    )


def _clause_summary(c: ClauseRecord) -> dict[str, Any]:
    return {
        "clause_id": c.clause_id,
        "section_title": c.section_title,
        "order_index": c.order_index,
        "roles": c.metadata.get("roles", []),
        "is_optional": c.metadata.get("is_optional", False),
        "jurisdiction_tags": c.metadata.get("jurisdiction_tags", []),
        "placeholders": c.placeholders,
        "preview": c.content[:300] + ("..." if len(c.content) > 300 else ""),
    }


def llm_select_clauses(
    candidates: list[ClauseRecord],
    form_data: dict[str, Any],
    document_metadata: dict[str, Any],
    drafting_standards: str,
    structure_template: list[dict[str, Any]],
    settings: Settings,
) -> DraftingPlan | None:
    valid_ids = {c.clause_id for c in candidates}
    summaries = [_clause_summary(c) for c in candidates]

    user_payload = {
        "user_requirements": form_data,
        "document_metadata": document_metadata,
        "drafting_standards": drafting_standards,
        "reference_structure": structure_template,
        "available_clauses": summaries,
    }

    llm = get_chat_model(temperature=0, settings=settings)
    messages = [
        SystemMessage(content=CLAUSE_SELECTOR_PROMPT),
        HumanMessage(content=json.dumps(user_payload, indent=2)),
    ]
    try:
        response = llm.invoke(messages)
        content = response.content.strip()
        if "```" in content:
            content = re.sub(r"^```(?:json)?\s*", "", content)
            content = re.sub(r"\s*```$", "", content)
        data = json.loads(content)
        selected = [cid for cid in data.get("selected_clause_ids", []) if cid in valid_ids]
        sequence = [cid for cid in data.get("sequence", selected) if cid in valid_ids]
        if not selected:
            return None
        if set(selected) != set(sequence):
            sequence = [cid for cid in sequence if cid in selected]
            for cid in selected:
                if cid not in sequence:
                    sequence.append(cid)
        return DraftingPlan(
            selected_clause_ids=selected,
            sequence=sequence,
            excluded_clause_ids=[c.clause_id for c in candidates if c.clause_id not in selected],
            optional_included=data.get("optional_included", []),
            reasoning=data.get("reasoning", "LLM-guided clause selection"),
            selection_method="llm",
        )
    except Exception as exc:
        logger.warning("llm_clause_selection_failed", error=str(exc))
        return None


def select_and_sequence_clauses(
    candidates: list[ClauseRecord],
    form_data: dict[str, Any],
    document_metadata: dict[str, Any] | None = None,
) -> DraftingPlan:
    document_metadata = document_metadata or {}
    settings = get_settings()

    mandatory_deps = document_metadata.get("mandatory_dependencies", {}) or {}
    required_roles = set(mandatory_deps.get("required_roles", []) or [])

    routing = document_metadata.get("routing", {}) or {}
    jurisdiction = routing.get("jurisdiction")
    rule_plan = rule_based_select(candidates, form_data, routing=routing, jurisdiction=jurisdiction)
    # Enforce mandatory role dependencies by ensuring at least one clause for each required role is present.
    if required_roles:
        by_role: dict[str, list[ClauseRecord]] = {}
        for c in candidates:
            for r in c.metadata.get("roles", []) or []:
                by_role.setdefault(str(r), []).append(c)
        missing_roles = [r for r in required_roles if r not in by_role]
        # If the KB doesn't contain required roles, do not block; flag in reasoning.
        if missing_roles:
            rule_plan.reasoning += f" Missing mandatory roles in KB: {', '.join(missing_roles)}."
        else:
            selected = set(rule_plan.selected_clause_ids)
            for role in required_roles:
                # pick best clause for that role: lowest order_index
                best = sorted(by_role[role], key=lambda c: c.order_index)[0]
                selected.add(best.clause_id)
            # preserve existing sequence ordering then append missing required clauses at the end of their role group
            new_sequence = [cid for cid in rule_plan.sequence if cid in selected]
            for cid in selected:
                if cid not in new_sequence:
                    new_sequence.append(cid)
            rule_plan.selected_clause_ids = list(new_sequence)
            rule_plan.sequence = list(new_sequence)
            rule_plan.reasoning += " Enforced mandatory role dependencies."

    if not has_llm_configured(settings):
        return rule_plan

    drafting_standards = document_metadata.get(
        "drafting_standards",
        "Preserve approved legal wording. Maintain standard corporate agreement flow: "
        "parties → operative terms → boilerplate → execution.",
    )
    structure = document_metadata.get("structure_template", [])

    llm_plan = llm_select_clauses(
        candidates,
        form_data,
        document_metadata,
        drafting_standards,
        structure,
        settings,
    )

    if llm_plan and llm_plan.selected_clause_ids:
        # Merge: LLM sequence with rule-based safety (must be subset of candidates)
        return llm_plan

    return rule_plan


def apply_plan(candidates: list[ClauseRecord], plan: DraftingPlan) -> list[ClauseRecord]:
    by_id = {c.clause_id: c for c in candidates}
    ordered: list[ClauseRecord] = []
    for cid in plan.sequence:
        if cid in by_id:
            ordered.append(by_id[cid])
    return ordered
