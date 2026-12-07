"""Embeddings, vector store, FTS5 and hybrid retrieval (plan 11.4), with Tamil + English."""

import asyncio
import importlib.util
import sys
import time
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from backend.memory.archive import ArchiveWriter, MessageWrite
from backend.memory.index import MemoryIndex
from backend.memory.search import HybridSearch, fts_query
from backend.memory.text import estimate_tokens
from backend.memory.vectors import (
    BruteForceVectorStore,
    EmbeddingGemmaEmbedder,
    HashingEmbedder,
    ItemFilter,
    create_vector_store,
)

BIRYANI_TA = "எனக்கு பிரியாணி ரொம்ப பிடிக்கும்"
CONCEPTS = {"biryani": "food", "பிரியாணி": "food", "sister": "family", "தங்கை": "family"}
NOW = datetime(2026, 12, 5, tzinfo=timezone.utc)


def _iso(days_ago: float) -> str:
    return (NOW - timedelta(days=days_ago)).isoformat()


@pytest.fixture
def embedder() -> HashingEmbedder:
    return HashingEmbedder(dim=128, concepts=CONCEPTS)


@pytest.fixture
def index(db, embedder) -> MemoryIndex:
    return MemoryIndex(db, embedder, BruteForceVectorStore(db))


@pytest.fixture
def search(db, embedder, index) -> HybridSearch:
    return HybridSearch(db, embedder, index.vectors)


async def add_fact(db, index, text, *, days_ago=1.0, confirmations=1, status="active",
                   valid_to=None, subject_id=None, object_id=None) -> int:
    cur = await db.db.execute(
        """INSERT INTO facts (canonical_key, subject_id, predicate, object, object_id, confirmations,
                              status, valid_to, recorded_at, evidence_json)
           VALUES (?, ?, 'p', ?, ?, ?, ?, ?, ?, '[]')""",
        (f"k:{text}", subject_id, text, object_id, confirmations, status, valid_to, _iso(days_ago)),
    )
    await db.db.commit()
    await index.upsert_item("fact", cur.lastrowid, text, occurred_at=_iso(days_ago))
    return cur.lastrowid


async def add_turn(db, text, *, role="user", days_ago=1.0, turn_id=None, lang=None) -> int:
    sid = await db.create_session()
    await ArchiveWriter(db).apply(
        [MessageWrite(session_id=sid, role=role, content=text, turn_id=turn_id or f"t{time.monotonic_ns()}",
                      lang=lang, created_at=_iso(days_ago))]
    )
    cur = await db.db.execute("SELECT MAX(id) FROM messages")
    return (await cur.fetchone())[0]


# ---- query building ----

def test_fts_query_quotes_tokens_and_adds_tamil_stems():
    assert fts_query("work at") == '"work"'  # 'at' is below the trigram minimum
    assert fts_query("பிடிக்குமா") == '"பிடிக்குமா" OR "பிடிக்கு"'
    assert fts_query('say "hi"') == '"say"'
    assert fts_query("a b ?") is None


# ---- embedders ----

async def test_hashing_embedder_is_deterministic_unit_and_cross_lingual(embedder):
    a, b, c = await embedder.embed(["I like biryani", "எனக்கு பிரியாணி", "stock market"])
    assert np.allclose(np.linalg.norm(a), 1.0)
    assert (await embedder.embed(["I like biryani"]))[0].tolist() == a.tolist()
    assert float(a @ b) > float(a @ c)


async def test_embeddinggemma_loads_lazily_uses_query_and_document_prompts():
    calls = []

    class FakeST:
        def encode_query(self, texts):
            calls.append("query")
            return np.tile(np.arange(1, 9, dtype=np.float32), (len(texts), 1))

        def encode_document(self, texts):
            calls.append("document")
            return np.tile(np.arange(1, 9, dtype=np.float32), (len(texts), 1))

    loads = []
    emb = EmbeddingGemmaEmbedder(dim=4, loader=lambda name: loads.append(name) or FakeST())
    assert loads == []  # nothing loaded at construction
    q = await emb.embed(["x"], query=True)
    await emb.embed(["y", "z"])
    assert loads == ["google/embeddinggemma-300m"] and calls == ["query", "document"]
    assert q.shape == (1, 4) and np.allclose(np.linalg.norm(q, axis=1), 1.0)


