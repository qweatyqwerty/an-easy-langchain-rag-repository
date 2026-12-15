import sqlite3


JOB_TABLES = """
    CREATE TABLE jobs (
        id TEXT PRIMARY KEY, workspace TEXT NOT NULL REFERENCES workspaces(id),
        kind TEXT NOT NULL CHECK (kind IN ('upload', 'vectors', 'turn')),
        title TEXT NOT NULL, subject TEXT, request_key TEXT,
        fingerprint TEXT NOT NULL, payload TEXT NOT NULL, attachment BLOB,
        status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'canceled')),
        result TEXT, error TEXT, attempt INTEGER NOT NULL DEFAULT 0, max_attempts INTEGER NOT NULL DEFAULT 3,
        lease_token TEXT, lease_until INTEGER,
        available_at INTEGER NOT NULL DEFAULT (unixepoch()),
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
        updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
        UNIQUE (workspace, request_key)
    );
    CREATE UNIQUE INDEX active_job_subject ON jobs(workspace, kind, subject)
        WHERE subject IS NOT NULL AND status IN ('queued', 'running');
    CREATE INDEX job_claim ON jobs(status, available_at, created_at);
    CREATE INDEX job_workspace_sort ON jobs(workspace, updated_at DESC, id);
    CREATE TABLE job_events (
        seq INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
        stage TEXT NOT NULL, details TEXT NOT NULL,
        timestamp TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
    );
    CREATE INDEX job_event_cursor ON job_events(job_id, seq);
    """


def extend_job_kinds(kinds: str) -> str:
    return """
    ALTER TABLE job_events RENAME TO prior_job_events;
    ALTER TABLE jobs RENAME TO prior_jobs;
    DROP INDEX active_job_subject;
    DROP INDEX job_claim;
    DROP INDEX job_workspace_sort;
    DROP INDEX job_event_cursor;
    """ + JOB_TABLES.replace("'upload', 'vectors', 'turn'", kinds) + """
    INSERT INTO jobs SELECT * FROM prior_jobs;
    INSERT INTO job_events SELECT * FROM prior_job_events;
    INSERT INTO sqlite_sequence(name, seq)
    SELECT 'job_events', seq FROM sqlite_sequence WHERE name = 'prior_job_events'
    AND NOT EXISTS (SELECT 1 FROM sqlite_sequence WHERE name = 'job_events');
    UPDATE sqlite_sequence SET seq = max(seq, (SELECT seq FROM sqlite_sequence WHERE name = 'prior_job_events'))
    WHERE name = 'job_events' AND EXISTS (SELECT 1 FROM sqlite_sequence WHERE name = 'prior_job_events');
    DROP TABLE prior_job_events;
    DROP TABLE prior_jobs;
    """


