"""Normalize and validate user-provided inputs for orchestration.

Goals:
- Normalize keys/values into stable forms (booleans, dates, trimmed strings)
- Validate required placeholders dynamically from the template schema
- Provide a canonical requirements object for downstream agents
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from app.models.schemas import DocumentTypeMetadata, PlaceholderField


def normalize_form_data(raw: dict[str, Any]) -> dict[str, Any]:
    """Normalize keys and values without contract-type hardcoding."""
    normalized: dict[str, Any] = {}

    for key, value in (raw or {}).items():
        nk = _normalize_key(str(key))
        nv = _normalize_value(value)
        normalized[nk] = nv

    return normalized


def validate_against_schema(
    form_data: dict[str, Any],
    doc_type: DocumentTypeMetadata,
) -> tuple[bool, list[str], dict[str, Any]]:
    """Validate form data using dynamic placeholder schema from the template."""
    fields: list[PlaceholderField] = doc_type.placeholders or []
    required_fields = [f for f in fields if f.required]

    missing_required: list[str] = []
    for f in required_fields:
        if f.name not in form_data or _is_empty(form_data.get(f.name)):
            missing_required.append(f.name)

    # Optional: validate types (lightweight, best-effort).
    type_warnings: list[str] = []
    for f in fields:
        if f.name not in form_data or _is_empty(form_data.get(f.name)):
            continue
        expected = (f.field_type or "text").lower()
        v = form_data.get(f.name)
        if expected == "number" and not _is_number(v):
            type_warnings.append(f"Field '{f.name}' expected number")
        if expected == "date" and not _is_date(v):
            type_warnings.append(f"Field '{f.name}' expected date (YYYY-MM-DD)")
        if expected == "email" and isinstance(v, str) and "@" not in v:
            type_warnings.append(f"Field '{f.name}' expected email")

    ok = len(missing_required) == 0
    report = {
        "required_missing": missing_required,
        "type_warnings": type_warnings,
        "required_count": len(required_fields),
        "provided_count": len([k for k, v in form_data.items() if not _is_empty(v)]),
    }
    return ok, missing_required, report


def extract_user_requirements(
    form_data: dict[str, Any],
    requirements_text: str | None = None,
) -> dict[str, Any]:
    """Canonicalize common requirement keys without enforcing a fixed schema."""
    # Keep it generic: infer likely jurisdiction and toggles by key patterns.
    requirements: dict[str, Any] = {"raw": form_data}

    nl_parts: list[str] = []
    if requirements_text and requirements_text.strip():
        nl_parts.append(requirements_text.strip())
    for key in ("requirements_text", "business_requirements", "additional_requirements", "special_terms"):
        if key in form_data and form_data[key]:
            nl_parts.append(str(form_data[key]))
    if nl_parts:
        requirements["natural_language"] = " ".join(nl_parts)

    jurisdiction = _pick_first_value(form_data, ("governing_law_state", "governing_law", "jurisdiction", "state"))
    if jurisdiction:
        requirements["jurisdiction"] = jurisdiction

    duration = _pick_first_value(form_data, ("duration", "term", "agreement_duration"))
    if duration:
        requirements["duration"] = duration

    confidentiality_type = _pick_first_value(form_data, ("confidentiality_type", "nda_type"))
    if confidentiality_type:
        requirements["confidentiality_type"] = confidentiality_type

    requirements["include_flags"] = {
        k: v
        for k, v in form_data.items()
        if isinstance(v, (bool, str)) and (_normalize_key(k).startswith("include_") or _normalize_key(k).startswith("enable_"))
    }

    return requirements


def _normalize_key(key: str) -> str:
    key = key.strip()
    key = re.sub(r"\s+", "_", key)
    return key.lower()


def _normalize_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, (date, datetime)):
        return value.isoformat()[:10]
    if isinstance(value, str):
        s = value.strip()
        # Boolean strings
        sl = s.lower()
        if sl in ("true", "yes", "1", "on", "include", "enabled"):
            return True
        if sl in ("false", "no", "0", "off", "exclude", "disabled"):
            return False
        # ISO date coercion
        if _looks_like_iso_date(s):
            return s[:10]
        return s
    return value


def _looks_like_iso_date(s: str) -> bool:
    return bool(re.match(r"^\d{4}-\d{2}-\d{2}", s))


def _is_empty(v: Any) -> bool:
    if v is None:
        return True
    if isinstance(v, str) and v.strip() == "":
        return True
    return False


def _is_number(v: Any) -> bool:
    if isinstance(v, (int, float)):
        return True
    if isinstance(v, str):
        try:
            float(v)
            return True
        except ValueError:
            return False
    return False


def _is_date(v: Any) -> bool:
    if isinstance(v, (date, datetime)):
        return True
    if isinstance(v, str) and _looks_like_iso_date(v):
        return True
    return False


def _pick_first_value(form_data: dict[str, Any], keys: tuple[str, ...]) -> Any | None:
    for k in keys:
        nk = _normalize_key(k)
        for fk, fv in form_data.items():
            if _normalize_key(fk) == nk and not _is_empty(fv):
                return fv
    return None

