from fastapi import APIRouter, Depends
from fastapi.responses import Response

from app.core.config import Settings, get_settings
from app.core.monitoring import metrics_response
from app.models.schemas import HealthResponse
from app.services.vector_store import get_vector_store

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health(settings: Settings = Depends(get_settings)):
    store = get_vector_store()
    return HealthResponse(
        status="healthy",
        version=settings.app_version,
        vector_store_ready=store.is_ready,
    )


@router.get("/metrics")
async def metrics():
    content, media_type = metrics_response()
    return Response(content=content, media_type=media_type)
