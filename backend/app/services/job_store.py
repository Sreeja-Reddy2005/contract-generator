"""Re-export for backward compatibility."""

from app.services.metadata_store import MetadataStore, get_metadata_store

__all__ = ["MetadataStore", "get_metadata_store"]