def test_sentence_transformers_is_not_imported_by_the_memory_modules():
    assert "sentence_transformers" not in sys.modules


# ---- indexing ----

async def test_embed_pending_embeds_new_items_once_and_skips_deleted_turns(db, index):
    await add_fact(db, index, "likes biryani")
    kept = await add_turn(db, BIRYANI_TA)
    gone = await add_turn(db, "secret")
    await db.db.execute("UPDATE messages SET deleted_at = 'x' WHERE id = ?", (gone,))
    await db.db.commit()
    assert await index.embed_pending() == 2
    assert await index.embed_pending() == 0
    cur = await db.db.execute("SELECT COUNT(*) FROM memory_vectors")
    assert (await cur.fetchone())[0] == 2
    assert kept


async def test_editing_text_drops_the_stale_vector_and_reembeds(db, index):
    await add_fact(db, index, "likes biryani")
    await index.embed_pending()
    await db.db.execute("UPDATE memory_items SET text = 'likes dosa'")
    await db.db.commit()
    assert await index.pending_count() == 1
    assert await index.embed_pending() == 1


async def test_embedder_failure_degrades_to_lexical_only(db, search):
    class Broken:
        model, dim = "broken", 8

        async def embed(self, texts, *, query=False):
            raise RuntimeError("oom")

    index = MemoryIndex(db, Broken(), BruteForceVectorStore(db))
    await add_fact(db, index, "likes biryani a lot")
    assert await index.embed_pending() == 0  # E20: no crash
    degraded = HybridSearch(db, Broken(), index.vectors)
    hits, _ = await degraded.hybrid("biryani", now=NOW)
    assert [h.text for h in hits] == ["likes biryani a lot"] and hits[0].sources == ["fts"]


async def test_no_embedder_still_works(db):
    index = MemoryIndex(db, None, None)
    assert await index.embed_pending() == 0
    await add_fact(db, index, "likes biryani")
    hits, _ = await HybridSearch(db).hybrid("biryani", now=NOW)
    assert len(hits) == 1


# ---- single rankers ----

async def test_fts_finds_tamil_turn_and_inflected_query(db, index, search):
    await add_turn(db, BIRYANI_TA)
    await add_turn(db, "I work at Acme")
    flt = ItemFilter(kinds=("turn",))
    assert len(await search.fts_ids("பிரியாணி", flt, 10)) == 1
    assert len(await search.fts_ids("பிடிக்குமா", flt, 10)) == 1  # stem matches 'பிடிக்கும்'
    assert await search.fts_ids("ab", flt, 10) == []


async def test_semantic_search_is_cross_lingual(db, index, search):
    await add_turn(db, BIRYANI_TA, lang="ta")
    await add_turn(db, "the stock market fell today", lang="en")
    await index.embed_pending()
    hits = await search.archive_search("biryani", mode="semantic")
    assert [h.text for h in hits][0] == BIRYANI_TA and hits[0].sources == ["semantic"]
    assert await search.archive_search("biryani", mode="fts") == []  # no shared trigrams: only vectors bridge it


async def test_deleted_and_superseded_items_never_surface(db, index, search):
    await add_fact(db, index, "works at Acme", status="superseded", valid_to=_iso(5))
    await add_fact(db, index, "works at Acme Corp", status="deleted")
    live = await add_fact(db, index, "works at Beta Labs")
    turn = await add_turn(db, "I work at Acme")
    await db.db.execute("UPDATE messages SET deleted_at = 'x' WHERE id = ?", (turn,))
    await db.db.commit()
    await index.embed_pending()
    hits, _ = await search.hybrid("work Acme Beta", now=NOW)
    assert [h.ref_id for h in hits] == [live]


