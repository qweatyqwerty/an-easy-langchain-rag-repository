import json
import math
import re
from collections import Counter, OrderedDict, defaultdict
from dataclasses import dataclass
from functools import cached_property
from threading import Lock
from typing import TYPE_CHECKING

import numpy as np

from .knowledge import Knowledge
from .models import Gateway, ModelError
from .store import Store

if TYPE_CHECKING:
    from .pgvectors import PgSnapshot, PgVector

PARTS = re.compile(r"[a-z0-9]+(?:[-_.][a-z0-9]+)*|[\u3400-\u9fff]+", re.I)
ERROR_CODE = re.compile(r"(?<![a-z0-9])[a-z][a-z0-9]{1,19}[-_]\d{2,}(?![a-z0-9])", re.I)
FILLER = re.compile(r"请问|请帮我|麻烦|我想知道|有没有|是什么|怎么办|怎么做|怎么|如何|一下|需要|可以|能不能|哪些|什么|时候|(?<![\u3400-\u9fff])以及")
STOP = {"a", "an", "and", "for", "how", "is", "of", "or", "the", "to", "what", "when", "with",
        "的是", "这个", "那个", "上面", "刚才", "然后", "应该", "的时", "情况", "流程"}
RRF_K = 60
MIN_SIMILARITY = 0.62
CACHE_VECTOR_BYTES = 64 * 1024 * 1024


def tokens(text: str) -> list[str]:
    terms = []
    for part in PARTS.findall(text.lower()):
        if part[0].isascii():
            terms.append(part)
        elif len(part) == 1:
            continue
        else:
            terms.extend(part[index:index + 2] for index in range(len(part) - 1))
    return [term for term in terms if term not in STOP]


def query_tokens(text: str) -> set[str]:
    return set(tokens(FILLER.sub(" ", text)))


def identifiers(text: str) -> set[str]:
    return {code.casefold() for code in ERROR_CODE.findall(text)}


@dataclass(frozen=True)
class Hit:
    chunk: dict
    score: float
    coverage: float
    channels: tuple[str, ...]


def hit_identifiers(hit: Hit) -> set[str]:
    chunk = hit.chunk
    return identifiers(f"{chunk['location']} {chunk['text']}")


@dataclass(frozen=True)
class Search:
    hits: list[Hit]
    lexical: int
    semantic: int
    degraded: bool = False
    vector_backend: str | None = None


@dataclass(frozen=True)
class VectorGroup:
    ids: tuple[str, ...]
    matrix: np.ndarray

    def nearest(self, queries: np.ndarray, limit: int) -> list[list[str]]:
        # A single pass over contiguous float32 rows avoids Python object iteration.
        scores = np.einsum("ij,kj->ik", queries, self.matrix)
        ranked = []
        for row in scores:
            candidates = np.flatnonzero(row >= MIN_SIMILARITY)
            # IDs are sorted at construction, which gives ties a stable order.
            order = candidates[np.argsort(-row[candidates], kind="stable")[:limit]]
            ranked.append([self.ids[i] for i in order])
        return ranked


