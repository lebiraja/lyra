"""Wires the memory track together. The integrator builds one `MemoryServices` in the app lifespan,
stores it on `app.state.memory`, mounts `backend.api.memory_rest.router`, and calls `start()`/`stop()`."""

from __future__ import annotations

from dataclasses import dataclass

from backend.config import MemorySettings, memory_settings
from backend.db import Database
from backend.memory.archive import ArchiveWriter
from backend.memory.audio import AudioArchive
from backend.memory.event_writer import EventWriter
from backend.memory.forget import MemoryAdmin
from backend.memory.graph import GraphProjector
from backend.memory.index import MemoryIndex
from backend.memory.interfaces import GraphWriter, UtilityLLM
from backend.memory.jobs import MemoryWorker
from backend.memory.knowledge import KnowledgeStore
from backend.memory.search import HybridSearch
from backend.memory.vectors import Embedder, VectorStore, create_vector_store


@dataclass
class MemoryServices:
    db: Database
    settings: MemorySettings
    audio: AudioArchive
    archive: ArchiveWriter
    events: EventWriter
    index: MemoryIndex
    knowledge: KnowledgeStore
    search: HybridSearch
    admin: MemoryAdmin
    worker: MemoryWorker
    projector: GraphProjector | None

    def start(self) -> None:
        self.events.start()
        self.worker.start()

    async def stop(self) -> None:
        await self.worker.stop()
        await self.events.stop()

    @property
    def health(self) -> dict[str, str]:
        """Components for `/api/health`: memory (archive writer), archive_audio, memory_worker."""
        return {"memory": self.events.health, "archive_audio": self.audio.health,
                "memory_worker": "ok" if self.worker._task is not None else "stopped"}


async def build_memory_services(
    db: Database,
    *,
    embedder: Embedder | None = None,
    vectors: VectorStore | None = None,
    llm: UtilityLLM | None = None,
    graph_writer: GraphWriter | None = None,
    settings: MemorySettings = memory_settings,
) -> MemoryServices:
    audio = AudioArchive(settings.ARCHIVE_AUDIO_DIR, enabled=settings.ARCHIVE_AUDIO, retention_days=settings.ARCHIVE_AUDIO_DAYS)
    if vectors is None and embedder is not None:
        vectors = await create_vector_store(db, embedder.dim)
    index = MemoryIndex(db, embedder, vectors)
    knowledge = KnowledgeStore(db, index)
    admin = MemoryAdmin(db, knowledge, audio)
    projector = GraphProjector(db, graph_writer) if graph_writer is not None else None
    worker = MemoryWorker(db, knowledge, index, llm, projector, settings=settings, purge=admin.purge_deleted)
    admin.jobs = worker
    archive = ArchiveWriter(db, audio)
    return MemoryServices(
        db=db, settings=settings, audio=audio, archive=archive, events=EventWriter(archive), index=index,
        knowledge=knowledge, search=HybridSearch(db, embedder, vectors, tau_days=settings.MEMORY_DECAY_TAU_DAYS),
        admin=admin, worker=worker, projector=projector,
    )
