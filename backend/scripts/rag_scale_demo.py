"""What happens to filtered vector search when the data grows.

    python scripts/rag_scale_demo.py               # 100,000 rows
    python scripts/rag_scale_demo.py --rows 20000  # quicker

Builds a throwaway table of synthetic chunks owned by fake policies, then
runs the same filtered search ("10 nearest chunks, but only policy A's") four
ways and prints how many rows come back, how long it took, and how many of
the true 10 nearest it found:

1. exact scan, no vector index: always right, gets slower as rows grow
2. HNSW index, filter applied after: fast, but returns fewer than 10 rows
   (it takes its ef_search = 40 nearest candidates, then drops the ones
   that aren't policy A's: with A at 10% of the rows, about 4 survive)
3. the same for a policy with 1% of the rows: often 0 or 1 rows
4. HNSW with pgvector 0.8 iterative scans: keeps searching until 10 rows
   pass the filter

With --correlated, each policy's chunks are about their own topics, as when
one customer's documents differ from what another asks about. Then the 40
nearest candidates may all belong to other policies, and filter-after
returns 0 rows.

Safe to run on your main database: everything happens in a TEMP table inside
one transaction that is rolled back, so nothing is kept and nothing counts
toward Neon's storage limit. The vectors are made by Postgres itself
(clustered random vectors), so nothing large is uploaded.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

DIM = 384
K = 10
TOPICS = 200  # clusters, so "nearest" means something

QUERY = """
select id, embedding <=> (select v from query_vector) as distance
from scale_chunks
where doc_key = %(key)s
order by embedding <=> (select v from query_vector)
limit %(k)s
"""


def timed(cur, sql, params=None):
    started = time.perf_counter()
    rows = cur.execute(sql, params or {}).fetchall()
    return rows, (time.perf_counter() - started) * 1000


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--rows", type=int, default=100_000)
    parser.add_argument("--ef-search", type=int, default=40, help="HNSW candidates per search (pgvector default 40)")
    parser.add_argument(
        "--correlated", action="store_true",
        help="give each policy its own topics, so the query's neighbours belong to other policies (worse)",
    )
    args = parser.parse_args()

    from claims_assistant.config import get_database_url
    from claims_assistant.db import get_pool

    if not get_database_url():
        raise SystemExit("DATABASE_URL is not set.")
    rows = args.rows
    print(f"Building {rows:,} synthetic chunks ({DIM} dimensions) in a temp table...")

    with get_pool().connection() as conn:
        conn.autocommit = False
        try:
            with conn.cursor() as cur:
                cur.execute("set local maintenance_work_mem = '128MB'")
                cur.execute("create temp table topic (id int primary key, v real[]) on commit drop")
                cur.execute(
                    f"""
                    insert into topic
                    select t, (select array_agg(random()::real - 0.5) from generate_series(1, {DIM}) d where t > 0)
                    from generate_series(1, {TOPICS}) t
                    """
                )
                # Policy A owns 10% of the rows, policy B 1%, and 89 other policies 1% each.
                cur.execute(
                    f"""
                    create temp table scale_chunks on commit drop as
                    select g as id,
                           case when g %% 100 < 10 then 'POLICY-A'
                                when g %% 100 = 10 then 'POLICY-B'
                                else 'POLICY-' || lpad((g %% 100)::text, 3, '0') end as doc_key,
                           l2_normalize((select array_agg(x + (random()::real - 0.5) * 0.8)
                                         from unnest(t.v) x)::vector)::vector({DIM}) as embedding
                    from (select g,
                                 case when %(correlated)s
                                      then 1 + (g %% 100) * {TOPICS} / 100   -- each policy has its own topics
                                      else 1 + floor(random() * {TOPICS})::int  -- every policy, every topic
                                 end as topic
                          from generate_series(1, %(rows)s) g) s
                    join topic t on t.id = s.topic
                    """,
                    {"rows": rows, "correlated": args.correlated},
                )
                cur.execute("analyze scale_chunks")
                cur.execute(
                    f"""
                    create temp table query_vector on commit drop as
                    select l2_normalize((select array_agg(x + (random()::real - 0.5) * 0.8)
                                         from unnest(v) x)::vector({DIM})) as v
                    from topic where id = 3
                    """
                )
                counts = cur.execute(
                    "select doc_key, count(*) as n from scale_chunks where doc_key in ('POLICY-A','POLICY-B') group by 1 order by 1"
                ).fetchall()
                share = {r["doc_key"]: r["n"] for r in counts}
                print(f"  policy A: {share.get('POLICY-A', 0):,} rows (10%), policy B: {share.get('POLICY-B', 0):,} rows (1%)\n")

                # 1. Exact scan (no vector index).
                truth_a, ms = timed(cur, QUERY, {"key": "POLICY-A", "k": K})
                truth_b, ms_b = timed(cur, QUERY, {"key": "POLICY-B", "k": K})
                truth_a, truth_b = {r["id"] for r in truth_a}, {r["id"] for r in truth_b}
                print(f"1. Exact scan, policy A:             {len(truth_a):2} rows  {ms:8.1f} ms   (the true nearest {K})")

                started = time.perf_counter()
                cur.execute("create index on scale_chunks using hnsw (embedding vector_cosine_ops) with (m = 16, ef_construction = 64)")
                build_s = time.perf_counter() - started
                cur.execute("analyze scale_chunks")
                print(f"   HNSW index built in {build_s:.1f} s\n")

                cur.execute("set local enable_seqscan = off")  # make sure the plan uses the index
                cur.execute(f"set local hnsw.ef_search = {int(args.ef_search)}")

                cur.execute("set local hnsw.iterative_scan = off")
                got, ms = timed(cur, QUERY, {"key": "POLICY-A", "k": K})
                found = len({r["id"] for r in got} & truth_a)
                print(f"2. HNSW, filter after, policy A:     {len(got):2} rows  {ms:8.1f} ms   {found}/{K} of the true nearest")
                got, ms = timed(cur, QUERY, {"key": "POLICY-B", "k": K})
                found = len({r["id"] for r in got} & truth_b)
                print(f"3. HNSW, filter after, policy B:     {len(got):2} rows  {ms:8.1f} ms   {found}/{K} of the true nearest")

                cur.execute("set local hnsw.iterative_scan = relaxed_order")
                got, ms = timed(cur, QUERY, {"key": "POLICY-A", "k": K})
                found = len({r["id"] for r in got} & truth_a)
                print(f"4. HNSW + iterative scan, policy A:  {len(got):2} rows  {ms:8.1f} ms   {found}/{K} of the true nearest")
                got, ms = timed(cur, QUERY, {"key": "POLICY-B", "k": K})
                found = len({r["id"] for r in got} & truth_b)
                print(f"   HNSW + iterative scan, policy B:  {len(got):2} rows  {ms:8.1f} ms   {found}/{K} of the true nearest")
                print(f"\n   (exact scan for policy B took {ms_b:.1f} ms)")
        finally:
            conn.rollback()
            conn.autocommit = True
    print("\nRolled back: nothing was kept.")


if __name__ == "__main__":
    main()
