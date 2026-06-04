"""Final contract validation before approved export."""

from __future__ import annotations

import re
from typing import Any


EXECUTION_PATTERNS = {
    "witness_blocks": re.compile(r"\bIN\s+WITNESS\s+WHEREOF\b", re.I),
    "signature_blocks": re.compile(r"\bSignature\s*:", re.I),
    "execution_sections": re.compile(r"^\s*(?:EXECUTION|SIGNATURES?|WITNESS(?:ES)?)\s*$", re.I | re.M),
}


def validate_final_generation(draft_text: str, assembly_report: dict[str, Any] | None) -> dict[str, Any]:
    report = assembly_report or {}
    requirement_report = report.get("requirement_resolution") or report.get("requirement_tracking") or {}
    requirements = requirement_report.get("requirements") or []
    coverage = requirement_report.get("coverage_validation") or _build_coverage(requirements)
    duplicate_clause_report = _duplicate_clause_report(draft_text)
    execution_report = _execution_block_report(draft_text)
    insertion_report = _insertion_report(requirement_report)
    outcome_report = _outcome_report(requirements)
    contradiction_report = _contradiction_report(requirement_report)

    flags: list[str] = []
    for section in (coverage, duplicate_clause_report, execution_report, insertion_report, outcome_report, contradiction_report):
        flags.extend(section.get("flags", []))

    return {
        "passed": not flags,
        "flags": flags,
        "requirement_coverage": {
            "total_requirements": coverage.get("total_requirements", 0),
            "resolved_requirements": coverage.get("resolved_requirements", []),
            "human_review_requirements": coverage.get("human_review_requirements", []),
            "contradiction_requirements": coverage.get("contradiction_requirements", []),
            "missing_requirements": coverage.get("missing_requirements", []),
        },
        "duplicates": duplicate_clause_report,
        "execution_blocks": execution_report,
        "insertions": insertion_report,
        "outcomes": outcome_report,
        "contradictions": contradiction_report,
    }


def _build_coverage(requirements: list[dict[str, Any]]) -> dict[str, Any]:
    resolved = [
        item
        for item in requirements
        if item.get("decision") in {"PATCH_EXISTING_CLAUSE", "INSERT_POLICY_CLAUSE", "ALREADY_SATISFIED"}
    ]
    human_review = [item for item in requirements if item.get("decision") == "HUMAN_REVIEW"]
    contradictions = [item for item in requirements if item.get("decision") == "CONTRADICTION_REVIEW"]
    counted = len(resolved) + len(human_review) + len(contradictions)
    flags = []
    if counted != len(requirements):
        flags.append("Requirement outcome count does not equal total requirements")
    return {
        "passed": not flags,
        "flags": flags,
        "total_requirements": len(requirements),
        "resolved_requirements": resolved,
        "human_review_requirements": human_review,
        "contradiction_requirements": contradictions,
        "missing_requirements": [],
    }


def _duplicate_clause_report(draft_text: str) -> dict[str, Any]:
    paragraphs = [
        re.sub(r"\s+", " ", paragraph.strip())
        for paragraph in re.split(r"\n\s*\n", draft_text)
        if len(re.sub(r"\s+", " ", paragraph.strip())) > 25
    ]
    seen: dict[str, int] = {}
    duplicates: list[str] = []
    for paragraph in paragraphs:
        key = re.sub(r"^\d+(?:\.\d+)*\.\s+", "", paragraph.lower())
        if key in seen:
            duplicates.append(paragraph[:160])
        seen[key] = seen.get(key, 0) + 1
    flags = [f"Duplicated clause found: {item}..." for item in duplicates]
    return {"passed": not flags, "flags": flags, "duplicate_count": len(duplicates), "duplicates": duplicates}


def _execution_block_report(draft_text: str) -> dict[str, Any]:
    counts = {name: len(pattern.findall(draft_text)) for name, pattern in EXECUTION_PATTERNS.items()}
    flags: list[str] = []
    if counts["witness_blocks"] > 1:
        flags.append("Duplicated witness blocks found")
    if counts["signature_blocks"] > 1:
        flags.append("Duplicated signature blocks found")
    if counts["execution_sections"] > 1:
        flags.append("Duplicated execution sections found")
    return {"passed": not flags, "flags": flags, **counts}


def _insertion_report(requirement_report: dict[str, Any]) -> dict[str, Any]:
    inserted = requirement_report.get("inserted_clauses") or []
    flags: list[str] = []
    for item in inserted:
        if not item.get("target_clause_id") or not item.get("target_section"):
            flags.append(f"Inserted clause {item.get('clause_id')} does not belong to exactly one section")
    return {"passed": not flags, "flags": flags, "inserted_count": len(inserted)}


def _outcome_report(requirements: list[dict[str, Any]]) -> dict[str, Any]:
    allowed = {
        "PATCH_EXISTING_CLAUSE",
        "INSERT_POLICY_CLAUSE",
        "ALREADY_SATISFIED",
        "HUMAN_REVIEW",
        "CONTRADICTION_REVIEW",
    }
    flags = [
        f"{item.get('requirement_id') or item.get('requirement')} has no valid final outcome"
        for item in requirements
        if item.get("decision") not in allowed
    ]
    return {"passed": not flags, "flags": flags, "checked": len(requirements)}


def _contradiction_report(requirement_report: dict[str, Any]) -> dict[str, Any]:
    contradictions = requirement_report.get("contradiction_requirements") or [
        item for item in requirement_report.get("requirements", []) if item.get("decision") == "CONTRADICTION_REVIEW"
    ]
    flags = []
    if contradictions:
        flags.append("Unresolved contradiction review entries exist")
    return {"passed": not flags, "flags": flags, "contradiction_count": len(contradictions)}
