"""Validation Agent - ensures placeholders filled and legal text integrity."""

import json
import re

from langchain_core.messages import HumanMessage, SystemMessage

from app.agents.prompts import VALIDATION_SYSTEM_PROMPT
from app.agents.state import ContractWorkflowState
from app.core.config import get_settings
from app.core.logging_config import get_logger
from app.models.schemas import WorkflowStatus
from app.services.metadata_store import get_metadata_store
from app.services.integrity_checker import verify_grounding
from app.services.llm_provider import get_chat_model, has_llm_configured
from app.services.placeholder_engine import detect_placeholders, fill_placeholders, is_valid_placeholder_name
from app.services.special_conditions import (
    remove_special_conditions_section,
    validate_requirement_tracking,
    validate_special_conditions,
)
from app.services.document_graph import is_policy_topic_allowed

logger = get_logger(__name__)


def validation_node(state: ContractWorkflowState) -> ContractWorkflowState:
    job_id = state.get("job_id", "")
    draft = state.get("draft_text", "")
    clauses = state.get("retrieved_clauses", [])
    form_data = state.get("form_data", {})
    original = state.get("original_clause_text", "")

    logger.info("validation_agent_start", job_id=job_id)

    assembly_report = state.get("assembly_report", {})
    report = _deterministic_validation(draft, clauses, form_data)
    numbering_report = _validate_numbering(draft)
    duplicate_report = _detect_duplicate_clauses(draft)
    hierarchy_report = _validate_hierarchy(draft)
    cross_reference_report = validate_cross_references(draft)
    standard_draft = remove_special_conditions_section(draft)
    grounding = verify_grounding(standard_draft, clauses)
    special_conditions_report = validate_special_conditions(
        assembly_report.get("special_conditions"),
        state.get("requirements_text", ""),
        state.get("collected_requirements", {}),
    )
    requirement_tracking_report = validate_requirement_tracking(
        draft,
        assembly_report.get("requirement_tracking"),
    )
    clause_replacement_report = _validate_clause_replacement(
        draft,
        assembly_report.get("requirement_tracking"),
        clauses,
    )
    policy_metadata_report = _validate_policy_metadata(
        clauses,
        assembly_report.get("requirement_tracking"),
    )
    report["grounding"] = grounding
    report["special_conditions"] = special_conditions_report
    report["requirement_tracking"] = requirement_tracking_report
    report["clause_replacement"] = clause_replacement_report
    report["numbering"] = numbering_report
    report["hierarchy"] = hierarchy_report
    report["cross_references"] = cross_reference_report
    report["policy_metadata"] = policy_metadata_report
    report["duplicate_clauses"] = duplicate_report
    report["assembly_report"] = assembly_report
    if not special_conditions_report["passed"]:
        report["integrity_violations"].extend(special_conditions_report["flags"])
        report["passed"] = False
    if not requirement_tracking_report["passed"]:
        report["integrity_violations"].extend(requirement_tracking_report["flags"])
        report["passed"] = False
    if not clause_replacement_report["passed"]:
        report["integrity_violations"].extend(clause_replacement_report["flags"])
        report["passed"] = False
    if not numbering_report["passed"]:
        report["integrity_violations"].extend(numbering_report["flags"])
        report["passed"] = False
    if not duplicate_report["passed"]:
        report["integrity_violations"].extend(duplicate_report["flags"])
        report["passed"] = False
    if not hierarchy_report["passed"]:
        report["integrity_violations"].extend(hierarchy_report["flags"])
        report["passed"] = False
    if not cross_reference_report["passed"]:
        report["integrity_violations"].extend(cross_reference_report["flags"])
        report["passed"] = False
    if not policy_metadata_report["passed"]:
        report["integrity_violations"].extend(policy_metadata_report["flags"])
        report["passed"] = False

    settings = get_settings()
    if has_llm_configured(settings) and not report["passed"]:
        try:
            llm_report = _llm_validation(draft, original, form_data, settings)
            report = {**report, **llm_report}
        except Exception as exc:
            logger.warning("validation_llm_failed", error=str(exc))

    missing = [
        item
        for item in report.get("missing_placeholders", []) + report.get("unfilled_in_draft", [])
        if is_valid_placeholder_name(str(item))
    ]
    status = WorkflowStatus.VALIDATED if report.get("passed") else WorkflowStatus.FAILED_VALIDATION

    store = get_metadata_store()
    store.update_job(
        job_id,
        status=status,
        validation_report=report,
        placeholders_missing=sorted(set(missing)),
    )

    return {
        **state,
        "status": status,
        "validation_report": report,
        "placeholders_missing": sorted(set(missing)),
        "requires_human_review": True,
        "error": None,
    }


