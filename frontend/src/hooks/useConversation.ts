import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '@/lib/api';
import { packKeyframeJpeg, packMicPcm16, turnIdHash, unpackBinaryFrame } from '@/lib/binary';
import {
  BinaryTag,
  CloseCode,
  PROTOCOL_VERSION,
  serverMessageSchema,
  type ClientMessage,
  type ConversationState,
  type LangPin,
  type Percept,
  type RequestKeyframeMessage,
  type RouteMode,
  type TraceMessage,
} from '@/types/protocol.gen';
import type { PlaybackStamp } from './usePlayback';

export const SESSION_KEY = 'lyra.session';
const LEGACY_SESSION_KEY = 'medusa.session';

const RECONNECT_BACKOFF_MS = [500, 1000, 2000, 4000, 8000] as const;

/** One-time move of the pre-rename key (D-41). */
function migrateSessionKey(): void {
  try {
    const old = localStorage.getItem(LEGACY_SESSION_KEY);
    if (old === null) return;
    if (localStorage.getItem(SESSION_KEY) === null) localStorage.setItem(SESSION_KEY, old);
    localStorage.removeItem(LEGACY_SESSION_KEY);
  } catch {
    // ignore storage errors in restricted environments
  }
}
migrateSessionKey();

export interface ChatLine {
  id: string;
  turnId?: string;
  role: 'user' | 'assistant';
  content: string;
  lang?: string;
  route?: RouteMode;
}

export interface MemoryMarginNote {
  id: string;
  op: string;
  label: string;
  item: Record<string, unknown>;
  receivedAt: number;
}

export interface ServerPerceptionSummary {
  present: boolean;
  attention: boolean;
  tired: boolean;
  face_affect: string | null;
  cues: string[];
  receivedAt: number;
}

export interface ConversationError {
  code: string;
  message: string;
  retryable: boolean;
}

export type ConnectionStatus =
  | 'idle'
  | 'connecting'
  | 'connected'
  | 'reconnecting'
  | 'closed_reload'
  | 'closed_taken_over';

export interface Conversation {
  state: ConversationState | 'idle' | 'connecting';
  connectionStatus: ConnectionStatus;
  lines: ChatLine[];
  streaming: string;
  activeTurnId: string | null;
  activeRoute: RouteMode | null;
  sessionId: string | null;
  profileVersion: number | null;
  langPin: LangPin;
  detectedLang: { lang: string; ratio: number } | null;
  quietMinutes: number;
  voiceDegradedReason: string | null;
  sceneNote: { note: string; receivedAt: number } | null;
  serverPerception: ServerPerceptionSummary | null;
  memoryNotes: MemoryMarginNote[];
  traces: TraceMessage[];
  rttMs: number | null;
  error: ConversationError | null;
  banner: string | null;
  connect: (opts?: { sessionId?: string | null; camera?: boolean; langPin?: LangPin }) => void;
  disconnect: () => void;
  sendAudio: (pcm: ArrayBuffer) => void;
  sendKeyframe: (jpeg: ArrayBuffer) => void;
  sendPercept: (percept: Omit<Percept, 'type'>) => void;
  sendText: (text: string) => void;
  setMuted: (muted: boolean) => void;
  setCamera: (on: boolean) => void;
  setLang: (pin: LangPin) => void;
  setQuiet: (minutes: number) => void;
  sendPlayback: (stamp: PlaybackStamp) => void;
  sendPing: () => void;
  switchSession: (sessionId: string | null) => Promise<void>;
}

export interface ConversationCallbacks {
  onAudio: (pcm: ArrayBuffer, meta: { turnId?: string; chunkSeq: number; turnHash: number | null }) => void;
  onInterrupted: () => void;
  onRequestKeyframe?: (req: RequestKeyframeMessage) => void;
  wsFactory?: (url: string) => WebSocket;
}

let lineSeq = 0;
const nextLineId = () => `line-${++lineSeq}`;

