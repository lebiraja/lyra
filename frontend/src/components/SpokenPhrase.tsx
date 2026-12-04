import { useEffect, useState } from 'react';
import { TamilText } from '@/components/ui/TamilText';
import type { ChatLine } from '@/hooks/useConversation';
import type { RouteMode } from '@/types/protocol.gen';

export interface SpokenPhraseProps {
  lines: ChatLine[];
  streaming: string;
  activeRoute: RouteMode | null;
  isSpeaking: boolean;
  transcriptOpen: boolean;
  onToggleTranscript: () => void;
}

export function SpokenPhrase({
  lines,
  streaming,
  activeRoute,
  isSpeaking,
  transcriptOpen,
  onToggleTranscript,
}: SpokenPhraseProps) {
  const latestAssistant = [...lines].reverse().find((l) => l.role === 'assistant');
  const currentPhrase = streaming || latestAssistant?.content || '';
  const earlierLines = lines.slice(-6, streaming ? undefined : -1);

  // Word-by-word highlight progression while speaking/streaming
  const words = currentPhrase ? currentPhrase.split(/\s+/) : [];
  const [litCount, setLitCount] = useState(0);

  useEffect(() => {
    if (!currentPhrase) {
      setLitCount(0);
      return;
    }
    if (!isSpeaking && !streaming) {
      setLitCount(words.length);
      return;
    }
    setLitCount((prev) => Math.min(words.length, Math.max(1, prev)));
    const timer = setInterval(() => {
      setLitCount((prev) => (prev < words.length ? prev + 1 : prev));
    }, 180);
    return () => clearInterval(timer);
  }, [currentPhrase, isSpeaking, streaming, words.length]);

  return (
    <div className="flex flex-col items-center text-center">
      {earlierLines.length > 0 && !transcriptOpen && (
        <div className="mb-4 max-w-xl space-y-1 opacity-40">
          {earlierLines.slice(-2).map((line) => (
            <p key={line.id} className="truncate text-xs text-ink-dim">
              {line.role === 'user' ? 'you: ' : ''}
              <TamilText text={line.content} />
            </p>
          ))}
        </div>
      )}

      <div className="min-h-[4.5rem] max-w-2xl">
        {currentPhrase ? (
          <p className="font-serif text-2xl leading-relaxed sm:text-3xl">
            {words.map((word, idx) => (
              <span
                key={`${idx}-${word}`}
                className={idx < litCount ? 'text-ink' : 'text-ink-dim/60'}
              >
                <TamilText text={word} />
                {idx < words.length - 1 ? ' ' : ''}
              </span>
            ))}
          </p>
        ) : (
          <p className="font-serif text-xl text-ink-faint italic">listening…</p>
        )}
        {activeRoute === 'think' && streaming === '' && isSpeaking && (
          <span className="mt-1 block text-xs text-ember-soft">thinking</span>
        )}
      </div>

      {lines.length > 0 && (
        <button
          type="button"
          onClick={onToggleTranscript}
          className="mt-3 text-xs text-ink-faint hover:text-ink-dim"
        >
          {transcriptOpen ? 'hide transcript' : `transcript (${lines.length})`}
        </button>
      )}

      {transcriptOpen && (
        <div className="mt-4 max-h-56 w-full max-w-xl space-y-2 overflow-y-auto border-t border-room-line pt-3 text-left">
          {lines.map((line) => (
            <div key={line.id} className="text-sm leading-relaxed">
              <span className="mr-2 text-xs text-ink-faint">
                {line.role === 'user' ? 'you' : 'lyra'}
              </span>
              <span className={line.role === 'user' ? 'text-ink-dim' : 'text-ink'}>
                <TamilText text={line.content} />
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