async def test_filters_by_kind_date_and_lang(db, index, search):
    await add_turn(db, "biryani on the weekend", days_ago=100, lang="en")
    await add_turn(db, "biryani again today", days_ago=1, lang="en")
    await add_turn(db, BIRYANI_TA, days_ago=2, lang="ta")
    recent = await search.archive_search("biryani பிரியாணி", mode="fts", date_from=_iso(10))
    assert len(recent) == 2
    assert [h.lang for h in await search.archive_search("பிரியாணி", mode="fts", lang="ta")] == ["ta"]
    old = await search.archive_search("biryani", mode="fts", date_to=_iso(50))
    assert [h.text for h in old] == ["biryani on the weekend"]


# ---- fusion, decay, graph ----

async def test_rrf_prefers_items_found_by_several_rankers(db, index, search):
    both = await add_fact(db, index, "loves biryani")        # lexical + semantic
    await add_fact(db, index, "biryani biryani biryani")      # lexical + semantic too, but second
    sem_only = await add_fact(db, index, "பிரியாணி")          # semantic only (cross-lingual)
    await index.embed_pending()
    hits, _ = await search.hybrid("biryani", now=NOW, decay=False)
    by_id = {h.ref_id: h for h in hits}
    assert set(by_id[both].sources) >= {"fts", "vec"}
    assert by_id[sem_only].sources == ["vec"]
    assert by_id[both].score > by_id[sem_only].score


async def test_decay_uses_tau_60_days_and_confirmations_exempt(db, index, search):
    fresh = await add_fact(db, index, "likes biryani today", days_ago=0)
    old = await add_fact(db, index, "likes biryani earlier", days_ago=120)
    confirmed = await add_fact(db, index, "likes biryani always", days_ago=120, confirmations=3)
    hits, _ = await search.hybrid("likes biryani", now=NOW)
    score = {h.ref_id: h.score for h in hits}
    assert score[fresh] > score[old]
    ratio = score[old] / (score[confirmed])
    assert ratio < 0.2  # exp(-120/60) = 0.135 relative to an undecayed twin
    no_decay, _ = await search.hybrid("likes biryani", now=NOW, decay=False)
    assert {h.ref_id for h in no_decay} == {fresh, old, confirmed}


async def test_graph_one_hop_finds_facts_about_a_named_entity(db, index, search):
    now = NOW.isoformat()
    cur = await db.db.execute(
        "INSERT INTO entities (name, name_key, type, aliases_json, created_at, updated_at) VALUES ('Priya', 'priya', 'person', '[\"தங்கை\"]', ?, ?)",
        (now, now),
    )
    priya = cur.lastrowid
    cur = await db.db.execute(
        "INSERT INTO entities (name, name_key, type, aliases_json, created_at, updated_at) VALUES ('Hospital', 'hospital', 'place', '[]', ?, ?)",
        (now, now),
    )
    hospital = cur.lastrowid
    await db.db.execute("INSERT INTO edges (src_id, dst_id, relation, created_at) VALUES (?, ?, 'works_at', ?)", (priya, hospital, now))
    await db.db.commit()
    about_priya = await add_fact(db, index, "is a doctor", subject_id=priya)
    about_place = await add_fact(db, index, "has a night shift", subject_id=hospital)
    await add_fact(db, index, "unrelated thing")
    hits, _ = await search.hybrid("how is Priya doing", now=NOW)
    by_id = {h.ref_id: h for h in hits}
    assert by_id[about_priya].sources == ["graph"] and by_id[about_place].sources == ["graph"]
    assert len(hits) == 2
    alias_hits, _ = await search.hybrid("தங்கை", now=NOW)
    assert about_priya in {h.ref_id for h in alias_hits}
    off, _ = await search.hybrid("how is Priya doing", now=NOW, use_graph=False)
    assert off == []


# ---- prompt retrieval ----

