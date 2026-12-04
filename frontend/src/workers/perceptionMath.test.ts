import { describe, expect, it } from 'vitest';
import {
  buildPercept,
  computeFrameEnergy,
  computeKeyframeSize,
  extractFaceFeatures,
  extractPoseFeatures,
  shouldRunStep,
  type StepScheduleState,
} from './perceptionMath';

describe('perceptionMath', () => {
  it('enforces fps limiter and counts dropped frames when busy', () => {
    const state: StepScheduleState = { lastRunMs: 0, dropped: 0 };
    // First run at 100ms (15 fps -> interval ~66.67ms)
    expect(shouldRunStep(state, 100, 15, false)).toBe(true);
    expect(state.lastRunMs).toBe(100);
    // Too soon (120ms) -> skipped without counting dropped
    expect(shouldRunStep(state, 120, 15, false)).toBe(false);
    expect(state.dropped).toBe(0);
    // Interval elapsed (170ms) but busy -> dropped++
    expect(shouldRunStep(state, 170, 15, true)).toBe(false);
    expect(state.dropped).toBe(1);
    // Interval elapsed and not busy -> runs
    expect(shouldRunStep(state, 175, 15, false)).toBe(true);
    expect(state.lastRunMs).toBe(175);
  });

  it('computes keyframe size <= 640px long edge preserving aspect ratio', () => {
    expect(computeKeyframeSize(1280, 720, 640)).toEqual({ width: 640, height: 360 });
    expect(computeKeyframeSize(480, 960, 640)).toEqual({ width: 320, height: 640 });
    expect(computeKeyframeSize(320, 240, 640)).toEqual({ width: 320, height: 240 });
  });

  it('extracts face blendshapes and pose features', () => {
    const face = extractFaceFeatures(
      [
        { categoryName: 'mouthSmileLeft', score: 0.8 },
        { categoryName: 'mouthSmileRight', score: 0.6 },
        { categoryName: 'jawOpen', score: 0.3 },
      ],
      [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
    );
    expect(face).not.toBeNull();
    expect(face?.bs.smile).toBeCloseTo(0.7, 3);
    expect(face?.bs.jawOpen).toBeCloseTo(0.3, 3);
    expect(face?.yaw).toBeCloseTo(0, 3);

    const landmarks = Array.from({ length: 25 }, () => ({ x: 0.5, y: 0.5, visibility: 0.9 }));
    landmarks[0] = { x: 0.5, y: 0.2, visibility: 0.9 };
    landmarks[11] = { x: 0.4, y: 0.35, visibility: 0.9 };
    landmarks[12] = { x: 0.6, y: 0.35, visibility: 0.9 };
    landmarks[23] = { x: 0.42, y: 0.7, visibility: 0.9 };
    landmarks[24] = { x: 0.58, y: 0.7, visibility: 0.9 };
    const pose = extractPoseFeatures(landmarks);
    expect(pose).not.toBeNull();
    expect(pose?.standing).toBe(true);
    expect(pose?.slouch).toBeGreaterThanOrEqual(0);
    expect(pose?.slouch).toBeLessThanOrEqual(1);
  });

  it('computes frame energy and aggregates percept', () => {
    const a = new Uint8Array([0, 0, 0, 0]);
    const b = new Uint8Array([255, 255, 0, 0]);
    expect(computeFrameEnergy(a, b)).toBeCloseTo(0.5, 3);
    expect(computeFrameEnergy(null, b)).toBe(0);

    const p = buildPercept({
      t: 500,
      fps: 14.94,
      latencyMs: 8.23,
      dropped: 2,
      face: null,
      pose: null,
      motion: 0.1234,
      sceneChange: 0.0456,
    });
    expect(p).toEqual({
      t: 500,
      quality: { fps: 14.9, latencyMs: 8.2, dropped: 2 },
      face: null,
      pose: null,
      motion: 0.123,
      sceneChange: 0.046,
    });
  });
});
