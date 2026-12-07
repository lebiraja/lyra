"""Configuration — all knobs env-driven via pydantic-settings."""

from pathlib import Path

from typing import Literal
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", case_sensitive=False, extra="ignore")

    HOST: str = "0.0.0.0"
    PORT: int = 2323
    DEBUG: bool = False

    # llama.cpp server (OpenAI-compatible)
    LLM_BASE_URL: str = "http://localhost:2380/v1"
    LLM_MODEL: str = "qwen3-4b-instruct-2507"
    LLM_MAX_TOKENS: int = 400
    LLM_TEMPERATURE: float = 0.7
    LLM_CONTEXT_TOKENS: int = 8192

    # Model file locations (mounted ro in docker)
    MODELS_DIR: Path = BASE_DIR / "models"

    # STT (faster-whisper)
    STT_MODEL: str = "large-v3-turbo"
    STT_DEVICE: str = "cuda"
    STT_COMPUTE_TYPE: str = "int8"

    # Voice — English (Kokoro)
    TTS_VOICE: str = "af_heart"
    TTS_SPEED: float = 1.0

    # Voice — Tamil (Piper)
    PIPER_TAMIL_ENABLED: bool = True

    # VAD turn-taking
    VAD_THRESHOLD: float = 0.5
    VAD_MIN_SPEECH_S: float = 0.25
    VAD_END_SILENCE_S: float = 0.9  # tolerate mid-sentence pauses before ending a turn

    # Echo / feedback handling (laptop speakers without headphones)
    # When false (default), the mic is ignored while the assistant speaks + a tail,
    # so it never transcribes its own voice. Set true if you use headphones and want
    # to interrupt the assistant by speaking.
    ALLOW_BARGE_IN: bool = False
    KEYFRAME_TIMEOUT_S: float = 0.6
    ECHO_TAIL_S: float = 0.8

    # Emotion detection (CPU-only, opt-in)
    EMOTION_ENABLED: bool = True
    EMOTION_FER_ENABLED: bool = True
    EMOTION_FER_INTERVAL_MS: int = 200
    EMOTION_FER_CONFIDENCE_THRESHOLD: float = 0.4
    EMOTION_SER_CONFIDENCE_THRESHOLD: float = 0.3
    EMOTION_SER_MIN_AUDIO_S: float = 1.0
    EMOTION_VOICE_WEIGHT: float = 0.55
    EMOTION_FACE_WEIGHT: float = 0.45
    EMOTION_SER_MODEL: str = "superb/wav2vec2-base-superb-er"

    MEMORY_ENABLED: bool = True
    MEMORY_HYBRID_RETRIEVAL: bool = True
    MEMORY_RECENT_MESSAGE_LIMIT: int = 8
    MEMORY_SEMANTIC_LIMIT: int = 8
    MEMORY_CONSOLIDATE_ON_SWITCH: bool = True

    # Semantic memory graph store (off until runtime wiring is enabled)
    SEMANTIC_MEMORY_ENABLED: bool = False
    NEO4J_URI: str = "bolt://localhost:7687"
    NEO4J_USERNAME: str = "neo4j"
    NEO4J_PASSWORD: str = "clarity-memory-dev"
    NEO4J_DATABASE: str = "neo4j"
    NEO4J_CONNECT_TIMEOUT_S: float = 5.0

    DB_PATH: Path = BASE_DIR / "data" / "lyra.db"
    LOGS_DIR: Path = BASE_DIR / "logs"

    @property
    def piper_tamil_model(self) -> Path:
        return self.MODELS_DIR / "piper-tamil" / "ta_IN-Valluvar-medium.onnx"

    @property
    def piper_tamil_config(self) -> Path:
        return self.MODELS_DIR / "piper-tamil" / "ta_IN-Valluvar-medium.onnx.json"

    @property
    def kokoro_model(self) -> Path:
        return self.MODELS_DIR / "kokoro" / "kokoro-v1.0.onnx"

    @property
    def kokoro_voices(self) -> Path:
        return self.MODELS_DIR / "kokoro" / "voices-v1.0.bin"

    @property
    def silero_model(self) -> Path:
        return self.MODELS_DIR / "silero" / "silero_vad.onnx"


settings = Settings()


# --- brain ---
from pydantic import SecretStr as _BrainSecretStr


class BrainSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", case_sensitive=False, extra="ignore")

    BRAIN_PROVIDER: str = "openai_compat"
    BRAIN_BASE_URL: str = "https://generativelanguage.googleapis.com/v1beta/openai"
    BRAIN_API_KEY: _BrainSecretStr = _BrainSecretStr("")
    BRAIN_UTIL_TIMEOUT_S: float = 25.0
    BRAIN_MODEL_REPLY: str = ""
    BRAIN_MODEL_THINK: str = ""
    BRAIN_MODEL_UTIL: str = ""
    MEMORY_JOBS_BRAIN: Literal["api", "local", "off"] = "api"  # off: never call an LLM for memory
    BRAIN_ENABLED: bool = True
    BRAIN_FALLBACK: str = "none"
    BRAIN_DAILY_USD_CAP: float = 5.0
    BRAIN_TTFT_TIMEOUT_S: float = 3.0
    BRAIN_STALL_TIMEOUT_S: float = 4.0
    BRAIN_PRICE_IN_PER_MTOK: float = 0.15
    BRAIN_PRICE_OUT_PER_MTOK: float = 0.60


class _SettingsWithBrain(Settings, BrainSettings):
    pass


settings = _SettingsWithBrain()
# --- voice track ---
class VoiceSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", case_sensitive=False, extra="ignore")

    TTS_PROVIDER: Literal["local", "service"] = "local"  # service = Indic-Mio tts container (compose profile)
    TTS_BASE_URL: str = "http://tts:8081"
    TTS_LYRA_VOICE: str = "lyra"  # voice id on the local tts service (TTS_VOICE stays the v3 Kokoro voice)
    TTS_FIRST_CHUNK_TIMEOUT_S: float = 1.5
    TTS_FALLBACK: str = "text"
    TURN_DETECTOR: str = "smart"
    SMART_TURN_THRESHOLD_EN: float = 0.5
    SMART_TURN_THRESHOLD_TA: float = 0.5
    UTTERANCE_MAX_S: float = 28.0
    HEAR_MODE: str = "transcript_first"
    INDIC_CONFORMER_MODEL_DIR: Path = BASE_DIR / "models" / "indic-conformer"


voice_settings = VoiceSettings()

# --- memory ---


class MemorySettings(BaseSettings):
    """Memory v4 knobs (plan 15, user-model 9, hybrid-poc 7). A separate class so the memory
    track never edits `Settings`."""

    model_config = SettingsConfigDict(env_file=".env", case_sensitive=False, extra="ignore")

    MEMORY_JOBS_BRAIN: Literal["api", "local", "off"] = "api"  # same env var as BrainSettings
    ARCHIVE_AUDIO: bool = False  # D-48: raw audio is opt-in
    ARCHIVE_AUDIO_DAYS: int = 365  # 0 = forever
    ARCHIVE_AUDIO_DIR: Path = BASE_DIR / "data" / "audio"
    ARCHIVE_RETRIEVAL: bool = True  # archive turns as dated quotes in per-turn retrieval

    MEMORY_IDLE_S: float = 20.0
    REFLECTION_HOUR: int = 4
    REFLECTION_IMPORTANCE_TRIGGER: int = 50
    OPEN_LOOP_MAX_FOLLOWUPS: int = 2

    EMBEDDING_MODEL: str = "intfloat/multilingual-e5-small"  # D-57: EmbeddingGemma needs a newer transformers
    EMBEDDING_DIM: int = 384
    MEMORY_RETRIEVAL_DEADLINE_MS: int = 150
    MEMORY_RETRIEVAL_BUDGET_TOKENS: int = 180
    MEMORY_DECAY_TAU_DAYS: float = 60.0
    PROFILE_MAX_TOKENS: int = 300


memory_settings = MemorySettings()


# --- percept ---


class PerceptSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", case_sensitive=False, extra="ignore")

    GLANCE_PROVIDER: Literal["local_vlm", "off", "brain"] = "local_vlm"
    GLANCE_ALLOW_CLOUD_IMAGES: bool = False
    GLANCE_MIN_INTERVAL_S: float = 2.0
    GLANCE_IDLE_INTERVAL_S: float = 120.0
    VLM_MODEL: str = "HuggingFaceTB/SmolVLM2-500M-Video-Instruct"
    VLM_DEVICE: str = "cuda"
    CAMERA_DEFAULT: Literal["off", "on"] = "off"


percept_settings = PerceptSettings()
# --- friend ---

from pydantic import field_validator


class FriendSettings(BaseSettings):
    """Friend-behaviour knobs (persona.md, plan 12). Separate class for clean merges."""

    model_config = SettingsConfigDict(env_file=".env", case_sensitive=False, extra="ignore")

    INITIATIVE_LEVEL: Literal["off", "low", "balanced", "high"] = "balanced"
    INITIATIVE_COOLDOWN_MIN: int = 15
    RELATIONSHIP_LEVEL_PIN: int | None = None
    BACKCHANNEL_LEVEL: Literal["off", "low", "normal"] = "off"

    @field_validator("RELATIONSHIP_LEVEL_PIN", mode="before")
    @classmethod
    def _empty_pin_to_none(cls, value: object) -> object:
        if value == "" or value is None:
            return None
        return value


friend_settings = FriendSettings()
