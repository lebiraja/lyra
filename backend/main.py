"""Lyra backend — FastAPI app factory (bilingual EN/TA)."""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from backend.api import rest, ws
import logging
import os
from logging.handlers import TimedRotatingFileHandler
from backend.config import settings

def setup_logging() -> None:
    os.makedirs(settings.LOGS_DIR, exist_ok=True)
    log_file = settings.LOGS_DIR / "lyra.log"
    
    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    )
    
    file_handler = TimedRotatingFileHandler(
        log_file, when="midnight", interval=1, backupCount=30, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    file_handler.setLevel(logging.INFO)
    
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    console_handler.setLevel(logging.INFO)
    
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    root_logger.handlers = []
    root_logger.addHandler(file_handler)
    root_logger.addHandler(console_handler)
    
    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        l = logging.getLogger(logger_name)
        l.handlers = []
        l.propagate = True

setup_logging()
logger = logging.getLogger("backend")

from backend.core.brain import make_brain
from backend.core.brain.adapter import BrainLLM
from backend.core.brain.egress import EgressLog
from backend.core.resilience import CircuitBreaker
from backend.core.personas import PersonaRegistry
from backend.core.pipeline import LatencyStats
from backend.db import Database
from backend.memory.consolidator import SessionMemoryConsolidator
from backend.memory.context_assembler import HistoryContextAssembler, HybridContextAssembler
from backend.memory.extractor import ShadowMemoryExtractor
from backend.memory.neo4j_store import create_semantic_memory_store
from backend.memory.retriever import HybridMemoryRetriever


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.ready = False
    app.state.stats = LatencyStats()
    app.state.personas = PersonaRegistry()

    from backend.db import adopt_legacy_db

    if adopt_legacy_db(settings.DB_PATH):
        logger.info("Copied medusa.db to %s (D-41); the old file is kept as a backup", settings.DB_PATH.name)
    app.state.store = Database(settings.DB_PATH)
    await app.state.store.connect()
    app.state.graph_store = await create_semantic_memory_store()
    app.state.memory_extractor = ShadowMemoryExtractor(
        app.state.store,
        app.state.graph_store,
        enabled=settings.MEMORY_ENABLED,
    )
    app.state.memory_retriever = HybridMemoryRetriever(
        app.state.store,
        app.state.graph_store,
        recent_message_limit=settings.MEMORY_RECENT_MESSAGE_LIMIT,
        semantic_limit=settings.MEMORY_SEMANTIC_LIMIT,
    )
    app.state.memory_consolidator = SessionMemoryConsolidator(
        app.state.store,
        app.state.graph_store,
    )
    if settings.MEMORY_ENABLED and settings.MEMORY_HYBRID_RETRIEVAL:
        app.state.context_assembler = HybridContextAssembler(
            app.state.store,
            app.state.memory_retriever,
            settings.LLM_MAX_TOKENS,
        )
    else:
        app.state.context_assembler = HistoryContextAssembler(
            app.state.store,
            settings.LLM_MAX_TOKENS,
        )

    # Brain (D-49/D-52): an API in the POC, local llama.cpp after the swap; both behind BrainClient.
    app.state.egress_log = EgressLog(app.state.store.db)
    await app.state.egress_log.ensure_table()
    app.state.brain_breaker = CircuitBreaker("brain")
    app.state.brain = make_brain(settings, app.state.egress_log, breaker=app.state.brain_breaker)
    app.state.llm = BrainLLM(app.state.brain, max_tokens=settings.LLM_MAX_TOKENS)
    logger.info("Brain provider: %s (egress log on)", settings.BRAIN_PROVIDER)

    # Memory v4 services (archive writer, worker, search). Jobs use the brain unless switched off.
    from backend.memory.services import build_memory_services

    embedder = None
    try:
        from backend.memory.vectors import EmbeddingGemmaEmbedder

        from backend.config import memory_settings

        embedder = EmbeddingGemmaEmbedder(memory_settings.EMBEDDING_MODEL, memory_settings.EMBEDDING_DIM)
    except Exception as e:  # sentence-transformers is optional until the image gets it
        logger.warning("Embedder unavailable (%s): lexical search only", e)
    app.state.memory = await build_memory_services(
        app.state.store,
        embedder=embedder,
        llm=None if settings.MEMORY_JOBS_BRAIN == "off" else app.state.brain,
    )
    app.state.memory.start()

    logger.info("Loading STT (Whisper %s, %s, %s)...", settings.STT_MODEL, settings.STT_DEVICE, settings.STT_COMPUTE_TYPE)
    from backend.core.stt import WhisperSTT

    app.state.stt = WhisperSTT(
        model_size=settings.STT_MODEL,
        device=settings.STT_DEVICE,
        compute_type=settings.STT_COMPUTE_TYPE,
    )

    logger.info("Loading TTS — English (Kokoro-82M, voice=%s)...", settings.TTS_VOICE)
    from backend.core.tts import KokoroTTS, PiperTTS, TTSRouter

    kokoro = KokoroTTS(
        settings.kokoro_model, settings.kokoro_voices, settings.TTS_VOICE, settings.TTS_SPEED
    )

    piper_tamil = None
    if settings.PIPER_TAMIL_ENABLED and settings.piper_tamil_model.exists():
        logger.info("Loading TTS — Tamil (Piper)...")
        piper_tamil = PiperTTS(settings.piper_tamil_model, settings.piper_tamil_config)
    elif settings.PIPER_TAMIL_ENABLED:
        logger.warning("Piper Tamil model not found at %s — Tamil TTS disabled", settings.piper_tamil_model)

    app.state.tts = TTSRouter(kokoro=kokoro, piper_tamil=piper_tamil)
    from backend.config import voice_settings, percept_settings

    if voice_settings.TTS_PROVIDER == "service":
        from backend.core.resilience import CircuitBreaker as _CB
        from backend.core.tts_client import TTSClient
        from backend.core.tts_hybrid import HybridTTS

        app.state.tts = HybridTTS(
            TTSClient(
                voice_settings.TTS_BASE_URL,
                default_voice=voice_settings.TTS_LYRA_VOICE,
                first_chunk_timeout_s=voice_settings.TTS_FIRST_CHUNK_TIMEOUT_S,
                breaker=_CB("tts"),
            ),
            router=app.state.tts,
            fallback=voice_settings.TTS_FALLBACK,
        )
        logger.info("TTS: Indic-Mio service at %s (fallback %s)", voice_settings.TTS_BASE_URL, voice_settings.TTS_FALLBACK)

    # Local glance model (SmolVLM2): lazy, so it only loads GPU memory when the camera is used.
    from backend.core.vlm import create_glance_stage

    try:
        app.state.glance = create_glance_stage(
            provider=percept_settings.GLANCE_PROVIDER,
            allow_cloud_images=percept_settings.GLANCE_ALLOW_CLOUD_IMAGES,
            vlm_model=percept_settings.VLM_MODEL,
            vlm_device=percept_settings.VLM_DEVICE,
        )
    except Exception as e:
        logger.warning("Glance stage unavailable (%s): [look] will say it cannot see", e)
        app.state.glance = None

    from backend.core.vad import SileroVAD

    # Each WS connection gets its own VAD (stateful), sharing nothing
    app.state.make_vad = lambda: SileroVAD(settings.silero_model)

    # Emotion models — CPU only, loaded after GPU models.
    app.state.ser = None
    app.state.fer = None
    if settings.EMOTION_ENABLED:
        try:
            from backend.core.emotion import SpeechEmotionRecognizer

            logger.info("Loading SER (%s, CPU)...", settings.EMOTION_SER_MODEL)
            app.state.ser = SpeechEmotionRecognizer(model_id=settings.EMOTION_SER_MODEL)
        except Exception as e:
            logger.warning("SER load failed (%s) — voice emotion disabled", e)

        if settings.EMOTION_FER_ENABLED:
            try:
                from backend.core.emotion import FacialEmotionRecognizer

                logger.info("Loading FER (EmotiEffNet-B0 ONNX, CPU)...")
                app.state.fer = FacialEmotionRecognizer()
            except Exception as e:
                logger.warning("FER load failed (%s) — facial emotion disabled", e)

    app.state.ready = True
    logger.info("Backend ready.")

    yield

    await app.state.memory.stop()
    await app.state.llm.close()
    if app.state.graph_store is not None:
        await app.state.graph_store.close()
    await app.state.store.close()


app = FastAPI(title="Lyra", version="4.0.0-poc.2", lifespan=lifespan)
from backend.api import memory_rest  # noqa: E402

app.include_router(rest.router, prefix="/api")
app.include_router(memory_rest.router)
app.include_router(ws.router)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("backend.main:app", host=settings.HOST, port=settings.PORT, reload=settings.DEBUG)
