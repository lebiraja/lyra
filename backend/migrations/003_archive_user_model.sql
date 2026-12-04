-- Total-recall archive and user model (user-model.md 3). The archive is the source of truth.

ALTER TABLE messages ADD COLUMN turn_id TEXT;
ALTER TABLE messages ADD COLUMN lang TEXT;
ALTER TABLE messages ADD COLUMN lang_ratio REAL;
ALTER TABLE messages ADD COLUMN input_mode TEXT;
ALTER TABLE messages ADD COLUMN started_at TEXT;
ALTER TABLE messages ADD COLUMN ended_at TEXT;
ALTER TABLE messages ADD COLUMN spoken_text TEXT;
ALTER TABLE messages ADD COLUMN interrupted INTEGER NOT NULL DEFAULT 0;
ALTER TABLE messages ADD COLUMN route TEXT;
ALTER TABLE messages ADD COLUMN importance INTEGER;
ALTER TABLE messages ADD COLUMN edited_at TEXT;
ALTER TABLE messages ADD COLUMN deleted_at TEXT;

-- Backfill v3 rows: legacy turn ids, language from the script, input mode where an event knows it.
UPDATE messages SET turn_id = 'legacy-' || id;
UPDATE messages SET lang = CASE
    WHEN content GLOB '*[஀-௿]*' AND content GLOB '*[A-Za-z]*' THEN 'mix'
    WHEN content GLOB '*[஀-௿]*' THEN 'ta'
    ELSE 'en' END;
UPDATE messages SET input_mode = (
    SELECT json_extract(e.metadata_json, '$.input_mode') FROM conversation_events e
    WHERE e.session_id = messages.session_id AND e.event_type = 'message'
      AND e.role = messages.role AND e.created_at = messages.created_at
      AND e.content = messages.content LIMIT 1);
UPDATE sessions SET persona = 'lyra' WHERE persona = 'medusa';

CREATE UNIQUE INDEX idx_messages_turn ON messages(turn_id, role);
CREATE INDEX idx_messages_session_time ON messages(session_id, created_at);

-- Archive turns are searchable (fts immediately, vectors lazily by the MemoryWorker).
INSERT INTO memory_items (kind, ref_id, text, lang, occurred_at, created_at)
    SELECT 'turn', id, content, lang, created_at, created_at FROM messages;
CREATE TRIGGER messages_memory_ai AFTER INSERT ON messages BEGIN
    INSERT INTO memory_items (kind, ref_id, text, lang, occurred_at, created_at)
    VALUES ('turn', new.id, new.content, new.lang, new.created_at, new.created_at);
END;
CREATE TRIGGER messages_memory_au AFTER UPDATE OF content ON messages
WHEN new.content IS NOT old.content BEGIN
    UPDATE memory_items SET text = new.content WHERE kind = 'turn' AND ref_id = new.id;
END;

CREATE TABLE turn_signals (
    turn_id TEXT PRIMARY KEY,
    voice_emotion_json TEXT,
    valence REAL,
    arousal REAL,
    speech_rate_wpm REAL,
    pause_ratio REAL,
    face_affect_json TEXT,
    attention REAL,
    present REAL,
    scene_note_id INTEGER,
    created_at TEXT NOT NULL
);

CREATE TABLE observations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT,
    at TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('scene', 'event')),
    text TEXT NOT NULL,
    json TEXT
);
CREATE INDEX idx_observations_session ON observations(session_id, at);

CREATE TABLE audio_clips (
    turn_id TEXT PRIMARY KEY,
    path TEXT NOT NULL,
    duration_s REAL,
    sha256 TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE lyra_self (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    statement TEXT NOT NULL,
    topic TEXT,
    said_at TEXT NOT NULL,
    turn_id TEXT,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'retracted'))
);

CREATE TABLE insights (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL CHECK (kind IN ('pattern', 'change', 'strength', 'worry', 'social', 'weekly')),
    text TEXT NOT NULL,
    evidence_json TEXT NOT NULL DEFAULT '[]',
    confidence REAL NOT NULL DEFAULT 0.5,
    period_from TEXT,
    period_to TEXT,
    version INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'dismissed', 'superseded')),
    created_at TEXT NOT NULL
);
CREATE INDEX idx_insights_status ON insights(status, kind);

CREATE TABLE routines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    schedule_json TEXT NOT NULL DEFAULT '{}',
    evidence_json TEXT NOT NULL DEFAULT '[]',
    confidence REAL NOT NULL DEFAULT 0.5,
    valid_from TEXT,
    valid_to TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE style_profile (
    version INTEGER PRIMARY KEY,
    json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE mood_daily (
    day TEXT PRIMARY KEY,
    valence REAL,
    arousal REAL,
    label TEXT,
    n_turns INTEGER,
    talk_minutes REAL,
    present_minutes REAL,
    notes TEXT
);

CREATE TABLE open_loops (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('event', 'plan', 'worry', 'question', 'promise')),
    due_at TEXT,
    entity_ids_json TEXT NOT NULL DEFAULT '[]',
    source_turn_id TEXT,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'followed_up', 'closed', 'dropped')),
    followups INTEGER NOT NULL DEFAULT 0,
    last_followup_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_open_loops_status_due ON open_loops(status, due_at);

CREATE TABLE topics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    label TEXT NOT NULL,
    entity_ids_json TEXT NOT NULL DEFAULT '[]',
    first_seen TEXT,
    last_seen TEXT,
    turn_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE relationship_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    familiarity INTEGER NOT NULL DEFAULT 0,
    days_known INTEGER NOT NULL DEFAULT 0,
    sessions INTEGER NOT NULL DEFAULT 0,
    disclosure_depth REAL NOT NULL DEFAULT 0,
    nickname TEXT,
    updated_at TEXT
);
