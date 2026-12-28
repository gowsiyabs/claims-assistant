"""Load the policy documents into Postgres: python -m claims_assistant.rag ingest

What happens:
1. Read every document the catalog lists, plus a declarations page for each
   policy in the database, and cut them into chunks (chunking.py).
2. Compare each chunk's content hash with what is stored:
   - same hash: skip it (no embedding, no write),
   - new or changed: embed it and write it,
   - stored but gone from the documents: delete it.
   Fixing a typo in one section re-embeds one chunk, not the whole guide.
   A new edition is a different document (CA-HO5@07-26 next to CA-HO5@01-26),
   so the old edition stays for the policies that still use it.
3. If the stored chunks were embedded by a different model, re-embed all of
   them. Mixing two models' vectors in one search gives wrong results with
   no error, so this is never done chunk by chunk.

Run it after editing policy_docs/, after db_init changes policies, and after
changing the embedding model.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from claims_assistant.catalog import get_catalog
from claims_assistant.rag.chunking import MAX_TOKENS, Chunk
from claims_assistant.rag.corpus import corpus_chunks
from claims_assistant.rag.embeddings import MODEL_MAX_TOKENS, Embedder
from claims_assistant.rag.index import vector_literal

SQL_DIR = Path(__file__).resolve().parent.parent / "sql"


@dataclass
class IngestResult:
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    deleted: int = 0
    rebuilt_from_model: str | None = None  # set when the whole corpus was re-embedded
    seconds_embedding: float = 0.0


def schema_sql(dim: int) -> str:
    return (SQL_DIR / "rag_schema.sql").read_text(encoding="utf-8").replace("{dim}", str(int(dim)))


def _stored_dim(conn) -> int | None:
    row = conn.execute(
        """
        select atttypmod as dim from pg_attribute
        where attrelid = to_regclass('policy_chunks') and attname = 'embedding'
        """
    ).fetchone()
    return row["dim"] if row else None


def ingest(pool, embedder: Embedder, policies, rebuild: bool = False) -> IngestResult:
    chunks = corpus_chunks(get_catalog(), policies, embedder.count_tokens)
    result = IngestResult()

    with pool.connection() as conn:
        stored_dim = _stored_dim(conn)
        models = []
        if stored_dim is not None:
            models = [r["embedding_model"] for r in conn.execute(
                "select distinct embedding_model from policy_chunks").fetchall()]
        other_models = [m for m in models if m != embedder.model_name]
        if other_models or (stored_dim is not None and stored_dim != embedder.dim):
            result.rebuilt_from_model = ", ".join(other_models) or f"a {stored_dim}-dimension model"
            rebuild = True
        if rebuild and stored_dim is not None:
            # The vector size is part of the column type, so a new model may
            # need a new table, not just new rows.
            conn.execute("drop table policy_chunks")
        conn.execute(schema_sql(embedder.dim))

        stored = {
            (r["doc_code"], r["edition"], r["section"], r["part"]): r["content_hash"]
            for r in conn.execute(
                "select doc_code, edition, section, part, content_hash from policy_chunks").fetchall()
        }

    current = {c.key: c for c in chunks}
    to_embed = [c for c in chunks if stored.get(c.key) != c.content_hash]
    result.unchanged = len(chunks) - len(to_embed)
    gone = [key for key in stored if key not in current]

    started = time.perf_counter()
    vectors = embedder.embed_documents([c.text for c in to_embed]) if to_embed else []
    result.seconds_embedding = time.perf_counter() - started

    with pool.connection() as conn, conn.transaction(), conn.cursor() as cur:
        if to_embed:
            # One batch (psycopg pipelines executemany), not one round trip per chunk.
            cur.executemany(_UPSERT_SQL, [
                _row(c, v, embedder.model_name) for c, v in zip(to_embed, vectors, strict=True)
            ])
        if gone:
            cur.executemany(
                "delete from policy_chunks where doc_code = %s and edition = %s and section = %s and part = %s",
                gone,
            )
    result.updated = sum(1 for c in to_embed if c.key in stored)
    result.inserted = len(to_embed) - result.updated
    result.deleted = len(gone)
    return result


_UPSERT_SQL = """
        insert into policy_chunks (doc_code, edition, doc_type, doc_name, section, heading, part, parts,
                                   breadcrumb, body, token_count, content_hash, embedding_model, embedding)
        values (%(doc_code)s, %(edition)s, %(doc_type)s, %(doc_name)s, %(section)s, %(heading)s, %(part)s,
                %(parts)s, %(breadcrumb)s, %(body)s, %(token_count)s, %(content_hash)s, %(model)s,
                %(embedding)s::vector)
        on conflict (doc_code, edition, section, part) do update
        set doc_type = excluded.doc_type, doc_name = excluded.doc_name, heading = excluded.heading,
            parts = excluded.parts, breadcrumb = excluded.breadcrumb, body = excluded.body,
            token_count = excluded.token_count, content_hash = excluded.content_hash,
            embedding_model = excluded.embedding_model, embedding = excluded.embedding,
            updated_at = now()
"""


def _row(chunk: Chunk, vector: list[float], model: str) -> dict:
    return {
        "doc_code": chunk.doc_code, "edition": chunk.edition, "doc_type": chunk.doc_type,
        "doc_name": chunk.doc_name, "section": chunk.section, "heading": chunk.heading,
        "part": chunk.part, "parts": chunk.parts, "breadcrumb": chunk.breadcrumb, "body": chunk.body,
        "token_count": chunk.token_count, "content_hash": chunk.content_hash, "model": model,
        "embedding": vector_literal(vector),
    }


def create_hnsw(pool) -> None:
    with pool.connection() as conn:
        conn.execute((SQL_DIR / "rag_hnsw.sql").read_text(encoding="utf-8"))


def drop_hnsw(pool) -> None:
    with pool.connection() as conn:
        conn.execute("drop index if exists policy_chunks_embedding_hnsw_idx")


def chunk_report(chunks: list[Chunk]) -> str:
    """Per document: chunks, largest chunk, sections that had to be split."""
    lines = [f"{'document':18} {'type':12} {'chunks':>6} {'max tokens':>10}  split sections"]
    by_doc: dict[str, list[Chunk]] = {}
    for c in chunks:
        by_doc.setdefault(c.doc_key, []).append(c)
    for key, items in by_doc.items():
        split = [f"{c.section} ({c.parts} parts)" for c in items if c.part == 1 and c.parts > 1]
        lines.append(
            f"{key:18} {items[0].doc_type:12} {len(items):6} {max(c.token_count for c in items):10}  "
            + (", ".join(split) or "-")
        )
    over = [c for c in chunks if c.token_count > MODEL_MAX_TOKENS]
    lines.append(
        f"\n{len(chunks)} chunks. Limit per chunk: {MAX_TOKENS} tokens (the model reads {MODEL_MAX_TOKENS}). "
        f"Chunks the model would cut off: {len(over)}."
    )
    return "\n".join(lines)
