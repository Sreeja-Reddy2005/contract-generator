#!/usr/bin/env python3
"""Seed sample agreement templates in policy-registry order."""

import sys
import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DATA = PROJECT_ROOT / "backend" / "data"

os.environ.setdefault("DATA_DIR", str(BACKEND_DATA))
os.environ.setdefault("VECTOR_STORE_DIR", str(BACKEND_DATA / "vector_store"))
os.environ.setdefault("UPLOADS_DIR", str(BACKEND_DATA / "uploads"))
os.environ.setdefault("EXPORTS_DIR", str(BACKEND_DATA / "exports"))
os.environ.setdefault("METADATA_DIR", str(BACKEND_DATA / "metadata"))

sys.path.insert(0, str(PROJECT_ROOT / "backend"))

from app.services.ingestion import get_ingestion_service


SAMPLE_TEMPLATES = [
    {
        "path": "employee.txt",
        "document_type_id": "employee-agreement",
        "display_name": "Employment Agreement",
        "category": "employment",
        "metadata": {"catalog_category": "employment", "intent": "new_agreement", "agreement_type": "employment"},
        "policy_paths": ["employee_policies"],
    },
    {
        "path": "vendor_supplier.txt",
        "document_type_id": "vendor-supplier-agreement",
        "display_name": "Vendor and Supplier Agreement",
        "category": "vendor",
        "metadata": {"catalog_category": "vendor", "intent": "new_agreement", "agreement_type": "vendor"},
        "policy_paths": ["vendor_supplier_polices"],
    },
    {
        "path": "mutual_nda",
        "document_type_id": "mutual-nda",
        "display_name": "Mutual NDA Agreement",
        "category": "nda",
        "metadata": {"catalog_category": "nda", "intent": "mutual_nda", "agreement_type": "mutual_nda"},
        "policy_paths": ["mutual_policies"],
    },
    {
        "path": "sample_rental_agreement.txt",
        "document_type_id": "sample-rental-agreement",
        "display_name": "Residential Rental Agreement",
        "category": "rental_agreement",
        "metadata": {"catalog_category": "rental_agreement", "intent": "new_agreement", "agreement_type": "rental"},
        "policy_paths": ["rental_policies"],
    },
    {
        "path": "sample_nda.txt",
        "document_type_id": "sample-mutual-nda",
        "display_name": "Sample Mutual NDA",
        "category": "nda",
        "metadata": {"catalog_category": "nda", "intent": "mutual_nda", "agreement_type": "nda"},
        "policy_paths": ["nda_policies"],
    },
]


def main() -> None:
    root = PROJECT_ROOT / "samples"
    service = get_ingestion_service()

    for item in SAMPLE_TEMPLATES:
        path = root / item["path"]
        if not path.exists():
            print(f"SKIP missing template: {path}")
            continue
        result = service.ingest_file(
            path,
            document_type_id=item["document_type_id"],
            display_name=item["display_name"],
            category=item["category"],
            metadata=item["metadata"],
            policy_file_paths=[
                root / policy_path
                for policy_path in item.get("policy_paths", [])
                if (root / policy_path).exists()
            ],
        )
        print(f"{item['document_type_id']}:", result.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
