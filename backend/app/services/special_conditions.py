"""Generate controlled special conditions from user requirements."""

from __future__ import annotations

import json
import re
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from app.agents.placement_planner import find_policy_insertion_location
from app.core.config import get_settings
from app.core.logging_config import get_logger
from app.models.schemas import ClauseRecord
from app.services.clause_materializer import (
    materialize_clause,
    patch_template_clause_values,
    sanitize_requirement_text,
)
from app.services.contract_catalog import list_requirement_topics
from app.services.document_graph import (
    LEGAL_ORDER,
    infer_clause_effect,
    infer_legal_order_role,
    infer_policy_topic,
    match_agreement_clause,
    match_policy_clause,
    policy_registry_status,
    tokenize_legal_text,
)
from app.services.llm_provider import get_chat_model, has_llm_configured
from app.services.placeholder_engine import fill_placeholders

logger = get_logger(__name__)

SPECIAL_CONDITIONS_HEADING = "Special Conditions Based on User Requirements"
INLINE_REQUIREMENTS_HEADING = "Additional User Requirements"
NO_MATCH_MESSAGE = "Matching policy or clause does not exist in the current agreement document."
NO_APPROVED_POLICY_MESSAGE = "No approved template clause or policy clause matched this requirement."

SPECIAL_CONDITIONS_PROMPT = """You convert user business requirements into concise contract special-condition lines.

Rules:
- Do not rewrite, summarize, or modify the existing agreement.
- Do not invent facts, amounts, dates, penalties, parties, or legal obligations.
- Use only the user's stated requirements and structured hints.
- Write clear, neutral contract language suitable for a special conditions section.
- One requirement should become one numbered line.
- Infer a concise semantic legal topic label from the requirement and document context.
- Add section_title when the requirement naturally creates a new legal clause.
- If a requirement is ambiguous, write it as requiring human review instead of inventing details.
- Return only valid JSON: {"conditions": [{"topic": "string", "source_detail": "string", "section_title": "string or null", "text": "string"}]}"""


def _clean_sentence(text: str) -> str:
    text = re.sub(r"\s+", " ", text).strip(" .;")
    if not text:
        return ""
    return text[0].upper() + text[1:] + "."


def _sanitize_requirement_detail(detail: str) -> str:
    return sanitize_requirement_text(detail)


def _polish_detail(detail: str) -> str:
    detail = _sanitize_requirement_detail(detail)
    polished = re.sub(r"\binfrasturcture\b", "infrastructure", detail, flags=re.I)
    polished = re.sub(r"\binfrastruture\b", "infrastructure", polished, flags=re.I)
    polished = re.sub(r"\bneed to be\b", "shall be", polished, flags=re.I)
    polished = re.sub(r"\bneeds to be\b", "shall be", polished, flags=re.I)
    polished = re.sub(r"\bhas to be\b", "shall be", polished, flags=re.I)
    polished = re.sub(r"\bshould not be\b", "shall not be", polished, flags=re.I)
    polished = re.sub(r"\bshould not\b", "shall not", polished, flags=re.I)
    polished = re.sub(r"\bshould be\b", "shall be", polished, flags=re.I)
    polished = re.sub(r"\bmust\b", "shall", polished, flags=re.I)
    polished = re.sub(r"\bis responsible for\b", "shall be responsible for", polished, flags=re.I)
    polished = re.sub(r"\bshall be not\b", "shall not be", polished, flags=re.I)
    polished = re.sub(r"\bpercentage\b", "percent", polished, flags=re.I)
    polished = re.sub(
        r"^increment of (.+?) by (\d+(?:\.\d+)?) percent$",
        r"\1 may increase by \2 percent",
        polished,
        flags=re.I,
    )
    polished = re.sub(r"\s+", " ", polished).strip(" ,.;")
    return polished


def _extract_day_value(text: str) -> str | None:
    match = re.search(r"\b(\d{1,2})(st|nd|rd|th)?\b", text, re.I)
    if not match:
        return None
    day = int(match.group(1))
    suffix = match.group(2)
    if suffix:
        return f"{day}{suffix.lower()}"
    if 10 <= day % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return f"{day}{suffix}"


def _extract_percent_value(text: str) -> str | None:
    match = re.search(r"\b(\d+(?:\.\d+)?)\s*(?:%|percent|percentage)\b", text, re.I)
    return match.group(1) if match else None


def _extract_duration_value(text: str) -> str | None:
    match = re.search(r"\b(\d+(?:\.\d+)?)\s*(days?|weeks?|months?|years?)\b", text, re.I)
    if not match:
        return None
    return f"{match.group(1)} {match.group(2).lower()}"


def _extract_amount_value(text: str) -> str | None:
    match = re.search(r"(?:rs\.?|inr|\$)?\s*(\d+(?:,\d{3})*(?:\.\d+)?)", text, re.I)
    return match.group(1).replace(",", "") if match else None


