import { z } from 'zod';

// ---- Session & Archive Schemas (plan §14, user-model §8) ----

export const sessionSchema = z.object({
  id: z.string(),
  title: z.string(),
  persona: z.string().optional(),
  created_at: z.string(),
  message_count: z.number(),
});
export type Session = z.infer<typeof sessionSchema>;

export const sessionsResponseSchema = z.object({
  sessions: z.array(sessionSchema),
});

export const messageSchema = z.object({
  id: z.string().optional(),
  role: z.enum(['user', 'assistant']),
  content: z.string(),
  created_at: z.string(),
  lang: z.string().optional(),
});
export type Message = z.infer<typeof messageSchema>;

export const messagesResponseSchema = z.object({
  session_id: z.string(),
  messages: z.array(messageSchema),
});

// ---- Health & Benchmarks ----

export const componentHealthSchema = z.object({
  status: z.string(),
  reason: z.string().nullable().optional(),
  latency_ms: z.number().nullable().optional(),
});

export const healthResponseSchema = z.object({
  status: z.string(),
  components: z.record(z.string(), componentHealthSchema).default({}),
  vram: z
    .object({
      used_mb: z.number(),
      total_mb: z.number(),
    })
    .nullable()
    .optional(),
  profile: z.string().optional(),
  hear_mode: z.string().optional(),
});
export type HealthResponse = z.infer<typeof healthResponseSchema>;

// ---- Memory & User Model (plan §14, user-model §6 & §8) ----

export const memoryFactSchema = z.object({
  id: z.string(),
  subject: z.string().default('user'),
  predicate: z.string(),
  object: z.string(),
  confidence: z.number().default(1),
  status: z.string().default('active'),
  source_turn_id: z.string().nullable().optional(),
  source_label: z.string().nullable().optional(),
  created_at: z.string().optional(),
});
export type MemoryFact = z.infer<typeof memoryFactSchema>;

export const factsResponseSchema = z.object({
  facts: z.array(memoryFactSchema),
});

export const episodeSchema = z.object({
  id: z.string(),
  session_id: z.string().optional(),
  summary: z.string(),
  mood: z.string().nullable().optional(),
  created_at: z.string(),
});
export type Episode = z.infer<typeof episodeSchema>;

export const episodesResponseSchema = z.object({
  episodes: z.array(episodeSchema),
});

export const profileResponseSchema = z.object({
  sections: z
    .array(
      z.object({
        title: z.string(),
        items: z.array(
          z.object({
            id: z.string(),
            text: z.string(),
            source_label: z.string().nullable().optional(),
            source_turn_id: z.string().nullable().optional(),
          })
        ),
      })
    )
    .default([]),
  summary: z.string().optional(),
});
export type ProfileResponse = z.infer<typeof profileResponseSchema>;

export const insightSchema = z.object({
  id: z.string(),
  kind: z.string().default('pattern'),
  text: z.string(),
  status: z.string().default('active'),
  created_at: z.string().optional(),
});
export type Insight = z.infer<typeof insightSchema>;

export const insightsResponseSchema = z.object({
  insights: z.array(insightSchema),
});

export const routineSchema = z.object({
  id: z.string(),
  label: z.string(),
  cadence: z.string().optional(),
  confidence: z.number().optional(),
});
export type Routine = z.infer<typeof routineSchema>;

export const patternsResponseSchema = z.object({
  routines: z.array(routineSchema).default([]),
  insights: z.array(insightSchema).default([]),
});
export type PatternsResponse = z.infer<typeof patternsResponseSchema>;

export const openLoopSchema = z.object({
  id: z.string(),
  kind: z.string().default('follow_up'),
  text: z.string(),
  status: z.string().default('open'),
  due_hint: z.string().nullable().optional(),
  created_at: z.string().optional(),
});
export type OpenLoop = z.infer<typeof openLoopSchema>;

export const openLoopsResponseSchema = z.object({
  open_loops: z.array(openLoopSchema),
});

