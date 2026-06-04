"""Match user basic details to the best approved template in the knowledge base."""

from __future__ import annotations

from typing import Any

from app.models.schemas import DocumentTypeMetadata
from app.services.contract_catalog import get_contract_catalog
from app.services.metadata_store import get_metadata_store
from app.services.vector_store import get_vector_store


def _normalize_category(value: str | None) -> str:
    normalized = (value or "").lower().strip()
    normalized = normalized.replace("/", " ")
    normalized = normalized.replace("-", " ")
    normalized = "_".join(normalized.split())

    aliases = {
        "employee": "employment",
        "employee_agreement": "employment",
        "employment_agreement": "employment",
        "employee_company": "employment",
        "employer_employee": "employment",
        "rental": "rental_agreement",
        "lease": "rental_agreement",
        "lease_agreement": "rental_agreement",
        "vendor_agreement": "vendor",
        "msa": "vendor",
        "master_services_agreement": "vendor",
        "confidentiality": "nda",
        "confidentiality_agreement": "nda",
        "non_disclosure": "nda",
        "non_disclosure_agreement": "nda",
    }
    return aliases.get(normalized, normalized)


def _score_template(
    doc: DocumentTypeMetadata,
    category: str | None,
    intent: str | None,
    contract_name: str | None,
) -> float:
    score = 0.0
    meta = doc.metadata or {}
    ingestion = meta.get("ingestion_metadata", {}) or {}

    doc_category = _normalize_category(
        doc.category or ingestion.get("category") or meta.get("catalog_category") or ""
    )
    doc_intent = (ingestion.get("intent") or meta.get("catalog_intent") or "").lower()
    doc_tags = [str(t).lower() for t in meta.get("tags", [])]

    if category:
        cat = _normalize_category(category)
        if doc_category == cat or cat in doc_category or doc_category in cat:
            score += 5.0
        if cat.replace("_", " ") in doc.display_name.lower():
            score += 2.0

    if intent:
        it = intent.lower()
        if doc_intent == it or it in doc_intent:
            score += 3.0

    if contract_name:
        name_l = contract_name.lower()
        if name_l in doc.display_name.lower() or doc.display_name.lower() in name_l:
            score += 1.5

    # Keyword overlap from catalog
    catalog = get_contract_catalog()
    cat_def = next((c for c in catalog.get("categories", []) if c.get("id") == category), None)
    if cat_def:
        for kw in cat_def.get("keywords", []):
            if kw.lower() in doc.display_name.lower() or kw.lower() in (doc.description or "").lower():
                score += 0.5

    score += min(doc.clause_count, 20) * 0.05
    return score


def _semantic_template_scores(
    category: str | None,
    intent: str | None,
    contract_name: str | None,
    max_hits: int = 20,
) -> dict[str, float]:
    query_parts = [part for part in (category, intent, contract_name) if part]
    if not query_parts:
        return {}

    query = " ".join(query_parts)
    store = get_metadata_store()
    candidate_types = [
        doc.document_type_id
        for doc in store.list_document_types()
        if (doc.metadata or {}).get("document_role") != "policy"
    ]
    if not candidate_types:
        return {}

    vector_store = get_vector_store()
    ranked = vector_store.search(query, document_type_id=candidate_types, top_k=max_hits)
    scores: dict[str, float] = {}
    for clause, similarity in ranked:
        doc_id = clause.document_type_id
        scores[doc_id] = max(scores.get(doc_id, 0.0), similarity)
    return scores


def match_templates(
    category: str | None = None,
    intent: str | None = None,
    contract_name: str | None = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    store = get_metadata_store()
    all_types = store.list_document_types()
    content_scores = _semantic_template_scores(category, intent, contract_name)

    ranked: list[tuple[float, DocumentTypeMetadata]] = []
    for doc in all_types:
        if (doc.metadata or {}).get("document_role") == "policy":
            continue
        meta_score = _score_template(doc, category, intent, contract_name)
        content_score = content_scores.get(doc.document_type_id, 0.0)
        combined_score = meta_score + min(content_score * 5.0, 5.0)
        if combined_score > 0 or not category:
            ranked.append((combined_score, doc))

    ranked.sort(key=lambda x: (-x[0], x[1].display_name))

    results: list[dict[str, Any]] = []
    for score, doc in ranked[:limit]:
        results.append({
            "document_type_id": doc.document_type_id,
            "display_name": doc.display_name,
            "category": doc.category,
            "clause_count": doc.clause_count,
            "match_score": round(score, 2),
            "description": doc.description,
        })

    if not results and all_types:
        doc = next((doc for doc in all_types if (doc.metadata or {}).get("document_role") != "policy"), all_types[0])
        results.append({
            "document_type_id": doc.document_type_id,
            "display_name": doc.display_name,
            "category": doc.category,
            "clause_count": doc.clause_count,
            "match_score": 0.0,
            "description": doc.description,
        })

    return results


def best_match(
    category: str | None = None,
    intent: str | None = None,
    contract_name: str | None = None,
) -> dict[str, Any] | None:
    matches = match_templates(category, intent, contract_name, limit=1)
    return matches[0] if matches else None
