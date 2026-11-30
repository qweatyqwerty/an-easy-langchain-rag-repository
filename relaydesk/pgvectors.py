"""Optional pgvector projection of active SQLite embeddings."""

from dataclasses import dataclass
from hashlib import sha256
import json
import logging
from threading import Lock
from time import monotonic
from typing import TYPE_CHECKING

import numpy as np
from pgvector import Vector
from pgvector.psycopg import register_vector
from psycopg import Error, errors, sql
from psycopg_pool import ConnectionPool

from .retrieval import MIN_SIMILARITY, VectorGroup

if TYPE_CHECKING:
    from psycopg import Connection

LOG = logging.getLogger(__name__)
MAX_HNSW_DIMENSIONS = 2000
EF_SEARCH = 100


@dataclass(frozen=True)
class Projection:
    table: str
    lock_key: int
    revision: int
    fingerprint: bytes
    group: VectorGroup


class PgSnapshot:
    def __init__(self, database: "PgVector", projections: dict[int, Projection]):
        self.database = database
        self.projections = projections


class PgVector:
    def __init__(self, dsn: str):
        self.lock = Lock()
        self.retry_after = 0.0
        self.pool = ConnectionPool(
            dsn, min_size=0, max_size=4, timeout=2, reconnect_timeout=5,
            kwargs={"autocommit": True, "connect_timeout": 2,
                    "options": f"-c statement_timeout=2000 -c hnsw.ef_search={EF_SEARCH} "
                               "-c hnsw.iterative_scan=strict_order"},
            configure=register_vector,
            open=True,
        )

    def close(self):
        self.pool.close()

    def snapshot(self, scope: tuple[str, ...], revision: int, groups: dict[int, VectorGroup]) -> PgSnapshot:
        projections = {}
        for dimensions, group in groups.items():
            if not 1 <= dimensions <= MAX_HNSW_DIMENSIONS:
                continue
            name = sha256(json.dumps([*scope, dimensions]).encode()).digest()
            fingerprint = sha256(json.dumps(group.ids).encode())
            fingerprint.update(memoryview(group.matrix).cast("B"))
            projections[dimensions] = Projection(
                "relaydesk_vec_" + name.hex()[:32], int.from_bytes(name[:8], "big", signed=True),
                revision, fingerprint.digest(), group,
            )
        return PgSnapshot(self, projections)

    def nearest(self, projection: Projection, queries: np.ndarray, limit: int) -> list[list[str]] | None:
        with self.lock:
            if monotonic() < self.retry_after:
                return None
        params = self.parameters(projection, queries, limit)
        statement = self.statement(projection)
        try:
            with self.pool.connection() as conn:
                try:
                    rows = conn.execute(statement, params).fetchall()
                except errors.UndefinedTable:
                    rows = []
                if not rows and self.refresh(conn, projection):
                    rows = conn.execute(statement, params).fetchall()
        except Error as exc:
            with self.lock:
                if monotonic() >= self.retry_after:
                    LOG.warning("pgvector unavailable (%s), using local exact search", type(exc).__name__)
                self.retry_after = monotonic() + 10
            return None
        if len(rows) != len(queries):
            return None
        return [row[0] for row in rows]

    @staticmethod
    def statement(projection: Projection):
        # The manifest and candidates share one MVCC snapshot. The inner ORDER BY
        # matches the HNSW operator class. Thresholding happens after the ANN scan.
        return sql.SQL("""
            SELECT ARRAY(
                SELECT hit.id FROM (
                    SELECT id, embedding <#> query.embedding AS distance
                    FROM {table} WHERE embedding IS NOT NULL
                    ORDER BY distance LIMIT %s
                ) hit
                WHERE hit.distance <= %s
                ORDER BY hit.distance, hit.id
            ) AS ids
            FROM unnest(%s::vector[]) WITH ORDINALITY AS query(embedding, position)
            WHERE EXISTS (
                SELECT 1 FROM {table} WHERE id = '' AND fingerprint = %s
            )
            ORDER BY query.position
        """).format(table=sql.Identifier(projection.table))

    @staticmethod
    def parameters(projection: Projection, queries: np.ndarray, limit: int):
        return limit, -MIN_SIMILARITY, [Vector(row) for row in queries], projection.fingerprint

    @staticmethod
    def refresh(conn: "Connection", projection: Projection) -> bool:
        table = sql.Identifier(projection.table)
        dimensions = sql.Literal(projection.group.matrix.shape[1])
        with conn.transaction():
            conn.execute("SET LOCAL statement_timeout = '120s'")
            # Readers use NumPy while another process publishes the same scope.
            locked = conn.execute("SELECT pg_try_advisory_xact_lock(%s)", (projection.lock_key,)).fetchone()[0]
            if not locked:
                return False
            conn.execute(sql.SQL("""
                CREATE TABLE IF NOT EXISTS {} (
                    id text PRIMARY KEY, embedding vector({}), revision bigint, fingerprint bytea
                )
            """).format(table, dimensions))
            current = conn.execute(sql.SQL("SELECT revision, fingerprint FROM {} WHERE id = ''").format(table)).fetchone()
            if current and current[0] > projection.revision:
                return current[1] == projection.fingerprint
            if current and current[1] == projection.fingerprint:
                return True
            destination = table
            if current:
                # Avoid rewriting unchanged graph nodes during corpus updates.
                destination = sql.Identifier("relaydesk_vector_stage")
                conn.execute(sql.SQL("CREATE TEMP TABLE {} (id text PRIMARY KEY, embedding vector({})) ON COMMIT DROP")
                             .format(destination, dimensions))
            with conn.cursor().copy(sql.SQL("COPY {} (id, embedding) FROM STDIN (FORMAT BINARY)").format(
                    destination)) as copy:
                copy.set_types(["text", "vector"])
                for chunk_id, vector in zip(projection.group.ids, projection.group.matrix):
                    copy.write_row((chunk_id, Vector(vector)))
            if current:
                conn.execute(sql.SQL("""
                    DELETE FROM {table} AS live WHERE live.id <> ''
                      AND NOT EXISTS (SELECT 1 FROM {stage} WHERE id = live.id)
                """).format(table=table, stage=destination))
                conn.execute(sql.SQL("""
                    INSERT INTO {table} AS live (id, embedding) SELECT id, embedding FROM {stage}
                    ON CONFLICT (id) DO UPDATE SET embedding = EXCLUDED.embedding
                    WHERE live.embedding IS DISTINCT FROM EXCLUDED.embedding
                """).format(table=table, stage=destination))
            else:
                conn.execute(sql.SQL("CREATE INDEX IF NOT EXISTS {} ON {} USING hnsw (embedding vector_ip_ops)").format(
                    sql.Identifier(projection.table + "_hnsw"), table))
            conn.execute(sql.SQL("""
                INSERT INTO {} (id, revision, fingerprint) VALUES ('', %s, %s)
                ON CONFLICT (id) DO UPDATE SET revision = EXCLUDED.revision, fingerprint = EXCLUDED.fingerprint
            """).format(table), (projection.revision, projection.fingerprint))
            conn.execute(sql.SQL("ANALYZE {}").format(table))
        return True