export function useConversation({
  onAudio,
  onInterrupted,
  onRequestKeyframe,
  wsFactory,
}: ConversationCallbacks): Conversation {
  const [state, setState] = useState<ConversationState | 'idle' | 'connecting'>('idle');
  const [connectionStatus, setConnectionStatus] = useState<ConnectionStatus>('idle');
  const [lines, setLines] = useState<ChatLine[]>([]);
  const [streaming, setStreaming] = useState('');
  const [activeTurnId, setActiveTurnId] = useState<string | null>(null);
  const [activeRoute, setActiveRoute] = useState<RouteMode | null>(null);
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [profileVersion, setProfileVersion] = useState<number | null>(null);
  const [langPin, setLangPinState] = useState<LangPin>('auto');
  const [detectedLang, setDetectedLang] = useState<{ lang: string; ratio: number } | null>(null);
  const [quietMinutes, setQuietMinutes] = useState(0);
  const [voiceDegradedReason, setVoiceDegradedReason] = useState<string | null>(null);
  const [sceneNote, setSceneNote] = useState<{ note: string; receivedAt: number } | null>(null);
  const [serverPerception, setServerPerception] = useState<ServerPerceptionSummary | null>(null);
  const [memoryNotes, setMemoryNotes] = useState<MemoryMarginNote[]>([]);
  const [traces, setTraces] = useState<TraceMessage[]>([]);
  const [rttMs, setRttMs] = useState<number | null>(null);
  const [error, setError] = useState<ConversationError | null>(null);
  const [banner, setBanner] = useState<string | null>(null);

  const wsRef = useRef<WebSocket | null>(null);
  const reconnectTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const reconnectAttemptRef = useRef(0);
  const intentionalCloseRef = useRef(false);

  const callbacksRef = useRef({ onAudio, onInterrupted, onRequestKeyframe, wsFactory });
  callbacksRef.current = { onAudio, onInterrupted, onRequestKeyframe, wsFactory };

  const streamingRef = useRef('');
  const activeTurnIdRef = useRef<string | null>(null);
  const interruptedHashesRef = useRef<Set<number>>(new Set());
  const micSeqRef = useRef(0);
  const keyframeSeqRef = useRef(0);

  const helloOptsRef = useRef<{ session_id: string | null; camera: boolean; lang_pin: LangPin }>({
    session_id: null,
    camera: false,
    lang_pin: 'auto',
  });

  const sendJson = useCallback((msg: ClientMessage) => {
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(msg));
    }
  }, []);

  const loadHistory = useCallback(async (id: string) => {
    try {
      const messages = await api.getMessages(id);
      setLines(
        messages.map((m) => ({
          id: m.id ?? nextLineId(),
          role: m.role,
          content: m.content,
          lang: m.lang,
        }))
      );
    } catch {
      setLines([]);
    }
  }, []);

  const openSocket = useCallback(() => {
    const existing = wsRef.current;
    if (existing && (existing.readyState === WebSocket.OPEN || existing.readyState === WebSocket.CONNECTING)) {
      return;
    }

    intentionalCloseRef.current = false;
    setState('connecting');
    setConnectionStatus(reconnectAttemptRef.current > 0 ? 'reconnecting' : 'connecting');

    const proto = window.location.protocol === 'https:' ? 'wss' : 'ws';
    const url = `${proto}://${window.location.host}/ws/chat`;
    const ws = callbacksRef.current.wsFactory
      ? callbacksRef.current.wsFactory(url)
      : new WebSocket(url);
    ws.binaryType = 'arraybuffer';
    wsRef.current = ws;

    ws.onopen = () => {
      reconnectAttemptRef.current = 0;
      setConnectionStatus('connected');
      setError(null);
      setBanner(null);

      let storedSession: string | null = null;
      try {
        storedSession = localStorage.getItem(SESSION_KEY);
      } catch {
        storedSession = null;
      }

      const opts = helloOptsRef.current;
      const hello: ClientMessage = {
        type: 'hello',
        protocol: PROTOCOL_VERSION,
        session_id: opts.session_id ?? storedSession,
        camera: opts.camera,
        lang_pin: opts.lang_pin,
      };
      ws.send(JSON.stringify(hello));
    };

    ws.onmessage = (event: MessageEvent) => {
      if (event.data instanceof ArrayBuffer) {
        try {
          const frame = unpackBinaryFrame(event.data);
          if (frame.tag === BinaryTag.TTS_PCM16) {
            if (frame.turnHash !== null && interruptedHashesRef.current.has(frame.turnHash)) {
              return; // Drop stale 0x02 audio after `interrupted`
            }
            callbacksRef.current.onAudio(frame.payload, {
              turnId: activeTurnIdRef.current ?? undefined,
              chunkSeq: Number(frame.seq),
              turnHash: frame.turnHash,
            });
          }
        } catch {
          // Ignore malformed binary frame
        }
        return;
      }

      let rawJson: unknown;
      try {
        rawJson = JSON.parse(event.data as string);
      } catch {
        return;
      }

      const parsed = serverMessageSchema.safeParse(rawJson);
      if (!parsed.success) return;
      const msg = parsed.data;

      switch (msg.type) {
        case 'session':
          setSessionId(msg.session_id);
          setProfileVersion(msg.profile_version);
          helloOptsRef.current.session_id = msg.session_id;
          try {
            localStorage.setItem(SESSION_KEY, msg.session_id);
          } catch {
            // ignore storage errors
          }
          void loadHistory(msg.session_id);
          break;

        case 'state':
          setState(msg.state);
          break;

        case 'user_transcript':
          setDetectedLang({ lang: msg.lang, ratio: msg.ratio });
          setLines((prev) => [
            ...prev,
            {
              id: nextLineId(),
              turnId: msg.turn_id,
              role: 'user',
              content: msg.text,
              lang: msg.lang,
            },
          ]);
          break;

        case 'assistant_delta':
          activeTurnIdRef.current = msg.turn_id;
          setActiveTurnId(msg.turn_id);
          streamingRef.current += msg.text;
          setStreaming(streamingRef.current);
          break;

        case 'assistant_done':
          streamingRef.current = '';
          setStreaming('');
          activeTurnIdRef.current = msg.turn_id;
          setActiveTurnId(msg.turn_id);
          setActiveRoute(msg.route);
          setLines((prev) => [
            ...prev,
            {
              id: nextLineId(),
              turnId: msg.turn_id,
              role: 'assistant',
              content: msg.text,
              route: msg.route,
            },
          ]);
          break;

        case 'route':
          activeTurnIdRef.current = msg.turn_id;
          setActiveTurnId(msg.turn_id);
          setActiveRoute(msg.mode);
          break;

        case 'interrupted':
          interruptedHashesRef.current.add(turnIdHash(msg.turn_id));
          if (streamingRef.current) {
            const partial = streamingRef.current;
            setLines((prev) => [
              ...prev,
              { id: nextLineId(), turnId: msg.turn_id, role: 'assistant', content: partial },
            ]);
          }
          streamingRef.current = '';
          setStreaming('');
          callbacksRef.current.onInterrupted();
          break;

        case 'request_keyframe':
          callbacksRef.current.onRequestKeyframe?.(msg);
          break;

        case 'scene':
          setSceneNote({ note: msg.note, receivedAt: Date.now() });
          break;

        case 'perception':
          setServerPerception({
            present: msg.present,
            attention: msg.attention,
            tired: msg.tired,
            face_affect: msg.face_affect ?? null,
            cues: msg.cues ?? [],
            receivedAt: Date.now(),
          });
          break;

        case 'memory_event': {
          const itemObj = msg.item;
          const label =
            typeof itemObj.label === 'string'
              ? itemObj.label
              : typeof itemObj.text === 'string'
                ? itemObj.text
                : typeof itemObj.object === 'string'
                  ? itemObj.object
                  : msg.op;
          setMemoryNotes((prev) => [
            {
              id: typeof itemObj.id === 'string' ? itemObj.id : nextLineId(),
              op: msg.op,
              label,
              item: itemObj,
              receivedAt: Date.now(),
            },
            ...prev.slice(0, 9),
          ]);
          break;
        }

        case 'initiative':
          setBanner(msg.reason);
          break;

        case 'voice_degraded':
          setVoiceDegradedReason(msg.reason);
          break;

        case 'trace':
          setTraces((prev) => [msg, ...prev.slice(0, 19)]);
          break;

        case 'error':
          setError({ code: msg.code, message: msg.message, retryable: msg.retryable });
          break;

        case 'pong':
          setRttMs(Math.max(0, Math.round(performance.now() - msg.t)));
          break;
      }
    };

    ws.onclose = (ev: CloseEvent) => {
      wsRef.current = null;

      if (ev.code === CloseCode.PROTOCOL_MISMATCH) {
        setConnectionStatus('closed_reload');
        setState('idle');
        setBanner('app updated, reload');
        return;
      }
      if (ev.code === CloseCode.TAKEN_OVER) {
        setConnectionStatus('closed_taken_over');
        setState('idle');
        setBanner('moved to another tab');
        return;
      }
      if (intentionalCloseRef.current || ev.code === 1000) {
        setConnectionStatus('idle');
        setState('idle');
        return;
      }

      // E3: backoff 0.5 -> 1 -> 2 -> 4 -> 8 s resuming session_id
      const attempt = reconnectAttemptRef.current;
      const delay = RECONNECT_BACKOFF_MS[Math.min(attempt, RECONNECT_BACKOFF_MS.length - 1)];
      reconnectAttemptRef.current = attempt + 1;
      setConnectionStatus('reconnecting');
      setBanner('reconnecting…');

      if (reconnectTimerRef.current !== null) {
        clearTimeout(reconnectTimerRef.current);
      }
      reconnectTimerRef.current = setTimeout(() => {
        reconnectTimerRef.current = null;
        openSocket();
      }, delay);
    };
  }, [loadHistory]);

  useEffect(() => {
    return () => {
      intentionalCloseRef.current = true;
      if (reconnectTimerRef.current !== null) {
        clearTimeout(reconnectTimerRef.current);
      }
      wsRef.current?.close(1000);
    };
  }, []);

  const connect = useCallback(
    (opts?: { sessionId?: string | null; camera?: boolean; langPin?: LangPin }) => {
      if (opts?.sessionId !== undefined) {
        helloOptsRef.current.session_id = opts.sessionId;
      }
      if (opts?.camera !== undefined) {
        helloOptsRef.current.camera = opts.camera;
      }
      if (opts?.langPin !== undefined) {
        helloOptsRef.current.lang_pin = opts.langPin;
        setLangPinState(opts.langPin);
      }
      reconnectAttemptRef.current = 0;
      openSocket();
    },
    [openSocket]
  );

  const disconnect = useCallback(() => {
    intentionalCloseRef.current = true;
    if (reconnectTimerRef.current !== null) {
      clearTimeout(reconnectTimerRef.current);
      reconnectTimerRef.current = null;
    }
    wsRef.current?.close(1000);
    wsRef.current = null;
    setConnectionStatus('idle');
    setState('idle');
  }, []);

  const sendAudio = useCallback((pcm: ArrayBuffer) => {
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      const seq = ++micSeqRef.current;
      ws.send(packMicPcm16(seq, pcm));
    }
  }, []);

  const sendKeyframe = useCallback((jpeg: ArrayBuffer) => {
    const ws = wsRef.current;
    if (ws && ws.readyState === WebSocket.OPEN) {
      const seq = ++keyframeSeqRef.current;
      ws.send(packKeyframeJpeg(seq, jpeg));
    }
  }, []);

  const sendPercept = useCallback(
    (percept: Omit<Percept, 'type'>) => {
      sendJson({ type: 'percept', ...percept });
    },
    [sendJson]
  );

  const sendText = useCallback(
    (text: string) => {
      const trimmed = text.trim();
      if (!trimmed) return;
      sendJson({ type: 'user_text', text: trimmed });
    },
    [sendJson]
  );

  const setMuted = useCallback(
    (muted: boolean) => {
      sendJson({ type: 'mute', muted });
    },
    [sendJson]
  );

  const setCamera = useCallback(
    (on: boolean) => {
      helloOptsRef.current.camera = on;
      sendJson({ type: 'camera', on });
    },
    [sendJson]
  );

  const setLang = useCallback(
    (pin: LangPin) => {
      helloOptsRef.current.lang_pin = pin;
      setLangPinState(pin);
      sendJson({ type: 'set_lang', pin });
    },
    [sendJson]
  );

  const setQuiet = useCallback(
    (minutes: number) => {
      const clamped = Math.max(0, Math.round(minutes));
      setQuietMinutes(clamped);
      sendJson({ type: 'quiet', minutes: clamped });
    },
    [sendJson]
  );

  const sendPlayback = useCallback(
    (stamp: PlaybackStamp) => {
      sendJson({ type: 'playback', ...stamp });
    },
    [sendJson]
  );

  const sendPing = useCallback(() => {
    sendJson({ type: 'ping', t: performance.now() });
  }, [sendJson]);

  const switchSession = useCallback(
    async (newSessionId: string | null) => {
      helloOptsRef.current.session_id = newSessionId;
      try {
        if (newSessionId === null) {
          localStorage.removeItem(SESSION_KEY);
        } else {
          localStorage.setItem(SESSION_KEY, newSessionId);
        }
      } catch {
        // ignore storage errors
      }
      setLines([]);
      streamingRef.current = '';
      setStreaming('');
      setSessionId(newSessionId);

      intentionalCloseRef.current = true;
      if (reconnectTimerRef.current !== null) {
        clearTimeout(reconnectTimerRef.current);
        reconnectTimerRef.current = null;
      }
      wsRef.current?.close(1000);
      wsRef.current = null;
      reconnectAttemptRef.current = 0;
      openSocket();
    },
    [openSocket]
  );

  return {
    state,
    connectionStatus,
    lines,
    streaming,
    activeTurnId,
    activeRoute,
    sessionId,
    profileVersion,
    langPin,
    detectedLang,
    quietMinutes,
    voiceDegradedReason,
    sceneNote,
    serverPerception,
    memoryNotes,
    traces,
    rttMs,
    error,
    banner,
    connect,
    disconnect,
    sendAudio,
    sendKeyframe,
    sendPercept,
    sendText,
    setMuted,
    setCamera,
    setLang,
    setQuiet,
    sendPlayback,
    sendPing,
    switchSession,
  };
}
