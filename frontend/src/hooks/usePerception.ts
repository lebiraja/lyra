import { useCallback, useEffect, useRef, useState } from 'react';
import type { Percept } from '@/types/protocol.gen';
import { computeKeyframeSize } from '@/workers/perceptionMath';

const CRASH_BACKOFF_MS = [1000, 2000, 4000] as const;
const MAX_CRASH_RESTARTS = 3;
const FRAME_PUSH_FPS = 15;

export interface PerceptionOptions {
  onPercept?: (percept: Omit<Percept, 'type'>) => void;
  onCameraChange?: (on: boolean) => void;
  workerFactory?: () => Worker;
}

export interface PerceptionState {
  cameraOn: boolean;
  stream: MediaStream | null;
  latestPercept: Omit<Percept, 'type'> | null;
  notice: string | null;
  restarts: number;
  setCamera: (on: boolean) => Promise<boolean>;
  toggleCamera: () => Promise<boolean>;
  captureKeyframe: () => Promise<ArrayBuffer | null>;
}

export function usePerception({
  onPercept,
  onCameraChange,
  workerFactory,
}: PerceptionOptions = {}): PerceptionState {
  const [cameraOn, setCameraOn] = useState(false);
  const [stream, setStream] = useState<MediaStream | null>(null);
  const [latestPercept, setLatestPercept] = useState<Omit<Percept, 'type'> | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [restarts, setRestarts] = useState(0);

  const streamRef = useRef<MediaStream | null>(null);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const workerRef = useRef<Worker | null>(null);
  const rafRef = useRef<number | null>(null);
  const restartTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const crashCountRef = useRef(0);
  const cameraOnRef = useRef(false);

  const callbacksRef = useRef({ onPercept, onCameraChange, workerFactory });
  callbacksRef.current = { onPercept, onCameraChange, workerFactory };

  const stopWorker = useCallback(() => {
    if (restartTimerRef.current !== null) {
      clearTimeout(restartTimerRef.current);
      restartTimerRef.current = null;
    }
    if (workerRef.current) {
      try {
        workerRef.current.postMessage({ type: 'stop' });
      } catch {
        // ignore if already terminated
      }
      workerRef.current.terminate();
      workerRef.current = null;
    }
  }, []);

  const stopCameraHard = useCallback(
    (reasonNotice: string | null = null) => {
      cameraOnRef.current = false;
      if (rafRef.current !== null) {
        cancelAnimationFrame(rafRef.current);
        rafRef.current = null;
      }
      stopWorker();
      if (streamRef.current) {
        for (const track of streamRef.current.getTracks()) {
          track.stop();
        }
        streamRef.current = null;
      }
      if (videoRef.current) {
        videoRef.current.srcObject = null;
        videoRef.current = null;
      }
      setStream(null);
      setCameraOn(false);
      if (reasonNotice !== null) {
        setNotice(reasonNotice);
      }
      callbacksRef.current.onCameraChange?.(false);
    },
    [stopWorker]
  );

  const spawnWorker = useCallback(() => {
    stopWorker();
    const worker = callbacksRef.current.workerFactory
      ? callbacksRef.current.workerFactory()
      : new Worker(new URL('../workers/perception.worker.ts', import.meta.url), {
          type: 'module',
        });
    workerRef.current = worker;

    worker.onmessage = (ev: MessageEvent<{ type: string; percept?: Omit<Percept, 'type'> }>) => {
      if (ev.data.type === 'percept' && ev.data.percept) {
        setLatestPercept(ev.data.percept);
        callbacksRef.current.onPercept?.(ev.data.percept);
      }
    };

    worker.onerror = () => {
      if (!cameraOnRef.current) return;
      const attempt = crashCountRef.current;
      if (attempt >= MAX_CRASH_RESTARTS) {
        stopCameraHard('camera paused');
        return;
      }
      const delay = CRASH_BACKOFF_MS[Math.min(attempt, CRASH_BACKOFF_MS.length - 1)];
      crashCountRef.current = attempt + 1;
      setRestarts(crashCountRef.current);
      stopWorker();
      restartTimerRef.current = setTimeout(() => {
        restartTimerRef.current = null;
        if (cameraOnRef.current) {
          spawnWorker();
        }
      }, delay);
    };

    worker.postMessage({ type: 'init', modelBaseUrl: '/models/mediapipe' });
  }, [stopCameraHard, stopWorker]);

  const startFrameLoop = useCallback((video: HTMLVideoElement) => {
    let lastPush = 0;
    const minInterval = 1000 / FRAME_PUSH_FPS;

    const tick = (now: number) => {
      if (!cameraOnRef.current) return;
      if (now - lastPush >= minInterval && video.readyState >= 2 && workerRef.current) {
        lastPush = now;
        if (typeof createImageBitmap === 'function') {
          void createImageBitmap(video)
            .then((bitmap) => {
              if (workerRef.current && cameraOnRef.current) {
                workerRef.current.postMessage({ type: 'frame', bitmap, t: performance.now() }, [
                  bitmap,
                ]);
              } else {
                bitmap.close();
              }
            })
            .catch(() => {
              // ignore transient frame capture error
            });
        }
      }
      rafRef.current = requestAnimationFrame(tick);
    };

    rafRef.current = requestAnimationFrame(tick);
  }, []);

  const setCamera = useCallback(
    async (on: boolean): Promise<boolean> => {
      if (!on) {
        stopCameraHard(null);
        setNotice(null);
        return false;
      }
      if (cameraOnRef.current) return true;

      try {
        const mediaStream = await navigator.mediaDevices.getUserMedia({
          video: {
            width: { ideal: 640 },
            height: { ideal: 480 },
            frameRate: { ideal: FRAME_PUSH_FPS },
          },
          audio: false,
        });

        const video = document.createElement('video');
        video.srcObject = mediaStream;
        video.autoplay = true;
        video.playsInline = true;
        video.muted = true;
        try {
          const playRes = video.play();
          if (playRes && typeof playRes.catch === 'function') {
            void playRes.catch(() => {});
          }
        } catch {
          // ignore jsdom or autoplay restrictions
        }

        const [track] = mediaStream.getVideoTracks();
        if (track) {
          track.onended = () => {
            if (cameraOnRef.current) {
              stopCameraHard('camera unavailable');
            }
          };
        }

        crashCountRef.current = 0;
        setRestarts(0);
        setNotice(null);
        cameraOnRef.current = true;
        streamRef.current = mediaStream;
        videoRef.current = video;
        setStream(mediaStream);
        setCameraOn(true);

        spawnWorker();
        startFrameLoop(video);
        callbacksRef.current.onCameraChange?.(true);
        return true;
      } catch {
        stopCameraHard('camera unavailable');
        return false;
      }
    },
    [spawnWorker, startFrameLoop, stopCameraHard]
  );

  const toggleCamera = useCallback(async () => {
    return setCamera(!cameraOnRef.current);
  }, [setCamera]);

  const captureKeyframe = useCallback(async (): Promise<ArrayBuffer | null> => {
    const video = videoRef.current;
    if (!cameraOnRef.current || !video || video.readyState < 2) {
      return null;
    }
    const { width, height } = computeKeyframeSize(
      video.videoWidth || 640,
      video.videoHeight || 480,
      640
    );
    const canvas = document.createElement('canvas');
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext('2d');
    if (!ctx) return null;
    ctx.drawImage(video, 0, 0, width, height);

    const blob = await new Promise<Blob | null>((resolve) =>
      canvas.toBlob((b) => resolve(b), 'image/jpeg', 0.8)
    );
    if (!blob) return null;
    workerRef.current?.postMessage({ type: 'keyframe_taken' });
    return blob.arrayBuffer();
  }, []);

  useEffect(() => {
    return () => {
      stopCameraHard(null);
    };
  }, [stopCameraHard]);

  return {
    cameraOn,
    stream,
    latestPercept,
    notice,
    restarts,
    setCamera,
    toggleCamera,
    captureKeyframe,
  };
}
