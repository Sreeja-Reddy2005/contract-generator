#!/usr/bin/env python3
"""Seed sample NDA template into the vector store (run from project root)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.core.config import get_settings
from app.services.ingestion import get_ingestion_service


def main() -> None:
    settings = get_settings()
    sample = Path(__file__).resolve().parents[1] / "samples" / "sample_nda.txt"
    if not sample.exists():
        print(f"Sample not found: {sample}")
        sys.exit(1)

    service = get_ingestion_service()
    result = service.ingest_file(
        sample,
        display_name="Sample Mutual NDA",
        category="NDA",
        description="Sample template for development and testing",
    )
    print(result.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
