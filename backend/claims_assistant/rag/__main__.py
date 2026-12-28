"""Command line for the policy search.

    python -m claims_assistant.rag ingest            load or update the chunks in Postgres
    python -m claims_assistant.rag ingest --rebuild  re-embed everything
    python -m claims_assistant.rag ingest --hnsw     also create the HNSW index (or --drop-hnsw)
    python -m claims_assistant.rag chunks            how each document was cut (no database needed)
    python -m claims_assistant.rag show CA-HO5@07-26 [--section 5.3]   print a document's chunks
    python -m claims_assistant.rag search --policy HOME-3001 "my chimney cracked"   [--mode vector]
    python -m claims_assistant.rag eval [--mode all] [--verbose]   score the test questions

search and eval use Postgres when DATABASE_URL is set, otherwise an
in-memory index built from policy_docs/.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")  # fastembed's cache on Windows


def _policies():
    from claims_assistant.store import get_store

    return get_store().list_all_policies()


def cmd_ingest(args) -> None:
    from claims_assistant.config import get_database_url
    from claims_assistant.db import get_pool
    from claims_assistant.rag.embeddings import get_embedder
    from claims_assistant.rag.ingest import create_hnsw, drop_hnsw, ingest

    if not get_database_url():
        raise SystemExit("DATABASE_URL is not set. Add your Neon connection string to backend/.env.")
    pool = get_pool()
    policies = _policies()
    embedder = get_embedder()
    print(f"Embedding model: {embedder.model_name} ({embedder.dim} dimensions)")
    result = ingest(pool, embedder, policies, rebuild=args.rebuild)
    if result.rebuilt_from_model:
        print(f"Stored chunks were embedded by {result.rebuilt_from_model}: re-embedded the whole corpus.")
    print(
        f"Chunks: {result.inserted} new, {result.updated} changed, {result.unchanged} unchanged, "
        f"{result.deleted} deleted. Embedding took {result.seconds_embedding:.1f}s."
    )
    if args.hnsw:
        create_hnsw(pool)
        print("HNSW index created (sql/rag_hnsw.sql).")
    if args.drop_hnsw:
        drop_hnsw(pool)
        print("HNSW index dropped: searches are exact scans again.")
    with pool.connection() as conn:
        rows = conn.execute(
            """
            select doc_key, doc_type, count(*) as chunks, max(token_count) as max_tokens
            from policy_chunks group by doc_key, doc_type order by doc_type, doc_key
            """
        ).fetchall()
        size = conn.execute("select pg_size_pretty(pg_total_relation_size('policy_chunks')) as s").fetchone()["s"]
    print(f"\npolicy_chunks ({size}):")
    for r in rows:
        print(f"  {r['doc_key']:26} {r['doc_type']:12} {r['chunks']:4} chunks, largest {r['max_tokens']} tokens")


def cmd_chunks(args) -> None:
    from claims_assistant.catalog import get_catalog
    from claims_assistant.config import get_policy_docs_dir
    from claims_assistant.rag.corpus import corpus_chunks
    from claims_assistant.rag.documents import unlisted_files
    from claims_assistant.rag.embeddings import get_embedder
    from claims_assistant.rag.ingest import chunk_report

    catalog = get_catalog()
    chunks = corpus_chunks(catalog, _policies(), get_embedder().count_tokens)
    print(chunk_report(chunks))
    skipped = unlisted_files(get_policy_docs_dir(), catalog)
    if skipped:
        print("Not indexed (not in the catalog):", ", ".join(skipped))


def cmd_show(args) -> None:
    from claims_assistant.catalog import get_catalog
    from claims_assistant.rag.corpus import corpus_chunks
    from claims_assistant.rag.embeddings import get_embedder

    chunks = corpus_chunks(get_catalog(), _policies(), get_embedder().count_tokens)
    wanted = args.document.upper()
    chosen = [c for c in chunks if wanted in (c.doc_key.upper(), c.doc_code.upper())]
    if args.section:
        chosen = [c for c in chosen if c.section == args.section or c.section.startswith(args.section + ".")]
    if not chosen:
        raise SystemExit(f"No chunks for {args.document}. Documents: {sorted({c.doc_key for c in chunks})}")
    for c in chosen:
        print(f"--- {c.citation}  [{c.token_count} tokens]")
        print(c.text)
        print()


def _print_hits(hits) -> None:
    for i, h in enumerate(hits, start=1):
        v = h.vector_rank or "-"
        k = h.keyword_rank or "-"
        print(f"{i}. {h.chunk.citation}")
        print(f"   score {h.score:.4f}  (vector rank {v}, keyword rank {k})")
        first = h.chunk.body.strip().splitlines()[0]
        print(f"   {first[:110]}{'...' if len(first) > 110 else ''}")


def cmd_search(args) -> None:
    from claims_assistant.catalog import get_catalog
    from claims_assistant.rag.index import policy_document_keys, search
    from claims_assistant.store import get_store

    catalog = get_catalog()
    policy = get_store().get_policy(args.policy)
    if policy is None:
        raise SystemExit(f"No policy {args.policy}.")
    keys = policy_document_keys(policy, catalog)
    print(f"{policy.policy_number}: searching {', '.join(keys)}\n")
    modes = ["vector", "keyword", "hybrid"] if args.mode == "all" else [args.mode]
    for mode in modes:
        if len(modes) > 1:
            print(f"== {mode}")
        _print_hits(search(args.question, keys, k=args.k, mode=mode, catalog=catalog))
        print()


def cmd_eval(args) -> None:
    from claims_assistant.catalog import get_catalog
    from claims_assistant.config import get_policy_docs_dir
    from claims_assistant.rag.evaluate import QUESTIONS_FILE, load_cases, run, summary

    catalog = get_catalog()
    cases = load_cases(get_policy_docs_dir() / QUESTIONS_FILE, catalog)
    modes = ["vector", "keyword", "hybrid"] if args.mode == "all" else [args.mode]
    totals = {}
    for mode in modes:
        results = run(cases, mode, catalog, guide_k=args.guide_k)
        totals[mode] = summary(results)
        print(f"== {mode}: {totals[mode]}")
        for case, grade, hits in results:
            if grade != "hit" or args.verbose:
                print(f"  [{grade}] {case.question}")
                print(f"     policy: {case.form_code} {case.edition} + {', '.join(case.endorsements) or 'no endorsements'}")
                print(f"     expected: {case.expected_sections}")
                print(f"     got: {'; '.join(f'{h.chunk.doc_code} {h.chunk.section}' for h in hits)}")
        print()
    if len(modes) > 1:
        print("Summary (5 from the policy + 2 from the guide; hit = all expected sections found):")
        for mode, line in totals.items():
            print(f"  {mode:8} {line}")


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.WARNING)
    parser = argparse.ArgumentParser(prog="python -m claims_assistant.rag", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("ingest", help="load or update the chunks in Postgres")
    p.add_argument("--rebuild", action="store_true", help="re-embed every chunk")
    p.add_argument("--hnsw", action="store_true", help="create the HNSW index")
    p.add_argument("--drop-hnsw", action="store_true", help="drop the HNSW index")
    p.set_defaults(func=cmd_ingest)

    p = sub.add_parser("chunks", help="how each document was cut")
    p.set_defaults(func=cmd_chunks)

    p = sub.add_parser("show", help="print one document's chunks")
    p.add_argument("document", help="CA-HO5@07-26, CA-WB1 or DEC-HOME-3001")
    p.add_argument("--section", help="only this section, e.g. 5.3")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("search", help="search one policy's documents")
    p.add_argument("question")
    p.add_argument("--policy", required=True)
    p.add_argument("--mode", default="hybrid", choices=["hybrid", "vector", "keyword", "all"])
    p.add_argument("-k", type=int, default=5)
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("eval", help="score the test questions")
    p.add_argument("--mode", default="hybrid", choices=["hybrid", "vector", "keyword", "all"])
    p.add_argument("--verbose", action="store_true", help="also list the questions that passed")
    p.add_argument("--guide-k", type=int, default=2, help="guide chunks per question (0 = none)")
    p.set_defaults(func=cmd_eval)

    args = parser.parse_args(argv)
    try:
        args.func(args)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
