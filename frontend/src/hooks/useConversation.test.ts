import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { packTtsPcm16, turnIdHash, unpackBinaryFrame } from '@/lib/binary';
import { BinaryTag, CloseCode } from '@/types/protocol.gen';
import { SESSION_KEY, useConversation } from './useConversation';

class FakeWebSocket {
  static OPEN = 1;
  static CONNECTING = 0;
  static CLOSED = 3;

  readyState = FakeWebSocket.CONNECTING;
  binaryType = 'blob';
  sent: Array<string | ArrayBuffer> = [];
  onopen: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  closeCalls: Array<{ code?: number }> = [];

  open() {
    this.readyState = FakeWebSocket.OPEN;
    this.onopen?.(new Event('open'));
  }

  send(data: string | ArrayBuffer) {
    this.sent.push(data);
  }

  receiveJson(obj: unknown) {
    this.onmessage?.(new MessageEvent('message', { data: JSON.stringify(obj) }));
  }

  receiveBinary(buf: ArrayBuffer) {
    this.onmessage?.(new MessageEvent('message', { data: buf }));
  }

  close(code = 1000) {
    this.readyState = FakeWebSocket.CLOSED;
    this.closeCalls.push({ code });
    this.onclose?.({ code } as CloseEvent);
  }
}

