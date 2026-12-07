import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { usePerception } from './usePerception';

class FakeWorker {
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onerror: ((ev: ErrorEvent) => void) | null = null;
  posted: unknown[] = [];
  terminated = false;

  postMessage(data: unknown) {
    this.posted.push(data);
  }

  terminate() {
    this.terminated = true;
  }

  crash() {
    this.onerror?.(new ErrorEvent('error', { message: 'boom' }));
  }
}

describe('usePerception', () => {
  let workers: FakeWorker[] = [];
  let stopMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    vi.useFakeTimers();
    workers = [];
    stopMock = vi.fn();

    const fakeTrack = {
      stop: stopMock,
      onended: null as (() => void) | null,
    };
    const fakeStream = {
      getTracks: () => [fakeTrack],
      getVideoTracks: () => [fakeTrack],
    };

    Object.defineProperty(navigator, 'mediaDevices', {
      configurable: true,
      value: {
        getUserMedia: vi.fn().mockResolvedValue(fakeStream),
      },
    });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  const workerFactory = () => {
    const w = new FakeWorker();
    workers.push(w);
    return w as unknown as Worker;
  };

  it('starts with camera OFF and hard-stops tracks on toggle off', async () => {
    const onCameraChange = vi.fn();
    const { result } = renderHook(() =>
      usePerception({ onCameraChange, workerFactory })
    );

    expect(result.current.cameraOn).toBe(false);

    await act(async () => {
      await result.current.setCamera(true);
    });
    expect(result.current.cameraOn).toBe(true);
    expect(workers).toHaveLength(1);
    expect(onCameraChange).toHaveBeenLastCalledWith(true);

    await act(async () => {
      await result.current.setCamera(false);
    });
    expect(result.current.cameraOn).toBe(false);
    expect(stopMock).toHaveBeenCalledTimes(1);
    expect(workers[0].terminated).toBe(true);
    expect(onCameraChange).toHaveBeenLastCalledWith(false);
  });

  it('restarts crashed worker 1/2/4s x3 then sets "camera paused" (E24)', async () => {
    const { result } = renderHook(() => usePerception({ workerFactory }));

    await act(async () => {
      await result.current.setCamera(true);
    });
    expect(workers).toHaveLength(1);

    // Crash 1 -> 1s backoff
    act(() => {
      workers[0].crash();
    });
    expect(result.current.restarts).toBe(1);
    act(() => {
      vi.advanceTimersByTime(1000);
    });
    expect(workers).toHaveLength(2);

    // Crash 2 -> 2s backoff
    act(() => {
      workers[1].crash();
    });
    expect(result.current.restarts).toBe(2);
    act(() => {
      vi.advanceTimersByTime(2000);
    });
    expect(workers).toHaveLength(3);

    // Crash 3 -> 4s backoff
    act(() => {
      workers[2].crash();
    });
    expect(result.current.restarts).toBe(3);
    act(() => {
      vi.advanceTimersByTime(4000);
    });
    expect(workers).toHaveLength(4);

    // Crash 4 -> gives up, turns perception off, notice "camera paused"
    act(() => {
      workers[3].crash();
    });
    expect(result.current.cameraOn).toBe(false);
    expect(result.current.notice).toBe('camera paused');
    expect(stopMock).toHaveBeenCalledTimes(1);
  });
});
