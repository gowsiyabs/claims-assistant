"""In-memory stand-ins for the policy admin and claims systems.

These keep Build runnable without real back-ends. Swap them for API clients
later; the tools only depend on the methods below.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any


@dataclass
class Policy:
    policy_number: str
    policyholder_id: str
    holder_name: str
    product: str  # "home" (homeowners only; no auto, condo or renters)
    status: str  # "active" | "lapsed" | "cancelled"
    effective_date: date
    expiry_date: date
    coverages: list[str]
    deductible_usd: float

    def is_in_force_on(self, day: date) -> bool:
        return self.status == "active" and self.effective_date <= day <= self.expiry_date

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "policy_number": self.policy_number,
            "holder_name": self.holder_name,
            "product": self.product,
            "status": self.status,
            "effective_date": self.effective_date.isoformat(),
            "expiry_date": self.expiry_date.isoformat(),
            "coverages": list(self.coverages),
            "deductible_usd": self.deductible_usd,
        }


@dataclass
class Store:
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


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# Covered on every demo homeowners policy. No policy covers flood or earthquake.
BASE_PERILS = [
    "dwelling",
    "personal_property",
    "fire_smoke",
    "lightning",
    "falling_object",
    "vandalism",
]


def seed_store() -> Store:
    store = Store()
    for p in [
        # Priya's main home: active, covers water and storm damage but not theft.
        Policy("HOME-2001", "PH-001", "Priya Raman", "home", "active",
               date(2026, 3, 1), date(2027, 2, 28),
               [*BASE_PERILS, "water_damage", "wind_hail", "weight_of_snow_ice"], 1000.0),
        # Priya's second home: active, covers theft and liability but not water damage.
        Policy("HOME-2002", "PH-001", "Priya Raman", "home", "active",
               date(2026, 1, 1), date(2026, 12, 31),
               [*BASE_PERILS, "theft", "liability"], 2500.0),
        # Sam's home: lapsed on 2026-05-31.
        Policy("HOME-2003", "PH-002", "Sam Okafor", "home", "lapsed",
               date(2025, 6, 1), date(2026, 5, 31),
               [*BASE_PERILS, "water_damage", "liability"], 1000.0),
    ]:
        store.policies[p.policy_number] = p
    return store


# Process-wide store used by the tools. Tests replace it via reset_store().
STORE: Store = seed_store()


def reset_store(store: Store | None = None) -> Store:
    global STORE
    STORE = store or seed_store()
    return STORE


def get_store() -> Store:
    return STORE
