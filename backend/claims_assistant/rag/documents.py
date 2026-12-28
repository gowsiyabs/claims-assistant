"""The documents to index, read from policy_docs/.

Only files the catalog lists are indexed: every edition of every form, every
endorsement, and the guides. Anything else in the folder (the CHANGELOG, the
script that built edition 07-26) is skipped, so a stray file can't end up in a
customer's answers.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from claims_assistant.catalog import Catalog

INDEXED_TYPES = ("policy_form", "endorsement", "guide", "declarations")


@dataclass(frozen=True)
class Document:
    code: str  # CA-HO5, CA-WB1, CA-CHG1, DEC-HOME-3001
    edition: str  # 07-26; for declarations, the policy period start
    doc_type: str  # one of INDEXED_TYPES
    name: str
    body: str  # markdown without the header
    source: str  # file name, or "policy data" for declarations

    @property
    def key(self) -> str:
        """What the per-policy filter matches on: "CA-HO5@07-26"."""
        return doc_key(self.code, self.edition)


def doc_key(code: str, edition: str) -> str:
    return f"{code}@{edition}"


def parse_header(text: str) -> tuple[dict[str, object], str]:
    """Split the "---" header block off a document.

    The headers are simple ("key: value" and "key: [a, b]"), so this reads
    them without a YAML library.
    """
    lines = text.lstrip("\ufeff").splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        raise ValueError("header starts with --- but never ends") from None
    header: dict[str, object] = {}
    for line in lines[1:end]:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, _, value = line.partition(":")
        value = value.strip()
        if value.startswith("[") and value.endswith("]"):
            header[key.strip()] = [v.strip() for v in value[1:-1].split(",") if v.strip()]
        else:
            header[key.strip()] = value
    return header, "\n".join(lines[end + 1 :]).strip() + "\n"


def read_document(path: Path, code: str, edition: str, doc_type: str) -> Document:
    """Read one file and check its header says what the catalog expects."""
    header, body = parse_header(path.read_text(encoding="utf-8"))
    problems = []
    if header.get("form_code") != code:
        problems.append(f"form_code is {header.get('form_code')!r}, the catalog says {code!r}")
    if header.get("edition") != edition:
        problems.append(f"edition is {header.get('edition')!r}, the catalog says {edition!r}")
    if header.get("doc_type") != doc_type:
        problems.append(f"doc_type is {header.get('doc_type')!r}, expected {doc_type!r}")
    if problems:
        raise ValueError(f"{path.name}: " + "; ".join(problems))
    return Document(code, edition, doc_type, str(header.get("name", code)), body, path.name)


def load_documents(folder: Path, catalog: Catalog) -> list[Document]:
    docs: list[Document] = []
    for form in catalog.forms.values():
        for e in form.editions:
            docs.append(read_document(folder / e.document, form.code, e.edition, "policy_form"))
    for e in catalog.endorsements.values():
        docs.append(read_document(folder / e.document, e.code, e.edition, "endorsement"))
    for g in catalog.guides.values():
        docs.append(read_document(folder / g.document, g.code, g.edition, "guide"))
    return docs


def unlisted_files(folder: Path, catalog: Catalog) -> list[str]:
    """Markdown files in the folder that the catalog doesn't list (not indexed)."""
    listed = {e.document for f in catalog.forms.values() for e in f.editions}
    listed |= {e.document for e in catalog.endorsements.values()}
    listed |= {g.document for g in catalog.guides.values()}
    return sorted(p.name for p in folder.glob("*.md") if p.name not in listed)
