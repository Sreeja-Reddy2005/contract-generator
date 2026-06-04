import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from app.agents.nodes.validation import (
    _validate_clause_replacement,
    template_content_preserved,
    validate_cross_references,
)
from app.agents.placement_planner import find_policy_insertion_location
from app.models.schemas import ClauseRecord
from app.services import special_conditions as sc
from app.services.document_graph import (
    associated_policy_paths,
    build_unified_clause_set,
    infer_policy_topic,
    infer_section_topic,
    is_policy_topic_allowed,
    load_associated_policy_clauses,
)


def clause(
    clause_id: str,
    title: str,
    content: str,
    order_index: int = 0,
    source_document: str = "agreement",
    document_type_id: str = "sample-rental-agreement",
) -> ClauseRecord:
    return ClauseRecord(
        clause_id=clause_id,
        document_type_id=document_type_id,
        section_title=title,
        content=content,
        placeholders=[],
        order_index=order_index,
        metadata={"source_document": source_document},
    )


def test_duplicate_policy_clause_blocks_insertion(monkeypatch):
    agreement_clause = clause(
        "a1",
        "PET POLICY",
        "Pets are permitted with prior approval.",
    )
    policy_clause = clause(
        "p1",
        "Pet Policy - Policy 1",
        "Pets are permitted with prior approval.",
        source_document="policy",
    )
    monkeypatch.setattr(
        sc,
        "get_settings",
        lambda: SimpleNamespace(duplicate_block_threshold=0.92),
    )
    monkeypatch.setattr(sc, "match_agreement_clause", lambda clauses, requirement: None)
    monkeypatch.setattr(
        sc,
        "match_policy_clause",
        lambda clauses, requirement: {
            "matched_clause": policy_clause,
            "matched_profile": {"source_document": "policy"},
            "similarity_score": 0.99,
            "threshold": 0.78,
        },
    )

    draft, report = sc.render_inline_special_conditions_with_tracking(
        [agreement_clause],
        {},
        {
            "conditions": [
                {
                    "requirement_id": "REQ-001",
                    "topic": "pets",
                    "source_detail": "Pets are permitted with prior approval.",
                }
            ]
        },
    )
    placement = report["placements"][0]

    assert placement["status"] == "duplicate_policy_clause_blocked"
    assert placement["action"] == "no_change"
    assert placement["duplicate_check"]["is_duplicate"] is True
    assert draft.count("Pets are permitted with prior approval.") == 1

    validation = sc.validate_requirement_tracking(
        draft,
        {"requirements": [placement], "total": 1, "handled": 1},
    )
    assert validation["passed"] is True
    assert any("duplicate policy clause blocked" in w for w in validation["warnings"])


def test_template_match_updates_only_changed_value():
    agreement_clause = clause(
        "a1",
        "UTILITIES",
        "Electricity bill shall be paid by the 20th of every month.",
    )

    draft, report = sc.render_inline_special_conditions_with_tracking(
        [agreement_clause],
        {},
        {
            "conditions": [
                {
                    "requirement_id": "REQ-001",
                    "topic": "utilities",
                    "source_detail": "Electricity bill shall be paid before the 5th.",
                }
            ]
        },
    )
    placement = report["placements"][0]

    assert placement["status"] == "updated_template_clause_value"
    assert placement["source_document"] == "agreement"
    assert "Electricity bill shall be paid by the 5th of every month." in draft
    assert "before the 5th" not in draft
    preservation = template_content_preserved(
        placement["original_text"],
        placement["replacement_text"],
    )
    assert preservation["passed"] is True


def test_template_match_duplicate_blocks_without_policy_lookup():
    agreement_clause = clause(
        "a1",
        "PET POLICY",
        "Pets are permitted with prior approval.",
    )

    draft, report = sc.render_inline_special_conditions_with_tracking(
        [agreement_clause],
        {},
        {
            "conditions": [
                {
                    "requirement_id": "REQ-001",
                    "topic": "pets",
                    "source_detail": "Pets are permitted with prior approval.",
                }
            ]
        },
    )
    placement = report["placements"][0]

    assert placement["status"] == "duplicate_policy_clause_blocked"
    assert placement["source_document"] == "agreement"
    assert draft.count("Pets are permitted with prior approval.") == 1