def _fallback_conditions(collected: dict[str, Any], requirements_text: str) -> list[dict[str, str]]:
    hints = collected.get("structured_hints") or []
    conditions: list[dict[str, str]] = []
    seen_details: set[str] = set()

    for hint in hints:
        topic = str(hint.get("topic") or "general")
        detail = _sanitize_requirement_detail(str(hint.get("detail") or ""))
        if not detail:
            continue
        detail_key = detail.lower()
        if detail_key in seen_details:
            continue
        seen_details.add(detail_key)

        materialized = materialize_clause(detail)

        conditions.append({
            "topic": materialized.get("semantic_label") or topic,
            "source_detail": detail,
            "text": _clean_sentence(str(materialized.get("body") or detail)),
            "section_title": materialized.get("title"),
            "rewrite_confidence": materialized.get("rewrite_confidence"),
            "rewrite_method": materialized.get("method"),
            "retrieved_clauses": materialized.get("retrieved_clauses", []),
        })

    if not conditions and requirements_text.strip():
        clean_text = _sanitize_requirement_detail(requirements_text)
        materialized = materialize_clause(clean_text)
        conditions.append({
            "topic": materialized.get("semantic_label") or "semantic_inferred",
            "source_detail": clean_text,
            "text": _clean_sentence(str(materialized.get("body") or clean_text)),
            "section_title": materialized.get("title"),
            "rewrite_confidence": materialized.get("rewrite_confidence"),
            "rewrite_method": materialized.get("method"),
            "retrieved_clauses": materialized.get("retrieved_clauses", []),
        })

    return conditions


def _llm_conditions(
    collected: dict[str, Any],
    requirements_text: str,
    basic_details: dict[str, Any],
) -> list[dict[str, str]]:
    settings = get_settings()
    if not has_llm_configured(settings):
        return []

    llm = get_chat_model(temperature=0, settings=settings)
    payload = {
        "requirements_text": requirements_text,
        "structured_requirements": collected,
        "basic_details": basic_details,
    }
    messages = [
        SystemMessage(content=SPECIAL_CONDITIONS_PROMPT),
        HumanMessage(content=json.dumps(payload, indent=2)),
    ]
    response = llm.invoke(messages)
    content = response.content.strip()
    if "```" in content:
        content = re.sub(r"^```(?:json)?\s*", "", content)
        content = re.sub(r"\s*```$", "", content)
    data = json.loads(content)
    conditions = data.get("conditions", [])
    cleaned: list[dict[str, str]] = []
    for condition in conditions:
        text = _clean_sentence(str(condition.get("text") or ""))
        source_detail = str(condition.get("source_detail") or "").strip()
        topic = str(condition.get("topic") or "general")
        section_title = condition.get("section_title") or infer_clause_title(source_detail)
        if text and source_detail:
            cleaned.append({
                "topic": topic,
                "source_detail": source_detail,
                "section_title": section_title,
                "text": text,
            })
    return cleaned