MIGRATIONS = (
    """
    CREATE TABLE IF NOT EXISTS documents (
        id TEXT PRIMARY KEY, workspace TEXT NOT NULL, name TEXT NOT NULL, digest TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
        UNIQUE(workspace, digest)
    );
    CREATE TABLE IF NOT EXISTS chunks (
        id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
        ordinal INTEGER NOT NULL, location TEXT NOT NULL, text TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS chunks_document ON chunks(document_id, ordinal);
    CREATE TABLE IF NOT EXISTS vectors (
        chunk_id TEXT NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
        model TEXT NOT NULL, embedding TEXT NOT NULL, PRIMARY KEY(chunk_id, model)
    );
    CREATE TABLE IF NOT EXISTS threads (
        id TEXT PRIMARY KEY, workspace TEXT NOT NULL, title TEXT NOT NULL DEFAULT '新会话',
        revision INTEGER NOT NULL DEFAULT 0
    );
    CREATE TABLE IF NOT EXISTS turns (
        thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
        revision INTEGER NOT NULL, question TEXT NOT NULL, result TEXT NOT NULL,
        PRIMARY KEY(thread_id, revision)
    );
    """,
    """
    CREATE TABLE workspaces (
        id TEXT PRIMARY KEY, name TEXT NOT NULL COLLATE NOCASE UNIQUE,
        read_only INTEGER NOT NULL DEFAULT 0 CHECK (read_only IN (0, 1)),
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
    );
    INSERT INTO workspaces(id, name, read_only) VALUES ('demo', '演示知识库', 1), ('personal', '我的知识库', 0);
    ALTER TABLE threads ADD COLUMN updated_at TEXT NOT NULL DEFAULT '';
    ALTER TABLE threads ADD COLUMN archived INTEGER NOT NULL DEFAULT 0;
    UPDATE threads SET updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE updated_at = '';
    CREATE INDEX thread_workspace_sort ON threads(workspace, archived, updated_at DESC, id);
    ALTER TABLE documents ADD COLUMN label TEXT NOT NULL DEFAULT '';
    ALTER TABLE documents ADD COLUMN category TEXT NOT NULL DEFAULT 'reference';
    ALTER TABLE documents ADD COLUMN tags TEXT NOT NULL DEFAULT '[]';
    """,
    """
    CREATE TABLE memories (
        id TEXT PRIMARY KEY, workspace TEXT NOT NULL REFERENCES workspaces(id),
        kind TEXT NOT NULL CHECK (kind IN ('fact', 'preference', 'alias')),
        title TEXT NOT NULL, slot TEXT NOT NULL, content TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('pending', 'active', 'dismissed', 'replaced')),
        revision INTEGER NOT NULL DEFAULT 1,
        source_thread TEXT REFERENCES threads(id) ON DELETE SET NULL, source_turn INTEGER,
        origin TEXT NOT NULL CHECK (origin IN ('manual', 'explicit', 'model')),
        updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
    );
    CREATE UNIQUE INDEX active_memory_slot ON memories(workspace, slot) WHERE status = 'active';
    CREATE INDEX memory_workspace_sort ON memories(workspace, status, updated_at DESC, id);
    CREATE UNIQUE INDEX memory_turn_proposal ON memories(workspace, source_thread, source_turn, slot)
        WHERE source_thread IS NOT NULL;
    CREATE TABLE memory_settings (
        workspace TEXT PRIMARY KEY REFERENCES workspaces(id),
        remember_explicit INTEGER NOT NULL DEFAULT 1,
        suggest_with_model INTEGER NOT NULL DEFAULT 0
    );
    """,
    JOB_TABLES,
    """
    ALTER TABLE documents ADD COLUMN retired INTEGER NOT NULL DEFAULT 0 CHECK (retired IN (0, 1));
    CREATE INDEX documents_workspace_state ON documents(workspace, retired, created_at);
    """,
    """
    ALTER TABLE workspaces ADD COLUMN corpus_version INTEGER NOT NULL DEFAULT 0;
    CREATE TRIGGER corpus_document_insert AFTER INSERT ON documents BEGIN
        UPDATE workspaces SET corpus_version = corpus_version + 1 WHERE id = NEW.workspace;
    END;
    CREATE TRIGGER corpus_document_remove AFTER DELETE ON documents BEGIN
        UPDATE workspaces SET corpus_version = corpus_version + 1 WHERE id = OLD.workspace;
    END;
    CREATE TRIGGER corpus_document_metadata AFTER UPDATE OF label, tags, retired ON documents
    WHEN NEW.label IS NOT OLD.label OR NEW.tags IS NOT OLD.tags OR NEW.retired IS NOT OLD.retired BEGIN
        UPDATE workspaces SET corpus_version = corpus_version + 1 WHERE id = NEW.workspace;
    END;
    CREATE TRIGGER corpus_vector_store AFTER INSERT ON vectors BEGIN
        UPDATE workspaces SET corpus_version = corpus_version + 1 WHERE id = (
            SELECT d.workspace FROM documents d JOIN chunks c ON c.document_id = d.id WHERE c.id = NEW.chunk_id
        );
    END;
    """,
    """
    CREATE TABLE incidents (
        number INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL UNIQUE,
        workspace TEXT NOT NULL REFERENCES workspaces(id),
        title TEXT NOT NULL, severity TEXT NOT NULL CHECK (severity IN ('p1','p2','p3','p4')),
        status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','investigating','monitoring','resolved')),
        owner TEXT NOT NULL DEFAULT '', impact TEXT NOT NULL DEFAULT '',
        next_update TEXT, resolution TEXT NOT NULL DEFAULT '', revision INTEGER NOT NULL DEFAULT 1,
        request_key TEXT, fingerprint TEXT,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
        updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
        UNIQUE(workspace, request_key)
    );
    CREATE INDEX incident_scope_status ON incidents(workspace, status, updated_at DESC, number DESC);
    CREATE TABLE incident_evidence (
        incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
        thread_id TEXT NOT NULL, turn_revision INTEGER NOT NULL, snapshot TEXT NOT NULL,
        PRIMARY KEY (incident_id, thread_id, turn_revision)
    );
    CREATE TABLE incident_checks (
        id TEXT PRIMARY KEY, incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
        title TEXT NOT NULL, done INTEGER NOT NULL DEFAULT 0 CHECK (done IN (0,1)),
        source TEXT
    );
    CREATE INDEX incident_checks_parent ON incident_checks(incident_id);
    CREATE TABLE incident_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT, incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
        kind TEXT NOT NULL, details TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
    );
    CREATE INDEX incident_events_parent ON incident_events(incident_id, id DESC);
    CREATE TABLE incident_publications (
        incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
        case_revision INTEGER NOT NULL, title TEXT NOT NULL, digest TEXT NOT NULL,
        document_id TEXT REFERENCES documents(id) ON DELETE SET NULL,
        owned INTEGER NOT NULL CHECK (owned IN (0,1)),
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
        PRIMARY KEY (incident_id, case_revision)
    );
    """,
    """
    CREATE TABLE vector_store_identity (id TEXT NOT NULL);
    INSERT INTO vector_store_identity VALUES (lower(hex(randomblob(16))));
    """,
    extend_job_kinds("'upload', 'vectors', 'turn', 'report', 'memory'") + """
    CREATE TABLE incident_report_versions (
        incident_id TEXT NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
        version INTEGER NOT NULL, case_revision INTEGER NOT NULL, case_title TEXT NOT NULL,
        origin TEXT NOT NULL CHECK (origin IN ('generated', 'manual')),
        sections TEXT NOT NULL, changed TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
        PRIMARY KEY (incident_id, version)
    );
    """,
    """
    CREATE TABLE memory_vectors (
        memory_id TEXT NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
        model TEXT NOT NULL, revision INTEGER NOT NULL, embedding TEXT NOT NULL,
        PRIMARY KEY (memory_id, model)
    );
    CREATE TRIGGER invalidate_memory_vectors AFTER UPDATE OF revision ON memories
    BEGIN
        DELETE FROM memory_vectors WHERE memory_id = NEW.id;
    END;
    """,
    """
    CREATE TABLE wiki_compilations (
        chunk_id TEXT PRIMARY KEY REFERENCES chunks(id) ON DELETE CASCADE,
        compiler_version INTEGER NOT NULL, facts TEXT NOT NULL
    );
    INSERT OR IGNORE INTO workspaces(id, name, read_only) VALUES ('graph-demo', '跨文档图谱演示', 1);
    """,
    extend_job_kinds("'upload', 'vectors', 'turn', 'report', 'memory', 'wiki'") + """
    CREATE TABLE wiki_model_settings (
        workspace TEXT PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
        automatic INTEGER NOT NULL CHECK(automatic IN (0, 1))
    );
    CREATE TABLE wiki_model_sources (
        chunk_id TEXT PRIMARY KEY REFERENCES chunks(id) ON DELETE CASCADE,
        compiler TEXT NOT NULL,
        facts TEXT NOT NULL
    );
    CREATE TABLE wiki_topic_pages (
        workspace TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
        topic_id TEXT NOT NULL,
        revision INTEGER NOT NULL,
        fingerprint TEXT NOT NULL,
        points TEXT NOT NULL,
        updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
        PRIMARY KEY(workspace, topic_id)
    );
    """,
    """
    ALTER TABLE wiki_model_sources ADD COLUMN relations TEXT NOT NULL DEFAULT '[]';
    ALTER TABLE threads ADD COLUMN customer TEXT NOT NULL DEFAULT '';
    ALTER TABLE memories ADD COLUMN customer TEXT NOT NULL DEFAULT '';
    DROP INDEX active_memory_slot;
    CREATE UNIQUE INDEX active_memory_slot ON memories(workspace, customer, slot) WHERE status = 'active';
    CREATE INDEX customer_memory ON memories(workspace, customer, status, updated_at DESC);
    CREATE INDEX customer_threads ON threads(workspace, customer, archived, updated_at DESC);
    """,
)


def migrate(connection: sqlite3.Connection) -> None:
    connection.execute("BEGIN IMMEDIATE")
    revision = connection.execute("PRAGMA user_version").fetchone()[0]
    if revision > len(MIGRATIONS):
        raise RuntimeError("数据库来自更新版本的 轻答。")
    for number, migration in enumerate(MIGRATIONS[revision:], start=revision + 1):
        # executescript would commit the migration lock before running its statements.
        statement = ""
        for line in migration.splitlines(keepends=True):
            statement += line
            if sqlite3.complete_statement(statement):
                connection.execute(statement)
                statement = ""
        connection.execute(f"PRAGMA user_version = {number}")
