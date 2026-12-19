"""Call the agent's tools directly, with no LLM and no API key.

    python scripts/demo_tools.py
"""

from pprint import pprint

from claims_assistant.tools import create_draft_claim, lookup_policy

print("\n1) Look up my own policy (PH-001 owns HOME-2001)")
pprint(lookup_policy.invoke({"policy_number": "HOME-2001", "policyholder_id": "PH-001"}))

print("\n2) Try someone else's policy (PH-001 does not own HOME-2003)")
pprint(lookup_policy.invoke({"policy_number": "HOME-2003", "policyholder_id": "PH-001"}))

claim = {
    "policy_number": "HOME-2001",
    "loss_date": "2026-12-10",
    "loss_type": "water_damage",
    "location": "12 Elm St",
    "description": "Burst pipe flooded the kitchen floor.",
    "contact_phone": "555-123-4567",
    "injuries_or_third_party": False,
    "policyholder_id": "PH-001",
}

print("\n3) Small claim, $2,400 -> filed as a draft")
pprint(create_draft_claim.invoke({**claim, "estimated_loss_usd": 2400}))

print("\n4) Large claim, $7,800 -> over $5,000, sent to an adjuster")
pprint(create_draft_claim.invoke({**claim, "estimated_loss_usd": 7800}))
