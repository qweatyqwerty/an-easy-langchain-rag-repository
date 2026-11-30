"""Compare warm vector retrieval latency and recall on deterministic embeddings."""

import argparse
from array import array
import json
from os import getenv
from time import perf_counter
from uuid import uuid4

import numpy as np

from .benchmark import timings
from .retrieval import MIN_SIMILARITY, VectorGroup


def fixture(chunks: int, dimensions: int, rounds: int):
    rng = np.random.default_rng(42)
    centers = rng.standard_normal((max(4, chunks // 250), dimensions), dtype=np.float32)
    labels = rng.integers(len(centers), size=chunks + rounds)
    vectors = centers[labels] + 0.35 * rng.standard_normal((len(labels), dimensions), dtype=np.float32)
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    return VectorGroup(tuple(f"chunk-{i:07d}" for i in range(chunks)), vectors[:chunks]), vectors[chunks:]


def python_rank(ids, rows, vector, limit):
    scores = ((sum(x * y for x, y in zip(vector, row)), chunk) for chunk, row in zip(ids, rows))
    return [chunk for _, chunk in sorted((pair for pair in scores if pair[0] >= MIN_SIMILARITY),
                                         key=lambda pair: (-pair[0], pair[1]))[:limit]]


def recall(exact, approximate):
    total = sum(len(ids) for ids in exact)
    if not total:
        raise RuntimeError("Fixture failed to produce eligible neighbors.")
    return round(sum(len(set(a).intersection(b)) for a, b in zip(exact, approximate)) / total, 6)


def measure(search, queries):
    durations, ranking = [], []
    for query in queries:
        start = perf_counter()
        ranking.append(search(query))
        durations.append((perf_counter() - start) * 1000)
    return timings(durations), ranking


def postgres(dsn, group, queries, limit):
    from psycopg import sql

    from .pgvectors import EF_SEARCH, PgVector

    dimensions = group.matrix.shape[1]
    database = PgVector(dsn)
    projection = database.snapshot(("benchmark", uuid4().hex), 1, {dimensions: group}).projections[dimensions]
    statement = database.statement(projection)
    try:
        with database.pool.connection() as conn:
            started = perf_counter()
            if not database.refresh(conn, projection):
                raise RuntimeError("Could not populate the isolated benchmark table.")
            build_ms = round((perf_counter() - started) * 1000, 3)

            def rank(query):
                rows = conn.execute(statement, database.parameters(projection, query[None, :], limit)).fetchall()
                return rows[0][0]

            def explain():
                return conn.execute(sql.SQL("EXPLAIN (ANALYZE, FORMAT JSON) ") + statement,
                                    database.parameters(projection, queries[:1], limit)).fetchone()[0][0]["Plan"]

            def uses_hnsw(plan):
                return plan.get("Index Name") == projection.table + "_hnsw" or any(
                    uses_hnsw(child) for child in plan.get("Plans", []))

            uses_index = uses_hnsw(explain())
            hnsw_timing, hnsw_rank = measure(rank, queries)
            with conn.transaction():
                conn.execute("SET LOCAL enable_indexscan = off")
                if uses_hnsw(explain()):
                    raise RuntimeError("Exact baseline used HNSW.")
                exact_timing, exact_rank = measure(rank, queries)
            return {
                "build_and_copy_ms": build_ms, "pgvector_exact": exact_timing,
                "pgvector_planner": hnsw_timing, "hnsw_used": uses_index,
                "ef_search": EF_SEARCH, "recall_at_k": recall(exact_rank, hnsw_rank),
            }
    finally:
        try:
            with database.pool.connection(timeout=2) as conn:
                conn.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(projection.table)))
        finally:
            database.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chunks", type=int, default=2500)
    parser.add_argument("--dimensions", type=int, default=768)
    parser.add_argument("--rounds", type=int, default=60)
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--pgvector", action="store_true", help="Compare PostgreSQL exact and indexed plans.")
    args = parser.parse_args()
    if not (10 <= args.chunks <= 100_000 and 8 <= args.dimensions <= 2000 and
            args.chunks * args.dimensions <= 30_000_000 and 2 <= args.rounds <= 200 and 1 <= args.top_k <= 60):
        parser.error("Use 10–100000 chunks, 8–2000 dimensions, up to 30M values, 2–200 rounds and top-k 1–60.")
    dsn = getenv("RELAYDESK_PGVECTOR_DSN", "")
    if args.pgvector and not dsn:
        parser.error("--pgvector requires RELAYDESK_PGVECTOR_DSN in the process environment.")
    group, queries = fixture(args.chunks, args.dimensions, args.rounds)
    result = {"chunks": args.chunks, "dimensions": args.dimensions, "queries": args.rounds, "top_k": args.top_k}
    group.nearest(queries[:1], args.top_k)
    local_timing, local_rank = measure(lambda query: group.nearest(query[None, :], args.top_k)[0], queries)
    result["numpy_exact"] = local_timing
    if args.pgvector:
        result.update(postgres(dsn, group, queries, args.top_k))
    else:
        rows = [array("f", row) for row in group.matrix.tolist()]
        baseline, expected = measure(lambda query: python_rank(group.ids, rows, query.tolist(), args.top_k), queries)
        result.update(python_exact=baseline, recall_at_k=recall(expected, local_rank),
                      identical_rankings=sum(actual == target for actual, target in zip(local_rank, expected)))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