def _deterministic_validation(draft: str, clauses, form_data: dict) -> dict:
    missing: list[str] = []
    unfilled: list[str] = []
    integrity_violations: list[str] = []

    draft_placeholders = detect_placeholders(draft)
    for ph in draft_placeholders:
        normalized = ph.lower()
        form_keys = {k.lower(): v for k, v in form_data.items()}
        if normalized not in form_keys or not form_keys[normalized]:
            unfilled.append(ph)

    for clause in clauses:
        _, _, clause_missing = fill_placeholders(clause.content, form_data)
        missing.extend(clause_missing)

        source_clean = re.sub(r"\s+", " ", clause.content.lower())
        if clause.section_title:
            section = clause.section_title.lower()
            if section not in draft.lower():
                integrity_violations.append(f"Section header may be missing: {clause.section_title}")

    passed = len(unfilled) == 0 and len(integrity_violations) == 0

    return {
        "passed": passed,
        "missing_placeholders": sorted(set(missing)),
        "unfilled_in_draft": sorted(set(unfilled)),
        "integrity_violations": integrity_violations,
        "summary": "Validation passed" if passed else "Validation found issues requiring review",
    }


def _validate_numbering(draft: str) -> dict:
    numbers: list[int] = []
    for line in draft.splitlines():
        match = re.match(r"^\s*(\d+)\.\s+[A-Z][A-Z0-9 ,/&()'-]{2,}$", line.strip())
        if match:
            numbers.append(int(match.group(1)))

    flags: list[str] = []
    if numbers:
        expected = list(range(numbers[0], numbers[0] + len(numbers)))
        if numbers != expected:
            flags.append(f"Top-level section numbering is not sequential: {numbers}")

    return {"passed": not flags, "flags": flags, "section_numbers": numbers}


def _detect_duplicate_clauses(draft: str) -> dict:
    paragraphs = [
        re.sub(r"\s+", " ", p.strip().lower())
        for p in re.split(r"\n\s*\n", draft)
        if len(re.sub(r"\s+", " ", p.strip())) > 80
    ]
    seen: dict[str, int] = {}
    duplicates: list[str] = []
    for paragraph in paragraphs:
        key = re.sub(r"^\d+\.\s+", "", paragraph)
        if key in seen:
            duplicates.append(paragraph[:140])
        seen[key] = seen.get(key, 0) + 1
    flags = [f"Potential duplicate clause: {d}..." for d in duplicates]
    return {"passed": not flags, "flags": flags, "duplicate_count": len(duplicates)}


def _validate_hierarchy(draft: str) -> dict:
    flags: list[str] = []
    seen: set[str] = set()
    previous_parts: list[int] = []
    for line in draft.splitlines():
        match = re.match(r"^\s*(\d+(?:\.\d+)*)\.\s+\S+", line.strip())
        if not match:
            continue
        number = match.group(1)
        if number in seen:
            flags.append(f"Duplicate section number: {number}")
        seen.add(number)
        parts = [int(p) for p in number.split(".")]
        if len(parts) > 1:
            parent = ".".join(str(p) for p in parts[:-1])
            if parent not in seen:
                flags.append(f"Subsection {number} appears before parent section {parent}")
        if previous_parts and len(parts) == len(previous_parts):
            if parts[:-1] == previous_parts[:-1] and parts[-1] > previous_parts[-1] + 1:
                flags.append(f"Section numbering skips from {'.'.join(map(str, previous_parts))} to {number}")
        previous_parts = parts
    return {"passed": not flags, "flags": flags, "section_count": len(seen)}


