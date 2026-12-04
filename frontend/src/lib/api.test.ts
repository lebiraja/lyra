import { afterEach, describe, expect, it, vi } from 'vitest';
import { api, tryRequest } from './api';

describe('api client', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('returns fallback cleanly on 404 or network failure via tryRequest', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({ ok: false, status: 404 })
    );
    const res404 = await tryRequest(() => api.listFacts(), []);
    expect(res404).toEqual({ data: [], available: false });

    vi.stubGlobal(
      'fetch',
      vi.fn().mockRejectedValue(new Error('network down'))
    );
    const resOffline = await tryRequest(() => api.getBrainEgress(), {
      enabled: true,
      provider: 'anthropic',
      totals: { calls: 0, bytes_out: 0, tokens_in: 0, tokens_out: 0, cost_estimate: 0 },
      calls: [],
    });
    expect(resOffline.available).toBe(false);
    expect(resOffline.data.enabled).toBe(true);
  });

  it('parses /api/brain/egress with Zod', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({
          enabled: true,
          provider: 'anthropic',
          totals: {
            calls: 2,
            bytes_out: 1200,
            tokens_in: 300,
            tokens_out: 90,
            cost_estimate: 0.0025,
            daily_usd_cap: 5.0,
          },
          calls: [
            {
              ts: '2026-12-05T00:00:00Z',
              turn_id: 't-1',
              purpose: 'reply',
              provider: 'anthropic',
              model: 'claude-haiku',
              bytes_out: 600,
              tokens_in: 150,
              tokens_out: 45,
              cost_estimate: 0.0012,
            },
          ],
        }),
      })
    );

    const egress = await api.getBrainEgress();
    expect(egress.totals.calls).toBe(2);
    expect(egress.calls).toHaveLength(1);
    expect(egress.calls[0].model).toBe('claude-haiku');
  });
});
