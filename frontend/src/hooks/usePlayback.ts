import { useCallback, useRef, useState } from 'react';

const TTS_SAMPLE_RATE = 24000;

export interface PlaybackStamp {
  turn_id: string;
  chunk_seq: number;
  started_at: number;
  ended_at: number | null;
}

export interface PlaybackMeta {
  turnId?: string;
  chunkSeq?: number;
}

export interface Playback {
  /** Queue a chunk of 24kHz int16 PCM for gapless playback. */
  enqueue: (pcm: ArrayBuffer, meta?: PlaybackMeta) => void;
  /** Stop immediately and drop everything queued (barge-in). */
  flush: () => void;
  isPlaying: boolean;
  muted: boolean;
  setMuted: (muted: boolean) => void;
  analyser: AnalyserNode | null;
}

export function usePlayback(onStamp?: (stamp: PlaybackStamp) => void): Playback {
  const ctxRef = useRef<AudioContext | null>(null);
  const analyserRef = useRef<AnalyserNode | null>(null);
  const cursorRef = useRef(0);
  const sourcesRef = useRef(new Set<AudioBufferSourceNode>());
  const mutedRef = useRef(false);
  const onStampRef = useRef(onStamp);
  onStampRef.current = onStamp;

  const [isPlaying, setIsPlaying] = useState(false);
  const [muted, setMutedState] = useState(false);
  const [analyser, setAnalyser] = useState<AnalyserNode | null>(null);

  const ensureContext = (): { ctx: AudioContext; analyser: AnalyserNode } => {
    if (!ctxRef.current || ctxRef.current.state === 'closed') {
      const ctx = new AudioContext({ sampleRate: TTS_SAMPLE_RATE });
      const node = ctx.createAnalyser();
      node.fftSize = 512;
      node.connect(ctx.destination);
      ctxRef.current = ctx;
      analyserRef.current = node;
      cursorRef.current = 0;
      setAnalyser(node);
    }
    if (ctxRef.current.state === 'suspended') void ctxRef.current.resume();
    return { ctx: ctxRef.current, analyser: analyserRef.current! };
  };

  const enqueue = useCallback((pcm: ArrayBuffer, meta?: PlaybackMeta) => {
    if (mutedRef.current || pcm.byteLength < 2) return;
    const { ctx, analyser: analyserNode } = ensureContext();

    const int16 = new Int16Array(pcm);
    const buffer = ctx.createBuffer(1, int16.length, TTS_SAMPLE_RATE);
    const channel = buffer.getChannelData(0);
    for (let i = 0; i < int16.length; i++) channel[i] = int16[i] / 32768;

    const source = ctx.createBufferSource();
    source.buffer = buffer;
    source.connect(analyserNode);

    const startAt = Math.max(ctx.currentTime + 0.02, cursorRef.current);
    cursorRef.current = startAt + buffer.duration;
    sourcesRef.current.add(source);
    setIsPlaying(true);

    const wallStartedAt = performance.now() + Math.max(0, (startAt - ctx.currentTime) * 1000);
    if (meta?.turnId !== undefined && meta?.chunkSeq !== undefined) {
      onStampRef.current?.({
        turn_id: meta.turnId,
        chunk_seq: meta.chunkSeq,
        started_at: wallStartedAt,
        ended_at: null,
      });
    }

    source.onended = () => {
      sourcesRef.current.delete(source);
      if (sourcesRef.current.size === 0) setIsPlaying(false);
      if (meta?.turnId !== undefined && meta?.chunkSeq !== undefined) {
        onStampRef.current?.({
          turn_id: meta.turnId,
          chunk_seq: meta.chunkSeq,
          started_at: wallStartedAt,
          ended_at: performance.now(),
        });
      }
    };
    source.start(startAt);
  }, []);

  const flush = useCallback(() => {
    for (const source of sourcesRef.current) {
      source.onended = null;
      try {
        source.stop();
      } catch {
        // already stopped
      }
    }
    sourcesRef.current.clear();
    cursorRef.current = 0;
    setIsPlaying(false);
  }, []);

  const setMuted = useCallback(
    (value: boolean) => {
      mutedRef.current = value;
      setMutedState(value);
      if (value) flush();
    },
    [flush]
  );

  return { enqueue, flush, isPlaying, muted, setMuted, analyser };
}