describe('useConversation v4', () => {
  let sockets: FakeWebSocket[] = [];

  beforeEach(() => {
    vi.useFakeTimers();
    localStorage.clear();
    sockets = [];
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({ session_id: 's-1', messages: [] }),
      })
    );
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  const makeFactory = () => (_url: string) => {
    const ws = new FakeWebSocket();
    sockets.push(ws);
    return ws as unknown as WebSocket;
  };

  it('sends hello{protocol:4} on open and resumes session_id from localStorage', () => {
    localStorage.setItem(SESSION_KEY, 'saved-session-99');
    const onAudio = vi.fn();
    const onInterrupted = vi.fn();

    const { result } = renderHook(() =>
      useConversation({ onAudio, onInterrupted, wsFactory: makeFactory() })
    );

    act(() => {
      result.current.connect({ camera: true, langPin: 'ta' });
    });

    expect(sockets).toHaveLength(1);
    act(() => {
      sockets[0].open();
    });

    const hello = JSON.parse(sockets[0].sent[0] as string);
    expect(hello).toEqual({
      type: 'hello',
      protocol: 4,
      session_id: 'saved-session-99',
      camera: true,
      lang_pin: 'ta',
    });

    act(() => {
      sockets[0].receiveJson({ type: 'session', session_id: 's-new', profile_version: 3 });
    });
    expect(result.current.sessionId).toBe('s-new');
    expect(result.current.profileVersion).toBe(3);
    expect(localStorage.getItem(SESSION_KEY)).toBe('s-new');
  });

  it('packs 0x01 audio and drops stale 0x02 audio after interrupted', () => {
    const onAudio = vi.fn();
    const onInterrupted = vi.fn();
    const { result } = renderHook(() =>
      useConversation({ onAudio, onInterrupted, wsFactory: makeFactory() })
    );

    act(() => {
      result.current.connect();
    });
    act(() => {
      sockets[0].open();
    });

    // Outgoing mic PCM16 -> 0x01 tagged frame
    const micBuf = new Int16Array([100, -100]).buffer;
    act(() => {
      result.current.sendAudio(micBuf);
    });
    const sentFrame = unpackBinaryFrame(sockets[0].sent[1] as ArrayBuffer);
    expect(sentFrame.tag).toBe(BinaryTag.MIC_PCM16);
    expect(sentFrame.seq).toBe(1n);

    // Incoming TTS for turn-1 -> forwarded
    const t1Hash = turnIdHash('turn-1');
    const ttsBuf = new Int16Array([500, 600]).buffer;
    act(() => {
      sockets[0].receiveBinary(packTtsPcm16(1, t1Hash, ttsBuf));
    });
    expect(onAudio).toHaveBeenCalledTimes(1);

    // Interrupt turn-1 -> subsequent 0x02 for turn-1 is dropped
    act(() => {
      sockets[0].receiveJson({ type: 'interrupted', turn_id: 'turn-1' });
    });
    expect(onInterrupted).toHaveBeenCalledTimes(1);

    act(() => {
      sockets[0].receiveBinary(packTtsPcm16(2, t1Hash, ttsBuf));
    });
    expect(onAudio).toHaveBeenCalledTimes(1); // still 1

    // New turn-2 audio is accepted
    act(() => {
      sockets[0].receiveBinary(packTtsPcm16(3, turnIdHash('turn-2'), ttsBuf));
    });
    expect(onAudio).toHaveBeenCalledTimes(2);
  });

  it('reconnects with 0.5->1->2->4->8s backoff and stops on 4400 / 4409', () => {
    const { result } = renderHook(() =>
      useConversation({ onAudio: vi.fn(), onInterrupted: vi.fn(), wsFactory: makeFactory() })
    );

    act(() => {
      result.current.connect();
    });
    act(() => {
      sockets[0].open();
      sockets[0].receiveJson({ type: 'session', session_id: 's-resumed', profile_version: 1 });
    });

    // Unexpected drop -> 500ms
    act(() => {
      sockets[0].close(1006);
    });
    expect(result.current.connectionStatus).toBe('reconnecting');
    act(() => {
      vi.advanceTimersByTime(499);
    });
    expect(sockets).toHaveLength(1);
    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(sockets).toHaveLength(2);

    // Drop again without open -> 1000ms
    act(() => {
      sockets[1].close(1006);
    });
    act(() => {
      vi.advanceTimersByTime(999);
    });
    expect(sockets).toHaveLength(2);
    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(sockets).toHaveLength(3);

    // 4400 protocol mismatch -> no reconnect, banner set
    act(() => {
      sockets[2].close(CloseCode.PROTOCOL_MISMATCH);
    });
    expect(result.current.connectionStatus).toBe('closed_reload');
    expect(result.current.banner).toBe('app updated, reload');
    act(() => {
      vi.advanceTimersByTime(10000);
    });
    expect(sockets).toHaveLength(3);

    // Reconnect manually and test 4409 taken over
    act(() => {
      result.current.connect();
    });
    expect(sockets).toHaveLength(4);
    act(() => {
      sockets[3].close(CloseCode.TAKEN_OVER);
    });
    expect(result.current.connectionStatus).toBe('closed_taken_over');
    expect(result.current.banner).toBe('moved to another tab');
    act(() => {
      vi.advanceTimersByTime(10000);
    });
    expect(sockets).toHaveLength(4);
  });

  it('sends user_text, mute, set_lang, quiet, and playback stamps', () => {
    const { result } = renderHook(() =>
      useConversation({ onAudio: vi.fn(), onInterrupted: vi.fn(), wsFactory: makeFactory() })
    );

    act(() => {
      result.current.connect();
    });
    act(() => {
      sockets[0].open();
    });

    act(() => {
      result.current.sendText('vanakkam');
      result.current.setMuted(true);
      result.current.setLang('ta');
      result.current.setQuiet(20);
      result.current.sendPlayback({
        turn_id: 't-1',
        chunk_seq: 2,
        started_at: 1000,
        ended_at: 1200,
      });
    });

    const sent = sockets[0].sent.slice(1).map((s) => JSON.parse(s as string));
    expect(sent).toEqual([
      { type: 'user_text', text: 'vanakkam' },
      { type: 'mute', muted: true },
      { type: 'set_lang', pin: 'ta' },
      { type: 'quiet', minutes: 20 },
      { type: 'playback', turn_id: 't-1', chunk_seq: 2, started_at: 1000, ended_at: 1200 },
    ]);
  });
});
