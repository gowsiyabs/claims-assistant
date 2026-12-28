"""A declarations page for each policy, written from the policy's own data.

The forms say "the deductible shown on the Declarations"; this page is where
that number lives. It is the one document that belongs to a single customer,
which is why the per-policy filter matters: Dana's search must never return
Priya's declarations. It holds personal data (name, address), so it is built
from the database (or sample_data.json in memory) and stored only in the
index, never written to a file.
"""

from __future__ import annotations

from claims_assistant.catalog import Catalog
from claims_assistant.rag.documents import Document
from claims_assistant.store import Policy

# Limits the endorsements set, as written in their documents.
WATER_BACKUP_LIMITS = {"CA-WB1": "$10,000 (standard limit)", "CA-WB2": "$25,000"}


def declarations_code(policy_number: str) -> str:
    return f"DEC-{policy_number}"


def _money(value: float) -> str:
    return f"${value:,.0f}"


def build_declarations(policy: Policy, catalog: Catalog) -> Document:
    form = catalog.forms[policy.form_code]
    codes = policy.endorsement_codes
    lines = [
        "## 1. Policy",
        f"Policy number: {policy.policy_number}",
        f"Named insured: {policy.holder_name}",
        f"Residence premises: {policy.property_address}",
        f"Policy period: {policy.effective_date.isoformat()} to {policy.expiry_date.isoformat()}",
        f"Status: {policy.status}",
        "",
        "## 2. Policy form",
        f"{policy.form_code} {form.name}, edition {policy.form_edition}. "
        f"Every coverage question on this policy period uses edition {policy.form_edition} of the form.",
        "",
        "## 3. Limits and deductibles",
    ]
    if policy.coverage_a_usd is not None:
        lines.append(f"- Coverage A (dwelling): {_money(policy.coverage_a_usd)}")
    lines.append(f"- Policy deductible: {_money(policy.deductible_usd)} per occurrence")
    if "CA-EQ1" in codes:
        eq = "10% of the Coverage A limit"
        if policy.coverage_a_usd is not None:
            eq += f" ({_money(policy.coverage_a_usd * 0.10)})"
        lines.append(f"- Earthquake deductible (CA-EQ1): {eq}, once per earthquake")
    for code, limit in WATER_BACKUP_LIMITS.items():
        if code in codes:
            lines.append(f"- Water back-up limit ({code}): {limit} per occurrence")
    if "CA-MV1" in codes:
        lines.append("- Masonry veneer (CA-MV1): 10% of the Coverage A limit per earthquake")
    lines += ["", "## 4. Endorsements"]
    if codes:
        for code in codes:
            e = catalog.endorsements[code]
            why = f" Applies because the residence premises is in {e.state}." if e.state else ""
            lines.append(f"- {code} {e.name}, edition {e.edition}.{why}")
    else:
        lines.append("No endorsements. Only the policy form applies.")
    return Document(
        code=declarations_code(policy.policy_number),
        edition=policy.effective_date.isoformat(),
        doc_type="declarations",
        name=f"Declarations for policy {policy.policy_number}",
        body="\n".join(lines) + "\n",
        source="policy data",
    )