def extract_cross_references(text: str) -> list[dict[str, str]]:
    """Extract common legal cross-reference forms from a draft."""
    patterns = [
        ("section", re.compile(r"\b(?:see|refer to|under|in|pursuant to)?\s*Section\s+(\d+(?:\.\d+)*)\b", re.I)),
        ("clause", re.compile(r"\b(?:see|refer to|under|in|pursuant to)?\s*Clause\s+(\d+(?:\.\d+)*)\b", re.I)),
        ("article", re.compile(r"\b(?:see|refer to|as defined in|under)?\s*Article\s+([IVXLC]+|\d+)\b", re.I)),
        ("schedule", re.compile(r"\b(?:see|refer to|under)?\s*Schedule\s+([A-Z])\b", re.I)),
        ("appendix", re.compile(r"\b(?:see|refer to|under)?\s*Appendix\s+([A-Z])\b", re.I)),
    ]
    refs: list[dict[str, str]] = []
    for ref_type, pattern in patterns:
        for match in pattern.finditer(text):
            refs.append({
                "type": ref_type,
                "target": match.group(1).upper(),
                "text": match.group(0).strip(),
            })
    return refs


def _extract_reference_targets(text: str) -> dict[str, set[str]]:
    targets: dict[str, set[str]] = {
        "section": set(),
        "clause": set(),
        "article": set(),
        "schedule": set(),
        "appendix": set(),
    }
    for line in text.splitlines():
        stripped = line.strip()
        number = re.match(r"^(\d+(?:\.\d+)*)\.\s+\S+", stripped)
        if number:
            targets["section"].add(number.group(1).upper())
            targets["clause"].add(number.group(1).upper())
        article = re.match(r"^ARTICLE\s+([IVXLC]+|\d+)\b", stripped, re.I)
        if article:
            targets["article"].add(article.group(1).upper())
        schedule = re.match(r"^(?:OPTIONAL\s+)?SCHEDULE\s+([A-Z])\b", stripped, re.I)
        if schedule:
            targets["schedule"].add(schedule.group(1).upper())
        appendix = re.match(r"^APPENDIX\s+([A-Z])\b", stripped, re.I)
        if appendix:
            targets["appendix"].add(appendix.group(1).upper())
    return targets


def validate_cross_references(draft: str, renumber_map: dict[str, str] | None = None) -> dict:
    """Validate references like Section 7, Clause 4.2, Article III, Schedule B."""
    renumber_map = renumber_map or {}
    references = extract_cross_references(draft)
    targets = _extract_reference_targets(draft)
    flags: list[str] = []
    warnings: list[str] = []
    resolved: list[dict[str, str]] = []
    broken: list[dict[str, str]] = []

    for ref in references:
        ref_type = ref["type"]
        target = renumber_map.get(ref["target"], ref["target"]).upper()
        if target in targets.get(ref_type, set()):
            resolved.append({**ref, "resolved_target": target})
        else:
            broken.append(ref)
            flags.append(f"Broken cross-reference: {ref['text']}")

    return {
        "passed": not flags,
        "flags": flags,
        "warnings": warnings,
        "references": references,
        "resolved": resolved,
        "broken": broken,
        "targets": {k: sorted(v) for k, v in targets.items()},
    }


def _validate_policy_metadata(clauses, requirement_tracking: dict | None) -> dict:
    required = {"policy_id", "version", "source_document", "last_updated"}
    flags: list[str] = []
    warnings: list[str] = []
    checked = 0

    for clause in clauses:
        if clause.metadata.get("source_document") != "policy":
            continue
        checked += 1
        missing = sorted(required - set(clause.metadata))
        if missing:
            flags.append(f"Policy clause {clause.clause_id} missing metadata: {', '.join(missing)}")

    tracking = requirement_tracking or {}
    registry = tracking.get("policy_registry") or {}
    for missing_policy in registry.get("missing_policy_files", []) or []:
        warnings.append(f"Configured policy document missing: {missing_policy}")

    for item in tracking.get("requirements", []) or []:
        if item.get("source_document") != "policy":
            continue
        checked += 1
        metadata = item.get("policy_metadata") or {}
        missing = sorted(required - set(metadata))
        if missing:
            flags.append(f"{item.get('requirement_id')} policy metadata missing: {', '.join(missing)}")

    return {
        "passed": not flags,
        "flags": flags,
        "warnings": warnings,
        "checked_policy_clauses": checked,
        "policy_registry": registry,
    }


