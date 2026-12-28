-- Chunks of the policy documents, for search. Created by the RAG ingest
-- (python -m claims_assistant.rag ingest). Safe to run more than once.
-- The ingest fills in the vector size from the embedding model (384 for bge-small).

create extension if not exists vector;

create table if not exists policy_chunks (
    chunk_id        bigint generated always as identity primary key,
    doc_code        text not null,                 -- CA-HO5, CA-WB1, CA-CHG1, DEC-HOME-3001
    edition         text not null,                 -- 07-26; for declarations, the policy period start
    -- What the per-policy filter matches: 'CA-HO5@07-26'.
    doc_key         text generated always as (doc_code || '@' || edition) stored,
    doc_type        text not null check (doc_type in ('policy_form', 'endorsement', 'guide', 'declarations')),
    doc_name        text not null,
    section         text not null,                 -- 5.3
    heading         text not null,                 -- Continuous or repeated leakage
    part            integer not null default 1,    -- a long section is split into parts
    parts           integer not null default 1,
    breadcrumb      text not null,                 -- form > section > subsection, embedded with the body
    body            text not null,
    token_count     integer not null,
    content_hash    text not null,                 -- sha256 of breadcrumb + body: re-embed only what changed
    embedding_model text not null,                 -- which model made the vector
    embedding       vector({dim}) not null,
    -- Keyword search. The breadcrumb (with the document code) weighs most.
    search_tsv      tsvector generated always as (
                        setweight(to_tsvector('english', breadcrumb), 'A') ||
                        setweight(to_tsvector('english', body), 'D')
                    ) stored,
    updated_at      timestamptz not null default now(),
    unique (doc_code, edition, section, part)
);

-- The filter runs first, so this index (not a vector index) does the work at
-- this size: an exact scan over one policy's ~150 chunks takes about a millisecond.
create index if not exists policy_chunks_doc_key_idx on policy_chunks (doc_key);
create index if not exists policy_chunks_tsv_idx on policy_chunks using gin (search_tsv);
