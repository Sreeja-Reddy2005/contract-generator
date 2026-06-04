"""Unified embedding provider: OpenAI or local fallback."""

from __future__ import annotations

from langchain_openai import OpenAIEmbeddings

from app.core.config import Settings, get_settings
from app.core.logging_config import get_logger
from app.services.local_embeddings import LocalHashEmbeddings

logger = get_logger(__name__)


class EmbeddingService:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or get_settings()
        self._provider = self._build_provider()

    def _build_provider(self):
        provider = (getattr(self.settings, "embedding_provider", None) or "auto").lower()

        if provider == "local":
            logger.info("embedding_provider", mode="local")
            return LocalHashEmbeddings(dimensions=self.settings.local_embedding_dimensions)

        if provider == "openai":
            return OpenAIEmbeddings(
                model=self.settings.embedding_model,
                openai_api_key=self.settings.openai_api_key or None,
            )

        # auto: OpenAI if key present, else local
        if self.settings.openai_api_key:
            logger.info("embedding_provider", mode="openai")
            return OpenAIEmbeddings(
                model=self.settings.embedding_model,
                openai_api_key=self.settings.openai_api_key,
            )

        logger.info("embedding_provider", mode="local_no_key")
        return LocalHashEmbeddings(dimensions=self.settings.local_embedding_dimensions)

    @property
    def dimensions(self) -> int:
        if isinstance(self._provider, LocalHashEmbeddings):
            return self._provider.dimensions
        return self.settings.embedding_dimensions

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        try:
            return self._provider.embed_documents(texts)
        except Exception as exc:
            if "insufficient_quota" in str(exc).lower() or "rate limit" in str(exc).lower():
                logger.warning("openai_embedding_quota_fallback", error=str(exc))
                self._provider = LocalHashEmbeddings(
                    dimensions=self.settings.local_embedding_dimensions
                )
                return self._provider.embed_documents(texts)
            raise

    def embed_query(self, text: str) -> list[float]:
        try:
            return self._provider.embed_query(text)
        except Exception as exc:
            if "insufficient_quota" in str(exc).lower() or "rate limit" in str(exc).lower():
                logger.warning("openai_embedding_quota_fallback", error=str(exc))
                self._provider = LocalHashEmbeddings(
                    dimensions=self.settings.local_embedding_dimensions
                )
                return self._provider.embed_query(text)
            raise


_embedding_service: EmbeddingService | None = None


def get_embedding_service() -> EmbeddingService:
    global _embedding_service
    if _embedding_service is None:
        _embedding_service = EmbeddingService()
    return _embedding_service
