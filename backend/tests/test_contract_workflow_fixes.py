from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient

from app.main import app
from app.agents.nodes import validation as validation_node_module
from app.agents.nodes.validation import validation_node
from app.core.config import Settings
from app.models.schemas import ClauseRecord, DocumentTypeMetadata, PlaceholderField, WorkflowStatus
from app.services.export_service import get_export_service
from app.services.final_generation_validator import validate_final_generation
from app.services.ingestion import IngestionService
from app.services.metadata_store import MetadataStore
from app.services.requirement_resolver import resolve_requirements
from app.services.template_engine import TemplateEngine, remove_duplicate_execution_blocks
from app.services.vector_store import VectorStoreService


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path,
        embedding_provider="local",
        openai_api_key="",
        auth0_skip_verification=True,
        similarity_threshold=0.0,
    )


def _clause(
    clause_id: str,
    title: str,
    content: str,
    optional: bool = False,
    document_type_id: str = "template",
) -> ClauseRecord:
    return ClauseRecord(
        clause_id=clause_id,
        document_type_id=document_type_id,
        section_title=title,
        content=content,
        placeholders=[],
        order_index=int(clause_id[-1]) if clause_id[-1].isdigit() else 0,
        metadata={"is_optional": optional},
    )


def test_optional_schedule_removed_when_required_values_absent():
    clauses = [
        _clause("c1", "1. TERM", "Agreement starts on {{effective_date}}."),
        _clause(
            "c2",
            "OPTIONAL SCHEDULE A - REMOTE WORK",
            "Employee may work from {{remote_work_location}}.",
            optional=True,
        ),
    ]

    draft, filled, missing = TemplateEngine().assemble_from_plan(
        clauses,
        {"effective_date": "2026-07-01"},
    )

    assert "OPTIONAL SCHEDULE A" not in draft
    assert "remote_work_location" not in missing
    assert filled == {"effective_date": "2026-07-01"}


def test_failed_validation_status_is_not_validated(monkeypatch):
    saved = {}

    class Store:
        def update_job(self, job_id, **updates):
            saved.update(updates)

    monkeypatch.setattr(validation_node_module, "get_metadata_store", lambda: Store())
    monkeypatch.setattr(validation_node_module, "has_llm_configured", lambda settings: False)

    state = {
        "job_id": "job-1",
        "draft_text": "Agreement starts on {{effective_date}}.",
        "retrieved_clauses": [
            _clause("c1", "1. TERM", "Agreement starts on {{effective_date}}."),
        ],
        "form_data": {},
        "assembly_report": {},
        "requirements_text": "",
    }

    result = validation_node(state)

    assert result["status"] == WorkflowStatus.FAILED_VALIDATION
    assert saved["status"] == WorkflowStatus.FAILED_VALIDATION
    assert saved["status"] != WorkflowStatus.VALIDATED


