"""Clause replacement materialization for matched existing clauses."""

from __future__ import annotations

import json
import re
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from app.core.logging_config import get_logger
from app.models.schemas import ClauseRecord
from app.services.document_graph import tokenize_legal_text
from app.services.llm_provider import get_chat_model, has_llm_configured

logger = get_logger(__name__)

CLAUSE_REWRITE_PROMPT = """You are a legal clause replacement assistant.

Rewrite ONLY the provided existing clause using the user requirement.

Rules:
- Preserve the existing clause's legal structure, section meaning, and numbering intent.
- Use only the existing clause and the user's requirement.
- Do not generate unrelated legal content.
- Do not create a new section, new policy, heading, schedule, or addendum.
- Do not invent amounts, dates, penalties, parties, remedies, or law.
- Do not mention "user requirement", "AI", "instruction", or "special condition".
- Return only valid JSON:
{
  "body": "replacement clause text only",
  "rewrite_confidence": 0.0
}"""


def sanitize_requirement_text(text: str) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    text = re.sub(r"^\s*\d+\.\s*", "", text)
    text = re.sub(
        r"^\s*(?:additional\s+)?(?:user\s+)?(?:specific\s+)?requirements?\s*:?\s*",
        "",
        text,
        flags=re.I,
    )
    text = re.sub(
        r"^the parties shall comply with the following user-specific requirement:\s*",
        "",
        text,
        flags=re.I,
    )
    return text.strip(" ,.;\"'")


def infer_semantic_label(requirement: str, max_terms: int = 4) -> str:
    tokens = tokenize_legal_text(requirement)
    useful = [
        token
        for token in tokens
        if token not in {"tenant", "landlord", "employee", "employer", "client", "vendor"}
    ]
    if not useful:
        return "semantic_inferred"
    return "_".join(useful[:max_terms])


def infer_clause_title(requirement: str, target_section: dict[str, Any] | None = None) -> str:
    tokens = tokenize_legal_text(requirement)
    priority_terms = [
        token
        for token in tokens
        if token not in {
            "tenant", "landlord", "employee", "employer", "party", "parties",
            "provide", "written", "prior", "without", "within", "before",
        }
    ]
    if not priority_terms and target_section:
        priority_terms = tokenize_legal_text(str(target_section.get("title") or ""))
    title_terms = priority_terms[:5] or ["additional", "obligation"]
    return " ".join(title_terms).replace("_", " ").upper()


def _polish_requirement(requirement: str) -> str:
    text = sanitize_requirement_text(requirement)
    replacements = [
        (r"\bmust\b", "shall"),
        (r"\bshould\b", "shall"),
        (r"\bneed to\b", "shall"),
        (r"\bneeds to\b", "shall"),
        (r"\bhas to\b", "shall"),
        (r"\bis responsible for\b", "shall be responsible for"),
        (r"\bshall be not\b", "shall not be"),
    ]
    for pattern, replacement in replacements:
        text = re.sub(pattern, replacement, text, flags=re.I)
    text = re.sub(r"\s+", " ", text).strip(" ,.;")
    if not text:
        return ""
    return text[0].upper() + text[1:] + "."


def _extract_day(text: str) -> str | None:
    match = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\b", text, re.I)
    if not match:
        return None
    day = int(match.group(1))
    if 10 <= day % 100 <= 20:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return f"{day}{suffix}"


def _extract_percent(text: str) -> str | None:
    match = re.search(r"\b(\d+(?:\.\d+)?)\s*(?:%|percent|percentage)\b", text, re.I)
    return f"{match.group(1)} percent" if match else None


def _extract_amount(text: str) -> str | None:
    match = re.search(r"(?:rs\.?|inr|\$)?\s*(\d+(?:,\d{3})*(?:\.\d+)?)", text, re.I)
    return match.group(1) if match else None


def _extract_duration(text: str) -> str | None:
    match = re.search(r"\b(\d+(?:\.\d+)?)\s*(days?|weeks?|months?|years?)\b", text, re.I)
    return f"{match.group(1)} {match.group(2).lower()}" if match else None


