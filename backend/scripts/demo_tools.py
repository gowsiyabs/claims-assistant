"""Call the agent's tools directly, with no LLM and no API key.

    python scripts/demo_tools.py

Uses Neon if DATABASE_URL is set in backend/.env (claims are really saved),
otherwise the in-memory sample data.
"""

from pprint import pprint

from claims_assistant.config import get_database_url
from claims_assistant.tools import create_draft_claim, lookup_policy

print("Data source:", "Neon Postgres" if get_database_url() else "in-memory sample data")

print("\n1) Dana looks up her own policy (PH-003 owns HOME-3001)")
pprint(lookup_policy.invoke({"policy_number": "HOME-3001", "policyholder_id": "PH-003"}))

print("\n2) Dana tries someone else's policy (PH-003 does not own HOME-2001)")
pprint(lookup_policy.invoke({"policy_number": "HOME-2001", "policyholder_id": "PH-003"}))

claim = {
    "policy_number": "HOME-3001",
    "loss_date": "2026-12-10",
    "location": "1408 Sierra Vista Ln, Pasadena, CA 91105",
    "description": "Earthquake cracked the chimney and broke two windows.",
    "contact_phone": "626-555-0142",
    "injuries_or_third_party": False,
    "policyholder_id": "PH-003",
}

print("\n3) Earthquake, $3,200: covered by Dana's earthquake endorsement -> draft")
pprint(create_draft_claim.invoke({**claim, "loss_type": "earthquake", "estimated_loss_usd": 3200}))

print("\n4) Flood, $3,200: never on a homeowners policy -> adjuster (coverage question)")
pprint(create_draft_claim.invoke({**claim, "loss_type": "flood", "estimated_loss_usd": 3200,
                                  "description": "River flooded the basement after heavy rain."}))

print("\n5) Earthquake, $7,800: over $5,000 -> adjuster (high value)")
pprint(create_draft_claim.invoke({**claim, "loss_type": "earthquake", "estimated_loss_usd": 7800}))
