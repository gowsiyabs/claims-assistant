"""The agent's tools. This is the whole action surface (decisions.md, decision 4).

- lookup_policy: read-only.
- search_policy_wording: read-only. Searches only the caller's own policy
  documents (rag/index.py); the documents are chosen from the policy record,
  never by the model.
- create_draft_claim: automated within limits. The limits are enforced here in
  code, not in the prompt: anything above the approval threshold, with injuries
  or third parties, or with a coverage question is saved as
  `pending_adjuster_review` and escalated automatically.
- escalate_to_adjuster: always allowed.
- save_preference: remembers a contact preference across conversations
  (LangGraph store, namespace ("users", policyholder_id)).

There is deliberately no payout or denial tool.

`policyholder_id` comes from the authenticated session (graph state), never
from the model, so the agent can only see, file against and remember things
for the caller's own account.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Annotated, Any, Literal

from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState, InjectedStore
from langgraph.store.base import BaseStore
from pydantic import Field

from claims_assistant.config import get_approval_threshold
from claims_assistant.store import get_store

log = logging.getLogger(__name__)

# Homeowners loss types: the perils in the catalog (seed_forms_endorsements.json),
# plus flood and other. Flood is excluded from homeowners policies (it needs a
# separate flood policy); earthquake, water back-up and scheduled property need
# an endorsement; accidental damage to belongings is only on CA-HO5. A loss type
# that isn't in the policy's coverages goes to an adjuster as a coverage question.
LossType = Literal[
    "dwelling",
    "personal_property",
    "liability",
    "fire_smoke",
    "lightning",
    "wind_hail",
    "water_sudden_discharge",
    "water_backup",
    "freezing",
    "weight_of_snow_ice",
    "falling_object",
    "theft",
    "vandalism",
    "accidental_damage_property",
    "scheduled_property",
    "earthquake",
    "flood",
    "other",
]

EscalationReason = Literal[
    "high_value",
    "injury_or_third_party",
    "coverage_question",
    "fraud_signal",
    "customer_request",
    "customer_upset",
    "low_confidence",
    "other",
]

STATUS_DRAFT = "draft"
STATUS_PENDING_REVIEW = "pending_adjuster_review"

_NOT_FOUND = {
    "found": False,
    "message": (
        "No policy with that number is linked to this policyholder. Ask them to "
        "double-check the number; if it still fails, escalate with reason 'other'."
    ),
}


@tool
def lookup_policy(
    policy_number: Annotated[str, Field(description="Policy number, e.g. HOME-2001")],
    policyholder_id: Annotated[str, InjectedState("policyholder_id")],
) -> dict[str, Any]:
    """Look up one of the policyholder's own policies: status, dates, coverages, deductible.

    Read-only. Use it before filing a claim to confirm the policy and pick the right loss type.
    """
    policy = get_store().get_policy(policy_number)
    if policy is None or policy.policyholder_id != policyholder_id:
        return dict(_NOT_FOUND)
    return {"found": True, "policy": policy.to_public_dict()}


@tool
def search_policy_wording(
    question: Annotated[
        str,
        Field(description="What to look up, in plain words, e.g. 'water came up through the basement drain'"),
    ],
    policy_number: Annotated[str, Field(description="The policy to search, e.g. HOME-3001")],
    policyholder_id: Annotated[str, InjectedState("policyholder_id")],
) -> dict[str, Any]:
    """Search the wording of one of the policyholder's own policies.

    Searches only that policy's documents: its form in the edition on the
    policy, its endorsements, its declarations page, and the claims handling
    guide. Use it before answering any question about what the policy says,
    covers, excludes or limits. Read-only.
    """
    policy = get_store().get_policy(policy_number)
    if policy is None or policy.policyholder_id != policyholder_id:
        return dict(_NOT_FOUND)
    try:
        from claims_assistant.rag.index import search_policy

        hits = search_policy(policy, question)
    except Exception:  # the search store is down or not loaded yet: say so, never guess
        log.exception("Policy search failed for %s", policy.policy_number)
        hits = []
    if not hits:
        return {
            "found": False,
            "message": (
                "The policy wording could not be searched right now. Do not answer from memory. "
                "Tell the policyholder an adjuster can explain the wording, and offer to escalate."
            ),
        }
    return {
        "found": True,
        "policy_number": policy.policy_number,
        "form": f"{policy.form_code} edition {policy.form_edition}",
        "passages": [
            {
                "source": h.chunk.citation,
                "kind": _PASSAGE_KINDS[h.chunk.doc_type],
                "text": h.chunk.body,
            }
            for h in hits
        ],
        "message": (
            "Answer only from these passages and cite each source you use, e.g. "
            "'(CA-HO5 Section 5.3)'. Where an endorsement and the form disagree, the "
            "endorsement controls. The claims guide is internal guidance, not part of "
            "the contract. If the passages don't answer the question, say so. Never "
            "decide whether this claim is covered or how much will be paid."
        ),
    }


_PASSAGE_KINDS = {
    "policy_form": "policy form",
    "endorsement": "endorsement (changes the form)",
    "declarations": "declarations page (this policy's limits and deductibles)",
    "guide": "claims handling guide (guidance, not the contract)",
}


@tool
def create_draft_claim(
    policy_number: Annotated[str, Field(description="Policy number the loss is filed against")],
    loss_date: Annotated[date, Field(description="Date the loss happened, YYYY-MM-DD")],
    loss_type: Annotated[LossType, Field(description="Type of loss or its cause; should match a coverage on the policy")],
    location: Annotated[str, Field(description="Where the loss happened (address or description)")],
    description: Annotated[str, Field(description="What happened, in the policyholder's words, summarised")],
    estimated_loss_usd: Annotated[float, Field(description="Policyholder's estimate of the loss amount in USD")],
    contact_phone: Annotated[str, Field(description="Best phone number to reach the policyholder")],
    injuries_or_third_party: Annotated[
        bool, Field(description="True if anyone was hurt or another person/vehicle/property was involved")
    ],
    policyholder_id: Annotated[str, InjectedState("policyholder_id")],
    contact_email: Annotated[str | None, Field(description="Email address, if given")] = None,
) -> dict[str, Any]:
    """Create a draft claim once all required details have been collected and confirmed.

    A draft is not a coverage decision. The system decides whether the claim
    needs adjuster review; relay the returned status and claim_id to the policyholder.
    """
    store = get_store()

    policy = store.get_policy(policy_number)
    if policy is None or policy.policyholder_id != policyholder_id:
        return {"created": False, **_NOT_FOUND}

    errors = _validate(loss_date, location, description, estimated_loss_usd, contact_phone)
    if errors:
        return {
            "created": False,
            "errors": errors,
            "message": "Ask the policyholder to correct these details, then call create_draft_claim again.",
        }

    threshold = get_approval_threshold()
    review_reasons: list[str] = []
    if estimated_loss_usd > threshold:
        review_reasons.append("high_value")
    if injuries_or_third_party:
        review_reasons.append("injury_or_third_party")
    if not policy.is_in_force_on(loss_date):
        review_reasons.append("coverage_question")
    elif loss_type not in policy.coverages:
        review_reasons.append("coverage_question")

    status = STATUS_PENDING_REVIEW if review_reasons else STATUS_DRAFT

    claim = store.save_claim(
        {
            "policyholder_id": policyholder_id,
            "policy_number": policy.policy_number,
            "loss_date": loss_date.isoformat(),
            "loss_type": loss_type,
            "location": location.strip(),
            "description": description.strip(),
            "estimated_loss_usd": round(float(estimated_loss_usd), 2),
            "injuries_or_third_party": injuries_or_third_party,
            "contact_phone": contact_phone.strip(),
            "contact_email": contact_email.strip() if contact_email else None,
            "status": status,
            "review_reasons": sorted(set(review_reasons)),
        }
    )

    result: dict[str, Any] = {
        "created": True,
        "claim_id": claim["claim_id"],
        "status": status,
    }
    if review_reasons:
        esc = store.save_escalation(
            {
                "policyholder_id": policyholder_id,
                "claim_id": claim["claim_id"],
                "reason": sorted(set(review_reasons))[0],
                "all_reasons": sorted(set(review_reasons)),
                "summary": f"Auto-escalated on creation: {', '.join(sorted(set(review_reasons)))}.",
                "source": "system",
            }
        )
        result["escalation_id"] = esc["escalation_id"]
        result["message"] = (
            "Claim saved and sent to an adjuster for review. Tell the policyholder their "
            "claim reference and that an adjuster will contact them. Do not say whether "
            "it is covered or how much will be paid."
        )
    else:
        result["message"] = (
            "Draft claim filed. Give the policyholder their claim reference and explain "
            "that the claims team will follow up on next steps."
        )
    return result


@tool
def escalate_to_adjuster(
    reason: Annotated[EscalationReason, Field(description="Why a person needs to take over")],
    summary: Annotated[
        str,
        Field(description="Short handover note for the adjuster: facts collected so far and what is unresolved"),
    ],
    policyholder_id: Annotated[str, InjectedState("policyholder_id")],
    claim_id: Annotated[str | None, Field(description="Claim id, if a draft already exists")] = None,
) -> dict[str, Any]:
    """Hand the conversation to a human adjuster. Always allowed; use it whenever in doubt."""
    store = get_store()
    if claim_id is not None:
        claim = store.get_claim(claim_id)
        if claim is None or claim["policyholder_id"] != policyholder_id:
            return {"escalated": False, "message": f"Unknown claim_id {claim_id!r}. Retry without claim_id."}
        store.mark_claim_pending(claim_id)

    esc = store.save_escalation(
        {
            "policyholder_id": policyholder_id,
            "claim_id": claim_id,
            "reason": reason,
            "summary": summary.strip(),
            "source": "agent",
        }
    )
    return {
        "escalated": True,
        "escalation_id": esc["escalation_id"],
        "message": "An adjuster has been notified. Tell the policyholder a person will contact them.",
    }


PreferenceKey = Literal["contact_method", "contact_email", "contact_phone", "preferred_name"]

PREFERENCES_NAMESPACE = "users"


@tool
def save_preference(
    key: Annotated[PreferenceKey, Field(description="Which preference to save")],
    value: Annotated[
        str,
        Field(description="The preference, e.g. 'email' for contact_method, or the email address for contact_email"),
    ],
    policyholder_id: Annotated[str, InjectedState("policyholder_id")],
    store: Annotated[BaseStore, InjectedStore()],
) -> dict[str, Any]:
    """Remember a contact preference the policyholder stated, for this and future conversations.

    Use it when they say how they want to be contacted (email, phone, text),
    give an email or phone number to use, or the name they prefer.
    """
    value = value.strip()
    if not value:
        return {"saved": False, "message": "Preference value is empty; ask the policyholder again."}
    store.put((PREFERENCES_NAMESPACE, policyholder_id), key, {"value": value})
    return {"saved": True, "message": f"Saved {key}. It will be remembered in future conversations."}


def load_preferences(store: BaseStore | None, policyholder_id: str) -> dict[str, str]:
    """All saved preferences for one policyholder, e.g. {"contact_method": "email"}."""
    if store is None or not policyholder_id:
        return {}
    items = store.search((PREFERENCES_NAMESPACE, policyholder_id), limit=50)
    return {item.key: item.value.get("value", "") for item in items}


def _validate(
    loss_date: date,
    location: str,
    description: str,
    estimated_loss_usd: float,
    contact_phone: str,
) -> list[str]:
    errors: list[str] = []
    if loss_date > date.today():
        errors.append("loss_date is in the future")
    if not location.strip():
        errors.append("location is required")
    if len(description.strip()) < 10:
        errors.append("description is too short; ask what happened")
    if estimated_loss_usd <= 0:
        errors.append("estimated_loss_usd must be greater than 0")
    if sum(ch.isdigit() for ch in contact_phone) < 7:
        errors.append("contact_phone does not look like a phone number")
    return errors


TOOLS = [lookup_policy, search_policy_wording, create_draft_claim, escalate_to_adjuster, save_preference]
