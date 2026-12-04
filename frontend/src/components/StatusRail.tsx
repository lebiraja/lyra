import { useEffect, useRef, useState } from 'react';
import { Keyboard, Volume2, VolumeX } from 'lucide-react';
import type { LangPin } from '@/types/protocol.gen';

export interface StatusRailProps {
  cameraOn: boolean;
  cameraNotice: string | null;
  stream: MediaStream | null;
  lastShutterAt: number | null;
  onToggleCamera: () => void;
  langPin: LangPin;
  detectedLang: { lang: string; ratio: number } | null;
  onCycleLang: () => void;
  quietMinutes: number;
  onToggleQuiet: () => void;
  muted: boolean;
  onToggleMute: () => void;
  onSendText: (text: string) => void;
  forceTypeOpen?: boolean;
}

export function StatusRail({
  cameraOn,
  cameraNotice,
  stream,
  lastShutterAt,
  onToggleCamera,
  langPin,
  detectedLang,
  onCycleLang,
  quietMinutes,
  onToggleQuiet,
  muted,
  onToggleMute,
  onSendText,
  forceTypeOpen = false,
}: StatusRailProps) {
  const [typeOpen, setTypeOpen] = useState(forceTypeOpen);
  const [selfView, setSelfView] = useState(false);
  const [shutterFlash, setShutterFlash] = useState(false);
  const [draft, setDraft] = useState('');
  const videoRef = useRef<HTMLVideoElement | null>(null);

  useEffect(() => {
    if (forceTypeOpen) setTypeOpen(true);
  }, [forceTypeOpen]);

  useEffect(() => {
    if (!lastShutterAt) return;
    setShutterFlash(true);
    const t = setTimeout(() => setShutterFlash(false), 180);
    return () => clearTimeout(t);
  }, [lastShutterAt]);

  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    if (selfView && cameraOn && stream) {
      video.srcObject = stream;
      void Promise.resolve(video.play()).catch(() => {});
    } else {
      video.srcObject = null;
    }
  }, [selfView, cameraOn, stream]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = draft.trim();
    if (!trimmed) return;
    onSendText(trimmed);
    setDraft('');
  };

  const langLabel =
    langPin === 'auto' && detectedLang
      ? `auto: ${detectedLang.lang}`
      : langPin;

  return (
    <footer className="border-t border-room-line/60 px-4 py-3 sm:px-6">
      {selfView && cameraOn && (
        <div className="mb-2 flex justify-start">
          <div
            className={`relative overflow-hidden rounded border ${
              shutterFlash ? 'border-ember' : 'border-room-line'
            }`}
          >
            <video
              ref={videoRef}
              muted
              playsInline
              className="h-16 w-24 object-cover grayscale contrast-110"
            />
          </div>
        </div>
      )}

      {typeOpen && (
        <form onSubmit={handleSubmit} className="mb-2 flex items-center gap-2">
          <input
            type="text"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder="type to lyra…"
            aria-label="Message to Lyra"
            className="flex-1 rounded border border-room-line bg-room-soft px-3 py-1.5 text-sm text-ink placeholder:text-ink-faint focus:border-ember-soft focus:outline-none"
          />
          <button
            type="submit"
            className="rounded border border-room-line px-3 py-1.5 text-xs text-ink-dim hover:border-ember-soft hover:text-ember"
          >
            send
          </button>
        </form>
      )}

      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 text-xs text-ink-dim">
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={onToggleCamera}
            aria-pressed={cameraOn}
            className="inline-flex items-center gap-1.5 hover:text-ink"
          >
            <span
              className={`h-2 w-2 rounded-full ${
                cameraOn ? 'bg-ember' : 'bg-ink-faint'
              }`}
            />
            <span>{cameraOn ? 'camera on' : 'camera off'}</span>
          </button>

          {cameraNotice && (
            <span className="text-ember-soft">{cameraNotice}</span>
          )}

          {cameraOn && (
            <button
              type="button"
              onClick={() => setSelfView((v) => !v)}
              className="text-ink-faint hover:text-ink-dim"
            >
              {selfView ? 'hide self' : 'self-view'}
            </button>
          )}
        </div>

        <div className="flex items-center gap-4">
          <button
            type="button"
            onClick={onCycleLang}
            title="Cycle language pin (auto / en / ta)"
            className="hover:text-ink"
          >
            {langLabel}
          </button>

          <button
            type="button"
            onClick={onToggleQuiet}
            aria-pressed={quietMinutes > 0}
            className={quietMinutes > 0 ? 'text-ember' : 'hover:text-ink'}
          >
            {quietMinutes > 0 ? `quiet (${quietMinutes}m)` : 'quiet'}
          </button>

          <button
            type="button"
            onClick={onToggleMute}
            aria-pressed={muted}
            aria-label={muted ? 'Unmute voice' : 'Mute voice'}
            className="inline-flex items-center gap-1 hover:text-ink"
          >
            {muted ? <VolumeX className="h-3.5 w-3.5 text-ember" /> : <Volume2 className="h-3.5 w-3.5" />}
            <span>{muted ? 'muted' : 'voice'}</span>
          </button>

          <button
            type="button"
            onClick={() => setTypeOpen((v) => !v)}
            aria-pressed={typeOpen}
            className="inline-flex items-center gap-1 hover:text-ink"
          >
            <Keyboard className="h-3.5 w-3.5" />
            <span>type</span>
          </button>
        </div>
      </div>
    </footer>
  );
}
