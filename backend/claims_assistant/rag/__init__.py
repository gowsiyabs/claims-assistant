"""Retrieval over the policy documents (RAG).

- documents.py: read the documents the catalog lists, check their headers.
- chunking.py: cut each document into one chunk per numbered section.
- declarations.py: a declarations page for each policy, built from its data.
- embeddings.py: the embedding model (fastembed, BAAI/bge-small-en-v1.5).
- index.py: the stores (Postgres + pgvector, or in memory), hybrid search, and
  the per-policy filter.
- ingest.py, evaluate.py, __main__.py: the command line (python -m claims_assistant.rag).
"""
