"""Shared metadata and rule-based filters for retrieval and drafting."""

from __future__ import annotations

from typing import Any

from app.models.schemas import ClauseRecord


def form_bool(form_data: dict[str, Any], *keys: str) -> bool | None:
    for key in keys:
        for fk, fv in form_data.items():
            if fk.lower() == key.lower():
                if isinstance(fv, bool):
                    return fv
                if isinstance(fv, str):
                    lower = fv.lower().strip()
                    if lower in ("true", "yes", "1", "on", "include"):
                        return True
                    if lower in ("false", "no", "0", "off", "exclude"):
                        return False
    return None


def matches_jurisdiction(clause: ClauseRecord, form_data: dict[str, Any], jurisdiction: str | None) -> bool:
    """Filter clauses by jurisdiction tags when present."""
    tags = [str(t).lower() for t in clause.metadata.get("jurisdiction_tags", [])]
    if not tags:
        return True

    user_jurisdiction = jurisdiction
    if not user_jurisdiction:
        for fk, fv in form_data.items():
            if not fv:
                continue
            fl = fk.lower()
            if any(h in fl for h in ("state", "jurisdiction", "governing", "country", "venue")):
                user_jurisdiction = str(fv)
                break

    if not user_jurisdiction:
        return True

    uj = user_jurisdiction.lower()
    if uj in tags:
        return True
    # Generic clauses without strict jurisdiction lock still allowed
    if clause.metadata.get("jurisdiction_strict") is True and uj not in tags:
        return False
    return True


def matches_compliance(clause: ClauseRecord, compliance_policies: dict[str, Any]) -> bool:
    """Metadata-driven compliance filter from KB policies."""
    if not compliance_policies:
        return True

    required_tags = compliance_policies.get("required_clause_tags", [])
    if required_tags:
        clause_tags = clause.metadata.get("compliance_tags", [])
        if clause_tags and not any(t in clause_tags for t in required_tags):
            return False

    blocked_tags = compliance_policies.get("blocked_clause_tags", [])
    clause_tags = clause.metadata.get("compliance_tags", [])
    if blocked_tags and any(t in clause_tags for t in blocked_tags):
        return False

    return True


def should_include_optional(clause: ClauseRecord, form_data: dict[str, Any], routing: dict[str, Any]) -> bool:
    if not clause.metadata.get("is_optional"):
        return True

    if routing.get("optional_pipelines_enabled") is False:
        return False

    roles = clause.metadata.get("roles", [])
    for role in roles:
        flag = form_bool(form_data, f"include_{role}", f"enable_{role}", f"optional_{role}")
        if flag is not None:
            return flag

    for fk in form_data:
        fl = fk.lower()
        if fl.startswith("include_") or fl.startswith("enable_"):
            if any(r in fl for r in roles):
                return form_bool(form_data, fk) is not False

    global_optional = form_bool(form_data, "include_optional_clauses", "include_optional")
    if global_optional is False:
        return False
    return True


def detect_conflicts(clauses: list[ClauseRecord]) -> list[dict[str, Any]]:
    """
    Detect conflicting clauses using metadata exclusive_group / excludes.
    Returns list of conflict records for reporting (does not mutate clauses).
    """
    conflicts: list[dict[str, Any]] = []
    by_group: dict[str, list[ClauseRecord]] = {}

    for clause in clauses:
        group = clause.metadata.get("exclusive_group")
        if group:
            by_group.setdefault(str(group), []).append(clause)

    for group, members in by_group.items():
        if len(members) > 1:
            conflicts.append({
                "type": "exclusive_group",
                "group": group,
                "clause_ids": [c.clause_id for c in members],
                "message": f"Multiple clauses in exclusive group '{group}'",
            })

    # governing law role conflict heuristic
    governing = [c for c in clauses if "governing_law" in (c.metadata.get("roles") or [])]
    if len(governing) > 1:
        jurisdictions = {tuple(c.metadata.get("jurisdiction_tags", [])) for c in governing}
        if len(jurisdictions) > 1:
            conflicts.append({
                "type": "governing_law",
                "clause_ids": [c.clause_id for c in governing],
                "message": "Multiple governing law clauses with different jurisdiction tags",
            })

    return conflicts


def resolve_conflicts(clauses: list[ClauseRecord], form_data: dict[str, Any]) -> tuple[list[ClauseRecord], list[dict[str, Any]]]:
    """Keep highest order_index (or semantic rank if stored) per exclusive group."""
    conflicts = detect_conflicts(clauses)
    if not conflicts:
        return clauses, []

    remove_ids: set[str] = set()
    by_id = {c.clause_id: c for c in clauses}

    for conflict in conflicts:
        if conflict["type"] == "exclusive_group":
            ids = conflict["clause_ids"]
            ranked = sorted(ids, key=lambda cid: by_id[cid].order_index)
            # Keep first (lowest order_index = earlier in template), drop rest
            for cid in ranked[1:]:
                remove_ids.add(cid)

        if conflict["type"] == "governing_law":
            ids = conflict["clause_ids"]
            # Prefer clause matching user jurisdiction if possible
            user_j = None
            for fk, fv in form_data.items():
                if fk.lower() in ("governing_law_state", "jurisdiction", "governing_law", "state") and fv:
                    user_j = str(fv).lower()
                    break
            keep = ids[0]
            if user_j:
                for cid in ids:
                    tags = [t.lower() for t in by_id[cid].metadata.get("jurisdiction_tags", [])]
                    if user_j in tags:
                        keep = cid
                        break
            for cid in ids:
                if cid != keep:
                    remove_ids.add(cid)

    resolved = [c for c in clauses if c.clause_id not in remove_ids]
    return resolved, conflicts
