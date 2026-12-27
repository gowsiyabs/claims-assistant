"""Policy and claims data: sample data, an in-memory store, and the switch to Postgres.

The tools only call the methods on `ClaimsRepo`. Two implementations exist:

- `MemoryStore` (this file): used by tests and when DATABASE_URL is not set.
- `PostgresRepo` (db.py): used when DATABASE_URL is set (Neon).

Policy forms and endorsements (product rules) are defined below. The people
and policies are personal data, so they are not in the code: they come from
sample_data.json (git ignores it; copy sample_data.example.json to start).
`db_init` loads that file into Postgres, and without DATABASE_URL the
in-memory store is built from it. Tests use tests/sample_data.json.

Homeowners only: no auto, condo or renters policies.
"""

from __future__ import annotations

import itertools
import json
import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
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

# --- People and policies (from sample_data.json) ---------------------------

# backend/sample_data.json. Override with SAMPLE_DATA_PATH (the tests do).
DEFAULT_SAMPLE_DATA = Path(__file__).resolve().parent.parent / "sample_data.json"
POLICY_STATUSES = ("active", "lapsed", "cancelled")


def sample_data_path() -> Path:
    get_database_url()  # loads .env, so SAMPLE_DATA_PATH can be set there
    raw = os.getenv("SAMPLE_DATA_PATH", "").strip()
    return Path(raw) if raw else DEFAULT_SAMPLE_DATA


def load_sample_data(path: Path | None = None) -> dict[str, list[dict[str, Any]]]:
    """{"policyholders": [...], "policies": [...]} with dates parsed.

    A missing file gives empty lists: the app still starts, just with no
    policies. A file with mistakes raises ValueError saying what is wrong.
    """
    path = path or sample_data_path()
    if not path.exists():
        return {"policyholders": [], "policies": []}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        holders = [
            {
                "policyholder_id": h["policyholder_id"],
                "first_name": h["first_name"],
                "last_name": h["last_name"],
                "date_of_birth": date.fromisoformat(h["date_of_birth"]),
            }
            for h in raw["policyholders"]
        ]
        policies = [
            {
                **p,
                "policy_number": p["policy_number"].strip().upper(),
                "effective_date": date.fromisoformat(p["effective_date"]),
                "expiry_date": date.fromisoformat(p["expiry_date"]),
                "deductible_usd": float(p["deductible_usd"]),
                "endorsements": list(p.get("endorsements", [])),
            }
            for p in raw["policies"]
        ]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"{path}: {type(exc).__name__}: {exc}") from None

    holder_ids = {h["policyholder_id"] for h in holders}
    for p in policies:
        where = f"{path}: policy {p['policy_number']}"
        if p["policyholder_id"] not in holder_ids:
            raise ValueError(f"{where} names policyholder {p['policyholder_id']}, who isn't in policyholders")
        if p["form_code"] not in POLICY_FORMS:
            raise ValueError(f"{where} has form_code {p['form_code']!r}; use one of {sorted(POLICY_FORMS)}")
        if p["status"] not in POLICY_STATUSES:
            raise ValueError(f"{where} has status {p['status']!r}; use one of {list(POLICY_STATUSES)}")
        unknown = [e for e in p["endorsements"] if e not in ENDORSEMENTS]
        if unknown:
            raise ValueError(f"{where} has unknown endorsements {unknown}; use any of {sorted(ENDORSEMENTS)}")
        if zip_from_address(p["property_address"]) is None:
            raise ValueError(f"{where}: property_address must end with a 5-digit ZIP code")
    return {"policyholders": holders, "policies": policies}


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


_ZIP_RE = re.compile(r"(\d{5})(?:-\d{4})?\s*$")


def zip_from_address(address: str) -> str | None:
    """The 5-digit ZIP at the end of a US address, e.g. "... IL 62701" -> "62701"."""
    match = _ZIP_RE.search(address)
    return match.group(1) if match else None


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

    # Policyholders and login accounts (used by auth.py)
    def get_policyholder(self, policyholder_id: str) -> dict[str, Any] | None: ...
    def list_policies(self, policyholder_id: str) -> list[Policy]: ...
    def create_user(self, user: dict[str, Any]) -> dict[str, Any]: ...
    def get_user(self, user_id: int) -> dict[str, Any] | None: ...
    def get_user_by_username(self, username: str) -> dict[str, Any] | None: ...
    def update_user(self, user_id: int, fields: dict[str, Any]) -> None: ...


class UserExistsError(Exception):
    """create_user refused: the username is taken ("username") or the
    policyholder already has an account ("policyholder")."""

    def __init__(self, field: str) -> None:
        super().__init__(field)
        self.field = field


# Columns a new users row starts with, besides what create_user is given.
USER_DEFAULTS: dict[str, Any] = {
    "role": "user",
    "token_version": 0,
    "failed_logins": 0,
    "login_locked_until": None,
    "failed_resets": 0,
    "reset_locked_until": None,
}

# Columns update_user may change.
UPDATABLE_USER_FIELDS = frozenset(
    {"password_hash", "token_version", "failed_logins", "login_locked_until", "failed_resets", "reset_locked_until"}
)


@dataclass
class MemoryStore:
    policies: dict[str, Policy] = field(default_factory=dict)
    policyholders: dict[str, dict[str, Any]] = field(default_factory=dict)
    users: dict[int, dict[str, Any]] = field(default_factory=dict)
    _user_seq: itertools.count = field(default_factory=lambda: itertools.count(1))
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

    def get_policyholder(self, policyholder_id: str) -> dict[str, Any] | None:
        return self.policyholders.get(policyholder_id)

    def list_policies(self, policyholder_id: str) -> list[Policy]:
        return sorted(
            (p for p in self.policies.values() if p.policyholder_id == policyholder_id),
            key=lambda p: p.policy_number,
        )

    def create_user(self, user: dict[str, Any]) -> dict[str, Any]:
        for existing in self.users.values():
            if existing["username"].lower() == user["username"].lower():
                raise UserExistsError("username")
            if user.get("policyholder_id") and existing["policyholder_id"] == user["policyholder_id"]:
                raise UserExistsError("policyholder")
        user_id = next(self._user_seq)
        record = {**USER_DEFAULTS, **user, "user_id": user_id, "created_at": _now()}
        self.users[user_id] = record
        return dict(record)

    def get_user(self, user_id: int) -> dict[str, Any] | None:
        user = self.users.get(user_id)
        return dict(user) if user else None

    def get_user_by_username(self, username: str) -> dict[str, Any] | None:
        for user in self.users.values():
            if user["username"].lower() == username.lower():
                return dict(user)
        return None

    def update_user(self, user_id: int, fields: dict[str, Any]) -> None:
        unknown = set(fields) - UPDATABLE_USER_FIELDS
        if unknown:
            raise ValueError(f"Cannot update {sorted(unknown)}")
        self.users[user_id].update(fields)


# Old name, kept so existing imports keep working.
Store = MemoryStore


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def seed_store() -> MemoryStore:
    data = load_sample_data()
    store = MemoryStore()
    for record in data["policies"]:
        store.policies[record["policy_number"]] = policy_from_sample(record)
    for record in data["policyholders"]:
        store.policyholders[record["policyholder_id"]] = dict(record)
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
