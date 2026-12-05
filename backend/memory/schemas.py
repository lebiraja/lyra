"""JSON contracts for the memory jobs: plan 7.6 extraction plus the user-model additions
(importance, loops, lyra_self, boundaries, disclosure) and the nightly reflection (user-model 4.3)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class ExtractedFact(BaseModel):
    subject: str = "user"
    predicate: str
    object: str
    valid_from: str | None = None
    valid_to: str | None = None
    confidence: float = Field(default=0.6, ge=0, le=1)
    canonical_key: str | None = None
    negates: bool = False
    source_turn_ids: list[str] = Field(default_factory=list)
    lang: str | None = None


class ExtractedEntity(BaseModel):
    name: str
    type: Literal["person", "place", "org", "thing", "event"] = "thing"
    aliases: list[str] = Field(default_factory=list)


class Mood(BaseModel):
    label: str
    evidence: Literal["voice", "face", "words"] = "words"


class TurnImportance(BaseModel):
    turn_id: str
    score: int = Field(ge=1, le=10)


class ExtractedLoop(BaseModel):
    text: str
    kind: Literal["event", "plan", "worry", "question", "promise"]
    due_at: str | None = None
    entities: list[str] = Field(default_factory=list)
    source_turn_id: str | None = None


class ClosedLoop(BaseModel):
    open_loop_id: int
    resolution: str = ""


class LyraSelfStatement(BaseModel):
    statement: str
    topic: str | None = None
    turn_id: str | None = None


class Boundary(BaseModel):
    text: str
    scope: str = "topic"
    source_turn_id: str | None = None


class ExtractionResult(BaseModel):
    facts: list[ExtractedFact] = Field(default_factory=list)
    entities: list[ExtractedEntity] = Field(default_factory=list)
    episode_note: str | None = None
    mood: Mood | None = None
    importance: list[TurnImportance] = Field(default_factory=list)
    open_loops: list[ExtractedLoop] = Field(default_factory=list)
    closed_loops: list[ClosedLoop] = Field(default_factory=list)
    lyra_self: list[LyraSelfStatement] = Field(default_factory=list)
    boundaries: list[Boundary] = Field(default_factory=list)
    disclosure_depth: int = Field(default=0, ge=0, le=3)  # 0 small talk .. 3 vulnerabilities


class ReflectedInsight(BaseModel):
    kind: Literal["pattern", "change", "strength", "worry", "social"]
    text: str
    evidence_turn_ids: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.5, ge=0, le=1)
    # The model must declare it; a keyword backstop catches the rest (user-model 4.3).
    sensitive_category: Literal["none", "health", "sexuality", "religion", "politics"] = "none"


class RoutineSchedule(BaseModel):
    days: list[int] = Field(default_factory=list)
    from_: str | None = Field(default=None, alias="from")
    to: str | None = None


class ReflectedRoutine(BaseModel):
    name: str
    schedule: RoutineSchedule = Field(default_factory=RoutineSchedule)
    confidence: float = Field(default=0.5, ge=0, le=1)
    evidence_turn_ids: list[str] = Field(default_factory=list)


class StyleUpdate(BaseModel):
    tanglish_ratio: float | None = Field(default=None, ge=0, le=1)
    avg_words_per_turn: float | None = None
    humour: str | None = None
    slang: list[str] = Field(default_factory=list)
    prefers_reply_length: Literal["short", "medium"] | None = None
    deflects_topics: list[str] = Field(default_factory=list)
    pet_phrases: list[str] = Field(default_factory=list)


class ReflectedTopic(BaseModel):
    label: str
    entities: list[str] = Field(default_factory=list)


class ReflectionResult(BaseModel):
    insights: list[ReflectedInsight] = Field(default_factory=list)
    routines: list[ReflectedRoutine] = Field(default_factory=list)
    style: StyleUpdate | None = None
    topics: list[ReflectedTopic] = Field(default_factory=list)
    profile_hints: list[str] = Field(default_factory=list)
