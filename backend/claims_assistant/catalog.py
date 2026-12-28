"""The product catalog: policy forms and their editions, endorsements, guides.

Loaded from policy_docs/seed_forms_endorsements.json, so the codes the app
uses, the codes in the database and the codes in the documents are the same
CA- codes. These are product rules, not personal data, so they are committed.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path

from claims_assistant.config import get_policy_docs_dir

CATALOG_FILE = "seed_forms_endorsements.json"


@dataclass(frozen=True)
class Edition:
    edition: str  # e.g. "07-26"
    effective_date: date  # applies to policy periods that start on or after this day
    document: str  # file name in policy_docs/


@dataclass(frozen=True)
class Form:
    code: str
    name: str
    description: str
    covered_perils: tuple[str, ...]
    editions: tuple[Edition, ...]  # oldest first

    def edition_for(self, period_start: date) -> Edition:
        """The edition for a policy period starting on period_start (CA-CHG1 4.2, step 4):
        the newest edition in effect on that day. Periods before the first
        edition get the first edition."""
        in_effect = [e for e in self.editions if e.effective_date <= period_start]
        return in_effect[-1] if in_effect else self.editions[0]

    def get_edition(self, edition: str) -> Edition | None:
        return next((e for e in self.editions if e.edition == edition), None)


@dataclass(frozen=True)
class Endorsement:
    code: str
    name: str
    description: str
    adds_perils: tuple[str, ...]
    document: str
    edition: str
    state: str | None = None  # set for state amendatory endorsements: apply by where the home is
    excludes: tuple[str, ...] = ()  # endorsements a policy can't have together with this one


@dataclass(frozen=True)
class Guide:
    code: str
    name: str
    description: str
    document: str
    edition: str


@dataclass(frozen=True)
class Catalog:
    forms: dict[str, Form]
    endorsements: dict[str, Endorsement]
    guides: dict[str, Guide]
    code_mapping: dict[str, str]  # old code -> CA- code

    def state_endorsements(self, state: str | None) -> list[str]:
        """Endorsements that apply because the home is in this state (CA-CHG1 4.4)."""
        if not state:
            return []
        return sorted(code for code, e in self.endorsements.items() if e.state == state)

    def expand_old_codes(self, text: str) -> str:
        """Add the CA- code after any old code in the text: "HO 04 54" -> "HO 04 54 CA-EQ1".

        Old codes are what customers and older paperwork use; the documents
        only say CA-EQ1, so neither search would find them otherwise.
        """
        for old, new in self.code_mapping.items():
            pattern = r"(?<![\w-])" + r"[\s-]*".join(map(re.escape, re.split(r"[\s-]+", old))) + r"(?![\w-])"
            text = re.sub(pattern, lambda m: f"{m.group(0)} {new}", text, flags=re.IGNORECASE)
        return text


def load_catalog(path: Path) -> Catalog:
    raw = json.loads(path.read_text(encoding="utf-8"))
    forms = {
        f["form_code"]: Form(
            code=f["form_code"],
            name=f["name"],
            description=f["description"],
            covered_perils=tuple(f["covered_perils"]),
            editions=tuple(
                sorted(
                    (Edition(e["edition"], date.fromisoformat(e["effective_date"]), e["document"]) for e in f["editions"]),
                    key=lambda e: e.effective_date,
                )
            ),
        )
        for f in raw["policy_forms"]
    }
    endorsements = {
        e["code"]: Endorsement(
            code=e["code"],
            name=e["name"],
            description=e["description"],
            adds_perils=tuple(e.get("adds_perils", [])),
            document=e["document"],
            edition=e["edition"],
            state=e.get("state"),
            excludes=tuple(e.get("excludes", [])),
        )
        for e in raw["endorsements"]
    }
    guides = {
        g["code"]: Guide(g["code"], g["name"], g["description"], g["document"], g["edition"])
        for g in raw.get("guides", [])
    }
    return Catalog(forms, endorsements, guides, dict(raw.get("code_mapping", {})))


@lru_cache(maxsize=1)
def get_catalog() -> Catalog:
    return load_catalog(get_policy_docs_dir() / CATALOG_FILE)
