"""The documents to index: the PDFs in policy_docs/.

Only files the catalog lists are indexed: every edition of every form, every
endorsement, and the guides. Anything else in the folder (such as the
CHANGELOG) is skipped, so a stray file can't end up in a
customer's answers.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from claims_assistant.catalog import Catalog
from claims_assistant.rag.pdf import read_pdf

MANIFEST_FILE = "manifest.json"
INDEXED_TYPES = ("policy_form", "endorsement", "guide", "declarations")


@dataclass(frozen=True)
class Document:
    code: str  # CA-HO5, CA-WB1, CA-CHG1, DEC-HOME-3001
    edition: str  # 07-26; for declarations, the policy period start
    doc_type: str  # one of INDEXED_TYPES
    name: str
    body: str  # headings, lists and tables as markdown (pdf.py)
    source: str  # file name, or "policy data" for declarations

    @property
    def key(self) -> str:
        """What the per-policy filter matches on: "CA-HO5@07-26"."""
        return doc_key(self.code, self.edition)


def doc_key(code: str, edition: str) -> str:
    return f"{code}@{edition}"


def load_manifest(folder: Path) -> dict[str, dict]:
    """manifest.json describes each PDF (code, edition, type, full name), by file name."""
    raw = json.loads((folder / MANIFEST_FILE).read_text(encoding="utf-8"))
    return {d["document"]: d for d in raw["documents"]}


def read_document(path: Path, code: str, edition: str, doc_type: str, manifest: dict[str, dict]) -> Document:
    """Read one PDF and check that it is the document the catalog expects.

    The code and edition printed on its pages must match too: a file saved
    under the wrong name would otherwise give customers another form's wording.
    """
    entry = manifest.get(path.name)
    if entry is None:
        raise ValueError(f"{path.name}: not listed in {MANIFEST_FILE}")
    pdf = read_pdf(path)
    expected = {"form_code": code, "edition": edition, "doc_type": doc_type}
    problems = [
        f"{key} is {entry.get(key)!r} in {MANIFEST_FILE}, the catalog says {value!r}"
        for key, value in expected.items()
        if entry.get(key) != value
    ]
    if (pdf.code, pdf.edition) != (code, edition):
        problems.append(f"the pages say {pdf.code} ({pdf.edition}), the catalog says {code} ({edition})")
    if problems:
        raise ValueError(f"{path.name}: " + "; ".join(problems))
    return Document(code, edition, doc_type, str(entry.get("name", code)), pdf.body, path.name)


def load_documents(folder: Path, catalog: Catalog) -> list[Document]:
    docs: list[Document] = []
    manifest = load_manifest(folder)
    for form in catalog.forms.values():
        for e in form.editions:
            docs.append(read_document(folder / e.document, form.code, e.edition, "policy_form", manifest))
    for e in catalog.endorsements.values():
        docs.append(read_document(folder / e.document, e.code, e.edition, "endorsement", manifest))
    for g in catalog.guides.values():
        docs.append(read_document(folder / g.document, g.code, g.edition, "guide", manifest))
    return docs


def unlisted_files(folder: Path, catalog: Catalog) -> list[str]:
    """PDFs in the folder that the catalog doesn't list (not indexed)."""
    listed = {e.document for f in catalog.forms.values() for e in f.editions}
    listed |= {e.document for e in catalog.endorsements.values()}
    listed |= {g.document for g in catalog.guides.values()}
    return sorted(p.name for p in folder.glob("*.pdf") if p.name not in listed)
