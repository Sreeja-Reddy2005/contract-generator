"""Reviewer feedback store for adaptive semantic placement learning."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.services.metadata_store import get_metadata_store


def _feedback_path() -> Path:
    settings = get_settings()
    settings.ensure_directories()
    path = settings.data_dir / "placement_feedback.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def record_review_feedback(
    job_id: str,
    approved: bool,
    edited_text: str | None = None,
    notes: str | None = None,
) -> dict[str, Any]:
    store = get_metadata_store()
    job = store.get_job(job_id)
    before = job.draft_text if job else ""
    edited = edited_text or before
    changed = bool(edited_text and edited_text != before)
    record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "job_id": job_id,
        "document_type_id": job.document_type_id if job else None,
        "approved": approved,
        "changed_by_reviewer": changed,
        "reviewer_notes": notes,
        "original_length": len(before or ""),
        "edited_length": len(edited or ""),
        "feedback_type": "accepted" if approved and not changed else "edited" if approved else "rejected",
    }
    with open(_feedback_path(), "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def load_recent_feedback(limit: int = 50) -> list[dict[str, Any]]:
    path = _feedback_path()
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()[-limit:]
    records: list[dict[str, Any]] = []
    for line in lines:
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return records

