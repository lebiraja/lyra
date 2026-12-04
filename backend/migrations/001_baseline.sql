-- v3 schema, as shipped. IF NOT EXISTS so an existing v3 database adopts it unchanged.
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT 'New conversation',
    persona TEXT NOT NULL DEFAULT 'lyra',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);

CREATE TABLE IF NOT EXISTS conversation_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    role TEXT CHECK (role IN ('user', 'assistant')),
    content TEXT,
    message_type TEXT,
    language TEXT,
    emotion_label TEXT,
    emotion_confidence REAL,
    metadata_json TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_conversation_events_session
    ON conversation_events(session_id, id);

CREATE TABLE IF NOT EXISTS memory_artifacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT REFERENCES sessions(id) ON DELETE CASCADE,
    artifact_type TEXT NOT NULL,
    content TEXT NOT NULL,
    canonical_key TEXT,
    confidence REAL NOT NULL DEFAULT 0.5,
    provenance_event_id INTEGER REFERENCES conversation_events(id) ON DELETE SET NULL,
    metadata_json TEXT,
    valid_from TEXT NOT NULL,
    valid_to TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memory_artifacts_session
    ON memory_artifacts(session_id, id);
CREATE INDEX IF NOT EXISTS idx_memory_artifacts_key
    ON memory_artifacts(canonical_key, id);
CREATE INDEX IF NOT EXISTS idx_memory_artifacts_status
    ON memory_artifacts(status, valid_to);

-- Rolling per-conversation summaries for personas with cross-session memory (Lyra).
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    persona TEXT NOT NULL,
    session_id TEXT,
    summary TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memories_persona ON memories(persona, id);
