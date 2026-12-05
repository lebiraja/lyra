import { useEffect, useState } from 'react';
import type { MemoryMarginNote, ServerPerceptionSummary } from '@/hooks/useConversation';
import { TamilText } from '@/components/ui/TamilText';

const NOTE_TTL_MS = 20_000;

export interface SeeNote {
  id: string;
  label: string;
  cues: string[];
  receivedAt: number;
}

export interface LeftMarginProps {
  perception: ServerPerceptionSummary | null;
  sceneNote: { note: string; receivedAt: number } | null;
  dismissedIds: Set<string>;
  onDismiss: (id: string, label: string) => void;
}

export function LeftMargin({
  perception,
  sceneNote,
  dismissedIds,
  onDismiss,
}: LeftMarginProps) {
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 2000);
    return () => clearInterval(timer);
  }, []);

  const rawNotes: SeeNote[] = [];
  if (sceneNote && now - sceneNote.receivedAt < NOTE_TTL_MS) {
    rawNotes.push({
      id: `scene-${sceneNote.receivedAt}`,
      label: sceneNote.note,
      cues: ['local VLM glance'],
      receivedAt: sceneNote.receivedAt,
    });
  }
  if (perception && now - perception.receivedAt < NOTE_TTL_MS) {
    if (perception.tired) {
      rawNotes.push({
        id: 'perc-tired',
        label: 'looks tired',
        cues: perception.cues.length > 0 ? perception.cues : ['eye closure / yawns'],
        receivedAt: perception.receivedAt,
      });
    }
    if (perception.face_affect && perception.face_affect !== 'neutral') {
      rawNotes.push({
        id: `perc-affect-${perception.face_affect}`,
        label: perception.face_affect,
        cues: perception.cues.length > 0 ? perception.cues : ['facial blendshapes'],
        receivedAt: perception.receivedAt,
      });
    }
    if (!perception.attention && perception.present) {
      rawNotes.push({
        id: 'perc-away',
        label: 'looking away',
        cues: ['head yaw / pitch'],
        receivedAt: perception.receivedAt,
      });
    }
  }

  const visible = rawNotes.filter((n) => !dismissedIds.has(n.id)).slice(0, 3);

  return (
    <div className="space-y-2 text-left text-xs text-ink-dim italic">
      {visible.map((note) => {
        const isExpanded = expandedId === note.id;
        return (
          <div key={note.id} className="margin-note">
            <button
              type="button"
              onClick={() => setExpandedId(isExpanded ? null : note.id)}
              className="text-left hover:text-ink"
            >
              {note.label}
            </button>
            {isExpanded && (
              <div className="mt-1 space-y-1 border-l border-room-line pl-2 not-italic">
                <p className="text-[11px] text-ink-faint">
                  why: {note.cues.join(', ')}
                </p>
                <button
                  type="button"
                  onClick={() => onDismiss(note.id, note.label)}
                  className="text-[11px] text-ember-soft hover:text-ember"
                >
                  not {note.label} · dismiss
                </button>
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}

export interface RightMarginProps {
  notes: MemoryMarginNote[];
  onOpenNotebook: () => void;
}

export function RightMargin({ notes, onOpenNotebook }: RightMarginProps) {
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 2000);
    return () => clearInterval(timer);
  }, []);

  const visible = notes.filter((n) => now - n.receivedAt < NOTE_TTL_MS).slice(0, 3);

  return (
    <div className="space-y-2 text-right text-xs text-ink-dim italic">
      {visible.map((note) => (
        <button
          key={note.id}
          type="button"
          onClick={onOpenNotebook}
          className="margin-note block w-full text-right hover:text-ember"
        >
          <span className="text-ink-faint">remembered: </span>
          <TamilText text={note.label} />
        </button>
      ))}
    </div>
  );
}
