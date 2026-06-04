"""Dynamic template assembly from selected approved clauses."""

import re

from app.models.schemas import ClauseRecord
from app.services.clause_selector import DraftingPlan
from app.services.placeholder_engine import (
    detect_placeholders,
    fill_placeholders,
    normalize_placeholder_name,
)


def _has_value(values: dict, placeholder: str) -> bool:
    normalized = {
        normalize_placeholder_name(str(key)): value
        for key, value in values.items()
        if value is not None
    }
    value = normalized.get(normalize_placeholder_name(placeholder))
    return value is not None and str(value).strip() != ""


def _optional_clause_placeholders(clause: ClauseRecord) -> list[str]:
    placeholders = set(clause.placeholders or [])
    placeholders.update(detect_placeholders(f"{clause.section_title or ''}\n{clause.content}"))
    return sorted(placeholders)


def _should_include_clause(clause: ClauseRecord, form_data: dict) -> bool:
    if not clause.metadata.get("is_optional"):
        return True
    placeholders = _optional_clause_placeholders(clause)
    if not placeholders:
        return True
    return all(_has_value(form_data, placeholder) for placeholder in placeholders)


def remove_duplicate_execution_blocks(draft: str) -> str:
    """Keep a single final execution/signature block."""
    if not draft:
        return draft
    witness_pattern = re.compile(r"\n*\s*IN\s+WITNESS\s+WHEREOF\b.*", re.I | re.S)
    matches = list(re.finditer(r"IN\s+WITNESS\s+WHEREOF\b", draft, flags=re.I))
    if len(matches) > 1:
        first = matches[0].start()
        last = matches[-1].start()
        draft = draft[:first].rstrip() + "\n\n" + draft[last:].lstrip()

    signature_headers = list(re.finditer(r"^\s*(?:SIGNATURES?|EXECUTION|WITNESSES?)\s*$", draft, flags=re.I | re.M))
    if len(signature_headers) > 1:
        first = signature_headers[0].start()
        last = signature_headers[-1].start()
        draft = draft[:first].rstrip() + "\n\n" + draft[last:].lstrip()

    # If an extra witness block was left before the final execution block, remove it.
    parts = witness_pattern.split(draft, maxsplit=1)
    if len(parts) == 2 and re.search(r"^\s*WITNESSES?\s*$", parts[0], flags=re.I | re.M):
        parts[0] = re.sub(
            r"\n*\s*WITNESSES?\s*\n(?:.*\n?){0,8}$",
            "\n",
            parts[0].rstrip(),
            flags=re.I,
        )
        draft = "IN WITNESS WHEREOF".join(parts)
    return re.sub(r"\n{3,}", "\n\n", draft).strip()


class TemplateEngine:
    def filter_included_clauses(
        self,
        ordered_clauses: list[ClauseRecord],
        form_data: dict,
    ) -> list[ClauseRecord]:
        return [clause for clause in ordered_clauses if _should_include_clause(clause, form_data)]

    def assemble_from_plan(
        self,
        ordered_clauses: list[ClauseRecord],
        form_data: dict,
    ) -> tuple[str, dict[str, str], list[str]]:
        """Assemble customized agreement from selected clauses in legal sequence."""
        sections: list[str] = []
        all_filled: dict[str, str] = {}
        all_missing: list[str] = []

        for clause in self.filter_included_clauses(ordered_clauses, form_data):
            if clause.section_title:
                sections.append(f"\n{clause.section_title}\n")
            filled, filled_keys, missing = fill_placeholders(clause.content, form_data)
            sections.append(filled)
            for key in filled_keys:
                if key in form_data:
                    all_filled[key] = str(form_data[key])
            all_missing.extend(missing)

        draft = remove_duplicate_execution_blocks("\n\n".join(s for s in sections if s.strip()))
        return draft, all_filled, sorted(set(all_missing))

    def assemble_draft(
        self,
        clauses: list[ClauseRecord],
        form_data: dict,
        plan: DraftingPlan | None = None,
    ) -> tuple[str, dict[str, str], list[str]]:
        if plan and plan.sequence:
            by_id = {c.clause_id: c for c in clauses}
            ordered = [by_id[cid] for cid in plan.sequence if cid in by_id]
            return self.assemble_from_plan(ordered, form_data)
        sorted_clauses = sorted(clauses, key=lambda c: c.order_index)
        return self.assemble_from_plan(sorted_clauses, form_data)


def get_template_engine() -> TemplateEngine:
    return TemplateEngine()
