import { useEffect, useState } from 'react';
import { api, tryRequest, type HealthResponse } from '@/lib/api';
import type { ConnectionStatus } from '@/hooks/useConversation';
import type { Percept, RouteMode, TraceMessage } from '@/types/protocol.gen';

export interface DevHudProps {
  open: boolean;
  onClose: () => void;
  connectionStatus: ConnectionStatus;
  sessionId: string | null;
  profileVersion: number | null;
  activeRoute: RouteMode | null;
  rttMs: number | null;
  traces: TraceMessage[];
  latestPercept: Omit<Percept, 'type'> | null;
  workerRestarts: number;
}

export function DevHud({
  open,
  onClose,
  connectionStatus,
  sessionId,
  profileVersion,
  activeRoute,
  rttMs,
  traces,
  latestPercept,
  workerRestarts,
}: DevHudProps) {
  const [health, setHealth] = useState<HealthResponse | null>(null);

  useEffect(() => {
    if (!open) return;
    void tryRequest(() => api.getHealth(), null).then((res) => setHealth(res.data));
  }, [open]);

  if (!open) return null;

  const latestTrace = traces[0];

  return (
    <div
      role="dialog"
      aria-label="Developer HUD"
      className="fixed bottom-16 right-4 z-50 w-80 rounded border border-room-line bg-room-soft/95 p-3 font-mono text-[11px] text-ink-dim"
    >
      <div className="mb-2 flex items-center justify-between border-b border-room-line pb-1">
        <span className="text-ember">dev hud (?)</span>
        <button type="button" onClick={onClose} className="text-ink-faint hover:text-ink">
          close
        </button>
      </div>

      <div className="space-y-1">
        <div>
          ws: {connectionStatus} · rtt: {rttMs ?? '—'} ms
        </div>
        <div>
          session: {sessionId ?? '—'} · v{profileVersion ?? '—'} · route: {activeRoute ?? '—'}
        </div>
        <div>
          percept: {latestPercept ? `${latestPercept.quality.fps} fps / ${latestPercept.quality.latencyMs} ms / drop ${latestPercept.quality.dropped}` : 'off'} (restarts: {workerRestarts})
        </div>
        {health && (
          <div>
            health: {health.status}
            {health.vram ? ` · vram ${health.vram.used_mb}/${health.vram.total_mb} MB` : ''}
            {health.profile ? ` · profile ${health.profile}` : ''}
          </div>
        )}
        {latestTrace && (
          <div className="mt-2 border-t border-room-line pt-1">
            <div className="text-ink-faint">turn {latestTrace.turn_id}:</div>
            {Object.entries(latestTrace.stages).map(([k, v]) => (
              <div key={k} className="flex justify-between">
                <span>{k}</span>
                <span className="text-ink">{String(v)}</span>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