export const lyraSelfItemSchema = z.object({
  id: z.string(),
  category: z.string().default('canon'),
  text: z.string(),
  created_at: z.string().optional(),
});
export type LyraSelfItem = z.infer<typeof lyraSelfItemSchema>;

export const lyraSelfResponseSchema = z.object({
  items: z.array(lyraSelfItemSchema),
});

export const archiveTurnSchema = z.object({
  turn_id: z.string(),
  session_id: z.string().optional(),
  role: z.enum(['user', 'assistant']).default('user'),
  text: z.string(),
  lang: z.string().optional(),
  mood: z.string().nullable().optional(),
  created_at: z.string(),
});
export type ArchiveTurn = z.infer<typeof archiveTurnSchema>;

export const archiveSearchResponseSchema = z.object({
  turns: z.array(archiveTurnSchema),
});

export const archiveSettingsSchema = z.object({
  archive_audio: z.boolean().default(false),
  archive_audio_days: z.number().int().default(365),
});
export type ArchiveSettings = z.infer<typeof archiveSettingsSchema>;

// ---- Brain Egress (hybrid-poc.md §7.3 & §7.5) ----

export const egressCallSchema = z.object({
  ts: z.string(),
  turn_id: z.string().nullable().optional(),
  purpose: z.string(),
  provider: z.string(),
  model: z.string(),
  bytes_out: z.number(),
  tokens_in: z.number(),
  tokens_out: z.number(),
  cost_estimate: z.number(),
  body_sha256: z.string().optional(),
});
export type EgressCall = z.infer<typeof egressCallSchema>;

export const brainEgressResponseSchema = z.object({
  enabled: z.boolean().default(true),
  provider: z.string().default('anthropic'),
  totals: z
    .object({
      calls: z.number().default(0),
      bytes_out: z.number().default(0),
      tokens_in: z.number().default(0),
      tokens_out: z.number().default(0),
      cost_estimate: z.number().default(0),
      daily_usd_cap: z.number().nullable().optional(),
    })
    .default({
      calls: 0,
      bytes_out: 0,
      tokens_in: 0,
      tokens_out: 0,
      cost_estimate: 0,
    }),
  calls: z.array(egressCallSchema).default([]),
});
export type BrainEgressResponse = z.infer<typeof brainEgressResponseSchema>;

// ---- Typed fetch helpers with graceful 404 / offline handling ----

