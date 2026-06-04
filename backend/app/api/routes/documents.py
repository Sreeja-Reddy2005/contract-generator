"""Document type and schema endpoints."""

from fastapi import APIRouter, Depends, HTTPException

from app.api.deps import get_current_user
from app.models.schemas import DocumentTypeListResponse, DocumentTypeMetadata, DynamicSchemaResponse
from app.services.metadata_store import get_metadata_store
from app.services.placeholder_engine import build_schema_from_clauses
from app.services.vector_store import get_vector_store

router = APIRouter(prefix="/documents", tags=["documents"])


@router.get("/types", response_model=DocumentTypeListResponse)
async def list_document_types(
    _user: dict = Depends(get_current_user),
):
    store = get_metadata_store()
    types = store.list_document_types()
    return DocumentTypeListResponse(document_types=types, total=len(types))


@router.get("/types/{document_type_id}", response_model=DocumentTypeMetadata)
async def get_document_type(
    document_type_id: str,
    _user: dict = Depends(get_current_user),
):
    store = get_metadata_store()
    doc = store.get_document_type(document_type_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document type not found")
    return doc


@router.get("/types/{document_type_id}/schema", response_model=DynamicSchemaResponse)
async def get_dynamic_schema(
    document_type_id: str,
    _user: dict = Depends(get_current_user),
):
    store = get_metadata_store()
    doc = store.get_document_type(document_type_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document type not found")
    clauses = get_vector_store().get_clauses_by_document_type(document_type_id)
    fields = build_schema_from_clauses(clauses, doc.metadata) if clauses else doc.placeholders
    return DynamicSchemaResponse(
        document_type_id=doc.document_type_id,
        display_name=doc.display_name,
        fields=fields,
    )
