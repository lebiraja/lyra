"""Migration runner: v3 -> v4, idempotent, failure leaves the DB untouched (E23)."""

import shutil
import sqlite3
from pathlib import Path

import pytest

from backend.db import Database
from backend.memory.migrate import MIGRATIONS_DIR, MigrationError, discover, migrate, split_statements

TAMIL = "எனக்கு பிரியாணி ரொம்ப பிடிக்கும்"


def _tables(path: Path) -> set[str]:
    con = sqlite3.connect(path)
    try:
        return {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    finally:
        con.close()


def _versions(path: Path) -> list[int]:
    con = sqlite3.connect(path)
    try:
        return [r[0] for r in con.execute("SELECT version FROM schema_version ORDER BY version")]
    finally:
        con.close()


@pytest.fixture
def v3_db(tmp_path: Path) -> Path:
    """A database exactly as v3 left it: the baseline schema, no schema_version, real rows."""
    path = tmp_path / "data" / "lyra.db"
    path.parent.mkdir()
    con = sqlite3.connect(path)
    con.executescript((MIGRATIONS_DIR / "001_baseline.sql").read_text(encoding="utf-8"))
    con.execute("INSERT INTO sessions (id, title, persona, created_at) VALUES ('s1', 't', 'medusa', '2026-01-01T00:00:00')")
    con.execute("INSERT INTO sessions (id, title, persona, created_at) VALUES ('s2', 't', 'lyra', '2026-01-02T00:00:00')")
    rows = [
        ("s1", "user", "I work at Acme", "2026-01-01T10:00:00"),
        ("s1", "assistant", "Nice.", "2026-01-01T10:00:05"),
        ("s1", "user", TAMIL, "2026-01-01T10:01:00"),
        ("s1", "user", "பிரியாணி is the best", "2026-01-01T10:02:00"),
    ]
    con.executemany("INSERT INTO messages (session_id, role, content, created_at) VALUES (?, ?, ?, ?)", rows)
    con.execute(
        "INSERT INTO conversation_events (session_id, event_type, role, content, metadata_json, created_at)"
        " VALUES ('s1', 'message', 'user', 'I work at Acme', '{\"input_mode\": \"voice\"}', '2026-01-01T10:00:00')"
    )
    con.execute("INSERT INTO memories (persona, session_id, summary, created_at) VALUES ('medusa', 's1', 'Talked about work.', '2026-01-01T11:00:00')")
    con.commit()
    con.close()
    return path


def test_fresh_database_gets_every_migration(tmp_path):
    path = tmp_path / "new.db"
    assert migrate(path) == [1, 2, 3]
    assert _versions(path) == [1, 2, 3]
    assert {"facts", "entities", "edges", "episodes", "memory_items", "memory_jobs", "graph_outbox",
            "person_profile", "initiative_ledger", "turn_signals", "observations", "insights",
            "routines", "mood_daily", "relationship_state", "open_loops", "lyra_self",
            "audio_clips", "style_profile", "topics", "memory_vectors", "fts_memory"} <= _tables(path)
    assert not (tmp_path / "backups").exists()  # nothing to back up for an empty DB


def test_v3_database_upgrades_with_data_intact(v3_db):
    assert migrate(v3_db) == [1, 2, 3]
    con = sqlite3.connect(v3_db)
    con.row_factory = sqlite3.Row
    msgs = con.execute("SELECT * FROM messages ORDER BY id").fetchall()
    assert [m["content"] for m in msgs][:2] == ["I work at Acme", "Nice."]
    assert [m["turn_id"] for m in msgs] == [f"legacy-{m['id']}" for m in msgs]
    assert [m["lang"] for m in msgs] == ["en", "en", "ta", "mix"]
    assert msgs[0]["input_mode"] == "voice" and msgs[1]["input_mode"] is None
    assert all(m["interrupted"] == 0 and m["deleted_at"] is None for m in msgs)
    assert {r["persona"] for r in con.execute("SELECT persona FROM sessions")} == {"lyra"}
    # derived indexes were backfilled: turns and the old summary are searchable, Tamil included
    kinds = [r["kind"] for r in con.execute("SELECT kind FROM memory_items ORDER BY id")]
    assert kinds.count("turn") == 4 and kinds.count("episode") == 1
    hit = con.execute("SELECT text FROM memory_items WHERE id IN "
                      "(SELECT rowid FROM fts_memory WHERE fts_memory MATCH '\"பிரியாணி\"')").fetchall()
    assert {h["text"] for h in hit} == {TAMIL, "பிரியாணி is the best"}
    assert con.execute("SELECT summary FROM episodes").fetchone()["summary"] == "Talked about work."
    con.close()


def test_pre_migration_backup_holds_the_v3_database(v3_db):
    migrate(v3_db)
    backups = list((v3_db.parent / "backups").glob("lyra-*.db"))
    assert len(backups) == 1
    assert "schema_version" not in _tables(backups[0])
    con = sqlite3.connect(backups[0])
    assert con.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 4
    con.close()


def test_migrate_is_idempotent(v3_db):
    migrate(v3_db)
    con = sqlite3.connect(v3_db)
    before = con.execute("SELECT COUNT(*) FROM memory_items").fetchone()[0]
    con.close()
    assert migrate(v3_db) == []
    assert _versions(v3_db) == [1, 2, 3]
    con = sqlite3.connect(v3_db)
    assert con.execute("SELECT COUNT(*) FROM memory_items").fetchone()[0] == before
    con.close()
    assert len(list((v3_db.parent / "backups").glob("*.db"))) == 1  # no backup when nothing is pending


def test_002_fixture_only_runs_003(v3_db, tmp_path):
    only_two = tmp_path / "only_two"
    only_two.mkdir()
    for name in ("001_baseline.sql", "002_memory_v4.sql"):
        shutil.copy(MIGRATIONS_DIR / name, only_two / name)
    assert migrate(v3_db, migrations_dir=only_two) == [1, 2]
    assert migrate(v3_db) == [3]
    assert _versions(v3_db) == [1, 2, 3]


def _with_bad_migration(tmp_path: Path, sql: str) -> Path:
    mdir = tmp_path / "mig"
    shutil.copytree(MIGRATIONS_DIR, mdir)
    (mdir / "004_bad.sql").write_text(sql, encoding="utf-8")
    return mdir


def test_failing_migration_rolls_back_and_keeps_earlier_ones(v3_db, tmp_path):
    migrate(v3_db)
    mdir = _with_bad_migration(
        tmp_path,
        "CREATE TABLE half_done (x INTEGER);\nALTER TABLE messages ADD COLUMN zzz TEXT;\nSELECT * FROM does_not_exist;",
    )
    with pytest.raises(MigrationError, match="004_bad"):
        migrate(v3_db, migrations_dir=mdir)
    assert _versions(v3_db) == [1, 2, 3]
    assert "half_done" not in _tables(v3_db)
    con = sqlite3.connect(v3_db)
    assert "zzz" not in {r[1] for r in con.execute("PRAGMA table_info(messages)")}
    assert con.execute("SELECT COUNT(*) FROM messages").fetchone()[0] == 4
    con.close()
    assert len(list((v3_db.parent / "backups").glob("*.db"))) == 2  # the failed attempt backed up first


def test_failing_first_migration_leaves_a_v3_db_byte_identical(v3_db, tmp_path):
    mdir = tmp_path / "bad_first"
    mdir.mkdir()
    (mdir / "001_bad.sql").write_text("CREATE TABLE a (x);\nCREATE TABLE a (x);", encoding="utf-8")
    before = v3_db.read_bytes()
    with pytest.raises(MigrationError):
        migrate(v3_db, migrations_dir=mdir)
    assert v3_db.read_bytes() == before
    assert "schema_version" not in _tables(v3_db)


async def test_database_connect_aborts_on_a_failing_migration(v3_db, monkeypatch, tmp_path):
    mdir = _with_bad_migration(tmp_path, "SELECT * FROM does_not_exist;")
    import backend.db as db_module

    monkeypatch.setattr(db_module, "migrate", lambda p: migrate(p, migrations_dir=mdir))
    with pytest.raises(MigrationError):
        await Database(v3_db).connect()


async def test_database_connect_runs_the_runner(tmp_path):
    database = Database(tmp_path / "x" / "lyra.db")
    await database.connect()
    cur = await database.db.execute("SELECT MAX(version) FROM schema_version")
    assert (await cur.fetchone())[0] == 3
    await database.close()


def test_pre_persona_v3_database_is_repaired(tmp_path):
    path = tmp_path / "old.db"
    con = sqlite3.connect(path)
    con.executescript(
        "CREATE TABLE sessions (id TEXT PRIMARY KEY, title TEXT NOT NULL DEFAULT 'New conversation', created_at TEXT NOT NULL);"
        "CREATE TABLE conversation_events (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, event_type TEXT NOT NULL,"
        " role TEXT, content TEXT, created_at TEXT NOT NULL);"
        "INSERT INTO sessions (id, created_at) VALUES ('s', 'now');"
    )
    con.commit()
    con.close()
    assert migrate(path) == [1, 2, 3]
    con = sqlite3.connect(path)
    assert con.execute("SELECT persona FROM sessions").fetchone()[0] == "lyra"
    assert "emotion_label" in {r[1] for r in con.execute("PRAGMA table_info(conversation_events)")}
    con.close()


def test_backups_are_pruned_to_the_newest(tmp_path):
    path = tmp_path / "p.db"
    mdir = tmp_path / "m"
    mdir.mkdir()
    sqlite3.connect(path).execute("CREATE TABLE t (x)").connection.close()
    for i in range(1, 5):
        (mdir / f"{i:03d}_s.sql").write_text(f"CREATE TABLE t{i} (x);", encoding="utf-8")
        migrate(path, migrations_dir=mdir, keep_backups=2)
    assert len(list((tmp_path / "backups").glob("p-*.db"))) == 2


def test_split_statements_handles_triggers_and_comments():
    sql = "-- c\nCREATE TABLE a (x);\n\nCREATE TRIGGER t AFTER INSERT ON a BEGIN\n  SELECT 1;\n  SELECT 2;\nEND;\n"
    parts = split_statements(sql)
    assert len(parts) == 2 and parts[1].startswith("CREATE TRIGGER") and parts[1].endswith("END;")


def test_split_statements_rejects_truncated_sql():
    with pytest.raises(MigrationError):
        split_statements("CREATE TABLE a (x")


def test_discover_validates_names_and_gaps(tmp_path):
    (tmp_path / "001_a.sql").write_text("")
    (tmp_path / "003_c.sql").write_text("")
    with pytest.raises(MigrationError, match="gaps"):
        discover(tmp_path)
    (tmp_path / "003_c.sql").rename(tmp_path / "bad name.sql")
    with pytest.raises(MigrationError, match="bad migration file name"):
        discover(tmp_path)


async def test_message_triggers_keep_the_index_in_step(db):
    sid = await db.create_session()
    await db.add_message(sid, "user", "hello world")
    cur = await db.db.execute("SELECT id, text FROM memory_items WHERE kind = 'turn'")
    item = await cur.fetchone()
    assert item["text"] == "hello world"
    await db.db.execute("INSERT INTO memory_vectors (item_id, model, dim, embedding) VALUES (?, 'm', 1, x'00')", (item["id"],))
    await db.db.execute("UPDATE messages SET content = 'goodbye moon'")
    await db.db.commit()
    cur = await db.db.execute("SELECT text FROM memory_items WHERE id = ?", (item["id"],))
    assert (await cur.fetchone())["text"] == "goodbye moon"
    cur = await db.db.execute("SELECT COUNT(*) FROM memory_vectors")
    assert (await cur.fetchone())[0] == 0  # stale vector dropped with the edit
    cur = await db.db.execute("SELECT rowid FROM fts_memory WHERE fts_memory MATCH '\"moon\"'")
    assert len(await cur.fetchall()) == 1
    cur = await db.db.execute("SELECT rowid FROM fts_memory WHERE fts_memory MATCH '\"world\"'")
    assert await cur.fetchall() == []
