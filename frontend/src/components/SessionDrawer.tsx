import { useEffect, useState } from 'react';
import { Drawer } from '@/components/ui/Drawer';
import { api, tryRequest, type Session } from '@/lib/api';

interface SessionDrawerProps {
  open: boolean;
  onClose: () => void;
  currentSessionId: string | null;
  onSelect: (sessionId: string) => void;
  onNewConversation: () => void;
}

export function SessionDrawer({
  open,
  onClose,
  currentSessionId,
  onSelect,
  onNewConversation,
}: SessionDrawerProps) {
  const [sessions, setSessions] = useState<Session[]>([]);

  useEffect(() => {
    if (open) {
      void tryRequest(() => api.listSessions(), []).then((res) => setSessions(res.data));
    }
  }, [open]);

  const handleDelete = async (id: string) => {
    await api.deleteSession(id).catch(() => undefined);
    setSessions((prev) => prev.filter((s) => s.id !== id));
    if (id === currentSessionId) onNewConversation();
  };

  return (
    <Drawer open={open} onClose={onClose} side="left" title="conversations">
      <button
        type="button"
        onClick={() => {
          onNewConversation();
          onClose();
        }}
        className="mb-3 w-full rounded border border-room-line px-3 py-2 text-left text-sm text-ember hover:bg-room"
      >
        + new conversation
      </button>

      <div className="space-y-1">
        {sessions.map((session) => (
          <div
            key={session.id}
            className={`group flex items-center gap-2 rounded px-3 py-2 ${
              session.id === currentSessionId ? 'bg-room' : 'hover:bg-room'
            }`}
          >
            <button
              type="button"
              className="flex-1 truncate text-left hover:text-ink"
              onClick={() => {
                onSelect(session.id);
                onClose();
              }}
            >
              <span className="block truncate text-sm text-ink-dim">{session.title}</span>
            </button>
            <button
              type="button"
              onClick={() => void handleDelete(session.id)}
              className="hidden text-xs text-ink-faint hover:text-ember group-hover:block"
              aria-label={`Delete ${session.title}`}
            >
              del
            </button>
          </div>
        ))}
        {sessions.length === 0 && (
          <p className="px-3 py-2 text-sm text-ink-faint">nothing yet.</p>
        )}
      </div>
    </Drawer>
  );
}
