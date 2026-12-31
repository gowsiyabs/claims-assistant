"""Check retrieval against policy_docs/rag_test_questions.json, without the LLM.

    python -m claims_assistant.rag eval [--mode hybrid|vector|keyword|all]

Each question says which policy it is asked on ("applies_when") and which
sections should come back ("expected_sections"). For each question this
builds that policy's document list, runs the search, and checks what comes
back: the top 5 from the policy's own documents plus the top 2 from the guide.

- hit: every expected section came back.
- partial: some are.
- miss: none are.

Testing retrieval on its own matters: when the assistant answers wrong, this
tells you whether the right wording never reached it (fix retrieval) or
reached it and was misread (fix the prompt).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from claims_assistant.catalog import Catalog
from claims_assistant.rag.documents import doc_key
from claims_assistant.rag.index import Hit, SearchMode, search

QUESTIONS_FILE = "rag_test_questions.json"
CODE = re.compile(r"CA-[A-Z]+\d+")


@dataclass
class Case:
    question: str
    applies_when: str
    expected_sections: str
    form_code: str
    edition: str
    endorsements: list[str]
    expected: list[tuple[str, str]]  # (document code, or "form"; section)
    doc_keys: list[str] = field(default_factory=list)


def policy_for(applies_when: str, catalog: Catalog) -> tuple[str, str, list[str]]:
    """Read "has CA-WB1, no CA-WB2" / "CA-HO5 edition 07-26" / "state IL (CA-IL1)" / "any".

    "any" means a policy with every endorsement, so look-alike codes
    (CA-WB1 and CA-WB2) are both in the search and the code has to decide.
    """
    text = applies_when.strip()
    forms = [c for c in CODE.findall(text) if c in catalog.forms]
    form = forms[0] if forms else "CA-HO5"
    match = re.search(r"edition (\d\d-\d\d)", text)
    edition = match.group(1) if match else catalog.forms[form].editions[-1].edition
    if text.lower() == "any":
        return form, edition, list(catalog.endorsements)
    endorsements = []
    for found in CODE.finditer(text):
        code = found.group(0)
        if code in catalog.endorsements and not text[: found.start()].rstrip().lower().endswith("no"):
            endorsements.append(code)
    return form, edition, endorsements


def expected_for(expected_sections: str, catalog: Catalog) -> list[tuple[str, str]]:
    """"CA-WB1 2, 3" / "Form 5.3 (30 days)" / "5.2" / "Form 6; CA-MV1 1" -> [(doc, section)]."""
    result = []
    for part in expected_sections.split(";"):
        part = re.sub(r"\([^)]*\)", "", part).strip()
        if not part:
            continue
        first = part.split()[0]
        codes = [c for c in CODE.findall(first) if c not in catalog.forms]
        doc = codes[0] if codes and "/" not in first else "form"
        rest = part[len(first):] if (codes or first.lower() == "form" or "/" in first) else part
        result += [(doc, s) for s in re.findall(r"\d+(?:\.\d+)?", rest)]
    return result


def load_cases(path: Path, catalog: Catalog) -> list[Case]:
    cases = []
    for q in json.loads(path.read_text(encoding="utf-8")):
        form, edition, endorsements = policy_for(q["applies_when"], catalog)
        keys = [doc_key(form, edition)]
        keys += [doc_key(c, catalog.endorsements[c].edition) for c in endorsements]
        keys += [doc_key(g.code, g.edition) for g in catalog.guides.values()]
        cases.append(Case(q["question"], q["applies_when"], q["expected_sections"], form, edition,
                          endorsements, expected_for(q["expected_sections"], catalog), keys))
    return cases


def matches(hit: Hit, doc: str, section: str) -> bool:
    c = hit.chunk
    right_doc = c.doc_type == "policy_form" if doc == "form" else c.doc_code == doc
    return right_doc and (c.section == section or c.section.startswith(section + "."))


def grade(case: Case, hits: list[Hit]) -> str:
    found = [any(matches(h, d, s) for h in hits) for d, s in case.expected]
    if found and all(found):
        return "hit"
    return "partial" if any(found) else "miss"


def run(cases: list[Case], mode: SearchMode, catalog: Catalog, guide_k: int = 2) -> list[tuple[Case, str, list[Hit]]]:
    results = []
    for case in cases:
        hits = search(case.question, case.doc_keys, mode=mode, catalog=catalog, guide_k=guide_k)
        results.append((case, grade(case, hits), hits))
    return results


def summary(results) -> str:
    counts = {g: sum(1 for _, grade_, _ in results if grade_ == g) for g in ("hit", "partial", "miss")}
    return f"{counts['hit']}/{len(results)} hit, {counts['partial']} partial, {counts['miss']} miss"