async def test_prompt_retrieval_quotes_archive_turns_with_dates(db, index, search):
    await add_turn(db, "my sister Priya got a job", days_ago=10)
    await add_turn(db, "Sure, tell me more about it", role="assistant", days_ago=10)
    ctx = await search.retrieve_for_prompt("sister Priya", now=NOW)
    assert ctx.lines[0] == 'on 25 Nov you said: "my sister Priya got a job"'
    assert ctx.sources_used == ["fts"]
    off = await search.retrieve_for_prompt("sister Priya", include_archive=False, now=NOW)
    assert off.lines == []


async def test_prompt_retrieval_fits_the_token_budget_including_tamil(db, index, search):
    for i in range(30):
        await add_fact(db, index, f"likes biryani variety number {i} " + "x" * 40)
    await add_fact(db, index, BIRYANI_TA + " " + "பிரியாணி " * 20)
    ctx = await search.retrieve_for_prompt("biryani பிரியாணி", budget_tokens=180, now=NOW)
    assert 0 < ctx.tokens <= 180
    assert sum(estimate_tokens(line) + 1 for line in ctx.lines) == ctx.tokens
    tiny = await search.retrieve_for_prompt("biryani", budget_tokens=5, now=NOW)
    assert tiny.tokens <= 5


async def test_prompt_retrieval_meets_its_deadline_when_the_embedder_is_slow(db):
    class Slow:
        model, dim = "slow", 8

        async def embed(self, texts, *, query=False):
            await asyncio.sleep(2)
            return np.ones((len(texts), 8), dtype=np.float32)

    index = MemoryIndex(db, None, BruteForceVectorStore(db))
    await add_fact(db, index, "likes biryani")
    slow = HybridSearch(db, Slow(), index.vectors)
    started = time.monotonic()
    ctx = await slow.retrieve_for_prompt("biryani", deadline_ms=100, now=NOW)
    assert time.monotonic() - started < 1.0
    assert ctx.timed_out and ctx.lines == ["likes biryani"] and ctx.sources_used == ["fts"]


async def test_prompt_retrieval_of_nothing_is_empty(db, search):
    ctx = await search.retrieve_for_prompt("anything", now=NOW)
    assert ctx.lines == [] and ctx.tokens == 0 and not ctx.timed_out


async def test_edited_turn_is_searchable_under_its_new_text(db, index, search):
    await add_turn(db, "I like dosa")
    await db.db.execute("UPDATE messages SET content = 'I like biryani', edited_at = 'x'")
    await db.db.commit()
    assert [h.text for h in await search.archive_search("biryani", mode="fts")] == ["I like biryani"]
    assert await search.archive_search("dosa", mode="fts") == []


# ---- vector store ----

async def test_brute_force_store_ranks_and_ignores_other_dims(db, index):
    a = await add_fact(db, index, "alpha")
    b = await add_fact(db, index, "beta")
    assert (a, b) == (1, 2)
    store = index.vectors
    await store.upsert(a, np.array([1, 0, 0], dtype=np.float32), "m")
    await store.upsert(b, np.array([0, 1, 0], dtype=np.float32), "m")
    await store.upsert(b, np.array([0.6, 0.8, 0], dtype=np.float32), "m")  # replace
    hits = await store.search(np.array([1, 0, 0], dtype=np.float32), 5)
    assert [i for i, _ in hits] == [1, 2]  # item ids: a then b
    assert hits[0][0] == a and hits[0][1] == pytest.approx(1.0) and hits[1][1] == pytest.approx(0.6)
    assert await store.search(np.ones(7, dtype=np.float32), 5) == []


async def test_vector_store_falls_back_without_sqlite_vec(db):
    assert isinstance(await create_vector_store(db, 8), BruteForceVectorStore)


@pytest.mark.skipif(importlib.util.find_spec("sqlite_vec") is None, reason="sqlite-vec not installed")
async def test_sqlite_vec_store_matches_brute_force(db, index):
    from backend.memory.vectors import SqliteVecStore

    store = SqliteVecStore(db, 3)
    await store.enable()
    a = await add_fact(db, index, "alpha")
    await store.upsert(a, np.array([1, 0, 0], dtype=np.float32), "m")
    assert (await store.search(np.array([1, 0, 0], dtype=np.float32), 3))[0][0] == a
