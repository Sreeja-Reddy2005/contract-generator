"""Workspace/session memory for a generation job.

This is a lightweight implementation that:
- creates a per-job workspace directory under DATA_DIR
- provides paths for artifacts

In production you could swap this for Redis/S3/DB-backed workspaces.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.core.config import Settings, get_settings


@dataclass(frozen=True)
class Workspace:
    job_id: str
    root: Path
    artifacts_dir: Path
    logs_dir: Path


def create_workspace(job_id: str, settings: Settings | None = None) -> Workspace:
    settings = settings or get_settings()
    settings.ensure_directories()
    root = settings.data_dir / "workspaces" / job_id
    artifacts = root / "artifacts"
    logs = root / "logs"
    artifacts.mkdir(parents=True, exist_ok=True)
    logs.mkdir(parents=True, exist_ok=True)
    return Workspace(job_id=job_id, root=root, artifacts_dir=artifacts, logs_dir=logs)

