# AI Corporate Contract Generator

Production-grade legal document assembly using **RAG + Multi-Agent Architecture**. The AI acts as an intelligent compiler — it never invents legal language, only retrieves approved clauses and fills placeholders.

## Architecture

```
┌─────────────┐     ┌──────────────┐     ┌─────────────────────────────────────┐
│  Next.js    │────▶│   FastAPI    │────▶│  LangGraph Assembly Line            │
│  + Auth0    │     │   REST API   │     │                                     │
└─────────────┘     └──────────────┘     │  1. Initialize Agent                │
                            │            │  2. Retrieval Agent  → FAISS        │
                            │            │  3. Drafting Agent   → GPT-4o       │
                            ▼            │  4. Validation Agent                │
                     ┌──────────────┐    │  5. Review Agent     → Human HITL   │
                     │ FAISS Vector │    │  6. Export Agent     → DOCX/PDF     │
                     │    Store     │    └─────────────────────────────────────┘
                     └──────────────┘
```

### Golden Rule
The Drafting Agent is **strictly constrained** to fill placeholders only. Deterministic filling is the default; LLM assists only when API key is present and output passes integrity checks.

## Tech Stack

| Layer | Technology |
|-------|------------|
| Frontend | Next.js 14, React, TypeScript, Auth0 |
| Backend | FastAPI, Python 3.11 |
| Orchestration | LangGraph |
| Vector DB | FAISS + OpenAI Embeddings |
| LLM | GPT-4o (placeholder filling only) |
| Export | python-docx, ReportLab |
| Deploy | Docker Compose |

## Project Structure

```
frustration_now/
├── backend/
│   ├── app/
│   │   ├── agents/          # LangGraph workflow + 6 agent nodes
│   │   ├── api/routes/      # REST endpoints
│   │   ├── core/            # Config, auth, logging, metrics
│   │   ├── models/          # Pydantic schemas
│   │   └── services/        # FAISS, ingestion, placeholders, export
│   ├── Dockerfile
│   └── requirements.txt
├── frontend/
│   ├── src/app/             # Pages: generate, ingest
│   ├── src/components/      # DynamicForm, ReviewPanel, etc.
│   └── Dockerfile
├── samples/                 # Sample templates
├── scripts/                 # Seed utilities
└── docker-compose.yml
```

## Quick Start

### 1. Environment

```bash
cp .env.example .env
# Set OPENAI_API_KEY (required for embeddings + optional LLM assist)
```

### 2. Docker (recommended)

```bash
docker compose up --build
```

- Frontend: http://localhost:3000
- Backend API: http://localhost:8000
- API Docs: http://localhost:8000/docs

### 3. Local Development

**Backend:**
```bash
cd backend
python -m venv .venv
.venv\Scripts\activate   # Windows
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --reload --port 8000
```

**Frontend:**
```bash
cd frontend
npm install
cp .env.example .env.local
npm run dev
```

**Seed sample template:**
```bash
cd backend
python ../scripts/seed_sample.py
```

## Workflow

1. **Upload** — Ingest any DOCX/PDF via `/ingest`. Clauses and placeholders are auto-detected.
2. **Form** — Dynamic schema is built from detected placeholders (no hardcoded fields).
3. **Generate** — Multi-agent pipeline retrieves clauses, fills placeholders, validates.
4. **Review** — Side-by-side human review (source clauses vs draft).
5. **Export** — Download branded DOCX or PDF.

## Auth0 Setup

1. Create Auth0 API with an **Identifier** (e.g. `https://contract-api`)
2. Set `AUTH0_API_AUDIENCE` to match that Identifier exactly
3. Create SPA application for the frontend
4. Set `AUTH0_SKIP_VERIFICATION=true` for local dev without tokens

> **Gotcha:** 401 errors usually mean the Auth0 Identifier ≠ backend `AUTH0_API_AUDIENCE`.

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | `/api/v1/health` | Health check |
| GET | `/api/v1/documents/types` | List templates |
| GET | `/api/v1/documents/types/{id}/schema` | Dynamic form schema |
| POST | `/api/v1/ingest` | Upload template |
| POST | `/api/v1/contracts/generate` | Run assembly line |
| GET | `/api/v1/contracts/jobs/{id}` | Job status |
| POST | `/api/v1/contracts/review` | Human approve/reject |
| POST | `/api/v1/contracts/export` | Export DOCX/PDF |
| GET | `/api/v1/metrics` | Prometheus metrics |

## Placeholder Formats

Auto-detected from any template:
- `{{company_name}}`
- `[[party_name]]`
- `<<effective_date>>`
- `[COMPANY NAME]`
- `${variable}`

## Design Principles

- **No hardcoded contract types** — everything metadata-driven
- **No generative legal text** — RAG retrieval + placeholder fill only
- **Generic ingestion** — any DOCX/PDF/TXT
- **Modular agents** — each node is independently testable
- **Human-in-the-loop** — mandatory review before export

## License

Proprietary — Internal use.
