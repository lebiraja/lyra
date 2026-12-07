# Architecture patterns from reference projects

**Date:** 2026-12-07 · **Feeds:** [`../v4/system-design.md`](../v4/system-design.md) · **Method:** read the source of the clones in `reference/` (index in `reference/README.md`). Nothing was executed.

The 2026-11 notes ([reference-repos](2026-11-reference-repos.md)) were about models and features. This pass is about **structure**: how mature voice-agent and memory projects split responsibilities, and what they solved that our code doesn't.

## 1. Voice pipelines

| Project | Pattern | Where | What we take |
|---|---|---|---|
| Pipecat (BSD-2) | Typed **frames** with three priority classes. `SystemFrame` is handled immediately and survives interruptions; `DataFrame` and `ControlFrame` are queued in order and **dropped on interruption**. | `src/pipecat/frames/frames.py:124-160` | Frame classes and the cancellation rule. It replaces our `_busy` flag and the hand-rolled task cancelling in `pipeline.py`. |
| Pipecat | **Speculation gate**: start the reply on an *eager* end-of-turn guess and hold its output until the turn is confirmed, otherwise discard it. | `turns/speculation_gate.py` | Preemptive generation: brain TTFT overlaps the last 200–400 ms of turn-end waiting. |
| Pipecat | **User turn controller** with pluggable start/stop strategies (VAD, Smart Turn, transcription) and a stop timeout. | `turns/user_turn_controller.py` | Turn detection as a strategy list, so Tamil can fall back to silence-based endpointing (Smart Turn has no Tamil). |
| Pipecat | **Observers**: read-only taps on every frame for metrics and latency, outside the processors. | `observers/user_bot_latency_observer.py`, `turn_tracking_observer.py` | Per-turn timeline (`vad_end → asr_done → ttft → first_audio`) without timing code inside stages. |
| Pipecat | SmallWebRTC: peer-to-peer WebRTC with `aiortc`, no media server. | `transports/smallwebrtc/`, `pyproject.toml` extra `webrtc` | Our transport. |
| LiveKit Agents (Apache-2.0) | **SpeechHandle** per utterance, with a priority and `allow_interruptions`; the session schedules handles instead of firing tasks. | `voice/speech_handle.py` | Initiative and canned lines become low-priority handles that can never cut off a reply. |
| LiveKit Agents | Separate **UserState** (`speaking/listening/away`) and **AgentState** (`initializing/idle/listening/thinking/speaking`). | `voice/events.py:328-329` | Replaces our single mixed state string. |
| LiveKit Agents | **False-interruption** handling: if an interruption produces no words within a timeout, resume the paused speech. Plus `min_interruption_duration/words`. | `voice/agent_session.py:410-465` | Coughs and "mm-hm" no longer kill Lyra's reply. |
| LiveKit Agents | `aec_warmup_duration` (3 s): ignore barge-in right after the agent starts speaking while echo cancellation converges. | `voice/agent_session.py:556` | Same, with our own value measured on the laptop. |
| LiveKit Agents | `user_away_timeout`, `transcription_timeout`, video sampled ~1 fps while the user speaks and ~0.3 fps when silent. | `voice/agent_session.py:540-555`, `:513` | Away detection feeds initiative; a transcription timeout gives "sorry, say that again?". |
| LiveKit Agents | `tts_text_transforms` (markdown, emoji filters) as an explicit stage. | `voice/agent_session.py:521` | Our `clean_for_speech` becomes a named stage with tests. |

## 2. Memory systems

| Project | Pattern | Where | What we take |
|---|---|---|---|
| Graphiti (Apache-2.0) | **Bi-temporal facts**: `valid_at/invalid_at` (when it was true in the world) and `created_at/expired_at` (when the system learned or retracted it). Contradictions invalidate instead of delete. | `graphiti_core/edges.py:64-66, 266-280` | Fact table columns in SQLite. No Neo4j needed for this. |
| Mem0 (Apache-2.0) | Moved from ADD/UPDATE/DELETE ops to **additive extraction** plus a **narrative profile summary** that enriches each extraction. | `mem0/configs/prompts.py:468` (`ADDITIVE_EXTRACTION_PROMPT`) | Extraction only adds; reconciliation is a separate, auditable job. Profile summary is an input to extraction. |
| Letta (Apache-2.0, now mostly docs in the public repo) | **Core memory blocks** with a size limit, always in the prompt, editable by the agent through tools; recall (history) and archival (search) are separate tiers. | Letta docs (code no longer in the public repo) | Three small always-in-prompt blocks (about Lebi, about us, Lyra's own life), edited by jobs and by the `remember` tool. |

## 3. Companion projects (from the 2026-11 pass, re-read for structure)

- **GLaDOS**: separate *engines* for heavy models, an *autonomy core* that proposes actions on a timer. Matches our initiative engine and the split of models into one process.
- **airi**: perception computed in the browser (MediaPipe) and sent as features, not pixels. We keep this.
- **Vocalis**: tiered silence follow-ups. Becomes an initiative "mind".

## 4. Consequences for Lyra

1. One small **frame pipeline** of our own (Pipecat's rules, not its dependency tree).
2. **WebRTC** audio for browser echo cancellation; barge-in becomes possible on laptop speakers.
3. **Speech handles with priority** for reply, ack, canned and initiative speech.
4. **Bi-temporal facts + core blocks** in SQLite; Neo4j dropped.
5. Models live in a separate **engine** process with a VRAM-aware scheduler, so the core holds no ML dependencies.