def patch_template_clause_values(original: str, requirement: str) -> tuple[str, dict[str, Any]]:
    """Patch changed values while preserving original template wording."""
    patched = original
    changes: list[dict[str, str]] = []

    req_day = _extract_day(requirement)
    if req_day:
        day_pattern = re.compile(r"\b\d{1,2}(?:st|nd|rd|th)?\b", re.I)
        original_match = day_pattern.search(patched)
        if original_match and original_match.group(0).lower() != req_day.lower():
            old = original_match.group(0)
            patched = patched[: original_match.start()] + req_day + patched[original_match.end():]
            changes.append({"type": "day", "old": old, "new": req_day})

    req_percent = _extract_percent(requirement)
    if req_percent and re.search(r"\bpercent|percentage|%\b", original, re.I):
        percent_pattern = re.compile(r"\b\d+(?:\.\d+)?\s*(?:%|percent|percentage)\b", re.I)
        original_match = percent_pattern.search(patched)
        if original_match and original_match.group(0).lower() != req_percent.lower():
            old = original_match.group(0)
            patched = patched[: original_match.start()] + req_percent + patched[original_match.end():]
            changes.append({"type": "percent", "old": old, "new": req_percent})

    req_duration = _extract_duration(requirement)
    if req_duration:
        duration_pattern = re.compile(r"\b\d+(?:\.\d+)?\s*(?:days?|weeks?|months?|years?)\b", re.I)
        original_match = duration_pattern.search(patched)
        if original_match and original_match.group(0).lower() != req_duration.lower():
            old = original_match.group(0)
            patched = patched[: original_match.start()] + req_duration + patched[original_match.end():]
            changes.append({"type": "duration", "old": old, "new": req_duration})

    req_amount = _extract_amount(requirement)
    if req_amount and any(k in original.lower() for k in ("amount", "salary", "rent", "fee", "deposit", "$", "inr", "rs")):
        amount_pattern = re.compile(r"(?:rs\.?|inr|\$)?\s*\d+(?:,\d{3})*(?:\.\d+)?", re.I)
        original_match = amount_pattern.search(patched)
        if original_match and original_match.group(0).strip() != req_amount:
            old = original_match.group(0)
            patched = patched[: original_match.start()] + req_amount + patched[original_match.end():]
            changes.append({"type": "amount", "old": old.strip(), "new": req_amount})

    return patched, {
        "changed": bool(changes),
        "changes": changes,
        "method": "deterministic_template_value_patch",
    }


def materialize_clause(
    requirement: str,
    matched_clause: ClauseRecord | None = None,
    matched_profile: dict[str, Any] | None = None,
    document_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Rewrite an existing matched clause only; never create a new clause."""
    clean_requirement = sanitize_requirement_text(requirement)
    if not matched_clause:
        return {
            "body": "",
            "semantic_label": infer_semantic_label(clean_requirement),
            "rewrite_confidence": 0.0,
            "method": "no_matched_clause",
            "error": "Matching policy or clause does not exist in the current agreement document.",
        }

    if has_llm_configured():
        payload = {
            "requirement": clean_requirement,
            "existing_clause": {
                "clause_id": matched_clause.clause_id,
                "section_title": matched_clause.section_title,
                "content": matched_clause.content,
                "placeholders": matched_clause.placeholders,
                "metadata": matched_clause.metadata,
            },
            "matched_profile": matched_profile or {},
            "document_context": document_context,
        }
        try:
            llm = get_chat_model(temperature=0)
            response = llm.invoke([
                SystemMessage(content=CLAUSE_REWRITE_PROMPT),
                HumanMessage(content=json.dumps(payload, indent=2)),
            ])
            content = response.content.strip()
            if "```" in content:
                content = re.sub(r"^```(?:json)?\s*", "", content)
                content = re.sub(r"\s*```$", "", content)
            data = json.loads(content)
            body = str(data.get("body") or "").strip()
            if body:
                return {
                    "body": body,
                    "semantic_label": infer_semantic_label(clean_requirement),
                    "rewrite_confidence": float(data.get("rewrite_confidence", 0.85)),
                    "method": "llm_existing_clause_rewrite",
                }
        except Exception as exc:
            logger.warning("clause_materializer_llm_failed", error=str(exc))

    # Deterministic fallback still replaces only the matched clause text.
    # It uses the user's stated requirement as the replacement, never a new section.
    return {
        "body": _polish_requirement(clean_requirement),
        "semantic_label": infer_semantic_label(clean_requirement),
        "rewrite_confidence": 0.55,
        "method": "deterministic_existing_clause_replacement",
    }


def has_material_duplicate(
    generated_text: str,
    clauses: list[ClauseRecord],
    threshold: float = 0.86,
) -> tuple[bool, ClauseRecord | None, float]:
    from app.services.embedding_provider import get_embedding_service

    embedder = get_embedding_service()
    generated_vec = embedder.embed_query(generated_text)
    best_clause: ClauseRecord | None = None
    best_score = 0.0
    for clause in clauses:
        section_text = f"{clause.section_title or ''}\n{clause.content}"
        clause_vec = embedder.embed_query(section_text)
        dot = sum(a * b for a, b in zip(generated_vec, clause_vec))
        generated_norm = sum(a * a for a in generated_vec) ** 0.5 or 1.0
        clause_norm = sum(b * b for b in clause_vec) ** 0.5 or 1.0
        score = dot / (generated_norm * clause_norm)
        if score > best_score:
            best_score = score
            best_clause = clause
    return best_score >= threshold, best_clause, round(best_score, 3)