class Index:
    def __init__(self, chunks: list[dict], gateway: Gateway):
        self.chunks = {chunk["id"]: {key: value for key, value in chunk.items() if key != "embedding"} for chunk in chunks}
        self.gateway = gateway
        # Cache belongs to this immutable corpus snapshot. Reindexing drops all entries.
        self.answers = OrderedDict()
        self.answer_lock = Lock()
        self.postings: dict[str, dict[str, int]] = defaultdict(dict)
        self.lengths = {}
        dimensions: dict[int, list[tuple[str, list[float]]]] = defaultdict(list)
        for chunk in chunks:
            chunk_id = chunk["id"]
            title = chunk["location"].split(" · 第", 1)[0]
            metadata = " ".join([chunk.get("label", ""), *json.loads(chunk.get("tags") or "[]")])
            words = Counter(tokens(f"{chunk['name']} {title} {metadata} {chunk['text']}"))
            self.lengths[chunk_id] = sum(words.values())
            for term, count in words.items():
                self.postings[term][chunk_id] = count
            if chunk["embedding"]:
                vector = json.loads(chunk["embedding"])
                dimensions[len(vector)].append((chunk_id, vector))
        self.vectors: dict[int, VectorGroup] = {}
        for size, vectors in dimensions.items():
            vectors.sort(key=lambda item: item[0])
            ids, values = zip(*vectors)
            self.vectors[size] = VectorGroup(ids, np.asarray(values, dtype=np.float32))
        self.vector_count = sum(len(group.ids) for group in self.vectors.values())
        self.vector_bytes = sum(group.matrix.nbytes for group in self.vectors.values())
        self.pg_snapshot: PgSnapshot | None = None
        self.avg = (sum(self.lengths.values()) / max(1, len(chunks))) or 1

    @cached_property
    def knowledge(self) -> Knowledge:
        return Knowledge(self.chunks)

    def search(self, query: str, limit: int = 6, strategy: str = "hybrid") -> Search:
        return self.search_many([query], limit, strategy)[0]

    def search_many(self, queries: list[str], limit: int = 6, strategy: str = "hybrid") -> list[Search]:
        if not queries:
            return []
        ranks: list[list[str]] = [[] for _ in queries]
        degraded = False
        backend = None
        if strategy != "bm25" and self.vectors:
            try:
                vectors = np.asarray(self.gateway.embed(queries), dtype=np.float32)
            except ModelError:
                degraded = True
            else:
                dimensions = vectors.shape[1]
                group = self.vectors.get(dimensions)
                degraded = group is None or len(group.ids) < self.vector_count
                if group is not None:
                    pg = self.pg_snapshot
                    projection = pg.projections.get(dimensions) if pg else None
                    remote = pg.database.nearest(projection, vectors, limit * 3) if projection is not None else None
                    if remote is not None:
                        ranks, backend = remote, "pgvector"
                    else:
                        ranks, backend = group.nearest(vectors, limit * 3), "numpy"
                        degraded |= projection is not None
        return [self._rank(query, limit, strategy, rank, degraded, backend) for query, rank in zip(queries, ranks)]

    def _rank(self, query: str, limit: int, strategy: str, vector_rank: list[str],
              degraded: bool, backend: str | None) -> Search:
        query_terms = query_tokens(query)
        lexical: dict[str, float] = defaultdict(float)
        matches: dict[str, int] = defaultdict(int)
        if strategy != "vector":
            for term in sorted(query_terms):
                posting = self.postings.get(term, {})
                idf = math.log1p((len(self.chunks) - len(posting) + 0.5) / (len(posting) + 0.5))
                for chunk_id, count in posting.items():
                    norm = 1.2 * (0.25 + 0.75 * self.lengths[chunk_id] / self.avg)
                    lexical[chunk_id] += idf * count * 2.2 / (count + norm)
                    matches[chunk_id] += 1
        keyword_rank = sorted(lexical, key=lambda key: (-lexical[key], key))[: limit * 3]

        scores: dict[str, float] = defaultdict(float)
        channels: dict[str, list[str]] = defaultdict(list)
        for name, ranking in (("bm25", keyword_rank), ("vector", vector_rank)):
            for rank, chunk_id in enumerate(ranking, 1):
                scores[chunk_id] += 1 / (RRF_K + rank)
                channels[chunk_id].append(name)
        ranked = sorted(scores, key=lambda key: (-scores[key], key))
        hits = [
            Hit(self.chunks[key], scores[key], matches[key] / max(1, len(query_terms)),
                tuple(channels[key]))
            for key in ranked[:limit]
        ]
        return Search(hits, len(keyword_rank), len(vector_rank), degraded, backend)


class IndexCache:
    def __init__(self, store: Store, gateway: Gateway, pgvector: "PgVector | None" = None):
        self.store = store
        self.gateway = gateway
        self.pgvector = pgvector
        self.entries: OrderedDict[str, tuple[int, Index]] = OrderedDict()
        self.lock = Lock()

    def get(self, workspace: str) -> Index:
        with self.lock:
            cached = self.entries.get(workspace)
            if cached:
                self.entries.move_to_end(workspace)
        revision, records = self.store.corpus(workspace, self.gateway.vector_namespace, cached[0] if cached else None)
        if records is None:
            return cached[1]
        index = Index(records, self.gateway)
        if self.pgvector is not None and index.vectors:
            scope = (str(self.store.path.resolve()), self.store.vector_identity, workspace, self.gateway.vector_namespace)
            index.pg_snapshot = self.pgvector.snapshot(scope, revision, index.vectors)
        if index.vector_bytes <= CACHE_VECTOR_BYTES:
            with self.lock:
                latest = self.entries.get(workspace)
                if latest is None or latest[0] <= revision:
                    self.entries[workspace] = (revision, index)
                    self.entries.move_to_end(workspace)
                    while (len(self.entries) > 4 or
                           sum(entry.vector_bytes for _, entry in self.entries.values()) > CACHE_VECTOR_BYTES):
                        self.entries.popitem(last=False)
        return index


def strong(hit: Hit, query: str) -> bool:
    terms = query_tokens(query)
    codes = identifiers(query)
    if codes and not codes.intersection(hit_identifiers(hit)):
        return False
    if "vector" in hit.channels:
        return True
    if len(terms) <= 1:
        return hit.coverage == 1 and len(terms) == 1
    return hit.coverage >= 0.26 and round(hit.coverage * len(terms)) >= 2


def index_vectors(store: Store, workspace: str, gateway: Gateway, document_id: str | None = None) -> dict:
    namespace = gateway.vector_namespace
    chunks = store.chunks(workspace, namespace, document_id)
    pending = [chunk for chunk in chunks if not chunk["embedding"]]
    indexed = 0
    # Bound each request. A retry resumes from the first batch not stored.
    for offset in range(0, min(len(pending), 128), 32):
        batch = pending[offset:offset + 32]
        vectors = gateway.embed([f"{chunk['name']}\n{chunk['location']}\n{chunk['text']}" for chunk in batch])
        store.save_vectors(namespace, [(chunk["id"], vector) for chunk, vector in zip(batch, vectors)])
        indexed += len(batch)
    return {"indexed": indexed, "remaining": len(pending) - indexed}
