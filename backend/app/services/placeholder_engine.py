"""Dynamic placeholder detection - no hardcoded field names."""

import re
from typing import Any

from app.models.schemas import PlaceholderField

# Universal placeholder patterns (not contract-specific)
PLACEHOLDER_PATTERNS = [
    re.compile(r"\{\{([a-zA-Z0-9_\-\.\s]+)\}\}"),           # {{company_name}}
    re.compile(r"\[\[([a-zA-Z0-9_\-\.\s]+)\]\]"),           # [[company_name]]
    re.compile(r"<<([a-zA-Z0-9_\-\.\s]+)>>"),               # <<company_name>>
    re.compile(r"\[([A-Z][A-Z0-9_\s]{1,50})\]"),             # [COMPANY NAME]
    re.compile(r"<([A-Z][A-Z0-9_\s]{1,50})>"),               # <COMPANY NAME>
    re.compile(r"\{([a-zA-Z][a-zA-Z0-9_]*)\}"),             # {companyName}
    re.compile(r"___+([A-Z0-9_]+)___+"),                    # ___PLACEHOLDER___
    re.compile(r"\$\{([a-zA-Z0-9_\-\.]+)\}"),               # ${variable}
]


def _normalize_name(raw: str) -> str:
    name = raw.strip()
    name = re.sub(r"\s+", "_", name)
    name = re.sub(r"[^\w\-\.]", "", name, flags=re.UNICODE)
    return name.lower() if name.isupper() or "_" in name else name


def normalize_placeholder_name(raw: str) -> str:
    """Public normalizer used to keep frontend/backend placeholder keys aligned."""
    return _normalize_name(raw)


def is_valid_placeholder_name(name: str) -> bool:
    normalized = normalize_placeholder_name(name)
    return bool(normalized) and len(normalized) >= 2 and not re.fullmatch(r"_+", normalized)


def _humanize(name: str) -> str:
    label = re.sub(r"[_\-\.]", " ", name)
    return label.strip().title()


def detect_placeholders(text: str) -> list[str]:
    """Extract unique placeholder names from text."""
    found: set[str] = set()
    for pattern in PLACEHOLDER_PATTERNS:
        for match in pattern.finditer(text):
            normalized = _normalize_name(match.group(1))
            if normalized and len(normalized) >= 2 and not re.fullmatch(r"_+", normalized):
                found.add(normalized)
    return sorted(found)


def build_schema_from_placeholders(
    placeholders: list[str],
    existing_metadata: dict[str, Any] | None = None,
) -> list[PlaceholderField]:
    """Build dynamic form schema from detected placeholders."""
    existing_metadata = existing_metadata or {}
    field_overrides: dict[str, dict[str, Any]] = existing_metadata.get("field_overrides", {})

    fields: list[PlaceholderField] = []
    seen: set[str] = set()

    for name in placeholders:
        if name in seen:
            continue
        seen.add(name)
        override = field_overrides.get(name, {})
        fields.append(
            PlaceholderField(
                name=name,
                label=override.get("label") or _humanize(name),
                field_type=override.get("field_type", _infer_field_type(name)),
                required=override.get("required", True),
                default_value=override.get("default_value"),
                description=override.get("description"),
            )
        )
    return fields


def build_schema_from_clauses(clauses: list[Any], existing_metadata: dict[str, Any] | None = None) -> list[PlaceholderField]:
    """Build schema from stored clause text and optional-clause metadata."""
    all_placeholders: set[str] = set()
    required_placeholders: set[str] = set()
    optional_placeholders: set[str] = set()

    for clause in clauses:
        section_title = getattr(clause, "section_title", None) or ""
        content = getattr(clause, "content", "") or ""
        metadata = getattr(clause, "metadata", {}) or {}
        clause_placeholders = set(getattr(clause, "placeholders", []) or [])
        clause_placeholders.update(detect_placeholders(f"{section_title}\n{content}"))
        all_placeholders.update(clause_placeholders)
        if metadata.get("is_optional"):
            optional_placeholders.update(clause_placeholders)
        else:
            required_placeholders.update(clause_placeholders)

    schema_metadata = dict(existing_metadata or {})
    field_overrides = dict(schema_metadata.get("field_overrides", {}))
    for placeholder in optional_placeholders - required_placeholders:
        override = dict(field_overrides.get(placeholder, {}))
        override.setdefault("required", False)
        field_overrides[placeholder] = override
    schema_metadata["field_overrides"] = field_overrides
    return build_schema_from_placeholders(sorted(all_placeholders), schema_metadata)


def _infer_field_type(name: str) -> str:
    lower = name.lower()
    if any(k in lower for k in ("date", "effective", "expir", "deadline")):
        return "date"
    if any(k in lower for k in ("email", "e_mail")):
        return "email"
    if any(k in lower for k in ("amount", "price", "fee", "salary", "payment")):
        return "number"
    if any(k in lower for k in ("state", "country", "address", "city")):
        return "text"
    if any(k in lower for k in ("duration", "term", "period", "years", "months")):
        return "text"
    return "text"


def fill_placeholders(text: str, values: dict[str, Any]) -> tuple[str, list[str], list[str]]:
    """
    Deterministic placeholder filling (no LLM).
    Returns (filled_text, filled_keys, missing_keys).
    """
    normalized_values = {_normalize_name(k): str(v) for k, v in values.items() if v is not None}
    missing: set[str] = set()
    result = text

    for pattern in PLACEHOLDER_PATTERNS:
        def replacer(match: re.Match[str]) -> str:
            key = _normalize_name(match.group(1))
            if key in normalized_values:
                return normalized_values[key]
            missing.add(key)
            return match.group(0)

        result = pattern.sub(replacer, result)

    all_placeholders = set(detect_placeholders(text))
    for key in all_placeholders:
        if key not in normalized_values:
            missing.add(key)

    filled = [k for k in all_placeholders if k in normalized_values]
    return result, filled, sorted(missing)


def format_placeholder(name: str, style: str = "mustache") -> str:
    styles = {
        "mustache": f"{{{{{name}}}}}",
        "brackets": f"[[{name}]]",
        "angle": f"<<{name}>>",
    }
    return styles.get(style, styles["mustache"])
