"""Search the policy documents for one policy.

1. Filter first. policy_document_keys() lists the documents this policy is
   allowed to see: its form in its own edition, its endorsements, any state
   amendatory endorsement for where the home is, the claims guide, and its
   own declarations page. Both searches below run only inside that list, in
   the database, from the policy record. The model never chooses the
   documents, so it can't widen them, and Dana can't get Priya's endorsement.
2. Search two ways.
   - Vector search finds wording that means the same thing as the question
     ("my sink dripped for weeks" -> "continuous or repeated leakage").
   - Keyword search (Postgres full-text) finds exact words. Vectors are poor
     at codes: CA-WB1 and CA-WB2 embed almost the same, because the texts
     around them are nearly identical. A keyword match on "ca-wb2" is exact.
3. Merge with reciprocal rank fusion: score = sum of 1 / (60 + rank) over the
   two lists. It uses only the rank in each list, so the two kinds of score
   (cosine distance, text rank) never have to be put on one scale, and a
   chunk near the top of both lists wins.
4. Rank the contract and the guide apart: 5 chunks from the policy's own
   documents, then 2 from the claims guide (see search()).

Two stores implement the same two searches: PostgresIndex (pgvector, used
when DATABASE_URL is set) and MemoryIndex (tests and offline runs).
"""

from __future__ import annotations

import logging
import math
import re
import threading
from collections import Counter
from collections.abc import Hashable, Iterable
from dataclasses import dataclass
from typing import Literal, Protocol

from claims_assistant.catalog import Catalog, get_catalog
from claims_assistant.config import get_database_url
from claims_assistant.rag.chunking import Chunk
from claims_assistant.rag.declarations import declarations_code
from claims_assistant.rag.documents import doc_key
from claims_assistant.rag.embeddings import Embedder, get_embedder
from claims_assistant.store import Policy

log = logging.getLogger(__name__)

RRF_K = 60  # the usual constant; larger flattens the difference between ranks
CANDIDATES = 20  # how many each search returns before merging
TOP_K = 5  # chunks from the policy's own documents (form, endorsements, declarations)
GUIDE_K = 2  # chunks from the claims guide, ranked on their own

SearchMode = Literal["hybrid", "vector", "keyword"]


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    score: float
    vector_rank: int | None  # 1-based place in the vector list, None if not in it
    keyword_rank: int | None


def policy_document_keys(policy: Policy, catalog: Catalog) -> list[str]:
    """The documents one policy may search, as doc keys ("CA-HO5@07-26")."""
    keys = [doc_key(policy.form_code, policy.form_edition)]
    codes = list(policy.endorsement_codes)
    codes += [c for c in catalog.state_endorsements(policy.state) if c not in codes]
    keys += [doc_key(c, catalog.endorsements[c].edition) for c in codes]
    keys += [doc_key(g.code, g.edition) for g in catalog.guides.values()]
    keys.append(doc_key(declarations_code(policy.policy_number), policy.effective_date.isoformat()))
    return keys


