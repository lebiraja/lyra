"""Forward-only SQL migrations (plan 11.2).

`backend/migrations/NNN_name.sql` files run in order, one transaction each, and are recorded
in `schema_version`. The database file is copied to `backups/` first. A failing migration
rolls back, leaves earlier ones applied and raises `MigrationError` (E23: abort startup).
"""

from __future__ import annotations

import logging
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"
_NAME_RE = re.compile(r"^(\d{3})_[a-z0-9_]+\.sql$")


class MigrationError(RuntimeError):
    pass


def split_statements(sql: str) -> list[str]:
    """Split a script on statement boundaries (triggers keep their inner semicolons)."""
    statements: list[str] = []
    buffer = ""
    for line in sql.splitlines(keepends=True):
        if not buffer and (not line.strip() or line.lstrip().startswith("--")):
            continue
        buffer += line
        if sqlite3.complete_statement(buffer):
            statements.append(buffer.strip())
            buffer = ""
    if buffer.strip():
        raise MigrationError(f"incomplete SQL statement: {buffer.strip()[:80]!r}")
    return statements


def discover(migrations_dir: Path = MIGRATIONS_DIR) -> list[tuple[int, Path]]:
    found: list[tuple[int, Path]] = []
    for path in sorted(migrations_dir.glob("*.sql")):
        match = _NAME_RE.match(path.name)
        if match is None:
            raise MigrationError(f"bad migration file name: {path.name}")
        found.append((int(match.group(1)), path))
    versions = [version for version, _ in found]
    if versions != list(range(1, len(versions) + 1)):
        raise MigrationError(f"migration numbers must run 1..N without gaps: {versions}")
    return found


def _applied_versions(con: sqlite3.Connection) -> set[int]:
    has_table = con.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_version'"
    ).fetchone()
    if not has_table:
        return set()
    return {row[0] for row in con.execute("SELECT version FROM schema_version")}


def _backup(path: Path, backup_dir: Path, keep: int) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    target = backup_dir / f"{path.stem}-{stamp}.db"
    source = sqlite3.connect(path)
    destination = sqlite3.connect(target)
    try:
        source.backup(destination)
    finally:
        destination.close()
        source.close()
    for old in sorted(backup_dir.glob(f"{path.stem}-*.db"))[:-keep]:
        old.unlink()
    return target


def _repair_pre_persona_v3(con: sqlite3.Connection) -> None:
    """v3 DBs from the first releases lack columns the baseline schema assumes."""
    additions = {
        "sessions": {"persona": "TEXT NOT NULL DEFAULT 'lyra'"},
        "conversation_events": {
            "message_type": "TEXT",
            "language": "TEXT",
            "emotion_label": "TEXT",
            "emotion_confidence": "REAL",
            "metadata_json": "TEXT",
        },
    }
    for table, columns in additions.items():
        existing = {row[1] for row in con.execute(f"PRAGMA table_info({table})")}
        if not existing:
            continue
        for name, ddl in columns.items():
            if name not in existing:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


def migrate(
    path: Path,
    *,
    migrations_dir: Path = MIGRATIONS_DIR,
    backup_dir: Path | None = None,
    keep_backups: int = 5,
) -> list[int]:
    """Apply pending migrations to the SQLite file at `path`; returns the versions applied."""
    migrations = discover(migrations_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, isolation_level=None)
    try:
        applied = _applied_versions(con)
        pending = [(v, p) for v, p in migrations if v not in applied]
        if not pending:
            return []
        if path.stat().st_size > 0:
            backup = _backup(path, backup_dir or path.parent / "backups", keep_backups)
            logger.info("migration backup written to %s", backup)
        done: list[int] = []
        for version, sql_path in pending:
            try:
                statements = split_statements(sql_path.read_text(encoding="utf-8"))
                con.execute("BEGIN")
                con.execute(
                    "CREATE TABLE IF NOT EXISTS schema_version "
                    "(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
                )
                if version == 1:
                    _repair_pre_persona_v3(con)
                for statement in statements:
                    con.execute(statement)
                con.execute(
                    "INSERT INTO schema_version (version, applied_at) VALUES (?, ?)",
                    (version, datetime.now(timezone.utc).isoformat()),
                )
                con.execute("COMMIT")
            except Exception as exc:
                if con.in_transaction:
                    con.execute("ROLLBACK")
                raise MigrationError(f"migration {sql_path.name} failed: {exc}") from exc
            done.append(version)
            logger.info("applied migration %s", sql_path.name)
        return done
    finally:
        con.close()
