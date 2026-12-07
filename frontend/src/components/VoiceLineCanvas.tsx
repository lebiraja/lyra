import { useEffect, useRef } from 'react';
import type { ConversationState } from '@/types/protocol.gen';

export interface VoiceLineCanvasProps {
  state: ConversationState | 'idle' | 'connecting';
  micAnalyser: AnalyserNode | null;
  ttsAnalyser: AnalyserNode | null;
  className?: string;
}

export function VoiceLineCanvas({
  state,
  micAnalyser,
  ttsAnalyser,
  className = '',
}: VoiceLineCanvasProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const reducedMotion =
      typeof window !== 'undefined' &&
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    let rafId = 0;
    const startTime = performance.now();

    const drawStatic = () => {
      const dpr = window.devicePixelRatio || 1;
      const w = canvas.clientWidth || 480;
      const h = canvas.clientHeight || 56;
      if (canvas.width !== w * dpr || canvas.height !== h * dpr) {
        canvas.width = w * dpr;
        canvas.height = h * dpr;
      }
      ctx.save();
      ctx.scale(dpr, dpr);
      ctx.clearRect(0, 0, w, h);

      const midY = h / 2;
      ctx.lineWidth = 1.5;
      ctx.strokeStyle =
        state === 'speaking'
          ? '#d9a05b'
          : state === 'generating' || state === 'transcribing'
            ? '#8a6a45'
            : '#5f574a';
      ctx.beginPath();
      ctx.moveTo(0, midY);
      ctx.lineTo(w, midY);
      ctx.stroke();

      if (state === 'generating' || state === 'transcribing' || state === 'speaking') {
        ctx.fillStyle = '#d9a05b';
        ctx.beginPath();
        ctx.arc(w / 2, midY, 3, 0, Math.PI * 2);
        ctx.fill();
      }
      ctx.restore();
    };

    if (reducedMotion) {
      drawStatic();
      return;
    }

    const drawFrame = (now: number) => {
      const dpr = window.devicePixelRatio || 1;
      const w = canvas.clientWidth || 480;
      const h = canvas.clientHeight || 56;
      if (canvas.width !== w * dpr || canvas.height !== h * dpr) {
        canvas.width = w * dpr;
        canvas.height = h * dpr;
      }

      ctx.save();
      ctx.scale(dpr, dpr);
      ctx.clearRect(0, 0, w, h);
      const midY = h / 2;

      const activeAnalyser =
        state === 'speaking' ? ttsAnalyser : state === 'listening' ? micAnalyser : null;

      if (activeAnalyser) {
        const buf = new Uint8Array(activeAnalyser.fftSize);
        activeAnalyser.getByteTimeDomainData(buf);
        ctx.lineWidth = 1.5;
        ctx.strokeStyle = state === 'speaking' ? '#d9a05b' : '#9c917f';
        ctx.beginPath();
        const step = buf.length / w;
        for (let x = 0; x < w; x++) {
          const sample = (buf[Math.floor(x * step)] - 128) / 128;
          // Taper ends smoothly into the horizontal line
          const env = Math.sin((x / w) * Math.PI);
          const y = midY + sample * (h * 0.42) * env;
          if (x === 0) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
        }
        ctx.stroke();
      } else {
        ctx.lineWidth = 1.5;
        ctx.strokeStyle =
          state === 'generating' || state === 'transcribing' ? '#8a6a45' : '#332b23';
        ctx.beginPath();
        ctx.moveTo(0, midY);
        ctx.lineTo(w, midY);
        ctx.stroke();

        if (state === 'generating' || state === 'transcribing' || state === 'connecting') {
          const t = ((now - startTime) % 2400) / 2400;
          const x = t * w;
          ctx.fillStyle = '#d9a05b';
          ctx.beginPath();
          ctx.arc(x, midY, 3, 0, Math.PI * 2);
          ctx.fill();
        }
      }

      ctx.restore();
      rafId = requestAnimationFrame(drawFrame);
    };

    rafId = requestAnimationFrame(drawFrame);
    return () => cancelAnimationFrame(rafId);
  }, [state, micAnalyser, ttsAnalyser]);

  return (
    <canvas
      ref={canvasRef}
      aria-label={`Voice line (${state})`}
      className={`h-14 w-full ${className}`}
    />
  );
}
