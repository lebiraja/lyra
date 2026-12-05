/// <reference lib="webworker" />

import {
  FaceLandmarker,
  FilesetResolver,
  PoseLandmarker,
} from '@mediapipe/tasks-vision';
import type { Percept, PerceptFace, PerceptPose } from '@/types/protocol.gen';
import {
  buildPercept,
  computeFrameEnergy,
  extractFaceFeatures,
  extractPoseFeatures,
  shouldRunStep,
  type StepScheduleState,
} from './perceptionMath';

const FACE_FPS = 15;
const POSE_FPS = 5;
const PERCEPT_INTERVAL_MS = 250; // 4 Hz
const ENERGY_W = 64;
const ENERGY_H = 48;

type WorkerInMessage =
  | { type: 'init'; modelBaseUrl?: string }
  | { type: 'frame'; bitmap: ImageBitmap; t: number }
  | { type: 'keyframe_taken' }
  | { type: 'stop' };

type WorkerOutMessage =
  | { type: 'ready' }
  | { type: 'percept'; percept: Omit<Percept, 'type'> }
  | { type: 'error'; message: string };

let faceLandmarker: FaceLandmarker | null = null;
let poseLandmarker: PoseLandmarker | null = null;
let offscreen: OffscreenCanvas | null = null;
let offCtx: OffscreenCanvasRenderingContext2D | null = null;
let energyCanvas: OffscreenCanvas | null = null;
let energyCtx: OffscreenCanvasRenderingContext2D | null = null;

let isBusy = false;
const faceSchedule: StepScheduleState = { lastRunMs: 0, dropped: 0 };
const poseSchedule: StepScheduleState = { lastRunMs: 0, dropped: 0 };

let lastFace: PerceptFace | null = null;
let lastPose: PerceptPose | null = null;
let prevLuma: Uint8Array | null = null;
let keyframeLuma: Uint8Array | null = null;
let latestMotion = 0;
let latestSceneChange = 0;
let latestLatencyMs = 0;
let frameCount = 0;
let fpsWindowStart = 0;
let measuredFps = 0;
let emitTimer: ReturnType<typeof setInterval> | null = null;

function postOut(msg: WorkerOutMessage): void {
  self.postMessage(msg);
}

function sampleLuma(bitmap: ImageBitmap): Uint8Array | null {
  if (!energyCanvas) {
    energyCanvas = new OffscreenCanvas(ENERGY_W, ENERGY_H);
    energyCtx = energyCanvas.getContext('2d', { willReadFrequently: true });
  }
  if (!energyCtx) return null;
  energyCtx.drawImage(bitmap, 0, 0, ENERGY_W, ENERGY_H);
  const img = energyCtx.getImageData(0, 0, ENERGY_W, ENERGY_H).data;
  const luma = new Uint8Array(ENERGY_W * ENERGY_H);
  for (let i = 0, p = 0; i < luma.length; i++, p += 4) {
    luma[i] = (img[p] * 77 + img[p + 1] * 150 + img[p + 2] * 29) >> 8;
  }
  return luma;
}

async function initModels(baseUrl = '/models/mediapipe'): Promise<void> {
  const vision = await FilesetResolver.forVisionTasks(`${baseUrl}/wasm`);

  faceLandmarker = await FaceLandmarker.createFromOptions(vision, {
    baseOptions: {
      modelAssetPath: `${baseUrl}/face_landmarker.task`,
      delegate: 'GPU',
    },
    outputFaceBlendshapes: true,
    outputFacialTransformationMatrixes: true,
    runningMode: 'VIDEO',
    numFaces: 1,
  });

  poseLandmarker = await PoseLandmarker.createFromOptions(vision, {
    baseOptions: {
      modelAssetPath: `${baseUrl}/pose_landmarker_lite.task`,
      delegate: 'GPU',
    },
    runningMode: 'VIDEO',
    numPoses: 1,
  });

  fpsWindowStart = performance.now();
  if (emitTimer !== null) clearInterval(emitTimer);
  emitTimer = setInterval(() => {
    const percept = buildPercept({
      t: performance.now(),
      fps: measuredFps,
      latencyMs: latestLatencyMs,
      dropped: faceSchedule.dropped + poseSchedule.dropped,
      face: lastFace,
      pose: lastPose,
      motion: latestMotion,
      sceneChange: latestSceneChange,
    });
    postOut({ type: 'percept', percept });
  }, PERCEPT_INTERVAL_MS);

  postOut({ type: 'ready' });
}

function processFrame(bitmap: ImageBitmap, t: number): void {
  const runFace = shouldRunStep(faceSchedule, t, FACE_FPS, isBusy);
  const runPose = shouldRunStep(poseSchedule, t, POSE_FPS, isBusy);

  if (!runFace && !runPose) {
    bitmap.close();
    return;
  }

  isBusy = true;
  const t0 = performance.now();
  try {
    if (!offscreen || offscreen.width !== bitmap.width || offscreen.height !== bitmap.height) {
      offscreen = new OffscreenCanvas(bitmap.width, bitmap.height);
      offCtx = offscreen.getContext('2d');
    }
    offCtx?.drawImage(bitmap, 0, 0);

    const luma = sampleLuma(bitmap);
    if (luma) {
      latestMotion = computeFrameEnergy(prevLuma, luma);
      if (!keyframeLuma) keyframeLuma = luma;
      latestSceneChange = computeFrameEnergy(keyframeLuma, luma);
      prevLuma = luma;
    }

    if (runFace && faceLandmarker && offscreen) {
      const res = faceLandmarker.detectForVideo(offscreen, t);
      const cats = res.faceBlendshapes?.[0]?.categories;
      const mat = res.facialTransformationMatrixes?.[0]?.data;
      lastFace = extractFaceFeatures(cats, mat);
    }

    if (runPose && poseLandmarker && offscreen) {
      const res = poseLandmarker.detectForVideo(offscreen, t);
      lastPose = extractPoseFeatures(res.landmarks?.[0]);
    }

    latestLatencyMs = performance.now() - t0;
    frameCount += 1;
    const elapsed = t0 - fpsWindowStart;
    if (elapsed >= 1000) {
      measuredFps = (frameCount * 1000) / elapsed;
      frameCount = 0;
      fpsWindowStart = t0;
    }
  } finally {
    bitmap.close();
    isBusy = false;
  }
}

self.onmessage = (ev: MessageEvent<WorkerInMessage>) => {
  const msg = ev.data;
  switch (msg.type) {
    case 'init':
      void initModels(msg.modelBaseUrl).catch((err: unknown) => {
        postOut({
          type: 'error',
          message: err instanceof Error ? err.message : 'MediaPipe init failed',
        });
      });
      break;
    case 'frame':
      processFrame(msg.bitmap, msg.t);
      break;
    case 'keyframe_taken':
      keyframeLuma = prevLuma;
      latestSceneChange = 0;
      break;
    case 'stop':
      if (emitTimer !== null) {
        clearInterval(emitTimer);
        emitTimer = null;
      }
      faceLandmarker?.close();
      poseLandmarker?.close();
      faceLandmarker = null;
      poseLandmarker = null;
      break;
  }
};