def test_export_succeeds_with_sanitized_invalid_job_id(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    monkeypatch.setattr("app.services.export_service.get_settings", lambda: settings)

    path, filename = get_export_service().export(
        "CONTRACT\n\nBody text.",
        "bad:id/with\\chars",
        "docx",
    )

    assert path.exists()
    assert filename.endswith(".docx")
    assert ":" not in filename
    assert "/" not in filename
    assert "\\" not in filename


def test_template_and_policy_uploads_are_searchable_without_restart(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    store = MetadataStore(settings)
    vector_store = VectorStoreService(settings)
    service = IngestionService()

    monkeypatch.setattr("app.services.ingestion.get_metadata_store", lambda: store)
    monkeypatch.setattr("app.services.ingestion.get_vector_store", lambda: vector_store)

    template = tmp_path / "template.txt"
    template.write_text(
        "EMPLOYMENT AGREEMENT\n"
        "This agreement starts on {{effective_date}} and binds the parties to approved employment terms.\n\n"
        "1. DUTIES\n"
        "Employee shall perform assigned duties and responsibilities with reasonable skill and care.",
        encoding="utf-8",
    )
    policy = tmp_path / "policy.txt"
    policy.write_text(
        "RETURN OF PROPERTY POLICY\n"
        "Employee must return all company property after termination.",
        encoding="utf-8",
    )

    result = service.ingest_file(
        template,
        display_name="Searchable Employment Agreement",
        category="employment",
        policy_file_paths=[policy],
    )

    doc = store.get_document_type(result.document_type_id)
    assert doc is not None
    assert doc.metadata["associated_policy_document_type_ids"]

    template_hits = vector_store.search("assigned duties", document_type_id=result.document_type_id)
    policy_hits = vector_store.search(
        "return company property",
        document_type_id=doc.metadata["associated_policy_document_type_ids"],
    )

    assert template_hits
    assert policy_hits
    assert policy_hits[0][0].metadata["source_document"] == "policy"


def test_required_placeholder_metadata_marks_optional_only_fields_optional(tmp_path, monkeypatch):
    settings = _settings(tmp_path)
    store = MetadataStore(settings)
    vector_store = VectorStoreService(settings)
    service = IngestionService()

    monkeypatch.setattr("app.services.ingestion.get_metadata_store", lambda: store)
    monkeypatch.setattr("app.services.ingestion.get_vector_store", lambda: vector_store)

    template = tmp_path / "optional_template.txt"
    template.write_text(
        "AGREEMENT\n"
        "Starts on {{effective_date}} and continues according to the approved agreement terms.\n\n"
        "OPTIONAL SCHEDULE A - EQUIPMENT\n"
        "Employer provides {{equipment_list}} for business use and requires return after termination.",
        encoding="utf-8",
    )

    result = service.ingest_file(template, display_name="Optional Template")
    doc = store.get_document_type(result.document_type_id)
    required = {field.name for field in doc.placeholders if field.required}
    optional = {field.name for field in doc.placeholders if not field.required}

    assert "effective_date" in required
    assert "equipment_list" in optional


def test_semantic_match_document_type_id_survives_schema_generation_review_export():
    client = TestClient(app)

    templates = client.get(
        "/api/v1/catalog/templates",
        headers={"Authorization": "Bearer dev-token"},
    )
    assert templates.status_code == 200
    template_ids = {item["id"] for item in templates.json()["templates"]}
    assert "employee-agreement" in template_ids
    assert "employment" not in template_ids

    match = client.post(
        "/api/v1/catalog/match-template",
        json={"category": "employment"},
        headers={"Authorization": "Bearer dev-token"},
    )
    assert match.status_code == 200
    matched_id = match.json()["best_match"]["document_type_id"]
    assert matched_id == "employee-agreement"

    wrong_schema = client.get(
        "/api/v1/documents/types/employment/schema",
        headers={"Authorization": "Bearer dev-token"},
    )
    assert wrong_schema.status_code == 404

    schema = client.get(
        f"/api/v1/documents/types/{matched_id}/schema",
        headers={"Authorization": "Bearer dev-token"},
    )
    assert schema.status_code == 200
    assert schema.json()["document_type_id"] == "employee-agreement"
    assert schema.json()["fields"]

    generation_payload = {
        "document_type_id": matched_id,
        "form_data": {
            "company_name": "Acme Inc",
            "employee_name": "Riya Shah",
            "effective_date": "2026-07-01",
            "job_title": "Engineer",
            "salary_amount": "100000",
            "salary_frequency": "year",
            "start_date": "2026-07-01",
            "governing_law_state": "Delaware",
        },
    }
    generated = client.post(
        "/api/v1/contracts/generate",
        json=generation_payload,
        headers={"Authorization": "Bearer dev-token"},
    )
    assert generated.status_code == 200
    generated_body = generated.json()
    assert generated_body["document_type_id"] == "employee-agreement"
    assert generated_body["document_type_id"] != "employment"
    assert generated_body["placeholders_missing"] == []
    assert "{{" not in generated_body["draft_text"]

    job_id = generated_body["job_id"]
    job = client.get(
        f"/api/v1/contracts/jobs/{job_id}",
        headers={"Authorization": "Bearer dev-token"},
    )
    assert job.status_code == 200
    assert job.json()["document_type_id"] == "employee-agreement"

    reviewed = client.post(
        "/api/v1/contracts/review",
        json={"job_id": job_id, "approved": True, "edited_text": generated_body["draft_text"]},
        headers={"Authorization": "Bearer dev-token"},
    )
    assert reviewed.status_code == 200

    exported = client.post(
        "/api/v1/contracts/export",
        json={"job_id": job_id, "format": "docx"},
        headers={"Authorization": "Bearer dev-token"},
    )
    assert exported.status_code == 200
    assert exported.json()["filename"].endswith(".docx")


def test_requirement_resolution_patches_template_values_without_user_clause_text():
    template_clause = _clause(
        "c1",
        "4. UTILITIES",
        "Electricity bill shall be paid by the 20th of every month.",
        document_type_id="rental-agreement",
    )

    draft, report = resolve_requirements(
        template_clauses=[template_clause],
        policy_clauses=[],
        form_data={},
        collected_requirements={},
        requirements_text="Electricity bill shall be paid by the 5th of every month.",
    )

    evidence = report["requirements"][0]
    assert evidence["resolution_type"] == "template"
    assert evidence["action"] == "patched"
    assert evidence["source_clause"] == "Electricity bill shall be paid by the 20th of every month."
    assert "Electricity bill shall be paid by the 5th of every month." in draft
    assert "User Requirement" not in draft


def test_template_match_stops_policy_search_when_already_satisfied():
    template_clause = _clause(
        "c1",
        "4. CONFIDENTIALITY",
        "Confidential information shall not be disclosed.",
        document_type_id="employee-agreement",
    )
    policy_clause = _clause(
        "p1",
        "POLICY - Policy 31",
        "Confidential company information shall not be disclosed.",
        document_type_id="employee-policies",
    )
    policy_clause.metadata["source_document"] = "policy"

    draft, report = resolve_requirements(
        template_clauses=[template_clause],
        policy_clauses=[policy_clause],
        form_data={},
        collected_requirements={},
        requirements_text="Employee must not disclose confidential company information.",
    )

    evidence = report["requirements"][0]
    assert evidence["resolution_type"] == "template"
    assert evidence["action"] == "already_satisfied"
    assert evidence["selected_clause"] == template_clause.content
    assert evidence["rejected_candidates"] == []
    assert policy_clause.content not in draft
    assert report["policy_resolved"] == 0


def test_policy_resolution_selects_only_highest_scoring_approved_clause():
    template_clause = _clause(
        "c1",
        "10. PRIVACY AND CONFIDENTIALITY",
        "The parties shall comply with privacy and confidentiality obligations.",
        document_type_id="employee-agreement",
    )
    template_clause.metadata["topic_tags"] = ["privacy"]
    policies = [
        clause
        for clause in VectorStoreService().get_clauses_by_document_type("employee-policies")
        if clause.metadata.get("source_document") == "policy"
    ]

    draft, report = resolve_requirements(
        template_clauses=[template_clause],
        policy_clauses=policies,
        form_data={},
        collected_requirements={},
        requirements_text="Employee must not disclose confidential company information.",
    )

    evidence = report["requirements"][0]
    assert evidence["resolution_type"] == "policy"
    assert evidence["action"] == "inserted"
    assert evidence["selected_clause"] == "Confidential information shall not be disclosed."
    assert evidence["similarity_score"] >= 0.08
    assert "Confidential information shall not be disclosed." in draft
    assert "Customer information shall remain confidential." not in draft
    assert "Employee shall use confidential information only for business purposes." not in draft
    rejected_text = {item["selected_clause"] for item in evidence["rejected_candidates"]}
    assert "Customer information shall remain confidential." in rejected_text
    assert "Employee shall use confidential information only for business purposes." in rejected_text
    assert all(item["rejection_reason"] for item in evidence["rejected_candidates"])
    assert draft.count("Confidential information shall not be disclosed.") == 1


def test_employee_requirements_resolve_from_policy_and_unmatched_go_to_human_review():
    client = TestClient(app)
    payload = {
        "document_type_id": "employee-agreement",
        "form_data": {
            "company_name": "Acme Inc",
            "employee_name": "Riya Shah",
            "effective_date": "2026-07-01",
            "job_title": "Engineer",
            "salary_amount": "100000",
            "salary_frequency": "year",
            "start_date": "2026-07-01",
            "governing_law_state": "Delaware",
        },
        "requirements_text": (
            "Employee must not disclose confidential company information.\n"
            "Employee must return all company equipment when employment ends.\n"
            "Employee shall receive free lunch coupons every Friday."
        ),
    }

    generated = client.post(
        "/api/v1/contracts/generate",
        json=payload,
        headers={"Authorization": "Bearer dev-token"},
    )

    assert generated.status_code == 200
    body = generated.json()
    draft = body["draft_text"]
    report = body["assembly_report"]["requirement_resolution"]
    evidence = {item["requirement"]: item for item in report["requirements"]}

    confidentiality = evidence["Employee must not disclose confidential company information"]
    assert confidentiality["resolution_type"] == "policy"
    assert confidentiality["action"] == "inserted"
    assert confidentiality["selected_clause"] == "Confidential information shall not be disclosed."
    assert confidentiality["selected_clause"] in draft
    assert "Customer information shall remain confidential." not in draft
    assert "Employee shall use confidential information only for business purposes." not in draft
    assert any(
        item["rejection_reason"] == "lower_similarity_than_selected"
        for item in confidentiality["rejected_candidates"]
    )

    equipment = evidence["Employee must return all company equipment when employment ends"]
    assert equipment["resolution_type"] == "policy"
    assert equipment["action"] == "inserted"
    assert equipment["selected_clause"] == "Company property shall be returned upon termination."
    assert equipment["selected_clause"] in draft

    lunch = evidence["Employee shall receive free lunch coupons every Friday"]
    assert lunch["resolution_type"] == "unresolved"
    assert lunch["action"] == "unresolved"
    assert lunch["message"] == "No approved policy found. Human review required."
    assert lunch in report["human_review_entries"]
    assert "free lunch coupons" not in draft.lower()
    assert "POLICY - Policy" not in draft
    assert "STANDARD EMPLOYMENT AGREEMENT POLICIES" not in draft
    assert "SECTION 4 — CONFIDENTIALITY AND DATA PROTECTION POLICIES" not in draft
    assert "{{" not in draft
    assert body["placeholders_missing"] == []


def test_policy_faiss_resolution_inserts_example_clauses_without_human_review():
    client = TestClient(app)
    payload = {
        "document_type_id": "employee-agreement",
        "form_data": {
            "company_name": "Acme Inc",
            "employee_name": "Riya Shah",
            "effective_date": "2026-07-01",
            "job_title": "Engineer",
            "salary_amount": "100000",
            "salary_frequency": "year",
            "start_date": "2026-07-01",
            "governing_law_state": "Delaware",
        },
        "requirements_text": (
            "Employee must keep passwords secure.\n"
            "Employee must avoid conflicts of interest.\n"
            "Employee must cooperate in protecting company intellectual property.\n"
            "Employee must follow workplace safety regulations."
        ),
    }

    generated = client.post(
        "/api/v1/contracts/generate",
        json=payload,
        headers={"Authorization": "Bearer dev-token"},
    )

    assert generated.status_code == 200
    body = generated.json()
    draft = body["draft_text"]
    report = body["assembly_report"]["requirement_resolution"]
    evidence = {item["requirement"]: item for item in report["requirements"]}
    expected = {
        "Employee must keep passwords secure": "Passwords shall remain secure.",
        "Employee must avoid conflicts of interest": "Employees shall avoid conflicts of interest.",
        "Employee must cooperate in protecting company intellectual property": "Employees shall cooperate in IP protection.",
        "Employee must follow workplace safety regulations": "Workplace safety regulations shall be followed.",
    }

    assert report["policy_resolved"] == 4
    assert report["unresolved"] == []
    assert len(report["inserted_clauses"]) == 4
    assert report["draft_before_insertion"] != report["draft_after_insertion"]
    for requirement, clause_text in expected.items():
        item = evidence[requirement]
        assert item["status"] == "resolved"
        assert item["resolution_type"] == "policy"
        assert item["action"] == "inserted"
        assert item["matched_clause_id"]
        assert item["matched_section"]
        assert item["similarity_score"] >= 0.08
        assert item["selected_clause"] == clause_text
        assert clause_text in draft
        assert requirement not in [entry["requirement"] for entry in report["human_review_entries"]]


def test_duplicate_witness_and_signature_blocks_are_removed():
    draft = """
1. TERMS

Body.

IN WITNESS WHEREOF, the parties have executed this Agreement.

Signature: ___________________

2. EXTRA

More body.

IN WITNESS WHEREOF, the parties have executed this Agreement.

Signature: ___________________
"""

    cleaned = remove_duplicate_execution_blocks(draft)

    assert cleaned.count("IN WITNESS WHEREOF") == 1
    assert cleaned.count("Signature:") == 1


def test_contradictory_requirement_goes_to_contradiction_review():
    template_clause = _clause(
        "c1",
        "8. PETS",
        "Pets are allowed.",
        document_type_id="rental-agreement",
    )

    draft, report = resolve_requirements(
        template_clauses=[template_clause],
        policy_clauses=[],
        form_data={},
        collected_requirements={},
        requirements_text="Pets are prohibited.",
    )

    evidence = report["requirements"][0]
    assert evidence["decision"] == "CONTRADICTION_REVIEW"
    assert evidence["conflicting_clause"] == "Pets are allowed."
    assert report["contradiction_count"] == 1
    assert report["coverage_validation"]["passed"] is True
    assert "Pets are prohibited" not in draft


def test_policy_clause_reuse_inserts_once_and_maps_multiple_requirements():
    client = TestClient(app)
    payload = {
        "document_type_id": "employee-agreement",
        "form_data": {
            "company_name": "Acme Inc",
            "employee_name": "Riya Shah",
            "effective_date": "2026-07-01",
            "job_title": "Engineer",
            "salary_amount": "100000",
            "salary_frequency": "year",
            "start_date": "2026-07-01",
            "governing_law_state": "Delaware",
        },
        "requirements_text": (
            "Employee must keep passwords secure.\n"
            "Passwords shall be protected from unauthorized access."
        ),
    }

    generated = client.post(
        "/api/v1/contracts/generate",
        json=payload,
        headers={"Authorization": "Bearer dev-token"},
    )

    assert generated.status_code == 200
    body = generated.json()
    report = body["assembly_report"]["requirement_resolution"]
    password_reuse = [
        item for item in report["policy_clause_reuse"]
        if item["policy_clause"] == "Passwords shall remain secure."
    ]

    assert body["draft_text"].count("Passwords shall remain secure.") == 1
    assert password_reuse
    assert len(password_reuse[0]["requirements_satisfied"]) == 2
    assert report["coverage_validation"]["passed"] is True


def test_final_generation_validation_blocks_duplicate_execution_and_contradiction():
    validation = validate_final_generation(
        "Body.\n\nIN WITNESS WHEREOF\n\nSignature: ____\n\nIN WITNESS WHEREOF\n\nSignature: ____",
        {
            "requirement_resolution": {
                "requirements": [
                    {
                        "requirement_id": "REQ-001",
                        "requirement": "Pets are prohibited",
                        "decision": "CONTRADICTION_REVIEW",
                    }
                ],
                "contradiction_requirements": [{"requirement_id": "REQ-001"}],
                "coverage_validation": {
                    "total_requirements": 1,
                    "resolved_requirements": [],
                    "human_review_requirements": [],
                    "contradiction_requirements": [{"requirement_id": "REQ-001"}],
                    "missing_requirements": [],
                },
            }
        },
    )

    assert validation["passed"] is False
    assert "Duplicated witness blocks found" in validation["flags"]
    assert "Duplicated signature blocks found" in validation["flags"]
    assert "Unresolved contradiction review entries exist" in validation["flags"]