def rrf_merge(rankings: Iterable[list[Hashable]], k: int = RRF_K) -> dict[Hashable, float]:
    scores: dict[Hashable, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return scores


class ChunkIndex(Protocol):
    def vector_search(self, vector: list[float], doc_keys: list[str], limit: int) -> list[Chunk]: ...
    def keyword_search(self, text: str, doc_keys: list[str], limit: int) -> list[Chunk]: ...


def split_keys(doc_keys: list[str], catalog: Catalog) -> tuple[list[str], list[str]]:
    """(the policy's own documents, the guides)."""
    guides = {g.code for g in catalog.guides.values()}
    own = [k for k in doc_keys if k.split("@")[0] not in guides]
    return own, [k for k in doc_keys if k.split("@")[0] in guides]


def _ranked(
    text: str,
    vector: list[float] | None,
    doc_keys: list[str],
    k: int,
    mode: SearchMode,
    index: ChunkIndex,
) -> list[Hit]:
    """Both searches inside doc_keys, merged, best part of each section only."""
    if not doc_keys or k <= 0:
        return []
    vector_list = index.vector_search(vector, doc_keys, CANDIDATES) if vector is not None else []
    keyword_list = index.keyword_search(text, doc_keys, CANDIDATES) if mode in ("hybrid", "keyword") else []

    by_key = {c.key: c for c in vector_list + keyword_list}
    v_rank = {c.key: i for i, c in enumerate(vector_list, start=1)}
    k_rank = {c.key: i for i, c in enumerate(keyword_list, start=1)}
    scores = rrf_merge([[c.key for c in vector_list], [c.key for c in keyword_list]])
    hits, seen = [], set()
    for key in sorted(scores, key=lambda key: (-scores[key], key)):
        chunk = by_key[key]
        # A long section is split into parts; one part per section leaves
        # room for other sections instead of three slices of the same one.
        if (chunk.doc_key, chunk.section) in seen:
            continue
        seen.add((chunk.doc_key, chunk.section))
        hits.append(Hit(chunk, scores[key], v_rank.get(key), k_rank.get(key)))
        if len(hits) == k:
            break
    return hits


def search(
    question: str,
    doc_keys: list[str],
    k: int = TOP_K,
    mode: SearchMode = "hybrid",
    index: ChunkIndex | None = None,
    embedder: Embedder | None = None,
    catalog: Catalog | None = None,
    guide_k: int = GUIDE_K,
) -> list[Hit]:
    """Top k from the policy's own documents, then top guide_k from the guides.

    The two are ranked separately. The claims guide is 10,000 words that
    touch every topic; ranked together with the contract, it fills the top 5
    and pushes out the 300-word endorsement that actually answers the
    question. The contract decides; the guide only explains how it is applied.
    """
    catalog = catalog or get_catalog()
    index = index or get_index()
    # "HO 04 54" -> "HO 04 54 CA-EQ1": the documents only use CA- codes.
    text = catalog.expand_old_codes(question)
    vector = (embedder or get_embedder()).embed_query(text) if mode in ("hybrid", "vector") else None
    own, guides = split_keys(doc_keys, catalog)
    return _ranked(text, vector, own, k, mode, index) + _ranked(text, vector, guides, guide_k, mode, index)


def search_policy(policy: Policy, question: str, k: int = TOP_K) -> list[Hit]:
    catalog = get_catalog()
    return search(question, policy_document_keys(policy, catalog), k=k, catalog=catalog)


# --- Postgres + pgvector ---------------------------------------------------

_VECTOR_SQL = """
with nearest as materialized (
    select chunk_id, embedding <=> %(vector)s::vector as distance
    from policy_chunks
    where doc_key = any(%(keys)s)
    order by distance
    limit %(limit)s
)
select c.*, n.distance
from nearest n join policy_chunks c using (chunk_id)
order by n.distance, c.chunk_id
"""

# OR the question's words together: an AND of every word in a sentence
# matches almost nothing. 'ca' is dropped because it is half of every code
# (to_tsvector splits CA-WB1 into 'ca-wb1', 'ca' and 'wb1').
_KEYWORD_SQL = """
with q as (
    select (select string_agg(quote_literal(lexeme), ' | ')
            from unnest(to_tsvector('english', %(text)s))
            where lexeme <> 'ca')::tsquery as query
)
select c.*, ts_rank(c.search_tsv, q.query, 1) as rank
from policy_chunks c, q
where q.query is not null
  and c.doc_key = any(%(keys)s)
  and c.search_tsv @@ q.query
order by rank desc, c.chunk_id
limit %(limit)s
"""


def vector_literal(vector: list[float]) -> str:
    return "[" + ",".join(f"{x:.7f}" for x in vector) + "]"


def chunk_from_row(row: dict) -> Chunk:
    return Chunk(
        doc_code=row["doc_code"],
        edition=row["edition"],
        doc_type=row["doc_type"],
        doc_name=row["doc_name"],
        section=row["section"],
        heading=row["heading"],
        part=row["part"],
        parts=row["parts"],
        breadcrumb=row["breadcrumb"],
        body=row["body"],
        token_count=row["token_count"],
    )


class PostgresIndex:
    def __init__(self, pool) -> None:
        self.pool = pool

    def vector_search(self, vector: list[float], doc_keys: list[str], limit: int) -> list[Chunk]:
        with self.pool.connection() as conn, conn.transaction():
            # Only matters once an HNSW index exists (sql/rag_hnsw.sql): keep
            # scanning until `limit` rows pass the filter, instead of filtering
            # the first 40 candidates. With no index, Postgres does an exact
            # scan and ignores these settings.
            conn.execute("set local hnsw.iterative_scan = relaxed_order")
            rows = conn.execute(
                _VECTOR_SQL, {"vector": vector_literal(vector), "keys": doc_keys, "limit": limit}
            ).fetchall()
        return [chunk_from_row(r) for r in rows]

    def keyword_search(self, text: str, doc_keys: list[str], limit: int) -> list[Chunk]:
        with self.pool.connection() as conn:
            rows = conn.execute(_KEYWORD_SQL, {"text": text, "keys": doc_keys, "limit": limit}).fetchall()
        return [chunk_from_row(r) for r in rows]


# --- In memory ---------------------------------------------------------------

_WORD = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_STOPWORDS = frozenset(
    "a an and are as at be been but by can do does for from had has have how i if in into is it its "
    "me my no not of on or our so than that the their them then there these they this to under up "
    "was we were what when where which who will with would you your".split()
)


def keyword_terms(text: str) -> list[str]:
    """Roughly what Postgres does: lower case, codes kept whole and split,
    stop words dropped, simple plural and tense endings removed."""
    terms = []
    for word in _WORD.findall(text.lower()):
        parts = word.split("-")
        for term in [word, *parts] if len(parts) > 1 else [word]:
            if term in _STOPWORDS or term == "ca":
                continue
            for suffix in ("ing", "ed", "es", "s"):
                if term.endswith(suffix) and len(term) > len(suffix) + 2 and not term[-len(suffix) - 1].isdigit():
                    term = term[: -len(suffix)]
                    break
            terms.append(term)
    return terms


class MemoryIndex:
    """Exact cosine search and BM25 keyword search over chunks held in memory."""

    BREADCRUMB_WEIGHT = 3  # breadcrumb words count three times, like weight A in Postgres

    def __init__(self) -> None:
        self.chunks: list[Chunk] = []
        self.vectors: list[list[float]] = []
        self._terms: list[Counter] = []
        self._lengths: list[int] = []
        self._df: Counter = Counter()

    def add(self, chunks: list[Chunk], vectors: list[list[float]]) -> None:
        for chunk, vector in zip(chunks, vectors, strict=True):
            terms = Counter(keyword_terms(chunk.body))
            for term in keyword_terms(chunk.breadcrumb):
                terms[term] += self.BREADCRUMB_WEIGHT
            self.chunks.append(chunk)
            self.vectors.append(vector)
            self._terms.append(terms)
            self._lengths.append(sum(terms.values()))
            self._df.update(terms.keys())

    def _allowed(self, doc_keys: list[str]) -> list[int]:
        allowed = set(doc_keys)
        return [i for i, c in enumerate(self.chunks) if c.doc_key in allowed]

    def vector_search(self, vector: list[float], doc_keys: list[str], limit: int) -> list[Chunk]:
        scored = []
        for i in self._allowed(doc_keys):
            similarity = sum(a * b for a, b in zip(vector, self.vectors[i]))
            scored.append((-similarity, i))
        return [self.chunks[i] for _, i in sorted(scored)[:limit]]

    def keyword_search(self, text: str, doc_keys: list[str], limit: int) -> list[Chunk]:
        query = set(keyword_terms(text))
        if not query or not self.chunks:
            return []
        n = len(self.chunks)
        avg = sum(self._lengths) / n
        scored = []
        for i in self._allowed(doc_keys):
            score = 0.0
            for term in query:
                tf = self._terms[i].get(term, 0)
                if tf:
                    idf = math.log(1 + (n - self._df[term] + 0.5) / (self._df[term] + 0.5))
                    score += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * self._lengths[i] / avg))
            if score > 0:
                scored.append((-score, i))
        return [self.chunks[i] for _, i in sorted(scored)[:limit]]


def build_memory_index(policies: Iterable[Policy], embedder: Embedder | None = None) -> MemoryIndex:
    from claims_assistant.rag.corpus import corpus_chunks

    embedder = embedder or get_embedder()
    chunks = corpus_chunks(get_catalog(), policies, embedder.count_tokens)
    index = MemoryIndex()
    index.add(chunks, embedder.embed_documents([c.text for c in chunks]))
    return index


# --- Which index the app uses ---------------------------------------------------

_index: ChunkIndex | None = None
_lock = threading.Lock()


def get_index() -> ChunkIndex:
    """Postgres when DATABASE_URL is set; otherwise an in-memory index built
    on first use from policy_docs/ and the in-memory policies."""
    global _index
    with _lock:
        if _index is None:
            if get_database_url():
                from claims_assistant.db import get_pool

                _index = PostgresIndex(get_pool())
            else:
                from claims_assistant.store import get_store

                log.info("Building the in-memory policy index (no DATABASE_URL)...")
                _index = build_memory_index(get_store().list_all_policies())
        return _index


def set_index(index: ChunkIndex | None) -> None:
    """Swap the index (tests use a MemoryIndex with a fake embedder)."""
    global _index
    _index = index
