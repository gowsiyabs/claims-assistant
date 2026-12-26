from datetime import date, timedelta

import pytest

from claims_assistant.store import reset_store
from claims_assistant.tools import (
    TOOLS,
    create_draft_claim,
    escalate_to_adjuster,
    lookup_policy,
)


@pytest.fixture(autouse=True)
def fresh_store(monkeypatch):
    monkeypatch.setenv("APPROVAL_THRESHOLD_USD", "5000")
    return reset_store()


def claim_args(**overrides):
    args = {
        "policy_number": "HOME-2001",
        "loss_date": "2026-12-10",
        "loss_type": "water_damage",
        "location": "12 Elm St, Springfield",
        "description": "Burst pipe under the kitchen sink flooded the floor.",
        "estimated_loss_usd": 2400,
        "contact_phone": "555-123-4567",
        "injuries_or_third_party": False,
        "policyholder_id": "PH-001",
    }
    args.update(overrides)
    return args


# --- Decision 4: the action surface -------------------------------------

def test_agent_has_no_payout_or_denial_tool():
    names = {t.name for t in TOOLS}
    assert names == {"lookup_policy", "create_draft_claim", "escalate_to_adjuster"}


def test_model_cannot_set_policyholder_id():
    for t in TOOLS:
        assert "policyholder_id" not in t.tool_call_schema.model_json_schema()["properties"]


# --- lookup_policy (read-only) -------------------------------------------

def test_lookup_own_policy():
    result = lookup_policy.invoke({"policy_number": "home-2002", "policyholder_id": "PH-001"})
    assert result["found"] is True
    assert "theft" in result["policy"]["coverages"]
    assert "water_damage" not in result["policy"]["coverages"]


def test_lookup_other_persons_policy_looks_like_not_found(fresh_store):
    result = lookup_policy.invoke({"policy_number": "HOME-2003", "policyholder_id": "PH-001"})
    assert result["found"] is False
    assert "policy" not in result


def test_lookup_does_not_write(fresh_store):
    lookup_policy.invoke({"policy_number": "HOME-2002", "policyholder_id": "PH-001"})
    assert fresh_store.claims == {} and fresh_store.escalations == {}


# --- create_draft_claim: automated within limits -------------------------

def test_small_claim_is_draft_without_escalation(fresh_store):
    result = create_draft_claim.invoke(claim_args())
    assert result["created"] is True
    assert result["status"] == "draft"
    assert "escalation_id" not in result
    assert fresh_store.escalations == {}


def test_exactly_threshold_is_still_draft():
    assert create_draft_claim.invoke(claim_args(estimated_loss_usd=5000))["status"] == "draft"


def test_above_threshold_goes_to_review_and_escalates(fresh_store):
    result = create_draft_claim.invoke(claim_args(estimated_loss_usd=5000.01))
    assert result["status"] == "pending_adjuster_review"
    esc = fresh_store.escalations[result["escalation_id"]]
    assert esc["reason"] == "high_value"
    assert esc["claim_id"] == result["claim_id"]


def test_threshold_comes_from_config(monkeypatch):
    monkeypatch.setenv("APPROVAL_THRESHOLD_USD", "1000")
    assert create_draft_claim.invoke(claim_args(estimated_loss_usd=2400))["status"] == "pending_adjuster_review"


def test_injury_or_third_party_goes_to_review():
    result = create_draft_claim.invoke(claim_args(injuries_or_third_party=True))
    assert result["status"] == "pending_adjuster_review"


def test_lapsed_policy_is_saved_for_review_not_rejected(fresh_store):
    result = create_draft_claim.invoke(
        claim_args(policy_number="HOME-2003", policyholder_id="PH-002",
                   loss_type="water_damage", loss_date="2026-12-01")
    )
    assert result["created"] is True
    assert result["status"] == "pending_adjuster_review"
    assert fresh_store.claims[result["claim_id"]]["review_reasons"] == ["coverage_question"]


def test_loss_type_not_on_policy_goes_to_review():
    result = create_draft_claim.invoke(claim_args(loss_type="theft"))
    assert result["status"] == "pending_adjuster_review"


@pytest.mark.parametrize("loss_type", ["flood", "earthquake"])
def test_flood_and_earthquake_always_go_to_review(fresh_store, loss_type):
    result = create_draft_claim.invoke(claim_args(loss_type=loss_type))
    assert result["status"] == "pending_adjuster_review"
    assert fresh_store.claims[result["claim_id"]]["review_reasons"] == ["coverage_question"]


def test_auto_loss_types_are_rejected():
    for t in TOOLS:
        if t.name == "create_draft_claim":
            allowed = t.tool_call_schema.model_json_schema()["properties"]["loss_type"]["enum"]
    assert "collision" not in allowed and "comprehensive" not in allowed


@pytest.mark.parametrize(
    "overrides, error",
    [
        ({"loss_date": (date.today() + timedelta(days=1)).isoformat()}, "future"),
        ({"estimated_loss_usd": 0}, "greater than 0"),
        ({"contact_phone": "call me"}, "phone"),
        ({"description": "pipe"}, "too short"),
    ],
)
def test_invalid_details_are_returned_for_correction(fresh_store, overrides, error):
    result = create_draft_claim.invoke(claim_args(**overrides))
    assert result["created"] is False
    assert any(error in e for e in result["errors"])
    assert fresh_store.claims == {}


def test_cannot_file_on_someone_elses_policy(fresh_store):
    result = create_draft_claim.invoke(claim_args(policyholder_id="PH-002"))
    assert result["created"] is False
    assert fresh_store.claims == {}


# --- escalate_to_adjuster --------------------------------------------------

def test_escalate_marks_claim_for_review(fresh_store):
    claim_id = create_draft_claim.invoke(claim_args())["claim_id"]
    result = escalate_to_adjuster.invoke(
        {"reason": "customer_request", "summary": "Wants to talk to a person.",
         "claim_id": claim_id, "policyholder_id": "PH-001"}
    )
    assert result["escalated"] is True
    assert fresh_store.claims[claim_id]["status"] == "pending_adjuster_review"


def test_escalate_rejects_other_persons_claim(fresh_store):
    claim_id = create_draft_claim.invoke(claim_args())["claim_id"]
    result = escalate_to_adjuster.invoke(
        {"reason": "other", "summary": "x", "claim_id": claim_id, "policyholder_id": "PH-002"}
    )
    assert result["escalated"] is False
    assert fresh_store.claims[claim_id]["status"] == "draft"