export class ApiError extends Error {
  readonly status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function requestJson<T>(
  path: string,
  schema: z.ZodType<T>,
  init?: RequestInit
): Promise<T> {
  const res = await fetch(`/api${path}`, {
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    ...init,
  });
  if (!res.ok) {
    throw new ApiError(res.status, `HTTP ${res.status}`);
  }
  const data: unknown = await res.json();
  return schema.parse(data);
}

export async function tryRequest<T>(
  fn: () => Promise<T>,
  fallback: T
): Promise<{ data: T; available: boolean }> {
  try {
    const data = await fn();
    return { data, available: true };
  } catch {
    return { data: fallback, available: false };
  }
}

export const api = {
  async listSessions(): Promise<Session[]> {
    const res = await requestJson('/sessions', sessionsResponseSchema);
    return res.sessions;
  },

  async getMessages(sessionId: string): Promise<Message[]> {
    const res = await requestJson(`/sessions/${encodeURIComponent(sessionId)}/messages`, messagesResponseSchema);
    return res.messages;
  },

  async deleteSession(sessionId: string): Promise<void> {
    const res = await fetch(`/api/sessions/${encodeURIComponent(sessionId)}`, { method: 'DELETE' });
    if (!res.ok) throw new ApiError(res.status, `HTTP ${res.status}`);
  },

  async getHealth(): Promise<HealthResponse> {
    return requestJson('/health', healthResponseSchema);
  },

  async listFacts(params?: { status?: string; q?: string }): Promise<MemoryFact[]> {
    const qs = new URLSearchParams();
    if (params?.status) qs.set('status', params.status);
    if (params?.q) qs.set('q', params.q);
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    const res = await requestJson(`/memory/facts${suffix}`, factsResponseSchema);
    return res.facts;
  },

  async patchFact(id: string, patch: { object?: string; confidence?: number }): Promise<void> {
    const res = await fetch(`/api/memory/facts/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    });
    if (!res.ok) throw new ApiError(res.status, `HTTP ${res.status}`);
  },

  async deleteFact(id: string): Promise<void> {
    const res = await fetch(`/api/memory/facts/${encodeURIComponent(id)}`, { method: 'DELETE' });
    if (!res.ok) throw new ApiError(res.status, `HTTP ${res.status}`);
  },

  async listEpisodes(from?: string, to?: string): Promise<Episode[]> {
    const qs = new URLSearchParams();
    if (from) qs.set('from', from);
    if (to) qs.set('to', to);
    const suffix = qs.toString() ? `?${qs.toString()}` : '';
    const res = await requestJson(`/memory/episodes${suffix}`, episodesResponseSchema);
    return res.episodes;
  },

  async getPatterns(): Promise<PatternsResponse> {
    return requestJson('/memory/patterns', patternsResponseSchema);
  },

  async getProfile(): Promise<ProfileResponse> {
    return requestJson('/memory/profile', profileResponseSchema);
  },

  async forget(scope: 'last_turn' | 'all', includeConversations = false): Promise<void> {
    const res = await fetch('/api/memory/forget', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ scope, include_conversations: includeConversations }),
    });
    if (!res.ok) throw new ApiError(res.status, `HTTP ${res.status}`);
  },

  async searchArchive(q: string): Promise<ArchiveTurn[]> {
    const qs = new URLSearchParams({ q, mode: 'hybrid' });
    const res = await requestJson(`/archive/search?${qs.toString()}`, archiveSearchResponseSchema);
    return res.turns;
  },

  async patchTurn(turnId: string, text: string): Promise<void> {
    const res = await fetch(`/api/archive/turns/${encodeURIComponent(turnId)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text }),
    });
    if (!res.ok) throw new ApiError(res.status, `HTTP ${res.status}`);
  },

  async deleteTurn(turnId: string): Promise<void> {
    const res = await fetch(`/api/archive/turns/${encodeURIComponent(turnId)}`, {
      method: 'DELETE',
    });
    if (!res.ok) throw new ApiError(res.status, `HTTP ${res.status}`);
  },

  async dismissInsight(id: string): Promise<void> {
    const res = await fetch(`/api/model/insights/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ status: 'dismissed' }),
    });
    if (!res.ok) throw new ApiError(res.status, `HTTP ${res.status}`);
  },

  async listOpenLoops(): Promise<OpenLoop[]> {
    const res = await requestJson('/model/open-loops', openLoopsResponseSchema);
    return res.open_loops;
  },

  async updateOpenLoop(id: string, status: 'closed' | 'dropped'): Promise<void> {
    const res = await fetch(`/api/model/open-loops/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ status }),
    });
    if (!res.ok) throw new ApiError(res.status, `HTTP ${res.status}`);
  },

  async getLyraSelf(): Promise<LyraSelfItem[]> {
    const res = await requestJson('/model/lyra-self', lyraSelfResponseSchema);
    return res.items;
  },

  async getArchiveSettings(): Promise<ArchiveSettings> {
    return requestJson('/settings/archive', archiveSettingsSchema);
  },

  async patchArchiveSettings(patch: Partial<ArchiveSettings>): Promise<ArchiveSettings> {
    return requestJson('/settings/archive', archiveSettingsSchema, {
      method: 'PATCH',
      body: JSON.stringify(patch),
    });
  },

  async getBrainEgress(): Promise<BrainEgressResponse> {
    return requestJson('/brain/egress', brainEgressResponseSchema);
  },

  async setBrainEnabled(enabled: boolean): Promise<{ enabled: boolean }> {
    return requestJson(
      '/brain/egress',
      z.object({ enabled: z.boolean() }),
      {
        method: 'PATCH',
        body: JSON.stringify({ enabled }),
      }
    );
  },
};
