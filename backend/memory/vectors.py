"""Embeddings and the vector store (plan 11.1, 11.4).

`EmbeddingGemmaEmbedder` imports sentence-transformers lazily. `HashingEmbedder` is the
deterministic model-free embedder used in tests and as the E20 fallback. The store keeps
float32 blobs in `memory_vectors` and searches them with numpy; when `sqlite_vec` is
importable, `SqliteVecStore` adds an ANN index on top of the same table.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import Callable, Sequence
from typing import Any, Protocol

import numpy as np
from pydantic import BaseModel

from backend.db import Database
from backend.memory.text import tokenize

logger = logging.getLogger(__name__)

# One place that says which memory_items a query may see (deleted/superseded rows never surface).
VISIBLE_SQL = """(
    mi.kind IN ('episode', 'pattern')
    OR (mi.kind = 'fact' AND EXISTS (
        SELECT 1 FROM facts f WHERE f.id = mi.ref_id AND f.status = 'active' AND f.valid_to IS NULL))
    OR (mi.kind = 'turn' AND EXISTS (
        SELECT 1 FROM messages m WHERE m.id = mi.ref_id AND m.deleted_at IS NULL))
    OR (mi.kind = 'insight' AND EXISTS (
        SELECT 1 FROM insights i WHERE i.id = mi.ref_id AND i.status = 'active'))
)"""


class ItemFilter(BaseModel):
    kinds: tuple[str, ...] | None = None
    date_from: str | None = None
    date_to: str | None = None
    lang: str | None = None

    def sql(self) -> tuple[str, list[Any]]:
        clauses, params = [VISIBLE_SQL], []
        if self.kinds:
            clauses.append(f"mi.kind IN ({','.join('?' * len(self.kinds))})")
            params += list(self.kinds)
        if self.date_from:
            clauses.append("mi.occurred_at >= ?")
            params.append(self.date_from)
        if self.date_to:
            clauses.append("mi.occurred_at <= ?")
            params.append(self.date_to)
        if self.lang:
            clauses.append("mi.lang = ?")
            params.append(self.lang)
        return " AND ".join(clauses), params


class Embedder(Protocol):
    model: str
    dim: int

    async def embed(self, texts: Sequence[str], *, query: bool = False) -> np.ndarray:
        """Unit-length float32 vectors, shape (len(texts), dim)."""
        ...


def _unit(matrix: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    return (matrix / np.where(norms == 0, 1.0, norms)).astype(np.float32)


class EmbeddingGemmaEmbedder:
    """EmbeddingGemma-300M via sentence-transformers, loaded on first use (CPU)."""

    def __init__(
        self,
        model: str = "google/embeddinggemma-300m",
        dim: int = 768,
        *,
        loader: Callable[[str], Any] | None = None,
    ) -> None:
        self.model = model
        self.dim = dim
        self._loader = loader
        self._st: Any | None = None

    def _load(self) -> Any:
        if self._loader is not None:
            return self._loader(self.model)
        from sentence_transformers import SentenceTransformer  # heavy: imported lazily

        return SentenceTransformer(self.model, device="cpu")

    def _encode(self, texts: list[str], query: bool) -> np.ndarray:
        if self._st is None:
            self._st = self._load()
        if hasattr(self._st, "encode_query"):
            encode = self._st.encode_query if query else self._st.encode_document
        else:  # sentence-transformers < 5: e5-style models want explicit prefixes
            prefix = "query: " if query else "passage: "
            texts = [prefix + t for t in texts]
            encode = self._st.encode
        vectors = np.asarray(encode(texts), dtype=np.float32)[:, : self.dim]  # Matryoshka truncation
        return _unit(vectors)

    async def embed(self, texts: Sequence[str], *, query: bool = False) -> np.ndarray:
        return await asyncio.to_thread(self._encode, list(texts), query)


class HashingEmbedder:
    """Deterministic bag-of-tokens embedder. `concepts` maps tokens to a shared axis, which lets
    tests express cross-lingual equivalence (biryani == பிரியாணி) without a model."""

    def __init__(self, dim: int = 64, concepts: dict[str, str] | None = None) -> None:
        self.model = f"hashing-{dim}"
        self.dim = dim
        self.concepts = concepts or {}

    def _axis(self, token: str) -> int:
        key = self.concepts.get(token, token)
        return int.from_bytes(hashlib.md5(key.encode("utf-8")).digest()[:4], "big") % self.dim

    async def embed(self, texts: Sequence[str], *, query: bool = False) -> np.ndarray:
        matrix = np.zeros((len(texts), self.dim), dtype=np.float32)
        for row, text in enumerate(texts):
            for token in tokenize(text):
                matrix[row, self._axis(token)] += 1.0
        return _unit(matrix)


class VectorStore(Protocol):
    async def upsert(self, item_id: int, vector: np.ndarray, model: str) -> None: ...
    async def search(
        self, query: np.ndarray, k: int, flt: ItemFilter | None = None
    ) -> list[tuple[int, float]]: ...


class BruteForceVectorStore:
    """Cosine search over every stored vector with numpy. Fine for tens of thousands of items."""

    def __init__(self, db: Database) -> None:
        self.db = db

    async def upsert(self, item_id: int, vector: np.ndarray, model: str) -> None:
        vector = np.asarray(vector, dtype=np.float32)
        async with self.db.transaction() as con:
            await con.execute(
                "INSERT OR REPLACE INTO memory_vectors (item_id, model, dim, embedding) VALUES (?, ?, ?, ?)",
                (item_id, model, int(vector.shape[0]), vector.tobytes()),
            )

    async def search(
        self, query: np.ndarray, k: int, flt: ItemFilter | None = None
    ) -> list[tuple[int, float]]:
        clause, params = (flt or ItemFilter()).sql()
        cur = await self.db.db.execute(
            f"""SELECT v.item_id, v.embedding FROM memory_vectors v
                JOIN memory_items mi ON mi.id = v.item_id
                WHERE v.dim = ? AND {clause}""",
            (int(query.shape[0]), *params),
        )
        rows = await cur.fetchall()
        if not rows:
            return []
        matrix = np.vstack([np.frombuffer(r["embedding"], dtype=np.float32) for r in rows])
        scores = matrix @ np.asarray(query, dtype=np.float32)
        order = np.argsort(-scores)[:k]
        return [(int(rows[i]["item_id"]), float(scores[i])) for i in order]


class SqliteVecStore(BruteForceVectorStore):
    """Adds a sqlite-vec `vec0` index mirroring `memory_vectors`. Needs the `sqlite-vec` package."""

    def __init__(self, db: Database, dim: int) -> None:
        super().__init__(db)
        self.dim = dim

    async def enable(self) -> None:
        import sqlite_vec  # heavy/optional: imported lazily

        await self.db.db.enable_load_extension(True)
        await self.db.db.load_extension(sqlite_vec.loadable_path())
        await self.db.db.enable_load_extension(False)
        await self.db.db.execute(
            f"CREATE VIRTUAL TABLE IF NOT EXISTS vec_memory USING vec0(embedding float[{self.dim}])"
        )
        await self.db.db.execute(
            "INSERT OR IGNORE INTO vec_memory(rowid, embedding) SELECT item_id, embedding FROM memory_vectors"
        )
        await self.db.db.commit()

    async def upsert(self, item_id: int, vector: np.ndarray, model: str) -> None:
        await super().upsert(item_id, vector, model)
        blob = np.asarray(vector, dtype=np.float32).tobytes()
        async with self.db.transaction() as con:
            await con.execute("DELETE FROM vec_memory WHERE rowid = ?", (item_id,))
            await con.execute("INSERT INTO vec_memory(rowid, embedding) VALUES (?, ?)", (item_id, blob))

    async def search(
        self, query: np.ndarray, k: int, flt: ItemFilter | None = None
    ) -> list[tuple[int, float]]:
        clause, params = (flt or ItemFilter()).sql()
        blob = np.asarray(query, dtype=np.float32).tobytes()
        cur = await self.db.db.execute(
            f"""SELECT v.rowid AS item_id, v.distance FROM vec_memory v
                JOIN memory_items mi ON mi.id = v.rowid
                WHERE v.embedding MATCH ? AND k = ? AND {clause}""",
            (blob, k * 4, *params),
        )
        # vec0 returns L2 distance; for unit vectors cosine = 1 - d^2 / 2
        return [(int(r["item_id"]), 1.0 - float(r["distance"]) ** 2 / 2) for r in (await cur.fetchall())[:k]]


async def create_vector_store(db: Database, dim: int) -> VectorStore:
    """sqlite-vec when importable and loadable, else the numpy brute-force store."""
    try:
        store = SqliteVecStore(db, dim)
        await store.enable()
        return store
    except Exception:
        logger.info("sqlite-vec unavailable; using numpy brute-force vector search")
        return BruteForceVectorStore(db)
