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
        "loss_type": "water_sudden_discharge",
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
    assert names == {"lookup_policy", "search_policy_wording", "create_draft_claim", "escalate_to_adjuster", "save_preference"}


def test_model_cannot_set_policyholder_id_or_store():
    for t in TOOLS:
        props = t.tool_call_schema.model_json_schema()["properties"]
        assert "policyholder_id" not in props
        assert "store" not in props


# --- lookup_policy (read-only) -------------------------------------------

def test_lookup_own_policy():
    result = lookup_policy.invoke({"policy_number": "home-2001", "policyholder_id": "PH-001"})
    assert result["found"] is True
    policy = result["policy"]
    assert policy["property_address"] == "12 Elm St, Springfield, IL 62704"
    assert policy["form"].startswith("CA-HO3")
    assert "water_sudden_discharge" in policy["coverages"]
    assert "earthquake" not in policy["coverages"]  # no earthquake endorsement


def test_endorsement_adds_coverage():
    result = lookup_policy.invoke({"policy_number": "HOME-3001", "policyholder_id": "PH-003"})
    policy = result["policy"]
    assert policy["holder_name"] == "Dana Whitfield"
    assert "CA-EQ1 Earthquake" in policy["endorsements"]
    assert "earthquake" in policy["coverages"]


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
                   loss_type="water_sudden_discharge", loss_date="2026-12-01")
    )
    assert result["created"] is True
    assert result["status"] == "pending_adjuster_review"
    assert fresh_store.claims[result["claim_id"]]["review_reasons"] == ["coverage_question"]


@pytest.mark.parametrize("loss_type", ["flood", "earthquake"])
def test_loss_not_on_policy_goes_to_review(fresh_store, loss_type):
    # HOME-2001 has no flood cover (never on homeowners) and no earthquake endorsement.
    result = create_draft_claim.invoke(claim_args(loss_type=loss_type))
    assert result["status"] == "pending_adjuster_review"
    assert fresh_store.claims[result["claim_id"]]["review_reasons"] == ["coverage_question"]


def test_earthquake_with_endorsement_is_a_normal_draft():
    result = create_draft_claim.invoke(
        claim_args(policy_number="HOME-3001", policyholder_id="PH-003", loss_type="earthquake")
    )
    assert result["status"] == "draft"


def test_flood_is_never_covered_even_with_endorsements():
    result = create_draft_claim.invoke(
        claim_args(policy_number="HOME-3001", policyholder_id="PH-003", loss_type="flood")
    )
    assert result["status"] == "pending_adjuster_review"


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


# --- save_preference (long-term memory) ------------------------------------

def test_save_preference_uses_session_namespace():
    from langgraph.store.memory import InMemoryStore

    from claims_assistant.tools import load_preferences, save_preference

    store = InMemoryStore()
    result = save_preference.invoke(
        {"key": "contact_method", "value": " email ", "policyholder_id": "PH-003", "store": store}
    )
    assert result["saved"] is True
    assert store.get(("users", "PH-003"), "contact_method").value == {"value": "email"}
    assert load_preferences(store, "PH-003") == {"contact_method": "email"}
    assert load_preferences(store, "PH-001") == {}  # other policyholders see nothing


def test_save_preference_only_allows_known_keys():
    from claims_assistant.tools import save_preference

    allowed = save_preference.tool_call_schema.model_json_schema()["properties"]["key"]["enum"]
    assert set(allowed) == {"contact_method", "contact_email", "contact_phone", "preferred_name"}
