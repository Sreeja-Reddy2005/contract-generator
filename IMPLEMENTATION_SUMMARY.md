# Production Architecture Implementation — Phases 1–4

## Completion Status

✅ **Phase 1** — Dynamic Category Selection  
✅ **Phase 2** — Metadata-Driven Intent Selection  
✅ **Phase 3** — Contextual Party Role Selection  
✅ **Phase 4** — Template Retrieval Pipeline (existing backend, now fully integrated)

---

## Phase 1: Dynamic Template Selection (Category → Auto-Match)

**What Changed:**
- Frontend no longer requires manual template name selection.
- User selects **category** (e.g., "Employment Agreement", "NDA") from dynamically-loaded catalog.
- System automatically finds the best matching template from ingested documents.

**Implementation:**

### Backend: Contextual Catalog Defaults
- **File:** [backend/app/services/contract_catalog.py](backend/app/services/contract_catalog.py#L12-L60)
- **Key Changes:**
  - Added `DEFAULT_CONTRACT_CATALOG` with 5 category options (employment, rental_agreement, nda, vendor, general).
  - `get_contract_catalog()` now creates default JSON file if missing.
  - Persists to `backend/data/catalog/contract_catalog.json`.

### Frontend: Simplified Category Selection
- **File:** [frontend/src/components/BasicDetailsForm.tsx](frontend/src/components/BasicDetailsForm.tsx#L1-L50)
- **Key Changes:**
  - Removed intent and party role fields (moved to Phase 2).
  - Kept category dropdown + contract_name + workflow/timezone/jurisdiction.
  - Now Step 0 only collects: category, contract name, approval workflow, timezone, jurisdiction.

### Docker Compose: Persistent Data
- **File:** [docker-compose.yml](docker-compose.yml#L18-L19)
- **Key Changes:**
  - Changed backend volume from anonymous `contract_data:` to bind mount `./backend/data:/app/data`.
  - Ensures catalog file persists across container restarts.

---

## Phase 2: Metadata-Driven Intent Selection

**What Changed:**
- Intent selection moved to **after** template matching (new Step 1).
- Intents come from `catalog.intents` (no hardcoding).
- User workflow: Category → Template Matched → Intent Selection → Details.

**Implementation:**

### Backend: New API Endpoint
- **File:** [backend/app/api/routes/catalog.py](backend/app/api/routes/catalog.py#L50-L61)
- **Endpoint:** `POST /api/v1/catalog/match-template`
  - Removed intent parameter from template matching.
  - Intent now selected independently in frontend Step 1.
  - Template matching now uses category + contract_name only.

### Frontend: New MatchDetailsForm Component
- **File:** [frontend/src/components/MatchDetailsForm.tsx](frontend/src/components/MatchDetailsForm.tsx)
- **Purpose:** Step 1 form showing:
  - Matched template name + score (read-only).
  - Intent dropdown (from catalog).
  - Party role selectors (contextual, see Phase 3).

### Frontend: Workflow Update
- **File:** [frontend/src/app/page.tsx](frontend/src/app/page.tsx)
- **Key Changes:**
  - Added `matchDetails` state for intent + party roles.
  - Added `handleContinueFromMatchDetails()` for Step 1 → Step 2 transition.
  - Step 0 (category) → Step 1 (intent + roles) → Step 2 (form fields) → Step 3 (loading) → Step 4 (review) → Step 5 (export).

---

## Phase 3: Contextual Party Role Selection

**What Changed:**
- Party A and Party B roles are **filtered by category**.
- Employment category shows [Employer, Company] vs [Employee].
- Rental shows [Landlord] vs [Tenant].
- NDA shows [Disclosing Party, Company] vs [Receiving Party].
- No static hardcoded dropdowns.

**Implementation:**

### Backend: Contextual Role Mapping
- **File:** [backend/app/services/contract_catalog.py](backend/app/services/contract_catalog.py#L37-L41)
- **Key Addition:**
  ```python
  "contextual_party_roles": {
    "employment": {"party_a_roles": ["Employer", "Company"], "party_b_roles": ["Employee"]},
    "rental_agreement": {"party_a_roles": ["Landlord"], "party_b_roles": ["Tenant"]},
    "nda": {"party_a_roles": ["Disclosing Party", "Company"], "party_b_roles": ["Receiving Party"]},
    "vendor": {"party_a_roles": ["Company", "Client"], "party_b_roles": ["Vendor", "Supplier"]},
    "general": {"party_a_roles": ["Company", "Counterparty"], "party_b_roles": ["Counterparty", "Client"]}
  }
  ```

### Backend: New Contextual Roles Endpoint
- **File:** [backend/app/api/routes/catalog.py](backend/app/api/routes/catalog.py#L63-L75)
- **Endpoint:** `GET /api/v1/catalog/party-roles?category={categoryId}`
- **Returns:**
  ```json
  {
    "party_a_roles": ["Employer", "Company"],
    "party_b_roles": ["Employee"]
  }
  ```
- **Fallback:** If category not mapped, returns all available party roles.

### Backend: Schema Updates
- **File:** [backend/app/models/schemas.py](backend/app/models/schemas.py#L100-L103)
- **New Schema:** `ContextualPartyRolesResponse` with `party_a_roles` and `party_b_roles`.

### Frontend: Contextual Role Loading
- **File:** [frontend/src/app/page.tsx](frontend/src/app/page.tsx#L83-L95)
- **Key Changes:**
  - After template matching, fetch contextual roles: `api.getPartyRoles(t, basicDetails.category)`.
  - Store in `contextualRoles` state.
  - Pass to `MatchDetailsForm` as separate `partyARoles` and `partyBRoles` props.

### Frontend: API Client Update
- **File:** [frontend/src/lib/api.ts](frontend/src/lib/api.ts#L68-L72)
- **New Method:** `getPartyRoles(token, category)`
  - Queries `/catalog/party-roles?category={categoryId}`.
  - Returns `{ party_a_roles: [], party_b_roles: [] }`.

---

## Phase 4: Template Retrieval Pipeline (Full Integration)

**Status:** ✅ Backend pipeline already implemented and integrated.

**Architecture Overview:**

```
1. User selects category (Step 0)
         ↓
2. Backend: template_matcher.py finds best match
   - Keyword overlap (category alias mapping)
   - Semantic search (FAISS vector store)
   - Clause count + metadata scoring
         ↓
3. System fetches contextual party roles (Step 1)
         ↓
4. User fills intent + party roles (Step 1)
         ↓
5. User fills dynamic form + requirements (Step 2)
         ↓
6. Backend /generate endpoint:
   - Orchestrator initializes job
   - Requirement Collector parses natural language
   - Retrieval Engine:
     * Gets template clauses
     * Gets associated policy document clauses
     * Ranks by semantic similarity + metadata
   - Drafting Agent fills placeholders (deterministic + LLM-assisted)
   - Validation Agent checks integrity
         ↓
7. Human Review (Step 4)
         ↓
8. Export (Step 5)
```

**Key Files (No New Changes Required):**
- [backend/app/services/template_matcher.py](backend/app/services/template_matcher.py) — Semantic template matching
- [backend/app/services/retrieval_engine.py](backend/app/services/retrieval_engine.py) — RAG retrieval
- [backend/app/services/document_graph.py](backend/app/services/document_graph.py) — Policy association
- [backend/app/agents/graph.py](backend/app/agents/graph.py) — LangGraph orchestration

---

## Data Flow Example: Employment Agreement

```
Frontend (Step 0):
  User: "I need an employment contract"
  User selects category: "employment"
  ↓

Backend (match_templates):
  1. Normalize category: "employment"
  2. Search vector store for "employment"
  3. Find best match by:
     - Keyword overlap (metadata category = "employment")
     - Semantic similarity
     - Clause count bias
  4. Return: {"document_type_id": "emp-001", "display_name": "Employment Agreement Template", "match_score": 0.92}
  ↓

Backend (get_party_roles):
  GET /catalog/party-roles?category=employment
  Return: {"party_a_roles": ["Employer", "Company"], "party_b_roles": ["Employee"]}
  ↓

Frontend (Step 1):
  User: Selects intent "new_agreement"
  User: Selects party_a_role "Employer", party_b_role "Employee"
  ↓

Frontend (Step 2):
  User: Fills form fields (company name, effective date, salary, etc.)
  User: Types natural language requirements
    "Salary review annually. Remote work allowed. 2 weeks vacation."
  ↓

Backend (/generate):
  1. Requirement Collector maps "annual", "remote", "vacation" to policy topics
  2. Retrieval Engine:
     - Gets clauses from emp-001 (employment template)
     - Gets clauses from associated policy docs (e.g., compensation_policy, remote_work_policy)
     - Ranks by similarity + relevance to requirements
  3. Drafting Agent fills placeholders
  4. Returns draft for human review
  ↓

Frontend (Step 4):
  Lawyer reviews side-by-side:
    [Source Clauses] | [Generated Draft]
  Approves or edits
  ↓

Frontend (Step 5):
  User exports to DOCX/PDF
```

---

## Testing Checklist

- [ ] Run backend: `cd backend && uvicorn app.main:app --reload`
- [ ] Run frontend: `cd frontend && npm run dev`
- [ ] Login (auth skipped in dev)
- [ ] Test Step 0: Select "Employment" category → click Continue
- [ ] Test Step 1: Verify party roles are [Employer, Company] / [Employee]
- [ ] Test Step 1: Select intent "new_agreement"
- [ ] Test Step 2: Fill form fields + requirements text
- [ ] Test generate: Observe full pipeline in browser console
- [ ] Test review: Approve draft
- [ ] Test export: Download DOCX/PDF

---

## Files Changed

### Backend
- [backend/app/services/contract_catalog.py](backend/app/services/contract_catalog.py) — Added DEFAULT_CONTRACT_CATALOG + get_contextual_party_roles()
- [backend/app/models/schemas.py](backend/app/models/schemas.py) — Added ContextualPartyRolesResponse
- [backend/app/api/routes/catalog.py](backend/app/api/routes/catalog.py) — Added GET /catalog/party-roles endpoint

### Frontend
- [frontend/src/components/BasicDetailsForm.tsx](frontend/src/components/BasicDetailsForm.tsx) — Removed intent + party roles (Step 0 only)
- [frontend/src/components/MatchDetailsForm.tsx](frontend/src/components/MatchDetailsForm.tsx) — **NEW** (Step 1: intent + contextual party roles)
- [frontend/src/app/page.tsx](frontend/src/app/page.tsx) — Refactored workflow to 6 steps (0→1→2→3→4→5)
- [frontend/src/lib/api.ts](frontend/src/lib/api.ts) — Added getPartyRoles() method

### Infrastructure
- [docker-compose.yml](docker-compose.yml) — Changed backend volume to bind mount
- [IMPLEMENTATION_SUMMARY.md](IMPLEMENTATION_SUMMARY.md) — **NEW** (this file)

---

## Architecture Validation

✅ **No Hardcoded Agreement Types** — All types load from metadata catalog  
✅ **No Hardcoded Template Names** — Semantic matching + metadata-driven  
✅ **No Hardcoded Party Roles** — Contextual per category  
✅ **Metadata-Driven Everything** — Stored document types + ingested templates  
✅ **FAISS-Backed Retrieval** — Semantic template + clause matching  
✅ **Dynamic Policy Association** — Templates linked to policy docs on ingest  
✅ **Human-in-the-Loop** — Mandatory review before export  

---

## Next Steps (Optional Enhancements)

1. **Add more categories** to `contextual_party_roles` mapping.
2. **Implement role customization** — Allow users to define custom party roles per category.
3. **Multi-template selection** — Let users pick between multiple matching templates before proceeding.
4. **Policy library UI** — Add UI for managing policy documents and their associations.
5. **Template versioning** — Track template versions with metadata.
6. **Audit trail** — Log all template matches, intent selections, and contextual role choices.

---

## Quick Reference: API Changes

| Endpoint | Method | Change | Status |
|----------|--------|--------|--------|
| `/api/v1/catalog` | GET | No change (still returns all options) | ✅ |
| `/api/v1/catalog/match-template` | POST | Removed `intent` parameter | ✅ |
| `/api/v1/catalog/party-roles` | GET | **NEW** (contextual filtering) | ✅ |
| `/api/v1/contracts/generate` | POST | No change (still accepts full details) | ✅ |

---

## Validation

All files compiled successfully:
- Backend: ✅ `python -m py_compile` (contract_catalog.py, schemas.py, catalog.py)
- Frontend: ✅ `npx tsc --noEmit` (no TypeScript errors)

Ready for local testing and deployment.
