"""FAISS vector store with pluggable embeddings - metadata-driven retrieval."""

import pickle
from pathlib import Path
from typing import Any
from uuid import uuid4

import faiss
import numpy as np

from app.core.config import Settings, get_settings
from app.core.logging_config import get_logger
from app.models.schemas import ClauseRecord
from app.services.document_graph_utils import (
    infer_legal_role,
    infer_lifecycle_stage,
    infer_topics,
    section_level,
    section_number,
    summarize_section,
)
from app.services.embedding_provider import get_embedding_service

logger = get_logger(__name__)


class VectorStoreService:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or get_settings()
        self.settings.ensure_directories()
        self._embeddings = get_embedding_service()
        self._index: faiss.IndexFlatIP | None = None
        self._clause_records: list[dict[str, Any]] = []
        self._index_dim: int = self._embeddings.dimensions
        self._load_or_create()

    def _index_path(self) -> Path:
        return self.settings.vector_store_dir / "faiss.index"

    def _metadata_path(self) -> Path:
        return self.settings.vector_store_dir / "clauses.pkl"

    def _dim_path(self) -> Path:
        return self.settings.vector_store_dir / "index_dim.txt"

    def _load_or_create(self) -> None:
        index_path = self._index_path()
        meta_path = self._metadata_path()
        dim_path = self._dim_path()

        if index_path.exists() and meta_path.exists() and dim_path.exists():
            saved_dim = int(dim_path.read_text(encoding="utf-8").strip())
            if saved_dim != self._index_dim:
                logger.warning(
                    "vector_store_dim_mismatch_rebuild",
                    saved_dim=saved_dim,
                    current_dim=self._index_dim,
                )
                self._index = faiss.IndexFlatIP(self._index_dim)
                self._clause_records = []
            else:
                self._index = faiss.read_index(str(index_path))
                with open(meta_path, "rb") as f:
                    self._clause_records = pickle.load(f)
                logger.info("vector_store_loaded", clause_count=len(self._clause_records))
        else:
            self._index = faiss.IndexFlatIP(self._index_dim)
            self._clause_records = []
            logger.info("vector_store_initialized", dimensions=self._index_dim)

    def _persist(self) -> None:
        if self._index is not None:
            faiss.write_index(self._index, str(self._index_path()))
        with open(self._metadata_path(), "wb") as f:
            pickle.dump(self._clause_records, f)
        self._dim_path().write_text(str(self._index_dim), encoding="utf-8")

    def _normalize_vectors(self, vectors: np.ndarray) -> np.ndarray:
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        norms = np.where(norms == 0, 1, norms)
        return vectors / norms

    def _embed_texts(self, texts: list[str]) -> np.ndarray:
        vectors = self._embeddings.embed_documents(texts)
        arr = np.array(vectors, dtype=np.float32)
        return self._normalize_vectors(arr)

    def add_clauses(
        self,
        document_type_id: str,
        clauses: list[dict[str, Any]],
        metadata: dict[str, Any] | None = None,
    ) -> list[ClauseRecord]:
        if not clauses:
            return []

        texts = [f"{c.get('section_title') or ''}\n{c['content']}" for c in clauses]
        arr = self._embed_texts(texts)

        records: list[ClauseRecord] = []
        for i, clause in enumerate(clauses):
            clause_id = str(uuid4())
            section_text = f"{clause.get('section_title') or ''}\n{clause['content']}"
            clause_metadata = {**(metadata or {}), **clause.get("metadata", {})}
            number = section_number(clause.get("section_title"), i)
            document_role = str(clause_metadata.get("document_role") or clause_metadata.get("source_document") or "template")
            if document_role == "agreement":
                document_role = "template"
            section_name = str(
                clause_metadata.get("section_name")
                or clause.get("section_title")
                or f"Section {i + 1}"
            )
            legal_role = infer_legal_role(section_text, clause_metadata)
            semantic_profile = {
                "section_id": f"sec_{i + 1}",
                "section_number": number,
                "section_name": section_name,
                "section_order": clause.get("order_index", i),
                "level": section_level(number),
                "summary": summarize_section(section_text),
                "topics": infer_topics(section_text, clause_metadata),
                "legal_role": legal_role,
                "lifecycle_stage": infer_lifecycle_stage(legal_role, section_text),
                "neighboring_sections": [],
            }
            record = {
                "clause_id": clause_id,
                "document_type_id": document_type_id,
                "section_title": clause.get("section_title"),
                "content": clause["content"],
                "placeholders": clause.get("placeholders", []),
                "order_index": clause.get("order_index", i),
                "metadata": {
                    **clause_metadata,
                    "document_role": document_role,
                    "section_name": section_name,
                    "section_order": clause.get("order_index", i),
                    "clause_text": clause["content"],
                    "semantic_profile": semantic_profile,
                },
            }
            self._clause_records.append(record)
            records.append(ClauseRecord(**record))

        self._index.add(arr)
        self._persist()
        logger.info("clauses_indexed", count=len(records), document_type_id=document_type_id)
        return records

    def delete_by_document_type(self, document_type_id: str) -> int:
        remaining = [r for r in self._clause_records if r["document_type_id"] != document_type_id]
        removed = len(self._clause_records) - len(remaining)
        if removed == 0:
            return 0

        self._clause_records = remaining
        self._rebuild_index()
        self._persist()
        return removed

    def _rebuild_index(self) -> None:
        self._index = faiss.IndexFlatIP(self._index_dim)
        if not self._clause_records:
            return
        texts = [f"{r.get('section_title') or ''}\n{r['content']}" for r in self._clause_records]
        arr = self._embed_texts(texts)
        self._index.add(arr)

    def search(
        self,
        query: str,
        document_type_id: str | list[str] | None = None,
        top_k: int | None = None,
        min_score: float | None = None,
    ) -> list[tuple[ClauseRecord, float]]:
        if self._index is None or self._index.ntotal == 0:
            return []

        k = top_k or self.settings.retrieval_top_k
        min_score = self.settings.similarity_threshold if min_score is None else min_score
        query_vec = self._embeddings.embed_query(query)
        arr = np.array([query_vec], dtype=np.float32)
        arr = self._normalize_vectors(arr)

        search_k = min(k * 3, self._index.ntotal)
        scores, indices = self._index.search(arr, search_k)

        doc_ids: set[str] | None = None
        if document_type_id is not None:
            if isinstance(document_type_id, list):
                doc_ids = set(document_type_id)
            else:
                doc_ids = {document_type_id}

        results: list[tuple[ClauseRecord, float]] = []
        for score, idx in zip(scores[0], indices[0]):
            if idx < 0 or idx >= len(self._clause_records):
                continue
            record = self._clause_records[idx]
            if doc_ids and record["document_type_id"] not in doc_ids:
                continue
            if float(score) < min_score:
                continue
            results.append((ClauseRecord(**record), float(score)))
            if len(results) >= k:
                break

        return results

    def get_clauses_by_document_type(self, document_type_id: str | list[str]) -> list[ClauseRecord]:
        if isinstance(document_type_id, list):
            doc_ids = set(document_type_id)
        else:
            doc_ids = {document_type_id}
        records = [
            ClauseRecord(**r)
            for r in self._clause_records
            if r["document_type_id"] in doc_ids
        ]
        return sorted(records, key=lambda c: c.order_index)

    @property
    def is_ready(self) -> bool:
        return self._index is not None and self._index.ntotal > 0

    @property
    def total_clauses(self) -> int:
        return len(self._clause_records)


_vector_store: VectorStoreService | None = None


def get_vector_store() -> VectorStoreService:
    global _vector_store
    if _vector_store is None:
        _vector_store = VectorStoreService()
    return _vector_store
