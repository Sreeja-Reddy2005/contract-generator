"""Load contract catalog (categories, intents, requirement topics) from JSON."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.core.config import get_settings

DEFAULT_CONTRACT_CATALOG: dict[str, Any] = {
    "categories": [
        {"id": "employment", "label": "Employee Agreement", "keywords": ["employment", "employee", "employer", "salary"]},
        {"id": "mutual_nda", "label": "Mutual NDA", "keywords": ["mutual", "nda", "confidential", "non-disclosure"]},
        {"id": "nda", "label": "NDA / Confidentiality", "keywords": ["nda", "confidential", "non-disclosure"]},
        {"id": "rental_agreement", "label": "Rental Agreement", "keywords": ["rent", "lease", "tenant", "landlord", "rental"]},
        {"id": "vendor", "label": "Vendor / MSA Agreement", "keywords": ["vendor", "supplier", "msa", "services"]},
    ],
    "intents": [
        {"id": "new_agreement", "label": "New Agreement"},
        {"id": "renewal", "label": "Renewal / Extension"},
        {"id": "amendment", "label": "Amendment"},
        {"id": "mutual_nda", "label": "Mutual NDA"},
        {"id": "unilateral_nda", "label": "Unilateral NDA"},
    ],
    "party_roles": [
        "Landlord",
        "Tenant",
        "Employer",
        "Employee",
        "Vendor",
        "Client",
        "Disclosing Party",
        "Receiving Party",
        "Company",
        "Counterparty",
    ],
    "contextual_party_roles": {
        "employment": {"party_a_roles": ["Employer", "Company"], "party_b_roles": ["Employee"]},
        "rental_agreement": {"party_a_roles": ["Landlord"], "party_b_roles": ["Tenant"]},
        "nda": {"party_a_roles": ["Disclosing Party", "Company"], "party_b_roles": ["Receiving Party"]},
        "vendor": {"party_a_roles": ["Company", "Client"], "party_b_roles": ["Vendor", "Supplier"]},
        "general": {"party_a_roles": ["Company", "Counterparty"], "party_b_roles": ["Counterparty", "Client"]}
    },
    "requirement_topics": [
        {"id": "utilities", "label": "Utilities & Bills", "keywords": ["electricity", "utility", "utilities", "water bill", "gas bill"]},
        {"id": "payment_schedule", "label": "Payment Schedule", "keywords": ["paid by", "due date", "5th of every month", "rent due", "late fee"]},
        {"id": "tax", "label": "Tax / Increments", "keywords": ["tax", "gst", "vat", "increment", "percentage increase"]},
        {"id": "pet_policy", "label": "Pet Policy", "keywords": ["pet", "pets", "animal"]},
        {"id": "furniture_damage", "label": "Furniture / Property Damage", "keywords": ["furniture", "fixture", "damage", "wear and tear"]},
        {"id": "property_alterations", "label": "Property Alterations", "keywords": ["alteration", "alterations", "painting", "modification", "renovation", "structural changes", "prior written consent"]},
        {"id": "move_out_notice", "label": "Move-Out Notice", "keywords": ["vacating", "vacate", "move-out", "move out", "written notice before vacating", "notice before leaving"]},
        {"id": "appliance", "label": "Appliance Maintenance", "keywords": ["appliance", "maintenance", "repair"]},
        {"id": "security_deposit", "label": "Security Deposit", "keywords": ["security deposit", "deposit", "refund"]},
        {"id": "confidentiality", "label": "Confidentiality", "keywords": ["confidential", "proprietary", "trade secret"]},
        {"id": "return_or_destruction", "label": "Return / Destruction of Confidential Information", "keywords": ["return confidential", "destroy confidential", "destruction", "return or destroy", "copies", "derivative materials"]},
        {"id": "return_of_property", "label": "Return of Company Property", "keywords": ["return property", "company property", "employer property", "devices", "documents", "equipment", "return all company"]},
        {"id": "survival_clause", "label": "Survival Clause", "keywords": ["survive", "survival", "after termination", "expiration"]},
        {"id": "non_solicitation", "label": "Non-Solicitation", "keywords": ["non-solicit", "non solicitation", "solicit employee", "solicit client"]},
        {"id": "injunctive_relief", "label": "Injunctive Relief", "keywords": ["injunction", "injunctive", "equitable relief", "irreparable harm"]},
        {"id": "limitation_of_liability", "label": "Limitation of Liability", "keywords": ["limitation of liability", "liability cap", "indirect damages", "consequential damages"]},
        {"id": "data_retention", "label": "Data Retention", "keywords": ["data retention", "retain data", "retention period", "delete data", "erase data"]},
    ],
}


@lru_cache
def get_contract_catalog() -> dict[str, Any]:
    path = get_settings().data_dir / "catalog" / "contract_catalog.json"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(DEFAULT_CONTRACT_CATALOG, indent=2), encoding="utf-8")
        return DEFAULT_CONTRACT_CATALOG

    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        path.write_text(json.dumps(DEFAULT_CONTRACT_CATALOG, indent=2), encoding="utf-8")
        return DEFAULT_CONTRACT_CATALOG


def list_categories() -> list[dict[str, Any]]:
    return get_contract_catalog().get("categories", [])


def list_intents() -> list[dict[str, Any]]:
    return get_contract_catalog().get("intents", [])


def list_party_roles() -> list[str]:
    return get_contract_catalog().get("party_roles", [])


def list_requirement_topics() -> list[dict[str, Any]]:
    return get_contract_catalog().get("requirement_topics", [])


def list_templates() -> list[dict[str, str]]:
    """Return actual ingested template document ids and display labels."""
    from app.services.metadata_store import get_metadata_store

    templates: list[dict[str, str]] = []
    for doc in get_metadata_store().list_document_types():
        if (doc.metadata or {}).get("document_role") == "policy":
            continue
        templates.append({"id": doc.document_type_id, "label": doc.display_name})
    return templates


def get_contextual_party_roles(category: str | None) -> dict[str, list[str]]:
    """Get party role options filtered by category."""
    if not category:
        all_roles = get_contract_catalog().get("party_roles", [])
        return {"party_a_roles": all_roles, "party_b_roles": all_roles}
    contextual = get_contract_catalog().get("contextual_party_roles", {})
    category_roles = contextual.get(category.lower())
    if category_roles:
        return category_roles
    all_roles = get_contract_catalog().get("party_roles", [])
    return {"party_a_roles": all_roles, "party_b_roles": all_roles}
