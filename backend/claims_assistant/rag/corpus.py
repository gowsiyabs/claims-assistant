"""Everything that gets indexed: the catalog's documents plus one declarations
page per policy, cut into chunks."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from claims_assistant.catalog import Catalog
from claims_assistant.config import get_policy_docs_dir
from claims_assistant.rag.chunking import Chunk, chunk_document, estimate_tokens
from claims_assistant.rag.declarations import build_declarations
from claims_assistant.rag.documents import Document, load_documents
from claims_assistant.store import Policy


def corpus_documents(catalog: Catalog, policies: Iterable[Policy]) -> list[Document]:
    docs = load_documents(get_policy_docs_dir(), catalog)
    return docs + [build_declarations(p, catalog) for p in policies]


def corpus_chunks(
    catalog: Catalog,
    policies: Iterable[Policy],
    count_tokens: Callable[[str], int] = estimate_tokens,
) -> list[Chunk]:
    return [c for doc in corpus_documents(catalog, policies) for c in chunk_document(doc, count_tokens)]