def test_conflicting_policy_clause_blocks_insertion(monkeypatch):
    agreement_clause = clause(
        "a1",
        "PET POLICY",
        "Pets are permitted with prior approval.",
    )
    policy_clause = clause(
        "p1",
        "Pet Policy - Policy 1",
        "Pets are prohibited.",
        source_document="policy",
    )
    monkeypatch.setattr(sc, "match_agreement_clause", lambda clauses, requirement: None)
    monkeypatch.setattr(
        sc,
        "match_policy_clause",
        lambda clauses, requirement: {
            "matched_clause": policy_clause,
            "matched_profile": {"source_document": "policy"},
            "similarity_score": 0.99,
            "threshold": 0.78,
        },
    )

    draft, report = sc.render_inline_special_conditions_with_tracking(
        [agreement_clause],
        {},
        {
            "conditions": [
                {
                    "requirement_id": "REQ-001",
                    "topic": "pets",
                    "source_detail": "Pets are prohibited.",
                }
            ]
        },
    )
    placement = report["placements"][0]

    assert placement["status"] == "conflict_detected"
    assert placement["action"] == "no_change"
    assert placement["conflict"]["has_conflict"] is True
    assert "Pets are prohibited." not in draft

    validation = _validate_clause_replacement(
        draft,
        {"requirements": [placement]},
        [agreement_clause],
    )
    assert validation["passed"] is True
    assert validation["conflict_count"] == 1


def test_no_approved_policy_found_status():
    agreement_clause = clause(
        "a1",
        "GENERAL",
        "The parties shall cooperate in good faith.",
        document_type_id="unknown-agreement",
    )

    draft, report = sc.render_inline_special_conditions_with_tracking(
        [agreement_clause],
        {},
        {
            "conditions": [
                {
                    "requirement_id": "REQ-001",
                    "topic": "space_elevator",
                    "source_detail": "Supplier must maintain a lunar launch site.",
                }
            ]
        },
    )
    placement = report["placements"][0]

    assert placement["status"] == "no_approved_policy_found"
    assert placement["action"] == "no_change"
    assert "lunar launch site" not in draft


def test_payment_policy_priority_places_online_payment_in_term_and_rent():
    agreement = [
        clause(
            "a1",
            "1. TERM AND RENT",
            "Tenant shall pay monthly rent on or before the rent due date. "
            "Rent collection and payment obligations are stated here.",
            1,
        ),
        clause(
            "a2",
            "2. STANDARD TERMS AND CONDITIONS",
            "Tenant shall comply with standard terms and conditions of the tenancy.",
            2,
        ),
        clause("a3", "OPTIONAL SCHEDULE B - PET POLICY", "Pets are permitted with prior approval.", 3),
        clause(
            "a4",
            "OPTIONAL SCHEDULE E - TAX AND CHARGE INCREASES",
            "Tax and charge increases shall comply with notice requirements.",
            4,
        ),
        clause(
            "a5",
            "OPTIONAL SCHEDULE F - SECURITY DEPOSIT",
            "Security deposit shall be paid and may be applied as permitted by law.",
            5,
        ),
    ]
    policy_clause = clause(
        "p1",
        "SECTION 1 - RENT AND PAYMENT POLICIES - Policy 4",
        "Rent payments shall be made through approved payment methods only.",
        source_document="policy",
    )

    placement = find_policy_insertion_location(
        agreement,
        policy_clause,
        "Online payment methods should be allowed for rent collection.",
    )

    assert infer_policy_topic(policy_clause.section_title + " " + policy_clause.content) == "payment"
    assert placement["target_section_title"] == "1. TERM AND RENT"
    assert placement["target_section_topic"] == "payment"
    assert is_policy_topic_allowed(placement["policy_topic"], placement["target_section_topic"])
    assert placement["priority_rank"] == 1
    assert placement["target_section_title"] not in {
        "OPTIONAL SCHEDULE E - TAX AND CHARGE INCREASES",
        "OPTIONAL SCHEDULE F - SECURITY DEPOSIT",
        "OPTIONAL SCHEDULE B - PET POLICY",
    }


