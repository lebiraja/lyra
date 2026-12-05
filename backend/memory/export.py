"""Export (user-model 7): a zip with one JSONL file per table, plus audio/ and a README when asked.
Embeddings, indexes and job queues are derived and left out; `rebuild` recreates them."""

from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from backend.db import Database
from backend.memory.audio import AudioArchive

GROUPS: dict[str, tuple[tuple[str, str], ...]] = {
    "archive": (
        ("sessions", "SELECT * FROM sessions ORDER BY created_at"),
        ("messages", "SELECT * FROM messages WHERE deleted_at IS NULL ORDER BY id"),
        ("conversation_events", "SELECT * FROM conversation_events ORDER BY id"),
    ),
    "signals": (
        ("turn_signals", "SELECT * FROM turn_signals"),
        ("observations", "SELECT * FROM observations ORDER BY id"),
        ("perception_minutes", "SELECT * FROM perception_minutes ORDER BY minute"),
    ),
    "knowledge": (
        ("entities", "SELECT * FROM entities ORDER BY id"),
        ("edges", "SELECT * FROM edges ORDER BY id"),
        ("facts", "SELECT * FROM facts WHERE status != 'deleted' ORDER BY id"),
        ("episodes", "SELECT * FROM episodes ORDER BY id"),
        ("lyra_self", "SELECT * FROM lyra_self ORDER BY id"),
    ),
    "understanding": (
        ("insights", "SELECT * FROM insights ORDER BY id"),
        ("routines", "SELECT * FROM routines ORDER BY id"),
        ("style_profile", "SELECT * FROM style_profile ORDER BY version"),
        ("mood_daily", "SELECT * FROM mood_daily ORDER BY day"),
        ("open_loops", "SELECT * FROM open_loops ORDER BY id"),
        ("topics", "SELECT * FROM topics ORDER BY id"),
        ("relationship_state", "SELECT * FROM relationship_state"),
        ("person_profile", "SELECT * FROM person_profile ORDER BY version"),
    ),
}
DEFAULT_INCLUDE = ("archive", "signals", "knowledge", "understanding")

README = """Lyra memory export
==================
One JSON object per line in each <table>.jsonl. `messages` is the verbatim archive (the source of truth);
signals, knowledge and understanding are derived from it and can be rebuilt. Embeddings and indexes are not exported.
audio/ (when present) holds the opt-in Opus clips named by audio_clips.jsonl.
Exported at {when}.
"""


async def export_zip(db: Database, include: tuple[str, ...] = DEFAULT_INCLUDE, audio: AudioArchive | None = None) -> bytes:
    unknown = set(include) - set(GROUPS) - {"audio"}
    if unknown:
        raise ValueError(f"unknown export group(s): {sorted(unknown)}")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("README.txt", README.format(when=datetime.now(timezone.utc).isoformat()))
        for group in include:
            for table, sql in GROUPS.get(group, ()):
                cur = await db.db.execute(sql)
                lines = "".join(json.dumps(dict(row), ensure_ascii=False) + "\n" for row in await cur.fetchall())
                archive.writestr(f"{table}.jsonl", lines)
        if "audio" in include:
            cur = await db.db.execute("SELECT * FROM audio_clips ORDER BY turn_id")
            clips = [dict(r) for r in await cur.fetchall()]
            archive.writestr("audio_clips.jsonl", "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in clips))
            if audio is not None:
                for clip in clips:
                    path = Path(audio.root) / clip["path"]
                    if path.is_file():
                        archive.write(path, f"audio/{clip['path']}")
    return buffer.getvalue()
