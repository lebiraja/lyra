"""Opt-in audio archive (D-48, user-model 2.3). Off by default: when off, nothing is written.

Opus bytes arrive already encoded (the integrator owns the encoder). Files live only under
`<root>/YYYY/MM/<turn_id>.opus`.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from pydantic import BaseModel

from backend.db import Database

logger = logging.getLogger(__name__)

_TURN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


class AudioClip(BaseModel):
    turn_id: str
    path: str  # relative to the archive root
    duration_s: float | None
    sha256: str


class AudioArchive:
    def __init__(self, root: Path, *, enabled: bool = False, retention_days: int = 365) -> None:
        self.root = root
        self.enabled = enabled
        self.retention_days = retention_days
        self.degraded = False  # E31

    @property
    def health(self) -> str:
        if not self.enabled:
            return "off"
        return "degraded" if self.degraded else "ok"

    async def store(
        self,
        turn_id: str,
        opus: bytes,
        *,
        duration_s: float | None = None,
        at: datetime | None = None,
    ) -> AudioClip | None:
        """Write one clip; returns None when the archive is off or the write failed (E31)."""
        if not self.enabled:
            return None
        if not _TURN_ID_RE.match(turn_id):
            raise ValueError(f"unsafe turn id for an audio path: {turn_id!r}")
        when = at or datetime.now(timezone.utc)
        relative = Path(f"{when:%Y}") / f"{when:%m}" / f"{turn_id}.opus"
        try:
            await asyncio.to_thread(self._write, self.root / relative, opus)
        except OSError:
            logger.warning("audio clip for %s not saved", turn_id, exc_info=True)
            self.degraded = True
            return None
        self.degraded = False
        return AudioClip(
            turn_id=turn_id,
            path=str(relative),
            duration_s=duration_s,
            sha256=hashlib.sha256(opus).hexdigest(),
        )

    @staticmethod
    def _write(path: Path, data: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    async def delete(self, db: Database, turn_id: str) -> bool:
        """Remove a clip's file and row (turn deletion, retention)."""
        async with db.transaction() as con:
            cur = await con.execute("SELECT path FROM audio_clips WHERE turn_id = ?", (turn_id,))
            row = await cur.fetchone()
            if row is None:
                return False
            await con.execute("DELETE FROM audio_clips WHERE turn_id = ?", (turn_id,))
        (self.root / row["path"]).unlink(missing_ok=True)
        return True

    async def purge_expired(self, db: Database, now: datetime | None = None) -> int:
        """Nightly retention: drop clips older than `retention_days` (0 keeps them forever)."""
        if self.retention_days <= 0:
            return 0
        cutoff = ((now or datetime.now(timezone.utc)) - timedelta(days=self.retention_days)).isoformat()
        cur = await db.db.execute("SELECT turn_id FROM audio_clips WHERE created_at < ?", (cutoff,))
        turn_ids = [r["turn_id"] for r in await cur.fetchall()]
        for turn_id in turn_ids:
            await self.delete(db, turn_id)
        return len(turn_ids)

    async def wipe(self) -> None:
        """Forget everything: delete the whole audio tree."""
        import shutil

        await asyncio.to_thread(shutil.rmtree, self.root, True)