def test_overload_prevention_balances_multiple_payment_insertions():
    agreement = [
        clause(
            "a1",
            "1. TERM AND RENT",
            "Tenant shall pay monthly rent on or before the rent due date. "
            "Rent collection and payment obligations are stated here.",
            1,
        ),
        clause(
            "a2",
            "2. STANDARD TERMS AND CONDITIONS",
            "Tenant shall comply with standard terms and conditions of the tenancy.",
            2,
        ),
        clause(
            "a3",
            "OPTIONAL SCHEDULE A - UTILITIES AND BILLS",
            "Utility charges and billing obligations are handled in this section.",
            3,
        ),
        clause(
            "a4",
            "OPTIONAL SCHEDULE E - TAX AND CHARGE INCREASES",
            "Tax and charge increases shall comply with notice requirements.",
            4,
        ),
    ]
    policies = [
        clause("p1", "Rent Policy 4", "Rent payments shall be made through approved payment methods only.", source_document="policy"),
        clause("p2", "Rent Policy 2", "Late rent payments may incur penalties, interest, or administrative charges.", source_document="policy"),
        clause("p3", "Rent Policy 5", "Partial rent payments may be rejected unless approved in writing.", source_document="policy"),
        clause("p4", "Rent Policy 8", "Returned or dishonored payments may result in additional processing charges.", source_document="policy"),
        clause("p5", "Rent Policy 9", "Rent increases shall comply with applicable housing laws and notice requirements.", source_document="policy"),
    ]
    requirements = [
        "Online payment methods should be allowed for rent collection.",
        "Late rent payment penalties should apply.",
        "Partial rent payments may be rejected.",
        "Returned payments should result in processing charges.",
        "Rent increases must follow housing law notice requirements.",
    ]
    insertion_counts: dict[str, int] = {}
    section_topics: dict[str, set[str]] = {}

    for requirement, policy in zip(requirements, policies):
        placement = find_policy_insertion_location(
            agreement,
            policy,
            requirement,
            insertion_counts=insertion_counts,
            section_topics=section_topics,
        )
        target = placement["target_clause_id"]
        if target:
            insertion_counts[target] = insertion_counts.get(target, 0) + 1
            section_topics.setdefault(target, set()).add(placement["policy_topic"])

    assert max(insertion_counts.values()) <= 2
    assert insertion_counts.get("a2", 0) == 0


@pytest.mark.parametrize(
    ("name", "clauses", "should_load"),
    [
        ("Rental Agreement", [clause("r1", "RESIDENTIAL RENTAL AGREEMENT", "Lease between Landlord and Tenant.")], True),
        ("Employment Agreement", [clause("e1", "EMPLOYMENT AGREEMENT", "Employer employs Employee.", document_type_id="employment-doc")], True),
        ("NDA Agreement", [clause("n1", "MUTUAL NON-DISCLOSURE AGREEMENT", "Confidential information is protected.", document_type_id="nda-doc")], True),
        ("Vendor Agreement", [clause("v1", "MASTER SERVICES AGREEMENT", "Vendor provides services.", document_type_id="vendor-doc")], True),
        ("SaaS Agreement", [clause("s1", "SAAS SUBSCRIPTION AGREEMENT", "Provider hosts software services.", document_type_id="saas-doc")], True),
    ],
)
def test_generic_multi_agreement_policy_loading(name, clauses, should_load):
    policies = load_associated_policy_clauses(clauses)
    unified = build_unified_clause_set(clauses)

    assert associated_policy_paths(clauses) == [], name
    if clauses[0].document_type_id == "sample-rental-agreement":
        assert policies, name
        assert all(p.metadata.get("source_document") == "policy" for p in policies), name
        assert len(unified) == len(clauses) + len(policies), name
    else:
        assert policies == [], name
        assert len(unified) == len(clauses), name


