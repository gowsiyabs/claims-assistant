"""Policy and claims data: sample data, an in-memory store, and the switch to Postgres.

The tools only call the methods on `ClaimsRepo`. Two implementations exist:

- `MemoryStore` (this file): used by tests and when DATABASE_URL is not set.
- `PostgresRepo` (db.py): used when DATABASE_URL is set (Neon).

The sample data below is the single source for both: `MemoryStore` is built
from it and `db_init` loads the same rows into Postgres.

Homeowners only: no auto, condo or renters policies.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Protocol

from claims_assistant.config import get_database_url

# --- Sample data ----------------------------------------------------------

STANDARD_PERILS = [
    "dwelling",
    "personal_property",
    "liability",
    "fire_smoke",
    "lightning",
    "wind_hail",
    "water_damage",
    "weight_of_snow_ice",
    "falling_object",
    "theft",
    "vandalism",
]

# Policy forms. Flood and earthquake are excluded from both (as on real
# homeowners policies): flood needs a separate policy, earthquake an endorsement.
POLICY_FORMS: dict[str, dict[str, Any]] = {
    "HO-3": {
        "name": "HO-3 Special Form",
        "description": "Open-perils cover for the house; named perils for belongings. The most common homeowners form.",
        "covered_perils": STANDARD_PERILS,
    },
    "HO-5": {
        "name": "HO-5 Comprehensive Form",
        "description": "Open-perils cover for both the house and belongings.",
        "covered_perils": STANDARD_PERILS,
    },
}

ENDORSEMENTS: dict[str, dict[str, Any]] = {
    "HO 04 54": {
        "name": "Earthquake",
        "description": "Adds cover for earthquake damage to the house and belongings.",
        "adds_perils": ["earthquake"],
    },
    "HO 04 61": {
        "name": "Scheduled Personal Property",
        "description": "Covers listed valuables (jewellery, art, instruments) for their scheduled value.",
        "adds_perils": [],
    },
    "HO 04 95": {
        "name": "Water Back-Up and Sump Discharge",
        "description": "Extends water cover to sewer or drain back-up and sump pump overflow.",
        "adds_perils": [],
    },
}

SAMPLE_POLICIES: list[dict[str, Any]] = [
    {   # Priya's main home: no endorsements, so earthquake is not covered.
        "policy_number": "HOME-2001", "policyholder_id": "PH-001", "holder_name": "Priya Raman",
        "property_address": "12 Elm St, Springfield, IL 62704", "form_code": "HO-3", "status": "active",
        "effective_date": date(2026, 3, 1), "expiry_date": date(2027, 2, 28), "deductible_usd": 1000.0,
        "endorsements": [],
    },
    {   # Priya's second home.
        "policy_number": "HOME-2002", "policyholder_id": "PH-001", "holder_name": "Priya Raman",
        "property_address": "48 Lakeview Rd, Lake Geneva, WI 53147", "form_code": "HO-3", "status": "active",
        "effective_date": date(2026, 1, 1), "expiry_date": date(2026, 12, 31), "deductible_usd": 2500.0,
        "endorsements": ["HO 04 95"],
    },
    {   # Sam's home: lapsed on 2026-05-31.
        "policy_number": "HOME-2003", "policyholder_id": "PH-002", "holder_name": "Sam Okafor",
        "property_address": "7 Birch Ave, Columbus, OH 43215", "form_code": "HO-3", "status": "lapsed",
        "effective_date": date(2025, 6, 1), "expiry_date": date(2026, 5, 31), "deductible_usd": 1000.0,
        "endorsements": [],
    },
    {   # Dana's home: HO-5 with earthquake cover and scheduled valuables.
        "policy_number": "HOME-3001", "policyholder_id": "PH-003", "holder_name": "Dana Whitfield",
        "property_address": "1408 Sierra Vista Ln, Pasadena, CA 91105", "form_code": "HO-5", "status": "active",
        "effective_date": date(2026, 7, 1), "expiry_date": date(2027, 6, 30), "deductible_usd": 1500.0,
        "endorsements": ["HO 04 54", "HO 04 61"],
    },
]


# --- Policy ---------------------------------------------------------------

@dataclass
class Policy:
    policy_number: str
    policyholder_id: str
    holder_name: str
    property_address: str
    form_code: str
    form_name: str
    status: str  # "active" | "lapsed" | "cancelled"
    effective_date: date
    expiry_date: date
    deductible_usd: float
    endorsements: list[dict[str, str]]  # [{"code", "name"}]
    coverages: list[str]  # form perils + perils added by endorsements

    def is_in_force_on(self, day: date) -> bool:
        return self.status == "active" and self.effective_date <= day <= self.expiry_date

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "policy_number": self.policy_number,
            "holder_name": self.holder_name,
            "property_address": self.property_address,
            "form": f"{self.form_code} ({self.form_name})",
            "status": self.status,
            "effective_date": self.effective_date.isoformat(),
            "expiry_date": self.expiry_date.isoformat(),
            "endorsements": [f"{e['code']} {e['name']}" for e in self.endorsements],
            "coverages": list(self.coverages),
            "deductible_usd": float(self.deductible_usd),
        }


def merge_perils(form_perils: list[str], endorsement_perils: list[list[str]]) -> list[str]:
    """Form perils first, then any extra perils endorsements add, without duplicates."""
    merged = list(form_perils)
    for perils in endorsement_perils:
        merged += [p for p in perils if p not in merged]
    return merged


def policy_from_sample(record: dict[str, Any]) -> Policy:
    form = POLICY_FORMS[record["form_code"]]
    endorsements = [ENDORSEMENTS[code] | {"code": code} for code in record["endorsements"]]
    return Policy(
        policy_number=record["policy_number"],
        policyholder_id=record["policyholder_id"],
        holder_name=record["holder_name"],
        property_address=record["property_address"],
        form_code=record["form_code"],
        form_name=form["name"],
        status=record["status"],
        effective_date=record["effective_date"],
        expiry_date=record["expiry_date"],
        deductible_usd=record["deductible_usd"],
        endorsements=[{"code": e["code"], "name": e["name"]} for e in endorsements],
        coverages=merge_perils(form["covered_perils"], [e["adds_perils"] for e in endorsements]),
    )


# --- Repository interface -------------------------------------------------

class ClaimsRepo(Protocol):
    def get_policy(self, policy_number: str) -> Policy | None: ...
    def save_claim(self, claim: dict[str, Any]) -> dict[str, Any]: ...
    def save_escalation(self, escalation: dict[str, Any]) -> dict[str, Any]: ...
    def get_claim(self, claim_id: str) -> dict[str, Any] | None: ...
    def mark_claim_pending(self, claim_id: str) -> None: ...
    def list_claims(self) -> list[dict[str, Any]]: ...
    def list_escalations(self) -> list[dict[str, Any]]: ...


@dataclass
class MemoryStore:
    policies: dict[str, Policy] = field(default_factory=dict)
    claims: dict[str, dict[str, Any]] = field(default_factory=dict)
    escalations: dict[str, dict[str, Any]] = field(default_factory=dict)
    _claim_seq: itertools.count = field(default_factory=lambda: itertools.count(1))
    _esc_seq: itertools.count = field(default_factory=lambda: itertools.count(1))

    def get_policy(self, policy_number: str) -> Policy | None:
        return self.policies.get(policy_number.strip().upper())

    def save_claim(self, claim: dict[str, Any]) -> dict[str, Any]:
        claim_id = f"CLM-{next(self._claim_seq):06d}"
        record = {**claim, "claim_id": claim_id, "created_at": _now()}
        self.claims[claim_id] = record
        return record

    def save_escalation(self, escalation: dict[str, Any]) -> dict[str, Any]:
        esc_id = f"ESC-{next(self._esc_seq):06d}"
        record = {**escalation, "escalation_id": esc_id, "created_at": _now()}
        self.escalations[esc_id] = record
        return record

    def get_claim(self, claim_id: str) -> dict[str, Any] | None:
        return self.claims.get(claim_id)

    def mark_claim_pending(self, claim_id: str) -> None:
        self.claims[claim_id]["status"] = "pending_adjuster_review"

    def list_claims(self) -> list[dict[str, Any]]:
        return list(self.claims.values())

    def list_escalations(self) -> list[dict[str, Any]]:
        return list(self.escalations.values())


# Old name, kept so existing imports keep working.
Store = MemoryStore


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def seed_store() -> MemoryStore:
    store = MemoryStore()
    for record in SAMPLE_POLICIES:
        store.policies[record["policy_number"]] = policy_from_sample(record)
    return store


# Process-wide in-memory store. Tests replace it via reset_store().
STORE: MemoryStore = seed_store()


def reset_store(store: MemoryStore | None = None) -> MemoryStore:
    global STORE
    STORE = store or seed_store()
    return STORE


def get_store() -> ClaimsRepo:
    """Postgres when DATABASE_URL is set, otherwise the in-memory store."""
    if get_database_url():
        from claims_assistant.db import get_repo

        return get_repo()
    return STORE
