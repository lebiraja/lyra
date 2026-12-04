import type {
  FaceBlendshapes,
  Percept,
  PerceptFace,
  PerceptPose,
} from '@/types/protocol.gen';

export interface StepScheduleState {
  lastRunMs: number;
  dropped: number;
}

export function shouldRunStep(
  state: StepScheduleState,
  nowMs: number,
  targetFps: number,
  isBusy: boolean
): boolean {
  const intervalMs = 1000 / targetFps;
  if (nowMs - state.lastRunMs < intervalMs) {
    return false;
  }
  if (isBusy) {
    state.dropped += 1;
    return false;
  }
  state.lastRunMs = nowMs;
  return true;
}

export function computeKeyframeSize(
  srcWidth: number,
  srcHeight: number,
  maxLongEdge = 640
): { width: number; height: number } {
  if (srcWidth <= 0 || srcHeight <= 0) {
    return { width: maxLongEdge, height: Math.round((maxLongEdge * 3) / 4) };
  }
  const longEdge = Math.max(srcWidth, srcHeight);
  if (longEdge <= maxLongEdge) {
    return { width: Math.round(srcWidth), height: Math.round(srcHeight) };
  }
  const scale = maxLongEdge / longEdge;
  return {
    width: Math.max(1, Math.round(srcWidth * scale)),
    height: Math.max(1, Math.round(srcHeight * scale)),
  };
}

export interface BlendshapeCategory {
  categoryName: string;
  score: number;
}

function avgScores(map: Map<string, number>, keys: string[]): number {
  let sum = 0;
  let count = 0;
  for (const k of keys) {
    const v = map.get(k);
    if (v !== undefined) {
      sum += v;
      count += 1;
    }
  }
  return count > 0 ? Math.min(1, Math.max(0, sum / count)) : 0;
}

export function extractFaceFeatures(
  categories: BlendshapeCategory[] | undefined,
  matrixData?: ArrayLike<number> | null
): PerceptFace | null {
  if (!categories || categories.length === 0) return null;

  const map = new Map<string, number>();
  for (const c of categories) {
    map.set(c.categoryName, c.score);
  }

  const bs: FaceBlendshapes = {
    smile: avgScores(map, ['mouthSmileLeft', 'mouthSmileRight']),
    frown: avgScores(map, ['mouthFrownLeft', 'mouthFrownRight']),
    browUp: avgScores(map, ['browInnerUp', 'browOuterUpLeft', 'browOuterUpRight']),
    browDown: avgScores(map, ['browDownLeft', 'browDownRight']),
    eyeClose: avgScores(map, ['eyeBlinkLeft', 'eyeBlinkRight']),
    jawOpen: avgScores(map, ['jawOpen']),
    squint: avgScores(map, ['eyeSquintLeft', 'eyeSquintRight']),
    cheekPuff: avgScores(map, ['cheekPuff']),
  };

  let yaw = 0;
  let pitch = 0;
  let roll = 0;
  if (matrixData && matrixData.length >= 16) {
    // Column-major 4x4 rotation matrix -> Euler angles in degrees
    const r00 = matrixData[0];
    const r10 = matrixData[1];
    const r20 = matrixData[2];
    const r21 = matrixData[6];
    const r22 = matrixData[10];
    const radToDeg = 180 / Math.PI;
    pitch = Math.atan2(r21, r22) * radToDeg;
    yaw = Math.atan2(-r20, Math.hypot(r21, r22)) * radToDeg;
    roll = Math.atan2(r10, r00) * radToDeg;
  }

  return { yaw, pitch, roll, bs };
}

export interface PoseLandmark {
  x: number;
  y: number;
  z?: number;
  visibility?: number;
}

export function extractPoseFeatures(landmarks: PoseLandmark[] | undefined): PerceptPose | null {
  if (!landmarks || landmarks.length < 25) return null;

  // MediaPipe Pose indices: 0=nose, 11=left_shoulder, 12=right_shoulder, 23=left_hip, 24=right_hip
  const nose = landmarks[0];
  const lShoulder = landmarks[11];
  const rShoulder = landmarks[12];
  const lHip = landmarks[23];
  const rHip = landmarks[24];

  const shoulderMidY = (lShoulder.y + rShoulder.y) / 2;
  const shoulderMidX = (lShoulder.x + rShoulder.x) / 2;
  const shoulderWidth = Math.max(0.05, Math.hypot(lShoulder.x - rShoulder.x, lShoulder.y - rShoulder.y));

  // Head drop relative to shoulders -> slouch proxy [0..1]
  const neckRatio = (shoulderMidY - nose.y) / shoulderWidth;
  const slouch = Math.min(1, Math.max(0, 1 - neckRatio / 0.9));

  // Lateral lean of shoulders relative to center
  const hipMidX = (lHip.x + rHip.x) / 2;
  const lean = Math.min(1, Math.max(-1, (shoulderMidX - hipMidX) / shoulderWidth));

  // Standing proxy: hips visible and well below shoulders
  const hipVis = Math.min(lHip.visibility ?? 0, rHip.visibility ?? 0);
  const hipMidY = (lHip.y + rHip.y) / 2;
  const standing = hipVis > 0.5 && hipMidY - shoulderMidY > 0.25 && hipMidY < 0.85;

  return { slouch, lean, standing };
}

export function computeFrameEnergy(
  prev: Uint8Array | null,
  curr: Uint8Array
): number {
  if (!prev || prev.length !== curr.length || curr.length === 0) return 0;
  let diff = 0;
  for (let i = 0; i < curr.length; i++) {
    diff += Math.abs(curr[i] - prev[i]);
  }
  return Math.min(1, diff / (curr.length * 255));
}

export function buildPercept(input: {
  t: number;
  fps: number;
  latencyMs: number;
  dropped: number;
  face: PerceptFace | null;
  pose: PerceptPose | null;
  motion: number;
  sceneChange: number;
}): Omit<Percept, 'type'> {
  return {
    t: input.t,
    quality: {
      fps: Number(input.fps.toFixed(1)),
      latencyMs: Number(input.latencyMs.toFixed(1)),
      dropped: input.dropped,
    },
    face: input.face,
    pose: input.pose,
    motion: Number(input.motion.toFixed(3)),
    sceneChange: Number(input.sceneChange.toFixed(3)),
  };
}