def test_cross_reference_integrity_is_validated_after_insertion():
    draft = "1. PAYMENT\n\nSee Section 7 for remedies.\n\n2. REMEDIES\n\nRemedies apply."
    report = validate_cross_references(draft)

    assert report["passed"] is False
    assert report["broken"][0]["text"] == "See Section 7"
    assert "Broken cross-reference: See Section 7" in report["flags"]


def test_policy_clause_metadata_contains_required_version_fields():
    policy = clause(
        "p1",
        "RETURN OF PROPERTY POLICY",
        "Employee must return all company property after termination.",
        source_document="policy",
    )
    policy.metadata.update({
        "policy_id": "policy-doc:1",
        "version": "1.0.0",
        "last_updated": "2026-06-03",
    })

    assert {"policy_id", "version", "source_document", "last_updated"} <= set(policy.metadata)
    assert policy.metadata["source_document"] == "policy"


def test_policy_topic_and_allowed_section_filter_are_explicit():
    policy_clause = clause(
        "p1",
        "SECTION 1 - RENT AND PAYMENT POLICIES - Policy 4",
        "Rent payments shall be made through approved payment methods only.",
        source_document="policy",
    )
    term_section = clause(
        "a1",
        "1. TERM AND RENT",
        "Tenant shall pay monthly rent on or before the rent due date. "
        "Rent collection and payment obligations are stated here.",
    )

    policy_topic = infer_policy_topic(policy_clause.section_title + " " + policy_clause.content)
    section_topic = infer_section_topic(term_section.section_title + " " + term_section.content)

    assert policy_topic == "payment"
    assert section_topic == "payment"
    assert is_policy_topic_allowed(policy_topic, section_topic)


@pytest.mark.parametrize(
    ("requirement", "policy_text", "expected_topic", "expected_section"),
    [
        (
            "Utility charges must be paid before due dates.",
            "Tenant shall pay assigned utility charges before due dates.",
            "utilities",
            "OPTIONAL SCHEDULE A - UTILITIES AND BILLS",
        ),
        (
            "Pet-related damage should remain tenant responsibility.",
            "Pet-related property damage shall remain Tenant responsibility.",
            "pets",
            "OPTIONAL SCHEDULE B - PET POLICY",
        ),
        (
            "Structural modifications require prior written approval.",
            "Structural modifications require prior written approval.",
            "alterations",
            "OPTIONAL SCHEDULE C - PROPERTY ALTERATIONS",
        ),
        (
            "Early lease termination shall require written notice.",
            "Early lease termination shall require written notice.",
            "termination",
            "4. TERM",
        ),
    ],
)
def test_rental_policy_topic_placements(requirement, policy_text, expected_topic, expected_section):
    agreement = [
        clause("a1", "1. TERM AND RENT", "Tenant shall pay monthly rent on or before the rent due date.", 1),
        clause("a2", "2. STANDARD TERMS AND CONDITIONS", "Tenant shall comply with standard terms and conditions.", 2),
        clause("a3", "4. TERM", "The lease term and termination notice obligations are stated here.", 3),
        clause("a4", "OPTIONAL SCHEDULE A - UTILITIES AND BILLS", "Utility billing obligations are stated here.", 4),
        clause("a5", "OPTIONAL SCHEDULE B - PET POLICY", "Pet ownership rules are stated here.", 5),
        clause("a6", "OPTIONAL SCHEDULE C - PROPERTY ALTERATIONS", "Property alterations and fixture rules are stated here.", 6),
        clause("a7", "OPTIONAL SCHEDULE F - SECURITY DEPOSIT", "Security deposit obligations are stated here.", 7),
    ]
    policy_clause = clause("p1", "Retrieved Policy", policy_text, source_document="policy")

    placement = find_policy_insertion_location(agreement, policy_clause, requirement)

    assert placement["policy_topic"] == expected_topic
    assert placement["target_section_title"] == expected_section
    assert placement["placement_valid"] is True
