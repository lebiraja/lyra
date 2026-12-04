-- Memory v4 knowledge layer (plan 11.1). Every derived row carries evidence turn ids.
-- Deviations from the plan text: edges and memory_vectors are explicit tables, and
-- patterns is dropped (insights and routines in 003 replace it).

CREATE TABLE entities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    type TEXT NOT NULL CHECK (type IN ('person', 'place', 'org', 'thing', 'event')),
    aliases_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX idx_entities_key ON entities(name_key, type);

CREATE TABLE facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical_key TEXT NOT NULL,
    subject_id INTEGER REFERENCES entities(id),
    predicate TEXT NOT NULL,
    object TEXT NOT NULL,
    object_id INTEGER REFERENCES entities(id),
    confidence REAL NOT NULL DEFAULT 0.5,
    confirmations INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'superseded', 'deleted')),
    valid_from TEXT,
    valid_to TEXT,
    recorded_at TEXT NOT NULL,
    source_event_id INTEGER,
    source_turn_id TEXT,
    evidence_json TEXT NOT NULL DEFAULT '[]',
    session_id TEXT,
    lang TEXT
);
CREATE INDEX idx_facts_key ON facts(canonical_key, status);
CREATE INDEX idx_facts_subject ON facts(subject_id);

CREATE TABLE edges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    src_id INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    dst_id INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    relation TEXT NOT NULL,
    fact_id INTEGER REFERENCES facts(id) ON DELETE CASCADE,
    valid_from TEXT,
    valid_to TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_edges_src ON edges(src_id);
CREATE INDEX idx_edges_dst ON edges(dst_id);

CREATE TABLE episodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT,
    started_at TEXT,
    ended_at TEXT,
    summary TEXT NOT NULL,
    mood TEXT,
    lang TEXT,
    people_json TEXT NOT NULL DEFAULT '[]',
    topics_json TEXT NOT NULL DEFAULT '[]',
    evidence_json TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX idx_episodes_session ON episodes(session_id);

CREATE TABLE perception_minutes (
    minute TEXT PRIMARY KEY,
    present REAL,
    attention REAL,
    tired INTEGER,
    smile REAL,
    affect_json TEXT,
    slouch REAL
);

CREATE TABLE person_profile (
    version INTEGER PRIMARY KEY,
    text TEXT NOT NULL,
    created_at TEXT NOT NULL,
    source_fact_ids_json TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE memory_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    dedupe_key TEXT,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'running', 'done', 'dead')),
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX idx_memory_jobs_status ON memory_jobs(status, created_at);
CREATE UNIQUE INDEX idx_memory_jobs_dedupe ON memory_jobs(dedupe_key)
    WHERE dedupe_key IS NOT NULL AND status IN ('pending', 'running');

CREATE TABLE graph_outbox (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    op TEXT NOT NULL,
    entity TEXT NOT NULL,
    row_id INTEGER NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    done_at TEXT
);
CREATE INDEX idx_graph_outbox_done ON graph_outbox(done_at);

CREATE TABLE initiative_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    attention_key TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 0,
    delivered_at TEXT NOT NULL,
    turn_id TEXT
);
CREATE INDEX idx_initiative_ledger_key ON initiative_ledger(attention_key, delivered_at);

CREATE TABLE memory_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL CHECK (kind IN ('fact', 'episode', 'pattern', 'turn', 'insight')),
    ref_id INTEGER NOT NULL,
    text TEXT NOT NULL,
    lang TEXT,
    occurred_at TEXT,
    created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX idx_memory_items_ref ON memory_items(kind, ref_id);

-- Embeddings live here as float32 blobs; sqlite-vec (when installed) mirrors them for search.
CREATE TABLE memory_vectors (
    item_id INTEGER PRIMARY KEY REFERENCES memory_items(id) ON DELETE CASCADE,
    model TEXT NOT NULL,
    dim INTEGER NOT NULL,
    embedding BLOB NOT NULL
);

CREATE VIRTUAL TABLE fts_memory USING fts5(
    text, tokenize = 'trigram', content = 'memory_items', content_rowid = 'id'
);
CREATE TRIGGER memory_items_ai AFTER INSERT ON memory_items BEGIN
    INSERT INTO fts_memory(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER memory_items_ad AFTER DELETE ON memory_items BEGIN
    INSERT INTO fts_memory(fts_memory, rowid, text) VALUES ('delete', old.id, old.text);
END;
CREATE TRIGGER memory_items_au AFTER UPDATE OF text ON memory_items
WHEN new.text IS NOT old.text BEGIN
    INSERT INTO fts_memory(fts_memory, rowid, text) VALUES ('delete', old.id, old.text);
    INSERT INTO fts_memory(rowid, text) VALUES (new.id, new.text);
    DELETE FROM memory_vectors WHERE item_id = old.id;
END;

-- v3 per-session summaries become episodes so the profile job can read them.
INSERT INTO episodes (session_id, started_at, ended_at, summary)
    SELECT session_id, created_at, created_at, summary FROM memories;
INSERT INTO memory_items (kind, ref_id, text, occurred_at, created_at)
    SELECT 'episode', id, summary, ended_at, ended_at FROM episodes;
