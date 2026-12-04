import { useCallback, useEffect, useRef, useState } from 'react';
import { ArrivalScreen } from '@/components/ArrivalScreen';
import { DevHud } from '@/components/DevHud';
import { LeftMargin, RightMargin } from '@/components/MarginNotes';
import { NotebookDrawer } from '@/components/NotebookDrawer';
import { SessionDrawer } from '@/components/SessionDrawer';
import { SpokenPhrase } from '@/components/SpokenPhrase';
import { StatusRail } from '@/components/StatusRail';
import { VoiceLineCanvas } from '@/components/VoiceLineCanvas';
import { useConversation } from '@/hooks/useConversation';
import { useKeyframe } from '@/hooks/useKeyframe';
import { useMicStream } from '@/hooks/useMicStream';
import { usePerception } from '@/hooks/usePerception';
import { usePlayback } from '@/hooks/usePlayback';
import type { LangPin, RequestKeyframeMessage } from '@/types/protocol.gen';

const LANG_CYCLE: readonly LangPin[] = ['auto', 'en', 'ta'];

export function App() {
  const [started, setStarted] = useState(false);
  const [sessionsOpen, setSessionsOpen] = useState(false);
  const [notebookOpen, setNotebookOpen] = useState(false);
  const [transcriptOpen, setTranscriptOpen] = useState(false);
  const [devHudOpen, setDevHudOpen] = useState(false);
  const [dismissedSeeNotes, setDismissedSeeNotes] = useState<Set<string>>(() => new Set());

  const sendPlaybackRef = useRef<(stamp: { turn_id: string; chunk_seq: number; started_at: number; ended_at: number | null }) => void>(() => {});
  const playback = usePlayback((stamp) => sendPlaybackRef.current(stamp));

  const requestKeyframeRef = useRef<(req: RequestKeyframeMessage) => Promise<void>>(async () => {});

  const conv = useConversation({
    onAudio: (pcm, meta) => {
      playback.enqueue(pcm, { turnId: meta.turnId, chunkSeq: meta.chunkSeq });
    },
    onInterrupted: () => {
      playback.flush();
    },
    onRequestKeyframe: (req) => {
      void requestKeyframeRef.current(req);
    },
  });

  sendPlaybackRef.current = conv.sendPlayback;

  const mic = useMicStream(conv.sendAudio);
  const perception = usePerception({
    onPercept: conv.sendPercept,
    onCameraChange: conv.setCamera,
  });

  const keyframe = useKeyframe(perception.captureKeyframe, conv.sendKeyframe);
  requestKeyframeRef.current = keyframe.handleRequestKeyframe;

  // Toggle Dev HUD on `?` key when not typing in an input
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable)
      ) {
        return;
      }
      if (e.key === '?') {
        e.preventDefault();
        setDevHudOpen((v) => !v);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);

  const handleStart = useCallback(
    async ({ camera }: { camera: boolean }) => {
      setStarted(true);
      await mic.start();
      let camReady = false;
      if (camera) {
        camReady = await perception.setCamera(true);
      }
      conv.connect({ camera: camReady });
    },
    [conv, mic, perception]
  );

  const handleCycleLang = useCallback(() => {
    const idx = LANG_CYCLE.indexOf(conv.langPin);
    const next = LANG_CYCLE[(idx + 1) % LANG_CYCLE.length];
    conv.setLang(next);
  }, [conv]);

  const handleToggleQuiet = useCallback(() => {
    conv.setQuiet(conv.quietMinutes > 0 ? 0 : 15);
  }, [conv]);

  const handleToggleMute = useCallback(() => {
    const next = !playback.muted;
    playback.setMuted(next);
    conv.setMuted(next);
  }, [conv, playback]);

  const handleDismissSeeNote = useCallback((id: string) => {
    setDismissedSeeNotes((prev) => new Set(prev).add(id));
  }, []);

  const statusBanner =
    conv.banner ??
    (conv.voiceDegradedReason ? 'voice resting, reading mode' : null) ??
    mic.error ??
    conv.error?.message ??
    null;

  return (
    <div className="relative flex min-h-full flex-col bg-room text-ink">
      <header className="flex items-center justify-between px-4 py-3 sm:px-6">
        <button
          type="button"
          onClick={() => setSessionsOpen(true)}
          className="text-xs text-ink-dim hover:text-ink"
        >
          conversations
        </button>

        <span className="font-serif text-base text-ink-dim">Lyra</span>

        <button
          type="button"
          onClick={() => setNotebookOpen(true)}
          className="text-xs text-ink-dim hover:text-ink"
        >
          notebook
        </button>
      </header>

      {statusBanner && (
        <div
          role="status"
          className="mx-auto mb-2 rounded border border-room-line bg-room-soft px-3 py-1 text-xs text-ember"
        >
          {statusBanner}
        </div>
      )}

      {!started ? (
        <ArrivalScreen onStart={(opts) => void handleStart(opts)} />
      ) : (
        <>
          <main className="mx-auto grid w-full max-w-6xl flex-1 grid-cols-1 items-center gap-6 px-4 py-6 sm:px-6 md:grid-cols-[11rem_1fr_11rem]">
            <div className="order-2 md:order-1">
              <LeftMargin
                perception={conv.serverPerception}
                sceneNote={conv.sceneNote}
                dismissedIds={dismissedSeeNotes}
                onDismiss={handleDismissSeeNote}
              />
            </div>

            <div className="order-1 flex flex-col items-center gap-8 md:order-2">
              <SpokenPhrase
                lines={conv.lines}
                streaming={conv.streaming}
                activeRoute={conv.activeRoute}
                isSpeaking={playback.isPlaying || conv.state === 'speaking'}
                transcriptOpen={transcriptOpen}
                onToggleTranscript={() => setTranscriptOpen((v) => !v)}
              />

              <div className="w-full max-w-xl">
                <VoiceLineCanvas
                  state={conv.state}
                  micAnalyser={mic.analyser}
                  ttsAnalyser={playback.analyser}
                />
              </div>
            </div>

            <div className="order-3">
              <RightMargin
                notes={conv.memoryNotes}
                onOpenNotebook={() => setNotebookOpen(true)}
              />
            </div>
          </main>

          <StatusRail
            cameraOn={perception.cameraOn}
            cameraNotice={perception.notice}
            stream={perception.stream}
            lastShutterAt={keyframe.lastShutterAt}
            onToggleCamera={() => void perception.toggleCamera()}
            langPin={conv.langPin}
            detectedLang={conv.detectedLang}
            onCycleLang={handleCycleLang}
            quietMinutes={conv.quietMinutes}
            onToggleQuiet={handleToggleQuiet}
            muted={playback.muted}
            onToggleMute={handleToggleMute}
            onSendText={conv.sendText}
            forceTypeOpen={Boolean(mic.error)}
          />
        </>
      )}

      <SessionDrawer
        open={sessionsOpen}
        onClose={() => setSessionsOpen(false)}
        currentSessionId={conv.sessionId}
        onSelect={(id) => {
          setStarted(true);
          void conv.switchSession(id);
        }}
        onNewConversation={() => {
          setStarted(true);
          void conv.switchSession(null);
        }}
      />

      <NotebookDrawer open={notebookOpen} onClose={() => setNotebookOpen(false)} />

      <DevHud
        open={devHudOpen}
        onClose={() => setDevHudOpen(false)}
        connectionStatus={conv.connectionStatus}
        sessionId={conv.sessionId}
        profileVersion={conv.profileVersion}
        activeRoute={conv.activeRoute}
        rttMs={conv.rttMs}
        traces={conv.traces}
        latestPercept={perception.latestPercept}
        workerRestarts={perception.restarts}
      />
    </div>
  );
}

export default App;
