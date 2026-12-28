-- Approximate nearest-neighbour index for when the corpus grows.
-- Not created by default: python -m claims_assistant.rag ingest --hnsw
--
-- Below roughly 50,000 chunks, an exact scan is fast and finds the true
-- nearest chunks; HNSW only adds build time and memory. Above that, HNSW
-- keeps search fast, with one catch: it finds its ef_search (40) nearest
-- candidates first and applies the WHERE filter after. If Dana's documents
-- are 10% of the table, about 4 of those 40 survive, and she gets 4 results
-- when she asked for 10. pgvector 0.8 fixes this with iterative scans: keep
-- walking the graph until enough rows pass the filter. index.py turns them
-- on for every search (SET LOCAL hnsw.iterative_scan = relaxed_order), which
-- does nothing while there is no HNSW index.
--
-- vector_cosine_ops matches the <=> operator the search uses.

create index if not exists policy_chunks_embedding_hnsw_idx
    on policy_chunks using hnsw (embedding vector_cosine_ops)
    with (m = 16, ef_construction = 64);
