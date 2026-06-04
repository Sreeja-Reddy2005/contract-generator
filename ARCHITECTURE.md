# Production Architecture

## System Overview

The AI Corporate Contract Generator is a **constrained RAG system** that compiles pre-approved legal clauses into finished documents. It is explicitly NOT a generative legal AI — the LLM only fills placeholders when deterministic substitution is insufficient.

## Multi-Agent Pipeline (LangGraph)

```
                    ┌──────────────┐
                    │  Initialize  │
                    │    Agent     │
                    └──────┬───────┘
                           │
                    ┌──────▼───────┐
                    │  Retrieval   │◄──── FAISS Vector Store
                    │    Agent     │      (approved clauses)
                    └──────┬───────┘
                           │
                    ┌──────▼───────┐
                    │   Drafting   │◄──── GPT-4o (strict mode)
                    │    Agent     │      + deterministic engine
                    └──────┬───────┘
                           │
                    ┌──────▼───────┐
                    │  Validation  │
                    │    Agent     │
                    └──────┬───────┘
                           │
                    ┌──────▼───────┐
                    │   Review     │──── PAUSE ──── Human UI
                    │    Agent     │
                    └──────┬───────┘
                           │ approved
                    ┌──────▼───────┐
                    │   Export     │──── DOCX / PDF
                    │    Agent     │
                    └──────────────┘
```

## Data Flow

### Offline: Knowledge Base Preparation
1. Legal uploads DOCX/PDF via ingestion API
2. `document_parser` extracts text and splits into clauses (structural heuristics)
3. `placeholder_engine` detects `{{var}}`, `[[var]]`, etc.
4. Clauses embedded via OpenAI → stored in FAISS
5. Metadata (schema, display name) persisted as JSON

### Online: Live Assembly
1. User selects document type → dynamic form rendered from metadata
2. Form submission triggers LangGraph pipeline
3. Retrieval agent queries FAISS with metadata-enriched query
4. Drafting agent stitches clauses (deterministic first, LLM assist optional)
5. Validation agent checks unfilled placeholders + integrity
6. Review agent sets status to `pending_review` — workflow pauses
7. Human approves via UI → Export agent generates file

## Security Model

| Control | Implementation |
|---------|----------------|
| Authentication | Auth0 JWT on all `/api/v1/*` routes |
| Authorization | Bearer token validation with JWKS |
| Data isolation | Per-job workspace in metadata store |
| AI constraint | System prompts + deterministic fallback + hallucination check |
| Audit | Structured logging (structlog) + Prometheus metrics |

## Scalability

- **Horizontal**: Stateless FastAPI workers behind load balancer
- **Vector store**: FAISS index persisted to volume; migrate to Pinecone/Weaviate for multi-node
- **Metadata**: JSON files → PostgreSQL for production scale
- **Jobs**: Add Redis/Celery for async long-running generations

## Extension Points

- Add new document types: upload only — no code changes
- Custom placeholder patterns: extend `PLACEHOLDER_PATTERNS` in `placeholder_engine.py`
- Field type hints: `metadata.field_overrides` in ingestion request
- Branding: `branding` object in export request
