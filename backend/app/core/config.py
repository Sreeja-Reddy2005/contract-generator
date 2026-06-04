"""Application configuration - all values from environment."""

from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic_settings import BaseSettings, SettingsConfigDict


REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DATA_DIR = REPO_ROOT / "backend" / "data"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(Path(__file__).resolve().parents[2] / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "AI Corporate Contract Generator"
    app_version: str = "1.0.0"
    debug: bool = False
    api_prefix: str = "/api/v1"

    # Paths
    data_dir: Path = DEFAULT_DATA_DIR
    vector_store_dir: Path | None = None
    uploads_dir: Path | None = None
    exports_dir: Path | None = None
    metadata_dir: Path | None = None

    # OpenAI
    openai_api_key: str = ""
    openai_model: str = "gpt-4o"
    # Chat LLM provider: openai | groq
    llm_provider: str = "openai"
    groq_api_key: str = ""
    # Alias accepted for common typo/confusion with "Grok".
    grok_api_key: str = ""
    groq_model: str = "llama-3.1-8b-instant"
    embedding_model: str = "text-embedding-3-small"
    embedding_dimensions: int = 1536
    # openai | local | auto (auto uses OpenAI if key set, falls back on quota errors)
    embedding_provider: str = "auto"
    local_embedding_dimensions: int = 384

    # Retrieval
    retrieval_top_k: int = 20
    similarity_threshold: float = 0.65
    clause_match_threshold: float = 0.78
    policy_match_threshold: float = 0.08
    duplicate_block_threshold: float = 0.92

    # Auth0
    auth0_domain: str = ""
    auth0_api_audience: str = ""
    auth0_algorithms: str = "RS256"
    auth0_issuer: str = ""
    auth0_skip_verification: bool = False

    # CORS
    cors_origins: str = "http://localhost:3000"

    def model_post_init(self, __context: Any) -> None:
        base = self.data_dir
        if self.vector_store_dir is None:
            self.vector_store_dir = base / "vector_store"
        if self.uploads_dir is None:
            self.uploads_dir = base / "uploads"
        if self.exports_dir is None:
            self.exports_dir = base / "exports"
        if self.metadata_dir is None:
            self.metadata_dir = base / "metadata"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def auth0_issuer_url(self) -> str:
        if self.auth0_issuer:
            return self.auth0_issuer
        return f"https://{self.auth0_domain}/" if self.auth0_domain else ""

    def ensure_directories(self) -> None:
        for path in (
            self.data_dir,
            self.vector_store_dir,
            self.uploads_dir,
            self.exports_dir,
            self.metadata_dir,
        ):
            if path is None:
                continue
            path.mkdir(parents=True, exist_ok=True)


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.ensure_directories()
    return settings