def generate_special_conditions(
    collected: dict[str, Any] | None,
    requirements_text: str | None,
    basic_details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return replacement requests derived from user requirements.

    This function intentionally does not generate clauses. Additional requirements
    are allowed to replace only semantically matching clauses already present in
    the current agreement/policy document.
    """
    collected = collected or {}
    requirements_text = requirements_text or ""

    if not requirements_text.strip() and not collected.get("structured_hints"):
        return {"heading": "Semantic Clause Replacements", "conditions": [], "method": "empty"}

    hints = collected.get("structured_hints") or []
    conditions: list[dict[str, Any]] = []
    seen: set[str] = set()
    for hint in hints:
        detail = _sanitize_requirement_detail(str(hint.get("detail") or ""))
        if not detail or detail.lower() in seen:
            continue
        seen.add(detail.lower())
        conditions.append({
            "topic": str(hint.get("topic") or "semantic_inferred"),
            "source_detail": detail,
            "text": "",
            "section_title": None,
            "replacement_only": True,
        })

    if not conditions and requirements_text.strip():
        detail = _sanitize_requirement_detail(requirements_text)
        if detail:
            conditions.append({
                "topic": "semantic_inferred",
                "source_detail": detail,
                "text": "",
                "section_title": None,
                "replacement_only": True,
            })

    for index, condition in enumerate(conditions, start=1):
        condition.setdefault("requirement_id", f"REQ-{index:03d}")

    return {
        "heading": "Semantic Clause Replacements",
        "conditions": conditions,
        "method": "semantic_replacement_only",
    }


def render_special_conditions(special_conditions: dict[str, Any]) -> str:
    conditions = special_conditions.get("conditions") or []
    if not conditions:
        return ""

    lines = [SPECIAL_CONDITIONS_HEADING]
    for index, condition in enumerate(conditions, start=1):
        lines.append(f"{index}. {condition['text']}")
    return "\n".join(lines)


def _condition_keywords(condition: dict[str, str]) -> set[str]:
    text = f"{condition.get('topic', '')} {condition.get('source_detail', '')} {condition.get('text', '')}"
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def _topic_keywords(topic: str) -> set[str]:
    keywords = set(re.findall(r"[a-z0-9]+", topic.lower().replace("_", " ")))
    for item in list_requirement_topics():
        if item.get("id") == topic:
            for keyword in item.get("keywords", []):
                keywords.update(re.findall(r"[a-z0-9]+", str(keyword).lower()))
            keywords.update(re.findall(r"[a-z0-9]+", str(item.get("label", "")).lower()))
            break
    return keywords


def _renumber_title(title: str, offset: int) -> str:
    match = re.match(r"^(\d+)\.\s+(.+)$", title.strip())
    if not match:
        return title
    return f"{int(match.group(1)) + offset}. {match.group(2)}"


def _next_section_title(after_clause: ClauseRecord, title: str, offset: int) -> tuple[str, int]:
    match = re.match(r"^(\d+)\.\s+", (after_clause.section_title or "").strip())
    if not match:
        return title, offset
    next_number = int(match.group(1)) + offset + 1
    return f"{next_number}. {title}", offset + 1


def _fallback_clause_index(clauses: list[ClauseRecord]) -> int:
    if not clauses:
        return 0
    for index, clause in enumerate(clauses):
        roles = set(str(r).lower() for r in clause.metadata.get("roles", []) or [])
        title = (clause.section_title or "").lower()
        if "signature" in roles or "signatures" in roles or "witness" in title:
            return max(index - 1, 0)
    for index, clause in enumerate(clauses):
        roles = set(str(r).lower() for r in clause.metadata.get("roles", []) or [])
        if "miscellaneous" in roles:
            return index
    return len(clauses) - 1


def _placeholder_score(placeholder: str, condition: dict[str, str]) -> int:
    placeholder_terms = set(re.findall(r"[a-z0-9]+", placeholder.lower().replace("_", " ")))
    topic = condition.get("topic", "").lower()
    detail = condition.get("source_detail", "").lower()
    condition_terms = _condition_keywords(condition)
    score = len(placeholder_terms & (condition_terms | _topic_keywords(topic))) * 3
    if any(term in placeholder_terms for term in ("date", "day", "days", "notice", "period")):
        score += 4 if re.search(r"\b\d+(?:st|nd|rd|th)?\b", detail) else 0
    if any(term in placeholder_terms for term in ("amount", "fee", "rent", "salary", "deposit", "price")):
        score += 4 if re.search(r"(?:rs\.?|inr|\$)?\s*\d", detail, re.I) else 0
    if any(term in placeholder_terms for term in ("percent", "percentage", "cap", "rate")):
        score += 4 if re.search(r"\d+(?:\.\d+)?\s*(?:%|percent|percentage)", detail, re.I) else 0

    return score


def _value_for_placeholder(placeholder: str, condition: dict[str, str]) -> str | None:
    text = f"{condition.get('source_detail', '')} {condition.get('text', '')}"
    name = placeholder.lower()

    if any(k in name for k in ("percent", "percentage", "cap")):
        return _extract_percent_value(text)
    if any(k in name for k in ("due_day", "day")) and any(
        k in text.lower() for k in ("paid", "pay", "due", "before", "by", "on")
    ):
        return _extract_day_value(text)
    if any(k in name for k in ("notice", "grace", "return")) and any(
        unit in text.lower() for unit in ("day", "week", "month", "year")
    ):
        return _extract_duration_value(text)
    if any(k in name for k in ("amount", "rent", "salary", "fee", "deposit")):
        return _extract_amount_value(text)

    return None


def apply_requirement_placeholder_overrides(
    clauses: list[ClauseRecord],
    form_data: dict[str, Any],
    special_conditions: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Additional requirements must not modify placeholders directly."""
    conditions = special_conditions.get("conditions") or []
    return form_data, special_conditions, {"applied": [], "remaining": len(conditions)}


def _legal_meaning_similarity(left: str, right: str) -> float:
    left_terms = set(tokenize_legal_text(left))
    right_terms = set(tokenize_legal_text(right))
    if not left_terms or not right_terms:
        return 0.0
    overlap = len(left_terms & right_terms)
    containment = overlap / max(min(len(left_terms), len(right_terms)), 1)
    jaccard = overlap / max(len(left_terms | right_terms), 1)
    effect_bonus = 0.15 if infer_clause_effect(left) == infer_clause_effect(right) else 0.0
    return min(1.0, (containment * 0.65) + (jaccard * 0.2) + effect_bonus)


def _detect_duplicate_policy_clause(
    policy_clause: ClauseRecord,
    agreement_clauses: list[ClauseRecord],
    already_inserted: list[ClauseRecord],
) -> dict[str, Any]:
    settings = get_settings()
    policy_topic = infer_policy_topic(f"{policy_clause.section_title or ''} {policy_clause.content}", policy_clause.metadata)
    policy_effect = infer_clause_effect(policy_clause.content)
    candidates = list(agreement_clauses) + list(already_inserted)
    best: dict[str, Any] = {"is_duplicate": False, "score": 0.0}
    for clause in candidates:
        topic = infer_policy_topic(f"{clause.section_title or ''} {clause.content}", clause.metadata)
        effect = infer_clause_effect(clause.content)
        if topic != policy_topic or effect != policy_effect:
            continue
        score = _legal_meaning_similarity(policy_clause.content, clause.content)
        if score > best.get("score", 0.0):
            best = {
                "is_duplicate": score >= settings.duplicate_block_threshold,
                "score": round(score, 4),
                "clause_id": clause.clause_id,
                "section_title": clause.section_title,
                "clause_text": clause.content,
            }
    return best


def _detect_conflict(
    policy_clause: ClauseRecord,
    agreement_clauses: list[ClauseRecord],
    target_clause_id: str | None = None,
) -> dict[str, Any]:
    policy_topic = infer_policy_topic(f"{policy_clause.section_title or ''} {policy_clause.content}", policy_clause.metadata)
    policy_effect = infer_clause_effect(policy_clause.content)
    conflicting_pairs = {
        ("permission", "prohibition"),
        ("prohibition", "permission"),
        ("obligation", "prohibition"),
        ("prohibition", "obligation"),
    }
    policy_terms = set(tokenize_legal_text(policy_clause.content))
    best_conflict: dict[str, Any] = {"has_conflict": False}
    for clause in agreement_clauses:
        clause_topic = infer_policy_topic(f"{clause.section_title or ''} {clause.content}", clause.metadata)
        clause_effect = infer_clause_effect(clause.content)
        if clause_topic != policy_topic or (policy_effect, clause_effect) not in conflicting_pairs:
            continue
        clause_terms = set(tokenize_legal_text(clause.content))
        overlap = len(policy_terms & clause_terms) / max(min(len(policy_terms), len(clause_terms)), 1)
        if overlap >= 0.35 or clause.clause_id == target_clause_id:
            best_conflict = {
                "has_conflict": True,
                "conflicting_clause_id": clause.clause_id,
                "conflicting_section_title": clause.section_title,
                "conflicting_text": clause.content,
                "policy_effect": policy_effect,
                "existing_effect": clause_effect,
                "topic": policy_topic,
                "overlap": round(overlap, 4),
            }
            break
    return best_conflict


def render_inline_special_conditions_with_tracking(
    clauses: list[ClauseRecord],
    form_data: dict[str, Any],
    special_conditions: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    """Assemble clauses after replacing matched existing clauses in-place."""
    conditions = special_conditions.get("conditions") or []
    if not conditions:
        return "", {"placements": [], "fallback_count": 0}

    replacements: dict[str, str] = {}
    insertions: dict[str, list[ClauseRecord]] = {}
    inserted_policy_ids: set[str] = set()
    inserted_policy_clauses: list[ClauseRecord] = []
    insertion_counts: dict[str, int] = {}
    section_topics: dict[str, set[str]] = {}
    placements: list[dict[str, Any]] = []
    no_match_count = 0
    for condition in conditions:
        source_detail = str(condition.get("source_detail") or condition.get("text") or "")
        match = match_agreement_clause(clauses, source_detail)
        if match:
            matched_clause: ClauseRecord = match["matched_clause"]
            duplicate = _detect_duplicate_policy_clause(matched_clause, [], [])
            direct_similarity = _legal_meaning_similarity(source_detail, matched_clause.content)
            same_effect = infer_clause_effect(source_detail) == infer_clause_effect(matched_clause.content)
            if direct_similarity >= get_settings().duplicate_block_threshold and same_effect:
                placements.append({
                    "requirement_id": condition.get("requirement_id", ""),
                    "source_detail": source_detail,
                    "status": "duplicate_policy_clause_blocked",
                    "action": "no_change",
                    "match_score": match.get("similarity_score"),
                    "placement_confidence": match.get("similarity_score"),
                    "requires_review": True,
                    "planner_method": "semantic_template_clause_match",
                    "placement_reason": "Requirement already exists in the template; no replacement or insertion allowed.",
                    "clause_type": condition.get("topic"),
                    "section_title": matched_clause.section_title,
                    "clause_id": matched_clause.clause_id,
                    "source_document": "agreement",
                    "original_text": matched_clause.content,
                    "replacement_text": matched_clause.content,
                    "duplicate_check": {
                        "is_duplicate": True,
                        "score": round(direct_similarity, 4),
                        "clause_id": matched_clause.clause_id,
                        "section_title": matched_clause.section_title,
                        "clause_text": matched_clause.content,
                    },
                })
                continue

            conflict = _detect_conflict(
                ClauseRecord(
                    clause_id="requirement",
                    document_type_id=matched_clause.document_type_id,
                    section_title=matched_clause.section_title,
                    content=source_detail,
                    placeholders=[],
                    order_index=matched_clause.order_index,
                    metadata={"source_document": "requirement"},
                ),
                [matched_clause],
                target_clause_id=matched_clause.clause_id,
            )
            if conflict.get("has_conflict"):
                placements.append({
                    "requirement_id": condition.get("requirement_id", ""),
                    "source_detail": source_detail,
                    "status": "conflict_detected",
                    "action": "no_change",
                    "match_score": match.get("similarity_score"),
                    "placement_confidence": match.get("similarity_score"),
                    "requires_review": True,
                    "planner_method": "semantic_template_clause_match",
                    "placement_reason": "Legal conflict detected; template clause was preserved.",
                    "clause_type": condition.get("topic"),
                    "section_title": matched_clause.section_title,
                    "clause_id": matched_clause.clause_id,
                    "source_document": "agreement",
                    "conflict": conflict,
                    "original_text": matched_clause.content,
                    "replacement_text": matched_clause.content,
                })
                continue

            replacement_text, patch_report = patch_template_clause_values(
                matched_clause.content,
                source_detail,
            )
            if patch_report.get("changed"):
                status = "updated_template_clause_value"
                replacements[matched_clause.clause_id] = replacement_text
            else:
                no_match_count += 1
                status = "replacement_failed_no_change"
                replacement_text = matched_clause.content
            placements.append({
                "requirement_id": condition.get("requirement_id", ""),
                "source_detail": source_detail,
                "status": status,
                "action": "update_template_clause_value" if patch_report.get("changed") else "no_change",
                "match_score": match.get("similarity_score"),
                "placement_confidence": match.get("similarity_score"),
                "requires_review": not patch_report.get("changed"),
                "planner_method": "semantic_template_clause_match",
                "placement_reason": "Requirement matched an existing template clause; only changed values were patched.",
                "clause_type": condition.get("topic"),
                "section_title": matched_clause.section_title,
                "clause_id": matched_clause.clause_id,
                "source_document": "agreement",
                "original_text": matched_clause.content,
                "replacement_text": replacement_text,
                "template_patch": patch_report,
                "matched_profile": match.get("matched_profile"),
            })
            continue

        match = match_policy_clause(clauses, source_detail)
        if not match:
            no_match_count += 1
            placements.append({
                "requirement_id": condition.get("requirement_id", ""),
                "source_detail": source_detail,
                "status": "no_approved_policy_found",
                "action": "no_change",
                "match_score": 0.0,
                "placement_confidence": 0.0,
                "requires_review": True,
                "planner_method": "template_then_policy_match",
                "placement_reason": NO_APPROVED_POLICY_MESSAGE,
                "clause_type": condition.get("topic"),
                "section_title": None,
                "clause_id": None,
                "message": NO_APPROVED_POLICY_MESSAGE,
            })
            continue

        matched_clause: ClauseRecord = match["matched_clause"]
        source_document = matched_clause.metadata.get("source_document", "agreement")

        trace = {
            "requirement": source_detail,
            "matched_clause": matched_clause.content,
            "match_score": match.get("similarity_score"),
            "source_document": source_document,
            "target_section": None,
            "inserted_clause": None,
        }

        if matched_clause.clause_id in inserted_policy_ids:
            placements.append({
                "requirement_id": condition.get("requirement_id", ""),
                "source_detail": source_detail,
                "status": "duplicate_policy_clause_skipped",
                "action": "no_change",
                "match_score": match.get("similarity_score"),
                "placement_confidence": match.get("similarity_score"),
                "requires_review": False,
                "planner_method": "semantic_existing_clause_match",
                "placement_reason": "The matched policy clause was already inserted.",
                "clause_type": condition.get("topic"),
                "section_title": matched_clause.section_title,
                "clause_id": matched_clause.clause_id,
                "source_document": source_document,
                "policy_metadata": matched_clause.metadata if source_document == "policy" else {},
                "original_text": matched_clause.content,
                "replacement_text": matched_clause.content,
                "matched_profile": match.get("matched_profile"),
                "trace": trace,
            })
            continue

        duplicate = _detect_duplicate_policy_clause(matched_clause, clauses, inserted_policy_clauses)
        if duplicate.get("is_duplicate"):
            placements.append({
                "requirement_id": condition.get("requirement_id", ""),
                "source_detail": source_detail,
                "status": "duplicate_policy_clause_blocked",
                "action": "no_change",
                "match_score": match.get("similarity_score"),
                "placement_confidence": match.get("similarity_score"),
                "requires_review": True,
                "planner_method": "semantic_existing_clause_match",
                "placement_reason": "Near-identical legal meaning already exists; insertion blocked.",
                "clause_type": condition.get("topic"),
                "section_title": matched_clause.section_title,
                "clause_id": matched_clause.clause_id,
                "source_document": source_document,
                "policy_metadata": matched_clause.metadata if source_document == "policy" else {},
                "original_text": matched_clause.content,
                "replacement_text": matched_clause.content,
                "duplicate_check": duplicate,
                "trace": trace,
            })
            continue

        placement = find_policy_insertion_location(
            clauses,
            matched_clause,
            source_detail,
            insertion_counts=insertion_counts,
            section_topics=section_topics,
        )
        target_clause_id = placement.get("target_clause_id")
        if not target_clause_id:
            no_match_count += 1
            placements.append({
                "requirement_id": condition.get("requirement_id", ""),
                "source_detail": source_detail,
                "status": "section_overload_blocked" if placement.get("overload_blocked") else "no_compatible_section",
                "action": "no_change",
                "match_score": match.get("similarity_score"),
                "placement_confidence": placement.get("similarity_score", 0.0),
                "requires_review": True,
                "planner_method": "semantic_policy_clause_placement",
                "placement_reason": placement.get("reason"),
                "clause_type": condition.get("topic"),
                "section_title": matched_clause.section_title,
                "clause_id": matched_clause.clause_id,
                "source_document": source_document,
                "original_text": matched_clause.content,
                "replacement_text": matched_clause.content,
                "policy_topic": placement.get("policy_topic"),
                "priority_rank": placement.get("priority_rank"),
                "placement_valid": False,
                "overload_blocked": placement.get("overload_blocked", False),
                "overloaded_candidates": placement.get("overloaded_candidates", []),
                "trace": trace,
            })
            continue
        if placement.get("placement_valid") is False:
            placements.append({
                "requirement_id": condition.get("requirement_id", ""),
                "source_detail": source_detail,
                "status": "placement_topic_mismatch",
                "action": "no_change",
                "match_score": match.get("similarity_score"),
                "placement_confidence": placement.get("similarity_score", 0.0),
                "requires_review": True,
                "planner_method": "semantic_policy_clause_placement",
                "placement_reason": placement.get("reason"),
                "clause_type": condition.get("topic"),
                "section_title": matched_clause.section_title,
                "clause_id": matched_clause.clause_id,
                "source_document": source_document,
                "target_clause_id": target_clause_id,
                "target_section_title": placement.get("target_section_title"),
                "target_section_topic": placement.get("target_section_topic"),
                "policy_topic": placement.get("policy_topic"),
                "priority_rank": placement.get("priority_rank"),
                "placement_valid": False,
                "original_text": matched_clause.content,
                "replacement_text": matched_clause.content,
                "trace": trace,
            })
            continue
        conflict = _detect_conflict(matched_clause, clauses, target_clause_id=str(target_clause_id))
        if conflict.get("has_conflict"):
            placements.append({
                "requirement_id": condition.get("requirement_id", ""),
                "source_detail": source_detail,
                "status": "conflict_detected",
                "action": "no_change",
                "match_score": match.get("similarity_score"),
                "placement_confidence": match.get("similarity_score"),
                "requires_review": True,
                "planner_method": "semantic_policy_clause_placement",
                "placement_reason": "Legal conflict detected; insertion blocked.",
                "clause_type": condition.get("topic"),
                "section_title": matched_clause.section_title,
                "clause_id": matched_clause.clause_id,
                "source_document": source_document,
                "policy_metadata": matched_clause.metadata if source_document == "policy" else {},
                "conflict": conflict,
                "original_text": matched_clause.content,
                "replacement_text": matched_clause.content,
                "trace": trace,
            })
            continue
        inserted_clause = matched_clause.content
        if inserted_clause != matched_clause.content:
            placements.append({
                "requirement_id": condition.get("requirement_id", ""),
                "source_detail": source_detail,
                "status": "retrieval_insertion_mismatch",
                "action": "no_change",
                "match_score": match.get("similarity_score"),
                "placement_confidence": match.get("similarity_score"),
                "requires_review": True,
                "planner_method": "semantic_policy_clause_placement",
                "placement_reason": "Inserted clause did not equal retrieved clause; insertion aborted.",
                "clause_id": matched_clause.clause_id,
                "source_document": source_document,
                "original_text": matched_clause.content,
                "replacement_text": inserted_clause,
                "trace": {**trace, "target_section": placement.get("target_section_title"), "inserted_clause": inserted_clause},
            })
            continue
        insertions.setdefault(str(target_clause_id), []).append(matched_clause)
        inserted_policy_ids.add(matched_clause.clause_id)
        inserted_policy_clauses.append(matched_clause)
        insertion_counts[str(target_clause_id)] = insertion_counts.get(str(target_clause_id), 0) + 1
        section_topics.setdefault(str(target_clause_id), set()).add(str(placement.get("policy_topic") or "general"))
        trace = {**trace, "target_section": placement.get("target_section_title"), "inserted_clause": inserted_clause}
        logger.info(
            "requirement_policy_insertion_trace",
            requirement=source_detail,
            matched_clause=matched_clause.content,
            match_score=match.get("similarity_score"),
            source_document=source_document,
            target_section=placement.get("target_section_title"),
            inserted_clause=inserted_clause,
        )
        placements.append({
            "requirement_id": condition.get("requirement_id", ""),
            "source_detail": source_detail,
            "status": "inserted_retrieved_policy_clause",
            "action": "insert_retrieved_policy_clause",
            "match_score": match.get("similarity_score"),
            "placement_confidence": match.get("similarity_score"),
            "requires_review": False,
            "planner_method": "semantic_policy_clause_placement",
            "placement_reason": placement.get("reason"),
            "clause_type": condition.get("topic"),
            "section_title": matched_clause.section_title,
            "clause_id": matched_clause.clause_id,
            "source_document": source_document,
            "policy_metadata": matched_clause.metadata if source_document == "policy" else {},
            "target_clause_id": target_clause_id,
            "target_section_title": placement.get("target_section_title"),
            "policy_topic": placement.get("policy_topic"),
            "target_section_topic": placement.get("target_section_topic"),
            "policy_legal_order_role": placement.get("policy_legal_order_role"),
            "priority_rank": placement.get("priority_rank"),
            "inserted_clause_count": placement.get("inserted_clause_count"),
            "section_density": placement.get("section_density"),
            "overload_threshold": placement.get("overload_threshold"),
            "topic_diversity": placement.get("topic_diversity"),
            "placement_valid": placement.get("placement_valid"),
            "target_similarity_score": placement.get("similarity_score"),
            "original_text": matched_clause.content,
            "replacement_text": matched_clause.content,
            "matched_profile": match.get("matched_profile"),
            "duplicate_check": duplicate,
            "conflict": conflict,
            "trace": trace,
        })

    sections: list[str] = []
    for clause in clauses:
        if clause.section_title:
            sections.append(f"\n{clause.section_title}\n")
        content = replacements.get(clause.clause_id, clause.content)
        filled, _, _ = fill_placeholders(content, form_data)
        sections.append(filled)
        ordered_insertions = sorted(
            insertions.get(clause.clause_id, []),
            key=lambda policy_clause: LEGAL_ORDER.get(
                infer_legal_order_role(policy_clause.content),
                999,
            ),
        )
        for policy_clause in ordered_insertions:
            sections.append(policy_clause.content)

    return "\n\n".join(s for s in sections if s.strip()), {
        "placements": placements,
        "fallback_count": no_match_count,
        "no_match_count": no_match_count,
        "replacement_count": len(replacements),
        "policy_insertion_count": len(inserted_policy_ids),
        "policy_registry": policy_registry_status(clauses),
    }


def render_inline_special_conditions(
    clauses: list[ClauseRecord],
    form_data: dict[str, Any],
    special_conditions: dict[str, Any],
) -> str:
    draft, _ = render_inline_special_conditions_with_tracking(clauses, form_data, special_conditions)
    return draft


def build_requirement_tracking(
    original_conditions: dict[str, Any] | None,
    placeholder_report: dict[str, Any] | None,
    placement_report: dict[str, Any] | None,
) -> dict[str, Any]:
    conditions = (original_conditions or {}).get("conditions") or []
    by_id: dict[str, dict[str, Any]] = {}

    for condition in conditions:
        rid = condition.get("requirement_id", "")
        by_id[rid] = {
            "requirement_id": rid,
            "source_detail": condition.get("source_detail", ""),
            "generated_text": condition.get("text", ""),
            "status": "unhandled",
        }

    for item in (placeholder_report or {}).get("applied", []):
        rid = item.get("requirement_id", "")
        if rid in by_id:
            by_id[rid].update({
                "status": "mapped_to_placeholder",
                "placeholder": item.get("placeholder"),
                "value": item.get("value"),
            })

    for item in (placement_report or {}).get("placements", []):
        rid = item.get("requirement_id", "")
        if rid in by_id:
            by_id[rid].update({
                "status": item.get("status"),
                "section_title": item.get("section_title"),
                "clause_id": item.get("clause_id"),
                "match_score": item.get("match_score"),
                "action": item.get("action"),
                "placement_confidence": item.get("placement_confidence"),
                "requires_review": item.get("requires_review"),
                "planner_method": item.get("planner_method"),
                "placement_reason": item.get("placement_reason"),
                "clause_type": item.get("clause_type"),
                "similar_source_clause": item.get("similar_source_clause"),
                "original_text": item.get("original_text"),
                "replacement_text": item.get("replacement_text"),
                "generated_text": item.get("replacement_text") or by_id[rid].get("generated_text", ""),
                "message": item.get("message"),
                "source_document": item.get("source_document"),
                "policy_metadata": item.get("policy_metadata"),
                "target_clause_id": item.get("target_clause_id"),
                "target_section_title": item.get("target_section_title"),
                "target_similarity_score": item.get("target_similarity_score"),
                "policy_topic": item.get("policy_topic"),
                "target_section_topic": item.get("target_section_topic"),
                "policy_legal_order_role": item.get("policy_legal_order_role"),
                "priority_rank": item.get("priority_rank"),
                "inserted_clause_count": item.get("inserted_clause_count"),
                "section_density": item.get("section_density"),
                "overload_threshold": item.get("overload_threshold"),
                "topic_diversity": item.get("topic_diversity"),
                "placement_valid": item.get("placement_valid"),
                "overload_blocked": item.get("overload_blocked"),
                "overloaded_candidates": item.get("overloaded_candidates"),
                "duplicate_check": item.get("duplicate_check"),
                "conflict": item.get("conflict"),
                "trace": item.get("trace"),
            })

    unhandled = [item for item in by_id.values() if item.get("status") == "unhandled"]
    return {
        "requirements": list(by_id.values()),
        "total": len(by_id),
        "handled": len(by_id) - len(unhandled),
        "unhandled": unhandled,
        "fallback_count": (placement_report or {}).get("fallback_count", 0),
        "policy_registry": (placement_report or {}).get("policy_registry"),
        "low_confidence": [
            item for item in by_id.values()
            if item.get("requires_review") is True
        ],
    }


def remove_special_conditions_section(draft: str) -> str:
    pattern = rf"\n*\s*{re.escape(SPECIAL_CONDITIONS_HEADING)}\s*\n(?:\d+\.\s+.*(?:\n|$))*"
    cleaned = re.sub(pattern, "\n", draft, flags=re.I)
    inline_pattern = rf"\n*\s*{re.escape(INLINE_REQUIREMENTS_HEADING)}\s*\n(?:\d+\.\s+.*(?:\n|$))*"
    return re.sub(inline_pattern, "\n", cleaned, flags=re.I).strip()


def validate_special_conditions(
    special_conditions: dict[str, Any] | None,
    requirements_text: str | None,
    collected: dict[str, Any] | None = None,
) -> dict[str, Any]:
    special_conditions = special_conditions or {}
    collected = collected or {}
    requirements_text = requirements_text or ""
    conditions = special_conditions.get("conditions") or []

    source_parts = [requirements_text]
    for hint in collected.get("structured_hints", []) or []:
        source_parts.append(str(hint.get("detail") or ""))
    source = " ".join(source_parts).lower()

    flags: list[str] = []
    for condition in conditions:
        source_detail = str(condition.get("source_detail") or "").lower().strip()
        if source_detail and source_detail not in source:
            flags.append(f"Special condition source not found in user requirements: {source_detail}")

    return {
        "passed": not flags,
        "flags": flags,
        "condition_count": len(conditions),
        "method": special_conditions.get("method", "unknown"),
    }


def validate_requirement_tracking(
    draft: str,
    requirement_tracking: dict[str, Any] | None,
) -> dict[str, Any]:
    tracking = requirement_tracking or {}
    requirements = tracking.get("requirements") or []
    flags: list[str] = []
    warnings: list[str] = []

    if requirements and any("resolution_type" in item for item in requirements):
        for item in requirements:
            rid = item.get("requirement_id") or item.get("requirement") or ""
            resolution_type = item.get("resolution_type")
            if resolution_type == "template":
                after = str(item.get("after_clause") or "").strip()
                if after and after not in draft:
                    flags.append(f"{rid} patched template clause is missing from draft")
            elif resolution_type == "policy":
                source_clause = str(item.get("source_clause") or "").strip()
                if source_clause and source_clause not in draft:
                    flags.append(f"{rid} approved policy clause is missing from draft")
            elif resolution_type == "unresolved":
                warnings.append(f"{rid} no approved policy found; human review required")
            else:
                flags.append(f"{rid} has unknown requirement resolution type")
        return {
            "passed": not flags,
            "flags": flags,
            "warnings": warnings,
            "total": tracking.get("total", len(requirements)),
            "handled": len([r for r in requirements if r.get("resolution_type") != "unresolved"]),
            "fallback_count": len([r for r in requirements if r.get("resolution_type") == "unresolved"]),
            "low_confidence_count": len([r for r in requirements if r.get("resolution_type") == "unresolved"]),
        }

    for item in requirements:
        status = item.get("status")
        rid = item.get("requirement_id", "")
        if status == "unhandled":
            flags.append(f"{rid} was not mapped, injected, or fallback-injected")
            continue
        if status in {"replaced_existing_clause", "updated_template_clause_value"}:
            replacement = str(item.get("replacement_text") or "").strip()
            original = str(item.get("original_text") or "").strip()
            if replacement and replacement not in draft:
                flags.append(f"{rid} replacement text is missing from draft")
            if status == "replaced_existing_clause" and original and replacement and original == replacement:
                flags.append(f"{rid} replacement did not change the matched clause")
        if status == "inserted_retrieved_policy_clause":
            inserted = str(item.get("replacement_text") or item.get("original_text") or "").strip()
            if inserted and inserted not in draft:
                flags.append(f"{rid} retrieved policy clause is missing from draft")
            trace = item.get("trace") or {}
            matched = str(trace.get("matched_clause") or item.get("original_text") or "").strip()
            inserted_trace = str(trace.get("inserted_clause") or inserted).strip()
            if matched and inserted_trace and matched != inserted_trace:
                flags.append(f"{rid} retrieval/insertion mismatch: inserted clause differs from matched clause")
            if inserted and matched and inserted != matched:
                flags.append(f"{rid} inserted clause does not equal the retrieved policy clause")
        if status == "retrieval_insertion_mismatch":
            flags.append(f"{rid} retrieval/insertion mismatch blocked insertion")
        if status == "placement_topic_mismatch":
            flags.append(f"{rid} placement_topic_mismatch")
            continue
        if status == "section_overload_blocked":
            warnings.append(f"{rid} section overload blocked insertion")
            continue
        if status == "no_compatible_section":
            warnings.append(f"{rid} no compatible section exists for retrieved policy clause")
            continue
        if status == "duplicate_policy_clause_blocked":
            duplicate = item.get("duplicate_check") or {}
            if not duplicate.get("is_duplicate"):
                flags.append(f"{rid} duplicate block is missing duplicate evidence")
            else:
                warnings.append(f"{rid} duplicate policy clause blocked")
            continue
        if status == "conflict_detected":
            conflict = item.get("conflict") or {}
            if not conflict.get("has_conflict"):
                flags.append(f"{rid} conflict block is missing conflict evidence")
            else:
                warnings.append(f"{rid} conflict detected; insertion blocked")
            continue
        if status in {"no_matching_policy", "no_approved_policy_found"}:
            warnings.append(f"{rid} no approved policy found for requirement")
            continue
        if status in {"injected_near_matching_section", "fallback_injected_before_signature"}:
            flags.append(f"{rid} used deprecated insertion behavior instead of clause replacement")
        if status == "mapped_to_placeholder":
            value = str(item.get("value") or "").strip()
            if value and value not in draft:
                flags.append(f"{rid} placeholder override value is missing from draft")

    low_confidence = [
        item for item in requirements
        if item.get("requires_review") is True
    ]
    return {
        "passed": not flags,
        "flags": flags,
        "warnings": warnings + [
            f"{item.get('requirement_id')} placement confidence is low; human review required"
            for item in low_confidence
        ],
        "total": tracking.get("total", len(requirements)),
        "handled": tracking.get("handled", 0),
        "fallback_count": tracking.get("fallback_count", 0),
        "low_confidence_count": len(low_confidence),
    }