def template_content_preserved(original: str, replacement: str) -> dict:
    """Ensure template updates preserve most original wording."""
    original_words = re.findall(r"[a-z0-9]+", original.lower())
    replacement_words = re.findall(r"[a-z0-9]+", replacement.lower())
    if not original_words:
        return {"passed": True, "preservation_ratio": 1.0, "removed_terms": []}
    replacement_set = set(replacement_words)
    removed = [word for word in original_words if word not in replacement_set]
    preservation_ratio = (len(original_words) - len(removed)) / max(len(original_words), 1)
    return {
        "passed": preservation_ratio >= 0.75,
        "preservation_ratio": round(preservation_ratio, 4),
        "removed_terms": sorted(set(removed)),
    }


def _validate_clause_replacement(draft: str, requirement_tracking: dict | None, clauses) -> dict:
    tracking = requirement_tracking or {}
    requirements = tracking.get("requirements") or []
    if requirements and any("resolution_type" in item for item in requirements):
        flags: list[str] = []
        warnings: list[str] = []
        for item in requirements:
            resolution_type = item.get("resolution_type")
            rid = item.get("requirement") or item.get("requirement_id") or ""
            if resolution_type == "template":
                after = str(item.get("after_clause") or "").strip()
                before = str(item.get("before_clause") or "").strip()
                action = str(item.get("action") or "")
                if after and after not in draft:
                    flags.append(f"{rid} patched template clause was not found in draft")
                if action == "patched" and before and after and before == after:
                    flags.append(f"{rid} template patch did not change any values")
            elif resolution_type == "policy":
                source_clause = str(item.get("source_clause") or "").strip()
                after = str(item.get("after_clause") or "").strip()
                if source_clause and source_clause not in draft:
                    flags.append(f"{rid} source policy clause was not found in draft")
                if after and source_clause and after != source_clause:
                    flags.append(f"{rid} inserted clause differs from approved policy clause")
            elif resolution_type == "unresolved":
                warnings.append(f"{rid} unresolved; human review required")
            else:
                flags.append(f"{rid} has unknown requirement resolution type")
        return {
            "passed": not flags,
            "flags": flags,
            "warnings": warnings,
            "replacement_count": len([r for r in requirements if r.get("resolution_type") == "template"]),
            "policy_insertion_count": len([r for r in requirements if r.get("resolution_type") == "policy"]),
            "no_match_count": len([r for r in requirements if r.get("resolution_type") == "unresolved"]),
            "duplicate_blocked_count": 0,
            "conflict_count": 0,
        }
    source_numbers = [
        c.section_title
        for c in clauses
        if c.section_title and re.match(r"^\d+(?:\.\d+)*\.\s+", c.section_title.strip())
    ]
    draft_numbers = [
        line.strip()
        for line in draft.splitlines()
        if re.match(r"^\d+(?:\.\d+)*\.\s+", line.strip())
    ]
    flags: list[str] = []
    warnings: list[str] = []

    if source_numbers and source_numbers != draft_numbers[: len(source_numbers)]:
        flags.append("Section numbering or order changed during requirement replacement")

    approved_statuses = {
        "replaced_existing_clause",
        "updated_template_clause_value",
        "inserted_retrieved_policy_clause",
        "duplicate_policy_clause_skipped",
        "duplicate_policy_clause_blocked",
        "conflict_detected",
        "no_matching_policy",
        "no_approved_policy_found",
        "replacement_failed_no_change",
        "section_overload_blocked",
        "no_compatible_section",
        "placement_topic_mismatch",
    }

    for item in requirements:
        status = item.get("status")
        rid = item.get("requirement_id", "")
        if status in {"no_matching_policy", "no_approved_policy_found"}:
            warnings.append(f"{rid} no approved policy found")
            continue
        if status == "retrieval_insertion_mismatch":
            flags.append(f"{rid} retrieval/insertion integrity check failed")
            continue
        if status == "placement_topic_mismatch":
            flags.append(f"{rid} placement_topic_mismatch")
            continue
        if status not in approved_statuses:
            flags.append(f"{rid} was not handled through approved replacement or policy insertion")
            continue
        if status == "section_overload_blocked":
            warnings.append(f"{rid} section overload blocked insertion")
            continue
        if status == "no_compatible_section":
            warnings.append(f"{rid} no compatible section exists for retrieved policy clause")
            continue
        if status == "duplicate_policy_clause_skipped":
            warnings.append(f"{rid} skipped because the same policy clause was already inserted")
            continue
        if status == "duplicate_policy_clause_blocked":
            duplicate = item.get("duplicate_check") or {}
            if not duplicate.get("is_duplicate"):
                flags.append(f"{rid} duplicate block has no duplicate evidence")
            else:
                warnings.append(f"{rid} blocked as a near-identical duplicate")
            continue
        if status == "conflict_detected":
            conflict = item.get("conflict") or {}
            if not conflict.get("has_conflict"):
                flags.append(f"{rid} conflict block has no conflict evidence")
            else:
                warnings.append(f"{rid} blocked because a legal conflict was detected")
            continue
        if status == "replacement_failed_no_change":
            warnings.append(f"{rid} matched an agreement clause, but replacement was not applied")
            continue
        if status == "updated_template_clause_value":
            original = str(item.get("original_text") or "").strip()
            replacement = str(item.get("replacement_text") or "").strip()
            preservation = template_content_preserved(original, replacement)
            if not replacement or replacement not in draft:
                flags.append(f"{rid} updated template clause text was not found in draft")
            if not preservation["passed"]:
                flags.append(f"{rid} template_content_preserved failed")
            item["template_content_preserved"] = preservation
            continue
        if not item.get("clause_id"):
            flags.append(f"{rid} has no matched clause id")
        replacement = str(item.get("replacement_text") or "").strip()
        if not replacement or replacement not in draft:
            flags.append(f"{rid} clause text was not found in draft")
        if status == "inserted_retrieved_policy_clause" and not item.get("target_clause_id"):
            flags.append(f"{rid} inserted policy clause has no target agreement clause")
        if status == "inserted_retrieved_policy_clause":
            trace = item.get("trace") or {}
            matched = str(trace.get("matched_clause") or item.get("original_text") or "").strip()
            inserted = str(trace.get("inserted_clause") or replacement).strip()
            if matched and inserted and matched != inserted:
                flags.append(f"{rid} inserted policy clause differs from retrieved policy clause")
            if inserted and replacement and inserted != replacement:
                flags.append(f"{rid} tracked inserted clause differs from rendered replacement text")
            policy_topic = item.get("policy_topic")
            section_topic = item.get("target_section_topic")
            if item.get("placement_valid") is False:
                flags.append(f"{rid} placement_topic_mismatch")
            if policy_topic and section_topic and not is_policy_topic_allowed(str(policy_topic), str(section_topic)):
                flags.append(
                    f"{rid} policy topic {policy_topic} is not compatible with target section topic {section_topic}"
                )
            priority_rank = item.get("priority_rank")
            if priority_rank is None:
                flags.append(f"{rid} inserted policy clause is missing placement priority metadata")
            elif int(priority_rank) >= 999:
                warnings.append(f"{rid} used a low-priority generic placement section")
            inserted_count = int(item.get("inserted_clause_count") or 0)
            overload_threshold = int(item.get("overload_threshold") or 999)
            topic_diversity = int(item.get("topic_diversity") or 0)
            if inserted_count >= overload_threshold:
                flags.append(f"{rid} target section exceeds overload threshold")
            if topic_diversity >= 3:
                warnings.append(f"{rid} target section contains high policy-topic diversity")
            if not item.get("policy_legal_order_role"):
                flags.append(f"{rid} inserted policy clause is missing legal role ordering metadata")

    return {
        "passed": not flags,
        "flags": flags,
        "warnings": warnings,
        "replacement_count": len([r for r in requirements if r.get("status") == "replaced_existing_clause"]),
        "policy_insertion_count": len([r for r in requirements if r.get("status") == "inserted_retrieved_policy_clause"]),
        "no_match_count": len([r for r in requirements if r.get("status") == "no_matching_policy"]),
        "duplicate_blocked_count": len([r for r in requirements if r.get("status") == "duplicate_policy_clause_blocked"]),
        "conflict_count": len([r for r in requirements if r.get("status") == "conflict_detected"]),
    }


def _llm_validation(draft: str, original: str, form_data: dict, settings) -> dict:
    llm = get_chat_model(temperature=0, settings=settings)
    messages = [
        SystemMessage(content=VALIDATION_SYSTEM_PROMPT),
        HumanMessage(content=f"FORM DATA:\n{json.dumps(form_data)}\n\nORIGINAL:\n{original}\n\nDRAFT:\n{draft}"),
    ]
    response = llm.invoke(messages)
    try:
        content = response.content.strip()
        if "```" in content:
            content = content.split("```")[1].replace("json", "").strip()
        return json.loads(content)
    except json.JSONDecodeError:
        return {"llm_summary": response.content}
