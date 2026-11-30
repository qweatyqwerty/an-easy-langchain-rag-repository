"""Compare retrieval snapshot construction with revision-aware cache reuse."""

import argparse
import json
from pathlib import Path
from statistics import median, quantiles
from tempfile import TemporaryDirectory
from time import perf_counter

from .models import Gateway
from .retrieval import Index, IndexCache
from .store import Store


def timings(values: list[float]) -> dict:
    return {"median_ms": round(median(values), 3),
            "p95_ms": round(quantiles(values, n=20, method="inclusive")[-1], 3)}


def measure(chunks: int, rounds: int) -> dict:
    workspace = "personal"
    gateway = Gateway()
    with TemporaryDirectory(prefix="relaydesk-bench-") as folder:
        store = Store(Path(folder) / "corpus.sqlite3")
        for offset in range(0, chunks, 100):
            records = [f"## LOAD-{1000 + i}\n\nRunbook LOAD-{1000 + i}: gather queue metrics and page the owner for module {i}.\n"
                       for i in range(offset, min(offset + 100, chunks))]
            store.ingest(workspace, f"synthetic-{offset}.md", "\n".join(records).encode())
        cache = IndexCache(store, gateway)
        cache.get(workspace)
        uncached, cached = [], []
        for number in range(rounds):
            query = f"LOAD-{1000 + number % chunks}"
            start = perf_counter()
            cold = Index(store.chunks(workspace), gateway).search(query)
            uncached.append((perf_counter() - start) * 1000)
            start = perf_counter()
            warm = cache.get(workspace).search(query)
            cached.append((perf_counter() - start) * 1000)
            if not cold.hits or cold.hits[0].chunk["id"] != warm.hits[0].chunk["id"]:
                raise RuntimeError("Cached retrieval changed the expected top result")
        return {"chunks": len(store.chunks(workspace)), "queries": rounds,
                "uncached": timings(uncached), "cached": timings(cached)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chunks", type=int, default=1800)
    parser.add_argument("--rounds", type=int, default=60)
    args = parser.parse_args()
    if not 1 <= args.chunks <= 2500 or not 2 <= args.rounds <= 400:
        parser.error("chunks must be 1–2500 and rounds must be 2–400")
    print(json.dumps(measure(args.chunks, args.rounds), indent=2))


if __name__ == "__main__":
    main()
